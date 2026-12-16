# SPDX-License-Identifier: LGPL-3.0-only
"""SRI read-only retrieval and index validation. No portal credentials."""
import csv
import io
import re
import time
from datetime import datetime
from lxml import etree
import requests

TYPES = {'01': ('factura', 'infoFactura', 'identificacionComprador'),
         '03': ('liquidacionCompra', 'infoLiquidacionCompra', 'identificacionProveedor'),
         '04': ('notaCredito', 'infoNotaCredito', 'identificacionComprador'),
         '05': ('notaDebito', 'infoNotaDebito', 'identificacionComprador'),
         '07': ('comprobanteRetencion', 'infoCompRetencion', 'identificacionSujetoRetenido')}
MAX_XML = 2 * 1024 * 1024
MAX_RESPONSE = 8 * 1024 * 1024

class Invalid(ValueError):
    pass

class Unavailable(Invalid):
    pass

def valid_key(key):
    if not isinstance(key, str) or not re.fullmatch(r'[0-9]{49}', key) or key[8:10] not in TYPES or key[23] != '2':
        return False
    try:
        datetime.strptime(key[:8], '%d%m%Y')
    except ValueError:
        return False
    d = 11 - sum(int(c) * (2 + i % 6) for i, c in enumerate(reversed(key[:-1]))) % 11
    return int(key[-1]) == {11: 0, 10: 1}.get(d, d)

def allowed_ids(vat, include_cedula=False):
    vat = (vat or '').strip()
    if not re.fullmatch(r'[0-9]{10}(?:[0-9]{3})?', vat):
        raise Invalid('Configure una identificación ecuatoriana válida en la compañía.')
    ids = {vat}
    if include_cedula and len(vat) == 13 and vat.endswith('001') and int(vat[2]) < 6:
        base = vat[:10]
        digits = [int(x) for x in base]
        total = sum((n * 2 - 9 if n * 2 > 9 else n * 2) if i % 2 == 0 else n for i, n in enumerate(digits[:9]))
        if (10 - total % 10) % 10 == digits[-1]:
            ids.add(base)
    return ids

def read_index(raw, ids):
    if not raw or len(raw) > 10 * 1024 * 1024:
        raise Invalid('Tamaño TXT no admitido.')
    try:
        decoded = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            decoded = raw.decode('cp1252')
        except UnicodeDecodeError:
            raise Invalid('Codificación TXT no admitida.') from None
    reader = csv.DictReader(io.StringIO(decoded, newline=''), delimiter='\t')
    req = {'CLAVE_ACCESO', 'IDENTIFICACION_RECEPTOR', 'RUC_EMISOR', 'FECHA_EMISION', 'FECHA_AUTORIZACION', 'SERIE_COMPROBANTE'}
    if not reader.fieldnames or not req.issubset(reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise Invalid('Encabezado TXT SRI incompatible.')
    accepted, rejected, seen, duplicates = [], [], set(), 0
    for n, row in enumerate(reader, 2):
        if n > 50001:
            raise Invalid('El TXT supera 50.000 filas.')
        if not any(row.values()):
            continue
        if None in row or any(v is None for v in row.values()):
            rejected.append((n, 'columnas')); continue
        key = row['CLAVE_ACCESO'].strip()
        recipient = row['IDENTIFICACION_RECEPTOR'].strip()
        emitter = row['RUC_EMISOR'].strip()
        series = row['SERIE_COMPROBANTE'].strip()
        if not valid_key(key):
            rejected.append((n, 'clave')); continue
        if recipient not in ids:
            rejected.append((n, 'receptor')); continue
        if emitter != key[10:23] or series.replace('-', '') != key[24:39]:
            rejected.append((n, 'identidad')); continue
        try:
            issue = datetime.strptime(row['FECHA_EMISION'].strip(), '%d/%m/%Y').date()
            auth = datetime.strptime(row['FECHA_AUTORIZACION'].strip(), '%d/%m/%Y %H:%M:%S')
            if issue.strftime('%d%m%Y') != key[:8]:
                raise ValueError()
        except ValueError:
            rejected.append((n, 'fecha')); continue
        if key in seen:
            duplicates += 1; continue
        seen.add(key)
        accepted.append(dict(key=key, recipient=recipient, emitter=emitter, series=series, kind=key[8:10], issue_date=issue, authorization_text=auth.isoformat(sep=' ')))
    return accepted, rejected, duplicates

def parse(raw, limit=MAX_XML):
    if not raw or len(raw) > limit:
        raise Invalid('Tamaño XML no admitido.')
    try:
        root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False))
    except (etree.XMLSyntaxError, ValueError):
        raise Invalid('XML no válido.') from None
    if root.getroottree().docinfo.doctype:
        raise Invalid('No se admite DTD.')
    return root

def val(node, path):
    found = node.xpath(path)
    return (found[0].text or '').strip() if len(found) == 1 else ''

def validate(raw, ids, expected=None):
    root = parse(raw)
    key = val(root, './numeroAutorizacion')
    if root.tag != 'autorizacion' or not valid_key(key) or (expected and expected != key):
        raise Invalid('Contenedor o clave de autorización incompatible.')
    if val(root, './estado') != 'AUTORIZADO' or val(root, './ambiente').upper().replace('PRODUCCION', 'PRODUCCIÓN') != 'PRODUCCIÓN':
        raise Invalid('El archivo no declara autorización en producción.')
    auth = val(root, './fechaAutorizacion')
    parts = root.xpath('./comprobante')
    if len(parts) != 1 or len(parts[0]) or not auth:
        raise Invalid('Contenedor incompleto.')
    inner = parse((parts[0].text or '').encode('utf-8'))
    tag, section, receiver = TYPES[key[8:10]]
    recipient = val(inner, './%s/%s' % (section, receiver))
    emitter = val(inner, './infoTributaria/ruc')
    series = '-'.join(val(inner, './infoTributaria/' + f) for f in ('estab', 'ptoEmi', 'secuencial'))
    if inner.tag != tag or val(inner, './infoTributaria/claveAcceso') != key or emitter != key[10:23] or val(inner, './infoTributaria/codDoc') != key[8:10] or val(inner, './infoTributaria/ambiente') != '2' or series.replace('-', '') != key[24:39]:
        raise Invalid('Identidad interna incompatible.')
    if recipient not in ids:
        raise Invalid('El receptor no corresponde a la compañía activa.')
    try:
        issue = datetime.strptime(val(inner, './%s/fechaEmision' % section), '%d/%m/%Y').date()
        if issue.strftime('%d%m%Y') != key[:8]:
            raise ValueError()
    except ValueError:
        raise Invalid('Fecha de emisión incompatible.') from None
    return dict(key=key, recipient=recipient, emitter=emitter, series=series, kind=key[8:10], issue_date=issue, authorization_text=auth)

def extract_soap(raw, key, ids):
    root = parse(raw, MAX_RESPONSE)
    result = root.xpath("/*[local-name()='Envelope']/*[local-name()='Body']/*[local-name()='autorizacionComprobanteResponse']/*[local-name()='RespuestaAutorizacionComprobante']")
    if len(result) != 1 or val(result[0], "./*[local-name()='claveAccesoConsultada']") != key:
        raise Invalid('Respuesta SOAP incompatible.')
    wrappers = []
    for entry in result[0].xpath("./*[local-name()='autorizaciones']/*[local-name()='autorizacion']"):
        get = lambda tag: val(entry, "./*[local-name()='%s']" % tag)
        if get('estado') != 'AUTORIZADO':
            continue
        parts = entry.xpath("./*[local-name()='comprobante']")
        if len(parts) != 1 or len(parts[0]):
            raise Invalid('Respuesta de autorización incompleta.')
        wrapper = etree.Element('autorizacion')
        for tag in ('estado', 'numeroAutorizacion', 'fechaAutorizacion', 'ambiente'):
            etree.SubElement(wrapper, tag).text = get(tag)
        etree.SubElement(wrapper, 'comprobante').text = etree.CDATA(parts[0].text or '')
        etree.SubElement(wrapper, 'mensajes')
        data = etree.tostring(wrapper, encoding='UTF-8', xml_declaration=True, standalone=True)
        validate(data, ids, key)
        wrappers.append((parts[0].text, data))
    if not wrappers or len({p for p, _ in wrappers}) != 1:
        raise Invalid('No se obtuvo un XML autorizado inequívoco.')
    return wrappers[0][1]

def fetch(key, ids):
    if not valid_key(key):
        raise Invalid('Clave de producción inválida.')
    soap = 'http://schemas.xmlsoap.org/soap/envelope/'
    auth = 'http://ec.gob.sri.ws.autorizacion'
    env = etree.Element('{%s}Envelope' % soap, nsmap={'soap': soap, 'aut': auth})
    call = etree.SubElement(etree.SubElement(env, '{%s}Body' % soap), '{%s}autorizacionComprobante' % auth)
    etree.SubElement(call, 'claveAccesoComprobante').text = key
    end = time.monotonic() + 20
    try:
        with requests.post('https://cel.sri.gob.ec/comprobantes-electronicos-ws/AutorizacionComprobantesOffline', data=etree.tostring(env, encoding='UTF-8'), headers={'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': '""'}, timeout=(5, 8), allow_redirects=False, stream=True) as r:
            if r.status_code != 200:
                raise Unavailable('SRI HTTP %s. Detenga el lote y revise el servicio.' % r.status_code)
            body = bytearray()
            for chunk in r.iter_content(8192):
                if time.monotonic() > end or len(body) + len(chunk) > MAX_RESPONSE:
                    raise Unavailable('Respuesta SRI excede el límite.')
                body.extend(chunk)
    except requests.RequestException:
        raise Unavailable('No fue posible conectar con el servicio SRI.') from None
    return extract_soap(bytes(body), key, ids)
