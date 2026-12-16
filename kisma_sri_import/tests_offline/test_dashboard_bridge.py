"""Synthetic bridge controls; no Odoo server, browser or SRI credentials."""
import ast
from pathlib import Path
import unittest
from unittest.mock import patch
from agent import dashboard_browser as browser
from agent import dashboard_runner as runner

ROOT = Path(__file__).resolve().parents[1]

class Bridge(unittest.TestCase):
    def test_trusted_tls_host(self):
        self.assertTrue(browser.trusted('https://srienlinea.sri.gob.ec/portal'))
        self.assertTrue(browser.trusted('https://srienlinea.sri.gob.ec:443/portal'))
        for url in ['http://srienlinea.sri.gob.ec/', 'https://srienlinea.sri.gob.ec:8443/',
                    'https://srienlinea.sri.gob.ec.example.org/', 'https://user@srienlinea.sri.gob.ec/',
                    'https://srienlinea.sri.gob.ec@other.invalid/', 'https://srienlinea.sri.gob.ec:invalid/']:
            self.assertFalse(browser.trusted(url), url)

    def test_identity_exact(self):
        vat = '0000000000000'
        profile = {'identificacion':vat,'codigo':'200','nombreCompleto':'Synthetic taxpayer'}
        self.assertTrue(browser.profile_matches(profile,vat))
        for wrong in [{**profile,'identificacion':'1111111111111'},
                      {**profile,'codigo':200},{**profile,'nombreCompleto':''},
                      {**profile,'nombreCompleto':None},None]:
            self.assertFalse(browser.profile_matches(wrong,vat))

    def test_default_manual_and_rpc_private(self):
        model = ast.parse((ROOT/'models'/'portal.py').read_text())
        cls = next(c for c in model.body if isinstance(c,ast.ClassDef) and c.name=='PortalJob')
        claim = next(c for c in cls.body if isinstance(c,ast.FunctionDef) and c.name=='agent_claim')
        self.assertEqual([a.arg for a in claim.args.args], ['self','protocol'])
        self.assertEqual(claim.body[0].value.args[1].value,'manual')
        backend = next(a for a in cls.body if isinstance(a,ast.Assign) and a.targets[0].id=='backend')
        self.assertEqual(next(k.value.value for k in backend.value.keywords if k.arg=='default'),'manual')

    def test_credential_not_public_rpc(self):
        self.assertNotIn('agent_claim',runner.METHODS)
        self.assertNotIn('_claim',runner.METHODS)
        self.assertNotIn('unseal',runner.METHODS)
        self.assertNotIn('search_read',runner.METHODS)

    def test_disabled_by_default(self):
        with patch.dict('os.environ',{},clear=True):
            self.assertEqual(runner.run(None),'disabled')

    def test_local_rpc_rejects_unknown_method_before_db(self):
        job = {}
        rpc = runner.LocalRPC(None,2,3,job)
        self.assertFalse('agent_claim' in runner.METHODS)
        with self.assertRaises(runner.Pause):
            rpc.job(job,'search_read')
        with self.assertRaises(runner.Pause):
            rpc.job({},'agent_heartbeat')
        rpc.deadline = 0
        with self.assertRaises(runner.Pause):
            rpc.job(job,'agent_heartbeat')

    def test_browser_same_context_and_checkpoints(self):
        from unittest.mock import MagicMock
        from types import SimpleNamespace
        import sys
        job={'recipient':'0000000000000','windows':[{'kind':'01'},{'kind':'04'},{'kind':'07'}],
             'checkpoint':1}
        pw=MagicMock()
        api=pw.__enter__.return_value
        session=api.firefox.launch.return_value
        context=session.new_context.return_value
        page=context.new_page.return_value
        rpc=MagicMock()
        with patch.dict(sys.modules,{'playwright.sync_api':SimpleNamespace(sync_playwright=lambda:pw)}), \
             patch.dict('os.environ',{'KISMA_SRI_BROWSER':'firefox'},clear=True), \
             patch.object(browser,'login') as login, patch.object(browser,'check_context') as check, \
             patch.object(browser,'collect') as collect:
            browser.run_browser(job,'synthetic-only',rpc)
        login.assert_called_once_with(page,job['recipient'],'synthetic-only')
        page.goto.assert_called_once_with(browser.PORTAL_URL,wait_until='domcontentloaded',timeout=20000)
        check.assert_called_once_with(page)
        self.assertEqual([call.args for call in collect.call_args_list],
                         [(page,rpc,job,job['windows'][1],1),(page,rpc,job,job['windows'][2],2)])
        self.assertEqual([c.args[2] for c in rpc.job.call_args_list if c.args[1]=='agent_checkpoint'],[2,3])
        context.close.assert_called_once()
        session.close.assert_called_once()

    def test_login_barrier_prevents_download(self):
        from unittest.mock import MagicMock
        from types import SimpleNamespace
        import sys
        job={'recipient':'0000000000000','windows':[{}],'checkpoint':0}
        pw=MagicMock()
        session=pw.__enter__.return_value.firefox.launch.return_value
        context=session.new_context.return_value
        with patch.dict(sys.modules,{'playwright.sync_api':SimpleNamespace(sync_playwright=lambda:pw)}), \
             patch.dict('os.environ',{'KISMA_SRI_BROWSER':'firefox'},clear=True), \
             patch.object(browser,'login',side_effect=browser.Pause('session')), \
             patch.object(browser,'collect') as collect:
            with self.assertRaises(browser.Pause):
                browser.run_browser(job,'synthetic-only',MagicMock())
        collect.assert_not_called()
        context.close.assert_called_once()
        session.close.assert_called_once()

    def test_manual_recovery_view(self):
        from lxml import etree
        root=etree.parse(str(ROOT/'views'/'portal.xml'))
        button=root.xpath('//button[@name="action_use_manual"]')[0]
        self.assertIn("state != 'paused'",button.get('invisible'))
        self.assertIn("backend != 'dashboard'",button.get('invisible'))
