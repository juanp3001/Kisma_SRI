"""Portal jobs: isolated from the legacy SOAP jobs. Browser is external."""
import base64
import binascii
import hashlib
import io
import zipfile
import secrets
from datetime import timedelta
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from odoo.tools import config
from .received import company_guard, lock_company, active_action
from ..services import engine, portal_contract, selection, ride_verify, dashboard_connection

LEASE = timedelta(minutes=5)
BACKENDS = [('manual','Agente con sesión manual'),('dashboard','Conexión Kisma Dashboard (piloto)')]
KINDS = [('01','Facturas'),('03','Liquidaciones'),('04','Notas de crédito'),('05','Notas de débito'),('07','Retenciones')]

class PortalJob(models.Model):
    _name = 'kisma.sri.portal.job'
    _description = 'Descarga portal SRI'
    _order = 'id desc'
    _check_company_auto = True

    name = fields.Char(required=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True)
    requested_by = fields.Many2one('res.users', readonly=True)
    execution_user_id = fields.Many2one('res.users', readonly=True, copy=False)
    origin = fields.Selection([('manual','Manual'),('cron','Programada')], default='manual', required=True, readonly=True)
    backend = fields.Selection(BACKENDS, default='manual', required=True, readonly=True, index=True)
    plan_id = fields.Many2one('kisma.sri.portal.plan',readonly=True,check_company=True,ondelete='restrict')
    date_from = fields.Date(required=True, readonly=True)
    date_to = fields.Date(required=True, readonly=True)
    kinds = fields.Char(required=True, readonly=True)
    recipient = fields.Char(required=True, readonly=True)
    want_pdf = fields.Boolean('Descargar RIDE', default=True, readonly=True)
    state = fields.Selection([('queued','En cola'),('running','En ejecución'),('paused','Pausado'),('finished','Finalizado')], default='queued', index=True, required=True, readonly=True)
    message = fields.Char('Resultado', readonly=True)
    windows_done = fields.Integer('Consultas completadas', readonly=True)
    last_key = fields.Char('Última clave consultada', readonly=True)
    run_no = fields.Integer('Intento de ejecución',readonly=True)
    page_ids = fields.One2many('kisma.sri.portal.page','job_id',readonly=True)
    item_ids = fields.One2many('kisma.sri.portal.item','job_id',readonly=True)
    discovered_count = fields.Integer('Identificados',compute='_audit_counts')
    missing_count = fields.Integer('Archivos incompletos',compute='_audit_counts')
    reused_count = fields.Integer('Con archivo reutilizado',compute='_audit_counts')
    page_count = fields.Integer('Páginas confirmadas',compute='_audit_counts')
    lease_hash = fields.Char(groups='base.group_system', copy=False)
    lease_until = fields.Datetime(groups='base.group_system', copy=False)
    worker_id = fields.Many2one('res.users', groups='base.group_system', copy=False)
    document_ids = fields.Many2many('kisma.sri.import.document', 'kisma_sri_portal_doc_rel', 'job_id', 'document_id', readonly=True, check_company=True)
    document_count = fields.Integer(compute='_counts')
    ride_count = fields.Integer(compute='_counts')
    linked_count = fields.Integer(compute='_counts')

    @api.depends('document_ids', 'document_ids.ride_verified', 'document_ids.move_id')
    def _counts(self):
        for job in self:
            job.document_count = len(job.document_ids)
            job.ride_count = len(job.document_ids.filtered('ride_verified'))
            job.linked_count = len(job.document_ids.filtered('move_id'))

    @api.depends('item_ids','item_ids.xml_state','item_ids.pdf_state','page_ids','page_ids.state')
    def _audit_counts(self):
        for job in self:
            job.discovered_count=len(job.item_ids)
            job.missing_count=len(job.item_ids.filtered(lambda i:i.xml_state not in ('stored','reused') or i.pdf_state not in ('stored','reused','off')))
            job.reused_count=len(job.item_ids.filtered(lambda i:i.xml_state=='reused' or i.pdf_state=='reused'))
            job.page_count=len({(p.window_no,p.page_no) for p in job.page_ids if p.state=='done' and p.page_no>0})

    @api.model
    def _enqueue(self, company, start, end, kinds, origin='manual', want_pdf=True, plan=None, backend='manual'):
        lock_company(self.env, company)
        if backend not in dict(BACKENDS):
            raise UserError(_('Motor de descarga incompatible.'))
        if backend == 'dashboard':
            state, message = self._dashboard_status(company)
            if state != 'ready':
                raise UserError(message)
        if self.sudo().search_count([('company_id','=',company.id),('state','in',['queued','running','paused'])], limit=1):
            raise UserError(_('Ya hay un lote portal pendiente. Reanúdelo o ciérrelo antes de crear otro.'))
        try:
            recipient = next(iter(selection.recipient_scope(company.vat, 'ruc')))
            portal_contract.month_windows(start, end, kinds)
        except (ValueError, engine.Invalid) as exc:
            raise UserError(str(exc)) from None
        if plan and (origin!='cron' or plan.company_id!=company):
            raise UserError(_('Plan de descarga incompatible.'))
        job = self.sudo().create({'name': '%s — %s' % (start,end), 'company_id':company.id,
            'requested_by': self.env.uid, 'execution_user_id': plan.create_uid.id if plan else self.env.uid,
            'message': self._queued_message(backend), 'origin':origin, 'backend':backend, 'plan_id':plan.id if plan else False, 'date_from':start,'date_to':end,
            'kinds':','.join(kinds),'recipient':recipient,'want_pdf':want_pdf})
        if backend == 'dashboard':
            self._wake_dashboard_cron()
        return job

    @api.model
    def _queued_message(self, backend):
        if backend != 'dashboard':
            return _('Esperando el agente manual. Abra el navegador del agente.')
        cron = self.env.ref('kisma_sri_import.cron_dashboard_download', raise_if_not_found=False)
        if not cron or not cron.sudo().active:
            return _('Tarea de descarga automática inactiva. Revise las acciones planificadas de Odoo.')
        return _('Lote en cola. Odoo iniciará la descarga automática mediante la tarea programada; actualice el progreso.')

    @api.model
    def _wake_dashboard_cron(self):
        cron = self.env.ref('kisma_sri_import.cron_dashboard_download', raise_if_not_found=False)
        if cron and cron.sudo().active:
            # Trigger runs after commit; no login in the interactive HTTP request.
            cron.sudo()._trigger()

    @api.model
    def _dashboard_status(self, company):
        # Internal method: only status labels cross this boundary, never secrets.
        cfg = self.env['ir.config_parameter'].sudo()
        cid = company.id
        state = dashboard_connection.connection_state(
            neutralized=cfg.get_param('database.is_neutralized', ''),
            installed=bool(self.env['ir.module.module'].sudo().search_count([
                ('name','=','kisma_business_dashboard'),('state','=','installed')],limit=1)),
            vat=company.vat,
            saved=bool(cfg.get_param('kisma.sri.credential.%s' % cid, '')),
            pending=bool(cfg.get_param('kisma.sri.credential_pending.%s' % cid, '')),
            last_attempt=cfg.get_param('kisma.sri.attempt_status.%s' % cid, ''),
        )
        messages = {
            'ready': _('Credencial del Dashboard guardada y validada para esta empresa. No vuelva a ingresarla. El agente del servidor verificará la sesión al procesar el lote.'),
            'neutralized': _('Esta base está neutralizada. La conexión automática se mantiene bloqueada por seguridad, aunque el Dashboard muestre datos previos. Use el agente manual autorizado o una base operativa no neutralizada.'),
            'missing_dashboard': _('No se detectó Kisma Business Dashboard instalado en esta base. Compruebe la instalación o utilice el agente manual.'),
            'invalid_ruc': _('El RUC de la empresa activa debe tener 13 dígitos. Revise la compañía seleccionada.'),
            'missing_credential': _('No se encontró una credencial de portal guardada para esta empresa. El Dashboard puede mostrar datos de caché o un proveedor autorizado sin una clave reutilizable. Verifique la configuración existente de esa empresa.'),
            'pending': _('La credencial ya está guardada en el Dashboard, pero su validación está pendiente. Pulse Actualizar en el Dashboard sin volver a introducir la clave; después revise este diagnóstico.'),
            'reauthorize': _('El último intento del Dashboard indicó que la autorización requiere revisión. Compruebe la conexión existente desde el Dashboard antes de volver a intentar.'),
        }
        return state, messages[state]

    @api.model
    def _dashboard_ready(self, company):
        return self._dashboard_status(company)[0] == 'ready'

    def _scope(self):
        self.ensure_one()
        company = company_guard(self.env)
        self.check_access('read')
        if self.company_id != company or self.env.company not in self.env.user.company_ids:
            raise AccessError(_('Compañía incompatible.'))
        return company

    def _open(self):
        self._scope()
        return {'type':'ir.actions.act_window','res_model':self._name,'res_id':self.id,'view_mode':'form','target':'current'}

    def action_refresh(self):
        self._scope()
        self.invalidate_recordset(['state','backend','message'])
        if self.state == 'queued' and self.backend == 'dashboard':
            self._wake_dashboard_cron()
        return self._open()


    def action_pause(self):
        company = self._scope()
        lock_company(self.env, company)
        self.invalidate_recordset(['state'])
        if self.state in ('queued','running'):
            self.sudo().write({'state':'paused','message':_('Pausado por el usuario.'),'lease_hash':False,'lease_until':False,'worker_id':False})
        return self._open()

    def action_resume(self):
        company = self._scope()
        lock_company(self.env, company)
        self.invalidate_recordset(['state'])
        if self.state == 'paused':
            if self.sudo().search_count([('company_id','=',company.id),('state','in',['queued','running']),('id','!=',self.id)],limit=1):
                raise UserError(_('Otro lote está activo.'))
            self.sudo().write({'state':'queued','message':self._queued_message(self.backend),
                               'execution_user_id':self.env.uid})
            if self.backend == 'dashboard':
                self._wake_dashboard_cron()
        return self._open()

    def action_use_manual(self):
        company = self._scope()
        lock_company(self.env, company)
        self.invalidate_recordset(['state','backend'])
        if self.state != 'paused' or self.backend != 'dashboard':
            raise UserError(_('Pause primero el lote Dashboard.'))
        self.sudo().write({'backend':'manual','message':_('Motor manual seleccionado. Reanude y abra el agente visible.')})
        return self._open()

    def action_close_partial(self):
        company = self._scope()
        lock_company(self.env, company)
        self.invalidate_recordset(['state'])
        if self.state == 'paused':
            self.sudo().write({'state':'finished','message':_('Cerrado parcialmente por el operador.'),'lease_hash':False,'lease_until':False,'worker_id':False})
        return self._open()

    def action_open_documents(self):
        self._scope()
        action = active_action(self.env)
        action['domain'] = [('id','in',self.document_ids.ids),('company_id','=',self.company_id.id)]
        return action

    def action_export(self):
        company = self._scope()
        lock_company(self.env,company)
        stream = io.BytesIO()
        size = 0
        with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            for doc in self.document_ids.with_context(bin_size=False):
                if doc.company_id != company:
                    raise AccessError(_('Compañía incompatible.'))
                for suffix, field in [('xml','xml_data'),('pdf','ride_data')]:
                    if suffix=='pdf' and not doc.ride_verified:
                        continue
                    payload = doc[field]
                    if not payload:
                        continue
                    raw = base64.b64decode(payload)
                    size += len(raw)
                    if size > 25*1024*1024:
                        raise UserError(_('ZIP supera 25 MB; exporte lotes más pequeños.'))
                    archive.writestr(doc.key+'.'+suffix,raw)
        if not size:
            raise UserError(_('No hay archivos para exportar.'))
        export = self.env['kisma.sri.import.export'].create({'filename':'SRI_portal_%s.zip'%self.id,'payload':base64.b64encode(stream.getvalue())})
        return {'type':'ir.actions.act_window','res_model':export._name,'res_id':export.id,'view_mode':'form','target':'new'}

    @api.model
    def agent_claim(self, protocol=1):
        # Public RPC never takes a job assigned to the server-local credential bridge.
        return self._claim(protocol, 'manual')

    @api.model
    def _claim(self, protocol, backend, expected_id=None):
        if backend not in dict(BACKENDS):
            raise UserError(_('Motor de descarga incompatible.'))
        if type(protocol) is not int or protocol!=2:
            raise UserError(_('Actualice el agente a la versión 0.6.'))
        company = company_guard(self.env)
        if company not in self.env.user.company_ids:
            raise AccessError(_('Compañía incompatible.'))
        lock_company(self.env, company)
        model = self.sudo()
        now = fields.Datetime.now()
        expired = model.search([('company_id','=',company.id),('state','=','running'),('lease_until','<=',now)])
        expired.write({'state':'paused','lease_hash':False,'lease_until':False,'worker_id':False,'message':_('Agente desconectado; reanude manualmente.')})
        if model.search_count([('company_id','=',company.id),('state','=','running')],limit=1):
            return {}
        domain = [('company_id','=',company.id),('state','=','queued'),('backend','=',backend)]
        if expected_id is not None:
            domain.append(('id','=',expected_id))
        job = model.search(domain,order='id',limit=1)
        if not job:
            return {}
        if backend == 'dashboard':
            state, message = self._dashboard_status(company)
            if state != 'ready':
                job.write({'state':'paused','message':message})
                return {}
        if job.recipient != (company.vat or '').strip():
            job.write({'state':'paused','message':_('Identificación modificada; revise la compañía.')})
            return {}
        token = secrets.token_urlsafe(32)
        job.write({'state':'running','lease_hash':hashlib.sha256(token.encode()).hexdigest(),
                   'lease_until':now+LEASE,'worker_id':self.env.uid,'run_no':job.run_no+1,'message':_('Agente de navegador conectado.')})
        return {'id':job.id,'lease':token,'recipient':job.recipient,'want_pdf':job.want_pdf,
                'windows':portal_contract.month_windows(job.date_from,job.date_to,job.kinds.split(',')),
                'checkpoint':job.windows_done,'protocol':2}

    def _leased(self, token):
        company = self._scope()
        lock_company(self.env, company)
        rec = self.sudo()
        rec.invalidate_recordset(['state','lease_hash','lease_until','worker_id','recipient','windows_done','run_no'])
        if (not isinstance(token,str) or len(token)>128 or rec.state!='running' or rec.worker_id.id!=self.env.uid
            or not rec.lease_until or rec.lease_until<=fields.Datetime.now()
            or not secrets.compare_digest(rec.lease_hash or '',hashlib.sha256(token.encode()).hexdigest())
            or rec.recipient != (company.vat or '').strip()):
            raise AccessError(_('Sesión de trabajo no válida.'))
        rec.write({'lease_until':fields.Datetime.now()+LEASE})
        return rec

    def _key_check(self, key):
        if not engine.valid_key(key) or not any(portal_contract.key_in_window(key,w) for w in
            portal_contract.month_windows(self.date_from,self.date_to,self.kinds.split(','))):
            raise UserError(_('Clave fuera del lote autorizado.'))

    def _current_window(self):
        windows=portal_contract.month_windows(self.date_from,self.date_to,self.kinds.split(','))
        if not 0<=self.windows_done<len(windows):
            raise UserError(_('No hay consulta pendiente.'))
        return windows[self.windows_done]

    def _current_pages(self):
        return self.env['kisma.sri.portal.page'].sudo().search([('job_id','=',self.id),('run_no','=',self.run_no),('window_no','=',self.windows_done)],order='page_no')

    def _item(self,key):
        self._key_check(key)
        item=self.env['kisma.sri.portal.item'].sudo().search([('job_id','=',self.id),('key','=',key),('run_no','=',self.run_no),('window_no','=',self.windows_done)],limit=1)
        pages=self._current_pages()
        if not item or not pages or pages[-1].page_no!=item.page_no or pages[-1].state!='seen':
            raise UserError(_('El comprobante no pertenece a la página actualmente registrada.'))
        return item

    def agent_page(self, token, window_no, page_no, page_total, declared_total, keys):
        job=self._leased(token)
        if type(window_no) is not int or window_no!=job.windows_done:
            raise UserError(_('Consulta fuera del checkpoint.'))
        try:
            eligible=portal_contract.page_manifest(job._current_window(),page_no,page_total,declared_total,keys)
            if any(not engine.valid_key(k) for k in keys):
                raise ValueError('Clave de acceso inválida.')
        except ValueError as exc:
            raise UserError(str(exc)) from None
        pages=job._current_pages()
        digest=hashlib.sha256('|'.join(keys).encode()).hexdigest()
        if pages:
            last=pages[-1]
            if (last.state!='done' or page_no!=last.page_no+1 or last.page_total!=page_total or
                last.declared_total!=declared_total or digest in pages.mapped('digest')):
                raise UserError(_('Página repetida, incompleta o con total modificado.'))
        elif page_no not in (0,1):
            raise UserError(_('La consulta debe iniciar en la primera página.'))
        im=self.env['kisma.sri.portal.item'].sudo()
        existing={i.key:i for i in im.search([('job_id','=',job.id),('key','in',eligible)])}
        if any(i.run_no==job.run_no for i in existing.values()):
            raise UserError(_('Clave repetida entre páginas.'))
        for key in eligible:
            vals={'run_no':job.run_no,'window_no':window_no,'page_no':page_no,'last_event':fields.Datetime.now()}
            if key in existing:
                existing[key].write(vals)
            else:
                im.create(dict(vals,job_id=job.id,key=key,kind=key[8:10],pdf_state='pending' if job.want_pdf else 'off'))
        self.env['kisma.sri.portal.page'].sudo().create({'job_id':job.id,'run_no':job.run_no,'window_no':window_no,
            'page_no':page_no,'page_total':page_total,'declared_total':declared_total,'row_count':len(keys),
            'eligible_count':len(eligible),'digest':digest})
        return {'eligible':eligible}

    def agent_page_done(self,token,page_no):
        job=self._leased(token)
        pages=job._current_pages()
        if type(page_no) is not int or not pages or pages[-1].page_no!=page_no or pages[-1].state!='seen':
            raise UserError(_('Página incompatible.'))
        items=self.env['kisma.sri.portal.item'].sudo().search([('job_id','=',job.id),('run_no','=',job.run_no),
            ('window_no','=',job.windows_done),('page_no','=',page_no)])
        if len(items)!=pages[-1].eligible_count or any(i.xml_state not in ('stored','reused') or i.pdf_state not in ('stored','reused','off') or not i.document_id for i in items):
            raise UserError(_('La página contiene archivos pendientes.'))
        pages[-1].write({'state':'done'})
        return True

    def agent_attempt(self,token,key,fmt):
        job=self._leased(token)
        item=job._item(key)
        if fmt not in ('xml','pdf') or (fmt=='pdf' and not job.want_pdf):
            raise UserError(_('Formato incompatible.'))
        if item[fmt+'_state'] not in ('pending','error','downloading'):
            raise UserError(_('El formato ya está archivado.'))
        if item[fmt+'_attempts']>=10:
            raise UserError(_('Máximo de intentos por formato alcanzado; requiere revisión.'))
        item.write({fmt+'_state':'downloading',fmt+'_attempts':item[fmt+'_attempts']+1,
            'error_code':False,'last_event':fields.Datetime.now()})
        return True

    def agent_error(self,token,key,fmt,code):
        job=self._leased(token)
        item=job._item(key)
        if fmt not in ('xml','pdf') or code not in ('session','portal','file','rpc','stop'):
            raise UserError(_('Error no reconocido.'))
        # Preserve files already saved if the connection failed after commit.
        vals={'error_code':code,'last_event':fields.Datetime.now()}
        if item[fmt+'_state'] not in ('stored','reused','off'):
            vals[fmt+'_state']='error'
        item.write(vals)
        return True

    def agent_status(self, token, key):
        job = self._leased(token)
        item = job._item(key)
        job.write({'last_key':key})
        doc = self.env['kisma.sri.import.document'].sudo().search([('company_id','=',job.company_id.id),('key','=',key)],limit=1)
        exists = bool(doc and doc.recipient==job.recipient and doc.state=='done' and doc.checksum)
        # Migrate older archived RIDE only when re-verified against its XML.
        if exists and doc.ride_checksum and not doc.ride_verified and job.want_pdf:
            try:
                ride_verify.verify_key(base64.b64decode(doc.with_context(bin_size=False).ride_data),key)
                doc.write({'ride_verified':True})
            except (ride_verify.RideError,ValueError,TypeError):
                doc.write({'match_state':'review'})
        pdf=bool(exists and doc.ride_checksum and doc.ride_verified)
        item.write({'document_id':doc.id if exists else False,
            'xml_state':('stored' if item.xml_state=='stored' else 'reused') if exists else 'pending',
            'pdf_state':'off' if not job.want_pdf else (('stored' if item.pdf_state=='stored' else 'reused') if pdf else 'pending'),
            'error_code':False,'last_event':fields.Datetime.now()})
        if exists:
            job.write({'document_ids':[(4,doc.id)]})
            if not job.want_pdf or pdf:
                try:
                    with self.env.cr.savepoint():
                        self.env['kisma.sri.import.document'].browse(doc.id)._match_portal()
                except (AccessError, UserError, engine.Invalid):
                    doc.write({'match_state':'review'})
        return {'xml':exists,'pdf':pdf}

    def agent_store(self, token, key, xml_b64='', pdf_b64=''):
        job = self._leased(token)
        item = job._item(key)
        if (bool(xml_b64)==bool(pdf_b64) or (xml_b64 and item.xml_state!='downloading') or (pdf_b64 and item.pdf_state!='downloading')):
            raise UserError(_('Formato o intento no registrado.'))
        model = self.env['kisma.sri.import.document'].sudo()
        doc = model.search([('company_id','=',job.company_id.id),('key','=',key)],limit=1)
        try:
            raw = b''
            pdf = b''
            if xml_b64:
                if not isinstance(xml_b64,str) or len(xml_b64)>3*1024*1024:
                    raise engine.Invalid('Tamaño XML incompatible.')
                raw = base64.b64decode(xml_b64,validate=True)
                meta = engine.validate(raw,{job.recipient},key)
            if pdf_b64:
                if not job.want_pdf or not isinstance(pdf_b64,str) or len(pdf_b64)>12*1024*1024:
                    raise engine.Invalid('Tamaño/formato RIDE incompatible.')
                pdf = base64.b64decode(pdf_b64,validate=True)
                ride_verify.verify_key(pdf,key)
            if doc and doc.recipient != job.recipient:
                raise engine.Invalid('Identificación de archivo incompatible.')
            if not doc or doc.state!='done' or not doc.checksum:
                if not raw:
                    raise engine.Invalid('Se requiere XML autorizado antes del RIDE.')
                if not doc:
                    doc = model.create(dict(meta,company_id=job.company_id.id))
                doc._store(raw,'portal',meta)
            elif raw and hashlib.sha256(raw).hexdigest()!=doc.checksum:
                # The SOAP wrapper can differ. Never silently overwrite the archive.
                raise engine.Invalid('XML diferente al archivado; revisar antes de sustituir.')
            if pdf:
                sha = hashlib.sha256(pdf).hexdigest()
                if doc.ride_checksum and doc.ride_checksum!=sha:
                    raise engine.Invalid('RIDE diferente al archivado; revisión requerida.')
                if not doc.ride_checksum:
                    doc.write({'ride_data':base64.b64encode(pdf),'ride_filename':key+'.pdf','ride_checksum':sha,'ride_verified':True})
                elif not doc.ride_verified:
                    doc.write({'ride_verified':True})
            item.write({'document_id':doc.id,('xml_state' if raw else 'pdf_state'):'stored','error_code':False,'last_event':fields.Datetime.now()})
            job.write({'document_ids':[(4,doc.id)],'message':_('Comprobante validado y archivado.')})
        except (engine.Invalid,binascii.Error,ride_verify.RideError) as exc:
            raise UserError(str(exc)) from None
        # No privilege escalation for reading/attaching accounting documents.
        doc = self.env['kisma.sri.import.document'].browse(doc.id)
        try:
            with self.env.cr.savepoint():
                doc._match_portal()
        except (AccessError, UserError, engine.Invalid):
            doc.sudo().write({'match_state':'review'})
        return {'xml':True,'pdf':bool(doc.ride_checksum and doc.ride_verified)}

    def agent_checkpoint(self, token, completed):
        job = self._leased(token)
        total = len(portal_contract.month_windows(job.date_from,job.date_to,job.kinds.split(',')))
        if type(completed) is not int or completed!=job.windows_done+1 or completed>total:
            raise UserError(_('Checkpoint incompatible.'))
        pages=job._current_pages()
        model=self.env['kisma.sri.portal.item'].sudo()
        items=model.search([('job_id','=',job.id),('window_no','=',job.windows_done)])
        missing=len(items.filtered(lambda i:i.run_no!=job.run_no))
        pending=len(items.filtered(lambda i:i.xml_state not in ('stored','reused') or i.pdf_state not in ('stored','reused','off') or not i.document_id))
        if not pages or any(p.state!='done' for p in pages) or not portal_contract.coverage_complete(
                [(p.page_no,p.row_count) for p in pages],pages[0].declared_total,pending,missing):
            raise UserError(_('Cobertura incompleta, filas modificadas o archivos pendientes: no se avanza el checkpoint.'))
        job.write({'windows_done':completed})
        return True

    def agent_stage(self, token, stage):
        job = self._leased(token)
        stages = {
            'browser_start': _('Iniciando el navegador SRI del servidor.'),
            'login': _('Iniciando sesión con la credencial del Dashboard.'),
            'received': _('Abriendo comprobantes electrónicos recibidos.'),
            'query': _('Consultando el período y tipo de comprobante en el SRI.'),
        }
        if not isinstance(stage, str) or stage not in stages:
            raise UserError(_('Etapa incompatible.'))
        job.write({'message':stages[stage]})
        return True

    def agent_heartbeat(self, token):
        self._leased(token)
        return True

    def agent_finish(self, token, outcome):
        job = self._leased(token)
        total = len(portal_contract.month_windows(job.date_from,job.date_to,job.kinds.split(',')))
        messages = {'session':_('Revise la sesión y la verificación en el navegador.'),
                    'browser_start':_('No se pudo iniciar el navegador. Revise KISMA_SRI_PYTHON, Playwright, Firefox/Chromium y dependencias del servidor.'),
                    'login':_('No se completó la autenticación o la comprobación de identidad del SRI. Revise el acceso normal al portal; si solicita verificación adicional, use el agente manual.'),
                    'received':_('Acceso al perfil validado, pero no se pudo abrir la pantalla de comprobantes recibidos. Revise la navegación o use el agente manual.'),
                    'query':_('No se completó la consulta o paginación de comprobantes recibidos. Revise el portal y reanude el lote.'),
                    'timeout':_('Se agotó el tiempo de ejecución. Los archivos confirmados se mantienen; reanude el lote para continuar.'),
                    'runner':_('El proceso de navegador no respondió correctamente. Revise el entorno Python del Dashboard.'),
                    'credential':_('El agente no pudo abrir la credencial existente del Dashboard. Revise la llave de cifrado del servidor, la base y el RUC de la empresa; no copie ni exponga la clave.'),
                    'portal':_('Cambio del portal, descarga incompleta o tiempo agotado.'),
                    'file':_('Archivo no validado o conflicto; revise el comprobante.'),
                    'stop':_('Agente detenido por el operador.')}
        if outcome=='done' and job.windows_done==total:
            state,message='finished',_('Consultas completadas. Revise los comprobantes archivados y vinculados.')
            if job.plan_id and job.origin=='cron' and job.plan_id.company_id==job.company_id:
                plan=job.plan_id
                plan.write({'covered_until':max(plan.covered_until or job.date_to,job.date_to),'baseline':False})
        elif outcome in messages:
            state,message='paused',messages[outcome]
        else:
            raise UserError(_('Resultado incompatible.'))
        job.write({'state':state,'message':message,'lease_hash':False,'lease_until':False,'worker_id':False})
        return True

    @api.model
    def _cron_dashboard_download(self):
        """Claim one queued Dashboard job, with a scoped non-root user.
        Every browser event commits through its own short cursor.
        """
        from ..agent.dashboard_runner import run_company
        job = self.sudo().search([('state','=','queued'),('backend','=','dashboard')],order='id',limit=1)
        if not job:
            return
        cid = job.company_id.id
        jid = job.id
        user = job.execution_user_id or (job.plan_id.create_uid if job.plan_id else job.requested_by)
        uid = user.id or 0
        # Respect a finite server limit when configured. Keep a margin for cleanup.
        limit = config.get('limit_time_real_cron', -1)
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = -1
        if limit == -1:
            try:
                limit = int(config.get('limit_time_real', 120))
            except (TypeError, ValueError):
                limit = 120
        seconds = min(600, max(15, limit - 15)) if limit > 0 else 600
        if not self._dashboard_ready(job.company_id):
            outcome = 'unavailable'
        else:
            outcome = run_company(self.env,cid,uid,seconds=seconds,job_id=jid)
        if outcome in ('configuration','neutralized','unavailable'):
            # Do not overwrite any work started concurrently by an external runner.
            with self.env.registry.cursor() as cr:
                local = api.Environment(cr,self.env.uid,{})
                cr.execute('SELECT pg_try_advisory_xact_lock(%s,%s)',(752183,cid))
                if not cr.fetchone()[0]:
                    return
                rec = local[self._name].sudo().browse(jid).exists()
                if rec and rec.state=='queued' and rec.backend=='dashboard' and rec.company_id.id==cid:
                    status,message = rec._dashboard_status(rec.company_id)
                    if outcome=='configuration' and status=='ready':
                        message = _('El usuario ejecutor no está habilitado para esta empresa o no es administrador contable. Reanude con un usuario autorizado (no superusuario).')
                    rec.write({'state':'paused','message':message})
                cr.commit()

    @api.model
    def _cron_portal(self):
        # Recover leases and create recurring windows only from explicitly enabled plans.
        now = fields.Datetime.now()
        for job in self.sudo().search([('state','=','running'),('lease_until','<=',now)],limit=50):
            self.env.cr.execute('SELECT pg_try_advisory_xact_lock(%s,%s)',(752183,job.company_id.id))
            if not self.env.cr.fetchone()[0]:
                continue
            job.invalidate_recordset(['state','lease_until'])
            if job.state=='running' and job.lease_until and job.lease_until<=now:
                job.write({'state':'paused','message':_('Agente desconectado; reanude manualmente.'),'lease_hash':False,'lease_until':False,'worker_id':False})
        self.env['kisma.sri.portal.plan'].sudo()._due_plans()

class PortalPlan(models.Model):
    _name = 'kisma.sri.portal.plan'
    _description = 'Plan diario portal SRI'
    _check_company_auto = True
    name = fields.Char(required=True,default='Descarga diaria SRI')
    company_id = fields.Many2one('res.company',required=True,default=lambda self:self.env.company)
    enabled = fields.Boolean('Activar programación',default=False)
    backend = fields.Selection(BACKENDS, default='manual', required=True)
    last_day = fields.Date('Último lote encolado',readonly=True)
    covered_until = fields.Date('Cobertura confirmada hasta',readonly=True)
    baseline = fields.Date('Inicio pendiente de confirmar',readonly=True)
    days = fields.Integer('Días de ventana',default=3,required=True)
    want_pdf = fields.Boolean('Descargar RIDE',default=True)
    _sql_constraints = [('one_company','unique(company_id)','Solo un plan por compañía.'),
                        ('valid_days','check(days >= 1 AND days <= 31)','Ventana entre 1 y 31 días.')]

    def write(self, vals):
        if 'company_id' in vals and any(p.company_id.id!=vals['company_id'] for p in self):
            raise UserError(_('No se puede trasladar un plan a otra compañía.'))
        if not self.env.su and set(vals).intersection({'last_day','covered_until','baseline'}):
            raise AccessError(_('El cursor del plan solo se modifica por ejecución confirmada.'))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(set(vals).intersection({'last_day','covered_until','baseline'}) for vals in vals_list):
            raise AccessError(_('No puede preestablecer un cursor de cobertura.'))
        return super().create(vals_list)

    @api.model
    def _due_plans(self):
        today = fields.Date.context_today(self.with_context(tz='America/Guayaquil'))
        for plan in self.search([('enabled','=',True),'|',('last_day','=',False),('last_day','<',today)],limit=25):
            company = plan.company_id
            self.env.cr.execute('SELECT pg_try_advisory_xact_lock(%s,%s)',(752183,company.id))
            if not self.env.cr.fetchone()[0]:
                continue
            plan.invalidate_recordset()
            if not plan.enabled or (plan.last_day and plan.last_day>=today):
                continue
            jobs = self.env['kisma.sri.portal.job'].with_company(company)
            try:
                with self.env.cr.savepoint():
                    start,end=portal_contract.scheduled_window(today,plan.days,plan.covered_until,plan.baseline)
                    jobs._enqueue(company,start,end,[k for k,_ in KINDS],origin='cron',want_pdf=plan.want_pdf,plan=plan,backend=plan.backend)
                    vals={'last_day':today}
                    if not plan.covered_until and not plan.baseline:
                        vals['baseline']=start
                    plan.write(vals)
            except UserError:
                # A pending job or missing RUC prevents advancing the plan.
                continue
