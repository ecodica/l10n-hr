from odoo import fields, models, api, _


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    l10n_hr_kpd_id = fields.Many2one(comodel_name='l10n.hr.kpd', string="KPD Code", compute='_compute_l10n_hr_kpd_id',
                                     store=True, readonly=True, precompute=True,
                                     domain=[('type', '=', '6')])
    l10n_hr_kpd_reference_date = fields.Date(
        string="KPD Reference Date", compute='_compute_l10n_hr_kpd_reference_date',
    )
    l10n_hr_kpd_is_valid_on_invoice = fields.Boolean(
        string="KPD Valid on Invoice", compute='_compute_l10n_hr_kpd_validity',
    )
    l10n_hr_kpd_warning = fields.Char(
        string="KPD Warning", compute='_compute_l10n_hr_kpd_validity',
    )

    def _compute_l10n_hr_kpd_id(self):
        for line in self:
            kpd = line.product_id.with_company(line.company_id).l10n_hr_property_kpd_id
            if not kpd:
                kpd = line.product_id.categ_id.l10n_hr_kpd_id
                if not kpd:
                    parent_categories = self.env['product.category'].search(
                        [('id', 'parent_of', line.product_id.categ_id.id),
                         ('l10n_hr_kpd_id', '!=', False)],
                        order='parent_id ASC'
                    )
                    kpd = fields.first(parent_categories).l10n_hr_kpd_id
            line.l10n_hr_kpd_id = kpd.id

    @api.depends('move_id.invoice_date', 'move_id.date')
    def _compute_l10n_hr_kpd_reference_date(self):
        for line in self:
            move = line.move_id
            line.l10n_hr_kpd_reference_date = (
                (move and (move.invoice_date or move.date))
                or fields.Date.context_today(line)
            )

    def _l10n_hr_kpd_get_warning(self, reference_date=None):
        self.ensure_one()
        kpd = self.l10n_hr_kpd_id
        if not kpd:
            return False
        date = reference_date or self.l10n_hr_kpd_reference_date or fields.Date.context_today(self)
        return kpd._l10n_hr_kpd_validity_warning(date)

    @api.depends('l10n_hr_kpd_id', 'l10n_hr_kpd_id.date_start', 'l10n_hr_kpd_id.date_end',
                 'l10n_hr_kpd_reference_date')
    def _compute_l10n_hr_kpd_validity(self):
        for line in self:
            warning = line._l10n_hr_kpd_get_warning()
            line.l10n_hr_kpd_is_valid_on_invoice = not bool(warning)
            line.l10n_hr_kpd_warning = warning or False

    @api.onchange('l10n_hr_kpd_id')
    def _onchange_l10n_hr_kpd_id_warning(self):
        for line in self:
            warning = line._l10n_hr_kpd_get_warning()
            if warning:
                return {
                    'warning': {
                        'title': _("Invalid KPD code"),
                        'message': warning,
                    }
                }

    @api.onchange('product_id')
    def _inverse_product_id(self):
        super(AccountMoveLine, self)._inverse_product_id()
        if self.product_id or not self.l10n_hr_kpd_id:
            self._conditional_add_to_compute('l10n_hr_kpd_id', lambda line: (
                    line.display_type == 'product' and line.move_id.is_invoice(True)
            ))
