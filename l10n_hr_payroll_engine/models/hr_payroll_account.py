# -*- coding: utf-8 -*-
# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Payroll accounting bridge on the OCA payroll engine.

Mirror of the Enterprise adapter's ``hr_payroll_account.py``
(eco-l10n-hr ``l10n_hr_payroll_engine/models/hr_payroll_account.py``)
adapted to the OCA ``payroll`` engine and to Odoo 19 core accounting
APIs:

* ``hr.payslip`` journal/move handling plus ``action_payslip_done`` /
  ``action_payslip_cancel`` posting an ``account.move`` built from
  ``details_by_salary_rule_category`` (rule debit/credit accounts,
  analytic distribution, tax line). Order mirrors Ent: ``super()``
  first -- on OCA that is ``compute_sheet()`` unless context
  ``without_compute_sheet`` (or the ``prevent_compute_on_confirm``
  parameter) applies, then it writes state ``done``
  (oca/payroll/models/hr_payslip.py:207-213) -- then the move, guarded
  so a slip that already has ``move_id`` is never posted twice.
* Odoo 19 renames honoured instead of copying dead Ent APIs verbatim:
  ``account.move.post()`` -> ``action_post()``
  (odoo/addons/account/models/account_move.py:6243);
  ``account.move.line.analytic_account_id`` no longer exists, the 19
  field is the ``analytic_distribution`` Json
  (account_move_line.py:439), so a rule analytic account is emitted as
  a 100% distribution entry (legacy key only if a future/older field
  set provides it); ``account.account.internal_type`` is gone, its 19
  successor is ``account_type`` ('receivable'/'payable' ->
  'asset_receivable'/'liability_payable', account_account.py:44), with
  a defensive ``internal_type`` check first; the journal adjustment
  accounts ``default_credit_account_id`` / ``default_debit_account_id``
  do not exist in 19 (account_journal.py:126 has only
  ``default_account_id``), so the imbalance fallback uses the legacy
  field when present and ``default_account_id`` otherwise.
* ``note`` / ``register_id`` shadows on ``hr.payslip.line`` mirror Ent
  (stored related ``register_id``, related ``note``). ``note`` is a
  ``fields.Text`` here because OCA ``hr.salary.rule.note`` is Text
  (oca hr_salary_rule.py:157) where Ent core uses Html; the type
  follows the target field on this profile. On OCA both names already
  exist on the line as fields inherited from ``hr.salary.rule``
  (hr_payslip_line.py:9 inherits the rule); redefining them related
  over the inherited fields is the same field merge the shared domain
  already performs for ``category_id`` / ``amount_percentage`` on this
  profile (l10n_hr_hr_payroll/models/hr_payslip.py:4253-4254), which
  installs cleanly in the full Community stack. Intent (per the Ent
  precedent being mirrored): the line exposes the rule description /
  contribution register it was computed with, through the rule link,
  instead of OCA's inherited copies.
* Salary-rule accounting fields are the Ent adapter definitions
  verbatim. The domain defines them identically
  (l10n_hr_hr_payroll/models/hr_salary_rule.py:143-149) and the two
  layers merge -- the Ent adapter does exactly the same
  (hr_payroll_account.py:159-165). Defining them here as well keeps
  ``action_payslip_done`` working on a bare adapter install
  (engine-only profile, no domain), where the fields would otherwise
  not exist at all.
* ``state_display`` is deliberately NOT defined. Grep evidence
  (2026-12-10): zero references in the OCA ``payroll`` module, in the
  shared domain module and in this adapter's views; OCA ``hr.payslip``
  has only ``state`` (oca hr_payslip.py:67-84). The Ent
  ``selection_add`` exists only because Ent core carries the computed
  ``state_display`` field; there is no load/runtime reference to it on
  the Community profile.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrPayslipLine(models.Model):
    _inherit = 'hr.payslip.line'

    # Ent mirror: description/register follow the salary rule (see the
    # module docstring for the OCA inheritance merge this relies on).
    note = fields.Text(
        string='Opis',
        related='salary_rule_id.note',
        readonly=True,
    )
    register_id = fields.Many2one(
        'hr.contribution.register',
        string='Registar doprinosa',
        related='salary_rule_id.register_id',
        store=True,
        readonly=True,
    )

    @staticmethod
    def _account_is_partner_account(account):
        """True for receivable/payable accounts (partner required).

        Ent logic used ``account.internal_type in ('receivable',
        'payable')``; that field is removed in 19 core, where
        ``account_type`` carries 'asset_receivable' /
        'liability_payable' for the same accounts.
        """
        if not account:
            return False
        if 'internal_type' in account._fields:
            return account.internal_type in ('receivable', 'payable')
        if 'account_type' in account._fields:
            return account.account_type in (
                'asset_receivable', 'liability_payable',
            )
        return False

    def _get_partner_id(self, credit_account):
        """
        Get partner_id of slip line to use in account_move_line
        """
        # use partner of salary rule or fallback on employee's address
        register_partner_id = self.salary_rule_id.register_id.partner_id
        partner_id = register_partner_id.id or self.slip_id.employee_id.address_home_id.id
        account = (
            self.salary_rule_id.account_credit
            if credit_account
            else self.salary_rule_id.account_debit
        )
        if register_partner_id or self._account_is_partner_account(account):
            return partner_id
        return False


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    date = fields.Date('Datum računa', readonly=True,
        help="Ostavite prazno za koirištenje perioda prema datumu platne liste.")
    # zadani dnevnik je u default_get, ne na polju: ent hr_payroll_account
    # (s accountantom) ovo polje pretvara u related na struct_id.journal_id,
    # a default na related polju baca upozorenje "Redundant default" kod
    # svakog učitavanja registra. The context-journal injection into
    # create() lives in HrPayslip.create (models/hr_payslip.py),
    # the single create override of this adapter.
    journal_id = fields.Many2one('account.journal', 'Dnevnik plaća', required=True)
    move_id = fields.Many2one('account.move', 'Temeljnica', readonly=True, copy=False)
    details_by_salary_rule_category = fields.One2many(
        'hr.payslip.line',
        compute='_compute_details_by_salary_rule_category',
        string='Detalji po kategorijama izračuna',
    )

    def _compute_details_by_salary_rule_category(self):
        for payslip in self:
            payslip.details_by_salary_rule_category = payslip.line_ids.filtered(lambda line: line.category_id)

    @api.model
    def default_get(self, fields):
        res = super().default_get(fields)
        if 'journal_id' in fields and 'journal_id' not in res:
            res['journal_id'] = self.env['account.journal'].search([('type', '=', 'general')], limit=1).id
        return res

    def action_payslip_cancel(self):
        moves = self.mapped('move_id')
        moves.filtered(lambda x: x.state == 'posted').button_cancel()
        moves.unlink()
        return super().action_payslip_cancel()

    def _journal_adjustment_account_id(self, journal, credit):
        """Journal account for the imbalance adjustment line.

        Ent read ``default_credit_account_id`` /
        ``default_debit_account_id``; neither field exists on
        ``account.journal`` in 19 (only ``default_account_id``), so
        fall back to it when the legacy field is absent.
        """
        legacy = 'default_credit_account_id' if credit else 'default_debit_account_id'
        if legacy in journal._fields:
            return journal[legacy].id
        if 'default_account_id' in journal._fields:
            return journal.default_account_id.id
        return False

    def action_payslip_done(self):
        res = super().action_payslip_done()

        move_line_fields = self.env['account.move.line']._fields
        for slip in self.filtered(lambda s: not s.move_id):
            line_ids = []
            debit_sum = 0.0
            credit_sum = 0.0
            date = slip.date or slip.date_to
            currency = slip.company_id.currency_id

            name = _('Payslip of %s') % (slip.employee_id.name)
            move_dict = {
                'narration': name,
                'ref': slip.number,
                'journal_id': slip.journal_id.id,
                'date': date,
            }
            for line in slip.details_by_salary_rule_category:
                amount = currency.round(slip.credit_note and -line.total or line.total)
                if currency.is_zero(amount):
                    continue
                debit_account_id = line.salary_rule_id.account_debit.id
                credit_account_id = line.salary_rule_id.account_credit.id

                analytic_account_id = line.salary_rule_id.analytic_account_id.id
                analytic_vals = {}
                if analytic_account_id:
                    if 'analytic_distribution' in move_line_fields:
                        analytic_vals['analytic_distribution'] = {
                            str(analytic_account_id): 100.0,
                        }
                    elif 'analytic_account_id' in move_line_fields:
                        analytic_vals['analytic_account_id'] = analytic_account_id

                if debit_account_id:
                    debit_line_vals = {
                        'name': line.name,
                        'partner_id': line._get_partner_id(credit_account=False),
                        'account_id': debit_account_id,
                        'journal_id': slip.journal_id.id,
                        'date': date,
                        'debit': amount > 0.0 and amount or 0.0,
                        'credit': amount < 0.0 and -amount or 0.0,
                        'tax_line_id': line.salary_rule_id.account_tax_id.id,
                    }
                    debit_line_vals.update(analytic_vals)
                    debit_line = (0, 0, debit_line_vals)
                    line_ids.append(debit_line)
                    debit_sum += debit_line[2]['debit'] - debit_line[2]['credit']

                if credit_account_id:
                    credit_line_vals = {
                        'name': line.name,
                        'partner_id': line._get_partner_id(credit_account=True),
                        'account_id': credit_account_id,
                        'journal_id': slip.journal_id.id,
                        'date': date,
                        'debit': amount < 0.0 and -amount or 0.0,
                        'credit': amount > 0.0 and amount or 0.0,
                        'tax_line_id': line.salary_rule_id.account_tax_id.id,
                    }
                    credit_line_vals.update(analytic_vals)
                    credit_line = (0, 0, credit_line_vals)
                    line_ids.append(credit_line)
                    credit_sum += credit_line[2]['credit'] - credit_line[2]['debit']

            if currency.compare_amounts(credit_sum, debit_sum) == -1:
                acc_id = self._journal_adjustment_account_id(slip.journal_id, credit=True)
                if not acc_id:
                    raise UserError('Dnevnik troškova "%s" nema ispravno definiran potražni konto!' % (slip.journal_id.name))
                adjust_credit = (0, 0, {
                    'name': _('Adjustment Entry'),
                    'partner_id': False,
                    'account_id': acc_id,
                    'journal_id': slip.journal_id.id,
                    'date': date,
                    'debit': 0.0,
                    'credit': currency.round(debit_sum - credit_sum),
                })
                line_ids.append(adjust_credit)

            elif currency.compare_amounts(debit_sum, credit_sum) == -1:
                acc_id = self._journal_adjustment_account_id(slip.journal_id, credit=False)
                if not acc_id:
                    raise UserError('Dnevnik troškova "%s" nema ispravno definiran dugovni konto!' % (slip.journal_id.name))
                adjust_debit = (0, 0, {
                    'name': _('Adjustment Entry'),
                    'partner_id': False,
                    'account_id': acc_id,
                    'journal_id': slip.journal_id.id,
                    'date': date,
                    'debit': currency.round(credit_sum - debit_sum),
                    'credit': 0.0,
                })
                line_ids.append(adjust_debit)
            move_dict['line_ids'] = line_ids
            move = self.env['account.move'].create(move_dict)
            # Post before writing move_id so a failed post leaves no stale link.
            if hasattr(move, 'action_post'):
                move.action_post()
            else:
                move.post()
            slip.write({'move_id': move.id, 'date': date})
        return res


class HrSalaryRule(models.Model):
    _inherit = 'hr.salary.rule'

    # Verbatim Ent adapter definitions (see module docstring: the
    # domain defines these identically and the layers merge; defining
    # them here keeps a bare adapter install functional).
    analytic_account_id = fields.Many2one('account.analytic.account', 'Konto analitike')
    account_tax_id = fields.Many2one('account.tax', 'Porez')
    account_debit = fields.Many2one('account.account', 'Debitni račun', domain=[('deprecated', '=', False)])
    account_credit = fields.Many2one('account.account', 'Kreditni račun', domain=[('deprecated', '=', False)])
    brutto_rule = fields.Many2one('hr.salary.rule', 'Oporeziva verzija pravila',
        help="Pravilo na koje se prebacuje dio neoporezive naknade koji prelazi zakonski maksimum. "
             "Ako nije postavljeno, prekoračenje se samo prijavljuje korisniku.")


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    # Ent mirror: the domain declaration is optional with a
    # payroll-journal default (l10n_hr_hr_payroll/models/hr_payslip_run.py:105);
    # this required=True redefinition merges over it at full load, same
    # as on the Enterprise profile. draft_payslip_run/close_payslip_run
    # need no adapter code: OCA defines them natively and the domain
    # overrides both with its richer versions. The run state field,
    # unlike those actions, does need the adapter wiring below.
    journal_id = fields.Many2one('account.journal', 'Dnevnik plaća', readonly=False,
        required=True, default=lambda self: self.env['account.journal'].search([('type', '=', 'general')], limit=1))

    # Ent mirror (eco-l10n-hr hr_payslip.py:274): wire state through
    # '_selection_state'. Without this the domain's bare
    # ``Selection(tracking=True)`` keeps OCA payroll's inline
    # [draft, close] selection and writes of 'paid'/'posted' fail.
    # The shared domain loads after this adapter and its full Info3
    # _selection_state wins at runtime; the two-state fallback below
    # only serves a bare adapter install without the domain.
    state = fields.Selection(selection='_selection_state', string='Status', index=True,
        readonly=True, copy=False, default='draft')

    @api.model
    def _selection_state(self):
        return [('draft', 'Nacrt'), ('close', 'Potvrđeno')]
