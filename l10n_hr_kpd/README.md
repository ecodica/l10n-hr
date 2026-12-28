KPD Classification
====================
Implemented based on:
    * Klasus - https://web.dzs.hr/App/klasus/

#### How to prepare .xml data for importing in Odoo?
- Prepare the .csv file with name kpd_classification_hr.csv
  (`code`, `name_hr`, `name_en`, `date_start`, `date_end`) or `kpd_classification.csv`
  (`code`, `name`, `date_start`, `date_end`) for English-only data
- The .csv file consumed by convert_kpd.py has to be formatted in the same way as
  kpd_classification_hr.csv is formatted
  (it is important to keep parent-child order of data!)
- `date_start` is required; `date_end` is optional and marks a code that is no longer valid
  (e.g. KPD 2025 codes deleted by NN 119/2026 from 2027-01-01 have `date_end` 2026-12-31)
- Run the convert_kpd.py file and choose the type of the output file (csv, xml or po)
