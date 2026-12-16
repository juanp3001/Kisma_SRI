{
    'name': 'Kismasoft - Importador SRI',
    'version': '18.0.1.0.11',
    'summary': 'Bandeja y recuperación de comprobantes electrónicos recibidos Ecuador',
    'author': 'Kismasoft Sistemas Empresariales',
    'category': 'Accounting/Accounting',
    'license': 'LGPL-3',
    'depends': ['account', 'web'],
    'external_dependencies': {'python': ['requests', 'lxml']},
    'data': ['security/ir.model.access.csv', 'security/rules.xml', 'views/received.xml', 'views/bill_review.xml', 'views/catalog_review.xml', 'views/download.xml', 'views/portal.xml', 'data/cron.xml'],
    'assets': {'web.assets_backend': ['kisma_sri_import/static/src/css/kisma_sri.css']},
    'installable': True,
    'application': True,
}
