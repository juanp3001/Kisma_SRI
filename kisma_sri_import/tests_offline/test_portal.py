import importlib.util
import unittest
from pathlib import Path
from datetime import date
from decimal import Decimal
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('portal_contract',root/'services'/'portal_contract.py')
p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)

class Contract(unittest.TestCase):
    def test_windows_month_boundaries(self):
        windows=p.month_windows(date(2026,1,28),date(2026,2,3),['01','07'])
        self.assertEqual(len(windows),4)
        self.assertEqual((windows[0]['first'],windows[0]['last']),('2026-01-28','2026-01-31'))
        self.assertEqual((windows[-1]['first'],windows[-1]['last']),('2026-02-01','2026-02-03'))
    def test_types(self):
        self.assertEqual(p.PORTAL_TYPES,{'01':'1','03':'2','04':'3','05':'4','07':'6'})
        with self.assertRaises(ValueError):p.month_windows('2026-01-01','2026-01-31',['99'])
    def test_invalid_window(self):
        with self.assertRaises(ValueError):p.month_windows('2026-02-01','2026-01-01',['01'])
    def test_key_filter(self):
        k='0201202601'+'0'*39
        w=p.month_windows('2026-01-01','2026-01-03',['01'])[0]
        self.assertTrue(p.key_in_window(k,w))
        self.assertFalse(p.key_in_window('1101202601'+'0'*39,w))
        self.assertFalse(p.key_in_window('0201202607'+'0'*39,w))
    def test_row(self):
        k='0'*49
        cells=['']*12;cells[3]='Número '+k
        self.assertEqual(p.row_key(cells),k)
        cells[3]='bad'
        with self.assertRaises(ValueError):p.row_key(cells)
    def test_pdf(self):
        self.assertTrue(p.valid_pdf(b'%PDF-1.4\n%%EOF'))
        for bad in [b'',b'<html>login</html>',b'%PDF-1.4',b'%PDF-'+b'0'*(p.MAX_PDF)]:
            self.assertFalse(p.valid_pdf(bad))
    def test_money(self):
        self.assertEqual(p.decimal_total('10.05'),Decimal('10.05'))
        for v in ['NaN','Infinity','-1','bad',None]:self.assertIsNone(p.decimal_total(v))

if __name__=='__main__':unittest.main()
