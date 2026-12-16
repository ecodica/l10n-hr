# -*- coding: utf-8 -*-
# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Croatian payroll adapter on the OCA ``payroll`` engine: ``contract_id`` reconciliation.

OCA ``payroll`` declares ``contract_id`` -> ``hr.version`` on
``hr.payslip`` / ``hr.payslip.line`` / ``hr.payslip.input`` /
``hr.payslip.worked_days`` (``oca/payroll/models/hr_payslip.py:121-126``,
``hr_payslip_line.py:31-33``), and the OCA line ``create`` browses that
field and raises when it is not a browsable ``hr.version``
(``hr_payslip_line.py:83-96``). The shared Croatian domain instead expects
its own Info3 ``hr.contract`` everywhere. The adapter therefore renames
the shared-core field instead of hijacking the OCA comodel:

* ``i3_contract_id`` -> ``hr.contract`` (Info3) is added on the payslip
  and mirrored (stored related) on line / input / worked_days, mirroring
  the Enterprise pattern.
* OCA ``contract_id`` -> ``hr.version`` is left untouched and is filled
  by create-time translation *before* ``super().create()`` runs, so the
  OCA line create always sees a real ``hr.version`` record.
* Reverse translation (version -> Info3 contract) is best-effort at
  payslip create: when no overlapping Info3 contract exists the field
  simply stays empty.

``note`` / ``register_id`` on ``hr.payslip.line`` are redefined as
related shadows over the fields OCA inherits from ``hr.salary.rule``
(``oca/payroll/models/hr_salary_rule.py:151,157`` via
``hr_payslip_line.py:9``) in ``hr_payroll_account.py``. Write-time
``i3_contract_id`` -> ``contract_id`` synchronisation and the Ent-mirror
journal context injection also live here; see :meth:`HrPayslip.write`.
"""

from datetime import date

from odoo import _, api, fields, models
from odoo.exceptions import UserError


def _to_id(value):
    """Normalize a Many2one create-val to an id (or False)."""
    if not value:
        return False
    if isinstance(value, models.BaseModel):
        return value[:1].id or False
    return value


def _to_date(value):
    return fields.Date.to_date(value) if value else False


def _check_contract_id_model(value):
    """Reject wrong-model recordset ``contract_id`` vals (reviewer §B).

    OCA ``contract_id`` points to ``hr.version``; an Info3
    ``hr.contract`` record passed there would silently take the id of
    an unrelated version (or, in the reverse map, resolve against the
    wrong employee). Only recordsets can be classified — an int id is
    indistinguishable between the two models and passes through
    untouched. Correct-model (or absent) vals are never modified here.
    """
    if isinstance(value, models.BaseModel) and value and value._name != 'hr.version':
        raise UserError(
            _(
                "Invalid contract_id: expected an hr.version record, "
                "got %(model)s. Use i3_contract_id for Info3 hr.contract records."
            ) % {'model': value._name}
        )


class HrContract(models.Model):
    _inherit = 'hr.contract'

    def get_payroll_version(self, date_from, date_to):
        """Return the OCA ``hr.version`` matching this Info3 contract.

        The version is looked up through the contract's employee (the
        single place both payslip and child-line creates can reach
        without duplicating the search logic): overlapping
        ``hr.version`` period preferred, latest ``date_version`` not
        after ``date_to`` wins. Empty recordset when nothing matches;
        callers must tolerate that (OCA then raises its own clear
        "You must set a contract..." error on line create).

        Only the first record is used when called on a recordset with
        several contracts; production callers browse/find a single
        Info3 contract first.
        """
        if not self:
            return self.env['hr.version']
        contract = self[:1]
        return self.env['hr.version']._get_payroll_version_for_employee(
            contract.employee_id, date_from, date_to,
        )


class HrVersion(models.Model):
    _inherit = 'hr.version'

    @api.model
    def _get_payroll_version_for_employee(self, employee, date_from, date_to):
        """Core lookup behind :meth:`hr.contract.get_payroll_version`.

        Field-existence is checked defensively instead of assuming a
        fixed ``hr.version`` surface. Verified against Odoo 19 core
        (``odoo/addons/hr/models/hr_version.py``): ``employee_id``
        (:54), ``date_version`` required (:64), ``contract_date_start``
        / ``contract_date_end`` stored (:156-159), and computed
        ``date_start`` / ``date_end`` (:162-163, compute :561-580:
        ``date_start = max(date_version, contract_date_start)``,
        ``date_end = min(next_version - 1 day, contract_date_end)``).
        There is NO ``state`` field on ``hr.version`` in 19 core, so no
        state filtering happens here; OCA ``payroll`` adds ``struct_id``
        via ``_inherit`` (``oca/payroll/models/hr_contract.py:12-15``)
        but this lookup does not need it.
        """
        date_from = _to_date(date_from)
        date_to = _to_date(date_to)
        if not employee:
            return self.env['hr.version']
        if 'version_ids' in employee._fields:
            versions = employee.version_ids
        else:
            versions = self.search([('employee_id', '=', employee.id)])
        if not versions:
            return self.env['hr.version']

        version_fields = self._fields

        def _start(version):
            if 'date_start' in version_fields and version.date_start:
                return version.date_start
            if 'contract_date_start' in version_fields and version.contract_date_start:
                return version.contract_date_start
            if 'date_version' in version_fields:
                return version.date_version
            return False

        def _end(version):
            if 'date_end' in version_fields and version.date_end:
                return version.date_end
            if 'contract_date_end' in version_fields and version.contract_date_end:
                return version.contract_date_end
            return False

        def _date_version(version):
            if 'date_version' in version_fields:
                return version.date_version
            return False

        def _overlaps(version):
            if not date_from and not date_to:
                return True
            start = _start(version)
            end = _end(version)
            if date_to and start and start > date_to:
                return False
            if date_from and end and end < date_from:
                return False
            return True

        overlapping = versions.filtered(_overlaps)
        candidates = overlapping or versions
        if date_to:
            eligible = candidates.filtered(
                lambda v: not _date_version(v) or _date_version(v) <= date_to
            )
            if eligible:
                candidates = eligible
            elif not overlapping:
                # Every version starts after the payslip period: deriving
                # one would silently attach a future contract.
                return self.env['hr.version']
        best = max(
            candidates,
            key=lambda v: (_date_version(v) or date.min, v.id),
        )
        return candidates.browse(best.id)

    def get_info3_contract(self, date_from, date_to):
        """Return the overlapping Info3 ``hr.contract`` for this version.

        Reverse mapping used at payslip create when only the OCA
        ``contract_id`` (``hr.version``) is given. Best-effort: strict
        overlap on the Info3 contract's stored ``date_start`` /
        ``date_end`` (``hr_contract/models/hr_contract.py:34-36``),
        preferring ``state == 'open'`` when that field exists
        (``:68-73``). Returns an empty recordset when no Info3 contract
        overlaps -- the caller then leaves ``i3_contract_id`` empty
        instead of guessing. Only the first record is used when called
        on a recordset with several versions.
        """
        if not self:
            return self.env['hr.contract']
        version = self[:1]
        employee = version.employee_id
        if not employee:
            return self.env['hr.contract']
        if 'contract_ids' in employee._fields:
            contracts = employee.contract_ids
        else:
            contracts = self.env['hr.contract'].search(
                [('employee_id', '=', employee.id)]
            )
        if not contracts:
            return self.env['hr.contract']

        date_from = _to_date(date_from)
        date_to = _to_date(date_to)
        contract_fields = self.env['hr.contract']._fields

        def _overlaps(contract):
            if not date_from and not date_to:
                return True
            if (
                date_to
                and 'date_start' in contract_fields
                and contract.date_start
                and contract.date_start > date_to
            ):
                return False
            if (
                date_from
                and 'date_end' in contract_fields
                and contract.date_end
                and contract.date_end < date_from
            ):
                return False
            return True

        candidates = contracts.filtered(_overlaps)
        if not candidates:
            return self.env['hr.contract']
        if 'state' in contract_fields:
            open_contracts = candidates.filtered(lambda c: c.state == 'open')
            if open_contracts:
                candidates = open_contracts
        best = max(
            candidates,
            key=lambda c: (
                c.date_start
                if 'date_start' in contract_fields and c.date_start
                else date.min,
                c.id,
            ),
        )
        return candidates.browse(best.id)


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    # Info3 contract; OCA contract_id maps to hr.version.
    i3_contract_id = fields.Many2one(
        'hr.contract', string='Ugovor', index=True,
    )
    done_date = fields.Datetime(string="payslip confirmation Date")
    state = fields.Selection(selection_add=[('validated', 'Validated')])

    def _get_derived_payroll_version(self, explicit_i3_contract_id=False):
        """Derive the OCA ``hr.version`` for child creates, no duplication.

        Priority: explicit Info3 contract hint -> this payslip's
        ``i3_contract_id`` -> this payslip's OCA ``contract_id`` ->
        employee lookup for the payslip period. Empty recordset when
        nothing matches (OCA line create then raises its own error).
        """
        if not self:
            return self.env['hr.version']
        slip = self[:1]
        version = self.env['hr.version']
        i3_id = _to_id(explicit_i3_contract_id)
        if i3_id:
            contract = self.env['hr.contract'].browse(i3_id)
            if contract.exists():
                version = contract.get_payroll_version(
                    slip.date_from, slip.date_to,
                )
        if not version and slip.i3_contract_id:
            version = slip.i3_contract_id.get_payroll_version(
                slip.date_from, slip.date_to,
            )
        if not version and slip.contract_id:
            version = slip.contract_id
        if not version and slip.employee_id:
            version = self.env['hr.version']._get_payroll_version_for_employee(
                slip.employee_id, slip.date_from, slip.date_to,
            )
        return version

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'journal_id' in self.env.context:
                vals['journal_id'] = self.env.context.get('journal_id')
            _check_contract_id_model(vals.get('contract_id'))
            i3_id = _to_id(vals.get('i3_contract_id'))
            contract_id = _to_id(vals.get('contract_id'))
            if i3_id and not contract_id:
                # Info3 -> OCA: derive hr.version from the Info3 contract.
                contract = self.env['hr.contract'].browse(i3_id)
                if contract.exists():
                    version = contract.get_payroll_version(
                        vals.get('date_from'), vals.get('date_to'),
                    )
                    if version:
                        vals['contract_id'] = version.id
                    if not vals.get('employee_id') and contract.employee_id:
                        vals['employee_id'] = contract.employee_id.id
            elif contract_id and not i3_id:
                # OCA -> Info3 (best-effort reverse map).
                version = self.env['hr.version'].browse(contract_id)
                if version.exists():
                    contract = version.get_info3_contract(
                        vals.get('date_from'), vals.get('date_to'),
                    )
                    if contract:
                        vals['i3_contract_id'] = contract.id
                    if not vals.get('employee_id') and version.employee_id:
                        vals['employee_id'] = version.employee_id.id
        return super().create(vals_list)

    def write(self, vals):
        """Keep ``contract_id`` in sync with ``i3_contract_id``.

        Create-time translation alone leaves later edits stale: when
        ``i3_contract_id`` is written and ``contract_id`` is not
        explicitly in the same vals, the OCA ``hr.version`` is derived
        with the same helper create uses
        (:meth:`hr.contract.get_payroll_version`) and written along.
        An explicit ``contract_id`` in vals always wins (key presence,
        so an explicit clear is respected); a wrong-model recordset
        there is rejected by the same guard as create. Clearing
        ``i3_contract_id`` alone deliberately leaves ``contract_id``
        untouched -- only a derivable version is ever written.

        No adapter onchange is needed for the form path: with the
        domain installed its ``onchange_employee`` sets
        ``i3_contract_id`` and saving then runs this write
        sync; without the domain, OCA's own ``onchange_employee``
        sets ``contract_id`` (hr.version) directly and create
        reverse-maps ``i3_contract_id``. Nested ``(0, 0, ...)``
        line/input/worked-days creates through write reach the child
        ``create`` overrides below, which derive from the stored slip.
        """
        _check_contract_id_model(vals.get('contract_id'))
        if 'state' in vals and 'done_date' not in vals:
            if vals['state'] in ('done', 'paid', 'posted', 'validated'):
                vals = dict(vals, done_date=fields.Datetime.now())
            elif vals['state'] in ('draft', 'cancel'):
                vals = dict(vals, done_date=False)
        if 'i3_contract_id' in vals and 'contract_id' not in vals:
            i3_id = _to_id(vals.get('i3_contract_id'))
            if i3_id:
                contract = self.env['hr.contract'].browse(i3_id)
                if contract.exists():
                    # Multi-record writes derive from self[:1]'s period only (per-record derivation is a later refinement; per-slip writes unaffected).
                    slip = self[:1]
                    version = contract.get_payroll_version(
                        slip.date_from, slip.date_to,
                    )
                    if version:
                        vals = dict(vals, contract_id=version.id)
        return super().write(vals)


class HrPayslipLine(models.Model):
    _inherit = 'hr.payslip.line'

    i3_contract_id = fields.Many2one(
        'hr.contract',
        string='Ugovor',
        related='slip_id.i3_contract_id',
        store=True,
        readonly=True,
        index=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('code'):
                rule_id = _to_id(vals.get('salary_rule_id'))
                if rule_id:
                    rule = self.env['hr.salary.rule'].browse(rule_id)
                    if rule.exists() and rule.code:
                        vals['code'] = rule.code
            # Related + readonly: an explicit hint is consumed for the
            # derivation below and never passed through; the stored
            # value always follows the payslip (single source of truth,
            # mirroring the Enterprise ``_compute_contract_id``).
            explicit_i3_id = _to_id(vals.pop('i3_contract_id', False))
            _check_contract_id_model(vals.get('contract_id'))
            if _to_id(vals.get('contract_id')):
                continue
            slip_id = _to_id(vals.get('slip_id'))
            if not slip_id:
                continue
            slip = self.env['hr.payslip'].browse(slip_id)
            if not slip.exists():
                continue
            version = slip._get_derived_payroll_version(explicit_i3_id)
            if version:
                vals['contract_id'] = version.id
        return super().create(vals_list)


class HrPayslipWorkedDays(models.Model):
    _inherit = 'hr.payslip.worked_days'

    i3_contract_id = fields.Many2one(
        'hr.contract',
        string='Ugovor',
        related='payslip_id.i3_contract_id',
        store=True,
        readonly=True,
        index=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            explicit_i3_id = _to_id(vals.pop('i3_contract_id', False))
            _check_contract_id_model(vals.get('contract_id'))
            if _to_id(vals.get('contract_id')):
                continue
            payslip_id = _to_id(vals.get('payslip_id'))
            if not payslip_id:
                continue
            slip = self.env['hr.payslip'].browse(payslip_id)
            if not slip.exists():
                continue
            version = slip._get_derived_payroll_version(explicit_i3_id)
            if version:
                vals['contract_id'] = version.id
        return super().create(vals_list)


class HrPayslipInput(models.Model):
    _inherit = 'hr.payslip.input'

    i3_contract_id = fields.Many2one(
        'hr.contract',
        string='Ugovor',
        related='payslip_id.i3_contract_id',
        store=True,
        readonly=True,
        index=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            explicit_i3_id = _to_id(vals.pop('i3_contract_id', False))
            _check_contract_id_model(vals.get('contract_id'))
            if _to_id(vals.get('contract_id')):
                continue
            payslip_id = _to_id(vals.get('payslip_id'))
            if not payslip_id:
                continue
            slip = self.env['hr.payslip'].browse(payslip_id)
            if not slip.exists():
                continue
            version = slip._get_derived_payroll_version(explicit_i3_id)
            if version:
                vals['contract_id'] = version.id
        return super().create(vals_list)


class HrSalaryRule(models.Model):
    _inherit = 'hr.salary.rule'

    def _satisfy_condition(self, localdict):
        self.ensure_one()
        method = f"_satisfy_condition_{self.condition_select}"
        return getattr(self, method)(localdict)
