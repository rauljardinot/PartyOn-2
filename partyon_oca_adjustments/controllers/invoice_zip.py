from odoo import http
from odoo.http import content_disposition, request


class CustomerInvoiceZipController(http.Controller):

    @http.route(
        '/partyon_oca_adjustments/invoices/zip/<models("account.move"):invoices>',
        type='http', auth='user', methods=['GET'],
    )
    def download_invoice_zip(self, invoices):
        content = invoices._partyon_build_invoice_zip()
        return request.make_response(content, headers=[
            ('Content-Type', 'application/zip'),
            ('Content-Disposition', content_disposition('facturas-clientes.zip')),
            ('Cache-Control', 'no-store'),
        ])
