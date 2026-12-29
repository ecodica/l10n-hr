from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


class TestKpdValidity(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Kpd = cls.env['l10n.hr.kpd']
        cls.kpd_old = Kpd.create({
            'code': '99.99.02',
            'name': 'Old test KPD',
            'level': '6',
            'date_start': date(2025, 1, 1),
            'date_end': date(2026, 12, 31),
        })
        cls.kpd_future = Kpd.create({
            'code': '99.99.01',
            'name': 'Future test KPD',
            'level': '6',
            'date_start': date(2027, 1, 1),
            'date_end': date(2027, 12, 31),
        })
        cls.kpd_open = Kpd.create({
            'code': '99.99.03',
            'name': 'Open-ended test KPD',
            'level': '6',
            'date_start': date(2025, 1, 1),
        })

    def test_is_valid_on_boundaries(self):
        self.assertTrue(self.kpd_old._is_valid_on(date(2025, 1, 1)))
        self.assertTrue(self.kpd_old._is_valid_on(date(2026, 12, 31)))
        self.assertFalse(self.kpd_old._is_valid_on(date(2024, 12, 31)))
        self.assertFalse(self.kpd_old._is_valid_on(date(2027, 1, 1)))
        self.assertTrue(self.kpd_future._is_valid_on(date(2027, 1, 1)))
        self.assertFalse(self.kpd_future._is_valid_on(date(2026, 12, 31)))
        self.assertTrue(self.kpd_open._is_valid_on(date(2099, 1, 1)))
        self.assertFalse(self.kpd_open._is_valid_on(date(2024, 12, 31)))
        # String dates are accepted
        self.assertTrue(self.kpd_old._is_valid_on('2026-06-15'))

    def test_valid_domain(self):
        Kpd = self.env['l10n.hr.kpd']
        found = Kpd.search(Kpd._l10n_hr_kpd_valid_domain(date(2026, 6, 15)))
        self.assertIn(self.kpd_old, found)
        self.assertIn(self.kpd_open, found)
        self.assertNotIn(self.kpd_future, found)
        found_future = Kpd.search(Kpd._l10n_hr_kpd_valid_domain(date(2027, 6, 15)))
        self.assertIn(self.kpd_future, found_future)
        self.assertNotIn(self.kpd_old, found_future)

    def test_validity_warning(self):
        self.assertFalse(self.kpd_old._l10n_hr_kpd_validity_warning(date(2026, 6, 15)))
        future_warning = self.kpd_future._l10n_hr_kpd_validity_warning(date(2026, 6, 15))
        self.assertIn('not valid yet', future_warning)
        self.assertIn('2027-01-01', future_warning)
        old_warning = self.kpd_old._l10n_hr_kpd_validity_warning(date(2027, 6, 15))
        self.assertIn('deprecated', old_warning)
        self.assertIn('2026-12-31', old_warning)

    def test_display_name_suffix(self):
        future_display = self.kpd_future.with_context(
            l10n_hr_kpd_date=date(2026, 6, 15)
        ).display_name
        self.assertEqual(
            future_display,
            '99.99.01 - Future test KPD (not valid yet - valid from 2027-01-01)',
        )
        old_display = self.kpd_old.with_context(
            l10n_hr_kpd_date=date(2027, 6, 15)
        ).display_name
        self.assertEqual(
            old_display,
            '99.99.02 - Old test KPD (deprecated - valid until 2026-12-31)',
        )
        valid_display = self.kpd_old.with_context(
            l10n_hr_kpd_date=date(2026, 6, 15)
        ).display_name
        self.assertEqual(valid_display, '99.99.02 - Old test KPD')

    def test_posting_guard(self):
        company_hr = self.env['res.company'].create({
            'name': 'KPD HR Test Company',
            'country_id': self.env.ref('base.hr').id,
        })
        product = self.env['product.product'].create({
            'name': 'KPD Test Product',
        })
        product.with_company(company_hr).l10n_hr_property_kpd_id = self.kpd_old
        move = self.env['account.move'].with_company(company_hr).new({
            'move_type': 'out_invoice',
            'company_id': company_hr.id,
            'invoice_date': date(2027, 6, 15),
            'invoice_line_ids': [(0, 0, {
                'name': 'Test line',
                'display_type': 'product',
                'product_id': product.id,
                'quantity': 1,
                'price_unit': 10.0,
            })],
        })
        self.assertEqual(move.invoice_line_ids.l10n_hr_kpd_id, self.kpd_old)
        self.assertFalse(move.invoice_line_ids.l10n_hr_kpd_is_valid_on_invoice)
        self.assertTrue(move.invoice_line_ids.l10n_hr_kpd_warning)
        with self.assertRaises(ValidationError) as error:
            move._l10n_hr_kpd_check_validity()
        self.assertIn('99.99.02', str(error.exception))

        valid_move = self.env['account.move'].with_company(company_hr).new({
            'move_type': 'out_invoice',
            'company_id': company_hr.id,
            'invoice_date': date(2026, 6, 15),
            'invoice_line_ids': [(0, 0, {
                'name': 'Test line',
                'display_type': 'product',
                'product_id': product.id,
                'quantity': 1,
                'price_unit': 10.0,
            })],
        })
        self.assertEqual(valid_move.invoice_line_ids.l10n_hr_kpd_reference_date, date(2026, 6, 15))
        self.assertTrue(valid_move.invoice_line_ids.l10n_hr_kpd_is_valid_on_invoice)
        self.assertFalse(valid_move.invoice_line_ids.l10n_hr_kpd_warning)
        # Must not raise now
        valid_move._l10n_hr_kpd_check_validity()
