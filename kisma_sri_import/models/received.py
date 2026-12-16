import base64
import binascii
import hashlib
from odoo import fields, models, _
from odoo.exceptions import AccessError, UserError
from ..services import engine, portal_contract

TYPES = [('01','Factura'),('03','Liquidación de compra recibida'),('04','Nota de crédito'),('05','Nota de débito'),('07','Retención recibida')]

def company_guard(env):
    if not env.user.has_group('account.group_account_manager'):
        raise AccessError(_('Se requiere acceso de administrador de facturación/contabilidad.'))
    return env.company

def lock_company(env, company):
    env.cr.execute('SELECT pg_try_advisory_xact_lock(%s, %s)', (752183, company.id))
    if not env.cr.fetchone()[0]:
        raise UserError(_('Ya existe una operación SRI en esta compañía. Intente después.'))

def active_action(env):
    action = env.ref('kisma_sri_import.action_received').read()[0]
    action['domain'] = [('company_id', '=', env.company.id)]
    return action

class Received(models.Model):
    _name = 'kisma.sri.import.document'
    _description = 'Comprobante recibido SRI'
    _rec_name = 'series'
    _order = 'issue_date desc, id desc'
    _check_company_auto = True
    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True)
    key = fields.Char('Clave de acceso', required=True, index=True, readonly=True)
    recipient = fields.Char('Identificación receptora', readonly=True)
    emitter = fields.Char('RUC emisor', readonly=True)
    series = fields.Char('Comprobante', readonly=True)
    kind = fields.Selection(TYPES, string='Tipo', readonly=True)
    issue_date = fields.Date('Emisión', readonly=True, index=True)
    authorization_text = fields.Char('Autorización (hora informada)', readonly=True)
    state = fields.Selection([('pending','Pendiente'),('done','XML archivado'),('error','Error')], default='pending', required=True, readonly=True, index=True)
    source = fields.Selection([('local','Archivo cargado'),('sri','Servicio de autorización SRI'),('portal','Portal SRI')], string='Origen XML', readonly=True)
    xml_data = fields.Binary('XML autorizado', attachment=True, readonly=True)
    xml_filename = fields.Char(readonly=True)
    checksum = fields.Char('SHA-256', readonly=True)
    attempts = fields.Integer('Intentos', readonly=True)
    last_error = fields.Char('Último resultado', readonly=True)
    last_attempt = fields.Datetime('Último intento', readonly=True)
    ride_data = fields.Binary('RIDE PDF', attachment=True, readonly=True)
    ride_filename = fields.Char(readonly=True)
    ride_checksum = fields.Char('SHA-256 RIDE', readonly=True)
    ride_verified = fields.Boolean('Clave RIDE verificada', readonly=True)
    move_id = fields.Many2one('account.move', 'Documento contable', readonly=True, check_company=True, ondelete='set null')
    match_state = fields.Selection([('pending','Pendiente'),('linked','Vinculado'),('review','Revisión')], default='pending', readonly=True)
    _sql_constraints = [('company_key_unique','unique(company_id,key)','La clave ya existe en esta compañía.')]

    def _scope(self):
        company = company_guard(self.env)
        self.check_access('read')
        if any(r.company_id != company for r in self):
            raise AccessError(_('Seleccione la compañía correspondiente.'))
        return company

    def _store(self, raw, source, meta):
        self.ensure_one()
        self.sudo().write(dict(meta, xml_data=base64.b64encode(raw), xml_filename=self.key+'.xml', checksum=hashlib.sha256(raw).hexdigest(), source=source, state='done', last_error=False))

    def _fetch_one(self, company):
        self.ensure_one()
        if self.company_id != company:
            raise AccessError(_('Compañía incompatible.'))
        if self.state == 'done':
            return 'skipped'
        if self.attempts >= 10:
            return 'limit'
        self.sudo().write({'attempts': self.attempts + 1, 'last_attempt': fields.Datetime.now()})
        try:
            allowed = engine.allowed_ids(company.vat, include_cedula=True)
            if self.recipient not in allowed:
                raise engine.Invalid('La identificación ya no corresponde a la compañía.')
            raw = engine.fetch(self.key, {self.recipient})
            meta = engine.validate(raw, {self.recipient}, self.key)
            self._store(raw, 'sri', meta)
            return 'done'
        except engine.Unavailable as exc:
            self.sudo().write({'state':'error','last_error':str(exc)})
            return 'unavailable'
        except engine.Invalid as exc:
            self.sudo().write({'state':'error','last_error':str(exc)})
            return 'error'

    def action_fetch(self):
        company = self._scope()
        if len(self) > 3:
            raise UserError(_('Seleccione hasta tres comprobantes por intento.'))
        lock_company(self.env, company)
        self.invalidate_recordset(['state','attempts','recipient'])
        done = errors = skipped = 0
        for rec in self:
            outcome = rec._fetch_one(company)
            if outcome == 'done':
                done += 1
            elif outcome == 'skipped':
                skipped += 1
            else:
                errors += 1
                if outcome == 'unavailable':
                    break
        return {'type':'ir.actions.client','tag':'display_notification','params':{'title':_('Recuperación SRI'),'message':_('Archivados: %s | Errores: %s | Ya archivados: %s. Los restantes quedan pendientes.') % (done,errors,skipped),'type':'warning' if errors else 'success','sticky':True,'next':{'type':'ir.actions.client','tag':'reload'}}}

    def _match_portal(self):
        self.ensure_one()
        company = self._scope()
        if self.kind not in ('01','04') or self.state != 'done':
            self.sudo().write({'match_state':'review' if self.kind not in ('01','04') else 'pending'})
            return
        raw = base64.b64decode(self.with_context(bin_size=False).xml_data)
        engine.validate(raw, {self.recipient}, self.key)
        root = engine.parse(raw)
        inner = engine.parse((root.findtext('comprobante') or '').encode('utf-8'))
        section = 'infoFactura' if self.kind == '01' else 'infoNotaCredito'
        amount = portal_contract.decimal_total(engine.val(inner, './'+section+('/importeTotal' if self.kind=='01' else '/valorModificacion')))
        currency = engine.val(inner, './'+section+'/moneda').upper()
        if amount is None or currency not in ('USD','DOLAR','DOLARES','DÓLAR','DÓLARES'):
            self.sudo().write({'match_state':'review'})
            return
        moves = self.env['account.move']
        domain = [('company_id','=',company.id),('move_type','=','in_invoice' if self.kind=='01' else 'in_refund'),
                  ('partner_id.commercial_partner_id.vat','=',self.emitter),('invoice_date','=',self.issue_date),
                  ('currency_id.name','=','USD'),('state','!=','cancel')]
        # Exact reference or known official authorization if that field is installed.
        by_ref = [('ref','=',self.series)]
        for name in ('l10n_ec_authorization_number','l10n_ec_access_key'):
            field = moves._fields.get(name)
            if field and field.type == 'char' and field.store:
                by_ref = ['|', (name,'=',self.key)] + by_ref
        candidates = moves.search(domain+by_ref,limit=51)
        if len(candidates)>50:
            self.sudo().write({'match_state':'review'})
            return
        candidates = candidates.filtered(lambda m:m.currency_id.is_zero(float(amount)-abs(m.amount_total)))
        if len(candidates)!=1 or (self.move_id and self.move_id != candidates):
            self.sudo().write({'match_state':'review' if candidates or self.move_id else 'pending'})
            return
        target = candidates
        self._attach_to_move(target)
        self.sudo().write({'move_id':target.id,'match_state':'linked'})

    def _attach_to_move(self, target):
        self.ensure_one()
        company = self._scope()
        if len(target) != 1 or target.company_id != company:
            raise AccessError(_('Documento contable incompatible.'))
        target.check_access('write')
        attach = self.env['ir.attachment']
        for suffix, field, mime in [('xml','xml_data','application/xml'),('pdf','ride_data','application/pdf')]:
            if suffix=='pdf' and not self.ride_verified:
                continue  # no automatic accounting attachment for unchecked v0.5 PDFs
            payload = self.with_context(bin_size=False)[field]
            if not payload:
                continue
            data = base64.b64decode(payload)
            name = self.key+'.'+suffix
            existing = attach.search([('res_model','=','account.move'),('res_id','=',target.id),('name','=',name),('res_field','=',False)])
            digest = hashlib.sha1(data).hexdigest()
            if existing:
                if any(a.checksum!=digest for a in existing):
                    raise UserError(_('Adjunto existente diferente; revisión requerida.'))
                continue
            # Also avoid a duplicate file already attached under another name.
            if not attach.search_count([('res_model','=','account.move'),('res_id','=',target.id),('checksum','=',digest),('res_field','=',False)],limit=1):
                attach.create({'name':name,'res_model':'account.move','res_id':target.id,'type':'binary',
                               'datas':payload,'mimetype':mime,'company_id':company.id,'public':False})


    def action_prepare_catalog(self):
        self.ensure_one()
        self._scope()
        return self.env['kisma.sri.catalog.review']._prepare_catalog(self)

    def action_review_bill(self):
        self.ensure_one()
        self._scope()
        return self.env['kisma.sri.bill.review']._prepare_review(self)

    def action_match_portal(self):
        company = self._scope()
        if len(self)>10:
            raise UserError(_('Seleccione hasta diez comprobantes.'))
        lock_company(self.env,company)
        for doc in self:
            try:
                with self.env.cr.savepoint():
                    doc._match_portal()
            except (AccessError, UserError, engine.Invalid):
                doc.sudo().write({'match_state':'review'})
        return active_action(self.env)

    def action_find_bills(self):
        self.ensure_one()
        company = self._scope()
        if self.kind not in ('01','04'):
            raise UserError(_('Este tipo requiere revisión contable específica.'))
        return {'type':'ir.actions.act_window','name':_('Facturas relacionadas (coincidencia exacta)'),'res_model':'account.move','view_mode':'list,form','domain':[('company_id','=',company.id),('move_type','=','in_invoice' if self.kind=='01' else 'in_refund'),('partner_id.vat','=',self.emitter),('ref','=',self.series)]}

class Intake(models.TransientModel):
    _name = 'kisma.sri.import.intake'
    _description = 'Cargar comprobantes SRI'
    kind = fields.Selection([('txt','Reporte TXT del SRI'),('xml','XML autorizado descargado')], default='txt', required=True)
    payload = fields.Binary('Archivo', attachment=False)
    filename = fields.Char('Nombre')
    allow_cedula = fields.Boolean('Incluir cédula del mismo titular (persona natural)', help='Confirme que el RUC de la compañía y la cédula pertenecen a la misma persona. Solo se acepta la cédula derivada de un RUC natural válido terminado en 001.')
    result = fields.Text('Resultado', readonly=True)

    def action_load(self):
        self.ensure_one()
        self.check_access('read')
        company = company_guard(self.env)
        lock_company(self.env, company)
        try:
            payload = self.with_context(bin_size=False).payload
            if not payload or len(payload) > 14 * 1024 * 1024:
                raise engine.Invalid('Archivo vacío o demasiado grande.')
            raw = base64.b64decode(payload, validate=True)
            ids = engine.allowed_ids(company.vat, self.allow_cedula)
            if self.kind == 'txt':
                records, rejected, duplicates = engine.read_index(raw, ids)
            else:
                records, rejected, duplicates = [engine.validate(raw, ids)], [], 0
        except (engine.Invalid, binascii.Error) as exc:
            raise UserError(str(exc)) from None
        model = self.env['kisma.sri.import.document'].sudo()
        existing = {r.key:r for r in model.search([('company_id','=',company.id),('key','in',[m['key'] for m in records])])}
        new = []
        for meta in records:
            rec = existing.get(meta['key'])
            if rec:
                if self.kind == 'xml' and rec.state != 'done':
                    rec._store(raw, 'local', meta)
                else:
                    duplicates += 1
            else:
                new.append(dict(meta, company_id=company.id))
        if new:
            created = model.create(new)
            if self.kind == 'xml':
                created._store(raw, 'local', records[0])
        self.result = _('Nuevos: %s | Duplicados omitidos: %s | Filas rechazadas: %s') % (len(new),duplicates,len(rejected))
        if rejected:
            self.result += '\n' + '\n'.join('Fila %s: %s' % item for item in rejected[:100])
        self.payload = False
        return {'type':'ir.actions.act_window','res_model':self._name,'res_id':self.id,'view_mode':'form','target':'new'}

    def action_open_archive(self):
        self.ensure_one()
        self.check_access('read')
        company_guard(self.env)
        return active_action(self.env)
