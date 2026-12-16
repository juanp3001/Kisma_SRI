"""Synthetic RIDE with no fiscal data. Includes verification against expected key."""
import io
import importlib.util
from pathlib import Path
import unittest
from reportlab.pdfgen import canvas

root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('ride_verify',root/'services'/'ride_verify.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
HAS_PARSER=bool(importlib.util.find_spec('pypdf') or importlib.util.find_spec('PyPDF2'))
K='0'*49
OTHER='1'*49

def pdf(*texts):
    f=io.BytesIO(); c=canvas.Canvas(f)
    for i,t in enumerate(texts):c.drawString(50,750-i*22,t)
    c.save()
    return f.getvalue()

class RideTests(unittest.TestCase):
    @unittest.skipUnless(HAS_PARSER,'Instalar pypdf para pruebas de RIDE')
    def test_exact_key_repeated(self):
        self.assertTrue(r.verify_key(pdf(K,K),K))
    @unittest.skipUnless(HAS_PARSER,'Instalar pypdf para pruebas de RIDE')
    def test_different_key(self):
        with self.assertRaises(r.RideError):r.verify_key(pdf(OTHER),K)
    @unittest.skipUnless(HAS_PARSER,'Instalar pypdf para pruebas de RIDE')
    def test_multiple_keys(self):
        with self.assertRaises(r.RideError):r.verify_key(pdf(K,OTHER),K)
    @unittest.skipUnless(HAS_PARSER,'Instalar pypdf para pruebas de RIDE')
    def test_no_key(self):
        with self.assertRaises(r.RideError):r.verify_key(pdf('RIDE sin clave'),K)
    def test_html_masquerade(self):
        with self.assertRaises(r.RideError):r.verify_key(b'<html>login</html>',K)
