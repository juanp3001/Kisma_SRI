"""Confirmed product equivalences, isolated by taxpayer company and supplier."""
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from .received import company_guard, lock_company
from ..services.catalog_import import identity_key


class ProductAlias(models.Model):
    _name='kisma.sri.product.alias'
    _description='Equivalencia de producto SRI confirmada'
    _order='confirmed_at desc,id desc'
    _rec_name='description'
    _check_company_auto=True

    company_id=fields.Many2one('res.company',required=True,index=True,readonly=True)
    supplier_vat=fields.Char('RUC proveedor',required=True,index=True,readonly=True)
    identity_key=fields.Char(required=True,index=True,readonly=True)
    source_code=fields.Char('Código proveedor XML',readonly=True)
    source_aux=fields.Char('Código auxiliar XML',readonly=True)
    description=fields.Char('Descripción del proveedor',required=True,readonly=True)
    product_id=fields.Many2one('product.product','Producto Odoo',required=True,ondelete='restrict',check_company=True,readonly=True)
    confirmed_uom_id=fields.Many2one('uom.uom','Unidad confirmada',required=True,readonly=True,ondelete='restrict')
    document_id=fields.Many2one('kisma.sri.import.document','Último comprobante',check_company=True,readonly=True,ondelete='set null')
    confirmed_by=fields.Many2one('res.users','Confirmado por',readonly=True)
    confirmed_at=fields.Datetime('Última confirmación',readonly=True)
    active=fields.Boolean(default=True,index=True,readonly=True)
    _sql_constraints=[('company_supplier_identity_unique','unique(company_id,supplier_vat,identity_key)',
                       'Ya existe una equivalencia para este proveedor, código y descripción.')]

    @api.model
    def _find_exact(self, company, vat, item, include_archived=False):
        if company!=company_guard(self.env):
            raise AccessError(_('Compañía incompatible.'))
        return self.with_context(active_test=not include_archived).search([
            ('company_id','=',company.id),('supplier_vat','=',vat),
            ('identity_key','=',identity_key(item.code,item.auxiliary,item.description))],limit=1)

    @api.model
    def _suggest(self, company, vat, item):
        exact=self._find_exact(company,vat,item)
        products=self.env['product.product']
        if not exact:
            return products.browse()
        product=products.search([('id','=',exact.product_id.id),('active','=',True),('purchase_ok','=',True),
                                 '|',('company_id','=',False),('company_id','=',company.id)],limit=1)
        # Changed UOM requires a fresh operator confirmation, not an automatic suggestion.
        return product if product and product.uom_id==exact.confirmed_uom_id else products.browse()

    @api.model
    def _remember(self, doc, item, product, replace=False):
        company=doc._scope()
        if doc.kind!='01' or doc.state!='done' or not product or not product.active or not product.purchase_ok or product.company_id.id not in (False,company.id):
            raise UserError(_('No se puede guardar esta equivalencia.'))
        product.check_access('read')
        lock_company(self.env,company)
        previous=self._find_exact(company,doc.emitter,item,include_archived=True)
        if previous and (previous.product_id!=product or previous.confirmed_uom_id!=product.uom_id) and not replace:
            raise UserError(_('La línea %s tiene una equivalencia anterior distinta. Confirme expresamente su sustitución.') % item.index)
        vals={'company_id':company.id,'supplier_vat':doc.emitter,
              'identity_key':identity_key(item.code,item.auxiliary,item.description),
              'source_code':item.code,'source_aux':item.auxiliary,'description':item.description,
              'product_id':product.id,'confirmed_uom_id':product.uom_id.id,'document_id':doc.id,
              'confirmed_by':self.env.uid,'confirmed_at':fields.Datetime.now(),'active':True}
        # The user can review aliases, but only a confirmed import writes them.
        if previous:
            previous.sudo().write(vals)
        else:
            self.sudo().create(vals)

    def action_archive_alias(self):
        company=company_guard(self.env)
        self.check_access('read')
        if any(r.company_id!=company for r in self):
            raise AccessError(_('Seleccione la compañía correspondiente.'))
        lock_company(self.env,company)
        self.sudo().write({'active':False})
        return {'type':'ir.actions.client','tag':'reload'}
