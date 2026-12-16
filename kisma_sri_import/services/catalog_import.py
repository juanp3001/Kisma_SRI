"""Catalog extraction and conservative vendor equivalence identity, without ORM."""
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
import re
import unicodedata

from . import engine, invoice_import as invoice

MAX_LINES = invoice.MAX_LINES


@dataclass(frozen=True)
class CatalogLine:
    index: int
    code: str
    auxiliary: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal
    net: Decimal
    tax_hint: str

    @property
    def net_unit_cost(self):
        return self.net / self.quantity


@dataclass(frozen=True)
class CatalogInvoice:
    meta: dict
    supplier: str
    currency: str
    lines: tuple

    @property
    def is_usd(self):
        return self.currency in invoice.USD_NAMES


def identity_key(code, auxiliary, description):
    """Exact supplier codes, normalized description; never merge punctuation in codes.

    A changed description or code is a new identity requiring review. Company
    and supplier RUC are separate database keys, not part of the hash.
    """
    normalized_description=' '.join(unicodedata.normalize('NFC',description or '').casefold().split())
    payload=[(code or '').strip(),(auxiliary or '').strip(),normalized_description]
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def normalized_new_name(value):
    value=' '.join((value or '').split())
    if not value or len(value)>250 or not invoice.normalize(value):
        raise engine.Invalid('Nombre de producto vacío o demasiado largo.')
    return value


def clean_identifier(value, limit=80):
    value=(value or '').strip()
    if len(value)>limit or any(ord(c)<32 or ord(c)==127 for c in value):
        raise engine.Invalid('Código o código de barras incompatible.')
    return value


def escape_like(value):
    """Escape PostgreSQL LIKE wildcards in exact case-insensitive comparisons."""
    return value.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')


def read_catalog(raw, ids, expected=None):
    """Extract only product master data: does not certify tax or invoice totals."""
    meta=engine.validate(raw,ids,expected)
    if meta['kind']!='01' or meta['emitter'] in ids:
        raise engine.Invalid('Seleccione una factura recibida de un tercero (01).')
    wrapper=engine.parse(raw)
    root=engine.parse(engine.val(wrapper,'./comprobante').encode('utf-8'))
    tributary=root.find('infoTributaria')
    info=root.find('infoFactura')
    if tributary is None or info is None:
        raise engine.Invalid('Factura incompleta.')
    supplier=invoice.text(tributary,'razonSocial',300)
    currency=invoice.text(info,'moneda',20).upper()
    details=root.xpath('./detalles/detalle')
    if not 1<=len(details)<=MAX_LINES:
        raise engine.Invalid('Seleccione una factura con entre 1 y 200 líneas.')
    rows=[]
    for idx,detail in enumerate(details,1):
        qty=invoice.number(detail,'cantidad')
        price=invoice.number(detail,'precioUnitario')
        discount=invoice.number(detail,'descuento',2)
        net=invoice.number(detail,'precioTotalSinImpuesto',2)
        if not qty or discount>qty*price or invoice.cents(qty*price-discount)!=net:
            raise engine.Invalid('Cantidad, precio o descuento incoherente en la línea %s.' % idx)
        taxes=detail.xpath('./impuestos/impuesto')
        vat=[t for t in taxes if engine.val(t,'./codigo')=='2']
        tax_hint='Revisar impuestos del producto'
        if len(taxes)==1 and len(vat)==1:
            code=engine.val(vat[0],'./codigoPorcentaje')
            rate=engine.val(vat[0],'./tarifa')
            if re.fullmatch(r'[0-9]{1,8}',code) and re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,4})?',rate):
                tax_hint='IVA XML: código %s · %s%%' % (code,rate)
        rows.append(CatalogLine(idx,invoice.text(detail,'codigoPrincipal',80,True),
                     invoice.text(detail,'codigoAuxiliar',80,True),invoice.text(detail,'descripcion',500),
                     qty,price,discount,net,tax_hint))
    return CatalogInvoice(meta,supplier,currency,tuple(rows))
