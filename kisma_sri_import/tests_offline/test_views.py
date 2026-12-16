"""Static checks for object buttons and locally declared models, without Odoo."""
import ast
from pathlib import Path
import unittest
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]

class Views(unittest.TestCase):
    def test_manifest_files(self):
        manifest = ast.literal_eval((ROOT / '__manifest__.py').read_text())
        for name in manifest['data']:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_object_buttons_exist_on_model(self):
        registry = {}
        for path in (ROOT / 'models').glob('*.py'):
            for node in ast.parse(path.read_text()).body:
                if not isinstance(node, ast.ClassDef):
                    continue
                name = next((a.value.value for a in node.body if isinstance(a, ast.Assign)
                             and any(isinstance(t, ast.Name) and t.id == '_name' for t in a.targets)
                             and isinstance(a.value, ast.Constant)), None)
                if name:
                    registry[name] = {n.name for n in node.body if isinstance(n, ast.FunctionDef)}
        for path in (ROOT / 'views').glob('*.xml'):
            root = etree.parse(str(path))
            for view in root.xpath('//record[@model="ir.ui.view"]'):
                model = view.findtext('field[@name="model"]')
                self.assertIn(model, registry)
                for button in view.xpath('./field[@name="arch"]//button[@type="object"]'):
                    self.assertIn(button.get('name'), registry[model], (path.name, model))

    def test_filter_preserves_original_actions_and_portal(self):
        root = etree.parse(str(ROOT / 'views' / 'download.xml'))
        buttons = root.xpath('//record[@id="view_download_filter"]//button[@type="object"]/@name')
        self.assertEqual(set(buttons), {'action_load_index', 'action_preview', 'action_queue', 'action_portal_queue', 'action_select_all', 'action_clear_types', 'action_detect_dashboard'})

    def test_agent_calls_have_rpc_methods(self):
        methods={n.name for c in ast.parse((ROOT/'models'/'portal.py').read_text()).body if isinstance(c,ast.ClassDef) for n in c.body if isinstance(n,ast.FunctionDef)}
        tree=ast.parse((ROOT/'agent'/'run.py').read_text())
        calls=set()
        for n in ast.walk(tree):
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr in ('job','call'):
                idx=1 if n.func.attr=='job' else 0
                if len(n.args)>idx and isinstance(n.args[idx],ast.Constant) and isinstance(n.args[idx].value,str) and n.args[idx].value.startswith('agent_'):
                    calls.add(n.args[idx].value)
        self.assertIn('agent_page',calls)
        self.assertTrue(calls<=methods,calls-methods)
