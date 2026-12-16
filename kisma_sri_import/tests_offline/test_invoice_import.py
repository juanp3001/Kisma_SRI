"""Synthetic purchase invoice reading and guardrails. No Odoo or taxpayer data."""
import ast
from decimal import Decimal as D
from pathlib import Path
import unittest
from lxml import etree

from services import engine, invoice_import as p
from test_engine import xml_for, VAT, key_for

ROOT=Path(__file__).resolve().parents[1]

def put(node, values):
    for k,v in values.items():
        etree.SubElement(node,k).text=str(v)

def build(mutator=None):
    wrapper=etree.fromstring(xml_for())
    inner=etree.fromstring(wrapper.findtext('comprobante').encode())
    put(inner.find('infoTributaria'),{'razonSocial':'Proveedor sintético','dirMatriz':'Dirección de ejemplo'})
    info=inner.find('infoFactura')
    put(info,{'totalSinImpuestos':'20.00','totalDescuento':'1.00','importeTotal':'21.50','propina':'0.00','moneda':'DOLAR'})
    summary=etree.SubElement(info,'totalConImpuestos')
    for code,base,value in [('4','10.00','1.50'),('0','10.00','0.00')]:
        put(etree.SubElement(summary,'totalImpuesto'),{'codigo':'2','codigoPorcentaje':code,'baseImponible':base,'valor':value})
    lines=etree.SubElement(inner,'detalles')
    for code,desc,qty,price,discount,rate,tax,percent in [
        ('AB7','Producto sintético 1','2','5.50','1.00','15','1.50','4'),
        ('AB8','Producto sintético 2','1','10.00','0.00','0','0.00','0')]:
        detail=etree.SubElement(lines,'detalle')
        put(detail,{'codigoPrincipal':code,'descripcion':desc,'cantidad':qty,'precioUnitario':price,'descuento':discount,'precioTotalSinImpuesto':'10.00'})
        taxes=etree.SubElement(detail,'impuestos')
        put(etree.SubElement(taxes,'impuesto'),{'codigo':'2','codigoPorcentaje':percent,'tarifa':rate,'baseImponible':'10.00','valor':tax})
    if mutator:
        mutator(inner)
    wrapper.find('comprobante').text=etree.CDATA(etree.tostring(inner,encoding='unicode'))
    return etree.tostring(wrapper,encoding='utf-8')

class InvoiceImport(unittest.TestCase):
    def test_amounts_and_discount(self):
        inv=p.read_invoice(build(),{VAT},key_for())
        self.assertEqual(inv.net,D('20.00'))
        self.assertEqual(inv.tax,D('1.50'))
        self.assertEqual(inv.total,D('21.50'))
        self.assertEqual(len(inv.lines),2)
        self.assertEqual(inv.lines[0].discount_pct,D('100')/D('11'))
        self.assertEqual(inv.lines[1].vat_code,'0')
        self.assertFalse(inv.rounding_notes)

    def test_wrong_recipient_and_type(self):
        with self.assertRaises(engine.Invalid):
            p.read_invoice(build(),{'9999999999999'})
        with self.assertRaises(engine.Invalid):
            p.read_invoice(xml_for('04'),{VAT})

    def test_tax_rounding_detected_without_forcing_amounts(self):
        def adjust(root):
            root.find('./detalles/detalle/impuestos/impuesto/valor').text='1.49'
        inv=p.read_invoice(build(adjust),{VAT})
        self.assertTrue(inv.rounding_notes)
        self.assertEqual(inv.lines[0].tax,D('1.49'))
        self.assertEqual(inv.tax,D('1.50'))
        self.assertEqual(inv.total,D('21.50'))

    def test_header_discrepancy_bounded_and_flagged(self):
        def adjust(root):
            root.find('./infoFactura/totalSinImpuestos').text='20.01'
            root.find('./infoFactura/totalConImpuestos/totalImpuesto/baseImponible').text='10.01'
            root.find('./infoFactura/importeTotal').text='21.51'
        inv=p.read_invoice(build(adjust),{VAT})
        self.assertTrue(inv.rounding_notes)
        self.assertEqual(inv.net,D('20.01'))
        self.assertEqual(sum(x.net for x in inv.lines),D('20.00'))

    def test_reject_large_differences_and_invalid_header(self):
        def adjust(root):
            root.find('./infoFactura/totalSinImpuestos').text='20.20'
            root.find('./infoFactura/totalConImpuestos/totalImpuesto/baseImponible').text='10.20'
            root.find('./infoFactura/importeTotal').text='21.70'
        with self.assertRaises(engine.Invalid):
            p.read_invoice(build(adjust),{VAT})
        with self.assertRaises(engine.Invalid):
            p.read_invoice(build(lambda r:setattr(r.find('./infoFactura/importeTotal'),'text','21.51')),{VAT})

    def test_reject_zero_tax_with_value_and_additional_ice(self):
        with self.assertRaises(engine.Invalid):
            p.read_invoice(build(lambda r:setattr(r.xpath('./detalles/detalle/impuestos/impuesto/valor')[1],'text','0.01')),{VAT})
        with self.assertRaises(engine.Invalid):
            p.read_invoice(build(lambda r:setattr(r.find('./detalles/detalle/impuestos/impuesto/codigo'),'text','3')),{VAT})

    def test_missing_or_nonfinite_price_rejected(self):
        for value in ['NaN','Infinity','-1','9999999999999','1e3']:
            with self.subTest(value=value),self.assertRaises(engine.Invalid):
                p.read_invoice(build(lambda r:setattr(r.find('./detalles/detalle/precioUnitario'),'text',value)),{VAT})

    def test_non_usd_and_tips_rejected(self):
        for tag,value in [('moneda','EUR'),('propina','0.01')]:
            with self.assertRaises(engine.Invalid):
                p.read_invoice(build(lambda r:setattr(r.find('./infoFactura/'+tag),'text',value)),{VAT})

    def test_supplier_code_then_internal_then_name(self):
        rows=[{'id':1,'name':'Different name','code':'A-1'},{'id':2,'name':'Café molido','code':'other'},
              {'id':3,'name':'Café similar','supplier_code':'A-1'},{'id':4,'name':'unrelated'}]
        ranked=p.candidates('A-1','Cafe molido',rows)
        self.assertEqual([x[0] for x in ranked],[3,1,2])
        self.assertEqual(ranked[0][2],'Código proveedor')

    def test_ties_remain_ambiguous(self):
        rows=[{'id':3,'name':'Arroz','code':'A'},{'id':2,'name':'Arroz','code':'A'}]
        result=p.candidates('A','Arroz',rows)
        self.assertEqual([x[0] for x in result],[2,3])
        self.assertEqual(result[0][1],result[1][1])

class IntegrationGuards(unittest.TestCase):
    def test_import_revalidates_and_stays_draft(self):
        tree=ast.parse((ROOT/'models/bill_review.py').read_text())
        cls=next(c for c in tree.body if isinstance(c,ast.ClassDef) and c.name=='BillReview')
        action=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='action_create_draft')
        source=ast.unparse(action)
        for check in ('lock_company','_check_duplicates','_read_source','confirm_review','confirm_rounding','savepoint','move.amount_total','_attach_to_move','move.state'):
            self.assertIn(check,source)
        for unsafe in ('action_post','button_validate','stock.quant','sudo().create'):
            self.assertNotIn(unsafe,source)

    def test_unique_key_and_explicit_new_inventory_type(self):
        source=(ROOT/'models/bill_review.py').read_text()
        self.assertIn('unique(company_id,kisma_sri_import_key)',source)
        self.assertIn("vals['is_storable']=self.new_type=='stock'",source)
        self.assertNotIn('qty_available',source)

    def test_review_views_and_archive_button(self):
        view=etree.parse(str(ROOT/'views/bill_review.xml'))
        for field in ['partner_id','line_ids','decision','tax_id','account_id','confirm_review','confirm_rounding']:
            self.assertTrue(view.xpath(f'//field[@name="{field}"]'))
        root=etree.parse(str(ROOT/'views/received.xml'))
        action=root.xpath('//button[@name="action_review_bill"]')[0]
        self.assertIn("kind != '01'",action.get('invisible'))
        self.assertIn('move_id',action.get('invisible'))

    def test_attachment_uses_current_company(self):
        tree=ast.parse((ROOT/'models/received.py').read_text())
        funcs=[f for c in tree.body if isinstance(c,ast.ClassDef) for f in c.body if isinstance(f,ast.FunctionDef)]
        func=next(f for f in funcs if f.name=='_attach_to_move')
        self.assertIn('company = self._scope()',ast.unparse(func))
        self.assertIn('ride_verified',ast.unparse(func))
