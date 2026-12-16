"""Static UI checks independent of the Odoo server or SRI portal."""
import ast
import unittest
from pathlib import Path
from lxml import etree
ROOT=Path(__file__).resolve().parents[1]

def arch(path, name):
    return etree.parse(str(ROOT/'views'/path)).xpath(f'//record[@id="{name}"]/field[@name="arch"]')[0][0]

class Interface(unittest.TestCase):
    def test_scoped_asset_exists(self):
        manifest=ast.literal_eval((ROOT/'__manifest__.py').read_text())
        self.assertEqual(manifest['assets']['web.assets_backend'],['kisma_sri_import/static/src/css/kisma_sri.css'])
        css=(ROOT/'static/src/css/kisma_sri.css').read_text()
        self.assertNotIn('@import',css)
        self.assertNotIn('url(',css)
        self.assertIn('.kisma_sri_ui',css)
        self.assertIn('@media (max-width: 760px)',css)

    def test_type_cards_native_fields(self):
        form=arch('download.xml','view_download_filter')
        expected=['invoice','liquidation','credit','debit','withholding']
        for name in expected:
            self.assertEqual(len(form.xpath(f'.//div[contains(@class,"ks-type")]//field[@name="{name}"]')),1)
            self.assertEqual(len(form.xpath(f'.//label[@for="{name}"]')),1)
        section=form.xpath('.//div[contains(@class,"ks-type-grid")]')[0]
        self.assertEqual(len(section),5)
        self.assertEqual(section.getparent().get('invisible'),"mode != 'dates'")

    def test_buttons_preserve_filter_logic(self):
        form=arch('download.xml','view_download_filter')
        portal=form.xpath('.//button[@name="action_portal_queue"]')[0]
        self.assertTrue(any(n.get('invisible')=="mode != 'dates' or identification != 'ruc'" for n in portal.iterancestors()))
        for action in ('action_select_all','action_clear_types'):
            self.assertEqual(len(form.xpath(f'.//button[@name="{action}"]')),1)
        src=ast.parse((ROOT/'models/download.py').read_text())
        cls=next(n for n in src.body if isinstance(n,ast.ClassDef) and n.name=='DownloadFilter')
        funcs={n.name:n for n in cls.body if isinstance(n,ast.FunctionDef)}
        for name,expected in [('action_select_all',True),('action_clear_types',False)]:
            call=funcs[name].body[0].value
            self.assertEqual(call.func.attr,'_set_types')
            self.assertEqual(call.args[0].value,expected)
        helper=ast.unparse(funcs['_set_types'])
        self.assertIn("self.check_access('write')",helper)
        self.assertIn('company_guard(self.env)',helper)
        self.assertIn('self.write(',helper)
        self.assertNotIn('sudo',helper)

    def test_job_tabs_and_kpi_fields(self):
        form=arch('portal.xml','view_portal_job_form')
        expected=['discovered_count','document_count','ride_count','missing_count','linked_count','reused_count']
        self.assertEqual(form.xpath('.//div[@class="ks-kpis"]/div/field/@name'),expected)
        self.assertEqual(form.xpath('.//notebook/page/@name'),['archived','items','pages'])
        for field in ('xml_state','pdf_state'):
            self.assertEqual(form.xpath(f'.//field[@name="{field}"]')[0].get('widget'),'badge')
        self.assertFalse(form.xpath('.//field[@widget="progressbar"]'))

    def test_archive_filters_and_artifacts(self):
        search=arch('received.xml','view_received_search')
        self.assertEqual(len(search.xpath('./filter[starts-with(@name,"kind_")]')),5)
        form=arch('received.xml','view_received_form')
        for field,filename in [('xml_data','xml_filename'),('ride_data','ride_filename')]:
            self.assertEqual(form.xpath(f'.//field[@name="{field}"]')[0].get('filename'),filename)
        self.assertTrue(form.xpath('.//field[@name="move_id"]'))

    def test_labels_reference_existing_fields(self):
        for filename in ('download.xml','portal.xml','received.xml'):
            root=etree.parse(str(ROOT/'views'/filename))
            for form in root.xpath('//field[@name="arch"]/form'):
                names=set(form.xpath('.//field/@name'))
                for label in form.xpath('.//label[@for]'):
                    self.assertIn(label.get('for'),names)
