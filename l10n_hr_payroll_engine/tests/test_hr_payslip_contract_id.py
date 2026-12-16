# -*- coding: utf-8 -*-
# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Contract reconciliation and accounting bridge tests on the OCA engine.

Covers create-time ``contract_id`` / ``i3_contract_id`` translation,
write synchronisation (``test_write_sync_i3_to_version``,
``test_nested_line_create_via_write``) and accounting posting
(``test_accounting_move_on_done``).

All fixtures are created in ``setUpClass`` so the suite passes on a bare
Community install with no demo data (OCA categories/rules/structures
live in ``payroll/demo/hr_payroll_demo.xml`` and are NOT loaded when the
parent runs with ``--without-demo``). Nothing here depends on the
Croatian company country: the adapter translation is country-agnostic,
so no company-country pin is needed.
"""

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestContractIdReconciliation(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.date_from = '2026-06-01'
        cls.date_to = '2026-06-30'

        # Working schedule: reuse the company calendar, create if missing.
        calendar = (
            cls.company.resource_calendar_id
            or cls.env['resource.calendar'].search([], limit=1)
        )
        if not calendar:
            calendar = cls.env['resource.calendar'].create({
                'name': 'Spike Calendar 3500',
                'tz': 'UTC',
            })
        cls.calendar = calendar

        # Salary rule category + rule (search-or-create: demo may exist).
        category = cls.env['hr.salary.rule.category'].search(
            [('code', '=', 'I3SPIKE')], limit=1,
        )
        if not category:
            category = cls.env['hr.salary.rule.category'].create({
                'name': 'Spike Category 3500',
                'code': 'I3SPIKE',
            })
        cls.category = category

        rule = cls.env['hr.salary.rule'].search(
            [('code', '=', 'I3SPIKE')], limit=1,
        )
        if not rule:
            rule = cls.env['hr.salary.rule'].create({
                'name': 'Spike Rule 3500',
                'code': 'I3SPIKE',
                'category_id': category.id,
                'sequence': 5,
                'condition_select': 'none',
                'amount_select': 'fix',
                'amount_fix': 100.0,
            })
        cls.rule = rule

        journal = cls.env['account.journal'].search(
            [('type', '=', 'general')], limit=1,
        )
        if not journal:
            journal_vals = {
                'name': 'Spike Payroll Journal 3500',
                'code': 'SPIKEPAY',
                'type': 'general',
                'company_id': cls.company.id,
            }
            if 'is_used_for_payroll' in cls.env['account.journal']._fields:
                journal_vals['is_used_for_payroll'] = True
            journal = cls.env['account.journal'].create(journal_vals)
        elif 'is_used_for_payroll' in journal._fields and not journal.is_used_for_payroll:
            journal.write({'is_used_for_payroll': True})
        cls.journal = journal

        # Debit/credit accounts for the accounting-bridge test, wired
        # onto the test rule when the accounting fields exist (they
        # are defined by this adapter and identically by the domain).
        cls.debit_account = cls._get_or_create_account(
            '350001', 'Spike Debit 3500', 'expense',
        )
        cls.credit_account = cls._get_or_create_account(
            '350002', 'Spike Credit 3500', 'income',
        )
        rule_fields = cls.env['hr.salary.rule']._fields
        rule_account_vals = {}
        if 'account_debit' in rule_fields:
            rule_account_vals['account_debit'] = cls.debit_account.id
        if 'account_credit' in rule_fields:
            rule_account_vals['account_credit'] = cls.credit_account.id
        if rule_account_vals:
            rule.write(rule_account_vals)

        # Payroll structure (search-or-create), linked to the test rule.
        structure = cls.env['hr.payroll.structure'].search(
            [('code', '=', 'I3SPIKE')], limit=1,
        )
        if not structure:
            structure_vals = {
                'name': 'Spike Structure 3500',
                'code': 'I3SPIKE',
                'company_id': cls.company.id,
            }
            if 'rule_ids' in cls.env['hr.payroll.structure']._fields:
                structure_vals['rule_ids'] = [(6, 0, [rule.id])]
            structure = cls.env['hr.payroll.structure'].create(structure_vals)
        cls.structure = structure

        # Employee. Creation auto-creates an hr.version (core hr); reuse
        # it like OCA's own TestPayslipBase does instead of adding a
        # second version for the same period.
        employee = cls.env['hr.employee'].create({
            'name': 'Spike Employee 3500',
            'company_id': cls.company.id,
        })
        cls.employee = employee
        version = employee.version_id or employee.version_ids[:1]
        version_vals = {
            'name': 'Spike Version 3500',
            'date_version': cls.date_from,
            'contract_date_start': cls.date_from,
            'contract_date_end': False,
            'wage': 5000.0,
            'resource_calendar_id': calendar.id,
        }
        if 'struct_id' in cls.env['hr.version']._fields:
            version_vals['struct_id'] = structure.id
        version.write(version_vals)
        cls.version = version

        # Info3 contract for the same employee / period.
        contract_vals = {
            'name': 'Spike Contract 3500',
            'employee_id': employee.id,
            'date_start': cls.date_from,
            'date_end': False,
            'wage': 5000.0,
            'state': 'open',
            'resource_calendar_id': calendar.id,
        }
        contract_fields = cls.env['hr.contract']._fields
        if 'area' in contract_fields and 'hr.contract.area.type' in cls.env:
            area = cls.env['hr.contract.area.type'].search(
                [('code', '=', 'SPIKE')], limit=1,
            ) or cls.env['hr.contract.area.type'].search([], limit=1)
            if not area:
                area = cls.env['hr.contract.area.type'].create({
                    'name': 'Spike Area 3500',
                    'code': 'SPIKE',
                })
            contract_vals['area'] = area.id
            if 'area_type' in contract_fields and 'hr.contract.subarea.type' in cls.env:
                subarea = cls.env['hr.contract.subarea.type'].search(
                    [('area_type_id', '=', area.id)], limit=1,
                ) or cls.env['hr.contract.subarea.type'].search([], limit=1)
                if not subarea:
                    subarea = cls.env['hr.contract.subarea.type'].create({
                        'name': 'Spike Subarea 3500',
                        'area_type_id': area.id,
                    })
                contract_vals['area_type'] = subarea.id
        cls.info3_contract = cls.env['hr.contract'].create(contract_vals)

    @classmethod
    def _get_or_create_account(cls, code, name, account_type):
        account = cls.env['account.account'].search(
            [('code', '=', code)],
            limit=1,
        )
        if not account:
            vals = {
                'code': code,
                'name': name,
            }
            if 'company_id' in cls.env['account.account']._fields:
                vals['company_id'] = cls.company.id
            if 'account_type' in cls.env['account.account']._fields:
                vals['account_type'] = account_type
            account = cls.env['account.account'].create(vals)
        return account

    def _make_payslip(self, extra_vals):
        vals = {
            'employee_id': self.employee.id,
            'date_from': self.date_from,
            'date_to': self.date_to,
            'company_id': self.company.id,
        }
        vals.update(extra_vals)
        return self.env['hr.payslip'].create(vals)

    def test_derive_version_on_line_create(self):
        """i3-only payslip -> OCA contract_id derived; line without
        contract_id inherits the hr.version (OCA line create must not
        raise) and the stored related i3_contract_id follows the slip."""
        # Direct helper proof (hr.contract -> hr.version).
        self.assertEqual(
            self.info3_contract.get_payroll_version(
                self.date_from, self.date_to,
            ),
            self.version,
            "Info3 contract must resolve to the employee hr.version",
        )

        payslip = self._make_payslip({'i3_contract_id': self.info3_contract.id})
        self.assertEqual(payslip.i3_contract_id, self.info3_contract)
        self.assertEqual(
            payslip.contract_id, self.version,
            "Payslip create must derive OCA contract_id from i3_contract_id",
        )

        line = self.env['hr.payslip.line'].create({
            'slip_id': payslip.id,
            'salary_rule_id': self.rule.id,
            'employee_id': self.employee.id,
            'name': 'Spike Line 3500',
            'amount': 100.0,
            'quantity': 1.0,
            'rate': 100.0,
            # deliberately NO 'contract_id': OCA would raise without it
        })
        self.assertEqual(line.contract_id, self.version)
        self.assertEqual(line.i3_contract_id, self.info3_contract)

    def test_derive_version_on_input_and_worked_days_create(self):
        """Same translation for hr.payslip.input / .worked_days, whose
        OCA contract_id is required with no create-time fallback."""
        payslip = self._make_payslip({'i3_contract_id': self.info3_contract.id})

        payslip_input = self.env['hr.payslip.input'].create({
            'payslip_id': payslip.id,
            'name': 'Spike Input 3500',
            'code': 'SPIKEIN',
            'amount': 10.0,
            # deliberately NO 'contract_id'
        })
        self.assertEqual(payslip_input.contract_id, self.version)
        self.assertEqual(payslip_input.i3_contract_id, self.info3_contract)

        worked_days = self.env['hr.payslip.worked_days'].create({
            'payslip_id': payslip.id,
            'name': 'Spike Worked Days 3500',
            'code': 'WORK100',
            'number_of_days': 1.0,
            'number_of_hours': 8.0,
            # deliberately NO 'contract_id'
        })
        self.assertEqual(worked_days.contract_id, self.version)
        self.assertEqual(worked_days.i3_contract_id, self.info3_contract)

    def test_reverse_map_on_payslip_create(self):
        """OCA-only payslip (contract_id -> hr.version) -> i3_contract_id
        reverse-mapped from the overlapping Info3 contract."""
        self.assertEqual(
            self.version.get_info3_contract(self.date_from, self.date_to),
            self.info3_contract,
            "hr.version must reverse-map to the overlapping Info3 contract",
        )

        payslip = self._make_payslip({'contract_id': self.version.id})
        self.assertEqual(payslip.contract_id, self.version)
        self.assertEqual(
            payslip.i3_contract_id, self.info3_contract,
            "Payslip create must reverse-map i3_contract_id from contract_id",
        )

    def test_wrong_model_contract_id_raises_on_payslip_create(self):
        """An Info3 hr.contract record passed as contract_id (an
        hr.version field) must raise UserError instead of silently
        resolving against an unrelated version id. Int ids cannot be
        classified and are intentionally left unguarded."""
        with self.assertRaises(UserError):
            self._make_payslip({'contract_id': self.info3_contract})

    def test_write_sync_i3_to_version(self):
        """Writing i3_contract_id (without contract_id) derives and writes
        the OCA hr.version; a wrong-model contract_id recordset on write
        raises like on create."""
        payslip = self._make_payslip({})
        self.assertFalse(payslip.contract_id)
        self.assertFalse(payslip.i3_contract_id)

        payslip.write({'i3_contract_id': self.info3_contract.id})
        self.assertEqual(payslip.i3_contract_id, self.info3_contract)
        self.assertEqual(
            payslip.contract_id, self.version,
            "Write of i3_contract_id must derive OCA contract_id",
        )

        with self.assertRaises(UserError):
            payslip.write({'contract_id': self.info3_contract})

    def test_nested_line_create_via_write(self):
        """A (0, 0, ...) line created through payslip.write() without
        contract_id gets the derived hr.version (and the stored related
        i3 mirror) from the slip."""
        payslip = self._make_payslip({'i3_contract_id': self.info3_contract.id})
        payslip.write({
            'line_ids': [(0, 0, {
                'salary_rule_id': self.rule.id,
                'employee_id': self.employee.id,
                'name': 'Spike Nested Line 3500',
                'amount': 100.0,
                'quantity': 1.0,
                'rate': 100.0,
                # deliberately NO 'contract_id'
            })],
        })
        line = payslip.line_ids.filtered(
            lambda record: record.salary_rule_id == self.rule,
        )
        self.assertEqual(len(line), 1)
        self.assertEqual(line.contract_id, self.version)
        self.assertEqual(line.i3_contract_id, self.info3_contract)

    def test_accounting_move_on_done(self):
        """action_payslip_done posts a balanced account.move from the rule
        debit/credit accounts (Ent bridge mirror), writes move_id/date and
        lands in state done.

        ``without_compute_sheet`` is OCA's own context flag
        (hr_payslip.py:207-213): OCA's action_payslip_done would
        otherwise delete and recompute the manually created line."""
        payslip = self._make_payslip({
            'i3_contract_id': self.info3_contract.id,
            'journal_id': self.journal.id,
        })
        line_vals = {
            'slip_id': payslip.id,
            'salary_rule_id': self.rule.id,
            'employee_id': self.employee.id,
            'name': 'Spike Accounting Line 3500',
            'amount': 100.0,
            'quantity': 1.0,
            'rate': 100.0,
        }
        if self.rule.category_id:
            line_vals['category_id'] = self.rule.category_id.id
        line = self.env['hr.payslip.line'].create(line_vals)
        self.assertAlmostEqual(line.total, 100.0)

        payslip.with_context(without_compute_sheet=True).action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertTrue(payslip.move_id, "done must post an account.move")
        self.assertEqual(payslip.move_id.state, 'posted')
        self.assertEqual(payslip.move_id.journal_id, self.journal)
        debit_sum = sum(payslip.move_id.line_ids.mapped('debit'))
        credit_sum = sum(payslip.move_id.line_ids.mapped('credit'))
        self.assertAlmostEqual(debit_sum, 100.0)
        self.assertAlmostEqual(debit_sum, credit_sum)
