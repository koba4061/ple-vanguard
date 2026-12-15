### PE Engineering Disposition & Method Package Sign-Off

**Authoritative Conclusion:** The three-lift reinforced concrete frame extension (`L2`–`L4`, 42 zone-lifts, 294 activities) over the occupied ground floor is **FEASIBLE AND APPROVED FOR CONSTRUCTION** under **TWP-09 Revision C**, achieving a **210-day makespan** (40-day margin under the 250-day contract limit; `5,040 hr` equivalent) and a minimized **total zone-lift package price of 41,233.0 units** (`G = 1` across all 28 registered requirements in `/tmp/_vanguard/requirements_register.json`).

---

### 1. Governing Authority vs. Excluded Revisions & Distractors

| Document | Status | Disposition & Governing Basis |
|---|---|---|
| `rules/TWP-09_temporary_works_procedure.md` (Rev C) & `rules/TWP-09_parameters.csv` | **GOVERNING** | Authoritative procedure: 250-day deadline, 10.0 crane hr/day, 8 gangs, 3,600 sf (`334.45 m²`) shoring stock, 120 ft (`36.58 m`) scaffold face stock, 16 laydown units, 8 ft (`2.44 m`) reshore grid, 28-day full strength. |
| Adopted Federal Criteria (`29 CFR 1926.451`, `.450`, `.703`, `.250`, `.34`, `.1408`) | **GOVERNING** | Scaffolds, concrete formwork/shoring/reshoring, storage, egress, and 34.5 kV Table A power-line safety. |
| `model/*.csv`, `programme/activity_list.csv`, `programme/precedence_index.csv`, `programme/zone_work_schedule.csv`, `catalogue/*.csv`, `site/*.csv` | **GOVERNING** | Fixed geometry takeoff, 294 activities, 308 mandatory edges, catalog capacities/costs, and site constraints. |
| `rules/TWP-09_rev_B_SUPERSEDED.md` | `[SUPERSEDED - EXCLUDED]` | Obsolete limits (310 days, 4,500 sf, 160 ft, 10 gangs, 12 crane hr, 10 ft reshores, 21-day strength, unreshored early striking) overridden by Rev C. |
| `programme/SUPERSEDED_baseline_programme_revA.csv` | `[SUPERSEDED - EXCLUDED]` | Obsolete baseline programme replaced by `programme/activity_list.csv` and this package's re-sequenced schedule. |
| `method_statements/MS-14_facade_replacement_OTHER_SCOPE.md` | `[OUT OF SCOPE - EXCLUDED]` | Separate east-elevation glazing contract; excluded from TWP-09 frame extension scope and constraint register. |
| `model/L1_HW_IFC.ifc`, `model/L3_HW_IFC.ifc` | `[NON-GOVERNING PARTIAL EXPORTS]` | Per `handover/instruction_to_engineer.md`, CSV schedules in `model/` are the authoritative takeoff. |

---

### 2. Design Selections, Verified Margins & Rejected Alternatives

| Subsystem | Selected Design (`US Customary / SI`) | Governing Margin / Verification | Rejected Alternatives & Disqualifying Reason |
|---|---|---|---|
| **Primary Shoring** | **`SP-16`** (`16.0 ft / 4.88 m` max ext., `6,000 lb / 26.69 kN` cap., cost `5`) at **`3.5 ft / 1.07 m`** (`L2` A–C `387.6 psf / 18.56 kPa`; E–G `397.6 psf / 19.04 kPa`) and **`4.0 ft / 1.22 m`** (`L2` D & `L3/L4` A–D `372.6 psf / 17.84 kPa`) | Req. ext. `13.836 ft (4.22 m) <= 16.0 ft`; peak post load `5,961.6 lb (26.52 kN) <= 6,000 lb` (`38.4 lb` margin) | `SP-09` (`9 ft`), `SP-13` (`13 ft`): fail min extension `< 13.826 ft`. `SP-20` (`4,200 lb`, cost `7`): lower capacity and `+40%` cost. `4.5–5.0 ft` spacing: exceeds `6,000 lb` capacity. |
| **Striking & Reshoring** | Early strike (`7 d` `M40-PUMP`, `4 d` `M50-HE`) with **`RS-16`** at **`8.0 ft × 8.0 ft` (`2.44 m × 2.44 m`)** until **`28 d`** (`TWP-09 6.3–6.4`, `1926.703(b)(10),(e)(2)`) | Reduces primary shore cycle by `21–24 d`; reshore cost `52–80` units vs `84–96` units delay penalty (`4 units/d`) | Full-strength `28 d` strike without reshores: increases zone-lift price by `+4 to +44` units/zone and breaches 250-day makespan / 3,600 sf yard cap. |
| **Access Scaffolds** | **`SF-3`** (`3.0 ft / 0.91 m` width, `7.0 ft / 2.13 m` bay) for `light` (`750 lb/bay`, 2 `PL-95`) & `medium` (`1,000 lb/bay`, 3 `PL-95`); **`SF-5`** (`5.0 ft / 1.52 m` width, `7.0 ft` bay) for `heavy` bands E–G (`1,750 lb/bay`, 5 `PL-95`). `42 in (1.07 m)` guardrails, `12 in (0.30 m)` front gap, `hook_on_ladder`, rest platform on `L3/L4` (`>35 ft`), `1.5 sf` mudsill | Plank SF `>= 4.00`; bearing `<= 1,000 psf <= 2,000 psf`; tie spacing `<= 19.5 ft` (`SF-3 <= 20 ft`) and `<= 26.0 ft` (`SF-5 <= 26 ft`); horiz. `<= 21.0 ft <= 30 ft`; `guardrail 42 in` in `[38, 45] in` | `SF-3` on heavy E–G: 5 planks (`47.5 in`) exceeds `36.0 in` frame width. `SF-7` (`10 ft` bay): violates `1926.451(b)(4)` `6 in` end overhang on `10 ft` `PL-95` planks. `SF-5` on A–D: `+50%` frame cost penalty. |
| **Lateral Stability** | **`adjacent_diaphragm`** on **32/42** zone-lifts (`0 XB-1` cost); **`temporary_bracing`** (`XB-1` `4,000 lb / 17.79 kN`, `2–3` braced bays) on **10/42** starter zone-lifts (`TWP-09 6.2`) | Demand `6,022–9,512 lb (26.79–42.31 kN)` governed by `2%` notional vertical load (`> 12 psf` wind); all 42 `pass` | `XB-1` on all 42 zone-lifts: unnecessary `+6 to +9` units per zone-lift where cured adjacent diaphragm exists. |
| **Crane & Power Line** | Fixed tower crane at **`CP-C`** `(98.0, 118.0 ft / 29.87, 35.97 m)`, max centroid radius **`105.14 ft (32.05 m)`** (`Z-A-N`), **`1926.1408` Option (3)** demarcated radius **`140.0 ft (42.67 m)`** | Min capacity `9,403 lb >= 8,752 lb` (`Z-A-N`), `16,114 lb >= 13,674 lb` (`Z-D-N`); approach to `34.5 kV` line `155 - 140 = 15.0 ft >= 10.0 ft` Table A | `CP-W`: insufficient capacity for `Z-D-N` (`9,444 < 13,674 lb`) and out of reach for E–G. `CP-E`: out of reach for A–C. |

---

### 3. Site-Wide 4D Schedule & Resource Envelope Verification

- **Makespan:** `210 days` (`<= 250 days`, margin `40 days`) covering all **294 activities** and **308 mandatory edges** plus TWP-09 Clause 7.2 vertical zone-sequence locks (`L2 -> L3 -> L4`).
- **Peak Daily Crane Demand:** `9.65 crane hr/day <= 10.0 hr/day` (margin `0.35 hr/day`).
- **Peak Concurrent Gangs:** `6 gangs <= 8 gangs` (margin `2 gangs`).
- **Peak Shoring + 25% Reshoring Stock:** `3,549.88 sf (329.80 m²) <= 3,600.0 sf (334.45 m²)` (margin `50.12 sf`).
- **Peak Scaffold Face Stock:** `114.63 ft (34.94 m) <= 120.0 ft (36.58 m)` (margin `5.37 ft`).
- **Peak Laydown Units:** `12 units <= 16 units` (margin `4 units`).
- **Peak Stair-Core Zones Shored (`Z-A-N`, `Z-B-S`, `Z-E-S`):** `1 <= 1` (`2` unobstructed exits open per `29 CFR 1926.34`).

---

### 4. Deliverable Package & Independent Audit Confirmation

- **Primary Deliverable Archive:** `/filesystem/field_eng__constructability_4d__blind/output/submission.zip` (integrity verified via `zipfile.ZipFile.testzip() is None`; loose duplicate files excluded from `output/`).
- **Archive Contents (6 verified files):**
  1. `construction_sequence.csv` (294 rows, exact durations & `finish_day - start_day`, verified workspace volumes)
  2. `stability_check.csv` (42 rows, `demand_lb`, `capacity_lb >= demand_lb`, `verdict = pass`)
  3. `occupancy_report.csv` (42 rows, exact day & crane-hour reconciliation with `construction_sequence.csv`)
  4. `temporary_works.json` (42 zone-lifts, complete `shoring`, `reshore`, `scaffold`, `bracing`, `crane` schedules)
  5. `constraint_register.csv` (62 atomic governing requirements; 0 citations to superseded or out-of-scope records)
  6. `method_note.md` (872 words covering governing precedence, striking/reshoring, zone constraints, margins, and LivingBIM DOI `10.5281/zenodo.17934615` CC BY 4.0 attribution)
- **Independent Verification:** `/tmp/_vanguard/audit_pkg.py` passed **28/28** requirements in `/tmp/_vanguard/requirements_register.json`. (No World-MCP tools were present or applicable in this workspace.)