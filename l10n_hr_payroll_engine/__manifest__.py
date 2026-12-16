{
    'name': 'Payroll Localization - OCA Adapter',
    'version': '19.0.1.0.0',
    'category': 'Human Resources',
    'sequence': 39,
    'summary': 'Croatian payroll interface on the OCA payroll engine',
    'description': """
OCA payroll engine adapter
==========================

Croatian payroll on the OCA ``payroll`` engine (Community).

This is the OCA variant of the same-name engine module
``l10n_hr_payroll_engine``. The shared domain ``l10n_hr_hr_payroll``
depends on it; addons-path precedence selects this l10n-hr copy on the
Community profile (the eco-l10n-hr copy is the Enterprise variant).
This module is a leaf adapter depending only on the slim base and the OCA
engine, and loads before the domain. Version lineage starts at
19.0.1.0.0 in this repository.
The adapter keeps both contracts: ``i3_contract_id`` (--> ``hr.contract``)
carries the Info3 contract, and create-time translation derives the OCA
``contract_id`` (--> ``hr.version``) from it (and back, best-effort).

Exactly one payroll adapter may be installed per database; this module
excludes the Enterprise engine module ``hr_payroll``.
    """,
    'author': 'Info3 d.o.o.',
    'license': 'LGPL-3',
    'depends': [
        'l10n_hr_payroll_base',
        'payroll',
        'account_fiscal_year',
    ],
    'excludes': [
        'hr_payroll',
    ],
    'data': [
        'security/hr_payroll_security.xml',
        'security/ir.model.access.csv',
        'views/res_config_settings_views.xml',
        'views/hr_payslip_views.xml',
        'views/hr_salary_rule_views.xml',
        'wizard/date_range_generator.xml',
        'views/date_range.xml',
    ],
    'demo': [],
}
