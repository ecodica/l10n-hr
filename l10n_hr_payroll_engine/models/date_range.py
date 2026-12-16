# -*- coding: utf-8 -*-
from odoo import models, fields


class DateRange(models.Model):
    _inherit = "date.range"

    fiscal_year = fields.Many2one(
        'account.fiscal.year',
        string="Fiscal year",
        domain="[('company_id', '=', company_id)]"
    )


class DateRangeGenerator(models.TransientModel):
    _inherit = 'date.range.generator'

    fiscal_year = fields.Many2one(
        'account.fiscal.year',
        string="Fiscal Year",
        required=True,
        domain="[('company_id', '=', company_id)]"
    )
