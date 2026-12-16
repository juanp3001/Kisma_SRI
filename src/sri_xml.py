# SPDX-License-Identifier: LGPL-3.0-only
# Adapted from Kismasoft Dashboard 18.0.1.0.55; independent service.
"""Read-only SRI authorization retrieval for an already known access key.

SRI technical specification 2.34, section 7.2.3. No reception, login,
credential forwarding, or state mutation. Authorization history is not
proof of current validity; that is a separate SRI consultation.
"""
import re
import time
from lxml import etree
import requests

SOAP = 'http://schemas.xmlsoap.org/soap/envelope/'
AUTH = 'http://ec.gob.sri.ws.autorizacion'
MAX_RESPONSE = 8 * 1024 * 1024
MAX_DOCUMENT = 1024 * 1024
ROOTS = {'01': 'factura', '03': 'liquidacionCompra', '04': 'notaCredito',
         '05': 'notaDebito', '06': 'guiaRemision', '07': 'comprobanteRetencion'}


class SriXmlError(Exception):
    pass


class SriServiceUnavailable(SriXmlError):
    """Transport failure; caller must pause rather than flood the service."""
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def valid_key(key):
    if not isinstance(key, str) or not re.fullmatch(r'[0-9]{49}', key):
        return False
    if key[8:10] not in ROOTS or key[23] not in ('1', '2'):
        return False
    digit = 11 - sum(int(c) * (2 + i % 6) for i, c in enumerate(reversed(key[:-1]))) % 11
    return int(key[-1]) == (0 if digit == 11 else 1 if digit == 10 else digit)


def parse_xml(raw, maximum):
    if not raw or len(raw) > maximum:
        raise SriXmlError('Tamaño XML no admitido.')
    try:
        root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True,
                                                           load_dtd=False, huge_tree=False, recover=False))
    except (etree.XMLSyntaxError, ValueError):
        raise SriXmlError('XML del SRI no válido.') from None
    if root.getroottree().docinfo.doctype:
        raise SriXmlError('XML con DTD no admitido.')
    return root


def value(node, path):
    found = node.xpath(path)
    return (found[0].text or '').strip() if len(found) == 1 else ''


def validate_document(raw, key, company_vat, recipient_ids=None):
    if not valid_key(key):
        raise SriXmlError('Clave de acceso inválida.')
    root = parse_xml(raw, MAX_DOCUMENT + 16384)
    if etree.QName(root).localname == 'autorizacion':
        parts = root.xpath("./*[local-name()='comprobante']")
        environment = value(root, "./*[local-name()='ambiente']").upper().replace('PRODUCCION','PRODUCCIÓN')
        if (value(root, "./*[local-name()='estado']") != 'AUTORIZADO'
                or value(root, "./*[local-name()='numeroAutorizacion']") != key
                or environment != ('PRODUCCIÓN' if key[23] == '2' else 'PRUEBAS')
                or len(parts) != 1 or len(parts[0])):
            raise SriXmlError('Contenedor de autorización incompatible.')
        root = parse_xml((parts[0].text or '').encode('utf-8'), MAX_DOCUMENT)
    if etree.QName(root).localname != ROOTS[key[8:10]]:
        raise SriXmlError('Tipo de comprobante no coincide con la clave.')
    info = "./*[local-name()='infoTributaria']"
    emitter = value(root, info + "/*[local-name()='ruc']")
    actual_key = value(root, info + "/*[local-name()='claveAcceso']")
    code = value(root, info + "/*[local-name()='codDoc']")
    if actual_key != key or emitter != key[10:23] or code != key[8:10]:
        raise SriXmlError('Identidad del comprobante no coincide.')
    recipients = root.xpath("./*/*[local-name()='identificacionComprador' or local-name()='identificacionProveedor' or local-name()='identificacionSujetoRetenido' or local-name()='identificacionDestinatario'] | ./*[local-name()='destinatarios']/*[local-name()='destinatario']/*[local-name()='identificacionDestinatario']")
    if recipient_ids is not None:
        fields = {'01': ('infoFactura', 'identificacionComprador'),
                  '03': ('infoLiquidacionCompra', 'identificacionProveedor'),
                  '04': ('infoNotaCredito', 'identificacionComprador'),
                  '05': ('infoNotaDebito', 'identificacionComprador'),
                  '07': ('infoCompRetencion', 'identificacionSujetoRetenido')}
        names = fields.get(key[8:10])
        if not names:
            raise SriXmlError('Tipo de comprobante recibido no admitido.')
        nodes = root.xpath('./*[local-name()=$section]/*[local-name()=$field]', section=names[0], field=names[1])
        if len(nodes) != 1 or (nodes[0].text or '').strip() not in recipient_ids:
            raise SriXmlError('El receptor no corresponde a la identificación seleccionada.')
        return root
    # Strict identity: no guessing RUC from names or other free text.
    if company_vat != emitter and company_vat not in {(n.text or '').strip() for n in recipients}:
        raise SriXmlError('El XML no identifica a la empresa activa como emisor o receptor.')
    return root


def extract_authorized(raw, key, company_vat, recipient_ids=None, authorization_wrapper=False):
    root = parse_xml(raw, MAX_RESPONSE)
    response = root.xpath("/*[local-name()='Envelope']/*[local-name()='Body']/*[local-name()='autorizacionComprobanteResponse']/*[local-name()='RespuestaAutorizacionComprobante']")
    if len(response) != 1 or value(response[0], "./*[local-name()='claveAccesoConsultada']") != key:
        raise SriXmlError('Respuesta de autorización SRI incompatible.')
    entries = response[0].xpath("./*[local-name()='autorizaciones']/*[local-name()='autorizacion']")
    authorized = [a for a in entries if value(a, "./*[local-name()='estado']") == 'AUTORIZADO']
    if not authorized:
        raise SriXmlError('No se obtuvo un XML autorizado para esta clave.')
    expected_environment = 'PRODUCCIÓN' if key[23] == '2' else 'PRUEBAS'
    verified = []
    for entry in authorized:
        number = value(entry, "./*[local-name()='numeroAutorizacion']")
        environment = value(entry, "./*[local-name()='ambiente']").upper().replace('PRODUCCION', 'PRODUCCIÓN')
        parts = entry.xpath("./*[local-name()='comprobante']")
        if number != key or environment != expected_environment or len(parts) != 1 or len(parts[0]):
            raise SriXmlError('Datos de autorización incompatibles con la clave.')
        payload = (parts[0].text or '').encode('utf-8')
        validate_document(payload, key, company_vat, recipient_ids=recipient_ids)
        verified.append((payload, value(entry, "./*[local-name()='fechaAutorizacion']")))
    if len({item[0] for item in verified}) != 1:
        raise SriXmlError('El SRI devolvió XML autorizados diferentes para la misma clave.')
    payload, date = verified[0]
    # Preserve the actual signed inner XML text returned by SRI, not a
    # reserialized invoice. Do not claim verification of XAdES signature here.
    if authorization_wrapper:
        # Construct the authorization envelope from the verified SOAP response;
        # preserve the signed inner document text without reserializing it.
        wrapper = etree.Element('autorizacion')
        for tag, val in [('estado','AUTORIZADO'),('numeroAutorizacion',key),
                         ('fechaAutorizacion',date),('ambiente',expected_environment)]:
            etree.SubElement(wrapper, tag).text = val
        etree.SubElement(wrapper, 'comprobante').text = etree.CDATA(payload.decode('utf-8'))
        etree.SubElement(wrapper, 'mensajes')
        payload = etree.tostring(wrapper, encoding='UTF-8', xml_declaration=True, standalone=True)
    return payload, date


def fetch_authorized_xml(key, company_vat, *, recipient_ids=None, authorization_wrapper=False):
    if not valid_key(key):
        raise SriXmlError('Clave de acceso SRI inválida.')
    if not re.fullmatch(r'(?:[0-9]{10}|[0-9]{13})', company_vat or ''):
        raise SriXmlError('Identificación del contribuyente no válida.')
    host = 'cel.sri.gob.ec' if key[23] == '2' else 'celcer.sri.gob.ec'
    url = 'https://' + host + '/comprobantes-electronicos-ws/AutorizacionComprobantesOffline'
    envelope = etree.Element('{%s}Envelope' % SOAP, nsmap={'soap': SOAP, 'aut': AUTH})
    body = etree.SubElement(envelope, '{%s}Body' % SOAP)
    call = etree.SubElement(body, '{%s}autorizacionComprobante' % AUTH)
    etree.SubElement(call, 'claveAccesoComprobante').text = key
    deadline = time.monotonic() + 25
    try:
        with requests.post(url, data=etree.tostring(envelope, encoding='UTF-8', xml_declaration=True),
                           headers={'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': '""'},
                           timeout=(5, 10), allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                status = response.status_code
                reason = ('Acceso rechazado. No insista en la consulta.' if status in (401,403)
                          else 'Límite de consultas. Espere antes de reintentar.' if status == 429
                          else 'Respuesta inesperada del servicio. Reintente más tarde.')
                retry = (response.headers.get('Retry-After') or '').strip()
                if retry.isascii() and retry.isdigit() and len(retry) <= 8:
                    reason += ' Retry-After: %s segundos.' % retry
                raise SriServiceUnavailable('Servicio de autorización SRI: HTTP %s. %s' % (status,reason),status)
            raw = bytearray()
            for chunk in response.iter_content(8192):
                if time.monotonic() > deadline or len(raw) + len(chunk) > MAX_RESPONSE:
                    raise SriXmlError('La respuesta SRI excedió el límite de consulta.')
                raw.extend(chunk)
    except requests.RequestException as exc:
        raise SriServiceUnavailable('No se pudo conectar al servicio de autorización SRI (%s).' % type(exc).__name__) from None
    return extract_authorized(bytes(raw), key, company_vat, recipient_ids=recipient_ids, authorization_wrapper=authorization_wrapper)
