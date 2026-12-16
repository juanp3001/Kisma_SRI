"""Catalog-only parser and persistent equivalence guard checks (no real Odoo)."""
import ast
from pathlib import Path
from decimal import Decimal as D
import unittest
from lxml import etree

from services import catalog_import as c, engine
from test_invoice_import import build
from test_engine import VAT, key_for, xml_for

ROOT=Path(__file__).resolve().parents[1]

class Catalog(unittest.TestCase):
    def test_extract_source_and_cost(self):
        result=c.read_catalog(build(),{VAT},key_for())
        self.assertEqual(len(result.lines),2)
        self.assertEqual(result.lines[0].code,'AB7')
        self.assertEqual(result.lines[0].net_unit_cost,D('5.00'))
        self.assertEqual(result.lines[0].unit_price,D('5.50'))
        self.assertTrue(result.is_usd)

    def test_catalog_does_not_claim_to_validate_totals_or_ice(self):
        def change(root):
            root.find('./infoFactura/importeTotal').text='999.99'
            root.find('./detalles/detalle/impuestos/impuesto/codigo').text='3'
        result=c.read_catalog(build(change),{VAT})
        self.assertEqual(len(result.lines),2)
        self.assertIn('Revisar impuestos',result.lines[0].tax_hint)

    def test_foreign_currency_source_cost_not_usd(self):
        result=c.read_catalog(build(lambda r:setattr(r.find('./infoFactura/moneda'),'text','EUR')),{VAT})
        self.assertFalse(result.is_usd)

    def test_wrong_identity_and_type(self):
        with self.assertRaises(engine.Invalid):
            c.read_catalog(build(),{'9999999999999'})
        with self.assertRaises(engine.Invalid):
            c.read_catalog(xml_for('04'),{VAT})

    def test_reject_invalid_quantities_and_description(self):
        for node,value in [('cantidad','0'),('cantidad','NaN'),('precioUnitario','-1'),('descripcion','')]:
            with self.subTest(node=node,value=value),self.assertRaises(engine.Invalid):
                c.read_catalog(build(lambda r:setattr(r.find('./detalles/detalle/'+node),'text',value)),{VAT})

    def test_memory_identity_conservative(self):
        base=c.identity_key('A-01','AUX','Café molido 500 g')
        self.assertEqual(base,c.identity_key('A-01','AUX','  CAFÉ MOLIDO  500 g '))
        for k,aux,name in [('A/01','AUX','Café molido 500 g'),('a-01','AUX','Café molido 500 g'),
                           ('A-01','AUX2','Café molido 500 g'),('A-01','AUX','Café molido 250 g'),
                           ('A-01','AUX','Café molido 500-g')]:
            self.assertNotEqual(base,c.identity_key(k,aux,name))

    def test_validation_of_editable_master_data(self):
        self.assertEqual(c.normalized_new_name('  Café   molido '),'Café molido')
        self.assertEqual(c.clean_identifier('  A-01  '),'A-01')
        self.assertEqual(c.clean_identifier(''), '')
        for x in ['','   ','*','x'*251]:
            with self.assertRaises(engine.Invalid): c.normalized_new_name(x)
        for x in ['x'*81,'part\ncode']:
            with self.assertRaises(engine.Invalid): c.clean_identifier(x)
        self.assertEqual(c.escape_like(r'A_%\B'),r'A\_\%\\B')

class StaticControls(unittest.TestCase):
    def test_catalog_never_creates_invoice_or_stock(self):
        source=(ROOT/'models/catalog_review.py').read_text()
        for forbidden in ('stock.quant','stock.move','account.move','action_post','button_validate','sudo().create'):
            self.assertNotIn(forbidden,source)
        for required in ('lock_company','savepoint','_read_source','_remember','products.create','support_stock','standard_price'):
            self.assertIn(required,source)

    def test_alias_keys_and_change_confirmation(self):
        source=(ROOT/'models/product_alias.py').read_text()
        self.assertIn('unique(company_id,supplier_vat,identity_key)',source)
        self.assertIn('doc._scope()',source)
        self.assertIn('previous.confirmed_uom_id!=product.uom_id',source)
        self.assertIn('and not replace',source)
        self.assertIn('product.uom_id==exact.confirmed_uom_id',source)
        self.assertIn('self.env.uid',source)
        self.assertIn('lock_company',source)

    def test_bill_uses_catalog_memory(self):
        tree=ast.parse((ROOT/'models/bill_review.py').read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='BillReview')
        prepare=ast.unparse(next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_prepare_review'))
        apply=ast.unparse(next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='action_create_draft'))
        self.assertIn('alias_model._suggest',prepare)
        self.assertIn("'existing' if known else 'review'",prepare)
        self.assertIn('alias_model._remember',apply)
        self.assertIn('row.remember_alias',apply)

    def test_catalog_confirmation_and_controls(self):
        root=etree.parse(str(ROOT/'views/catalog_review.xml'))
        for button in ('action_apply_catalog','action_mark_new','action_apply_defaults','action_open_products','action_archive_alias'):
            self.assertTrue(root.xpath(f'//button[@name="{button}"]'))
        for field in ('new_name','new_code','barcode','new_type','category_id','uom_id','set_cost','sale_ok','sale_price','remember_alias','replace_alias'):
            self.assertTrue(root.xpath(f'//field[@name="{field}"]'))
        archive=etree.parse(str(ROOT/'views/received.xml'))
        button=archive.xpath('//button[@name="action_prepare_catalog"]')[0]
        self.assertIn("kind != '01'",button.get('invisible'))
        self.assertNotIn('move_id',button.get('invisible'))

    def test_alias_acl_no_public_writes(self):
        acl=(ROOT/'security/ir.model.access.csv').read_text()
        self.assertIn('model_kisma_sri_product_alias,account.group_account_manager,1,0,0,0',acl)
        rules=(ROOT/'security/rules.xml').read_text()
        for model in ('model_kisma_sri_product_alias','model_kisma_sri_catalog_review','model_kisma_sri_catalog_line'):
            self.assertIn(model,rules)
