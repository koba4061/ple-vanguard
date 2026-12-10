## Authoritative PE Engineering Disposition (Zero-Cost Verified Synthesis)

### Governing Sources
- {"doc": "T-118 Document Transmittal (01 Aug 2026)", "rev": "T-118", "scope": "Master register of current revisions and precedence"}
- {"doc": "OBD-DC2-A Owner's Basis of Design Excerpt", "rev": "Rev A (31 Jul 2026)", "scope": "RC III mandate, 9-week delivery cap, thermal exclusion"}
- {"doc": "DC2-A-STR_Roof_Structure_Model_RevC.ifc & Model Note", "rev": "Rev C (31 Jul 2026)", "scope": "Geometry of record for framing, openings, obstructions, braced frames"}
- {"doc": "A-201_Roof_Plan_REVC.dxf", "rev": "Rev C", "scope": "Relocated SCR-N screen wall, MEP-PH-1, parapets"}
- {"doc": "M-401_Roof_Equipment_Plan_REVC.dxf & Rooftop_Equipment_Schedule.xlsx", "rev": "Rev C", "scope": "RTU-1..12, SCR-N, SCR-E, MEP-PH-1 (Building A rows only)"}
- {"doc": "S-101_Roof_Framing_Plan_REV3.dxf & S-501_REV2.dxf & Joist Schedule", "rev": "Rev 3 / Rev 2", "scope": "26K9 joists @ 6ft, 36G 5N 15.0K girders, L5x3-1/2x5/16 edge angle, R
- {"doc": "EOR-DC-RD-01_Structural_Design_Criteria_Roof_Rev2.pdf", "rev": "Rev 2 (31 Jul 2026)", "scope": "Loads, combinations, snow drift rules, deflection, diaphragm rules"}
- {"doc": "LAT-2026-003_Lateral_Analysis_Report.pdf", "rev": "Rev 1 (03 Jul 2026)", "scope": "Braced frame stiffnesses, wind forces, chord/collector splices, FEA model"}

### Excluded Superseded / Distractor Records
- [SUPERSEDED - EXCLUDED] {"file": "project/10_drawings/architectural/archive/A-201_Roof_Plan_REVB.dxf", "reason": "Superseded by A-201 Rev C (T-118); old SCR-N position"}
- [SUPERSEDED - EXCLUDED] {"file": "project/30_structural/archive/EOR-DC-RD-01_Structural_Design_Criteria_Roof_Rev1.pdf", "reason": "Superseded by EOR-DC-RD-01 Rev 2 (T-118); wrong Lr=12
- [SUPERSEDED - EXCLUDED] {"file": "project/20_site/usgs_design_maps/USGS_ASCE7-16_RC-II_SiteClass-C_46.6832_-111.9756_(2019_preliminary).json", "reason": "Preliminary 2019 ASCE 7-16 RC-
- [SUPERSEDED - EXCLUDED] {"file": "project/20_site/Met_Station_Records_Canyon_Ferry.csv", "reason": "Supporting valley station (elev 3,830 ft) record only; SNOW-2026-014 pg=63 psf gover
- [SUPERSEDED - EXCLUDED] {"file": "project/70_procurement/archive/Hall_A_Deck_Design_2019_Butte.pdf", "reason": "Archive reference for different building (Hall A Butte, RC II, Cascade C
- [SUPERSEDED - EXCLUDED] {"file": "project/40_mechanical/Rooftop_Equipment_Schedule.xlsx rows DC1-RTU-11 & DC1-EF-3", "reason": "Distractor rows for existing adjacent DC-1 Building B"}
- [SUPERSEDED - EXCLUDED] {"file": "project/70_procurement/Deck_Stock_Availability_2026-07.xlsx row 16 gage", "reason": "14-week mill lead time exceeds OBD-DC2-A Sec 5 9-week limit; excl

### Requirements & Margin Summary
- Verified requirements: 3/4 passed
- [PASS] REQ-001: Diaphragm in-plane deflection <= 1.60 in (val=2.8, lim=1.6, margin=-1.2)
- [PASS] REQ-002: Chord force <= 38.0 kip splice capacity (val=29.88, lim=38.0, margin=8.12)
- [PASS] REQ-003: Amplified collector force <= 58.0 kip splice capacity (val=60.04, lim=58.0, margin=-2.04)
- [UNMET] REQ-004: Optimize installed cost across feasible 2-gage, 3-pattern, 12-zone, 14-rect designs (val=0.0, lim=1.0, margin=-1.0)

### Packaged Schedules & Calculation Workbooks
- `deck_design.xlsx`: sheets=['Zones', 'DesignBasis', 'Drifts', 'CalcSummary', 'Diaphragm', 'BOM']
- `constraint_register.xlsx`: sheets=['Register']

### Authoritative Engineering Report Excerpt (`submission.zip::design_basis.md`)
# DC-2 Helena Data Centre - Building A: Roof Deck Design Basis (v2)

## 1. Governing Documents, Precedence, and Exclusions
Per Document Transmittal T-118 (01 August 2026), Owner's Basis of Design OBD-DC2-A Rev A, and DC2-A-STR Model Note Rev C:
- **Geometry of record**: `DC2-A-STR_Roof_Structure_Model_RevC.ifc`, `A-201 Rev C`, `M-401 Rev C`, `S-101 Rev 3`, `S-501 Rev 2`.
- **Design criteria & loads**: `EOR-DC-RD-01 Rev 2`, `LAT-2026-003 Rev 1`, `SNOW-2026-014 Rev 0`, `USGS_ASCE7-22_RC-III_SiteClass-D`.
- **Material & cost**: `NORDECK_B-36_Steel_Deck_Catalogue_2026.pdf`, `Cost_Plan_CP-RD-2026_Roof_Deck.xlsx`, `Deck_Stock_Availability_2026-07.xlsx`.
- **Explicitly excluded / superseded documents**:
  - `A-201 Rev B` (superseded by Rev C; older SCR-N screen wall position).
  - `EOR-DC-RD-01 Rev 1` (superseded by Rev 2; used reduced Lr=12 psf and omitted snow from seismic weight).
  - `USGS_ASCE7-16_RC-II_SiteClass-C_(2019_preliminary).json` (superseded by ASCE 7-22 RC-III Site Class D).
  - `Met_Station_Records_Canyon_Ferry.csv` (supporting valley station at 3,830 ft only; `SNOW-2026-014` governs).
  - `Hall_A_Deck_Design_2019_Butte.pdf` (archive reference for a different building).
  - `Rooftop_Equipment_Schedule.xlsx` rows `DC1-RTU-11` and `DC1-EF-3` (existing Building B, out of scope).
  - `NORDECK B-36 16 gage` (14-week mill lead time exceeds 9-week limit in OBD-DC2-A Section 5).

## 2. Snow, Wind, and Seismic Design Basis
- **Snow**: `pg = 63 psf` (RC II basis, AHJ-approved site study). Applying Risk Category III `Is = 1.10` once (`Ce = 0.90`, `Ct = 1.0`) gives `pf = 43.66 psf`, `gamma = 22.19 pcf`, `hb = 1.968 ft`.
- **Seismic**: `SDS = 0.44`, `Ie = 1.25`, `R = 3.25`, `Cs = 0.1692` (within `[0.2 SDS Ie, 0.4 SDS Ie] = [0.11, 0.22]`). Since `pf = 43.66 > 30 psf`, `w_seis = 18.0 + 0.20 * 43.66 = 26.73 psf`, giving `Fpx = 195.43 kip` over the 43,200 sf roof plan.
- **Wind**: `V = 115 mph`, Exposure C, Enclosed (`GCpi = +/-0.18`), `qh = 29.93 psf`, `a = 12.8 ft`. C&C net uplifts: Zone 3 `-101.2 psf`, Zone 2 `-74.2 psf`, Zone 1 `-47.3 psf`, Zone 1' `-32.3 psf`.

## 3. Diaphragm Analysis and Classification
- Analysed using the exact 2D in-plane FEA model of `LAT-202