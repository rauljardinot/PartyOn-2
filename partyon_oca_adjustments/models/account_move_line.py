from odoo import _, api, fields, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    partyon_price_total_input = fields.Monetary(
        string='Total línea con IVA',
        currency_field='currency_id',
        compute='_compute_partyon_price_total_input',
        readonly=False,
        help='Importe total de la línea después del descuento y con los impuestos aplicados. '
             'Al editarlo se recalcula el precio unitario.',
    )

    @api.depends('price_total')
    def _compute_partyon_price_total_input(self):
        for line in self:
            line.partyon_price_total_input = line.price_total

    @api.onchange('partyon_price_total_input')
    def _onchange_partyon_price_total_input(self):
        for line in self:
            move = line.move_id
            currency = line.currency_id
            if (move.move_type not in ('out_invoice', 'in_invoice') or move.state != 'draft'
                    or line.display_type != 'product' or not currency):
                continue

            total = line.partyon_price_total_input
            # A change in the computed total is not an edit to the field.
            if currency.compare_amounts(total, line.price_total) == 0:
                continue

            if not line.quantity or line.discount == 100.0:
                message = _('Introduce una cantidad distinta de cero y un descuento distinto del 100 % '
                            'antes de editar el total con IVA.')
            else:
                price_unit = line._partyon_get_price_unit_from_total(total)
                if price_unit is not None:
                    line.price_unit = price_unit
                    continue
                message = _('No se pudo obtener ese total con los impuestos y el redondeo de esta línea. '
                            'Se ha mantenido el precio unitario anterior.')

            line.partyon_price_total_input = line.price_total
            return {'warning': {'title': _('Total línea con IVA'), 'message': message}}

    def _partyon_get_price_unit_from_total(self, total):
        self.ensure_one()
        company = self.move_id.company_id
        tax_model = self.env['account.tax']
        base_line = self.move_id._prepare_product_base_line_for_taxes_computation(self)
        currency = base_line['currency_id']
        quantity = base_line['quantity']
        quantity_after_discount = quantity * (1 - base_line['discount'] / 100.0)
        rounding_methods = ['round_globally']
        if company.tax_calculation_rounding_method == 'round_per_line':
            rounding_methods.append('round_per_line')

        for rounding_method in rounding_methods:
            # Start from the gross total, then keep only the taxes that Odoo
            # normally includes in price_unit.
            details = base_line['tax_ids']._get_tax_details(
                price_unit=total / quantity,
                quantity=quantity,
                precision_rounding=currency.rounding,
                rounding_method=rounding_method,
                product=base_line['product_id'],
                product_uom=base_line['product_uom_id'],
                special_mode='total_included',
                filter_tax_function=base_line['filter_tax_function'],
            )
            price_unit = (details['total_excluded'] + sum(
                data['tax_amount'] for data in details['taxes_data']
                if data['price_include'] and data['tax'].price_include
            )) / quantity_after_discount

            # Validate against the same rounded tax calculation as price_total.
            base_line['price_unit'] = price_unit
            tax_model._add_tax_details_in_base_line(base_line, company)
            tax_model._round_base_lines_tax_details([base_line], company)
            if currency.compare_amounts(base_line['tax_details']['total_included_currency'], total) == 0:
                return price_unit

        return None
