# -*- coding: utf-8 -*-

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, new_test_user
from odoo.tests.common import TransactionCase


class TestPartyonEstimate(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids = [
            fields.Command.link(cls.env.ref('partyon_presupuestacion.group_partyon_manager').id)
        ]
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente de prueba'})
        cls.uom_unit = cls.env.ref('uom.product_uom_unit')
        cls.uom_cm = cls.env.ref('uom.product_uom_cm')
        cls.uom_meter = cls.env.ref('uom.product_uom_meter')
        cls.uom_square_meter = cls.env.ref('uom.product_uom_square_meter')
        cls.uom_square_foot = cls.env.ref('uom.product_uom_square_foot')
        cls.uom_litre = cls.env.ref('uom.product_uom_litre')
        cls.uom_hour = cls.env.ref('uom.product_uom_hour')
        cls.product = cls.env['product.product'].create({
            'name': 'Material de prueba',
            'standard_price': 10.0,
            'list_price': 20.0,
            'type': 'consu',
            'uom_id': cls.uom_unit.id,
        })

    def _create_estimate(self, **values):
        estimate_values = {
            'estimate_name': 'Figura personalizada',
            'partner_id': self.partner.id,
            'margin_type': 'percent',
            'margin_value': 30.0,
            'line_ids': [fields.Command.create({
                'line_type': 'material',
                'product_id': self.product.id,
                'name': 'Material principal',
                'manual_quantity': 10.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 10.0,
            })],
        }
        estimate_values.update(values)
        return self.env['partyon.estimate'].create(estimate_values)

    def _transport_products(self):
        return self.env['product.product'].create([
            {'name': 'Gasolina', 'uom_id': self.uom_litre.id, 'standard_price': 1.5, 'need_travel_cost': True},
            {'name': 'Personal en desplazamiento', 'type': 'service', 'uom_id': self.uom_hour.id, 'standard_price': 20},
        ])

    def _configure_transport(self, labor, consumption=0.08):
        settings = self.env['res.config.settings'].with_user(self.env.ref('base.user_admin')).create({
            'product_machine_cost_cnc': self.product.id,
            'product_machine_cost_wire': self.product.id,
            'product_machine_cost_3d': self.product.id,
            'product_travel_cost_id': labor.id,
            'fuel_consumption_per_km': consumption,
        })
        settings.execute()

    def test_transport_from_estimate_form_and_edit_as_estimator(self):
        fuel_product, labor_product = self._transport_products()
        self._configure_transport(labor_product)
        estimator = new_test_user(self.env, login='transport_estimator',
                                  groups='partyon_presupuestacion.group_partyon_user')
        estimate = self._create_estimate(line_ids=[])
        view = 'partyon_presupuestacion.partyon_estimate_view_form'
        with Form(estimate.with_user(estimator), view=view) as form:
            with form.line_ids.new() as line:
                line.product_id = fuel_product
                line.travel_distance_km = 100.0
                line.travel_duration_hours = 1.5
                line.travel_worker_count = 2
                self.assertAlmostEqual(line.quantity, 8.0)

        fuel = estimate.line_ids.filtered(lambda line: line.product_id == fuel_product)
        labor = fuel.travel_cost_line_ids
        self.assertEqual(labor.product_id, labor_product)
        self.assertEqual(labor.line_type, 'labor')
        self.assertAlmostEqual(labor.quantity, 3.0)
        self.assertAlmostEqual(estimate.total_material_cost, 12.0)
        self.assertAlmostEqual(estimate.total_labor_cost, 60.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 72.0)
        self.assertEqual(len(estimate._prepare_detailed_sale_lines()), 2)

        with Form(estimate.with_user(estimator), view=view) as form:
            with form.line_ids.edit(0) as line:
                line.travel_distance_km = 150.0
                line.travel_duration_hours = 2.25
        self.assertEqual(fuel.travel_cost_line_ids, labor)
        self.assertAlmostEqual(fuel.quantity, 12.0)
        self.assertAlmostEqual(labor.quantity, 4.5)
        self.assertAlmostEqual(estimate.subtotal_cost, 108.0)

        with Form(estimate.with_user(estimator), view=view) as form:
            with form.line_ids.edit(0) as line:
                line.product_id = self.product
        self.assertFalse(labor.exists())
        self.assertEqual(estimate.line_ids, fuel)
        self.assertEqual(fuel.calculation_method, 'manual')

    def test_transport_keeps_distinct_trips_in_copies_and_templates(self):
        fuel_product, labor_product = self._transport_products()
        self._configure_transport(labor_product)
        estimate = self._create_estimate(line_ids=[
            fields.Command.create({
                'product_id': fuel_product.id,
                'travel_distance_km': distance,
                'travel_duration_hours': hours,
                'travel_worker_count': workers,
            }) for distance, hours, workers in [(100, 1.5, 2), (25, 0.5, 1)]
        ])
        fuels = estimate.line_ids.filtered(lambda line: line.product_id == fuel_product)
        removed_labor = fuels[0].travel_cost_line_ids
        kept_labor = fuels[1].travel_cost_line_ids
        template = self.env['partyon.estimate.template'].browse(estimate.action_save_as_template()['res_id'])
        self.assertEqual(len(template.line_ids), 2)

        clone = estimate.copy()
        reapplied = self._create_estimate(template_id=template.id)
        reapplied.action_apply_template()
        reapplied.action_apply_template()
        for result in (clone, reapplied):
            result_fuels = result.line_ids.filtered(lambda line: line.product_id == fuel_product)
            self.assertEqual(len(result.line_ids), 4)
            self.assertEqual(len(result_fuels), 2)
            for line, litres, hours in zip(result_fuels, (8.0, 2.0), (3.0, 0.5)):
                self.assertAlmostEqual(line.quantity, litres)
                self.assertAlmostEqual(line.travel_cost_line_ids.quantity, hours)
                self.assertEqual(line.travel_cost_line_ids.source_line_id, line)

        estimate.write({'line_ids': [fields.Command.delete(fuels[0].id)]})
        self.assertFalse(removed_labor.exists())
        self.assertEqual(estimate.line_ids.filtered('is_travel_cost_line'), kept_labor)

    def test_transport_validates_configuration_and_trip_inputs(self):
        fuel_product, labor_product = self._transport_products()
        with self.assertRaisesRegex(ValidationError, 'unidad Horas'), self.env.cr.savepoint():
            self._configure_transport(self.product)
        with self.assertRaisesRegex(ValidationError, 'consumo.*mayor que cero'), self.env.cr.savepoint():
            self._configure_transport(labor_product, consumption=-0.08)
        with self.assertRaisesRegex(ValidationError, 'litros'), self.env.cr.savepoint():
            self.product.need_travel_cost = True

        self._configure_transport(labor_product)
        estimate = self._create_estimate(line_ids=[])
        line_model = self.env['partyon.estimate.line']
        trip = {
            'estimate_id': estimate.id,
            'product_id': fuel_product.id,
            'travel_distance_km': 80.0,
            'travel_duration_hours': 1.0,
            'travel_worker_count': 2,
        }
        for invalid in ('travel_distance_km', 'travel_duration_hours', 'travel_worker_count'):
            with self.assertRaisesRegex(ValidationError, 'número de operarios'), self.env.cr.savepoint():
                line_model.create(dict(trip, **{invalid: 0}))
        with self.assertRaisesRegex(UserError, 'Ajustes.*Transporte'), self.env.cr.savepoint():
            self.env['ir.config_parameter'].sudo().set_param('partyon_presupuestacion.product_travel_cost_id', False)
            line_model.create(trip)

        fuel = line_model.create(trip)
        self.assertAlmostEqual(fuel.quantity, 6.4)
        fuel.travel_worker_count = 3
        self.assertAlmostEqual(fuel.travel_cost_line_ids.quantity, 3.0)

    def test_configuration_values_are_defaults_for_new_estimates(self):
        settings = self.env['res.config.settings'].with_user(
            self.env.ref('base.user_admin'),
        ).create({
            'product_machine_cost_cnc': self.product.id,
            'product_machine_cost_wire': self.product.id,
            'product_machine_cost_3d': self.product.id,
            'estimate_default_margin_value': 27.5,
            'estimate_default_discount_renting': 0.45,
            'estimate_default_quote_detail_mode': 'detail',
            'estimate_default_notes_customer': 'Condiciones de prueba\nSegunda línea',
        })
        settings.execute()

        estimate = self.env['partyon.estimate'].create({
            'estimate_name': 'Presupuesto con valores configurados',
            'partner_id': self.partner.id,
            'line_ids': [fields.Command.create({
                'line_type': 'material',
                'name': 'Material de prueba',
                'manual_quantity': 1.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 100.0,
            })],
        })

        self.assertEqual(estimate.margin_type, 'percent')
        self.assertAlmostEqual(estimate.margin_value, 27.5)
        self.assertAlmostEqual(estimate.line_ids.discount_renting, 0.45)
        self.assertAlmostEqual(estimate.line_ids.renting_benefit_percent, 0.0)
        self.assertEqual(estimate.quote_detail_mode, 'detail')
        self.assertEqual(estimate.notes_customer, 'Condiciones de prueba\nSegunda línea')

    def test_area_quantity_cost_and_percentage_margin(self):
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'name': 'Lona impresa',
            'calculation_method': 'area',
            'pieces': 2.0,
            'width': 100.0,
            'height': 200.0,
            'dimension_uom_id': self.uom_cm.id,
            'waste_percent': 10.0,
            'uom_id': self.uom_square_meter.id,
            'cost_unit': 5.0,
        })])
        self.assertAlmostEqual(estimate.line_ids.quantity, 4.4)
        self.assertAlmostEqual(estimate.subtotal_cost, 22.0)
        self.assertAlmostEqual(estimate.sale_price, 28.6)
        self.assertAlmostEqual(estimate.margin_amount, 6.6)
        self.assertAlmostEqual(estimate.margin_percent, 0.3)

    def test_custom_line_margin_preserves_global_margin_and_machine_prices(self):
        machine = self.env['product.product'].create({
            'name': 'Máquina por hora', 'uom_id': self.uom_hour.id, 'standard_price': 50.0,
        })
        params = self.env['ir.config_parameter'].sudo()
        for machine_type in ('cnc', 'setup'):
            params.set_param(f'partyon_presupuestacion.product_machine_cost_{machine_type}', machine.id)
        self.product.need_machine_cost = True
        estimate = self._create_estimate(margin_value=40.0, line_ids=[fields.Command.create({
            'product_id': self.product.id,
            'manual_quantity': 10.0,
            'machine_time_total': 60.0,
            'machine_setup_time_total': 30.0,
        })])
        material = estimate.line_ids.filtered(lambda line: not line.is_machine_cost_line)
        machines = material.machine_cost_line_ids
        setup = machines.filtered('is_machine_setup_line')
        operation = machines - setup
        self.assertAlmostEqual(estimate.sale_price, 245.0)

        with Form(estimate, view='partyon_presupuestacion.partyon_estimate_view_form') as form:
            with form.line_ids.edit(0) as line_form:
                line_form.use_custom_margin = True
        self.assertAlmostEqual(estimate.margin_value, 40.0)
        self.assertAlmostEqual(material.sale_subtotal, 100.0)
        self.assertAlmostEqual(operation.sale_subtotal, 70.0)
        self.assertAlmostEqual(setup.sale_subtotal, 35.0)
        self.assertAlmostEqual(estimate.sale_price, 205.0)
        self.assertAlmostEqual(estimate.margin_amount, 30.0)
        self.assertAlmostEqual(estimate.margin_percent, 30.0 / 175.0)

        estimate.margin_value = 60.0
        self.assertAlmostEqual(material.sale_subtotal, 100.0)
        self.assertAlmostEqual(operation.sale_subtotal, 80.0)
        self.assertAlmostEqual(setup.sale_subtotal, 40.0)
        self.assertAlmostEqual(estimate.sale_price, 220.0)

        material.custom_margin_percent = 15.0
        self.assertAlmostEqual(estimate.sale_price, 235.0)
        material.use_custom_margin = False
        self.assertAlmostEqual(estimate.sale_price, 280.0)

    def test_custom_line_margin_copies_and_only_applies_in_percentage_mode(self):
        estimate = self._create_estimate()
        line = estimate.line_ids
        line.write({'use_custom_margin': True, 'custom_margin_percent': 0.0})
        with self.assertRaisesRegex(ValidationError, 'margen propio.*negativo'), self.env.cr.savepoint():
            line.custom_margin_percent = -1.0

        template_id = estimate.action_save_as_template()['res_id']
        from_template = self._create_estimate(template_id=template_id, line_ids=[])
        from_template.action_apply_template()
        version = self.env['partyon.estimate'].browse(estimate.action_new_version()['res_id'])
        for copied in (from_template, version):
            self.assertTrue(copied.line_ids.use_custom_margin)
            self.assertEqual(copied.line_ids.custom_margin_percent, 0.0)
            self.assertAlmostEqual(copied.sale_price, 100.0)
            copied.write({'margin_type': 'amount', 'margin_value': 50.0})
            self.assertAlmostEqual(copied.line_ids.sale_subtotal, 150.0)
            copied.write({'margin_type': 'manual', 'manual_sale_price': 170.0})
            self.assertAlmostEqual(copied.line_ids.sale_subtotal, 170.0)
            copied.write({'is_for_renting': True})
            copied.line_ids.write({'discount_renting': 0.0, 'renting_benefit_percent': 0.2})
            self.assertAlmostEqual(copied.line_ids.sale_subtotal, 120.0)
            self.assertAlmostEqual(copied.sale_price, 120.0)
            copied.write({'is_for_renting': False})
            self.assertAlmostEqual(copied.sale_price, 100.0)

    def test_dimension_and_consumption_uom_conversion(self):
        estimate = self._create_estimate(line_ids=[
            fields.Command.create({
                'line_type': 'material',
                'name': 'Cartón por pie cuadrado',
                'calculation_method': 'area',
                'pieces': 1.0,
                'width': 1.0,
                'height': 2.0,
                'dimension_uom_id': self.uom_meter.id,
                'uom_id': self.uom_square_foot.id,
                'cost_unit': 2.0,
            }),
            fields.Command.create({
                'line_type': 'material',
                'name': 'Resina por litro',
                'calculation_method': 'volume',
                'pieces': 1.0,
                'width': 100.0,
                'height': 100.0,
                'depth': 100.0,
                'dimension_uom_id': self.uom_cm.id,
                'uom_id': self.uom_litre.id,
                'cost_unit': 0.5,
            }),
        ])
        area_line = estimate.line_ids.filtered(lambda line: line.calculation_method == 'area')
        volume_line = estimate.line_ids.filtered(lambda line: line.calculation_method == 'volume')
        self.assertAlmostEqual(area_line.quantity, 21.53)
        self.assertAlmostEqual(area_line.cost_subtotal, 43.06)
        self.assertAlmostEqual(volume_line.quantity, 1000.0)
        self.assertAlmostEqual(volume_line.cost_subtotal, 500.0)

    def test_product_uom_drives_dimensions_sale_and_stock(self):
        area_product = self.env['product.product'].create({
            'name': 'Cartón por metro cuadrado',
            'standard_price': 10.0,
            'type': 'consu',
            'is_storable': True,
            'uom_id': self.uom_square_meter.id,
        })
        warehouse = self.env['stock.warehouse'].search([
            ('company_id', '=', self.env.company.id),
        ], limit=1)
        self.env['stock.quant']._update_available_quantity(
            area_product,
            warehouse.lot_stock_id,
            70.0,
        )

        onchange_line = self.env['partyon.estimate.line'].new()
        onchange_line.product_id = area_product
        onchange_line._onchange_product_id()
        self.assertEqual(onchange_line.calculation_method, 'area')
        self.assertEqual(onchange_line.uom_id, self.uom_square_meter)
        self.assertEqual(onchange_line.dimension_uom_id, self.uom_cm)
        self.assertEqual(onchange_line.cost_unit, 10.0)

        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': area_product.id,
            'name': area_product.display_name,
            'calculation_method': 'area',
            'pieces': 1.0,
            'width': 5.0,
            'height': 6.0,
            'dimension_uom_id': self.uom_meter.id,
            'uom_id': self.uom_square_meter.id,
            'cost_unit': 10.0,
        })])
        line = estimate.line_ids
        self.assertEqual(line.quantity, 30.0)
        self.assertEqual(line.cost_subtotal, 300.0)
        self.assertEqual(line.available_quantity, 70.0)
        self.assertEqual(line.remaining_quantity, 40.0)
        self.assertEqual(line.shortage_quantity, 0.0)

        estimate.quote_detail_mode = 'detail'
        estimate.action_review()
        estimate.action_approve()
        estimate.action_create_sale_order()
        sale_line = estimate.sale_order_id.order_line
        self.assertEqual(sale_line.product_id, area_product)
        self.assertEqual(sale_line.product_uom_qty, 30.0)
        self.assertEqual(sale_line.product_uom_id, self.uom_square_meter)
        estimate.sale_order_id.action_confirm()
        self.assertEqual(area_product.qty_available, 70.0)
        self.assertEqual(area_product.virtual_available, 40.0)

    def test_estimate_area_product_keeps_calculation_method_on_create(self):
        area_product = self.env['product.product'].create({
            'name': 'Material de presupuesto por metro cuadrado',
            'standard_price': 7.5,
            'type': 'consu',
            'uom_id': self.uom_square_meter.id,
        })
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'product_id': area_product.id,
            'name': area_product.display_name,
            'width': 2.0,
            'height': 3.0,
            'dimension_uom_id': self.uom_meter.id,
            'pieces': 1.0,
            'uom_id': area_product.uom_id.id,
            'cost_unit': area_product.standard_price,
        })])
        line = estimate.line_ids.filtered(lambda item: item.product_id == area_product)
        self.assertEqual(line.calculation_method, 'area')
        self.assertAlmostEqual(line.quantity, 6.0)

    def test_fixed_and_manual_price(self):
        estimate = self._create_estimate(margin_type='amount', margin_value=50.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 100.0)
        self.assertAlmostEqual(estimate.sale_price, 150.0)
        estimate.write({'margin_type': 'manual', 'manual_sale_price': 175.0})
        self.assertAlmostEqual(estimate.margin_amount, 75.0)
        self.assertAlmostEqual(estimate.margin_percent, 0.75)

    def test_line_taxes_flow_to_totals_pdf_and_sale_order(self):
        tax_21 = self.env['account.tax'].create({
            'name': 'IVA 21%',
            'amount': 21.0,
            'amount_type': 'percent',
            'type_tax_use': 'sale',
        })
        taxed_product = self.env['product.product'].create({
            'name': 'Material con IVA',
            'standard_price': 100.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'taxes_id': [fields.Command.set(tax_21.ids)],
        })
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': taxed_product.id,
            'name': 'Material con IVA',
            'manual_quantity': 1.0,
            'uom_id': self.uom_unit.id,
            'cost_unit': 100.0,
        })])
        line = estimate.line_ids
        # El IVA se trae del producto y se calcula sobre la venta (130 con el 30% de margen)
        self.assertEqual(line.tax_ids, tax_21)
        self.assertAlmostEqual(line.sale_subtotal, 130.0)
        self.assertAlmostEqual(line.sale_tax_amount, 27.3)
        self.assertAlmostEqual(line.sale_total, 157.3)
        self.assertAlmostEqual(estimate.sale_tax_amount, 27.3)
        self.assertAlmostEqual(estimate.sale_total, 157.3)
        summary = estimate.get_tax_summary()
        self.assertEqual(len(summary), 1)
        self.assertAlmostEqual(summary[0]['base'], 130.0)
        self.assertAlmostEqual(summary[0]['amount'], 27.3)

        # Modo resumen: la línea única de la cotización recibe el IVA común
        estimate.action_review()
        estimate.action_approve()
        estimate.action_create_sale_order()
        sale_line = estimate.sale_order_id.order_line
        self.assertEqual(sale_line.tax_ids, tax_21)
        self.assertAlmostEqual(sale_line.price_subtotal, 130.0)
        self.assertAlmostEqual(sale_line.price_total, 157.3)

    def test_template_lines_are_copied(self):
        template = self.env['partyon.estimate.template'].create({
            'name': 'Cartel estándar',
            'margin_type': 'amount',
            'margin_value': 25.0,
            'line_ids': [fields.Command.create({
                'line_type': 'labor',
                'name': 'Diseño',
                'calculation_method': 'hours',
                'hours': 3.0,
                'pieces': 1.0,
                'uom_id': self.uom_hour.id,
                'cost_unit': 12.0,
            })],
        })
        estimate = self._create_estimate(template_id=template.id)
        template_line = template.line_ids
        estimate.action_apply_template()
        self.assertEqual(len(estimate.line_ids), 1)
        self.assertNotEqual(estimate.line_ids.id, template_line.id)
        self.assertEqual(template_line.template_id, template)
        self.assertEqual(estimate.line_ids.name, 'Diseño')
        self.assertEqual(estimate.margin_type, 'amount')

    def test_template_area_product_keeps_calculation_method_on_create(self):
        area_product = self.env['product.product'].create({
            'name': 'Material por metro cuadrado',
            'standard_price': 7.5,
            'type': 'consu',
            'uom_id': self.uom_square_meter.id,
        })
        template = self.env['partyon.estimate.template'].create({
            'name': 'Plantilla de área',
            'line_ids': [fields.Command.create({
                'product_id': area_product.id,
                'name': area_product.display_name,
                'width': 2.0,
                'height': 3.0,
                'dimension_uom_id': self.uom_meter.id,
                'pieces': 1.0,
                'uom_id': area_product.uom_id.id,
                'cost_unit': area_product.standard_price,
            })],
        })
        line = template.line_ids.filtered(lambda item: not item.is_machine_cost_line)
        self.assertEqual(line.calculation_method, 'area')
        self.assertAlmostEqual(line.quantity, 6.0)

    def test_template_line_does_not_generate_machine_cost(self):
        machine_product = self.env['product.product'].create({
            'name': 'Coste de máquina de prueba',
            'standard_price': 8.0,
            'type': 'consu',
            'uom_id': self.uom_hour.id,
        })
        source_product = self.env['product.product'].create({
            'name': 'Material con máquina',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
            'machine_time_per_unit': 2.0,
        })
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.product_machine_cost_cnc', machine_product.id,
        )
        template = self.env['partyon.estimate.template'].create({
            'name': 'Plantilla con máquina',
            'line_ids': [fields.Command.create({
                'line_type': 'material',
                'product_id': source_product.id,
                'name': source_product.display_name,
                'manual_quantity': 3.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 10.0,
                'machine_time_total': 6.0,
                'machine_time_unit_sel': 'hours',
            })],
        })
        self.assertEqual(len(template.line_ids), 1)
        self.assertFalse(template.line_ids.filtered('is_machine_cost_line'))
        estimate = self._create_estimate(template_id=template.id)
        estimate.action_apply_template()
        source_line = estimate.line_ids.filtered(lambda line: line.product_id == source_product)
        machine_line = estimate.line_ids.filtered(lambda line: line.product_id == machine_product)
        self.assertEqual(len(source_line), 1)
        self.assertEqual(source_line.machine_time_total, 6.0)
        self.assertFalse(machine_line)
        self.assertFalse(estimate.line_ids.filtered('is_machine_cost_line'))

        # Machine lines are only generated when the estimate form saves lines.
        estimate.write({'line_ids': [fields.Command.update(source_line.id, {})]})
        machine_line = estimate.line_ids.filtered(lambda line: line.product_id == machine_product)
        self.assertEqual(len(machine_line), 1)
        self.assertEqual(machine_line.hours, 6.0)
        self.assertEqual(machine_line.quantity, 6.0)
        self.assertTrue(machine_line.is_machine_cost_line)

    def test_template_from_estimate_has_no_machine_lines(self):
        machine_product, setup_product = self.env['product.product'].create([
            {'name': name, 'standard_price': price, 'uom_id': self.uom_hour.id}
            for name, price in [('Hilo Caliente', 8.0), ('Preparación', 12.0)]
        ])
        source_product = self.env['product.product'].create({
            'name': 'Pieza con máquina',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        self.env['res.config.settings'].with_user(self.env.ref('base.user_admin')).create({
            'product_machine_cost_cnc': self.product.id,
            'product_machine_cost_wire': machine_product.id,
            'product_machine_cost_3d': self.product.id,
            'product_machine_cost_setup': setup_product.id,
        }).execute()
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': source_product.id,
            'name': source_product.display_name,
            'manual_quantity': 3.0,
            'uom_id': self.uom_unit.id,
            'cost_unit': 10.0,
            'machine_product_type': 'wire',
            'machine_time_total': 90.0,
            'machine_time_unit_sel': 'minutes',
            'machine_setup_time_total': 0.25,
            'machine_setup_time_unit_sel': 'hours',
        })])
        self.assertAlmostEqual(estimate.subtotal_cost, 45.0)

        template = self.env['partyon.estimate.template'].browse(
            estimate.action_save_as_template()['res_id']
        )
        self.assertEqual(len(template.line_ids), 1)
        self.assertFalse(template.line_ids.filtered('is_machine_cost_line'))
        self.assertEqual(template.line_ids.machine_product_type, 'wire')
        self.assertEqual(template.line_ids.machine_time_total, 90.0)
        self.assertEqual(template.line_ids.machine_setup_time_total, 0.25)
        self.assertEqual(template.line_ids.machine_setup_time_unit_sel, 'hours')

        other = self._create_estimate(template_id=template.id)
        other.action_apply_template()
        self.assertEqual(len(other.line_ids), 1)
        self.assertFalse(other.line_ids.filtered('is_machine_cost_line'))
        self.assertEqual(other.line_ids.machine_product_type, 'wire')

        other.write({'line_ids': [
            fields.Command.update(line.id, {}) for line in other.line_ids
        ]})
        version = self.env['partyon.estimate'].browse(estimate.action_new_version()['res_id'])
        for result in (estimate, other, version):
            machine_lines = result.line_ids.filtered('is_machine_cost_line')
            setup_line = machine_lines.filtered('is_machine_setup_line')
            operation_line = machine_lines - setup_line
            self.assertEqual(len(machine_lines), 2)
            self.assertEqual(operation_line.product_id, machine_product)
            self.assertEqual(setup_line.product_id, setup_product)
            self.assertAlmostEqual(operation_line.hours, 1.5)
            self.assertAlmostEqual(setup_line.hours, 0.25)
            self.assertAlmostEqual(result.subtotal_cost, 45.0)

    def test_machine_setup_time_is_a_separate_optional_cost(self):
        cnc_product, wire_product = self.env['product.product'].create([
            {'name': name, 'standard_price': price, 'uom_id': self.uom_hour.id}
            for name, price in [('CNC', 8.0), ('Hilo Caliente', 12.0)]
        ])
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('partyon_presupuestacion.product_machine_cost_cnc', cnc_product.id)
        params.set_param('partyon_presupuestacion.product_machine_cost_wire', wire_product.id)
        params.set_param('partyon_presupuestacion.product_machine_cost_setup', False)
        self.product.need_machine_cost = True
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'product_id': self.product.id,
            'machine_time_total': 2.0,
            'machine_time_unit_sel': 'hours',
        })])
        material_line = estimate.line_ids.filtered(lambda line: not line.is_machine_cost_line)
        machine_line = material_line.machine_cost_line_ids
        machine_line.hours = 3.0
        with self.assertRaisesRegex(UserError, 'Tiempo de poner máquina.*Ajustes'), self.env.cr.savepoint():
            material_line.machine_setup_time_total = 15.0
        self.assertEqual(material_line.machine_cost_line_ids, machine_line)

        # A configuration can intentionally use the same product for both costs.
        params.set_param('partyon_presupuestacion.product_machine_cost_setup', cnc_product.id)
        estimate.write({'line_ids': [fields.Command.update(material_line.id, {'machine_setup_time_total': 15.0})]})
        setup_line = material_line.machine_cost_line_ids.filtered('is_machine_setup_line')
        self.assertEqual(setup_line.product_id, cnc_product)
        self.assertAlmostEqual(setup_line.hours, 0.25)
        self.assertAlmostEqual(setup_line.cost_subtotal, 2.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 36.0)
        self.assertEqual(len(estimate._prepare_detailed_sale_lines()), 3)

        setup_line.cost_unit = 10.0
        estimate.write({'line_ids': [fields.Command.update(material_line.id, {
            'machine_setup_time_unit_sel': 'hours',
            'machine_setup_time_total': 0.5,
            'machine_product_type': 'wire',
        })]})
        estimate.write({'line_ids': [fields.Command.update(material_line.id, {})]})
        self.assertEqual(material_line.machine_cost_line_ids, machine_line | setup_line)
        self.assertEqual(machine_line.product_id, wire_product)
        self.assertAlmostEqual(machine_line.hours, 3.0)
        self.assertEqual(setup_line.product_id, cnc_product)
        self.assertAlmostEqual(setup_line.hours, 0.5)
        self.assertAlmostEqual(setup_line.cost_subtotal, 5.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 51.0)

        material_line.machine_setup_time_total = 0
        self.assertFalse(setup_line.exists())
        self.assertEqual(estimate.line_ids.filtered('is_machine_cost_line'), machine_line)
        self.assertAlmostEqual(estimate.subtotal_cost, 46.0)

        material_line.machine_setup_time_total = 0.5
        costs = material_line.machine_cost_line_ids
        estimate.write({'line_ids': [fields.Command.delete(material_line.id)]})
        self.assertFalse(costs.exists())
        self.assertAlmostEqual(estimate.subtotal_cost, 0.0)

    def test_machine_setup_requires_valid_times(self):
        self.product.need_machine_cost = True
        values = {'product_id': self.product.id, 'machine_setup_time_total': 15.0}
        with self.assertRaisesRegex(UserError, 'tiempo de maquinaria'), self.env.cr.savepoint():
            self._create_estimate(line_ids=[fields.Command.create(values)])
        with self.assertRaisesRegex(ValidationError, 'no puede ser negativo'), self.env.cr.savepoint():
            self._create_estimate(line_ids=[fields.Command.create(dict(values, machine_setup_time_total=-15.0))])

    def test_estimator_can_edit_preparation_time_from_material_form(self):
        estimator = new_test_user(self.env, login='preparation_estimator',
                                  groups='partyon_presupuestacion.group_partyon_user')
        product = self.env['product.product'].create({
            'name': 'Máquina por hora', 'uom_id': self.uom_hour.id, 'standard_price': 20.0,
        })
        params = self.env['ir.config_parameter'].sudo()
        for machine_type in ('cnc', 'setup'):
            params.set_param(f'partyon_presupuestacion.product_machine_cost_{machine_type}', product.id)
        self.product.need_machine_cost = True
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'product_id': self.product.id,
            'machine_time_total': 60.0,
        })])
        view = 'partyon_presupuestacion.partyon_estimate_view_form'
        with Form(estimate.with_user(estimator), view=view) as form:
            with form.line_ids.edit(0) as material:
                material.machine_setup_time_total = 30.0
        self.assertAlmostEqual(estimate.line_ids.filtered('is_machine_setup_line').cost_subtotal, 10.0)
        with Form(estimate.with_user(estimator), view=view) as form:
            with form.line_ids.edit(0) as material:
                material.machine_setup_time_total = 0.0
        self.assertFalse(estimate.line_ids.filtered('is_machine_setup_line'))
        self.assertEqual(len(estimate.line_ids.filtered('is_machine_cost_line')), 1)

    def test_machine_lines_keep_own_hours_with_two_product_lines(self):
        machine_product = self.env['product.product'].create({
            'name': 'Coste de máquina (horas)',
            'standard_price': 8.0,
            'type': 'consu',
            'uom_id': self.uom_hour.id,
        })
        product_a = self.env['product.product'].create({
            'name': 'Pieza con máquina A',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        product_b = self.env['product.product'].create({
            'name': 'Pieza con máquina B',
            'standard_price': 12.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.product_machine_cost_cnc', machine_product.id,
        )
        estimate = self._create_estimate(line_ids=[
            fields.Command.create({
                'line_type': 'material',
                'product_id': product_a.id,
                'name': product_a.display_name,
                'manual_quantity': 3.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 10.0,
                'machine_time_total': 6.0,
                'machine_time_unit_sel': 'hours',
            }),
            fields.Command.create({
                'line_type': 'material',
                'product_id': product_b.id,
                'name': product_b.display_name,
                'manual_quantity': 5.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 12.0,
                'machine_time_total': 8.0,
                'machine_time_unit_sel': 'hours',
            }),
        ])
        machine_lines = estimate.line_ids.filtered('is_machine_cost_line')
        self.assertEqual(len(machine_lines), 2)
        self.assertEqual(set(machine_lines.mapped('hours')), {6.0, 8.0})
        self.assertEqual(set(machine_lines.mapped('quantity')), {6.0, 8.0})
        source_a = estimate.line_ids.filtered(lambda line: line.product_id == product_a)
        machine_a = machine_lines.filtered(lambda line: line.source_line_id == source_a)
        self.assertEqual(len(machine_a), 1)
        self.assertEqual(machine_a.hours, 6.0)

        estimate.write({'line_ids': [
            fields.Command.update(line.id, {}) for line in estimate.line_ids
        ]})
        self.assertEqual(len(estimate.line_ids.filtered('is_machine_cost_line')), 2)
        self.assertEqual(set(machine_lines.mapped('hours')), {6.0, 8.0})
        self.assertEqual(set(machine_lines.mapped('quantity')), {6.0, 8.0})

    def test_machine_lines_are_grouped_for_new_estimates_without_double_costing(self):
        machine_product = self.env['product.product'].create({
            'name': 'Coste de máquina (horas)',
            'standard_price': 8.0,
            'type': 'consu',
            'uom_id': self.uom_hour.id,
        })
        source_product = self.env['product.product'].create({
            'name': 'Pieza con máquina',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.product_machine_cost_cnc', machine_product.id,
        )

        # Existing estimates keep their original, ungrouped presentation flag.
        old_estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': source_product.id,
            'name': source_product.display_name,
            'manual_quantity': 3.0,
            'uom_id': self.uom_unit.id,
            'cost_unit': 10.0,
            'machine_time_total': 6.0,
            'machine_time_unit_sel': 'hours',
        })],
        )
        # Simulate an existing row from before the presentation change.
        old_estimate.write({'machine_lines_grouped': False})
        self.assertFalse(old_estimate.machine_lines_grouped)
        self.assertEqual(len(old_estimate.line_ids), 2)

        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': source_product.id,
            'name': source_product.display_name,
            'manual_quantity': 3.0,
            'uom_id': self.uom_unit.id,
            'cost_unit': 10.0,
            'machine_time_total': 6.0,
            'machine_time_unit_sel': 'hours',
        })])
        source_line = estimate.line_ids.filtered(lambda line: not line.is_machine_cost_line)
        machine_line = estimate.line_ids.filtered('is_machine_cost_line')

        self.assertTrue(estimate.machine_lines_grouped)
        self.assertEqual(source_line.machine_cost_line_ids, machine_line)
        self.assertAlmostEqual(source_line.cost_subtotal, 30.0)
        self.assertAlmostEqual(machine_line.cost_subtotal, 48.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 78.0)
        self.assertAlmostEqual(estimate.sale_price, 101.4)

        # Editing the nested machine line updates the estimate once; it does not
        # also add the machine subtotal to the source line's own subtotal.
        machine_line.write({'hours': 9.0})
        self.assertAlmostEqual(source_line.machine_time_total, 6.0)
        self.assertAlmostEqual(source_line.cost_subtotal, 30.0)
        self.assertAlmostEqual(machine_line.cost_subtotal, 72.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 102.0)
        self.assertAlmostEqual(estimate.sale_price, 132.6)

        detailed_lines = estimate._prepare_detailed_sale_lines()
        self.assertEqual(len(detailed_lines), 2)
        self.assertEqual(
            sum(values['product_id'] == machine_product.id for values in detailed_lines),
            1,
        )

    def test_editing_source_line_does_not_overwrite_machine_hours(self):
        machine_product = self.env['product.product'].create({
            'name': 'Coste de máquina (horas)',
            'standard_price': 8.0,
            'type': 'consu',
            'uom_id': self.uom_hour.id,
        })
        source_product = self.env['product.product'].create({
            'name': 'Pieza con máquina',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.product_machine_cost_cnc', machine_product.id,
        )
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': source_product.id,
            'name': source_product.display_name,
            'manual_quantity': 3.0,
            'uom_id': self.uom_unit.id,
            'cost_unit': 10.0,
            'machine_time_total': 6.0,
            'machine_time_unit_sel': 'hours',
        })])
        machine_line = estimate.line_ids.filtered('is_machine_cost_line')
        source_line = estimate.line_ids.filtered(lambda line: not line.is_machine_cost_line)
        self.assertEqual(len(machine_line), 1)

        source_line.write({'manual_quantity': 10.0})
        self.assertEqual(source_line.quantity, 10.0)
        self.assertEqual(machine_line.hours, 6.0)
        self.assertEqual(machine_line.quantity, 6.0)

        estimate.write({'line_ids': [fields.Command.delete(source_line.id)]})
        self.assertEqual(machine_line.exists(), self.env['partyon.estimate.line'])
        self.assertFalse(estimate.line_ids.filtered('is_machine_cost_line'))

    def test_copy_estimate_regenerates_machine_lines_once(self):
        machine_product = self.env['product.product'].create({
            'name': 'Coste de máquina (horas)',
            'standard_price': 8.0,
            'type': 'consu',
            'uom_id': self.uom_hour.id,
        })
        product_a = self.env['product.product'].create({
            'name': 'Pieza con máquina A',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        product_b = self.env['product.product'].create({
            'name': 'Pieza con máquina B',
            'standard_price': 12.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.product_machine_cost_cnc', machine_product.id,
        )
        estimate = self._create_estimate(line_ids=[
            fields.Command.create({
                'line_type': 'material',
                'product_id': product_a.id,
                'name': product_a.display_name,
                'manual_quantity': 3.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 10.0,
                'machine_time_total': 6.0,
                'machine_time_unit_sel': 'hours',
            }),
            fields.Command.create({
                'line_type': 'material',
                'product_id': product_b.id,
                'name': product_b.display_name,
                'manual_quantity': 5.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 12.0,
                'machine_time_total': 8.0,
                'machine_time_unit_sel': 'hours',
            }),
        ])
        new_estimate = estimate.copy()
        self.assertTrue(new_estimate.machine_lines_grouped)
        self.assertEqual(len(estimate.line_ids), 4)
        self.assertEqual(len(new_estimate.line_ids), 4)
        self.assertEqual(
            len(new_estimate.line_ids.filtered('is_machine_cost_line')), 2,
        )
        self.assertEqual(
            set(new_estimate.line_ids.filtered('is_machine_cost_line').mapped('hours')),
            {6.0, 8.0},
        )

    def test_machine_time_supports_minutes_by_default(self):
        machine_product = self.env['product.product'].create({
            'name': 'Coste de máquina (horas)',
            'standard_price': 8.0,
            'type': 'consu',
            'uom_id': self.uom_hour.id,
        })
        source_product = self.env['product.product'].create({
            'name': 'Pieza con máquina',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.product_machine_cost_cnc', machine_product.id,
        )
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': source_product.id,
            'name': source_product.display_name,
            'manual_quantity': 3.0,
            'uom_id': self.uom_unit.id,
            'cost_unit': 10.0,
            'machine_time_total': 90.0,
        })])
        source_line = estimate.line_ids.filtered(lambda line: not line.is_machine_cost_line)
        machine_line = estimate.line_ids.filtered('is_machine_cost_line')
        self.assertEqual(source_line.machine_time_unit_sel, 'minutes')
        self.assertEqual(len(machine_line), 1)
        self.assertEqual(machine_line.hours, 1.5)
        self.assertEqual(machine_line.quantity, 1.5)
        self.assertEqual(machine_line.uom_id, self.uom_hour)

        machine_line.write({'hours': 2.0})
        self.assertEqual(machine_line.quantity, 2.0)

    def test_copy_estimate_preserves_machine_time_unit(self):
        machine_product = self.env['product.product'].create({
            'name': 'Coste de máquina (horas)',
            'standard_price': 8.0,
            'type': 'consu',
            'uom_id': self.uom_hour.id,
        })
        source_product = self.env['product.product'].create({
            'name': 'Pieza con máquina',
            'standard_price': 10.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'need_machine_cost': True,
        })
        self.env['ir.config_parameter'].sudo().set_param(
            'partyon_presupuestacion.product_machine_cost_cnc', machine_product.id,
        )
        estimate = self._create_estimate(line_ids=[fields.Command.create({
            'line_type': 'material',
            'product_id': source_product.id,
            'name': source_product.display_name,
            'manual_quantity': 3.0,
            'uom_id': self.uom_unit.id,
            'cost_unit': 10.0,
            'machine_time_total': 90.0,
        })])
        new_estimate = estimate.copy()
        new_source_line = new_estimate.line_ids.filtered(
            lambda line: not line.is_machine_cost_line
        )
        new_machine_line = new_estimate.line_ids.filtered('is_machine_cost_line')
        self.assertEqual(new_source_line.machine_time_unit_sel, 'minutes')
        self.assertEqual(len(new_machine_line), 1)
        self.assertEqual(new_machine_line.hours, 1.5)
        self.assertEqual(new_machine_line.quantity, 1.5)
        self.assertEqual(new_machine_line.source_line_id, new_source_line)

    def test_apply_template_copies_pieces_for_normal_product(self):
        area_product = self.env['product.product'].create({
            'name': 'Producto normal de plantilla',
            'standard_price': 5.0,
            'type': 'consu',
            'uom_id': self.uom_square_meter.id,
        })
        template = self.env['partyon.estimate.template'].create({
            'name': 'Plantilla de producto normal',
            'line_ids': [fields.Command.create({
                'line_type': 'material',
                'product_id': area_product.id,
                'name': area_product.display_name,
                'calculation_method': 'area',
                'pieces': 3.0,
                'width': 2.0,
                'height': 4.0,
                'dimension_uom_id': self.uom_meter.id,
                'uom_id': self.uom_square_meter.id,
                'cost_unit': 5.0,
            })],
        })
        estimate = self._create_estimate(template_id=template.id)
        estimate.action_apply_template()

        line = estimate.line_ids
        self.assertEqual(line.pieces, 3.0)
        self.assertEqual(line.quantity, 24.0)
        self.assertEqual(line.cost_subtotal, 120.0)

    def test_renting_discount_no_effect_when_not_for_renting(self):
        estimate = self._create_estimate(
            line_ids=[fields.Command.create({
                'line_type': 'material',
                'product_id': self.product.id,
                'name': 'Material principal',
                'manual_quantity': 10.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 10.0,
                'discount_renting': 0.3,
                'renting_benefit_percent': 0.3,
            })],
        )
        line = estimate.line_ids
        self.assertFalse(estimate.is_for_renting)
        self.assertAlmostEqual(line.discount_renting, 0.3)
        self.assertAlmostEqual(line.renting_benefit_percent, 0.3)
        self.assertAlmostEqual(line.sale_subtotal, 130.0)
        self.assertAlmostEqual(line.sale_unit, 13.0)
        self.assertAlmostEqual(line.margin_amount, 30.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 100.0)
        self.assertAlmostEqual(estimate.sale_price, 130.0)

    def test_renting_discount_applies_per_line(self):
        tax_21 = self.env['account.tax'].create({
            'name': 'IVA 21%',
            'amount': 21.0,
            'amount_type': 'percent',
            'type_tax_use': 'sale',
        })
        taxed_product = self.env['product.product'].create({
            'name': 'Material con IVA',
            'standard_price': 100.0,
            'type': 'consu',
            'uom_id': self.uom_unit.id,
            'taxes_id': [fields.Command.set(tax_21.ids)],
        })
        estimate = self._create_estimate(
            is_for_renting=True,
            line_ids=[fields.Command.create({
                'line_type': 'material',
                'product_id': taxed_product.id,
                'name': 'Material con IVA',
                'manual_quantity': 10.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 10.0,
                'discount_renting': 0.3,
            })],
        )
        line = estimate.line_ids
        self.assertTrue(estimate.is_for_renting)
        self.assertAlmostEqual(line.cost_subtotal, 100.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 100.0)
        self.assertAlmostEqual(estimate.sale_price, 70.0)
        self.assertAlmostEqual(line.sale_subtotal, 70.0)
        self.assertAlmostEqual(line.sale_unit, 7.0)
        self.assertAlmostEqual(line.margin_amount, -30.0)
        self.assertAlmostEqual(line.sale_tax_amount, 14.7)
        self.assertAlmostEqual(line.sale_total, 84.7)
        self.assertAlmostEqual(estimate.sale_tax_amount, 14.7)
        self.assertAlmostEqual(estimate.sale_total, 84.7)

        estimate.write({'is_for_renting': False})
        self.assertAlmostEqual(line.sale_subtotal, 130.0)
        self.assertAlmostEqual(line.sale_unit, 13.0)
        self.assertAlmostEqual(line.sale_total, 157.3)

    def test_renting_discount_recomputes_on_line_changes(self):
        estimate = self._create_estimate(
            is_for_renting=True,
            line_ids=[fields.Command.create({
                'line_type': 'material',
                'product_id': self.product.id,
                'name': 'Material principal',
                'manual_quantity': 10.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 10.0,
                'discount_renting': 0.3,
            })],
        )
        line = estimate.line_ids
        self.assertAlmostEqual(line.sale_subtotal, 70.0)
        self.assertAlmostEqual(line.sale_unit, 7.0)

        line.write({'manual_quantity': 20.0})
        self.assertAlmostEqual(line.quantity, 20.0)
        self.assertAlmostEqual(line.cost_subtotal, 200.0)
        self.assertAlmostEqual(estimate.subtotal_cost, 200.0)
        self.assertAlmostEqual(estimate.sale_price, 140.0)
        self.assertAlmostEqual(line.sale_subtotal, 140.0)
        self.assertAlmostEqual(line.sale_unit, 7.0)

        line.write({'discount_renting': 0.5})
        self.assertAlmostEqual(line.sale_subtotal, 130.0)
        self.assertAlmostEqual(line.sale_unit, 6.5)
        self.assertAlmostEqual(estimate.subtotal_cost, 200.0)
        self.assertAlmostEqual(estimate.sale_price, 100.0)

        line.write({'renting_benefit_percent': 0.3})
        self.assertAlmostEqual(line.sale_subtotal, 130.0)
        self.assertAlmostEqual(line.sale_unit, 6.5)
        self.assertAlmostEqual(estimate.sale_price, 130.0)

    def test_renting_discount_and_benefit_are_independent_per_line(self):
        estimate = self._create_estimate(
            is_for_renting=True,
            line_ids=[
                fields.Command.create({
                    'line_type': 'material',
                    'product_id': self.product.id,
                    'name': 'Material con descuento',
                    'manual_quantity': 10.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 10.0,
                    'discount_renting': 0.3,
                }),
                fields.Command.create({
                    'line_type': 'labor',
                    'name': 'Trabajo sin descuento',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 100.0,
                    'discount_renting': 0.0,
                    'renting_benefit_percent': 0.3,
                }),
            ],
        )
        material_line = estimate.line_ids[0]
        labor_line = estimate.line_ids[1]
        self.assertAlmostEqual(estimate.subtotal_cost, 200.0)
        self.assertAlmostEqual(estimate.sale_price, 200.0)
        self.assertAlmostEqual(material_line.sale_subtotal, 70.0)
        self.assertAlmostEqual(material_line.sale_unit, 7.0)
        self.assertAlmostEqual(labor_line.sale_subtotal, 130.0)
        self.assertAlmostEqual(labor_line.sale_unit, 130.0)
        self.assertAlmostEqual(estimate.sale_tax_amount, 0.0)

    def test_renting_benefit_applies_before_discount(self):
        estimate = self._create_estimate(
            is_for_renting=True,
            line_ids=[fields.Command.create({
                'line_type': 'material',
                'name': 'Producto compuesto',
                'manual_quantity': 1.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 100.0,
                'discount_renting': 0.7,
                'renting_benefit_percent': 0.3,
            }), fields.Command.create({
                'line_type': 'material',
                'name': 'Producto compuesto con beneficio incluido',
                'manual_quantity': 1.0,
                'uom_id': self.uom_unit.id,
                'cost_unit': 130.0,
                'discount_renting': 0.7,
            })],
        )
        simple_line, composite_line = estimate.line_ids
        self.assertEqual(estimate.margin_type, 'percent')
        self.assertAlmostEqual(estimate.margin_value, 0.0)
        self.assertAlmostEqual(simple_line.renting_benefit_percent, 0.3)
        self.assertAlmostEqual(simple_line.sale_subtotal, 39.0)
        self.assertAlmostEqual(composite_line.renting_benefit_percent, 0.0)
        self.assertAlmostEqual(composite_line.sale_subtotal, 39.0)
        self.assertAlmostEqual(estimate.sale_price, 78.0)

        estimate.write({'margin_type': 'amount', 'margin_value': 50.0})
        self.assertEqual(estimate.margin_type, 'percent')
        self.assertAlmostEqual(estimate.margin_value, 0.0)

    def test_switching_to_renting_resets_global_pricing(self):
        estimate = self._create_estimate(
            margin_type='amount',
            margin_value=50.0,
        )
        estimate.write({'is_for_renting': True})

        self.assertEqual(estimate.margin_type, 'percent')
        self.assertAlmostEqual(estimate.margin_value, 0.0)
        self.assertAlmostEqual(estimate.sale_price, 30.0)

    def test_renting_line_benefit_is_applied_independently(self):
        estimate = self._create_estimate(
            is_for_renting=True,
            margin_type='percent',
            margin_value=30.0,
            line_ids=[
                fields.Command.create({
                    'line_type': 'material',
                    'name': 'Producto compuesto',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 100.0,
                    'discount_renting': 0.7,
                    'renting_benefit_percent': 0.3,
                }),
                fields.Command.create({
                    'line_type': 'labor',
                    'name': 'Trabajo adicional',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 50.0,
                    'discount_renting': 0.0,
                }),
            ],
        )
        rental_product, extra_line = estimate.line_ids
        self.assertAlmostEqual(rental_product.sale_subtotal, 39.0)
        self.assertAlmostEqual(extra_line.sale_subtotal, 50.0)
        self.assertAlmostEqual(estimate.sale_price, 89.0)
        self.assertAlmostEqual(estimate.margin_amount, -61.0)

    def test_renting_forces_percent_margin_and_zero_global_value(self):
        estimate = self._create_estimate(
            is_for_renting=True,
            margin_type='amount',
            margin_value=30.0,
            line_ids=[
                fields.Command.create({
                    'line_type': 'material',
                    'name': 'Producto compuesto',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 100.0,
                    'discount_renting': 0.7,
                }),
                fields.Command.create({
                    'line_type': 'labor',
                    'name': 'Trabajo adicional',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 50.0,
                    'discount_renting': 0.0,
                }),
            ],
        )
        rental_product, extra_line = estimate.line_ids
        self.assertEqual(estimate.margin_type, 'percent')
        self.assertAlmostEqual(estimate.margin_value, 0.0)
        self.assertAlmostEqual(rental_product.sale_subtotal, 30.0)
        self.assertAlmostEqual(extra_line.sale_subtotal, 50.0)
        self.assertAlmostEqual(estimate.sale_price, 80.0)

    def test_renting_ignores_manual_sale_price_and_uses_line_pricing(self):
        estimate = self._create_estimate(
            is_for_renting=True,
            margin_type='manual',
            manual_sale_price=180.0,
            line_ids=[
                fields.Command.create({
                    'line_type': 'material',
                    'name': 'Producto compuesto',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 100.0,
                    'discount_renting': 0.7,
                }),
                fields.Command.create({
                    'line_type': 'labor',
                    'name': 'Trabajo adicional',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 50.0,
                    'discount_renting': 0.0,
                }),
            ],
        )
        self.assertEqual(estimate.margin_type, 'percent')
        self.assertAlmostEqual(estimate.margin_value, 0.0)
        self.assertAlmostEqual(estimate.sale_price, 80.0)
        self.assertAlmostEqual(sum(estimate.line_ids.mapped('sale_subtotal')), 80.0)

    def test_renting_final_price_flows_to_quote_and_generated_product(self):
        estimate = self._create_estimate(
            is_for_renting=True,
            margin_type='percent',
            margin_value=30.0,
            line_ids=[
                fields.Command.create({
                    'line_type': 'material',
                    'name': 'Producto compuesto',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 100.0,
                    'discount_renting': 0.7,
                    'renting_benefit_percent': 0.3,
                }),
                fields.Command.create({
                    'line_type': 'labor',
                    'name': 'Trabajo adicional',
                    'manual_quantity': 1.0,
                    'uom_id': self.uom_unit.id,
                    'cost_unit': 50.0,
                    'discount_renting': 0.0,
                }),
            ],
        )
        self.assertAlmostEqual(estimate.sale_price, 89.0)

        estimate.action_review()
        estimate.action_approve()
        estimate.action_create_sale_order()
        self.assertAlmostEqual(estimate.sale_order_id.order_line.price_unit, 89.0)

        wizard = self.env['product.from.estimate.wizard'].with_context(
            active_id=estimate.id,
        ).create({
            'name': 'Producto final de alquiler',
            'price': 0.0,
        })
        wizard.action_generate_product()
        generated_product = self.env['product.product'].search([
            ('name', '=', 'Producto final de alquiler'),
        ], limit=1)
        self.assertAlmostEqual(generated_product.list_price, 89.0)

    def test_estimate_can_be_saved_as_template(self):
        estimate = self._create_estimate(
            margin_type='amount',
            margin_value=25.0,
            quote_detail_mode='detail',
        )
        estimate.line_ids.write({'renting_benefit_percent': 0.25})
        action = estimate.action_save_as_template()
        template = self.env['partyon.estimate.template'].browse(action['res_id'])
        self.assertEqual(template.name, estimate.estimate_name)
        self.assertEqual(template.margin_type, estimate.margin_type)
        self.assertEqual(template.margin_value, estimate.margin_value)
        self.assertEqual(template.quote_detail_mode, estimate.quote_detail_mode)
        self.assertEqual(len(template.line_ids), len(estimate.line_ids))
        self.assertEqual(template.line_ids.name, estimate.line_ids.name)
        self.assertAlmostEqual(template.line_ids.renting_benefit_percent, 0.25)

        rental_estimate = self._create_estimate(
            is_for_renting=True,
            template_id=template.id,
        )
        rental_estimate.action_apply_template()
        self.assertAlmostEqual(rental_estimate.line_ids.renting_benefit_percent, 0.25)

    def test_summary_sale_order_uses_sale_price_and_internal_cost(self):
        estimate = self._create_estimate()
        estimate.action_review()
        estimate.action_approve()
        estimate.action_create_sale_order()
        sale_order = estimate.sale_order_id
        self.assertEqual(estimate.state, 'quoted')
        self.assertEqual(sale_order.partyon_estimate_id, estimate)
        self.assertEqual(len(sale_order.order_line), 1)
        self.assertAlmostEqual(sale_order.order_line.price_unit, 130.0)
        self.assertAlmostEqual(sale_order.order_line.purchase_price, 100.0)

    def test_detailed_sale_order_distributes_fixed_margin(self):
        estimate = self._create_estimate(
            margin_type='amount',
            margin_value=30.0,
            quote_detail_mode='detail',
            line_ids=[
                fields.Command.create({
                    'line_type': 'material', 'name': 'Material',
                    'manual_quantity': 1.0, 'uom_id': self.uom_unit.id,
                    'cost_unit': 100.0,
                }),
                fields.Command.create({
                    'line_type': 'labor', 'name': 'Trabajo',
                    'manual_quantity': 1.0, 'uom_id': self.uom_unit.id,
                    'cost_unit': 50.0,
                }),
            ],
        )
        estimate.action_review()
        estimate.action_approve()
        estimate.action_create_sale_order()
        self.assertEqual(len(estimate.sale_order_id.order_line), 2)
        self.assertAlmostEqual(sum(estimate.sale_order_id.order_line.mapped('price_subtotal')), 180.0)
