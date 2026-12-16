# Kismasoft Importador SRI — 18.0.1.0.9 (piloto)
Odoo **18 Community**, sin dependencia Enterprise. Motor de navegador separado de Odoo y adaptador SOAP anterior conservado. Código preliminar: no se ha probado la instalación en Odoo real ni el portal en vivo. No activar en producción sin las pruebas indicadas.

## Novedades 0.9 — importación inteligente de compras
- Desde Contabilidad > Proveedores > Comprobantes recibidos SRI, aplicar el filtro **Facturas listas para revisar**, abrir una factura y pulsar **Revisar e importar factura**. Solo se habilita para XML archivado tipo 01 no vinculado. Es una factura individual por revisión, no una contabilización masiva.
- El asistente valida de nuevo el XML autorizado de producción, SHA-256, identidad, receptor, moneda y detalle. Muestra importes originales, proveedor por RUC exacto (incluidos avisos sobre archivados), diario de compras y cada línea. Si el proveedor no está registrado, la opción Crear proveedor toma razón social, RUC y dirección del XML; no se modifican proveedores preexistentes.
- Sugerencias por código del proveedor (cuando se dispone de catálogo de proveedores y permisos), código interno/auxiliar, nombre normalizado exacto y similitud de nombre. Máximo cinco candidatos por línea; son puntuaciones heurísticas y nunca confirman una coincidencia. Seleccione **Usar existente**, **Crear producto** o **Sin producto (gasto)**. Para producto nuevo use el icono de detalle de la línea, elija servicio, bien sin seguimiento o bien con inventario (si la app Inventario está instalada), categoría y unidad. Confirme que la cantidad del XML corresponde a la unidad elegida; el XML no garantiza una unidad de medida interoperable.
- Cada línea necesita el impuesto de compras configurado, porcentaje de IVA compatible con el XML (sin precio incluido) y una cuenta válida de gasto/costo/activo en la compañía. No se crean impuestos ni cuentas. Los códigos de IVA al 0% pueden tener distintos significados fiscales: seleccione explícitamente el impuesto correspondiente y confirme la revisión. El asistente no aplica retenciones ni intenta calcularlas automáticamente. Revise fiscal position, gastos, activos, valoración y vencimientos antes de publicar el borrador.
- Se conservan cantidad, precio, descuento, importe y clave de acceso del XML. Se reconocen diferencias de redondeo pequeñas: hasta un centavo por línea de IVA, y máximo 0,10 USD o un centavo por línea (el menor) para las diferencias agregadas de base/IVA, siempre que la cabecera y sus grupos sean coherentes. Se solicita confirmación adicional; **no se fuerza ni modifica el importe**. El subtotal, IVA y total reales calculados por Odoo deben igualar los de cabecera, o se revierte el intento, incluyendo maestros nuevos. Las facturas con diferencias que la configuración de Odoo no reproduzca deben revisarse manualmente.
- Al confirmar: comprobación de duplicados por compañía/clave, vinculaciones existentes y coincidencia serie/RUC comercial (incluso cancelados). Nuevo campo técnico único por compañía en account.move; se usa la referencia de factura y, cuando está disponible en la localización Community, el tipo/número de factura LATAM. No se rellenan campos de localizaciones personalizadas desconocidas. La nueva factura queda en borrador y conserva el XML y el RIDE previamente verificado como adjuntos privados.
- No se modifican inventarios, recepciones, costos de productos existentes, pagos, asientos contabilizados ni retenciones. Un producto con inventario se configura para seguimiento, pero las cantidades físicas se gestionan en Inventario, no por importar la factura. No se requiere Enterprise.
- Límites del piloto: facturas USD con un IVA porcentual por línea, hasta 200 líneas. Otros impuestos, propinas, divisas o estructuras especiales se suspenden para revisión; notas de crédito y retenciones mantienen el flujo de archivo/vinculación existente. La coincidencia de impuestos por importe no certifica la clasificación fiscal: debe confirmarla el usuario. El asistente no reemplaza la revisión contable o las pruebas de la localización instalada.
- Comprobación offline: 77 pruebas (incluye parser sintético, diferencias, coincidencias, guardas y vistas); adicionalmente se leyeron cuatro XML reales privados, 44 líneas en total, tres con diferencias de redondeo. No se incluyen datos fiscales. Lectura no equivale a creación de un borrador en Odoo; no se ha ejecutado una instalación ni validación ORM en el servidor real.
- Prueba de aceptación en copia de Odoo 18: actualizar sin desinstalar, abrir una factura pequeña sin diferencias, elegir proveedor e impuestos/cuentas existentes, confirmar que se crea un borrador con los mismos totales y archivos; intentar repetir, probar un proveedor/producto nuevo, verificar que no se alteran existencias, y probar una factura con redondeo. Revisar la localización contable y fiscal instalada. Solo después de aceptar todas las pruebas usarlo en la base de producción.

## Novedades 0.8 — interfaz de trabajo
- Pantalla de descarga con tarjetas seleccionables por comprobante: factura azul, liquidación verde, nota de crédito violeta, nota de débito ámbar y retención gris azulado. Las acciones Seleccionar todos / Limpiar solo cambian los filtros del asistente.
- Acciones Portal y recuperación local separadas visualmente; el botón de descarga del portal sigue disponible solo para fechas y RUC. La instrucción cambia según el motor seleccionado.
- Seguimiento del lote: totales identificados hasta ese momento, XML archivados, RIDE verificados, archivos incompletos, vinculados y reutilizados. Historial con pestañas para comprobantes, archivos y páginas; los recuentos no se presentan como un porcentaje definitivo del SRI.
- Bandeja con tipo y estado en badges, filtros por tipos, columnas XML / RIDE y vinculación. Ficha con archivos, vinculación y trazabilidad en secciones separadas.
- Programación y recuperación local con el mismo diseño. CSS local cargado en `web.assets_backend`, sin JavaScript propio, librerías externas ni cambios de tema global. No se modifica el motor de descarga, los modelos de archivo o vinculación, ni la separación de compañías.
- Actualizar `kisma_sri_import` sin desinstalar; reiniciar Odoo y recargar el navegador para regenerar assets. Validar las vistas y acciones primero en una copia de pruebas. Se ha comprobado la estructura XML y la lógica offline; la instalación y la apariencia dentro de un servidor Odoo real aún requieren prueba.
- La previsualización visual enviada aparte usa datos ficticios y no es una captura del entorno Odoo conectado al SRI.

## Avances desde 0.6 — conexión opcional al Dashboard
- Motor seleccionable por lote y plan: agente manual (predeterminado) o conexión Dashboard. La API pública solo reclama el motor manual. El sistema conserva una sola ejecución portal activa por compañía.
- El Dashboard revisado (18.0.1.0.54) cifra la credencial y cierra el navegador después de cada consulta fiscal; no conserva una sesión lista para reutilizar. El puente local abre una nueva sesión normal, comprueba la identidad mediante la respuesta del perfil y navega a recibidos usando **el mismo contexto efímero**. Nunca exporta cookies, ViewState ni token.
- No requiere instalar Dashboard para usar el importador manual. Para el nuevo motor verifica módulo instalado, credencial validada (no pendiente), compañía, RUC, base y llave de cifrado del servidor; rechaza bases neutralizadas. El usuario del runner debe ser contable autorizado, no superusuario ni administrador del sistema. Bloqueo compartido con el Dashboard evita competir por la autenticación o cambiar la clave durante una descarga.
- Una transacción corta por evento, con confirmación persistente. Tiempo de ejecución objetivo máximo 45 minutos por lote; el supervisor debe imponer un límite externo de 50 minutos. Si la navegación o identidad no se verifica, lote pausado. En el historial se puede pasar un lote pausado a **Usar agente manual** y reanudar desde el último checkpoint sin repetir archivos confirmados.
- La programación Odoo sigue generando lotes; un runner local separado reclama los de Dashboard. El cron no abre navegador por sí solo. No se ha probado aún la transición real del perfil Angular a recibidos JSF ni la autenticación sin interacción; un CAPTCHA o hand-off distinto puede requerir el agente visible. No se eluden barreras ni se envían credenciales a otros dominios.

### Configuración del runner Dashboard (solo piloto, servidor controlado)
1. Actualizar el importador desde el ZIP (no desinstalar), mantener el Dashboard instalado y validar su conexión SRI. Confirmar que la copia de prueba **no es una base neutralizada** y que el acceso a datos fiscales está autorizado; no quitar la neutralización de una copia para forzar el motor. Probar primero manual.
2. Preparar una imagen/proceso Odoo dedicado, con la misma versión de Odoo, addons, acceso a BD y filestore y llave existente `KISMA_SRI_KEY_FILE`. No copiar la llave a repositorio ni a otra BD. Instalar Playwright y pypdf en **el Python que ejecutará Odoo shell**, y el navegador correspondiente (`python -m playwright install firefox` o Chromium); agregar dependencias de sistema en la imagen. La variable `KISMA_SRI_PYTHON` del Dashboard no se utiliza aquí: el runner es un proceso Odoo shell separado. No habilitar trazas HTTP, Playwright, SQL debug, volcados de memoria ni grabación de sesiones; ejecutar con cuenta OS restringida y permisos mínimos. No usar la API web del Odoo para obtener credenciales. El runner y Dashboard deben compartir PostgreSQL directo o un pool en modo sesión (no PgBouncer en modo transacción) para que el bloqueo de sesión sea seguro.
3. Crear usuario Odoo activo dedicado a la compañía y grupo de administrador contable (sin grupo de administrador de sistema). Tomar sus identificadores reales. En el servidor (adaptar binario, BD y configuración):

   ```sh
   export KISMA_SRI_DASHBOARD_ENABLED=1
   export KISMA_SRI_COMPANY_ID=ID_COMPANIA
   export KISMA_SRI_USER_ID=ID_USUARIO_CONTABLE
   export KISMA_SRI_BROWSER=firefox
   printf '%s\n' 'from odoo.addons.kisma_sri_import.agent.dashboard_runner import run; print(run(env))' | timeout --kill-after=15s 50m odoo shell -c /etc/odoo/odoo.conf -d NOMBRE_BD --no-http
   ```

   Sustituir los marcadores; el proceso no recibe contraseñas ni tokens como argumentos. El usuario que invoca Odoo shell debe ser el operador autorizado del servidor, no un usuario remoto. Resultados fijos: `disabled`, `configuration`, `neutralized`, `busy`, `idle`, `done`, `session`, `portal`, `file`, `stop`, `lease_unconfirmed`. En error revisar el historial; si el proceso muere, la concesión expira. No ejecutar una segunda instancia de Odoo HTTP para ello.
4. En Descargas SRI seleccionar motor **Conexión Kisma Dashboard (piloto)**, RUC y un tipo/periodo corto. Ejecutar el comando una vez; revisar historial y adjuntos. Después repetir el lote, validar duplicados, expiración y modo manual. Si falla la transición entre aplicaciones o aparece verificación del portal, pausar y usar la opción manual; no intentar desactivar mecanismos de protección.
5. Solo tras aceptar las pruebas, configurar el comando en un timer/supervisor local cada 5 minutos (una instancia por empresa; sin reinicio inmediato ante fallos), y un plan diario con motor Dashboard. El bloqueo impide concurrencia; el timer ejecuta un lote y termina; ir.cron crea ventanas. Sin timer, los lotes Dashboard quedan en cola. No activar en producción sin pruebas de instalación, acceso, aislamiento y descarga reales.

## Avances anteriores desde 0.5
- Control de cada página: total declarado por PrimeFaces, número de página, filas reales y solicitadas; la consulta no se marca completa ante páginas faltantes, duplicadas, total cambiado o archivos pendientes. Rango parcial por fecha del XML/clave; se recorre el mes completo mediante los filtros del portal. El agente detecta repetición de cualquier clave mensual (el servidor también comprueba las claves solicitadas y el hash de cada página).
- Registro persistente por comprobante: intentos XML/RIDE, estado separado, reutilización, error categorizado, documento archivado y último evento. Máximo 10 intentos por formato por lote, con pausa en errores. En reanudación se reconsulta desde la primera página de la ventana pendiente sin descargar los archivos ya verificados.
- RIDE: comparación inequívoca de los 49 dígitos extraídos del texto del PDF con el XML, en agente **y servidor**. No se acepta PDF cifrado, sin clave, con varias claves distintas o superior a 8 MB/50 páginas; revisión. No se hace OCR ni se verifica criptográficamente la firma. Los RIDE ya archivados en 0.5 no se consideran verificados hasta comprobarlos; no se eliminan ni sobrescriben automáticamente. No se reenvía al documento contable un RIDE sin verificación.
- Plan diario: cursor de cobertura confirmada solo avanza cuando todas las consultas y archivos del lote se completan. Recuperación histórica por ventanas de hasta 31 días con solapamiento configurable; como máximo un lote programado por día y compañía.
- Cambios visuales mínimos de operación (contadores y detalle), no rediseño. Se mantiene la opción de recuperación XML local/SOAP.

## Alcance y límites
El agente Playwright abre Chromium visible; el operador inicia sesión y navega a Comprobantes electrónicos recibidos. No guarda contraseñas del SRI ni exporta cookies/tokens; no simula la resolución del CAPTCHA, reCAPTCHA ni otros controles. Ante sesión expirada, verificación, 403/429, cambio del DOM, tiempo agotado u otro error pausa el lote. No se automatizan reintentos contra barreras de seguridad. El agente manual usa su propio contexto autenticado; el motor Dashboard no reutiliza cookies de consultas previas, abre un contexto autenticado nuevo. Si se reinicia, requiere autenticación normal. El motor portal de esta fase usa RUC; la alternativa local por cédula/ambos sigue disponible. La descarga del TXT oficial no está confirmada ni implementada; ZIP generado localmente, máximo 25 MB.

Los selectores del formulario y la paginación se derivaron de tráfico real; la captura no incluyó las respuestas de descarga ni todos los cambios de página. Playwright usa eventos normales de descarga; si el portal abre archivos en visor en vez de descargar, se pausa para adaptar la implementación. No es una garantía de descarga 100% desatendida.

## Instalación en copia de pruebas
1. Respaldar BD/filestore. Extraer el ZIP o clonar la rama y copiar solamente la carpeta `kisma_sri_import` a addons personalizados. Si actualiza 0.5 o 0.6, sustituir la carpeta completa **sin desinstalar**. Reiniciar Odoo antes de actualizar y después. Ejemplo Docker (adaptar nombre del contenedor y BD):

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

   Sustituir URL, BD, usuario, ID real de compañía y RUC autorizado. HTTP solo localhost, HTTPS para remoto. En Linux/macOS usar `python3 -m venv .venv`, `.venv/bin/python` y variables `export`; Chromium puede requerir dependencias del sistema. Para el agente manual no instalar Playwright en el worker Odoo. El motor Dashboard requiere un proceso shell separado, como se indica arriba. El agente no requiere acceso a PostgreSQL. Actualizar agente y addon juntos: protocolo 2; un agente 0.5 no puede reclamar un trabajo 0.6.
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
