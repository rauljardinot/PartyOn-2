# -*- coding: utf-8 -*-

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    need_machine_cost = fields.Boolean(
        string="Incluye Horas de Máquina",
        default=False,
        help="Marcar en el caso de que este producto genere una linea de coste de máquinaria en la presupuestación.",
    )
    machine_time_per_unit = fields.Float(string="Tiempo de maquina por Unidad (horas)")
    need_travel_cost = fields.Boolean(
        string='Horas de desplazamiento',
        help='Calcula el consumo de gasolina y genera una línea de mano de obra al añadir este producto al presupuesto.',
    )
    estimate_notes = fields.Text(string='Líneas del presupuesto')
    estimate_id = fields.Many2one('partyon.estimate', string='Estimate', ondelete='set null')

    @api.constrains('need_travel_cost', 'uom_id')
    def _check_fuel_uom(self):
        litre = self.env.ref('uom.product_uom_litre')
        for product in self.filtered('need_travel_cost'):
            if not litre._has_common_reference(product.uom_id):
                raise ValidationError(_('El producto de gasolina debe usar litros o una unidad compatible.'))
