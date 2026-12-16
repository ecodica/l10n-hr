OCA payroll engine adapter
==========================

This module is the OCA variant of the same-name engine module
``l10n_hr_payroll_engine``. The shared Croatian domain module
``l10n_hr_hr_payroll`` depends on it; which physical module provides the
name ``l10n_hr_payroll_engine`` is decided by addons-path precedence:
putting the ``l10n-hr`` repository before ``eco-l10n-hr`` on the path
selects this OCA variant (Community profile, no Enterprise modules),
while the reverse order selects the Enterprise variant in
``eco-l10n-hr``. Exactly one variant is installed per database; each
excludes the other engine (this module excludes ``hr_payroll``).

Dependencies: the slim engine-neutral ``l10n_hr_payroll_base``, the OCA
``payroll`` engine, and ``account_fiscal_year``. This module is a leaf
adapter: it does not depend on the domain modules (the domain depends
on it, so the engine loads first on both profiles).

Current state
-------------

* Installs cleanly on a bare Community profile (no Enterprise).
* The domain stack (``l10n_hr_hr_payroll`` + migration) loads on top of
  it in a full-stack install.
* Verified on the Community profile (``--without-demo=all``): the
  Croatian domain suite passes (306 tests, 0 failed / 0 errors), the
  migration suite passes (27/27) and this module's tests pass (7/7).
  Suite-covered generation paths (runs, wizards, JOPPD/reporting
  fixtures) are exercised by those tests; paths only reachable with real
  data are not.
* The tests in ``tests/test_hr_payslip_contract_id.py`` (4 contract
  reconciliation tests + 3 accounting tests) are self-contained: all
  fixtures are created in ``setUpClass`` with guards for fields/models
  that only exist when ``l10n_hr_hr`` is also in the graph, so they pass
  with and without demo data and with and without the HR master modules.
* Accounting bridge (``models/hr_payroll_account.py``, Ent-mirror):
  ``hr.payslip`` journal/move fields, ``details_by_salary_rule_category``
  and balanced-move posting in ``action_payslip_done``; ``note`` /
  ``register_id`` related shadows on ``hr.payslip.line``; ``write``
  synchronisation of ``i3_contract_id`` -> ``contract_id`` (nested
  ``(0, 0, ...)`` child creates through write derive likewise).
  ``state_display`` is deliberately not defined: nothing on the OCA
  profile references it (OCA ``hr.payslip`` has only ``state``).

Not yet production-complete
---------------------------

* Run generation paths beyond create-time translation and beyond those
  exercised by the domain test suite (the run
  ``draft_payslip_run``/``close_payslip_run`` actions are the domain's
  overrides on top of OCA's native ones; suite-covered generation
  passes, real-data-only paths await the parallel run).
* Ent-bound form records (payslip/run/salary-rule views) have no OCA
  adaptations yet; domain follow-up records inherit this variant's
  primary-view aliases, but the Ent-specific arch adaptations are not
  ported and production form use beyond test coverage is still owed.
* Remaining acceptance: clean import from the golden Pivac database and
  the parallel-run zero-diff sign-off (real-data comparison against the
  Ent profile) are still outstanding. The Community suites passing does
  not substitute for either gate.

Design B: ``contract_id`` reconciliation
----------------------------------------

OCA declares ``contract_id`` -> ``hr.version`` on payslip, line, input
and worked-days records, and its line ``create`` requires a browsable
``hr.version`` there. The Info3 domain expects its own ``hr.contract``.
Instead of hijacking the OCA comodel (design A, rejected by the scout
catalogue: ~20 (b)/(c) touchpoints and the JOPPD SQL join would corrupt
silently), this adapter:

* adds ``i3_contract_id`` -> ``hr.contract`` on ``hr.payslip`` and a
  stored related mirror on ``hr.payslip.line`` (via ``slip_id``),
  ``hr.payslip.input`` and ``hr.payslip.worked_days`` (via
  ``payslip_id``), mirroring the proven Enterprise pattern;
* leaves OCA ``contract_id`` -> ``hr.version`` untouched and fills it
  by create-time translation before ``super().create()`` runs:
  ``hr.contract.get_payroll_version(date_from, date_to)`` derives the
  version through the contract employee (overlapping version
  preferred, latest ``date_version`` not after ``date_to``; all access
  is field-existence defensive -- 19 core ``hr.version`` has
  ``date_version``/``contract_date_start``/``contract_date_end`` plus
  computed ``date_start``/``date_end``, and no ``state``);
* reverse-maps at payslip create (``hr.version.get_info3_contract``):
  overlapping Info3 contract, preferring ``state == 'open'``,
  best-effort -- no match simply leaves ``i3_contract_id`` empty;
* rejects wrong-model ``contract_id`` recordset vals at payslip/line/
  input/worked-days create with a clear ``UserError`` (int ids cannot
  be classified and pass through untouched).

Security wiring: this variant's ``security/hr_payroll_security.xml``
wires the OCA groups ``payroll.group_payroll_user`` /
``payroll.group_payroll_manager`` to imply the engine-neutral
``hr_contract.group_payroll_*`` groups the shared domain references.
OCA's own access rows govern the payslip models on this profile.
