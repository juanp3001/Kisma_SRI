"""Strict, offline reading of an authorized supplier invoice for human review."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
import re
import unicodedata

from . import engine

CENT = Decimal('0.01')
MAX_LINES = 200
USD_NAMES = {'USD','DOLAR','DOLARES','DÓLAR','DÓLARES'}


def cents(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def number(node, tag, scale=6):
    raw = engine.val(node, './' + tag)
    if not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,%d})?' % scale, raw):
        raise engine.Invalid('Valor numérico incompatible: %s.' % tag)
    return Decimal(raw)


def text(node, tag, limit=250, optional=False):
    value = engine.val(node, './' + tag)
    if (not value and not optional) or len(value) > limit or any(ord(c)<32 for c in value):
        raise engine.Invalid('Texto incompatible: %s.' % tag)
    return value


@dataclass(frozen=True)
class Line:
    index: int
    code: str
    auxiliary: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal
    net: Decimal
    vat_code: str
    rate: Decimal
    tax: Decimal

    @property
    def discount_pct(self):
        gross = self.quantity * self.unit_price
        return self.discount * 100 / gross if gross else Decimal(0)


@dataclass(frozen=True)
class Invoice:
    meta: dict
    supplier: str
    address: str
    net: Decimal
    tax: Decimal
    total: Decimal
    lines: tuple
    rounding_notes: tuple


def read_invoice(raw, ids, expected=None):
    meta = engine.validate(raw, ids, expected)
    if meta['kind'] != '01':
        raise engine.Invalid('Esta fase importa facturas de proveedor (01) exclusivamente.')
    if meta['emitter'] in ids:
        raise engine.Invalid('El emisor no puede ser la compañía receptora.')
    root = engine.parse(raw)
    invoice = engine.parse(engine.val(root,'./comprobante').encode('utf-8'))
    info = invoice.find('infoFactura')
    ident = invoice.find('infoTributaria')
    if info is None or ident is None or engine.val(info,'./moneda').upper() not in USD_NAMES:
        raise engine.Invalid('Importación disponible solo para facturas en USD.')
    supplier = text(ident,'razonSocial',300)
    address = text(ident,'dirMatriz',300,optional=True)
    net = number(info,'totalSinImpuestos',2)
    discount = number(info,'totalDescuento',2)
    total = number(info,'importeTotal',2)
    if number(info,'propina',2):
        raise engine.Invalid('Propina u otros cargos: se requiere revisión manual.')
    details = invoice.xpath('./detalles/detalle')
    if not 1 <= len(details) <= MAX_LINES:
        raise engine.Invalid('Factura sin líneas o con más de 200 líneas.')
    totals = defaultdict(lambda: [Decimal(0),Decimal(0)])
    lines=[]
    notes=[]
    rates={}
    for index, detail in enumerate(details,1):
        qty = number(detail,'cantidad')
        unit = number(detail,'precioUnitario')
        disc = number(detail,'descuento',2)
        subtotal = number(detail,'precioTotalSinImpuesto',2)
        if not qty or disc > qty*unit or cents(qty*unit-disc) != subtotal:
            raise engine.Invalid('Cantidad, precio, descuento o subtotal incoherente en línea %s.' % index)
        taxes = detail.xpath('./impuestos/impuesto')
        if len(taxes)!=1 or engine.val(taxes[0],'./codigo')!='2':
            raise engine.Invalid('Solo se admite un IVA por línea; impuestos adicionales requieren revisión manual.')
        tax = taxes[0]
        code = text(tax,'codigoPorcentaje',8)
        if not re.fullmatch(r'[0-9]{1,8}',code):
            raise engine.Invalid('Código IVA incompatible.')
        rate = number(tax,'tarifa',4)
        base = number(tax,'baseImponible',2)
        amount = number(tax,'valor',2)
        deviation=abs(cents(base*rate/100)-amount)
        if rate>100 or base!=subtotal or deviation>CENT or (rate==0 and amount!=0):
            raise engine.Invalid('IVA incoherente en línea %s.' % index)
        if code in rates and rate!=rates[code]:
            raise engine.Invalid('Un código IVA tiene tarifas distintas en el documento.')
        rates[code]=rate
        if deviation:
            notes.append('Línea %s: diferencia de redondeo del IVA de hasta un centavo.' % index)
        totals[code][0]+=base
        totals[code][1]+=amount
        lines.append(Line(index,text(detail,'codigoPrincipal',80,True),text(detail,'codigoAuxiliar',80,True),
                          text(detail,'descripcion',500),qty,unit,disc,subtotal,code,rate,amount))
    # Header must agree with each VAT group, even when different categories have 0%.
    header={}
    for entry in info.xpath('./totalConImpuestos/totalImpuesto'):
        if engine.val(entry,'./codigo')!='2':
            raise engine.Invalid('Impuesto adicional en el total: revisión manual.')
        code=text(entry,'codigoPorcentaje',8)
        if code in header:
            raise engine.Invalid('Grupo IVA repetido.')
        extra=engine.val(entry,'./descuentoAdicional')
        if extra and number(entry,'descuentoAdicional',2)!=0:
            raise engine.Invalid('Descuento adicional no distribuido en las líneas.')
        header[code]=[number(entry,'baseImponible',2),number(entry,'valor',2)]
    line_tax=sum((l.tax for l in lines),Decimal(0))
    header_tax=sum((v[1] for v in header.values()),Decimal(0))
    # Keep official header amounts authoritative. Recognition of a bounded
    # rounding discrepancy is not permission to change a line or force totals.
    tolerance=min(Decimal('0.10'),CENT*len(lines))
    if (set(header)!=set(totals) or sum(v[0] for v in header.values())!=net
            or net+header_tax!=total or sum(l.discount for l in lines)!=discount
            or abs(sum(l.net for l in lines)-net)>tolerance or abs(line_tax-header_tax)>tolerance):
        raise engine.Invalid('Los totales de cabecera, IVA o descuentos no coinciden con las líneas.')
    for code,(base,amount) in header.items():
        if (abs(base-totals[code][0])>tolerance or abs(amount-totals[code][1])>tolerance
                or abs(cents(base*rates[code]/100)-amount)>tolerance or (rates[code]==0 and amount!=0)):
            raise engine.Invalid('Grupo IVA incompatible con las líneas.')
    if header!=dict(totals):
        notes.append('Cabecera frente a líneas: subtotal %+.2f USD; IVA %+.2f USD.' %
                     (net-sum(l.net for l in lines),header_tax-line_tax))
    return Invoice(meta,supplier,address,net,header_tax,total,tuple(lines),tuple(notes))


def normalize(value):
    value = unicodedata.normalize('NFKD',value or '')
    return ' '.join(re.findall(r'[a-z0-9]+',''.join(c for c in value.lower() if not unicodedata.combining(c))))


def candidates(source_code, source_name, rows, auxiliary=''):
    """Rank suggestions only; never resolve the user's selection automatically.

    rows: dicts with id, name, code, optional supplier_code. Stable ties by id.
    """
    code=normalize(source_code)
    aux=normalize(auxiliary)
    title=normalize(source_name)
    result=[]
    for row in rows:
        other=normalize(row.get('name'))
        if code and normalize(row.get('supplier_code'))==code:
            score,reason=100,'Código proveedor'
        elif code and normalize(row.get('code'))==code:
            score,reason=98,'Código interno'
        elif aux and normalize(row.get('code'))==aux:
            score,reason=96,'Código auxiliar'
        elif title and other==title:
            score,reason=94,'Nombre exacto'
        else:
            score=round(SequenceMatcher(None,title,other).ratio()*90) if title and other else 0
            reason='Nombre similar'
        if score>=65:
            result.append((row['id'],score,reason))
    return sorted(result,key=lambda x:(-x[1],x[0]))[:5]
