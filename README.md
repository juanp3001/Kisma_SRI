# Kismasoft Importador SRI

Módulo independiente para Odoo 18 Community, Ecuador. Desarrollo inicial; todavía no listo para instalar.

## Alcance
- Contabilidad > Proveedores > Facturas: bandeja de comprobantes recibidos y revisión antes de importar.
- Consulta por identificación, período y tipo, mediante sesión autorizada del contribuyente; respetar reCAPTCHA y renovar sesión cuando corresponda.
- Recuperación por clave de acceso mediante el servicio de autorización SRI; archivo por compañía, validación de destinatario, control de duplicados y reintentos limitados.
- Facturas en borrador, conciliación con documentos existentes, sugerencias de productos y precios por margen o recargo. No contabilizar automáticamente.
- Conservar los XML existentes del Dashboard durante la migración. No desinstalar el Dashboard ni eliminar sus modelos antes de probar la transferencia.

## Arquitectura
Nombre técnico previsto: `kisma_sri_import`. Dependencias previstas: account, web. El motor de recuperación no debe depender del Dashboard. La integración de autenticación debe separar las credenciales por base de datos y compañía. El adaptador actual del Dashboard cierra su contexto de navegador al finalizar la consulta, por lo que compartir estado de conexión requiere un diseño adicional. Nunca reutilizar tokens de capturas HAR ni publicar credenciales, XML reales o datos fiscales en GitHub.

## Estado inicial
La recuperación por clave se reutiliza desde el código del Dashboard .55 (LGPL-3). Pendiente: integración ORM, consulta autenticada por período, archivo persistente, interfaz, migración y pruebas en Odoo 18. No se ha validado una descarga automática completa por período.

Autor: Kismasoft Sistemas Empresariales.
