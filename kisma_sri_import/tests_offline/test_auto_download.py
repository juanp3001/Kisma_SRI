"""Local subprocess integration, never contacts SRI or an Odoo server."""
import ast
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch
from lxml import etree

from agent import browser_process as proc
from agent.dashboard_worker import read_message, write_message
from agent.run import Pause

ROOT=Path(__file__).resolve().parents[1]
JOB={'id':99,'lease':'synthetic-lease','recipient':'0000000000000',
     'want_pdf':True,'windows':[{'kind':'01'}],'checkpoint':0,'protocol':2}

class AutomaticDownload(unittest.TestCase):
    def command(self, script):
        return [sys.executable,'-u','-c',script]

    def test_private_subprocess_roundtrip(self):
        child = """
import json,sys,os
x=json.loads(sys.stdin.readline())
assert 'lease' not in x['job'] and 'id' not in x['job']
assert x['password']=='synthetic-only'
assert 'KISMA_SRI_KEY_FILE' not in os.environ
print(json.dumps({'method':'agent_stage','args':['login']}),flush=True)
assert json.loads(sys.stdin.readline())=={'ok':True,'result':True}
print(json.dumps({'method':'agent_store','args':['synthetic-key','xmlbytes','']}),flush=True)
assert json.loads(sys.stdin.readline())['result']=={'xml':True,'pdf':False}
print(json.dumps({'outcome':'done'}),flush=True)
"""
        rpc=MagicMock()
        rpc.job.side_effect=[True,{'xml':True,'pdf':False}]
        with patch.dict(os.environ,{'KISMA_SRI_KEY_FILE':'synthetic-secret-path'}):
            proc.execute(JOB,'synthetic-only',rpc,seconds=5,command=self.command(child))
        self.assertEqual([c.args[1] for c in rpc.job.call_args_list],['agent_stage','agent_store'])
        self.assertIs(rpc.job.call_args_list[0].args[0],JOB)

    def test_timeout_and_stage_errors(self):
        for script,code,seconds in [
            ("import sys,time; sys.stdin.readline(); time.sleep(20)",'timeout',0.2),
            ("import sys; sys.stdin.readline(); print('{\"outcome\":\"received\"}',flush=True)",'received',5),
            ("import sys; sys.stdin.readline(); print('not-json',flush=True)",'runner',5),
            ("import sys; sys.stdin.readline(); print('{\"method\":\"agent_finish\",\"args\":[\"done\"]}',flush=True)",'runner',5),
        ]:
            rpc=MagicMock()
            with self.assertRaises(Pause) as err:
                proc.execute(JOB,'synthetic-only',rpc,seconds=seconds,command=self.command(script))
            self.assertEqual(err.exception.code,code)
            rpc.job.assert_not_called()

    def test_fixed_rpc_error(self):
        rpc=MagicMock()
        rpc.job.side_effect=ValueError('sensitive value')
        script="import sys; sys.stdin.readline(); print('{\"method\":\"agent_store\",\"args\":[]}',flush=True); sys.stdin.readline()"
        with self.assertRaises(Pause) as err:
            proc.execute(JOB,'synthetic-only',rpc,seconds=5,command=self.command(script))
        self.assertEqual(err.exception.code,'file')
        self.assertNotIn('sensitive',str(err.exception))

    def test_bounded_frames(self):
        output=io.BytesIO()
        write_message(output,{'ok':True})
        output.seek(0)
        self.assertEqual(read_message(output),{'ok':True})
        with self.assertRaises(Pause):
            read_message(io.BytesIO(b'a'*100),limit=10)
        with self.assertRaises(Pause):
            write_message(io.BytesIO(),{'x':'a'*100},limit=10)

    def test_cron_dispatch_and_trigger(self):
        cron=etree.parse(str(ROOT/'data'/'cron.xml'))
        node=cron.xpath('//record[@id="cron_dashboard_download"]')[0]
        self.assertEqual(node.findtext('field[@name="code"]'),'model._cron_dashboard_download()')
        self.assertEqual(node.find('field[@name="active"]').get('eval'),'True')
        cls=next(x for x in ast.parse((ROOT/'models'/'portal.py').read_text()).body if isinstance(x,ast.ClassDef) and x.name=='PortalJob')
        methods={x.name:ast.unparse(x) for x in cls.body if isinstance(x,ast.FunctionDef)}
        self.assertIn('run_company(',methods['_cron_dashboard_download'])
        self.assertIn('self._wake_dashboard_cron()',methods['_enqueue'])
        self.assertIn('self._wake_dashboard_cron()',methods['action_resume'])
        self.assertIn('._trigger()',methods['_wake_dashboard_cron'])
        self.assertIn('job_id=jid',methods['_cron_dashboard_download'])

    def test_xml_only_available(self):
        wizard=(ROOT/'models'/'download.py').read_text()
        self.assertIn('want_pdf=self.want_pdf',wizard)
        view=etree.parse(str(ROOT/'views'/'download.xml'))
        self.assertTrue(view.xpath('//record[@id="view_download_filter"]//field[@name="want_pdf"]'))
