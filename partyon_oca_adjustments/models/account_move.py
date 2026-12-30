import io
import re
import zipfile

from odoo import _, models
from odoo.exceptions import AccessError, UserError


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _partyon_check_invoice_zip_selection(self):
        if not self.env.user.has_group('base.group_user'):
            raise AccessError(_("Solo los usuarios internos pueden exportar facturas."))
        if not self:
            raise UserError(_("Selecciona al menos una factura de cliente."))
        self.check_access('read')
        if self != self.exists():
            raise UserError(_("Alguna de las facturas seleccionadas ya no existe."))
        if any(move.move_type != 'out_invoice' or move.state != 'posted' for move in self):
            raise UserError(_("Selecciona solo facturas de cliente contabilizadas."))
        self.line_ids.check_access('read')

    def action_partyon_download_invoice_zip(self):
        self._partyon_check_invoice_zip_selection()
        ids = ','.join(map(str, self.ids))
        return {
            'type': 'ir.actions.act_url',
            'url': f'/partyon_oca_adjustments/invoices/zip/{ids}',
            'target': 'download',
        }

    def _partyon_build_invoice_zip(self):
        self._partyon_check_invoice_zip_selection()
        sender = self.env['account.move.send']
        filenames = set()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for invoice in self:
                pdf = invoice.invoice_pdf_report_id.raw
                if not pdf:
                    report = sender._get_default_pdf_report_id(invoice).with_company(invoice.company_id).with_context(
                        report_pdf_no_attachment=True,
                    )
                    pdf, _report_type = report._render_qweb_pdf(report.id, res_ids=invoice.ids)
                if not pdf or not pdf.startswith(b'%PDF-'):
                    raise UserError(_("No se pudo obtener un PDF válido para la factura %s.", invoice.name))

                stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', invoice.name or '').strip(' .')[:180]
                stem = stem or f'factura-{invoice.id}'
                filename = f'{stem}.pdf'
                index = 2
                while filename.casefold() in filenames:
                    filename = f'{stem} ({index}).pdf'
                    index += 1
                filenames.add(filename.casefold())
                archive.writestr(filename, pdf)
        return buffer.getvalue()
