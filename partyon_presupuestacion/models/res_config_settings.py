# -*- coding: utf-8 -*-
from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    estimate_default_margin_value = fields.Float(
        string='Margen predeterminado (%)',
        default=40.0,
        config_parameter='partyon_presupuestacion.default_margin_value',
        help='Valor inicial del margen para presupuestos nuevos. El método de precio predeterminado sigue siendo porcentaje sobre coste.',
    )
    estimate_default_discount_renting = fields.Float(
        string='Descuento de alquiler predeterminado',
        default=0.7,
        config_parameter='partyon_presupuestacion.default_discount_renting',
    )
    estimate_default_quote_detail_mode = fields.Selection(
        [
            ('summary', 'Una línea resumida'),
            ('detail', 'Desglose de líneas'),
        ],
        string='Presentación predeterminada al cliente',
        default='summary',
        config_parameter='partyon_presupuestacion.default_quote_detail_mode',
    )
    estimate_default_notes_customer = fields.Text(
        string='Condiciones y notas predeterminadas para el cliente',
        default='',
    )

    product_machine_cost_cnc = fields.Many2one('product.product',
                                           string="Producto Costo Máquina CNC",
                                           config_parameter = 'partyon_presupuestacion.product_machine_cost_cnc',
                                           required=True)


    product_machine_cost_wire = fields.Many2one('product.product',
                                           string="Producto Costo Máquina Hilo / Laser",
                                           config_parameter = 'partyon_presupuestacion.product_machine_cost_wire',
                                           required=True)

    product_machine_cost_3d = fields.Many2one('product.product',
                                                 string="Producto Costo Impresora 3D",
                                                 config_parameter='partyon_presupuestacion.product_machine_cost_3d',
                                                 required=True)

    product_machine_cost_setup = fields.Many2one(
        'product.product',
        string='Producto de coste: Tiempo de poner Maquina',
        config_parameter='partyon_presupuestacion.product_machine_cost_setup',
    )
    product_travel_cost_id = fields.Many2one(
        'product.product',
        string='Horas de desplazamiento',
        config_parameter='partyon_presupuestacion.product_travel_cost_id',
        domain=lambda self: [('uom_id', '=', self.env.ref('uom.product_uom_hour').id)],
    )
    fuel_consumption_per_km = fields.Float(
        string='Consumo / km (l)',
        digits=(16, 6),
        config_parameter='partyon_presupuestacion.fuel_consumption_per_km',
    )

    @api.constrains('product_travel_cost_id', 'fuel_consumption_per_km')
    def _check_transport_settings(self):
        hour = self.env.ref('uom.product_uom_hour')
        for settings in self:
            if settings.product_travel_cost_id and settings.product_travel_cost_id.uom_id != hour:
                raise ValidationError(_('El producto de «Horas de desplazamiento» debe tener como unidad Horas.'))
            consumption = settings.fuel_consumption_per_km
            if not isfinite(consumption) or consumption < 0 or (settings.product_travel_cost_id and not consumption):
                raise ValidationError(_('El consumo de gasolina por kilómetro debe ser mayor que cero para configurar el transporte.'))

    @api.model
    def get_values(self):
        values = super().get_values()
        values['estimate_default_notes_customer'] = self.env['ir.config_parameter'].sudo().get_param(
            'partyon_presupuestacion.default_notes_customer', '',
        ) or ''
        return values

    def set_values(self):
        super().set_values()
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.default_notes_customer',
            self.estimate_default_notes_customer or '',
        )

