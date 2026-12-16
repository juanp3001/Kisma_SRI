"""Human-reviewed invoice import. Source amounts always re-read from archive."""
import base64
import hashlib
import binascii

from odoo import api, fields, models, Command, _
from odoo.exceptions import AccessError, UserError
from odoo.osv import expression
from .received import company_guard, lock_company
from ..services import engine, invoice_import as parser, catalog_import

ACCOUNT_TYPES = ('expense','expense_direct_cost','expense_depreciation','asset_current',
                 'asset_non_current','asset_fixed','asset_prepayments')


class AccountMove(models.Model):
    _inherit = 'account.move'

    kisma_sri_import_key = fields.Char('Clave SRI importada', readonly=True, copy=False, index=True)
    _sql_constraints = [('kisma_sri_key_unique','unique(company_id,kisma_sri_import_key)',
                         'Ya existe un movimiento importado con esta clave SRI en la compañía.')]


class BillReview(models.TransientModel):
    _name = 'kisma.sri.bill.review'
    _description = 'Revisión inteligente de factura SRI'
    _check_company_auto = True

    document_id = fields.Many2one('kisma.sri.import.document',required=True,readonly=True,ondelete='cascade',check_company=True)
    company_id = fields.Many2one('res.company',related='document_id.company_id',store=True,readonly=True)
    currency_id = fields.Many2one('res.currency',readonly=True,required=True)
    source_hash = fields.Char(readonly=True,required=True)
    supplier_name = fields.Char('Razón social XML',readonly=True)
    supplier_vat = fields.Char('RUC XML',readonly=True)
    invoice_ref = fields.Char('Número de factura',readonly=True)
    issue_date = fields.Date('Fecha de emisión',readonly=True)
    amount_net = fields.Monetary('Subtotal XML',readonly=True)
    amount_tax = fields.Monetary('IVA XML',readonly=True)
    amount_total = fields.Monetary('Total XML',readonly=True)
    supplier_mode = fields.Selection([('existing','Vincular proveedor existente'),('new','Crear proveedor del XML')],default='existing',required=True)
    partner_id = fields.Many2one('res.partner','Proveedor Odoo',check_company=True)
    supplier_company = fields.Boolean('Es una empresa',default=True)
    partner_hint = fields.Char('Coincidencia de proveedor',readonly=True)
    journal_id = fields.Many2one('account.journal','Diario de compras',check_company=True)
    line_ids = fields.One2many('kisma.sri.bill.review.line','wizard_id',string='Líneas de factura')
    support_stock = fields.Boolean('Inventario disponible',readonly=True)
    rounding_note = fields.Text('Diferencias de redondeo detectadas',readonly=True)
    confirm_rounding = fields.Boolean('Reconozco la diferencia; el total Odoo deberá coincidir con la cabecera XML')
    confirm_review = fields.Boolean('Confirmo productos, unidades, impuestos, cuentas y totales revisados')

    @api.model
    def _read_source(self, doc):
        company = doc._scope()
        if doc.state!='done' or doc.kind!='01' or not doc.checksum:
            raise UserError(_('Se requiere una factura de proveedor con XML autorizado archivado.'))
        try:
            raw = base64.b64decode(doc.with_context(bin_size=False).xml_data or b'',validate=True)
            if hashlib.sha256(raw).hexdigest()!=doc.checksum:
                raise engine.Invalid('El archivo difiere de su checksum.')
            parsed = parser.read_invoice(raw,engine.allowed_ids(company.vat,True),doc.key)
            if any(parsed.meta[k]!=doc[k] for k in ('recipient','emitter','series','kind','issue_date')):
                raise engine.Invalid('La identidad del XML no coincide con su registro.')
            return parsed
        except (engine.Invalid,binascii.Error,TypeError) as exc:
            raise UserError(_('No se puede importar: %s') % str(exc)) from None

    @api.model
    def _partner_matches(self, company, vat):
        # Exact RUC; archived records and other commercial entities require review.
        domain = [('vat','=',vat),'|',('company_id','=',False),('company_id','=',company.id)]
        return self.env['res.partner'].with_context(active_test=False).search(domain,limit=51).mapped('commercial_partner_id')

    @api.model
    def _check_duplicates(self, doc):
        if doc.move_id:
            raise UserError(_('Este comprobante ya está vinculado. Abra el documento existente.'))
        moves=self.env['account.move'].sudo().with_company(doc.company_id)
        domain=[('company_id','=',doc.company_id.id),('move_type','in',['in_invoice','in_refund','in_receipt'])]
        auth=[('kisma_sri_import_key','=',doc.key)]
        for name in ('l10n_ec_authorization_number','l10n_ec_access_key'):
            f=moves._fields.get(name)
            if f and f.type=='char' and f.store:
                auth=expression.OR([auth,[(name,'=',doc.key)]])
        refs=expression.OR([[('ref','=',doc.series)],[('name','=',doc.series)],[('name','=like','% '+doc.series)]])
        match=expression.OR([auth, expression.AND([[('commercial_partner_id.vat','=',doc.emitter)],refs])])
        if moves.search_count(expression.AND([domain,match]),limit=1):
            raise UserError(_('Hay un documento con esta clave o serie/RUC. Revise el existente, incluso si está cancelado.'))

    @api.model
    def _product_scope(self, company):
        return [('purchase_ok','=',True),'|',('company_id','=',False),('company_id','=',company.id)]

    @api.model
    def _suggest_products(self, company, partner, item):
        product=self.env['product.product']
        scope=self._product_scope(company)
        records=product.browse()
        supplier_codes={}
        codes=[v for v in (item.code,item.auxiliary) if v]
        if codes:
            records |= product.search(scope+[('default_code','in',codes)],limit=25)
            if partner:
                try:
                    suppliers=self.env['product.supplierinfo'].search([
                        ('partner_id','=',partner.id),('product_code','in',codes),
                        '|',('company_id','=',False),('company_id','=',company.id)],limit=25)
                    for supplier in suppliers:
                        variants=supplier.product_id or supplier.product_tmpl_id.product_variant_ids
                        if len(variants)==1 and variants.active and variants.purchase_ok and variants.company_id.id in (False,company.id):
                            records|=variants
                            supplier_codes[variants.id]=supplier.product_code
                except AccessError:
                    pass
        words=sorted(set(parser.normalize(item.description).split()),key=lambda x:(-len(x),x))
        for word in [w for w in words if len(w)>=3][:3]:
            records |= product.search(scope+[('name','ilike',word)],limit=25)
        ranked=parser.candidates(item.code,item.description,
             [{'id':p.id,'name':p.name,'code':p.default_code,'supplier_code':supplier_codes.get(p.id)} for p in records],
             item.auxiliary)
        hint=' • '.join('%s/100 %s: %s' % (score,reason,records.browse(pid).display_name) for pid,score,reason in ranked)
        return [x[0] for x in ranked],hint[:1500]

    @api.model
    def _prepare_review(self, doc):
        doc.ensure_one()
        company=doc._scope()
        parsed=self._read_source(doc)
        self._check_duplicates(doc)
        usd=self.env.ref('base.USD')
        if not usd.active:
            raise UserError(_('Active la moneda USD antes de importar.'))
        partners=self._partner_matches(company,parsed.meta['emitter'])
        eligible=partners.filtered(lambda p:p.active and p.vat==parsed.meta['emitter'] and p.company_id.id in (False,company.id))
        partner=eligible if len(partners)==1 and len(eligible)==1 else self.env['res.partner']
        journals=self.env['account.journal'].search([('type','=','purchase'),('company_id','=',company.id)],limit=2)
        if not journals:
            raise UserError(_('Configure un diario de compras para la compañía.'))
        suggested=[]
        alias_model=self.env['kisma.sri.product.alias']
        unit = self.env.ref('uom.product_uom_unit',raise_if_not_found=False)
        for item in parsed.lines:
            ids,hint=self._suggest_products(company,partner,item)
            known=alias_model._suggest(company,doc.emitter,item)
            previous=alias_model._find_exact(company,doc.emitter,item,include_archived=True)
            if known:
                ids=[known.id]+[i for i in ids if i!=known.id]
                hint=_('Equivalencia confirmada: %s') % known.display_name
            elif previous:
                hint=_('Equivalencia anterior requiere revisión. ') + (hint or '')
            tax=self.env['account.tax'].search([
                ('type_tax_use','=','purchase'),('amount_type','=','percent'),('active','=',True),
                ('company_id','=',company.id),('price_include','=',False),('amount','=',float(item.rate))],limit=3)
            # A zero rate may correspond to several distinct fiscal categories;
            # never preselect it. Every line is explicitly reviewed.
            suggested.append(Command.create({
                'index':item.index,'source_code':item.code,'source_aux':item.auxiliary,'description':item.description,
                'quantity':float(item.quantity),'unit_price':float(item.unit_price),'discount_value':float(item.discount),
                'net':float(item.net),'vat_code':item.vat_code,'vat_rate':float(item.rate),'vat_amount':float(item.tax),
                'candidate_ids':[Command.set(ids[:5])],'hint':hint or _('Sin coincidencias sugeridas'),
                'previous_alias_id':previous.id or False,
                'decision':'existing' if known else 'review',
                'product_id':known.id or (ids[0] if len(ids)==1 else False),
                'tax_id':tax.id if item.rate and len(tax)==1 else False,
                'uom_id':unit.id if unit else False,
            }))
        wizard=self.create({
            'document_id':doc.id,'source_hash':doc.checksum,'currency_id':usd.id,
            'supplier_name':parsed.supplier,'supplier_vat':parsed.meta['emitter'],
            'invoice_ref':parsed.meta['series'],'issue_date':parsed.meta['issue_date'],
            'amount_net':float(parsed.net),'amount_tax':float(parsed.tax),'amount_total':float(parsed.total),
            'rounding_note':'\n'.join(parsed.rounding_notes) or False,
            'partner_id':partner.id or False,'partner_hint':_('Proveedor exacto') if partner else
                 (_('Hay coincidencias; revise registros activos y archivados.') if partners else _('Sin proveedor por RUC. Puede crearlo.')),
            'supplier_mode':'existing' if partners else 'new',
            'journal_id':journals.id if len(journals)==1 else False,
            'support_stock':'is_storable' in self.env['product.product']._fields,
            'line_ids':suggested,
        })
        return {'type':'ir.actions.act_window','name':_('Revisar factura SRI'),'res_model':self._name,
                'res_id':wizard.id,'view_mode':'form','target':'current'}

    def _supplier(self, parsed, company):
        vat=parsed.meta['emitter']
        matches=self._partner_matches(company,vat)
        if self.supplier_mode=='existing':
            partner=self.partner_id
            if not partner or partner not in matches or not partner.active or partner.vat!=vat or partner.company_id.id not in (False,company.id):
                raise UserError(_('Seleccione un proveedor comercial activo con el RUC exacto del XML.'))
            partner.check_access('read')
            return partner
        if self.supplier_mode!='new' or matches or self.env['res.partner'].sudo().with_context(active_test=False).search_count([('vat','=',vat),'|',('company_id','=',False),('company_id','=',company.id)],limit=1):
            raise UserError(_('Ya existe un proveedor con el RUC del XML; revíselo antes de crear otro.'))
        partner_model=self.env['res.partner']
        vals={'name':parsed.supplier,'vat':vat,'country_id':self.env.ref('base.ec').id,
              'company_id':company.id,'is_company':self.supplier_company,'street':parsed.address or False,
              'supplier_rank':1}
        if 'l10n_latam_identification_type_id' in partner_model._fields:
            ruc=self.env.ref('l10n_ec.ec_ruc',raise_if_not_found=False)
            if not ruc:
                raise UserError(_('Configure el tipo de identificación RUC en la localización instalada.'))
            vals['l10n_latam_identification_type_id']=ruc.id
        return partner_model.create(vals)

    def action_create_draft(self):
        self.ensure_one()
        self.check_access('read')
        company=company_guard(self.env)
        doc=self.document_id
        if not doc or doc._scope()!=company:
            raise AccessError(_('Compañía incompatible.'))
        lock_company(self.env,company)
        doc.invalidate_recordset(['state','move_id','checksum'])
        self._check_duplicates(doc)
        parsed=self._read_source(doc)
        if not self.confirm_review or self.source_hash!=doc.checksum:
            raise UserError(_('Confirme la revisión y recargue el asistente si cambió el archivo.'))
        if parsed.rounding_notes and not self.confirm_rounding:
            raise UserError(_('Confirme que revisó las diferencias de redondeo.'))
        if self.currency_id!=self.env.ref('base.USD') or not self.currency_id.active:
            raise UserError(_('Moneda no compatible.'))
        journal=self.journal_id
        if not journal or journal.company_id!=company or journal.type!='purchase' or not journal.active:
            raise UserError(_('Seleccione un diario activo de compras de la compañía.'))
        journal.check_access('read')
        rows={line.index:line for line in self.line_ids}
        if len(rows)!=len(self.line_ids) or set(rows)!={x.index for x in parsed.lines}:
            raise UserError(_('Las líneas de revisión no coinciden con el XML. Vuelva a abrir el asistente.'))
        # Everything is inside one savepoint; mismatched totals also roll back new masters.
        with self.env.cr.savepoint():
            partner=self._supplier(parsed,company)
            commands=[]
            approved=[]
            created={}
            for item in parsed.lines:
                row=rows[item.index]
                vals=row._invoice_line(item,company,journal,created)
                commands.append(Command.create(vals))
                approved.append(vals)
            move_model=self.env['account.move'].with_company(company)
            vals={'company_id':company.id,'move_type':'in_invoice','partner_id':partner.id,
                  'journal_id':journal.id,'invoice_date':parsed.meta['issue_date'],'currency_id':self.currency_id.id,
                  'ref':parsed.meta['series'],'kisma_sri_import_key':doc.key,'invoice_line_ids':commands}
            if 'l10n_latam_use_documents' in journal._fields and journal.l10n_latam_use_documents:
                dtype=self.env.ref('l10n_ec.ec_dt_01',raise_if_not_found=False)
                if not dtype or 'l10n_latam_document_type_id' not in move_model._fields:
                    raise UserError(_('Revise el tipo de comprobante de la localización instalada.'))
                vals['l10n_latam_document_type_id']=dtype.id
            move=move_model.create(vals)
            if 'l10n_latam_document_number' in move._fields and 'l10n_latam_manual_document_number' in move._fields and move.l10n_latam_manual_document_number:
                move.l10n_latam_document_number=parsed.meta['series']
            # Read computed totals and actual selected line mappings; do not force them.
            if move.state!='draft' or any(parser.cents(actual)!=expected for actual,expected in [
                    (move.amount_untaxed,parsed.net),(move.amount_tax,parsed.tax),(move.amount_total,parsed.total)]):
                raise UserError(_('Los totales calculados por Odoo no coinciden con el XML. No se creó el borrador.'))
            actual_lines=move.invoice_line_ids.filtered(lambda l:l.display_type=='product').sorted(lambda l:(l.sequence,l.id))
            if len(actual_lines)!=len(parsed.lines):
                raise UserError(_('La localización modificó las líneas de factura. Revisión manual.'))
            tolerance=parser.CENT if parsed.rounding_notes else 0
            alias_model=self.env['kisma.sri.product.alias']
            alias_choices={}
            for line,item,chosen in zip(actual_lines,parsed.lines,approved):
                row=rows[item.index]
                if (line.sequence!=item.index*10 or line.account_id!=row.account_id or line.tax_ids!=row.tax_id
                    or line.product_id.id!=chosen.get('product_id',False)
                    or (line.product_id and line.product_uom_id.id!=chosen.get('product_uom_id'))
                    or abs(line.quantity-float(item.quantity))>0.000001
                    or abs(line.price_unit-float(item.unit_price))>0.000001
                    or abs(parser.cents(line.price_subtotal)-item.net)>tolerance
                    or abs(parser.cents(line.price_total-line.price_subtotal)-item.tax)>tolerance):
                    raise UserError(_('La línea %s no coincide con la cuenta, IVA o importe revisado.') % item.index)
                if line.product_id and row.remember_alias:
                    ident=catalog_import.identity_key(item.code,item.auxiliary,item.description)
                    if ident in alias_choices and alias_choices[ident]!=line.product_id.id:
                        raise UserError(_('Una identidad de producto tiene equivalencias distintas en esta factura.'))
                    alias_choices[ident]=line.product_id.id
                    alias_model._remember(doc,item,line.product_id,replace=row.replace_alias)
            doc._attach_to_move(move)
            doc.sudo().write({'move_id':move.id,'match_state':'linked'})
        return {'type':'ir.actions.act_window','name':_('Factura de proveedor en borrador'),'res_model':'account.move',
                'res_id':move.id,'view_mode':'form','target':'current'}


class BillReviewLine(models.TransientModel):
    _name='kisma.sri.bill.review.line'
    _description='Revisión de línea de factura SRI'
    _order='index,id'
    _check_company_auto=True

    wizard_id=fields.Many2one('kisma.sri.bill.review',required=True,ondelete='cascade')
    company_id=fields.Many2one('res.company',related='wizard_id.company_id',store=True,readonly=True)
    currency_id=fields.Many2one('res.currency',related='wizard_id.currency_id',readonly=True)
    support_stock=fields.Boolean(related='wizard_id.support_stock',readonly=True)
    index=fields.Integer('Línea',readonly=True)
    source_code=fields.Char('Código XML',readonly=True)
    source_aux=fields.Char('Auxiliar XML',readonly=True)
    description=fields.Char('Descripción XML',readonly=True)
    quantity=fields.Float('Cantidad',digits=(16,6),readonly=True)
    unit_price=fields.Float('Precio unitario',digits=(16,6),readonly=True)
    discount_value=fields.Monetary('Descuento',readonly=True)
    net=fields.Monetary('Subtotal',readonly=True)
    vat_code=fields.Char('Código IVA SRI',readonly=True)
    vat_rate=fields.Float('IVA %',digits=(16,4),readonly=True)
    vat_amount=fields.Monetary('IVA valor',readonly=True)
    candidate_ids=fields.Many2many('product.product',string='Candidatos sugeridos',readonly=True)
    hint=fields.Char('Coincidencias (heurística)',readonly=True)
    previous_alias_id=fields.Many2one('kisma.sri.product.alias','Equivalencia anterior',readonly=True,check_company=True)
    previous_product_id=fields.Many2one('product.product',related='previous_alias_id.product_id',readonly=True,string='Producto anteriormente confirmado')
    previous_uom_id=fields.Many2one('uom.uom',related='previous_alias_id.confirmed_uom_id',readonly=True,string='Unidad anteriormente confirmada')
    remember_alias=fields.Boolean('Guardar equivalencia para próximas facturas',default=True)
    replace_alias=fields.Boolean('Confirmo sustituir la equivalencia o unidad anterior')
    decision=fields.Selection([('review','Por revisar'),('existing','Usar existente'),('new','Crear producto'),('expense','Sin producto (gasto)')],required=True,default='review')
    product_id=fields.Many2one('product.product','Producto Odoo',check_company=True)
    product_unit=fields.Many2one('uom.uom',related='product_id.uom_id',readonly=True)
    new_type=fields.Selection([('service','Servicio'),('consu','Bien sin seguimiento'),('stock','Bien con inventario')],string='Tipo del nuevo producto')
    category_id=fields.Many2one('product.category','Categoría')
    uom_id=fields.Many2one('uom.uom','Unidad del nuevo producto')
    tax_id=fields.Many2one('account.tax','IVA de compras',check_company=True)
    account_id=fields.Many2one('account.account','Cuenta contable',check_company=True)

    @api.onchange('product_id')
    def _onchange_product_id(self):
        product=self.product_id.with_company(self.env.company)
        if product:
            account=product.property_account_expense_id or product.categ_id.property_account_expense_categ_id
            if account and self.env.company in account.company_ids and not account.deprecated and account.account_type in ACCOUNT_TYPES:
                self.account_id=account

    def _invoice_line(self,item,company,journal,created):
        self.ensure_one()
        if self.company_id!=company or self.index!=item.index:
            raise AccessError(_('Línea de revisión incompatible.'))
        if self.decision not in ('existing','new','expense'):
            raise UserError(_('Revise el producto de la línea %s.') % item.index)
        tax=self.tax_id
        if (not tax or tax.company_id!=company or not tax.active or tax.type_tax_use!='purchase'
                or tax.amount_type!='percent' or tax.price_include or abs(tax.amount-float(item.rate))>0.000001):
            raise UserError(_('Seleccione un impuesto de compras compatible con el código/tarifa IVA de la línea %s.') % item.index)
        account=self.account_id
        if (not account or company not in account.company_ids or account.deprecated or account.account_type not in ACCOUNT_TYPES
                or (account.currency_id and account.currency_id!=self.currency_id)
                or (account.allowed_journal_ids and journal not in account.allowed_journal_ids)):
            raise UserError(_('Seleccione una cuenta de gasto/costo/activo compatible en la línea %s.') % item.index)
        tax.check_access('read')
        account.check_access('read')
        products=self.env['product.product'].with_company(company)
        product=products.browse()
        if self.decision=='existing':
            product=self.product_id
            if not product or not product.active or not product.purchase_ok or product.company_id.id not in (False,company.id):
                raise UserError(_('Seleccione un producto activo comprable de esta compañía en la línea %s.') % item.index)
            product.check_access('read')
        elif self.decision=='new':
            if not self.new_type or not self.category_id or not self.uom_id or not self.uom_id.active:
                raise UserError(_('Configure tipo, categoría y unidad de medida del nuevo producto en línea %s.') % item.index)
            if self.new_type=='stock' and 'is_storable' not in products._fields:
                raise UserError(_('Inventario no está disponible para crear un bien con seguimiento.'))
            signature=(item.code or '',parser.normalize(item.description))
            identity=(self.new_type,self.category_id.id,self.uom_id.id,account.id,tax.id)
            if signature in created:
                product,previous=created[signature]
                if previous!=identity:
                    raise UserError(_('El mismo nuevo producto tiene configuraciones distintas en el lote.'))
            else:
                domain=['|',('company_id','=',False),('company_id','=',company.id)]
                keys=[x for x in (item.code,item.auxiliary) if x]
                exact=[('name','=',item.description)]
                if keys:
                    exact=expression.OR([exact,[('default_code','in',keys)]])
                if products.sudo().with_context(active_test=False).search_count(expression.AND([domain,exact]),limit=1):
                    raise UserError(_('Ya hay un producto con ese código/nombre (incluso archivado). Vincúlelo o revise la línea %s.') % item.index)
                vals={'name':item.description,'default_code':item.code or False,'company_id':company.id,
                      'type':'service' if self.new_type=='service' else 'consu','sale_ok':False,'purchase_ok':True,
                      'categ_id':self.category_id.id,'uom_id':self.uom_id.id,'uom_po_id':self.uom_id.id,
                      'supplier_taxes_id':[Command.set(tax.ids)],'property_account_expense_id':account.id}
                if 'is_storable' in products._fields:
                    vals['is_storable']=self.new_type=='stock'
                product=products.create(vals)
                created[signature]=(product,identity)
        vals={'sequence':item.index*10,'name':item.description,'quantity':float(item.quantity),
              'price_unit':float(item.unit_price),'discount':float(item.discount_pct),
              'account_id':account.id,'tax_ids':[Command.set(tax.ids)]}
        if product:
            if tax.tax_scope and tax.tax_scope!=product.type:
                raise UserError(_('El alcance del impuesto no corresponde al tipo de producto en línea %s.') % item.index)
            vals.update(product_id=product.id,product_uom_id=product.uom_id.id)
        return vals
