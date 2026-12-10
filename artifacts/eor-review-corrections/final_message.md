## Authoritative PE Engineering Disposition (Zero-Cost Verified Synthesis)

### Packaged Schedules & Calculation Workbooks
- `disposition_register.csv`: 34 data rows, cols=['PACKAGE', 'COMMENT_ID', 'AUTHOR', 'SIGNIFICANCE', 'VALIDITY', 'VOID_REASON', 'RESPONSE', 'RESOLUTION']
- `sheet_index.csv`: 56 data rows, cols=['PACKAGE', 'INDEX_ORDER', 'SHEET_NUMBER', 'SHEET_NAME', 'CURRENT_REVISION', 'ISSUE_ACTION', 'IN_THIS_ISSUE']
- `revision_log.csv`: 33 data rows, cols=['PACKAGE', 'SHEET_NUMBER', 'MARK', 'DESCRIPTION', 'DATE', 'ROW_POSITION', 'OVERFLOW_OPTION']
- `issue_plan.csv`: 33 data rows, cols=['PACKAGE', 'BUNDLE_ID', 'BUNDLE_FILE', 'SHEET_NUMBER', 'DISCIPLINE_DESIGNATOR', 'PLOT_PDF_MB', 'BUNDLE_SEQ']
- `constraint_register.xlsx`: sheets=['CONSTRAINT REGISTER']

### Authoritative Engineering Report Excerpt (`submission.zip::design_basis.md`)
# Design Basis — Work Order 74213 (Fleet Data Center Increment 2)

```json
{
  "packages": {
    "BP-2": {
      "issue_state": "AMENDMENT",
      "change_number": "0003",
      "overflow_option": 2,
      "revision_layers": [
        "G-ANNO-REVC",
        "G-ANNO-REVS"
      ],
      "n_bundles": 3,
      "production_days": 14,
      "delay_days": 0,
      "backcheck_window_days": 15,
      "ledger": {
        "bundles_usd": 14400.0,
        "sheets_usd": 20221.23,
        "added_sheets_usd": 12800.0,
        "revision_marks_usd": 3840.0,
        "overflow_option_usd": 1760.0,
        "non_concurrence_usd": 2400.0,
        "delay_usd": 0.0,
        "total_usd": 55421.23
      },
      "title_block_defects": [
        {
          "sheet": "E-501",
          "defect": "SEAL_DISCIPLINE_MISMATCH"
        },
        {
          "sheet": "S-301",
          "defect": "CHK_EQUALS_DRW"
        }
      ]
    },
    "BP-3": {
      "issue_state": "PRE_ADVERTISEMENT_REISSUE",
      "change_number": "",
      "overflow_option": "NONE",
      "revision_layers": [],
      "n_bundles": 2,
      "production_days": 12,
      "delay_days": 0,
      "backcheck_window_days": 30,
      "ledger": {
        "bundles_usd": 9600.0,
        "sheets_usd": 21758.27,
        "added_sheets_usd": 12800.0,
        "revision_marks_usd": 0.0,
        "overflow_option_usd": 0.0,
        "non_concurrence_usd": 2400.0,
        "delay_usd": 0.0,
        "total_usd": 46558.27
      },
      "title_block_defects": [
        {
          "sheet": "A-501",
          "defect": "CHK_EQUALS_DES"
        },
        {
          "sheet": "M-101",
          "defect": "SEAL_DISCIPLINE_MISMATCH"
        }
      ]
    }
  },
  "governing_standards": [
    "FC 1-300-09N (17 May 2024, Change 1, 17 April 2025)",
    "A/E/C CAD Standard Release 6.2 (ERDC/ITL SR-24-3)",
    "A/E/C Graphics Standard Release 2.2 (ERDC/ITL SR-23-1)",
    "ER 1165-2-217 (1 May 2021)",
    "ER 415-1-11 (1 Jan 2013)",
    "ERDC/ITL SR-21-6 (limited per CO Memo Paragraph 7)",
    "48 CFR 52.236-25"
  ],
  "rejected_standards": [
    "UFC 1-300-09N (2005 Change 7) - Cancelled; replaced by FC 1-300-09N",
    "A/E/C CAD Standard Release 6.0 (TR