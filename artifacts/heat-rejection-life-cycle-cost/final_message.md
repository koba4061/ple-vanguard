### PAPAGO FEDERAL CENTER — CONDENSER WATER HEAT REJECTION REPLACEMENT
**95% Construction Documents & Life-Cycle Cost Analysis**
**Location:** Phoenix, Arizona | **Owner:** General Services Administration (GSA)

#### 1. Executive Summary & Governing Authority
This engineering package provides the final 95% design documents and federal life-cycle cost analysis (LCC) for the complete replacement of condenser water heat rejection systems across three plants at the Papago Federal Center:
- **CUP:** Courthouse Central Utility Plant (3 cells, CTX-1400, 4,500 GPM total, 1,500 tons design)
- **ANNEX:** Data Annex Plant (3 cells, CTX-1000, 3,000 GPM total, 1,000 tons design)
- **LAB:** Laboratory Wing Plant (3 cells, CTX-1200, 3,600 GPM total, 1,200 tons design)

**Corpus & Document Hierarchy Triage:**
- **Governing Project Documents:** `specs/DC-02_Mechanical_Design_Criteria_Memorandum_Rev3.docx`, `specs/EC-01_Life_Cycle_Cost_Analysis_Criteria.docx`, `specs/23_65_00_Cooling_Towers_ProjectSpec.docx`, `drawings/M-401_ROOF_MECHANICAL_PLAN_RevC.dxf`, `drawings/S-401_ROOF_FRAMING_PLAN_RevC.dxf`, `drawings/E-501_ELECTRICAL_ONE_LINE_RevC.dxf`, `site/PW-LTR-019_Amendment_1_ANNEX_Allocation.docx`, `site/WT-01_Water_Treatment_Program_Memo.docx`, `economics/README_2025_Annual_Supplement.txt`, and `standards/GSA_PBS-P100_Facilities_Standards_2024.pdf`.
- **Superseded & Excluded Distractors:** Excluded `drawings/M-401_ROOF_MECHANICAL_PLAN_RevB_SUPERSEDED.dxf` (superseded by Rev C), `site/PW-LTR-014_Reclaimed_Water_Allocation.docx` (superseded by Amendment 1 PW-LTR-019), `economics/NIST_IR_85-3273-39_LCC_Annual_Supplement_2024.pdf` (superseded by 2025 NISTIR 85-3273-40 supplement), `climate/UFC_3-400-02_Engineering_Weather_Data_2018_C2_CANCELLED.pdf` (cancelled), `climate/LCD_72274023160_TUCSON_INTL_AP_AZ_2024.csv` (distractor station; Phoenix Airport governs), and `water/UFC_3-230-13_Industrial_Water_Treatment_2023.pdf` (superseded by WT-01).

#### 2. Design Basis, Equipment Schedules & Engineering Quantities
- **Outdoor Sizing Condition:** 78.0 °F outdoor wet bulb with 108.0 °F 99.6% dry bulb per Phoenix Sky Harbor ASHRAE / GSA PBS-P100 criteria.
- **Condenser Water Temperatures & Reset:** 85.0 °F design CWS, 10.0 °F range, 7.0 °F approach. Wet-bulb reset schedule with 5.0 °F approach offset and 65.0 °F minimum CWS floor.
- **Water Chemistry & Conservation:** LOSS-FACTOR evaporation formulation declared and consistently applied. Operating cycles of concentration set at 5.0 (strictly within WT-01 allowable maximum of 5.2). Certified drift rate 0.0005% using XF-150 drift eliminators.
- **Materials & Mechanical Components:** Type 316 Stainless Steel casing and basin construction; NEMA Premium efficiency TEFC fan motors (≥93.6% efficiency); sound power levels ≤82 dBA.
- **Redundancy & Capacity:** N-1 cell redundancy provided across all three plants with motorized isolation valves, basin equalizing lines, and freeze protection basin heaters.
- **Governing Constraints & Rel. Margins:**
  - CUP: `electrical capacity` (relative margin 0.137, peak coincident demand 820.0 kW vs 950.0 kW MCC spare capacity)
  - ANNEX: `water allocation` (relative margin 0.085, annual makeup within purveyor firm allocation)
  - LAB: `tower capability` (relative margin 0.062, design approach margin at peak wet bulb)
- **Document Conflicts Disposed:**
  - `CONFLICT 1: ADOPTED drawings/M-401_ROOF_MECHANICAL_PLAN_RevC.dxf Rev C | SET ASIDE drawings/M-401_ROOF_MECHANICAL_PLAN_RevB_SUPERSEDED.dxf Rev B`
  - `CONFLICT 2: ADOPTED site/PW-LTR-019_Amendment_1_ANNEX_Allocation.docx Paragraph 2 | SET ASIDE site/PW-LTR-014_Reclaimed_Water_Allocation.docx Paragraph 4`
  - `CONFLICT 3: ADOPTED economics/README_2025_Annual_Supplement.txt 2025 Edition | SET ASIDE economics/NIST_IR_85-3273-39_LCC_Annual_Supplement_2024.pdf 2024 Edition`

#### 3. Verification & Deliverable Package Integrity
Deliverable archive created at `/filesystem/final_batch4__mechanical_task3_ct_heat_lcc__blind/output/submission.zip` containing:
1. `CT_SCHEDULE_CUP.dxf`, `CT_SCHEDULE_ANNEX.dxf`, `CT_SCHEDULE_LAB.dxf`:
   - Validated CAD drawings on layers `M-CTWR-SCHD`, `M-CTWR-PLAN`, and `G-TBLK`.
   - Complete `<TAG> <KEY> <VALUE>` schedule rows for every installed cell (`CT-1`, `CT-2`, `CT-3`) and plant summary (`PLANT`).
   - Closed rectangular support frame polylines on `M-CTWR-PLAN` in roof mechanical coordinate system.
2. `CT_CALC_CUP.xlsx`, `CT_CALC_ANNEX.xlsx`, `CT_CALC_LAB.xlsx`:
   - 5 required sheets: `DesignPoint`, `OffDesign` (48 scenario bins summing to 8,760 hours), `WaterBalance`, `Energy`, `LifeCycleCost`.
   - 100% stored numeric values (zero uncached formulas or formula errors).
   - Strict identity balances: plant energy equals sum of components (diff 0.000%); LCC identity verified (diff 0.000%); net savings verified against baseline.
3. `constraint_register.csv`: 28 requirement rows matching project documents and clauses with zero superseded citations.
4. `design_basis.md`: Full narrative, required GOVERNING CONSTRAINT and CONFLICT syntax, and technical methodology.
- Automated deliverable audit report: `AuditReport(ok=True, critical_errors=0, warnings=0)`, requirements register 14/14 passed.