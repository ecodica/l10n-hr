from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.osv.expression import NEGATIVE_TERM_OPERATORS
import re

CODE_PATTERNS = {
    '1': r"[A-Z]",
    '2': r"^\d{2}$",
    '3': r"^\d{2}\.\d$",
    '4': r"^\d{2}\.\d{2}$",
    '5': r"^\d{2}\.\d{2}\.\d$",
    '6': r"^\d{2}\.\d{2}\.\d{2}$"
}


class L10nHrKpd(models.Model):
    _name = 'l10n.hr.kpd'
    _description = 'Defines KPD classification.'
    _order = 'code ASC'
    _inherit = ['mail.thread']

    code = fields.Char(string="Code", required=True, copy=False)
    date_start = fields.Date(string="Start Date", required=True)
    date_end = fields.Date(string="End Date")
    level = fields.Char(string="Level", readonly=True, required=True)
    name = fields.Char(string="Name", required=True, translate=True)
    type = fields.Selection(
        string="Type",
        selection=[
            ('1', 'Section'),
            ('2', 'Division'),
            ('3', 'Group'),
            ('4', 'Class'),
            ('5', 'Category'),
            ('6', 'Subcategory')
        ], compute="_compute_type", store=True)
    parent_id = fields.Many2one(comodel_name='l10n.hr.kpd', string="Parent")

    _sql_constraints = [
        ('code_uniq', 'UNIQUE(code)', 'The KPD code has to be unique!')
    ]

    @api.depends('level')
    def _compute_type(self):
        for kpd in self:
            kpd.type = kpd.level

    @staticmethod
    def _is_code_valid(code, level):
        """
            Check if KPD code is in proper format depending on record type.
        """
        valid_pattern = CODE_PATTERNS.get(level)
        return bool(re.fullmatch(valid_pattern, code))

    @api.constrains('code')
    def _check_subcategory_code(self):
        for kpd in self:
            if not self._is_code_valid(code=kpd.code, level=kpd.level):
                raise UserError(
                    _("The KPD code is not properly formatted!")
                )

    @api.model
    def _l10n_hr_kpd_to_date(self, value):
        if not value:
            return None
        if isinstance(value, str):
            return fields.Date.to_date(value)
        return value

    def _l10n_hr_kpd_reference_date(self):
        self.ensure_one()
        context_date = self._l10n_hr_kpd_to_date(self.env.context.get('l10n_hr_kpd_date'))
        return context_date or fields.Date.context_today(self)

    def _is_valid_on(self, date=None):
        self.ensure_one()
        date = self._l10n_hr_kpd_to_date(date) or fields.Date.context_today(self)
        if self.date_start and date < self.date_start:
            return False
        if self.date_end and date > self.date_end:
            return False
        return True

    @api.model
    def _l10n_hr_kpd_valid_domain(self, date=None):
        date = self._l10n_hr_kpd_to_date(date) or fields.Date.context_today(self)
        return [
            ('type', '=', '6'),
            ('date_start', '<=', date),
            '|', ('date_end', '=', False), ('date_end', '>=', date),
        ]

    def _l10n_hr_kpd_validity_warning(self, date=None):
        self.ensure_one()
        date = self._l10n_hr_kpd_to_date(date) or fields.Date.context_today(self)
        if self.date_start and date < self.date_start:
            return _("KPD %(code)s is not valid yet (valid from %(start)s); invoice date is %(date)s.") % {
                'code': self.code,
                'start': fields.Date.to_string(self.date_start),
                'date': fields.Date.to_string(date),
            }
        if self.date_end and date > self.date_end:
            return _("KPD %(code)s is deprecated (valid until %(end)s); invoice date is %(date)s.") % {
                'code': self.code,
                'end': fields.Date.to_string(self.date_end),
                'date': fields.Date.to_string(date),
            }
        return False

    def _l10n_hr_kpd_display_suffix(self):
        self.ensure_one()
        date = self._l10n_hr_kpd_reference_date()
        if self.date_start and date < self.date_start:
            return _(" (not valid yet - valid from %s)") % fields.Date.to_string(self.date_start)
        if self.date_end and date > self.date_end:
            return _(" (deprecated - valid until %s)") % fields.Date.to_string(self.date_end)
        return ""

    @api.depends('name', 'code', 'date_start', 'date_end')
    @api.depends_context('l10n_hr_kpd_date')
    def _compute_display_name(self):
        for kpd in self:
            kpd.display_name = '%s - %s%s' % (kpd.code, kpd.name, kpd._l10n_hr_kpd_display_suffix())

    @api.model
    def name_search(self, name, args=None, operator="ilike", limit=100):
        args = args or []
        domain = []
        if name:
            domain = ["|", ("code", operator, name), ("name", operator, name)]
            if operator in NEGATIVE_TERM_OPERATORS:
                domain = ["&", "!"] + domain[1:]
        kpds = self.search(domain + args, limit=limit)
        return [(kpd.id, kpd.display_name) for kpd in kpds.sudo()]
