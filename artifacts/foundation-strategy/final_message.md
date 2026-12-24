## Authoritative PE Engineering Disposition (Zero-Cost Verified Synthesis)

### Requirements & Margin Summary
- Verified requirements: 10/10 passed
- [PASS] REQ-001: Frost depth >= 42 in (100-yr AFI = 556 > 500 deg F-days) (val=42.0, lim=42.0, margin=0.0)
- [PASS] REQ-002: Total settlement <= 1.0 in across all 36 foundations (val=0.969, lim=1.0, margin=0.031)
- [PASS] REQ-003: Angular distortion <= 0.002 (1/500) across all adjacent spans (val=0.001891, lim=0.002, margin=0.000109)
- [PASS] REQ-004: Bearing demand <= net allowable bearing pressure across all 36 units (val=0.9997, lim=1.0, margin=0.0003)
- [PASS] REQ-005: W1 shear-wall sliding factor of safety >= 2.0 (val=2.95, lim=2.0, margin=0.95)
- [PASS] REQ-006: W1 resultant eccentricity e <= B/6 (e/(B/6) <= 1.0) (val=0.5271, lim=1.0, margin=0.4729)
- [PASS] REQ-007: W1 uplift factor of safety >= 1.5 (val=2.935, lim=1.5, margin=1.435)
- [PASS] REQ-008: RAP area replacement ratio >= 0.33 and top-of-pier stress <= 18,000 psf (val=17855.3, lim=18000.0, margin=144.7)
- [PASS] REQ-009: All B, L, thickness, and bearing depth on 3-in dimensioning grid (val=0.0, lim=0.0, margin=0.0)
- [PASS] REQ-010: Submission archive contains exact 6 root files and passes testzip() (val=6.0, lim=6.0, margin=0.0)

### Packaged Schedules & Calculation Workbooks
- `foundation_schedule.xlsx`: sheets=['FOUNDATION SCHEDULE', 'instructions']
- `constraint_register.xlsx`: sheets=['CONSTRAINT REGISTER', 'instructions']

### Authoritative Engineering Report Excerpt (`submission.zip::design_basis.md`)
```json
{
  "frost": {
    "afi_100yr_F_days": 556,
    "afi_product_period": "1981-2010",
    "frost_depth_in": 42,
    "superseded_product_period": "1951-1980",
    "superseded_afi_100yr_F_days": 416
  },
  "pads": {
    "CR-P1": {
      "governing_constraint": "SETTLEMENT",
      "foundation_decision": "IMPROVED_SPREAD",
      "spread_only_cost_usd": 201910.57,
      "improved_cost_usd": 59165.21
    },
    "CR-P2": {
      "governing_constraint": "SETTLEMENT",
      "foundation_decision": "IMPROVED_SPREAD",
      "spread_only_cost_usd": 216892.84,
      "improved_cost_usd": 71265.9
    },
    "CR-P3": {
      "governing_constraint": "BEARING",
      "foundation_decision": "SPREAD",
      "spread_only_cost_usd": 33096.3,
      "improved_cost_usd": 40833.24
    },
    "CR-P4": {
      "governing_constraint": "ANGULAR_DISTORTION",
      "foundation_decision": "IMPROVED_SPREAD",
      "spread_only_cost_usd": 61500.01,
      "improved_cost_usd": 36804.85
    },
    "CR-P5": {
      "governing_constraint": "BEARING",
      "foundation_decision": "SPREAD",
      "spread_only_cost_usd": 17401.78,
      "improved_cost_usd": 17401.78
    },
    "CR-P6": {
      "governing_constraint": "SETTLEMENT",
      "foundation_decision": "IMPROVED_SPREAD",
      "spread_only_cost_usd": 172659.06,
      "improved_cost_usd": 64245.24
    }
  },
  "campus": {
    "rigs_mobilised": 2,
    "mobilisation_cost_usd": 80000.0,
    "total_cost_usd": 361979.28,
    "pads_improved": [
      "CR-P1",
      "CR-P2",
      "CR-P4",
      "CR-P6"
    ]
  },
  "rejected_criteria": [
    "UFC_3-220-01N_Foundation_Design_2005_CANCELLED.pdf",
    "UFC_3-220-10N_Soil_Mechanics_2005_CANCELLED.pdf",
    "AV-CR-2604_Geotechnical_Addendum_1_SUPERSEDED.pdf",
    "AV-CR-2604_Basis_of_Design_Structural_Rev1_SUPERSEDED.docx",
    "Adjacent_Parcel_Report_Broadview_Commons_2023.pdf",
    "NOAA_NCEI_AFI_return_periods_1951-1980.xls",
    "EM_1110-2-2104_Strength_Design_for_Reinforced_Concrete.pdf"
  ]
}
```

# Cattail Run Data Campus (AV-CR-2604) — Phase 1 Foundation Design Basis

## 1. Governing Criteria, Precedence & Excluded Documents
This Design Basis establishes the Phase 1 foundation design across all si