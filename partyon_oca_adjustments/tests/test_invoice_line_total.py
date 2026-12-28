from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import Form, tagged


@tagged('post_install', '-at_install')
class TestInvoiceLineTotal(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tax_sale_excluded = cls.tax_sale_a.copy({
            'name': 'VAT 21% excluded',
            'amount_type': 'percent',
            'amount': 21,
            'price_include_override': 'tax_excluded',
        })
        cls.tax_purchase_included = cls.tax_purchase_a.copy({
            'name': 'VAT 21% included',
            'amount_type': 'percent',
            'amount': 21,
            'price_include_override': 'tax_included',
        })

    def _invoice_form(self, move_type):
        move_form = Form(self.env['account.move'].with_context(default_move_type=move_type),
                         view='account.view_move_form')
        move_form.partner_id = self.partner_a
        move_form.invoice_date = fields.Date.today()
        return move_form

    def test_sales_total_uses_quantity_and_discount(self):
        move_form = self._invoice_form('out_invoice')
        with move_form.invoice_line_ids.new() as line_form:
            line_form.product_id = self.product_a
            line_form.quantity = 2
            line_form.discount = 10
            line_form.tax_ids.clear()
            line_form.tax_ids.add(self.tax_sale_excluded)
            line_form.partyon_price_total_input = 217.80
            self.assertAlmostEqual(line_form.price_unit, 100)
        move = move_form.save()
        line = move.invoice_line_ids
        self.assertAlmostEqual(line.price_unit, 100)
        self.assertAlmostEqual(line.price_subtotal, 180)
        self.assertAlmostEqual(move.amount_total, 217.80)
        self.assertEqual(line.tax_ids, self.tax_sale_excluded)
        self.assertEqual(line.discount, 10)

        with Form(move, view='account.view_move_form') as edit_form:
            with edit_form.invoice_line_ids.edit(0) as line_form:
                line_form.quantity = 3
                self.assertAlmostEqual(line_form.partyon_price_total_input, 326.70)
                self.assertAlmostEqual(line_form.price_unit, 100)
                line_form.discount = 0
                self.assertAlmostEqual(line_form.partyon_price_total_input, 363)
                self.assertAlmostEqual(line_form.price_unit, 100)
                line_form.tax_ids.clear()
                self.assertAlmostEqual(line_form.partyon_price_total_input, 300)
                self.assertAlmostEqual(line_form.price_unit, 100)
                line_form.price_unit = 45
                self.assertAlmostEqual(line_form.partyon_price_total_input, 135)
                line_form.partyon_price_total_input = 150
                self.assertAlmostEqual(line_form.price_unit, 50)
        self.assertAlmostEqual(line.price_unit, 50)
        self.assertAlmostEqual(line.partyon_price_total_input, 150)

    def test_purchase_total_respects_price_included_vat(self):
        move_form = self._invoice_form('in_invoice')
        with move_form.invoice_line_ids.new() as line_form:
            line_form.product_id = self.product_a
            line_form.quantity = 2
            line_form.tax_ids.clear()
            line_form.tax_ids.add(self.tax_purchase_included)
            line_form.partyon_price_total_input = 242
            self.assertAlmostEqual(line_form.price_unit, 121)
        move = move_form.save()
        self.assertAlmostEqual(move.invoice_line_ids.price_unit, 121)
        self.assertAlmostEqual(move.amount_untaxed, 200)
        self.assertAlmostEqual(move.amount_tax, 42)
        self.assertAlmostEqual(move.amount_total, 242)

    def test_mixed_price_included_and_excluded_taxes(self):
        included_tax = self.tax_sale_excluded.copy({
            'name': 'VAT 10% included',
            'amount': 10,
            'price_include_override': 'tax_included',
        })
        move_form = self._invoice_form('out_invoice')
        with move_form.invoice_line_ids.new() as line_form:
            line_form.product_id = self.product_a
            line_form.tax_ids.clear()
            line_form.tax_ids.add(self.tax_sale_excluded)
            line_form.tax_ids.add(included_tax)
            line_form.partyon_price_total_input = 131
            self.assertAlmostEqual(line_form.price_unit, 110)
        self.assertAlmostEqual(move_form.save().amount_total, 131)

    def test_invalid_total_keeps_the_existing_unit_price(self):
        self.env.company.tax_calculation_rounding_method = 'round_per_line'
        move_form = self._invoice_form('out_invoice')
        with move_form.invoice_line_ids.new() as line_form:
            line_form.product_id = self.product_a
            line_form.price_unit = 1
            line_form.tax_ids.clear()
            line_form.tax_ids.add(self.tax_sale_excluded)
            # At 21%, the next total after 0.02 is 0.04 with per-line rounding.
            line_form.partyon_price_total_input = 0.03
            self.assertAlmostEqual(line_form.price_unit, 1)
            self.assertAlmostEqual(line_form.partyon_price_total_input, 1.21)
            line_form.discount = 100
            line_form.partyon_price_total_input = 7
            self.assertAlmostEqual(line_form.price_unit, 1)
            self.assertAlmostEqual(line_form.partyon_price_total_input, 0)
            line_form.discount = 0
            line_form.partyon_price_total_input = 0
            self.assertAlmostEqual(line_form.price_unit, 0)
        self.assertAlmostEqual(move_form.save().amount_total, 0)
