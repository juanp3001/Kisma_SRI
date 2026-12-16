# Kismasoft Importador SRI — 18.0.1.0.6 (piloto)
Odoo **18 Community**, sin dependencia Enterprise. Motor de navegador separado de Odoo y adaptador SOAP anterior conservado. Código preliminar: no se ha probado la instalación en Odoo real ni el portal en vivo. No activar en producción sin las pruebas indicadas.

## Avances desde 0.5
- Control de cada página: total declarado por PrimeFaces, número de página, filas reales y solicitadas; la consulta no se marca completa ante páginas faltantes, duplicadas, total cambiado o archivos pendientes. Rango parcial por fecha del XML/clave; se recorre el mes completo mediante los filtros del portal. El agente detecta repetición de cualquier clave mensual (el servidor también comprueba las claves solicitadas y el hash de cada página).
- Registro persistente por comprobante: intentos XML/RIDE, estado separado, reutilización, error categorizado, documento archivado y último evento. Máximo 10 intentos por formato por lote, con pausa en errores. En reanudación se reconsulta desde la primera página de la ventana pendiente sin descargar los archivos ya verificados.
- RIDE: comparación inequívoca de los 49 dígitos extraídos del texto del PDF con el XML, en agente **y servidor**. No se acepta PDF cifrado, sin clave, con varias claves distintas o superior a 8 MB/50 páginas; revisión. No se hace OCR ni se verifica criptográficamente la firma. Los RIDE ya archivados en 0.5 no se consideran verificados hasta comprobarlos; no se eliminan ni sobrescriben automáticamente. No se reenvía al documento contable un RIDE sin verificación.
- Plan diario: cursor de cobertura confirmada solo avanza cuando todas las consultas y archivos del lote se completan. Recuperación histórica por ventanas de hasta 31 días con solapamiento configurable; como máximo un lote programado por día y compañía.
- Cambios visuales mínimos de operación (contadores y detalle), no rediseño. Se mantiene la opción de recuperación XML local/SOAP.

## Alcance y límites
El agente Playwright abre Chromium visible; el operador inicia sesión y navega a Comprobantes electrónicos recibidos. No guarda contraseñas del SRI ni exporta cookies/tokens; no simula la resolución del CAPTCHA, reCAPTCHA ni otros controles. Ante sesión expirada, verificación, 403/429, cambio del DOM, tiempo agotado u otro error pausa el lote. No se automatizan reintentos contra barreras de seguridad. El agente no reutiliza todavía directamente la sesión del Dashboard; usa su propio contexto autenticado. Si se reinicia, requiere autenticación normal. El motor portal de esta fase usa RUC; la alternativa local por cédula/ambos sigue disponible. La descarga del TXT oficial no está confirmada ni implementada; ZIP generado localmente, máximo 25 MB.

Los selectores del formulario y la paginación se derivaron de tráfico real; la captura no incluyó las respuestas de descarga ni todos los cambios de página. Playwright usa eventos normales de descarga; si el portal abre archivos en visor en vez de descargar, se pausa para adaptar la implementación. No es una garantía de descarga 100% desatendida.

## Instalación en copia de pruebas
1. Respaldar BD/filestore. Extraer el ZIP o clonar la rama y copiar solamente la carpeta `kisma_sri_import` a addons personalizados. Si actualiza 0.5, sustituir la carpeta completa **sin desinstalar**. Reiniciar Odoo antes de actualizar y después. Ejemplo Docker (adaptar nombre del contenedor y BD):

   ```sh
   docker restart odoo18
   docker exec odoo18 /entrypoint.sh odoo -d odoo_test -u kisma_sri_import --stop-after-init --no-http
   docker restart odoo18
   ```

   Usar `-i` en instalación nueva. Si la actualización falla, no continuar contra producción; restaurar una copia del respaldo con su versión correspondiente.
2. Odoo requiere Python requests y lxml (existentes) y para verificar RIDE necesita pypdf o PyPDF2 con PdfReader. Comprobar antes de probar RIDE:

   ```sh
   docker exec odoo18 python3 -c "from importlib.util import find_spec; assert find_spec('pypdf') or find_spec('PyPDF2')"
   ```

   Si falta, incorporar pypdf (>=5,<7) a las dependencias del entorno Python/imagen Docker de Odoo, o un PyPDF2 compatible disponible en instalación existente. No se fuerza una nueva dependencia para instalar la actualización; sin verificador el XML permanece recuperable, pero los RIDE nuevos se rechazan y la descarga del lote queda pausada. No modificar el Python del contenedor productivo de forma improvisada.
3. Crear usuario dedicado con permisos contables apropiados para una sola compañía autorizada y generar una clave API Odoo. El agente solicita la clave por terminal ocultando entrada y no la guarda. Mantenerla privada y revocable. No usar administrador general.
4. En PC del operador (Windows PowerShell; adaptaciones locales según entorno):

   ```powershell
   cd C:/ruta/kisma_sri_import
   python -m venv .venv
   ./.venv/Scripts/python.exe -m pip install -r agent/requirements.txt
   ./.venv/Scripts/python.exe -m playwright install chromium
   $env:ODOO_URL = "http://localhost:8069"
   $env:ODOO_DB = "odoo_test"
   $env:ODOO_USER = "usuario-contable"
   $env:ODOO_COMPANY_ID = "1"
   $env:KISMA_SRI_RUC = "RUC_REAL_DE_LA_COMPANIA"
   ./.venv/Scripts/python.exe agent/run.py
   ```

   Sustituir URL, BD, usuario, ID real de compañía y RUC autorizado. HTTP solo localhost, HTTPS para remoto. En Linux/macOS usar `python3 -m venv .venv`, `.venv/bin/python` y variables `export`; Chromium puede requerir dependencias del sistema. No instalar Playwright en el worker Odoo. El agente no requiere acceso a PostgreSQL. Actualizar agente y addon juntos: protocolo 2; un agente 0.5 no puede reclamar un trabajo 0.6.
5. Autenticar normalmente en Chromium, verificar la cuenta y navegar a recibidos. Pulsar Enter en consola para iniciar espera de trabajos. No abrir cuentas de otros contribuyentes en este contexto.
6. Contabilidad > Proveedores > Descargas SRI: seleccionar un rango corto, RUC y tipo comprobante, pulsar **Descargar XML y RIDE del portal**. Historial portal SRI muestra páginas, documentos, archivos incompletos, RIDE verificados, vínculo contable y resultado.
7. En caso de error, corregir el portal o revisar el archivo, reanudar el lote en Odoo y pulsar Enter en la terminal. Si se cae el agente, la concesión de 5 minutos caduca y el cron pausa el trabajo. En caso de agotar intentos o discrepancia, usar revisión o cerrar parcialmente y crear nueva consulta. No se supone cobertura completa por cerrar parcial.
8. Para planificar diariamente: Contabilidad > Proveedores > Programación portal SRI. Un plan por empresa, desactivado inicialmente. El cron encola la ventana y el agente reclama si está activo. La cobertura confirmada se actualiza al finalizar correctamente el lote. Cierre parcial o interrupción no adelanta el cursor; las ventanas se acotan a 31 días y, si hay atraso, el plan recupera una ventana por día. El cron no abre ventana de navegador por sí solo. Los planes 0.5 no tienen historial de cobertura confirmada, por lo que revisar manualmente fechas anteriores tras actualizar.

## Vinculación y seguridad
- XML: valida contenedor de autorización producción, clave/dígito verificador, emisor, receptor, tipo, fecha, serie; no verifica criptográficamente XAdES. Los bytes descargados se conservan. XML diferente de uno existente (incluido envoltorio SOAP) queda en revisión sin sobrescribir. No se publican asientos ni se modifica stock.
- Factura/nota de crédito recibida: busca coincidencia única por compañía, partner comercial RUC, tipo de movimiento, referencia o campo de autorización disponible, fecha, USD y monto redondeado. Se adjuntan XML/RIDE verificado a cuenta contable con permisos del usuario. Si no existe, se mantiene pendiente y se puede pulsar Vincular documento. Liquidaciones, notas de débito y retenciones se archivan, pero el matching contable queda en revisión hasta implementar el adaptador exacto de la localización instalada. No se incluye aún flujo de emitidos.
- Control por compañía y clave, reglas de acceso contable y usuario dedicado; concesión temporal ligada al usuario, hash de token, bloqueo transaccional. Una descarga activa por compañía. No usar HAR, claves, cookies ni archivos fiscales en Git. No registrar cuerpos completos o habilitar trazas HTTP/RPC con datos sensibles. Adecuar backups, permisos y almacenamiento al contenido tributario.
- Página auditada registra cantidades y hash (no conserva claves mensuales fuera del rango solicitado). Los comprobantes elegibles mantienen su registro. Los PDFs se analizan como datos, con límite de bytes/páginas; parser actualizado y recursos acotados. El matching por texto no demuestra validez fiscal o integridad criptográfica.

## Pruebas
Desde el módulo: `python -m unittest discover -s tests_offline -v` con requests, lxml, pypdf y reportlab. Pruebas sintéticas: 137 documentos / 3 páginas, páginas repetidas/incompletas, consulta vacía, fallo de RIDE después de XML y reanudación solo del PDF, coincidencias válidas e incompatibles, cursor de planificación y comprobación de vistas. No se incluyen documentos reales ni HAR.

Validación local adicional (no publicada): 120 filas visibles de dos capturas independientes, cuatro pares XML/RIDE reales verificados por clave. No equivale a prueba de descarga en línea. Hacer primero prueba con 1–3 comprobantes, luego 3 páginas y reconsulta, sesión vencida, caso con PDF sin clave, compañía distinta y duplicado. Confirmar los archivos y permisos de adjunto antes de activar programación. Validar instalación/actualización real de Odoo 18 y posteriormente adaptación al API/cron de Odoo 19. El módulo no ha sido probado en Odoo 19.
