"""Pure selection helpers for received document downloads."""
import calendar
import re
from datetime import date, datetime
from .engine import Invalid, valid_key, allowed_ids


def period_bounds(start, end, mode):
    if not isinstance(start, date) or not isinstance(end, date):
        raise Invalid('Indique las dos fechas.')
    if mode == 'months':
        start = start.replace(day=1)
        end = end.replace(day=calendar.monthrange(end.year, end.month)[1])
    elif mode != 'range':
        raise Invalid('Modo de período no admitido.')
    if start > end or (end - start).days > 366:
        raise Invalid('Seleccione un período válido de hasta 367 días.')
    return start, end


def recipient_scope(vat, mode):
    vat = (vat or '').strip()
    ids = allowed_ids(vat, include_cedula=mode in ('cedula', 'both'))
    if mode == 'ruc':
        if len(vat) != 13:
            raise Invalid('La compañía no tiene un RUC de 13 dígitos.')
        return {vat}
    if mode == 'cedula':
        result = {x for x in ids if len(x) == 10}
        if not result:
            raise Invalid('No existe una cédula derivable del RUC natural de la compañía.')
        return result
    if mode == 'both' and len(vat) == 13 and len(ids) == 2:
        return ids
    raise Invalid('RUC y cédula solo se admiten para el mismo titular natural.')


def parse_keys(text):
    if len(text or '') > 26000:
        raise Invalid('Máximo 500 claves por consulta.')
    keys = list(dict.fromkeys(x for x in re.split(r'[\s,;]+', (text or '').strip()) if x))
    if not keys or len(keys) > 500 or any(not valid_key(k) for k in keys):
        raise Invalid('Ingrese de 1 a 500 claves de producción válidas de 49 dígitos.')
    return keys


def key_metadata(key, recipient):
    if not valid_key(key):
        raise Invalid('Clave inválida.')
    return dict(key=key, recipient=recipient, emitter=key[10:23], kind=key[8:10],
                issue_date=datetime.strptime(key[:8], '%d%m%Y').date(),
                series='-'.join((key[24:27], key[27:30], key[30:39])))
