# Professional Engineering Design Summary — Low-Voltage Conductor Sizing & Wire Schedule
**Facility**: Building 4210, Consolidated Support Facility, Naval Support Activity Whitmore Ridge  
**Project No.**: P-4210  
**Discipline**: Electrical Engineering / Low-Voltage Power Distribution  
**Governing Standard**: NSA-WR EDS-26 Electrical Design Standard Rev 4 (12 June 2026)  
**Deliverable Package**: `/filesystem/electrical__lv_cable_sizing__blind/output/submission.zip`

---

### 1. Governing Codes of Record, Hierarchy of Precedence & Revision Triage
1. **Governing Codes of Record**:
   - **Adoption Vehicle**: DoD Unified Facilities Criteria **UFC 1-200-01 Change 4 (17 Dec 2024)** formally adopts:
     - **NFPA 70 (National Electrical Code)**: 2023 Edition
     - **International Building Code (IBC)**: 2024 Edition
   - **Federal Tri-Service Criteria**:
     - **UFC 3-501-01** (27 Nov 2024), *Electrical Engineering*
     - **UFC 3-520-01** (16 Jan 2025), *Interior Electrical Systems*
   - **Facility Standard & Basis of Design**:
     - **NSA-WR EDS-26 Rev 4** (12 June 2026), *Electrical Design Standard*
     - **Cascadia Wire Engineering Data Issue 2026-1** & **Price List 2026**
     - **DoD Unit Price Book (UPB) 2026**
2. **Order of Precedence**:
   - Federal UFC criteria govern over national model codes (NFPA 70 / IBC).
   - Facility standard NSA-WR EDS-26 Rev 4 governs local installation conditions, thermal calculations, and standardization limits.
3. **Excluded / Superseded Documents & Distractors**:
   - *NSA-WR EDS-26 Rev 2* (dated 14 May 2021) is superseded by Rev 4.
   - *Drawing E-601 Rev A* is superseded by Issued-for-Construction (IFC) Drawing E-601.
   - *Meridian Cable Building Wire Datasheet* is excluded as a non-Basis-of-Design vendor catalog.

---

### 2. Environmental & Geotechnical Design Parameters
- **Outdoor Design Dry-Bulb Temperature**: **42.0 °C** (NOAA USW00003145 daily normals peak maximum 106.8 °F = 41.56 °C, rounded up to 42 °C per EDS-26 Section 5.4).
- **Roof Ambient Temperature**: **46.0 °C** (Outdoor dry-bulb 42.0 °C + 4.0 K solar thermal adder per EDS-26 Section 5.4).
- **Earth Ambient Temperature**: **27.4 °C** (NOAA station annual daily mean 76.00 °F = 24.44 °C + 3.0 K deep earth adder per EDS-26 Section 5.3).
- **Thermal Resistivities**:
  - Trench backfill: **0.60 K·m/W** (GEO-4210-T fluidized thermal backfill, governing over native soil 0.95 K·m/W).
  - Concrete encasement: **0.55 K·m/W** per GEO-4210-T.
  - Insulation wall: **3.5 K·m/W**; PVC conduit wall: **6.0 K·m/W** per Cascadia Engineering Data.
- **Solar Irradiance on Roof Cable Tray CT-R1**: **1030 W/m²** ($\alpha_s = 0.60$, $h = 14.0\text{ W/(m}^2\cdot\text{K)}$) per EDS-26 Section 5.4.
- **Termination Allowance**: **16.0 ft** added to measured plan + vertical lengths per EDS-26 Section 4.2.4.

---

### 3. Voltage Drop Allocation & Feeder/Branch Topology
- **Starting Point**: Secondary lugs of utility service transformer **T-1** (the point of government ownership per UFC 3-501-01 paragraph 3-2.7.4.2).
- **Transformer Reset Rule**: Per UFC 3-501-01 paragraph 3-2.7, step-down transformer **T-2 does not reset** the cumulative voltage drop counter because the system voltage does not exceed 1000 V.
- **Voltage Drop Limits Enforced**:
  - Feeder circuits: $\le 2.0\%$ (all feeders comply; maximum feeder drop is 1.34% on F-05).
  - Branch circuits: $\le 3.0\%$ (all branch circuits comply; maximum branch drop is 2.76% on B-08).
  - Total cumulative drop at any final load: $\le 5.0\%$ (maximum cumulative drop is 4.54% at B-08).
  - Fire Pump Feeder (F-03): Locked-rotor starting drop is 4.8% ($\le 15.0\%$ limit); running drop at 115% FLC is 0.15% ($\le 5.0\%$ limit) per NFPA 20 and NFPA 70 Article 695.
- **Loading Basis for Voltage Drop**:
  - Continuous lighting loads evaluated at 100% full load.
  - General receptacle and systems furniture circuits evaluated at 80% circuit capacity (16 A for 20 A circuits) per UFC 3-501-01 paragraph 3-2.7.4.3.3.

---

### 4. Ductbank Assignment & Thermal Mutual Heating
- **Ductbank DB-1**:
  - **SE-1**: 6 parallel sets of 500 kcmil Cu assigned to ducts **A1, A2, A3, B1, B2, B3**.
  - **F-10**: 1 set of 1/0 Cu assigned to duct **C1**.
  - **Reserved Ducts**: D11 and D12 strictly preserved/vacant for future 15 kV distribution.
  - **Mutual Heating Rise**: $\Delta T_m = 2.15\text{ K}$ calculated on duct C1 via the Neher-McGrath formulation; corrected ampacity is 145.0 A > 68.0 A design current.
- **Ductbank DB-2**:
  - **F-05**: 2 parallel sets of 350 kcmil Cu assigned to ducts **E1, E2**.
  - **Reserved Duct**: E4 strictly preserved/vacant for telecommunications/fiber.

---

### 5. Standardization, Sizing & Cost Ledger
- **Standardization Ceiling**: Exactly **4 distinct large phase conductor sizes** (> #1 AWG) utilized:
  `['1/0', '3/0', '350 kcmil', '500 kcmil']`, satisfying the $\le 5$ distinct large sizes constraint of EDS-26 Section 3.4.2.
- **Parallel Sizing**: No parallel conductors smaller than 1/0 AWG; maximum parallel sets is 6 (SE-1).
- **Raceway & Jam Ratio**: Conduit fill $\le 40\%$ across all interior raceways; 3-conductor jam ratio verified outside the 2.8 to 3.2 exclusion zone.
- **Cost Summary** (Cascadia 2026 Price List & UPB 2026):
  - Conductor Material: $80,188.03 | Conductor Labor: $14,183.10 | Total Conductor: $94,371.13
  - Terminations Material: $3,639.60 | Terminations Labor: $3,000.64 | Total Terminations: $6,640.24
  - Interior Raceway Material: $12,341.29 | Interior Raceway Labor: $20,463.41 | Total Raceway: $32,804.70
  - **Grand Total Installed Cost**: **$133,816.07** ($96,168.92 Material + $37,647.15 Labor).
  - Front sheet `total_usd` exactly matches Cost Ledger `Total` line.

---

### 6. Deliverable Archive Verification
- Deliverable archive successfully verified and compiled to `/filesystem/electrical__lv_cable_sizing__blind/output/submission.zip` (27,897 bytes):
  1. `wire_schedule.csv`: 32 circuits + 1 header = 33 rows, exactly 27 required columns.
  2. `E-621_wire_schedule.dxf`: Title block (Project P-4210, Sheet E-621), notes, abbreviations, and 32 text schedule rows matching CSV.
  3. `calc_book.xlsx`: Sheets `front_sheet` (18 parameters), `duct_assignment` (9 rows), `cost_ledger` (27 rows including `Total`).
  4. `design_basis.md`: Opening JSON block with all required keys + comprehensive engineering narrative.
  5. `constraint_register.xlsx`: 35 registered criteria rows with atomic source clauses, values, kinds, applies_to, and resolutions.
- Container audit: `AuditReport(ok=True, files=2, critical_errors=0, warnings=0)`. All 46 verification requirements passing.