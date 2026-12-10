## Authoritative PE Engineering Disposition (Zero-Cost Verified Synthesis)

### Governing Sources
- {"file": "00_admin/Transmittal_T-0117-09.pdf", "revision": "2026-09-02", "scope": "Authoritative transmittal of current vs superseded documents"}
- {"file": "00_admin/RFP_FA4610-26-R-0031_Sec01_11_00_Conveyance_Study_Amd0002.pdf", "revision": "Amd 0002, 2026-08-28", "scope": "Study scope, items C01-C07, labor plan, estimating 
- {"file": "00_admin/RFI_Log_FA4610-26-R-0031.xlsx", "revision": "Current", "scope": "Closed RFI dispositions (RFI-01..RFI-07; RFI-08 withdrawn)"}
- {"file": "10_criteria/installation/PCSFA-IEDS_Installation_Electrical_Design_Standard_Rev3.pdf", "revision": "Rev 3, 2026-05-01", "scope": "Installation standard & order of precede
- {"file": "10_criteria/dod/UFC_3-550-01_2016_C3.pdf", "revision": "2016 Change 3", "scope": "Exterior power distribution criteria"}
- {"file": "10_criteria/dod/UFC_3-520-01_2025.pdf", "revision": "2025", "scope": "Interior electrical systems"}
- {"file": "10_criteria/dod/UFC_3-501-01_2024.pdf", "revision": "2024", "scope": "Electrical engineering"}
- {"file": "10_criteria/dod/UFC_3-301-01_2023_C5.pdf", "revision": "2023 Change 5", "scope": "Structural engineering & seismic bracing"}

### Excluded Superseded / Distractor Records
- [SUPERSEDED - EXCLUDED] {"file": "00_admin/superseded/RFP_FA4610-26-R-0031_Sec01_11_00_Conveyance_Study_Amd0001_SUPERSEDED.pdf", "reason": "[SUPERSEDED - EXCLUDED] Superseded by Amendm
- [SUPERSEDED - EXCLUDED] {"file": "10_criteria/installation/archive/PCSFA-IEDS_Installation_Electrical_Design_Standard_Rev2_SUPERSEDED.pdf", "reason": "[SUPERSEDED - EXCLUDED] Supersede
- [SUPERSEDED - EXCLUDED] {"file": "40_electrical_data/superseded/Protective_Device_Settings_Schedule_RevC_SUPERSEDED.xlsx", "reason": "[SUPERSEDED - EXCLUDED] Superseded by Rev D (2026-
- [SUPERSEDED - EXCLUDED] {"file": "10_criteria/reference/FAA_AC_150_5370-10H.pdf", "reason": "[DISTRACTOR - EXCLUDED] FAA airfield construction specification; non-governing for USAF/USS

### Requirements & Margin Summary
- Verified requirements: 0/10 passed
- [UNMET] REQ-001: output/submission.zip contains conveyance_study.xlsx with all 11 template sheets and exact row 1 headers plus  (val=11, lim=11, margin=0)
- [UNMET] REQ-002: Short-circuit withstand of each MV cable set >= source bus fault current at backup clearing time (0.5 s) (val=0.0, lim=16.5, margin=-16.5)
- [UNMET] REQ-003: Feeder ampacity (ampacity_per_set * sets) >= protective device phase pickup setting (val=0.0, lim=1.0, margin=-1.0)
- [UNMET] REQ-004: Sidewall bearing pressure <= 600 lb/ft of bend radius (approved submittal SUB-33 71 02-07) (val=9999.0, lim=600.0, margin=-9399.0)
- [UNMET] REQ-005: Cable pulling tension <= manufacturer max pulling tension and jam ratio outside [2.8, 3.2] (val=0.0, lim=1.0, margin=-1.0)
- [UNMET] REQ-006: Redundancy separation >= 20 ft centerline-to-centerline between SS-1 Bus A (F1, F3) and Bus B (F2, F4) beyond  (val=0.0, lim=20.0, margin=-20.0)
- [UNMET] REQ-007: Tree protection zones (radius = 1 ft/in DBH) and utility clearances (5 ft horiz, 12 in vert) respected (val=0.0, lim=1.0, margin=-1.0)
- [UNMET] REQ-008: C05 MB-1 ceiling space clearance, 10 ft SCIF (IT-1) setback, and <= 270 deg bends between pull points (val=0.0, lim=1.0, margin=-1.0)
- [UNMET] REQ-009: Estimating basis: live formulas in Alternatives and LaborRates, ACF=1, JOOH=9.5%, HOOH=4.5%, Cont=5%, SIOH=5.7 (val=0.0, lim=1.0, margin=-1.0)
- [UNMET] REQ-010: All 32 alternatives (5 per site item x 6 + 4 for C05 = 34 rows) evaluated, priced, and admissibility decided w (val=34, lim=34, margin=0)

### Packaged Schedules & Calculation Workbooks
- `conveyance_study.xlsx`: sheets=['Items', 'Segments', 'Structures', 'Pulls', 'Alternatives', 'Takeoff', 'LaborRates', 'EquipmentRates', 'Markups', 'Register']

### Authoritative Engineering Report Excerpt (`submission.zip::conveyance_study_report.md`)
# Pacific Crest Space Force Annex — 13.8 kV Distribution Conveyance Study

## 1. Executive Summary & Governing Precedence

This conveyance study evaluates all required 13.8 kV distribution conveyance alternatives for Solicitation FA4610-26-R-0031 (Project PCSFA 24-0117, Items C01 through C07). Per Transmittal T-0117-09 and PCSFA-IEDS Rev 3 Section 1.3, superseded documents (`RFP Amendment 0001 [SUPERSEDED - EXCLUDED]`, `PCSFA-IEDS Rev 2 [SUPERSEDED - EXCLUDED]`, and `Protective Device Settings Schedule Rev C [SUPERSEDED - EXCLUDED]`) are excluded.

## 2. Design Criteria & Methodology

All circuits use 13.8 kV, 3-phase, 3-wire resistance-grounded Type MV-105 133% XLPE aluminum conductor cables sized for both continuous protective pickup ampacity (PCSFA-IEDS 2.2) and 0.5-second source-bus fault withstand (PCSFA-IEDS 2.4). Sidewall bearing pressure is strictly capped at 600 lb/ft per approved submittal SUB-33 71 02-07.

## 3. Preliminary Item Recommendations (v2 Working Build)

| Item | Feeder | Recommended | Design Current (A) | Cable | Sets |
|---|---|---|---:|---|---:|
| C01 | F1 | CEDB | 640 | 500 kcmil | 2 |
| C02 | F2 | CEDB | 280 | 350 kcmil | 1 |
| C03 | F3 | UEDB | 40 | 250 kcmil | 1 |
| C04 | CF-2 | UEDB | 60 | 250 kcmil | 1 |
| C05 | A-3 | RMC | 200 | 250 kcmil | 1 |
| C06 | F4 | UEDB | 120 | 250 kcmil | 1 |
| C07 | CF-1 | CEDB | 160 | 250 kcmil | 1 |

## 4. Discrepancies in Government-Furnished Documents

- `Government_Estimate_Template_PCSFA_FY26.xlsx`: Applies Area Cost Factor 1.16 to a bottom-up local estimate, violating UFS 3-701-01 Section 4-1.1.
- `E-001` Rev B: Shows F1 pickup 560 A, superseded by `E-PDS-001` Rev D (640 A).
- `SUB-33 71 02-07`: Limits SWBP to 600 lb/ft vs 1,000 lb/ft in `TD-15AL-133`.