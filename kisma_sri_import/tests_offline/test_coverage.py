"""Synthetic tests: pagination and checkpoint coverage rules."""
import importlib.util
from pathlib import Path
import unittest
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('portal_contract',root/'services'/'portal_contract.py')
p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)

def key(n,day=2,kind='01'):
    prefix=f'{day:02d}012026'+kind+'0000000000002'+'2'+'001002'+f'{n:09d}'+'12345678'+'1'
    d=11-sum(int(c)*(2+i%6) for i,c in enumerate(reversed(prefix)))%11
    return prefix+str({11:0,10:1}.get(d,d))

class Coverage(unittest.TestCase):
    def setUp(self):self.w=p.month_windows('2026-01-01','2026-01-31',['01'])[0]
    def test_137_rows(self):
        all_keys=[key(i) for i in range(137)]
        self.assertEqual(p.paginator_count('x'*146000+" paginator:{rows:50,rowCount:137,page:0}",3),137)
        sizes=[]
        for i in range(3):
            ks=all_keys[i*50:(i+1)*50]
            self.assertEqual(p.page_manifest(self.w,i+1,3,137,ks),ks)
            sizes.append((i+1,len(ks)))
        self.assertTrue(p.coverage_complete(sizes,137))
    def test_incomplete_last_page_fails(self):
        with self.assertRaises(ValueError):p.page_manifest(self.w,3,3,137,[key(i) for i in range(36)])
        self.assertFalse(p.coverage_complete([(1,50),(2,50),(3,36)],137))
    def test_empty_month(self):
        self.assertEqual(p.page_manifest(self.w,0,0,0,[]),[])
        self.assertTrue(p.coverage_complete([(0,0)],0))
        self.assertFalse(p.coverage_complete([],0))
    def test_pending_or_disappeared_fails(self):
        self.assertFalse(p.coverage_complete([(1,1)],1,pending=1))
        self.assertFalse(p.coverage_complete([(1,1)],1,missing=1))
    def test_duplicate_and_wrong_month(self):
        with self.assertRaises(ValueError):p.page_manifest(self.w,1,1,2,[key(1),key(1)])
        with self.assertRaises(ValueError):p.page_manifest(self.w,1,1,1,[key(1).replace('02012026','02022026',1)])
    def test_partial_month_keeps_coverage(self):
        w=p.month_windows('2026-01-02','2026-01-02',['01'])[0]
        ks=[key(0,1),key(1,2),key(2,3)]
        self.assertEqual(p.page_manifest(w,1,1,3,ks),[ks[1]])
        self.assertTrue(p.coverage_complete([(1,3)],3))
    def test_total_change_fails(self):
        for s,n in [('rowCount:137',2),('rowCount:137,rowCount:1',3),('no data',1)]:
            with self.assertRaises(ValueError):p.paginator_count(s,n)
    def test_no_float_or_bool(self):
        for val in [True,1.0,'1']:
            with self.assertRaises(ValueError):p.page_manifest(self.w,val,1,1,[key(1)])

class Schedule(unittest.TestCase):
    def test_first_plan(self):
        self.assertEqual(tuple(map(str,p.scheduled_window('2026-12-16',3))),('2026-12-14','2026-12-16'))
    def test_unconfirmed_initial_window_not_lost(self):
        self.assertEqual(tuple(map(str,p.scheduled_window('2026-12-20',3,baseline='2026-12-14'))),('2026-12-14','2026-12-20'))
    def test_confirmed_cursor_catches_up(self):
        self.assertEqual(tuple(map(str,p.scheduled_window('2026-12-16',3,covered_until='2026-10-01'))),('2026-09-29','2026-10-29'))
