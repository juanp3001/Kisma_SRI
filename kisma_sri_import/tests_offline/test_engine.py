"""Offline checks; no network, no real taxpayer data."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
from lxml import etree
spec = importlib.util.spec_from_file_location('engine', Path(__file__).resolve().parents[1]/'services'/'engine.py')
e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e)

# Synthetic values; no actual taxpayer data.
VAT = '0000000000001'
EMITTER = '0000000000002'
def key_for(kind='01'):
    prefix = '02012026' + kind + EMITTER + '2' + '001002000000003' + '12345678' + '1'
    d = 11 - sum(int(c) * (2 + i % 6) for i,c in enumerate(reversed(prefix))) % 11
    return prefix + str({11:0,10:1}.get(d,d))

def xml_for(kind='01', receiver=VAT):
    key = key_for(kind)
    tag, info, field = e.TYPES[kind]
    inner = etree.Element(tag)
    tax = etree.SubElement(inner, 'infoTributaria')
    for k,v in [('ruc',EMITTER),('claveAcceso',key),('codDoc',kind),('ambiente','2'),('estab','001'),('ptoEmi','002'),('secuencial','000000003')]:
        etree.SubElement(tax,k).text=v
    section = etree.SubElement(inner,info)
    etree.SubElement(section,'fechaEmision').text='02/01/2026'
    etree.SubElement(section,field).text=receiver
    wrap=etree.Element('autorizacion')
    for k,v in [('estado','AUTORIZADO'),('numeroAutorizacion',key),('fechaAutorizacion','2026-01-02T11:00:00-05:00'),('ambiente','PRODUCCIÓN')]:
        etree.SubElement(wrap,k).text=v
    etree.SubElement(wrap,'comprobante').text=etree.CDATA(etree.tostring(inner,encoding='unicode'))
    return etree.tostring(wrap,encoding='UTF-8')

class Engine(unittest.TestCase):
    def test_document_types(self):
        for kind in e.TYPES:
            self.assertEqual(e.validate(xml_for(kind),{VAT})['kind'],kind)
    def test_wrong_recipient(self):
        with self.assertRaises(e.Invalid): e.validate(xml_for(),{'9999999999999'})
    def test_bad_key(self):
        key=key_for(); self.assertFalse(e.valid_key(key[:-1]+str((int(key[-1])+1)%10)))
    def test_dtd(self):
        with self.assertRaises(e.Invalid): e.parse(b'<!DOCTYPE a [<!ENTITY t SYSTEM "file:///etc/passwd">]><a>&t;</a>')
    def test_txt_duplicate_and_cp1252(self):
        head='RUC_EMISOR\tRAZON_SOCIAL_EMISOR\tCLAVE_ACCESO\tIDENTIFICACION_RECEPTOR\tFECHA_EMISION\tFECHA_AUTORIZACION\tSERIE_COMPROBANTE\n'
        row='\t'.join([EMITTER,'Prueba Ñ',key_for(),VAT,'02/01/2026','02/01/2026 11:00:00','001-002-000000003'])+'\n'
        accepted,rejected,dupes=e.read_index((head+row+row).encode('cp1252'),{VAT})
        self.assertEqual((len(accepted),len(rejected),dupes),(1,0,1))
    def test_soap(self):
        doc=etree.fromstring(xml_for()); root=etree.Element('Envelope'); body=etree.SubElement(root,'Body'); response=etree.SubElement(etree.SubElement(body,'autorizacionComprobanteResponse'),'RespuestaAutorizacionComprobante')
        etree.SubElement(response,'claveAccesoConsultada').text=key_for()
        etree.SubElement(response,'autorizaciones').append(doc)
        raw=e.extract_soap(etree.tostring(root),key_for(),{VAT}); self.assertEqual(e.validate(raw,{VAT})['key'],key_for())
    def test_soap_wrong_key(self):
        with self.assertRaises(e.Invalid): e.extract_soap(b'<Envelope/>',key_for(),{VAT})
    def test_unavailable(self):
        with patch.object(e.requests,'post',side_effect=e.requests.ConnectionError):
            with self.assertRaises(e.Unavailable): e.fetch(key_for(),{VAT})

if __name__=='__main__': unittest.main()
