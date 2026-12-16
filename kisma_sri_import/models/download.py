import base64
import csv
import io
import time
import zipfile
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from .received import company_guard, lock_company, active_action
from .portal import BACKENDS
from ..services import engine, selection

MAX_JOB = 2000
MAX_ZIP = 25 * 1024 * 1024

class DownloadFilter(models.TransientModel):
    _name = 'kisma.sri.import.filter'
    _description = 'Filtros de consulta SRI'

    mode = fields.Selection([('dates','Fechas'),('keys','Clave de acceso')], default='dates', required=True)
    date_mode = fields.Selection([('months','Meses completos'),('range','Rango de fechas')], default='months', required=True)
    date_from = fields.Date('Desde', default=lambda s: fields.Date.context_today(s).replace(day=1), required=True)
    date_to = fields.Date('Hasta', default=fields.Date.context_today, required=True)
    keys = fields.Text('Claves de acceso (una por línea)')
    invoice = fields.Boolean('Facturas', default=True)
    liquidation = fields.Boolean('Liquidaciones de compra')
    credit = fields.Boolean('Notas de crédito')
    debit = fields.Boolean('Notas de débito')
    withholding = fields.Boolean('Retenciones')
    identification = fields.Selection([('ruc','Solo RUC'),('cedula','Solo cédula'),('both','RUC y cédula del mismo titular')], default='ruc', required=True)
    portal_backend = fields.Selection(BACKENDS, default=lambda self: self._default_portal_backend(), required=True, string='Motor portal')
    want_pdf = fields.Boolean('Incluir RIDE (PDF)', default=True)
    dashboard_ready = fields.Boolean(compute='_compute_dashboard_status')
    dashboard_message = fields.Char('Conexión SRI del Dashboard', compute='_compute_dashboard_status')
    dashboard_company = fields.Char('Empresa activa', compute='_compute_dashboard_status')

    @api.model
    def _default_portal_backend(self):
        company = company_guard(self.env)
        return 'dashboard' if self.env['kisma.sri.portal.job']._dashboard_ready(company) else 'manual'

    @api.depends_context('company', 'uid')
    def _compute_dashboard_status(self):
        company = company_guard(self.env)
        state, message = self.env['kisma.sri.portal.job']._dashboard_status(company)
        for wizard in self:
            wizard.dashboard_ready = state == 'ready'
            wizard.dashboard_message = message
            wizard.dashboard_company = company.display_name

    def action_detect_dashboard(self):
        self.ensure_one()
        self.check_access('write')
        company = company_guard(self.env)
        if self.env['kisma.sri.portal.job']._dashboard_ready(company):
            self.write({'portal_backend': 'dashboard'})
        self.invalidate_recordset(['dashboard_ready', 'dashboard_message', 'dashboard_company'])
        return {'type': 'ir.actions.act_window', 'name': _('Descargas SRI'),
                'res_model': self._name, 'res_id': self.id, 'view_mode': 'form', 'target': 'current'}
    confirm_holder = fields.Boolean('Confirmo que ambas identificaciones corresponden al mismo titular')
    output = fields.Selection([('xml','XML'),('xml_index','XML y reporte local TXT')], default='xml_index', required=True)

    def _set_types(self, selected):
        self.ensure_one()
        self.check_access('write')
        company_guard(self.env)
        if self.mode != 'dates':
            raise UserError(_('Seleccione el modo por fechas.'))
        self.write({name: selected for name in ('invoice', 'liquidation', 'credit', 'debit', 'withholding')})
        return {'type': 'ir.actions.act_window', 'name': _('Descargas SRI'),
                'res_model': self._name, 'res_id': self.id, 'view_mode': 'form', 'target': 'current'}

    def action_select_all(self):
        return self._set_types(True)

    def action_clear_types(self):
        return self._set_types(False)

    def _criteria(self):
        self.ensure_one()
        self.check_access('read')
        company = company_guard(self.env)
        if self.identification in ('cedula','both') and not self.confirm_holder:
            raise UserError(_('Confirme la identidad del titular antes de usar la cédula.'))
        try:
            ids = selection.recipient_scope(company.vat, self.identification)
            domain = [('company_id','=',company.id),('recipient','in',list(ids))]
            keys = []
            if self.mode == 'dates':
                start, end = selection.period_bounds(self.date_from, self.date_to, self.date_mode)
                kinds = [k for k, checked in [('01',self.invoice),('03',self.liquidation),('04',self.credit),('05',self.debit),('07',self.withholding)] if checked]
                if not kinds:
                    raise engine.Invalid('Seleccione al menos un tipo de comprobante.')
                domain += [('issue_date','>=',start),('issue_date','<=',end),('kind','in',kinds)]
                label = '%s a %s' % (start,end)
            else:
                keys = selection.parse_keys(self.keys)
                domain += [('key','in',keys)]
                label = _('Consulta por clave (%s)') % len(keys)
        except engine.Invalid as exc:
            raise UserError(str(exc)) from None
        return company, ids, domain, keys, label

    def action_load_index(self):
        self.ensure_one()
        self.check_access('read')
        company_guard(self.env)
        return self.env.ref('kisma_sri_import.action_intake').read()[0]

    def action_preview(self):
        company, ids, domain, keys, label = self._criteria()
        action = active_action(self.env)
        action['domain'] = domain
        action['name'] = _('Índice local SRI: %s') % label
        return action

    def action_portal_queue(self):
        company, ids, domain, keys, label = self._criteria()
        if self.mode != 'dates' or self.identification != 'ruc':
            raise UserError(_('La primera versión del motor portal requiere fechas y RUC.'))
        start,end = selection.period_bounds(self.date_from,self.date_to,self.date_mode)
        kinds = [k for k,checked in [('01',self.invoice),('03',self.liquidation),('04',self.credit),('05',self.debit),('07',self.withholding)] if checked]
        job = self.env['kisma.sri.portal.job']._enqueue(company,start,end,kinds,want_pdf=self.want_pdf,backend=self.portal_backend)
        return self.env['kisma.sri.portal.job'].browse(job.id)._open()

    def action_queue(self):
        company, ids, domain, keys, label = self._criteria()
        lock_company(self.env, company)
        docs = self.env['kisma.sri.import.document']
        job_model = self.env['kisma.sri.import.job']
        if job_model.sudo().search_count([('company_id','=',company.id),('state','=','queued')], limit=1):
            raise UserError(_('Ya hay una descarga en cola. Páusela o deje que finalice.'))
        if keys:
            existing = {d.key:d for d in docs.search([('company_id','=',company.id),('key','in',keys)])}
            if any(d.recipient not in ids for d in existing.values()):
                raise UserError(_('Alguna clave ya está registrada con otra identificación de la compañía. Revise el filtro.'))
            missing = [k for k in keys if k not in existing]
            if missing and len(ids) != 1:
                raise UserError(_('Para claves nuevas, seleccione solo RUC o solo cédula. El XML verificará el receptor.'))
            if missing:
                docs.sudo().create([dict(selection.key_metadata(k, next(iter(ids))), company_id=company.id) for k in missing])
        selected = docs.search(domain, limit=MAX_JOB+1)
        if not selected:
            raise UserError(_('No hay registros en el índice local. Cargue primero el TXT del SRI o consulte claves conocidas.'))
        if len(selected) > MAX_JOB:
            raise UserError(_('Seleccione hasta 2.000 comprobantes por lote. Reduzca el período.'))
        job = job_model.sudo().create({'name':label,'company_id':company.id,'document_ids':[(6,0,selected.ids)],'output':self.output,'state':'queued','requested_by':self.env.uid})
        return job_model.browse(job.id)._open()


class DownloadJob(models.Model):
    _name = 'kisma.sri.import.job'
    _description = 'Lote de recuperación SRI'
    _order = 'id desc'
    _check_company_auto = True
    name = fields.Char('Consulta', required=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True)
    requested_by = fields.Many2one('res.users', string='Solicitado por', readonly=True)
    document_ids = fields.Many2many('kisma.sri.import.document','kisma_sri_job_document_rel','job_id','document_id', string='Comprobantes', readonly=True, check_company=True)
    processed_ids = fields.Many2many('kisma.sri.import.document','kisma_sri_job_processed_rel','job_id','document_id', readonly=True, check_company=True)
    output = fields.Selection([('xml','XML'),('xml_index','XML y reporte local TXT')], readonly=True, required=True)
    state = fields.Selection([('queued','En cola'),('paused','Pausado'),('finished','Finalizado')], default='queued', required=True, index=True, readonly=True)
    message = fields.Char('Último resultado', readonly=True)
    total = fields.Integer('Total', compute='_counts')
    archived = fields.Integer('Archivados', compute='_counts')
    pending = fields.Integer('Pendientes', compute='_counts')
    errors = fields.Integer('Errores', compute='_counts')
    progress = fields.Float('XML archivados (%)', compute='_counts')

    @api.depends('document_ids','document_ids.state')
    def _counts(self):
        for job in self:
            states = job.document_ids.mapped('state')
            job.total = len(states)
            job.archived = states.count('done')
            job.pending = states.count('pending')
            job.errors = states.count('error')
            job.progress = 100 * job.archived / job.total if job.total else 0

    def _scope(self):
        self.ensure_one()
        company = company_guard(self.env)
        self.check_access('read')
        if self.company_id != company or any(d.company_id != company for d in self.document_ids):
            raise AccessError(_('Seleccione la compañía correspondiente.'))
        return company

    def _open(self):
        self._scope()
        return {'type':'ir.actions.act_window','name':_('Descarga de comprobantes SRI'),'res_model':self._name,'res_id':self.id,'view_mode':'form','target':'current'}

    def action_refresh(self):
        return self._open()

    def action_pause(self):
        company = self._scope()
        lock_company(self.env, company)
        self.invalidate_recordset(['state'])
        if self.state == 'queued':
            self.sudo().write({'state':'paused','message':_('Pausado por el usuario.')})
        return self._open()

    def action_resume(self):
        company = self._scope()
        lock_company(self.env, company)
        self.invalidate_recordset(['state','document_ids','processed_ids'])
        if self.state != 'queued':
            if self.sudo().search_count([('company_id','=',company.id),('state','=','queued'),('id','!=',self.id)], limit=1):
                raise UserError(_('Ya existe otro lote en cola para esta compañía.'))
            if not self.document_ids.filtered(lambda d:d.state != 'done' and d.attempts < 10):
                raise UserError(_('No hay XML pendientes recuperables. Los registros con diez intentos requieren carga manual.'))
            self.sudo().write({'state':'queued','processed_ids':[(5,0,0)],'message':_('Reanudado. Se omiten los XML ya archivados.')})
        return self._open()

    @api.model
    def _cron_process(self):
        # Called only by Odoo cron; no external tokens or login required.
        start = time.monotonic()
        remaining = 10
        for candidate in self.sudo().search([('state','=','queued')], order='id', limit=20):
            if remaining <= 0 or time.monotonic() - start > 30:
                break
            company = candidate.company_id
            self.env.cr.execute('SELECT pg_try_advisory_xact_lock(%s,%s)', (752183,company.id))
            if not self.env.cr.fetchone()[0]:
                continue
            job = candidate.with_context(allowed_company_ids=[company.id]).with_company(company)
            job.invalidate_recordset(['state','document_ids','processed_ids'])
            if job.state != 'queued':
                continue
            documents = job.document_ids
            documents.invalidate_recordset(['state','attempts'])
            if any(d.company_id != company for d in documents):
                job.write({'state':'paused','message':_('Inconsistencia de compañía; revise el lote.')})
                continue
            todo = (documents - job.processed_ids).filtered(lambda d:d.state != 'done' and d.attempts < 10)
            for doc in todo[:remaining]:
                if time.monotonic() - start > 30:
                    break
                outcome = doc._fetch_one(company)
                remaining -= 1
                job.write({'processed_ids':[(4,doc.id)], 'message':_('Último intento: %s — %s') % (doc.series, outcome)})
                if outcome == 'unavailable':
                    job.write({'state':'paused','message':_('Servicio SRI no disponible. Revise la conexión y reanude manualmente.')})
                    break
            if job.state == 'queued' and not (documents - job.processed_ids).filtered(lambda d:d.state != 'done' and d.attempts < 10):
                job.write({'state':'finished','message':_('Lote finalizado. Revise los errores y pendientes antes de reintentar.')})

    def action_open_documents(self):
        self._scope()
        action = active_action(self.env)
        action['domain'] = [('id','in',self.document_ids.ids),('company_id','=',self.company_id.id)]
        return action

    def action_export(self):
        company = self._scope()
        lock_company(self.env, company)
        docs = self.document_ids.with_context(bin_size=False)
        stream = io.BytesIO()
        size = 0
        index = io.StringIO(newline='')
        writer = csv.writer(index, delimiter='\t')
        writer.writerow(['CLAVE_ACCESO','TIPO','EMISION','ESTADO_XML','ORIGEN'])
        with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            for doc in docs:
                writer.writerow([doc.key,doc.kind,doc.issue_date,doc.state,doc.source or ''])
                if doc.state != 'done' or not doc.xml_data:
                    continue
                raw = base64.b64decode(doc.xml_data)
                size += len(raw)
                if size > MAX_ZIP:
                    raise UserError(_('El ZIP supera 25 MB de XML sin comprimir. Use períodos más pequeños.'))
                archive.writestr(doc.key+'.xml', raw)
            if self.output == 'xml_index':
                archive.writestr('indice_local_NO_OFICIAL.txt',index.getvalue().encode('utf-8-sig'))
        if not size:
            raise UserError(_('Todavía no hay XML archivados para exportar.'))
        export = self.env['kisma.sri.import.export'].create({'filename':'SRI_lote_%s.zip' % self.id,'payload':base64.b64encode(stream.getvalue())})
        return {'type':'ir.actions.act_window','name':_('Descargar ZIP'),'res_model':export._name,'res_id':export.id,'view_mode':'form','target':'new'}


class DownloadExport(models.TransientModel):
    _name = 'kisma.sri.import.export'
    _description = 'Exportación ZIP SRI'
    filename = fields.Char(readonly=True)
    payload = fields.Binary('ZIP', attachment=False, readonly=True)
