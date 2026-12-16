"""Prepare product masters without accounting moves, PO or stock operations."""
import base64
import binascii
import hashlib
import math

from odoo import api, fields, models, Command, _
from odoo.exceptions import AccessError, UserError
from odoo.osv import expression
from .received import company_guard, lock_company
from ..services import engine, catalog_import

PRODUCT_KINDS=[('service','Servicio'),('consu','Bien sin seguimiento'),('stock','Bien con inventario')]


class CatalogReview(models.TransientModel):
    _name='kisma.sri.catalog.review'
    _description='Preparación de productos desde SRI'
    _check_company_auto=True

    document_id=fields.Many2one('kisma.sri.import.document',required=True,readonly=True,check_company=True,ondelete='cascade')
    company_id=fields.Many2one('res.company',related='document_id.company_id',store=True,readonly=True)
    currency_id=fields.Many2one('res.currency',related='company_id.currency_id',readonly=True)
    source_hash=fields.Char(required=True,readonly=True)
    supplier_name=fields.Char('Proveedor XML',readonly=True)
    supplier_vat=fields.Char('RUC proveedor',readonly=True)
    source_currency=fields.Char('Moneda XML',readonly=True)
    support_stock=fields.Boolean('Inventario instalado',readonly=True)
    line_ids=fields.One2many('kisma.sri.catalog.line','wizard_id',string='Productos del XML')
    batch_type=fields.Selection(PRODUCT_KINDS,string='Tipo para los nuevos')
    batch_category_id=fields.Many2one('product.category','Categoría para los nuevos')
    batch_uom_id=fields.Many2one('uom.uom','Unidad para los nuevos')
    confirm_review=fields.Boolean('Confirmo equivalencias, códigos, unidades, tipos y configuración de los productos')
    state=fields.Selection([('review','En revisión'),('done','Aplicado')],default='review',required=True,readonly=True)
    result_ids=fields.Many2many('product.product',string='Productos preparados',readonly=True,check_company=True)
    created_count=fields.Integer('Creados',readonly=True)
    reused_count=fields.Integer('Vinculados',readonly=True)
    skipped_count=fields.Integer('Líneas omitidas',readonly=True)

    @api.model
    def _read_source(self,doc):
        company=doc._scope()
        if doc.kind!='01' or doc.state!='done' or not doc.checksum:
            raise UserError(_('Seleccione una factura XML autorizada y archivada.'))
        try:
            raw=base64.b64decode(doc.with_context(bin_size=False).xml_data or b'',validate=True)
            if hashlib.sha256(raw).hexdigest()!=doc.checksum:
                raise engine.Invalid('El XML archivado cambió.')
            parsed=catalog_import.read_catalog(raw,engine.allowed_ids(company.vat,True),doc.key)
            if any(parsed.meta[k]!=doc[k] for k in ('recipient','emitter','series','kind','issue_date')):
                raise engine.Invalid('La identidad del XML no coincide con su registro.')
            return parsed
        except (engine.Invalid,binascii.Error,TypeError) as exc:
            raise UserError(_('No se puede preparar productos: %s') % str(exc)) from None

    @api.model
    def _prepare_catalog(self,doc):
        doc.ensure_one()
        company=doc._scope()
        parsed=self._read_source(doc)
        bill=self.env['kisma.sri.bill.review']
        alias=self.env['kisma.sri.product.alias']
        matches=bill._partner_matches(company,doc.emitter).filtered(lambda p:p.active and p.vat==doc.emitter)
        partner=matches if len(matches)==1 else self.env['res.partner']
        unit=self.env.ref('uom.product_uom_unit',raise_if_not_found=False)
        rows=[]
        for item in parsed.lines:
            known=alias._suggest(company,doc.emitter,item)
            previous=alias._find_exact(company,doc.emitter,item,include_archived=True)
            ids,hint=bill._suggest_products(company,partner,item)
            if known:
                ids=[known.id]+[i for i in ids if i!=known.id]
                hint=_('Equivalencia confirmada: %s') % known.display_name
            elif previous:
                hint=_('Equivalencia anterior requiere nueva revisión. ') + (hint or '')
            available=parsed.is_usd and company.currency_id.name=='USD'
            # Cost from the XML is shown in USD only if the company's currency is USD.
            rows.append(Command.create({
                'index':item.index,'source_code':item.code,'source_aux':item.auxiliary,
                'description':item.description,'quantity':float(item.quantity),'unit_price':float(item.unit_price),
                'tax_hint':item.tax_hint,'cost_hint':float(item.net_unit_cost) if available else 0,
                'cost_available':available,'cost':float(item.net_unit_cost) if available else 0,
                'candidate_ids':[Command.set(ids[:5])],'hint':hint or _('Sin coincidencias sugeridas'),
                'previous_alias_id':previous.id or False,
                'product_id':known.id or (ids[0] if len(ids)==1 else False),
                'decision':'existing' if known else 'review',
                'new_name':' '.join(item.description.split()) if len(' '.join(item.description.split()))<=250 else False,'new_code':item.code,
                'uom_id':unit.id if unit else False,
            }))
        wizard=self.create({'document_id':doc.id,'source_hash':doc.checksum,'supplier_name':parsed.supplier,
            'supplier_vat':doc.emitter,'source_currency':parsed.currency,'support_stock':'is_storable' in self.env['product.product']._fields,
            'line_ids':rows,'batch_uom_id':unit.id if unit else False})
        return wizard._open()

    def _open(self):
        return {'type':'ir.actions.act_window','name':_('Preparar productos SRI'),'res_model':self._name,'res_id':self.id,'view_mode':'form','target':'current'}

    def _editable(self):
        self.ensure_one()
        self.check_access('write')
        company=company_guard(self.env)
        if not self.document_id or self.document_id._scope()!=company:
            raise AccessError(_('Compañía incompatible.'))
        if self.state!='review':
            raise UserError(_('La preparación de productos ya fue aplicada.'))
        return company

    def action_mark_new(self):
        self._editable()
        self.line_ids.filtered(lambda l:l.decision=='review' and not l.candidate_ids and not l.previous_alias_id).write({'decision':'new'})
        self.confirm_review=False
        return self._open()

    def action_apply_defaults(self):
        self._editable()
        if not self.batch_type or not self.batch_category_id or not self.batch_uom_id:
            raise UserError(_('Seleccione tipo, categoría y unidad para los nuevos productos.'))
        if self.batch_type=='stock' and 'is_storable' not in self.env['product.product']._fields:
            raise UserError(_('Instale Inventario para crear bienes con seguimiento.'))
        self.line_ids.filtered(lambda l:l.decision=='new').write({'new_type':self.batch_type,
                'category_id':self.batch_category_id.id,'uom_id':self.batch_uom_id.id})
        self.confirm_review=False
        return self._open()

    def action_apply_catalog(self):
        company=self._editable()
        doc=self.document_id
        lock_company(self.env,company)
        self.invalidate_recordset(['state','confirm_review'])
        if self.state!='review':
            raise UserError(_('Este asistente ya fue aplicado.'))
        doc.invalidate_recordset(['state','checksum'])
        parsed=self._read_source(doc)
        if not self.confirm_review or self.source_hash!=doc.checksum:
            raise UserError(_('Confirme la revisión y reabra el asistente si cambió el XML.'))
        rows={r.index:r for r in self.line_ids}
        if len(rows)!=len(self.line_ids) or set(rows)!={i.index for i in parsed.lines}:
            raise UserError(_('Las líneas no corresponden al XML. Vuelva a abrir el asistente.'))
        aliases=self.env['kisma.sri.product.alias']
        products=self.env['product.product'].with_company(company)
        created={}
        linked=set()
        result=products.browse()
        skipped=0
        # Product/master writes and equivalences all succeed or roll back together.
        with self.env.cr.savepoint():
            # First process and validate every selection. No duplicate identities
            # may point to different products within this same confirmation.
            identities={}
            for item in parsed.lines:
                line=rows[item.index]
                if line.company_id!=company:
                    raise AccessError(_('Línea de otra compañía.'))
                if line.decision=='skip':
                    skipped+=1
                    continue
                if line.decision=='existing':
                    product=line.product_id
                    if not product or not product.active or not product.purchase_ok or product.company_id.id not in (False,company.id):
                        raise UserError(_('Seleccione un producto activo de la compañía, línea %s.') % item.index)
                    product.check_access('read')
                    linked.add(product.id)
                elif line.decision=='new':
                    product=line._create_product(item,company,created)
                else:
                    raise UserError(_('Revise u omita la línea %s.') % item.index)
                ident=catalog_import.identity_key(item.code,item.auxiliary,item.description)
                if ident in identities and identities[ident]!=product.id:
                    raise UserError(_('La misma identidad del proveedor tiene dos productos elegidos.'))
                identities[ident]=product.id
                if line.remember_alias:
                    aliases._remember(doc,item,product,replace=line.replace_alias)
                result|=product
            if not result:
                raise UserError(_('Seleccione al menos un producto para preparar.'))
            new_ids={entry[0].id for entry in created.values()}
            self.write({'state':'done','result_ids':[Command.set(result.ids)],
                        'created_count':len(new_ids),'reused_count':len(linked-new_ids),'skipped_count':skipped})
        return self._open()

    def action_open_products(self):
        self.ensure_one()
        self.check_access('read')
        company=company_guard(self.env)
        if self.company_id!=company or self.state!='done':
            raise AccessError(_('Preparación incompatible.'))
        return {'type':'ir.actions.act_window','name':_('Productos preparados'),'res_model':'product.product',
                'view_mode':'list,form','domain':[('id','in',self.result_ids.ids),'|',('company_id','=',False),('company_id','=',company.id)]}


class CatalogLine(models.TransientModel):
    _name='kisma.sri.catalog.line'
    _description='Revisión de producto SRI'
    _order='index,id'
    _check_company_auto=True

    wizard_id=fields.Many2one('kisma.sri.catalog.review',required=True,ondelete='cascade')
    company_id=fields.Many2one('res.company',related='wizard_id.company_id',store=True,readonly=True)
    support_stock=fields.Boolean(related='wizard_id.support_stock',readonly=True)
    currency_id=fields.Many2one('res.currency',related='wizard_id.currency_id',readonly=True)
    index=fields.Integer('Línea',readonly=True)
    source_code=fields.Char('Código XML',readonly=True)
    source_aux=fields.Char('Auxiliar XML',readonly=True)
    description=fields.Char('Nombre XML',readonly=True)
    quantity=fields.Float('Cantidad XML',digits=(16,6),readonly=True)
    unit_price=fields.Float('Precio unitario XML',digits=(16,6),readonly=True)
    tax_hint=fields.Char('Referencia fiscal XML',readonly=True)
    cost_hint=fields.Float('Costo neto unitario referencial',digits=(16,6),readonly=True)
    cost_available=fields.Boolean('Costo XML comparable con moneda compañía',readonly=True)
    candidate_ids=fields.Many2many('product.product',string='Coincidencias',readonly=True)
    hint=fields.Char('Sugerencias',readonly=True)
    previous_alias_id=fields.Many2one('kisma.sri.product.alias','Equivalencia anterior',readonly=True,check_company=True)
    previous_product_id=fields.Many2one('product.product',related='previous_alias_id.product_id',readonly=True,string='Producto anteriormente confirmado')
    previous_uom_id=fields.Many2one('uom.uom',related='previous_alias_id.confirmed_uom_id',readonly=True,string='Unidad anteriormente confirmada')
    decision=fields.Selection([('review','Por revisar'),('existing','Usar existente'),('new','Crear producto'),('skip','Omitir')],default='review',required=True)
    product_id=fields.Many2one('product.product','Producto existente',check_company=True)
    product_unit=fields.Many2one('uom.uom',related='product_id.uom_id',readonly=True)
    remember_alias=fields.Boolean('Guardar equivalencia para próximas facturas',default=True)
    replace_alias=fields.Boolean('Confirmo sustituir la equivalencia o unidad anterior')

    new_name=fields.Char('Nombre nuevo')
    new_code=fields.Char('Referencia interna nueva')
    barcode=fields.Char('Código de barras (opcional)')
    new_type=fields.Selection(PRODUCT_KINDS,string='Tipo de producto nuevo')
    category_id=fields.Many2one('product.category','Categoría')
    uom_id=fields.Many2one('uom.uom','Unidad de medida')
    set_cost=fields.Boolean('Guardar costo inicial')
    cost=fields.Float('Costo inicial (moneda compañía)',digits=(16,6))
    sale_ok=fields.Boolean('Disponible para venta')
    sale_price=fields.Float('Precio de venta',digits=(16,6))
    purchase_tax_id=fields.Many2one('account.tax','Impuesto habitual de compras',check_company=True)
    sale_tax_id=fields.Many2one('account.tax','Impuesto habitual de ventas',check_company=True)

    def _tax_ok(self,tax,kind,company,product_type):
        if not tax:
            return
        if (not tax.active or tax.company_id!=company or tax.type_tax_use!=kind
                or (tax.tax_scope and tax.tax_scope!=product_type)):
            raise UserError(_('Impuesto de %s incompatible en línea %s.') % (kind,self.index))
        tax.check_access('read')

    def _create_product(self,item,company,created):
        self.ensure_one()
        products=self.env['product.product'].with_company(company)
        try:
            name=catalog_import.normalized_new_name(self.new_name)
            code=catalog_import.clean_identifier(self.new_code)
            barcode=catalog_import.clean_identifier(self.barcode,128)
        except engine.Invalid as exc:
            raise UserError(str(exc)) from None
        if not self.new_type or not self.category_id or not self.uom_id or not self.uom_id.active:
            raise UserError(_('Configure tipo, categoría y unidad en línea %s.') % item.index)
        self.category_id.check_access('read')
        self.uom_id.check_access('read')
        if self.new_type=='stock' and 'is_storable' not in products._fields:
            raise UserError(_('Inventario no está disponible; revise el tipo de producto.'))
        if self.set_cost and (not math.isfinite(self.cost) or not 0<=self.cost<=1e12):
            raise UserError(_('Costo inicial inválido.'))
        if self.sale_ok and (not self.sale_tax_id or not math.isfinite(self.sale_price) or not 0<self.sale_price<=1e12):
            raise UserError(_('Para habilitar ventas, seleccione impuesto de ventas y precio positivo.'))
        kind='service' if self.new_type=='service' else 'consu'
        self._tax_ok(self.purchase_tax_id,'purchase',company,kind)
        if self.sale_ok:
            self._tax_ok(self.sale_tax_id,'sale',company,kind)
        ident=catalog_import.identity_key(item.code,item.auxiliary,item.description)
        config=(name,code,barcode,self.new_type,self.category_id.id,self.uom_id.id,self.set_cost,
                self.cost if self.set_cost else None,self.sale_ok,self.sale_price if self.sale_ok else None,
                self.purchase_tax_id.id,self.sale_tax_id.id if self.sale_ok else False)
        if ident in created:
            product,prior=created[ident]
            if config!=prior:
                raise UserError(_('El mismo producto del XML tiene configuraciones diferentes.'))
            return product
        tests=[[('name','=ilike',catalog_import.escape_like(name))]]
        if code:
            tests.append([('default_code','=ilike',catalog_import.escape_like(code))])
        if barcode:
            tests.append([('barcode','=',barcode)])
        domain=expression.AND([[ '|',('company_id','=',False),('company_id','=',company.id)],expression.OR(tests)])
        if products.sudo().with_context(active_test=False).search_count(domain,limit=1):
            raise UserError(_('Nombre, referencia o código de barras ya usado (incluso archivado). Revise línea %s.') % item.index)
        vals={'name':name,'default_code':code or False,'barcode':barcode or False,'company_id':company.id,
              'type':kind,'purchase_ok':True,'sale_ok':self.sale_ok,'categ_id':self.category_id.id,
              'uom_id':self.uom_id.id,'uom_po_id':self.uom_id.id,'list_price':self.sale_price if self.sale_ok else 0,
              'supplier_taxes_id':[Command.set(self.purchase_tax_id.ids)],
              'taxes_id':[Command.set(self.sale_tax_id.ids if self.sale_ok else [])]}
        if self.set_cost:
            vals['standard_price']=self.cost
        if 'is_storable' in products._fields:
            vals['is_storable']=self.new_type=='stock'
        product=products.create(vals)
        created[ident]=(product,config)
        return product
