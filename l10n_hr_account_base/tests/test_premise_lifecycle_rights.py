"""An Accounting administrator without Settings rights opens and closes business premises and
fiscal devices: their fiscal counters are made and archived for them."""
from odoo.tests import tagged

from odoo import Command

from .common import L10nHrAccountTestCommon


@tagged("post_install", "-at_install")
class TestPremiseLifecycleRights(L10nHrAccountTestCommon):
    """Activate and Close of premises and devices by an Accounting administrator."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.accountant = cls.env["res.users"].create({
            "name": "Accounting administrator",
            "login": "hr_premise_accountant",
            "company_id": cls.hr_company.id,
            "company_ids": [Command.set(cls.hr_company.ids)],
            "group_ids": [Command.set([cls.env.ref("account.group_account_manager").id])],
        })

    def _premise_with_device(self, code, sequence_by):
        """A draft premise numbered per premise (P) or per device (N) with one draft device,
        each with a sale journal of its own, made by the accountant."""
        env = self.env(user=self.accountant)
        premise = env["l10n_hr.business.premise"].create({
            "l10n_hr_name": f"Rights premise {code}",
            "l10n_hr_fiscal_code": code,
            "l10n_hr_invoice_sequence_by": sequence_by,
            "company_id": self.hr_company.id,
        })
        journal = env["account.journal"].create({
            "name": f"Rights journal {code}", "type": "sale", "code": code,
            "l10n_hr_business_premise_id": premise.id,
        })
        device = env["l10n_hr.fiscal.device"].create({
            "l10n_hr_name": f"Rights device {code}",
            "l10n_hr_business_premise_id": premise.id,
            "l10n_hr_fiscal_device_code": 1,
            "l10n_hr_journal_ids": [Command.set(journal.ids)],
        })
        return premise, device

    def test_accountant_activates_and_closes_a_premise_numbered_per_premise(self):
        """The premise's counter is made on Activate and archived on Close."""
        self.assertFalse(self.accountant.has_group("base.group_system"))
        premise, device = self._premise_with_device("RPP1", "P")
        device.button_activate_device()
        premise.button_activate_premise()
        self.assertEqual(premise.l10n_hr_state, "active")
        self.assertEqual(device.l10n_hr_state, "active")
        sequence = premise.l10n_hr_sequence_id
        self.assertTrue(sequence.sudo().active)

        premise.button_close_premise()
        self.assertEqual(premise.l10n_hr_state, "closed")
        self.assertEqual(device.l10n_hr_state, "close")
        self.assertFalse(sequence.sudo().active)

    def test_accountant_activates_and_closes_a_device_numbered_per_device(self):
        """The device's counter is made on its Activate and archived on its Close."""
        premise, device = self._premise_with_device("RPN1", "N")
        device.button_activate_device()
        premise.button_activate_premise()
        sequence = device.l10n_hr_sequence_id
        self.assertTrue(sequence)
        self.assertEqual(device.l10n_hr_state, "active")

        premise.button_close_premise()
        self.assertFalse(sequence.sudo().active)
        self.assertEqual(premise.l10n_hr_state, "closed")
