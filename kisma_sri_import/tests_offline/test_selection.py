import sys
import unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import selection as s
from services import engine as e
from test_engine import key_for, VAT

class Selection(unittest.TestCase):
    def test_months(self):
        self.assertEqual(s.period_bounds(date(2024,2,12),date(2024,2,12),'months'),(date(2024,2,1),date(2024,2,29)))
    def test_exact_range(self):
        self.assertEqual(s.period_bounds(date(2026,1,4),date(2026,1,20),'range'),(date(2026,1,4),date(2026,1,20)))
    def test_invalid_range(self):
        for a,b in [(date(2026,2,1),date(2026,1,1)),(date(2024,1,1),date(2026,1,1))]:
            with self.assertRaises(e.Invalid): s.period_bounds(a,b,'range')
    def test_keys(self):
        k=key_for(); self.assertEqual(s.parse_keys(k+'; '+k+'\n'+key_for('04')),[k,key_for('04')])
    def test_bad_keys(self):
        for k in ('','123',key_for()+' a'):
            with self.assertRaises(e.Invalid): s.parse_keys(k)
    def test_metadata(self):
        k=key_for('07'); m=s.key_metadata(k,VAT)
        self.assertEqual((m['kind'],m['series'],m['issue_date']),('07','001-002-000000003',date(2026,1,2)))
    def test_id_modes(self):
        # Artificial checksum-compatible example; no real taxpayer fixture.
        self.assertEqual(s.recipient_scope(VAT,'ruc'),{VAT})
        with self.assertRaises(e.Invalid): s.recipient_scope('0000000000002','both')
        with self.assertRaises(e.Invalid): s.recipient_scope('0000000000','ruc')
        self.assertEqual(s.recipient_scope('0000000000001','both'),{'0000000000001','0000000000'})
        self.assertEqual(s.recipient_scope('0000000000001','cedula'),{'0000000000'})
