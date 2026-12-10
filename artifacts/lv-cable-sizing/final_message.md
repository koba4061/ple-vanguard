## Authoritative Engineering Disposition — Project P-4210 Low-Voltage Wire Schedule (Building 4210, NSA Whitmore Ridge)

### 1. Governing Criteria, Precedence & Excluded Documents
- **Codes of Record (Sheet G-001, fixed 14 July 2025; NSA-WR EDS-26 Rev 4 §1.1)**:
  - **Adopted by**: `UFC 1-200-01` (1 Sep 2022, Change 4 of 17 Dec 2024).
  - **IBC Edition**: `2024` (`International Building Code`, adopted/modified by UFC 1-200-01).
  - **NFPA 70 Edition**: `2023` (`National Electrical Code`, directed via `UFC 1-200-01` to `UFC 3-501-01` of 27 Nov 2024).
  - **Supporting Criteria**: `UFC 3-520-01` (16 Jan 2025), `NSA-WR EDS-26 Rev 4` (12 Jun 2026), Specs `26 05 19`, `26 05 33`, `26 24 16`, `GEO-4210-T`, `M-501-C`, `WRPU-2026-0412`, `NOAA USW00003145`, and `Cascadia Wire Engineering Data Sec 4 (2026-1)`.
  - **Precedence**: Most restrictive requirement governs; where EDS-26 Rev 4 is silent, UFC governs.
- **Excluded / Superseded Records**:
  - `project/drawings/E-601_one_line_REV_A_SUPERSEDED.pdf` `[SUPERSEDED - EXCLUDED]` (superseded by E-601 Rev C IFC, 12 Jun 2026).
  - `project/owner/NSA-WR_EDS-26_electrical_design_standard_rev2_SUPERSEDED.pdf` `[SUPERSEDED - EXCLUDED]` (superseded in entirety by EDS-26 Rev 4, 12 Jun 2026).
  - `project/vendor/Meridian_Cable_building_wire_datasheet.pdf` `[NOT BASIS OF DESIGN - EXCLUDED]` (Spec 26 05 19 §1.3 designates Cascadia Wire Sec 4).
  - `project/drawings/E-401_fire_alarm_riser.dxf` `[OUT OF SCOPE - EXCLUDED]` (power-limited fire alarm).
  - `GEO-4210-T` §2.1 native soil `0.95 K·m/W` and §2.4 Apr–Jun logs `[REJECTED - EXCLUDED]` (full-depth thermal backfill `0.60 K·m/W` governs; earth ambient derived from NOAA annual mean + 3 K).

### 2. Verified Environmental, Ampacity & Voltage-Drop Parameters
- **Outdoor Design Dry-Bulb**: `42 °C` (`107.6 °F`) — `ceil(106.8 °F = 41.56 °C)` max `DLY-TMAX-NORMAL` at `USW00003145` (EDS-26 §5.4).
- **Roof Cable Tray Ambient**: `46 °C` (`114.8 °F`) = `42 °C + 4 K` with `S = 1030 W/m²`, `alpha_s = 0.6`, `h = 14.0 W/(m²·K)` (EDS-26 §5.4, M-501-C).
- **Earth Ambient**: `27.45 °C` (`81.4 °F`) = `24.45 °C` annual mean `DLY-TAVG-NORMAL` + `3 K` (EDS-26 §5.3.2).
- **Thermal Resistivities**: Backfill `rho_e = 0.60 K·m/W`, encasement `rho_c = 0.55 K·m/W`, load factor `1.0` (GEO-4210-T §2.2–2.3, UFC 3-501-01 §3-2.3.3).
- **Interior Ambients (M-501-C)**: `45 °C` for Mech Rm 121 / Fire Pump Rm 105 (`F-01, F-03, B-11..B-15`); `40 °C` for ceiling cavity and Bldg 4212 shop (`B-01..B-10, B-16..B-18, F-02, F-06, F-07, F-09, F-11`).
- **Voltage Drop Rules**: Starting point = `T-1 secondary lugs` (`480 V`, fixed taps, WRPU-2026-0412 & UFC 3-501-01 §3-2.7.4.2). No reset at `K-13` or `DP-3` integral transformer (`UFC 3-501-01 §3-2.7.4.5.3`). Feeder chains `<= 3.0%`; branch/motor/AC/VFD/EL `<= 3.0%` individual and `<= 5.0%` cumulative; `F-03` fire pump `<= 5.0%` at `96 A` FLC and `<= 15.0%` at `543 A` LRA (`EDS-26 §4.6.3`, NFPA 70 Art 695).

### 3. Global MILP Optimum & Key Selections (`G = 1`)
- **Service Entrance (`SE-1`)**: `5` parallel sets of `600 kcmil` Cu XHHW-2 (`4/0` Cu EGC/set) in `DB-1` ducts `D1;D3;D4;D8;D9`, sized for `2000 A` MSB-1 main bus (`412.79 A/set * 5 = 2063.95 A >= 2000 A`), VD at `1600 A` OCPD (`1.1142%`).
- **Site Duct-Bank Feeders**:
  - `F-10` (`DB-1` ducts `D5;D10`): `2` sets `350 kcmil` Cu (`1` EGC), `312.89 A/set`, `cum_vd = 2.6229%`. Max DB-1 mutual heating rise `dT_m = 27.37 K`.
  - `F-05` (`DB-2` ducts `E1;E2;E3`): `3` sets `600 kcmil` Al (`250 kcmil` Cu EGC per 250.122(B)), `336.0 A/set`, `cum_vd = 2.6519%` (required so terminal-limited `#6 AWG` `B-17` stays at `4.9988% <= 5.0%`).
- **Roof Cable Tray `CT-R1`**: `F-04` (`2x 4/0 Al`), `F-12` (`2x 4/0 Al`), `F-08` (`1x 4/0 Al`), `F-13` (`1x 4/0 Al`), `N_tray = 18`, `sum_OD = 10.404 in <= 16.20 in` (90% of 18 in).
- **Standardisation**: `5` distinct phase sizes `> #1 AWG` (`4/0`, `300 kcmil`, `350 kcmil`, `500 kcmil`, `600 kcmil`), satisfying EDS-26 §3.4.2 (`<= 5`).
- **Maximum Cumulative VD**: Feeder chain `2.8793%` (`F-07` at LP-1 `<= 3.0%`); end-load `4.9988%` (`B-17` `<= 5.0%`); `F-03` fire pump `1.4094%` running / `2.785%` LRA (`3.095%` even with SE-1 at `2047 A`).
- **Installed Cost Ledger**: Total conductor + EGC footage = `38,092 ft` (`>= 38,000 ft`, qualifying for 6% campus break `-$6,036.08`), Material = `$99,284.80`, Labor = `$52,789.64`, **Total Installed Cost = `$152,074.44`**.

### 4. Verified Deliverables
- `/filesystem/electrical__lv_cable_sizing__blind/output/submission.zip` (`29,955 bytes`), verified by `run_deliverable_audit` (`critical_errors=0, warnings=0`), containing at top level:
  1. `wire_schedule.csv` (all 32 circuits, exact 27-column schema)
  2. `E-621_wire_schedule.dxf` (`$INSUNITS=2`, `$MEASUREMENT=0`, title block + abbreviations + 32 schedule rows as `TEXT` entities)
  3. `calc_book.xlsx` (stored values on `front_sheet`, `duct_assignment`, `cost_ledger`)
  4. `design_basis.md` (fenced JSON block + engineering narrative)
  5. `constraint_register.xlsx` (42 atomic requirement rows)
- No World MCP actions applicable in this container.