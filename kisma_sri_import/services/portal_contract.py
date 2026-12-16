"""Pure helpers shared by the portal worker and Odoo. No session secrets."""
import calendar
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

PORTAL_TYPES = {'01': '1', '03': '2', '04': '3', '05': '4', '07': '6'}
MAX_PDF = 8 * 1024 * 1024

def month_windows(start, end, kinds):
    start, end = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    if start > end or (end-start).days > 366 or not kinds or any(k not in PORTAL_TYPES for k in kinds):
        raise ValueError('Período o tipo incompatible.')
    cursor = start.replace(day=1)
    result = []
    while cursor <= end:
        for kind in dict.fromkeys(kinds):
            result.append({'year': cursor.year, 'month': cursor.month, 'kind': kind,
                           'first': str(max(start,cursor)),
                           'last': str(min(end,cursor.replace(day=calendar.monthrange(cursor.year,cursor.month)[1])))})
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return result

def row_key(cells):
    if len(cells) < 11:
        raise ValueError('Columnas de tabla inesperadas.')
    matches = re.findall(r'(?<![0-9])[0-9]{49}(?![0-9])', cells[3])
    if len(set(matches)) != 1:
        raise ValueError('Clave de fila no identificable.')
    return matches[0]

def key_in_window(key, window):
    if not re.fullmatch(r'[0-9]{49}', key) or key[8:10] != window['kind']:
        return False
    try:
        d = datetime.strptime(key[:8], '%d%m%Y').date()
    except ValueError:
        return False
    return window['first'] <= str(d) <= window['last']

def valid_pdf(raw):
    return bool(raw and len(raw) <= MAX_PDF and raw.startswith(b'%PDF-') and b'%%EOF' in raw[-2048:])

def decimal_total(value):
    try:
        n = Decimal(value)
        return n if n.is_finite() and n >= 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None

def paginator_count(script, pages):
    """Read only the rowCount property observed in the captured PrimeFaces widget."""
    if not isinstance(script,str) or len(script)>2*1024*1024:
        raise ValueError('Paginador no identificado.')
    matches = re.findall(r'\browCount\s*:\s*(\d+)\b',script)
    if len(matches)!=1:
        raise ValueError('Total de registros no identificado.')
    total=int(matches[0])
    if not 1<=total<=10000 or (total+49)//50!=pages:
        raise ValueError('Total de registros incompatible con paginación.')
    return total

def page_manifest(window, page, pages, total, keys):
    """Validate actual monthly rows (not just the requested subrange) and return eligible keys."""
    if any(type(x) is not int for x in (page,pages,total)) or not isinstance(keys,list):
        raise ValueError('Manifiesto de página inválido.')
    if (page,pages,total,keys)==(0,0,0,[]):
        return []
    if not 1<=total<=10000 or pages!=(total+49)//50 or not 1<=page<=pages:
        raise ValueError('Paginación incompatible.')
    if len(keys)!=(50 if page<pages else total-(pages-1)*50):
        raise ValueError('Filas de página incompletas.')
    if any(not isinstance(k,str) or not re.fullmatch(r'[0-9]{49}',k) or k[8:10]!=window['kind'] for k in keys):
        raise ValueError('Tipo o clave incompatible.')
    if len(set(keys))!=len(keys):
        raise ValueError('Claves repetidas en la página.')
    for k in keys:
        d=datetime.strptime(k[:8],'%d%m%Y').date()
        if d.year!=window['year'] or d.month!=window['month']:
            raise ValueError('Fecha fuera del mes consultado.')
    return [k for k in keys if key_in_window(k,window)]

def coverage_complete(page_rows, total, pending=0, missing=0):
    """Exact page sequence and total, no incomplete or disappeared requested documents."""
    if pending or missing:
        return False
    if total==0:
        return page_rows==[(0,0)]
    if not 1<=total<=10000:
        return False
    pages=(total+49)//50
    return page_rows==[(i,50 if i<pages else total-50*(pages-1)) for i in range(1,pages+1)]

def scheduled_window(today, overlap, covered_until=None, baseline=None):
    """Only confirmed coverage moves the cursor; bounded catch-up window."""
    from datetime import timedelta
    today=date.fromisoformat(str(today))
    if type(overlap) is not int or not 1<=overlap<=31:
        raise ValueError('Ventana de plan incompatible.')
    normal=today-timedelta(days=overlap-1)
    if covered_until:
        cursor=date.fromisoformat(str(covered_until))
        start=min(normal,cursor-timedelta(days=overlap-1))
    elif baseline:
        start=min(normal,date.fromisoformat(str(baseline)))
    else:
        start=normal
    return start,min(today,start+timedelta(days=30))
