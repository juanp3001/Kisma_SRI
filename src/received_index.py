"""Read SRI received-document TXT indexes without contacting the portal."""
import csv
import io
import re
from datetime import datetime
from .sri_xml import valid_key, ROOTS

REQUIRED = {"CLAVE_ACCESO", "IDENTIFICACION_RECEPTOR", "RUC_EMISOR",
            "FECHA_EMISION", "FECHA_AUTORIZACION", "SERIE_COMPROBANTE"}
MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50000

def read_index(raw, recipient_ids):
    """Return accepted unique records and row-level rejections.
    recipient_ids must be an explicitly validated set for the active company.
    No inferred equivalence between identification numbers.
    """
    allowed = set(recipient_ids)
    if not allowed or any(not isinstance(v, str) or not re.fullmatch(r"[0-9]{10}(?:[0-9]{3})?", v) for v in allowed):
        raise ValueError("Identificaciones autorizadas no válidas.")
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise ValueError("Tamaño TXT no admitido.")
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = raw.decode("cp1252")
    reader = csv.DictReader(io.StringIO(decoded, newline=""), delimiter="\t")
    if not reader.fieldnames or not REQUIRED.issubset(reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("Encabezado TXT SRI incompatible.")
    accepted, rejected, seen = [], [], set()
    duplicates = 0
    for number, row in enumerate(reader, 2):
        if number > MAX_ROWS + 1:
            raise ValueError("Demasiados registros.")
        if not any(row.values()):
            continue
        key = (row.get("CLAVE_ACCESO") or "").strip()
        recipient = (row.get("IDENTIFICACION_RECEPTOR") or "").strip()
        emitter = (row.get("RUC_EMISOR") or "").strip()
        series = (row.get("SERIE_COMPROBANTE") or "").strip()
        reason = None
        if None in row or any(v is None for v in row.values()):
            reason = "columnas"
        elif not valid_key(key) or key[23] != "2" or key[8:10] not in {"01", "03", "04", "05", "07"}:
            reason = "clave"
        elif recipient not in allowed:
            reason = "receptor"
        elif emitter != key[10:23] or series.replace("-", "") != key[24:39]:
            reason = "identidad"
        else:
            try:
                issued = datetime.strptime(row["FECHA_EMISION"].strip(), "%d/%m/%Y").date()
                authorized = datetime.strptime(row["FECHA_AUTORIZACION"].strip(), "%d/%m/%Y %H:%M:%S")
                if issued.strftime("%d%m%Y") != key[:8]:
                    reason = "fecha"
            except ValueError:
                reason = "fecha"
        if reason:
            rejected.append({"row": number, "reason": reason})
            continue
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        accepted.append({"key": key, "recipient": recipient, "emitter": emitter,
                         "series": series, "type": key[8:10],
                         "issued": issued.isoformat(), "authorized": authorized.isoformat()})
    return {"records": accepted, "rejected": rejected, "duplicates": duplicates}
