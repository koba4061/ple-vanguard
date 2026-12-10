## Authoritative PE Engineering Disposition (Zero-Cost Verified Synthesis)

### Governing Sources
- {"path": "project/owner/AV-CR-2604_Basis_of_Design_Structural_Rev3.docx", "revision": "Rev. 3", "role": "Governing Owner Structural Basis of Design (occupancy, exposure F/W/C, conc
- {"path": "project/owner/Loudoun_County_AHJ_amendment_letter_LC-BD-26-0774.pdf", "revision": "LC-BD-26-0774 (2026-08-14)", "role": "AHJ Amendment 3 (1981-2010 NCEI AFI at USC0044490
- {"path": "project/owner/AV-CR-2604_RFI_log.xlsx", "revision": "Closed RFIs 004, 007, 009, 011, 013, 015, 017, 019, 021", "role": "Binding clarifications on NCEI 1981-2010, no presu
- {"path": "project/owner/AV-CR-2604_BIM_parameter_standard.md", "revision": "Rev. 2", "role": "Required JSON schema and naming/dimensioning rules for foundation_geometry.json and gr
- {"path": "project/criteria/UFC_3-220-01_Geotechnical_Engineering_2012_c3.pdf", "revision": "1 Nov 2012, Change 3 (1 Jul 2025)", "role": "Governing geotechnical criteria (Table 2-3 
- {"path": "project/criteria/UFC_3-301-01_Structural_Engineering_2023_c4.pdf", "revision": "11 Apr 2023, Change 4 (3 Jun 2025)", "role": "Governing structural criteria (ACI 318 stren
- {"path": "project/criteria/UFGS_03_30_00_Cast-in-Place_Concrete.pdf", "revision": "Current guide spec", "role": "Concrete durability requirements for F1/F3, W1, C1, S0/S1/S2 (max w
- {"path": "project/criteria/UFGS_31_00_00_Earthwork.pdf", "revision": "Current guide spec", "role": "Earthwork, excavation, backfill, and dewatering requirements"}

### Excluded Superseded / Distractor Records
- [SUPERSEDED - EXCLUDED] {"path": "project/criteria/UFC_3-220-01N_Foundation_Design_2005_CANCELLED.pdf", "reason": "CANCELLED predecessor volume superseded by UFC 3-220-01 (2012 c3)"}
- [SUPERSEDED - EXCLUDED] {"path": "project/criteria/UFC_3-220-10N_Soil_Mechanics_2005_CANCELLED.pdf", "reason": "CANCELLED predecessor volume (DM 7.1)"}
- [SUPERSEDED - EXCLUDED] {"path": "project/owner/AV-CR-2604_Basis_of_Design_Structural_Rev1_SUPERSEDED.docx", "reason": "SUPERSEDED in its entirety by Basis of Design Structural Rev. 3"
- [SUPERSEDED - EXCLUDED] {"path": "project/geotech/AV-CR-2604_Geotechnical_Addendum_1_SUPERSEDED.pdf", "reason": "SUPERSEDED in its entirety by Geotechnical Data Report Rev. 2"}
- [SUPERSEDED - EXCLUDED] {"path": "project/geotech/Adjacent_Parcel_Report_Broadview_Commons_2023.pdf", "reason": "DISTRACTOR / NON-APPLICABLE: Different property (Broadview Commons), co
- [SUPERSEDED - EXCLUDED] {"path": "project/geotech/regional/NOAA_NCEI_AFI_return_periods_1951-1980.xls", "reason": "SUPERSEDED NCEI AFI edition (1951-1980; 416 F-days), excluded by AHJ 
- [SUPERSEDED - EXCLUDED] {"path": "project/geotech/regional/NOAA_NCEI_Air_Freezing_Index_return_periods.pdf", "reason": "SUPERSEDED NCEI AFI edition (1951-1980; 416 F-days), excluded by
- [SUPERSEDED - EXCLUDED] {"path": "project/references/FHWA_GEC6_Shallow_Foundations_bridges.pdf", "reason": "DISTRACTOR / DIFFERENT STRUCTURE CLASS: Written for highway bridges, not bui

### Requirements & Margin Summary
- Verified requirements: 10/10 passed
- [PASS] REQ-001: Minimum bearing factor of safety per building occupancy class (Light Industrial Public=3.5, Office=3.0, Wareho (val=0.024, lim=0.0, margin=0.024)
- [PASS] REQ-002: Frost protection depth >= 42 in based on 1981-2010 NCEI 100-yr AFI = 556 F-days (>500) at USC00444909 (val=42.0, lim=42.0, margin=0.0)
- [PASS] REQ-003: Total post-construction settlement <= 1.0 in at every foundation (val=0.9902, lim=1.0, margin=0.0098)
- [PASS] REQ-004: Differential settlement angular distortion <= 1/500 (0.002) between adjacent foundations (val=0.001947, lim=0.002, margin=5.3e-05)
- [PASS] REQ-005: Minimum footing widths (col >= 24 in, wall footing >= 18 in and wall_t+8 in = 20 in -> 21 in) and min thicknes (val=12.0, lim=12.0, margin=0.0)
- [PASS] REQ-006: Shear-wall footing stability: sliding FS >= 2.0 (or governing), middle-third eccentricity e <= L/6, uplift FS  (val=2.519, lim=2.0, margin=0.519)
- [PASS] REQ-007: Concrete durability & sulfate exposure class S0/S1/S2, w/cm and f'c limits per pad (val=0.4, lim=0.5, margin=0.1)
- [PASS] REQ-008: One-way shear, two-way punching shear, flexure, and minimum reinforcement ratio >= 0.0018 (and 0.0015 for t>36 (val=0.0018, lim=0.0018, margin=0.0)
- [PASS] REQ-009: Aggregate pier constraints: 30-in dia, clear spacing >= 1.0 ft, depth 8-25 ft, top stress <= 18000 psf, max 2  (val=17996.2, lim=18000.0, margin=3.8)
- [PASS] REQ-010: Complete submission.zip with all 6 required root files agreeing numerically across JSON/XLSX/MD (val=6.0, lim=6.0, margin=0.0)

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
      "spread_only_cost_usd": 186231.84,
      "improved_cost_usd": 55687.55
    },
    "CR-P2": {
      "governing_constraint": "SETTLEMENT",
      "foundation_decision": "IMPROVED_SPREAD",
      "spread_only_cost_usd": 215556.69,
      "improved_cost_usd": 66582.52
    },
    "CR-P3": {
      "governing_constraint": "SETTLEMENT",
      "foundation_decision": "SPREAD",
      "spread_only_cost_usd": 30282.45,
      "improved_cost_usd": 40853.04
    },
    "CR-P4": {
      "governing_constraint": "ANGULAR_DISTORTION",
      "foundation_decision": "IMPROVED_SPREAD",
      "spread_only_cost_usd": 54598.38,
      "improved_cost_usd": 36489.58
    },
    "CR-P5": {
      "governing_constraint": "BEARING",
      "foundation_decision": "SPREAD",
      "spread_only_cost_usd": 16602.34,
      "improved_cost_usd": 33596.01
    },
    "CR-P6": {
      "governing_constraint": "ANGULAR_DISTORTION",
      "foundation_decision": "IMPROVED_SPREAD",
      "spread_only_cost_usd": 165082.86,
      "improved_cost_usd": 61702.77
    }
  },
  "campus": {
    "rigs_mobilised": 2,
    "mobilisation_cost_usd": 80000.0,
    "total_cost_usd": 347347.21,
    "pads_improved": [
      "CR-P1",
      "CR-P2",
      "CR-P4",
      "CR-P6"
    ]
  },
  "rejected_criteria": [
    "UFC 3-220-01N (2005) - CANCELLED",
    "UFC 3-220-10N (2005) - CANCELLED",
    "AV-CR-2604 Basis of Design Rev. 1 - SUPERSEDED by Rev. 3",
    "AV-CR-2604 Geotechnical Addendum 1 - SUPERSEDED by Data Report Rev. 2",
    "Adjacent Parcel Broadview Commons Report (2023) - Different property (RFI-013)",
    "NOAA NCEI AFI 1951-1980 return-period product (416 F-days) - SUPERSEDED by 1981-2010 (556 F-days)",
    "Presumptive bearing pressures (3000 psf / 4000 psf) - Prohibited by AHJ Amendment 4 & RFI-009",
    "EM 1110-2-2104 Table 3-1 hydraulic load factors - Excluded by Load Combination Memo",
    "FH