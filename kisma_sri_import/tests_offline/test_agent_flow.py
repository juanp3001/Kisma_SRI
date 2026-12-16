"""Simulate three pages and RPC calls without opening browser or connecting to SRI/Odoo."""
import importlib.util
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from test_coverage import key
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('browser_agent',root/'agent'/'run.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)

class FakeRows:
    def __init__(self,table):self.table=table
    def count(self):return len(self.table.keys[self.table.page-1])
    def nth(self,i):return FakeRow(self.table.keys[self.table.page-1][i])
    @property
    def first(self):return self.nth(0)
class FakeRow:
    def __init__(self,k):self.k=k
    def locator(self,selector):return self
    def all_inner_texts(self):return ['','','',self.k]+['']*8
    def inner_text(self):return self.k
class FakeNext:
    def __init__(self,t):self.t=t
    @property
    def first(self):return self
    def is_visible(self):return True
    def get_attribute(self,name):return ''
    def click(self,timeout):self.t.page+=1
class FakeTable:
    def __init__(self,pages):self.page=1;self.keys=pages
    def locator(self,selector):return FakeRows(self) if selector=='tr[data-ri]' else FakeNext(self)
    def wait_for_function(self,*a,**kw):return True
class FakeRPC:
    def __init__(self,window):self.window=window;self.calls=[]
    def job(self,job,method,*a):
        self.calls.append((method,a))
        if method=='agent_page':return {'eligible':mod.page_manifest(self.window,*a[1:])}
        if method=='agent_status':return {'xml':True,'pdf':True}
        return True

class AgentFlow(TestCase):
    def setUp(self):
        self.w={'kind':'01','year':2026,'month':1,'first':'2026-01-01','last':'2026-01-31'}
        self.ks=[key(n) for n in range(137)]
        self.job={'want_pdf':True}
    def run_flow(self,rows,declared):
        t=FakeTable(rows);rpc=FakeRPC(self.w)
        with patch.object(mod,'query',return_value=declared),patch.object(mod,'check_context'),patch.object(mod,'id_locator',return_value=t),patch.object(mod,'page_number',side_effect=lambda _:(t.page,len(rows))),patch.object(mod.time,'sleep'):
            mod.collect(t,rpc,self.job,self.w,0)
        return rpc.calls
    def test_all_pages_and_reused_files(self):
        calls=self.run_flow([self.ks[:50],self.ks[50:100],self.ks[100:]],137)
        self.assertEqual(sum(m=='agent_status' for m,args in calls),137)
        self.assertEqual([args[0] for m,args in calls if m=='agent_page_done'],[1,2,3])
        self.assertFalse(any(m=='agent_attempt' for m,args in calls))
    def test_duplicate_page_aborts(self):
        with self.assertRaises(mod.Pause):self.run_flow([self.ks[:50],self.ks[:50],self.ks[100:]],137)
    def test_missing_last_row_aborts(self):
        with self.assertRaises(mod.Pause):self.run_flow([self.ks[:50],self.ks[50:100],self.ks[100:-1]],137)
    def test_empty_query(self):
        calls=self.run_flow([],0)
        self.assertIn(('agent_page_done',(0,)),calls)
        self.assertFalse(any(m=='agent_status' for m,args in calls))

class FormatFlow(TestCase):
    def setUp(self):
        self.k=key(4);self.job={'want_pdf':True}
    def test_pdf_error_records_and_preserves_prior_xml(self):
        rpc=FakeRPC({})
        orig=rpc.job
        def store(job,method,*args):
            if method=='agent_store':
                rpc.calls.append((method,args));return {'xml':True,'pdf':False}
            return orig(job,method,*args)
        with patch.object(rpc,'job',side_effect=store),patch.object(mod,'check_context'),patch.object(mod,'download',side_effect=[b'xml',b'bad pdf']),patch.object(mod,'verify_key',side_effect=mod.RideError('mismatch')),patch.object(mod.time,'sleep'):
            with self.assertRaises(mod.Pause):
                mod.process_row(None,FakeRow(self.k),rpc,self.job,self.k,{'xml':False,'pdf':False})
        self.assertIn(('agent_attempt',(self.k,'xml')),rpc.calls)
        self.assertEqual(sum(m=='agent_store' for m,a in rpc.calls),1)
        self.assertIn(('agent_error',(self.k,'pdf','file')),rpc.calls)
    def test_resume_only_missing_pdf(self):
        rpc=FakeRPC({})
        orig=rpc.job
        def store(job,method,*args):
            if method=='agent_store':
                rpc.calls.append((method,args));return {'xml':True,'pdf':True}
            return orig(job,method,*args)
        with patch.object(rpc,'job',side_effect=store),patch.object(mod,'check_context'),patch.object(mod,'download',return_value=b'pdf') as dl,patch.object(mod,'verify_key'),patch.object(mod.time,'sleep'):
            mod.process_row(None,FakeRow(self.k),rpc,self.job,self.k,{'xml':True,'pdf':False})
        self.assertEqual(dl.call_count,1)
        self.assertEqual(dl.call_args.args[2],'lnkPdf')
        self.assertNotIn(('agent_attempt',(self.k,'xml')),rpc.calls)
