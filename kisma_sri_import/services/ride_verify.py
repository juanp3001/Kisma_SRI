"""Conservative comparison of the RIDE PDF and XML access key."""
import io
import re

class RideError(ValueError):
    pass

def verify_key(raw, expected):
    if not isinstance(expected,str) or not re.fullmatch(r'[0-9]{49}',expected):
        raise RideError('Clave esperada incorrecta.')
    if not raw or len(raw)>8*1024*1024 or not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-2048:]:
        raise RideError('RIDE no reconocible como PDF.')
    try:
        from pypdf import PdfReader
    except ImportError:
        try:
            from PyPDF2 import PdfReader
        except ImportError:
            raise RideError('Verificador PDF no instalado (pypdf o PyPDF2).') from None
    try:
        reader=PdfReader(io.BytesIO(raw),strict=False)
        if reader.is_encrypted or not 1<=len(reader.pages)<=50:
            raise RideError('RIDE cifrado o número de páginas fuera del límite.')
        keys=set()
        for pg in reader.pages:
            text=pg.extract_text() or ''
            if len(text)>500000:
                raise RideError('Contenido PDF demasiado grande.')
            keys.update(re.findall(r'(?<![0-9])[0-9]{49}(?![0-9])',text))
    except RideError:
        raise
    except Exception:
        raise RideError('No fue posible leer la clave del RIDE.') from None
    if keys!={expected}:
        raise RideError('La clave del RIDE no coincide de forma inequívoca con el XML.')
    return True
