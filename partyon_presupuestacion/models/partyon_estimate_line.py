# -*- coding: utf-8 -*-

from math import isfinite

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.exceptions import UserError

LINE_TYPES = [
    ('material', 'Material'),
    ('labor', 'Mano de obra'),
    ('external', 'Servicio externo'),
    ('shipping', 'Envío'),
    ('overhead', 'Coste general'),
    ('extra', 'Extra / imprevisto'),
]

CALCULATION_METHODS = [
    ('manual', 'Cantidad manual'),
    ('area', 'Área'),
    ('volume', 'Volumen'),
    ('hours', 'Horas'),
    ('length', 'Largo'),
    ('fuel', 'Consumo de gasolina'),
]


class PartyonEstimateCostMixin(models.AbstractModel):
    _name = 'partyon.estimate.cost.mixin'
    _description = 'Datos comunes de costes de presupuestación'

    company_id = fields.Many2one('res.company', string='Compañía')
    currency_id = fields.Many2one('res.currency', string='Moneda')
    sequence = fields.Integer(default=10)
    line_type = fields.Selection(
        LINE_TYPES,
        string='Tipo',
        required=True,
        default='material',
    )
    product_id = fields.Many2one(
        'product.product',
        string='Producto / recurso',
        check_company=True,
    )
    name = fields.Char(string='Descripción', required=True)
    calculation_method = fields.Selection(
        CALCULATION_METHODS,
        string='Cálculo',
        required=True,
        default='manual',
    )
    manual_quantity = fields.Float(
        string='Cantidad manual',
        default=1.0,
        digits='Product Unit of Measure',
    )
    pieces = fields.Float(
        string='Piezas',
        default=1.0,
        digits='Product Unit of Measure',
    )
    dimension_uom_id = fields.Many2one(
        'uom.uom',
        string='Unidad de las medidas',
        domain=[('name', 'in', ['cm', 'm'])],
        # Para limitar las unidades de las dimensiones, lo suyo es en la vista pero no se actualiza
        default=lambda self: self.env.ref('uom.product_uom_cm'),
        help='Unidad utilizada para ancho, largo y profundidad.',
    )
    width = fields.Float(string='Ancho')
    height = fields.Float(string='Largo')
    depth = fields.Float(string='Profundidad')
    hours = fields.Float(string='Tiempo')
    travel_distance_km = fields.Float(string='Distancia km', help='Distancia total del desplazamiento.')
    travel_duration_hours = fields.Float(string='Horas de trayecto', help='Duración total del desplazamiento en horas.')
    travel_worker_count = fields.Integer(string='Nº Operarios', default=1)
    fuel_consumption_per_km = fields.Float(string='Consumo / km (l)', readonly=True)
    waste_percent = fields.Float(
        string='Merma (%)',
        help='Porcentaje adicional de material por recortes, pruebas o desperdicio.',
    )
    quantity = fields.Float(
        string='Cantidad calculada',
        compute='_compute_quantity',
        store=True,
        digits='Product Unit of Measure',
    )
    uom_id = fields.Many2one('uom.uom', string='Unidad de medida')
    cost_unit = fields.Float(
        string='Coste unitario',
        required=True,
        min_display_digits='Product Price',
        help='Coste por cada unidad de consumo seleccionada.',
    )
    cost_subtotal = fields.Monetary(
        string='Coste total',
        compute='_compute_cost_subtotal',
        store=True,
        currency_field='currency_id',
    )
    use_custom_margin = fields.Boolean(
        string='Aplicar margen propio',
        help='Sustituye el margen global solo en esta línea. Use 0 % para venderla a coste.',
    )
    custom_margin_percent = fields.Float(string='Margen propio (%)')

    @api.constrains('use_custom_margin', 'custom_margin_percent')
    def _check_custom_margin_percent(self):
        for line in self:
            if line.use_custom_margin and line.custom_margin_percent < 0:
                raise ValidationError(_('El margen propio no puede ser negativo.'))

    time_unit_sel = fields.Selection(
        [("minutes", "Minutos"),
         ("hours", "Horas")],
        string='Unidad de tiempo',
        default='minutes',
    )
    machine_product_type = fields.Selection(
        [
            ('cnc', 'CNC'),
            ('3d', 'Impresora 3d'),
            ('wire', 'Hilo Caliente'),
        ],
        string='Tipo de producto',
        default='cnc',
    )
    machine_setup_time_total = fields.Float(
        string='Tiempo de poner máquina',
        help='Tiempo total de preparación de la máquina para esta línea, independiente del número de piezas.',
    )
    machine_setup_time_unit_sel = fields.Selection(
        [('minutes', 'Minutos'), ('hours', 'Horas')],
        string='Unidad de tiempo de preparación',
        default='minutes',
        required=True,
    )

    @api.constrains('machine_setup_time_total')
    def _check_machine_setup_time(self):
        if any(line.machine_setup_time_total < 0 for line in self):
            raise ValidationError(_('El tiempo de poner máquina no puede ser negativo.'))

    def _get_calculation_reference_uom(self):
        self.ensure_one()
        xml_ids = {
            'area': 'uom.product_uom_square_meter',
            'volume': 'uom.product_uom_cubic_meter',
            'hours': 'uom.product_uom_hour',
            'length': 'uom.product_uom_meter',
            'fuel': 'uom.product_uom_litre',
        }
        return self.env.ref(xml_ids[self.calculation_method])

    @api.model
    def _get_fuel_consumption(self):
        return float(self.env['ir.config_parameter'].sudo().get_param(
            'partyon_presupuestacion.fuel_consumption_per_km', 0.0,
        ))

    def _get_calculation_method_from_uom(self, uom):
        if not uom:
            return 'manual'
        references = [
            ('area', self.env.ref('uom.product_uom_square_meter')),
            ('volume', self.env.ref('uom.product_uom_cubic_meter')),
            ('hours', self.env.ref('uom.product_uom_hour')),
            ('length', self.env.ref('uom.product_uom_meter')),
        ]
        return next(
            (method for method, reference in references if uom._has_common_reference(reference)),
            'manual',
        )

    def _dimensions_in_meters(self):
        self.ensure_one()
        dimension_uom = self.dimension_uom_id or self.env.ref('uom.product_uom_cm')
        meter = self.env.ref('uom.product_uom_meter')
        if not dimension_uom._has_common_reference(meter):
            return 0.0, 0.0, 0.0
        return (
            dimension_uom._compute_quantity(self.width, meter, round=False),
            dimension_uom._compute_quantity(self.height, meter, round=False),
            dimension_uom._compute_quantity(self.depth, meter, round=False),
        )

    @api.depends(
        'calculation_method', 'manual_quantity', 'pieces', 'width', 'height',
        'depth', 'hours', 'time_unit_sel', 'waste_percent', 'dimension_uom_id',
        'dimension_uom_id.factor', 'uom_id', 'uom_id.factor',
        'travel_distance_km', 'fuel_consumption_per_km',
    )
    def _compute_quantity(self):
        for line in self:
            factor = 1.0 + (line.waste_percent / 100.0)
            pieces = line.pieces or 0.0
            if line.calculation_method == 'area':
                width, height, _depth = line._dimensions_in_meters()
                base_quantity = width * height * pieces * factor
                reference_uom = line._get_calculation_reference_uom()
                line.quantity = (
                    reference_uom._compute_quantity(base_quantity, line.uom_id, round=False)
                    if line.uom_id and reference_uom._has_common_reference(line.uom_id)
                    else base_quantity
                )
            elif line.calculation_method == 'length':
                _width, height, _depth = line._dimensions_in_meters()
                base_quantity = height * pieces * factor
                reference_uom = line._get_calculation_reference_uom()
                line.quantity = (
                    reference_uom._compute_quantity(base_quantity, line.uom_id, round=False)
                    if line.uom_id and reference_uom._has_common_reference(line.uom_id)
                    else base_quantity
                )
            elif line.calculation_method == 'volume':
                width, height, depth = line._dimensions_in_meters()
                base_quantity = width * height * depth * pieces * factor
                reference_uom = line._get_calculation_reference_uom()
                line.quantity = (
                    reference_uom._compute_quantity(base_quantity, line.uom_id, round=False)
                    if line.uom_id and reference_uom._has_common_reference(line.uom_id)
                    else base_quantity
                )
            elif line.calculation_method == 'hours':
                if line.time_unit_sel == 'minutes':
                    base_quantity = (line.hours / 60) * pieces
                else:
                    base_quantity = line.hours * pieces

                reference_uom = line._get_calculation_reference_uom()
                line.quantity = (
                    reference_uom._compute_quantity(base_quantity, line.uom_id, round=False)
                    if line.uom_id and reference_uom._has_common_reference(line.uom_id)
                    else base_quantity
                )
            elif line.calculation_method == 'fuel':
                litres = line.travel_distance_km * line.fuel_consumption_per_km
                reference_uom = line._get_calculation_reference_uom()
                line.quantity = (
                    reference_uom._compute_quantity(litres, line.uom_id, round=False)
                    if line.uom_id and reference_uom._has_common_reference(line.uom_id)
                    else litres
                )
            else:
                line.quantity = line.manual_quantity

    @api.depends('quantity', 'cost_unit')
    def _compute_cost_subtotal(self):
        for line in self:
            line.cost_subtotal = line.quantity * line.cost_unit

    @api.onchange('product_id')
    def _onchange_product_id(self):
        for line in self:
            if not line.product_id:
                if line.calculation_method == 'fuel':
                    line.calculation_method = 'manual'
                    line.uom_id = False
                continue
            line.name = line.product_id.display_name
            line.uom_id = line.product_id.uom_id
            line.cost_unit = line.product_id.standard_price
            if line.product_id.need_travel_cost:
                line.calculation_method = 'fuel'
                line.fuel_consumption_per_km = line._get_fuel_consumption()
            else:
                line.calculation_method = line._get_calculation_method_from_uom(line.product_id.uom_id)

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            product = self.env['product.product'].browse(values.get('product_id')).exists()
            if not product:
                continue
            if product.need_travel_cost:
                values['calculation_method'] = 'fuel'
                if 'fuel_consumption_per_km' not in values:
                    values['fuel_consumption_per_km'] = self._get_fuel_consumption()
            elif values.get('calculation_method') in (None, 'manual'):
                calculation_method = self._get_calculation_method_from_uom(product.uom_id)
                if calculation_method != 'manual':
                    values['calculation_method'] = calculation_method
            values.setdefault('uom_id', product.uom_id.id)
            values.setdefault('name', product.display_name)
            values.setdefault('cost_unit', product.standard_price)
        return super().create(vals_list)

    def write(self, vals):
        if 'product_id' not in vals:
            return super().write(vals)
        product = self.env['product.product'].browse(vals['product_id'])
        switched_lines = self.filtered(lambda line: line.product_id != product and (
            line.calculation_method == 'fuel' or product.need_travel_cost
        ))
        if switched_lines:
            product_vals = dict(vals)
            if product.need_travel_cost:
                product_vals['calculation_method'] = 'fuel'
                if 'fuel_consumption_per_km' not in product_vals:
                    product_vals['fuel_consumption_per_km'] = self._get_fuel_consumption()
            else:
                product_vals['calculation_method'] = self._get_calculation_method_from_uom(product.uom_id)
            product_vals.setdefault('uom_id', product.uom_id.id)
            if product:
                product_vals.setdefault('name', product.display_name)
                product_vals.setdefault('cost_unit', product.standard_price)
            super(PartyonEstimateCostMixin, switched_lines).write(product_vals)
        return super(PartyonEstimateCostMixin, self - switched_lines).write(vals)

    @api.onchange('calculation_method')
    def _onchange_calculation_method(self):
        for line in self:
            if line.calculation_method == 'manual':
                if line.product_id:
                    line.uom_id = line.product_id.uom_id
                    line.cost_unit = line.product_id.standard_price
                continue
            reference_uom = line._get_calculation_reference_uom()
            if line.product_id:
                line.uom_id = line.product_id.uom_id
                line.cost_unit = line.product_id.standard_price
            else:
                line.uom_id = reference_uom

    @api.constrains(
        'calculation_method', 'manual_quantity', 'pieces', 'width', 'height',
        'depth', 'hours', 'waste_percent', 'cost_unit', 'dimension_uom_id',
        'uom_id', 'product_id', 'travel_distance_km', 'travel_duration_hours',
        'travel_worker_count', 'fuel_consumption_per_km',
    )
    def _check_cost_inputs(self):
        for line in self:
            if line.cost_unit < 0:
                raise ValidationError(_('El coste unitario no puede ser negativo.'))
            if line.waste_percent < 0:
                raise ValidationError(_('La merma no puede ser negativa.'))
            if line.calculation_method == 'manual' and line.manual_quantity <= 0:
                raise ValidationError(_('La cantidad manual debe ser mayor que cero.'))
            if line.calculation_method in ('area', 'volume'):
                if line.width <= 0 or line.height <= 0 or line.pieces <= 0:
                    raise ValidationError(_('Las dimensiones y las piezas deben ser mayores que cero.'))
                meter = self.env.ref('uom.product_uom_meter')
                if not line.dimension_uom_id or not line.dimension_uom_id._has_common_reference(meter):
                    raise ValidationError(_('La unidad de las medidas debe ser una unidad de longitud.'))
            if line.calculation_method == 'volume' and line.depth <= 0:
                raise ValidationError(_('La profundidad debe ser mayor que cero.'))
            if line.calculation_method == 'hours' and (line.hours <= 0 or line.pieces <= 0):
                raise ValidationError(_('Las horas y las piezas deben ser mayores que cero.')) # Checkear aqui.
            if line.calculation_method == 'fuel':
                if not line.product_id:
                    raise ValidationError(_('Seleccione un producto de gasolina para calcular el desplazamiento.'))
                if not isfinite(line.fuel_consumption_per_km) or line.fuel_consumption_per_km <= 0:
                    raise ValidationError(_('Configure un «Consumo / km (l)» mayor que cero en Ajustes → Presupuestación → Transporte.'))
                if (
                    not isfinite(line.travel_distance_km) or line.travel_distance_km <= 0
                    or not isfinite(line.travel_duration_hours) or line.travel_duration_hours <= 0
                    or line.travel_worker_count <= 0
                ):
                    raise ValidationError(_('La distancia, las horas de trayecto y el número de operarios deben ser mayores que cero.'))
            if line.calculation_method != 'manual':
                reference_uom = line._get_calculation_reference_uom()
                if not line.uom_id or not reference_uom._has_common_reference(line.uom_id):
                    line_desc = line.product_id.display_name if line.product_id else line.name
                    method_label = dict(CALCULATION_METHODS).get(line.calculation_method, line.calculation_method)
                    current_uom = line.uom_id.display_name if line.uom_id else _('sin unidad')
                    raise ValidationError(_(
                        'La línea "%(line)s" no se puede guardar: la unidad de consumo '
                        '"%(uom)s" no es compatible con el método de cálculo "%(method)s". '
                        'Se espera una unidad compatible con "%(example)s".'
                    ) % {
                        'line': line_desc,
                        'uom': current_uom,
                        'method': method_label,
                        'example': reference_uom.display_name,
                    })
                if line.product_id and line.uom_id != line.product_id.uom_id:
                    raise ValidationError(_(
                        'La unidad de la línea debe ser la unidad configurada en el producto.'
                    ))


class PartyonEstimateLine(models.Model):
    _name = 'partyon.estimate.line'
    _description = 'Línea de presupuesto interno'
    _inherit = 'partyon.estimate.cost.mixin'
    _order = 'sequence, id'
    _check_company_auto = True

    estimate_id = fields.Many2one(
        'partyon.estimate',
        string='Presupuesto',
        required=True,
        ondelete='cascade',
        index=True,
    )
    company_id = fields.Many2one(
        related='estimate_id.company_id',
        store=True,
        index=True,
    )
    currency_id = fields.Many2one(
        related='estimate_id.currency_id',
        store=True,
    )
    available_quantity = fields.Float(
        string='Disponible',
        compute='_compute_stock_quantities',
        digits='Product Unit of Measure',
    )
    remaining_quantity = fields.Float(
        string='Quedaría',
        compute='_compute_stock_quantities',
        digits='Product Unit of Measure',
    )
    shortage_quantity = fields.Float(
        string='Faltante',
        compute='_compute_stock_quantities',
        digits='Product Unit of Measure',
    )
    sale_unit = fields.Monetary(
        string='Venta unitaria',
        compute='_compute_sale_values',
        currency_field='currency_id',
    )
    sale_subtotal = fields.Monetary(
        string='Venta total',
        compute='_compute_sale_values',
        currency_field='currency_id',
    )
    margin_amount = fields.Monetary(
        string='Beneficio',
        compute='_compute_sale_values',
        currency_field='currency_id',
    )
    tax_ids = fields.Many2many(
        'account.tax',
        string='Impuestos',
        compute='_compute_tax_ids',
        store=True,
        readonly=False,
        check_company=True,
    )
    sale_tax_amount = fields.Monetary(
        string='IVA',
        compute='_compute_sale_tax_values',
        currency_field='currency_id',
    )
    sale_total = fields.Monetary(
        string='Total con IVA',
        compute='_compute_sale_tax_values',
        currency_field='currency_id',
    )
    discount_renting = fields.Float(
        string='Descuento',
        default=lambda self: float(self.env['ir.config_parameter'].sudo().get_param(
            'partyon_presupuestacion.default_discount_renting', 0.7,
        )),
    )
    renting_benefit_percent = fields.Float(
        string='Beneficio de alquiler',
        default=0.0,
        help='Beneficio aplicado antes del descuento de alquiler. '
             '30% se almacena como 0,30.',
    )
    machine_time_total = fields.Float(string="Tiempo total de máquinaria", default=0)
    machine_time_unit_sel = fields.Selection(
        [("minutes", "Minutos"), ("hours", "Horas")],
        string='Unidad de tiempo de máquina',
        default='minutes',
    )
    machine_time_per_unit = fields.Float(string="Tiempo de máquina por unidad") # compute='_compute_machine_time_per_unit'
    need_machine_cost = fields.Boolean(string="Necesita producto de coste", related='product_id.need_machine_cost')
    is_machine_cost_line = fields.Boolean(copy=False, readonly=True)
    is_machine_setup_line = fields.Boolean(copy=False, readonly=True)
    source_line_id = fields.Many2one(
        'partyon.estimate.line',
        string='Línea origen',
        index=True,
    )
    machine_cost_line_ids = fields.One2many(
        'partyon.estimate.line',
        'source_line_id',
        string='Costes de maquinaria',
        domain=[('is_machine_cost_line', '=', True)],
    )
    machine_lines_grouped = fields.Boolean(
        related='estimate_id.machine_lines_grouped',
    )
    is_travel_cost_line = fields.Boolean(copy=False, readonly=True)
    travel_cost_line_ids = fields.One2many(
        'partyon.estimate.line',
        'source_line_id',
        string='Horas de desplazamiento',
        domain=[('is_travel_cost_line', '=', True)],
    )

    @api.constrains('renting_benefit_percent')
    def _check_renting_benefit_percent(self):
        for line in self:
            if line.renting_benefit_percent < 0:
                raise ValidationError(_('El beneficio de alquiler no puede ser negativo.'))

    # @api.depends('product_id')
    # def _compute_machine_time_per_unit(self):
    #     for record in self:
    #         if record.product_id and record.product_id.need_machine_cost:
    #             record.machine_time_per_unit = record.product_id.machine_time_per_unit
    #         else:
    #             record.machine_time_per_unit = 0
    # @api.onchange('product_id','quantity')
    # def _compute_machine_time_total(self):
    #     for record in self:
    #         if record.product_id and record.product_id.need_machine_cost:
    #             record.machine_time_total = record.machine_time_per_unit * record.quantity
    #         else:
    #             record.machine_time_total = 0

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get('skip_travel_cost_sync'):
            lines.filtered(lambda line: line.calculation_method == 'fuel').estimate_id._sync_travel_cost_lines()
        return lines

    def write(self, vals):
        changed_lines = self.browse()
        if 'machine_product_type' in vals:
            changed_lines = self.filtered(
                lambda line: not line.is_machine_cost_line
                and line.machine_product_type != vals['machine_product_type']
            )
        travel_changed = not self.env.context.get('skip_travel_cost_sync') and bool({
            'product_id', 'calculation_method', 'travel_distance_km', 'travel_duration_hours',
            'travel_worker_count', 'fuel_consumption_per_km', 'estimate_id',
        }.intersection(vals))
        if travel_changed:
            travel_estimates = self.filtered(lambda line: line.calculation_method == 'fuel').estimate_id
        result = super().write(vals)
        for line in changed_lines.filtered('need_machine_cost'):
            operation_lines = line.machine_cost_line_ids.filtered(lambda cost: not cost.is_machine_setup_line)
            if not operation_lines:
                continue
            product = line._get_machine_cost_product(required=True)
            # Keep the hours already entered on the linked cost line.
            operation_lines.filtered(lambda cost: cost.product_id != product).write({
                'product_id': product.id,
                'uom_id': product.uom_id.id,
                'cost_unit': product.standard_price,
            })
        setup_inputs = {'machine_setup_time_total', 'machine_setup_time_unit_sel', 'product_id', 'machine_time_total'}
        if setup_inputs.intersection(vals) and not self.env.context.get('skip_machine_cost_sync'):
            self.filtered(
                lambda line: not line.is_machine_cost_line and (
                    line.machine_setup_time_total
                    or line.machine_cost_line_ids.filtered('is_machine_setup_line')
                )
            ).estimate_id._sync_machine_cost_lines()
        if travel_changed:
            travel_estimates |= self.filtered(lambda line: line.calculation_method == 'fuel').estimate_id
            travel_estimates._sync_travel_cost_lines()
        return result

    def unlink(self):
        # Delete linked costs before PostgreSQL clears their source_line_id.
        dependent_costs = self.machine_cost_line_ids - self
        travel_costs = self.travel_cost_line_ids - self
        if dependent_costs or travel_costs:
            self.check_access('unlink')
            dependent_costs.unlink()
            travel_costs.sudo().unlink()
        return super().unlink()

    def _generate_travel_cost(self, hours):
        self.ensure_one()
        product_id = self.env['ir.config_parameter'].sudo().get_param(
            'partyon_presupuestacion.product_travel_cost_id',
        )
        product = self.env['product.product'].browse(int(product_id) if product_id else []).exists()
        if not product or not product.active:
            raise UserError(_('Configure el producto de «Horas de desplazamiento» en Ajustes → Presupuestación → Transporte.'))
        if product.uom_id != self.env.ref('uom.product_uom_hour'):
            raise UserError(_('El producto de «Horas de desplazamiento» debe tener como unidad Horas.'))
        return self.create({
            'estimate_id': self.estimate_id.id,
            'source_line_id': self.id,
            'is_travel_cost_line': True,
            'product_id': product.id,
            'name': _('Horas de desplazamiento'),
            'line_type': 'labor',
            'calculation_method': 'hours',
            'time_unit_sel': 'hours',
            'hours': hours,
            'cost_unit': product.with_company(self.company_id).standard_price,
        })

    def _get_machine_cost_product(self, required=False, *, setup=False):
        """Producto configurado para la operación elegida o para la preparación."""
        self.ensure_one()
        machine_type = 'setup' if setup else self.machine_product_type
        if not machine_type:
            raise UserError(_('Debe seleccionar un producto de coste válido.'))
        product_id = self.env['ir.config_parameter'].sudo().get_param(
            f'partyon_presupuestacion.product_machine_cost_{machine_type}'
        )
        product = self.env['product.product'].browse(int(product_id) if product_id else []).exists()
        if required and not product:
            machine_label = _('Tiempo de poner máquina') if setup else dict(
                self._fields['machine_product_type']._description_selection(self.env)
            )[machine_type]
            raise UserError(_(
                'Configure el producto de coste de «%(machine)s» en Ajustes → Presupuestación '
                '→ Productos de Coste de Maquinaria.', machine=machine_label,
            ))
        if setup and product and not product.uom_id._has_common_reference(self.env.ref('uom.product_uom_hour')):
            raise UserError(_('El producto de coste de «Tiempo de poner máquina» debe usar una unidad de tiempo.'))
        return product.with_company(self.company_id)

    def _get_machine_setup_hours(self):
        self.ensure_one()
        return (
            self.machine_setup_time_total / 60.0
            if self.machine_setup_time_unit_sel == 'minutes' else self.machine_setup_time_total
        )

    def _generate_machine_cost(self, *, setup=False):
        self.ensure_one()
        if self.machine_time_total <= 0:
            raise UserError("Debe especificar un tiempo de maquinaria mayor a 0. No se ha añadido la linea de maquinaria!")

        machine_product = self._get_machine_cost_product(required=True, setup=setup)
        if setup:
            machine_hours = self._get_machine_setup_hours()
        else:
            machine_hours = self.machine_time_total
            if self.machine_time_unit_sel == 'minutes':
                machine_hours = self.machine_time_total / 60

        vals = {
            'product_id': machine_product.id,
            'estimate_id': self.estimate_id.id,
            'source_line_id': self.id,
            'name': _('Tiempo de poner máquina') if setup else _('Linea de coste de maquinaria'),
            'line_type': 'extra',
            'calculation_method': 'hours',
            'cost_unit': machine_product.standard_price,
            'hours': machine_hours,
            'time_unit_sel': 'hours',
            'pieces': 1.0,
            'is_machine_cost_line': True,
            'is_machine_setup_line': setup,
        }

        partyon_line = self.env['partyon.estimate.line'].create(vals)
        return partyon_line

    def _prepare_estimate_line_values(self):
        self.ensure_one()
        return {
            'sequence': self.sequence,
            'line_type': self.line_type,
            'product_id': self.product_id.id,
            'name': self.name,
            'calculation_method': self.calculation_method,
            'dimension_uom_id': self.dimension_uom_id.id,
            'manual_quantity': self.manual_quantity,
            'pieces': self.pieces,
            'width': self.width,
            'height': self.height,
            'depth': self.depth,
            'hours': self.hours,
            'time_unit_sel': self.time_unit_sel,
            'waste_percent': self.waste_percent,
            'uom_id': self.uom_id.id,
            'cost_unit': self.cost_unit,
            'discount_renting': self.discount_renting,
            'renting_benefit_percent': self.renting_benefit_percent,
            'use_custom_margin': self.use_custom_margin,
            'custom_margin_percent': self.custom_margin_percent,
            'machine_time_total': self.machine_time_total,
            'machine_time_unit_sel': self.machine_time_unit_sel,
            'machine_product_type': self.machine_product_type,
            'machine_setup_time_total': self.machine_setup_time_total,
            'machine_setup_time_unit_sel': self.machine_setup_time_unit_sel,
            'travel_distance_km': self.travel_distance_km,
            'travel_duration_hours': self.travel_duration_hours,
            'travel_worker_count': self.travel_worker_count,
            'fuel_consumption_per_km': self.fuel_consumption_per_km,
        }

    @api.depends('product_id', 'quantity')
    def _compute_stock_quantities(self):
        for line in self:
            available = (
                line.product_id.with_company(line.company_id).qty_available
                if line.product_id and line.product_id.is_storable else 0.0
            )
            line.available_quantity = available
            line.remaining_quantity = max(available - line.quantity, 0.0)
            line.shortage_quantity = max(line.quantity - available, 0.0)

    def _get_percent_sale_subtotal(self):
        self.ensure_one()
        margin = self.estimate_id.margin_value
        if self.use_custom_margin and not self.is_machine_cost_line:
            margin = self.custom_margin_percent
        return self.cost_subtotal * (1.0 + margin / 100.0)

    @api.depends(
        'quantity', 'cost_subtotal', 'estimate_id.sale_price',
        'estimate_id.subtotal_cost', 'estimate_id.line_ids.cost_subtotal',
        'estimate_id.is_for_renting', 'estimate_id.margin_type',
        'estimate_id.margin_value', 'estimate_id.manual_sale_price',
        'discount_renting', 'renting_benefit_percent',
        'use_custom_margin', 'custom_margin_percent', 'is_machine_cost_line',
    )
    def _compute_sale_values(self):
        renting_subtotals_by_estimate = {}
        for line in self:
            estimate = line.estimate_id
            if not estimate or not estimate.line_ids:
                sale_subtotal = 0.0
            elif estimate.is_for_renting:
                if estimate.id not in renting_subtotals_by_estimate:
                    renting_subtotals_by_estimate[estimate.id] = estimate._get_renting_sale_subtotals()
                sale_subtotal = renting_subtotals_by_estimate[estimate.id].get(line.id, 0.0)
            elif estimate.margin_type == 'percent':
                sale_subtotal = line._get_percent_sale_subtotal()
            elif estimate.margin_type == 'manual':
                sale_subtotal = (
                    estimate.manual_sale_price * line.cost_subtotal / estimate.subtotal_cost
                    if estimate.subtotal_cost
                    else estimate.manual_sale_price / len(estimate.line_ids)
                )
            elif estimate.subtotal_cost:
                sale_subtotal = estimate.sale_price * line.cost_subtotal / estimate.subtotal_cost
            else:
                sale_subtotal = estimate.sale_price / len(estimate.line_ids)
            line.sale_subtotal = sale_subtotal
            line.sale_unit = sale_subtotal / line.quantity if line.quantity else 0.0
            line.margin_amount = sale_subtotal - line.cost_subtotal

    @api.depends('product_id', 'estimate_id.partner_id', 'company_id')
    def _compute_tax_ids(self):
        fiscal_position_model = self.env['account.fiscal.position']
        for line in self:
            taxes = (
                line.product_id.taxes_id._filter_taxes_by_company(line.company_id)
                if line.product_id else False
            )
            if not taxes:
                line.tax_ids = False
                continue
            fiscal_position = fiscal_position_model._get_fiscal_position(
                line.estimate_id.partner_id
            )
            line.tax_ids = fiscal_position.map_tax(taxes)

    @api.depends('sale_subtotal', 'tax_ids', 'estimate_id.partner_id')
    def _compute_sale_tax_values(self):
        for line in self:
            if not line.tax_ids or not line.sale_subtotal:
                line.sale_tax_amount = 0.0
                line.sale_total = line.sale_subtotal
                continue
            res = line.tax_ids.compute_all(
                line.sale_subtotal,
                currency=line.currency_id,
                quantity=1.0,
                product=line.product_id,
                partner=line.estimate_id.partner_id,
            )
            line.sale_tax_amount = sum(
                tax_values.get('amount', 0.0) for tax_values in res.get('taxes', [])
            )
            line.sale_total = res['total_included']
