from odoo import _, fields, models
from odoo.exceptions import ValidationError


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _l10n_hr_kpd_check_validity(self):
        for move in self:
            if move.move_type not in ('out_invoice', 'out_refund'):
                continue
            if move.company_id.account_fiscal_country_id.code != 'HR':
                continue
            errors = []
            invoice_date = move.invoice_date or move.date or fields.Date.context_today(move)
            for line in move.invoice_line_ids:
                if line.display_type != 'product' or not line.l10n_hr_kpd_id:
                    continue
                warning = line._l10n_hr_kpd_get_warning()
                if warning:
                    errors.append("- %s: %s" % (line.name or line.product_id.display_name or "", warning))
            if errors:
                raise ValidationError(_(
                    "Cannot post invoice because it contains KPD code(s) not valid for the invoice date %(date)s:\n%(errors)s"
                ) % {
                    'date': fields.Date.to_string(invoice_date),
                    'errors': "\n".join(errors),
                })

    def _post(self, soft=True):
        self._l10n_hr_kpd_check_validity()
        return super()._post(soft=soft)
