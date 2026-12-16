"""Read-only audit records for received portal downloads, company scoped."""
from odoo import fields, models

FORMAT_STATES = [('pending','Pendiente'),('downloading','Descargando'),
                 ('stored','Archivado'),('reused','Reutilizado'),
                 ('error','Error'),('off','No solicitado')]

class PortalPage(models.Model):
    _name = 'kisma.sri.portal.page'
    _description = 'Control de página del portal SRI'
    _order = 'window_no, run_no desc, page_no'
    _check_company_auto = True
    job_id = fields.Many2one('kisma.sri.portal.job',required=True,ondelete='cascade',check_company=True,index=True,readonly=True)
    company_id = fields.Many2one('res.company',related='job_id.company_id',store=True,index=True,readonly=True)
    run_no = fields.Integer(required=True,readonly=True)
    window_no = fields.Integer(required=True,readonly=True)
    page_no = fields.Integer(required=True,readonly=True)
    page_total = fields.Integer(readonly=True)
    declared_total = fields.Integer(readonly=True)
    row_count = fields.Integer(readonly=True)
    eligible_count = fields.Integer(readonly=True)
    digest = fields.Char(readonly=True)
    state = fields.Selection([('seen','Identificada'),('done','Completa')],default='seen',required=True,readonly=True)
    _sql_constraints=[('page_unique','unique(job_id,run_no,window_no,page_no)','Página repetida.')]

class PortalItem(models.Model):
    _name = 'kisma.sri.portal.item'
    _description = 'Control de comprobante del portal SRI'
    _order = 'window_no,page_no,id'
    _check_company_auto = True
    job_id=fields.Many2one('kisma.sri.portal.job',required=True,ondelete='cascade',check_company=True,index=True,readonly=True)
    company_id=fields.Many2one('res.company',related='job_id.company_id',store=True,index=True,readonly=True)
    key=fields.Char('Clave de acceso',required=True,index=True,readonly=True)
    kind=fields.Char('Tipo SRI',readonly=True)
    run_no=fields.Integer('Última ejecución observada',readonly=True)
    window_no=fields.Integer(readonly=True)
    page_no=fields.Integer(readonly=True)
    document_id=fields.Many2one('kisma.sri.import.document',check_company=True,ondelete='set null',readonly=True)
    xml_state=fields.Selection(FORMAT_STATES,default='pending',required=True,readonly=True)
    pdf_state=fields.Selection(FORMAT_STATES,default='pending',required=True,readonly=True)
    xml_attempts=fields.Integer(readonly=True)
    pdf_attempts=fields.Integer(readonly=True)
    error_code=fields.Selection([('session','Sesión o verificación'),('portal','Portal o navegación'),
        ('file','Archivo no válido'),('rpc','Comunicación o validación Odoo'),('stop','Detenido')],readonly=True)
    last_event=fields.Datetime(readonly=True)
    _sql_constraints=[('item_unique','unique(job_id,key)','Comprobante repetido en lote.')]
