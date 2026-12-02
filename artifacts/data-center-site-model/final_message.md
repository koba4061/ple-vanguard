COMMITTED PE DISPOSITION — DCBim p6_002 Phased Data-Center Campus IFC4 BIM Model

1. GOVERNING SOURCES VS EXCLUDED / NON-GOVERNING ITEMS
- Governing sources:
  * `/app/files/frontier__DCBim__p6_002/agent_view.json` (authoritative parcel `[0,320] x [0,280]` m, wetlands `WET1`/`WET2` with `8.0 m` buffers, receptors `R1[-25,140]`/`R2[160,-30]`, utility entry `[320,195]`, 7-item two-phase program, objective weights, and `brief_document` + `Addendum A`).
  * `/app/files/frontier__DCBim__p6_002/docs/ifc_contract.md` (IFC4 STEP v1.1 contract: METRE units, `SweptSolid` `IfcExtrudedAreaSolid` footprints, `IfcBuildingStorey`, `DCD_Layout`, `DCD_Networks`).
  * `/app/files/frontier__DCBim__p6_002/docs/example.ifc` (reference IFC4 STEP structure).
- Excluded / non-governing items:
  * `/app/files/frontier__DCBim__p6_002/oracle_client.py` and `/app/files/frontier__DCBim__p6_002/Task.md` oracle protocol `[SUPERSEDED - EXCLUDED]` (blind evaluation; no oracle server active).
  * `brief_document` Sec. 2.2 `45 m` height cap `[SUPERSEDED - EXCLUDED]` (superseded/tightened by Addendum A.4 `13.8 m` height limit above grade for non-exempt structures).
  * `brief_document` Clauses 2.1 (retail/food loading), 2.4 (heritage tree), 4.3 (watercourse), 4.5 (Zone A floodplain), 6.1 (sanitary sewer), 7.2 (model home surety), 8.2 (monuments), Schedule B H-2/H-3, Schedule C <100 m2/cabinets `[SUPERSEDED - EXCLUDED]` (non-binding per site survey/program).

2. COMMITTED SITE LAYOUT, QUANTITIES (SI + US CUSTOMARY), & CODE COMPLIANCE
All 17 binding requirements pass independently in Phase 1 and Full Build-Out (Phase 2):
- `DH_P1` (Phase 1, `data_hall`): `88..178 x 18..68 m` (`90.0 x 50.0 m` / `295.3 x 164.0 ft`), footprint `4,500 m2` (`48,437.6 ft2`), aspect `1.80 <= 2.50`, 2 storeys (`0.0 m`, `4.5 m`; f2f `4.5 m` in `[3.2, 5.5] m`), height `9.0 m` (`29.53 ft`) `<= 13.8 m`, GFA `9,000 m2` (`96,875.2 ft2`) `>= 7,200 m2`.
- `DH_P2` (Phase 2, `data_hall`): `82..172 x 190..240 m` (`90.0 x 50.0 m` / `295.3 x 164.0 ft`), footprint `4,500 m2` (`48,437.6 ft2`), aspect `1.80 <= 2.50`, 2 storeys (`0.0 m`, `4.5 m`), height `9.0 m` (`29.53 ft`) `<= 13.8 m`, GFA `9,000 m2` (`96,875.2 ft2`) `>= 7,200 m2`.
- `SUB` (Phase 1, `substation`): `250..290 x 178..203 m` (`40.0 x 25.0 m`), `1,000 m2` (`10,763.9 ft2`), height `6.0 m` (`19.69 ft`).
- `GEN` (Phase 1, `generator_yard`): `268..293 x 235..255 m` (`25.0 x 20.0 m`), `500 m2` (`5,382.0 ft2`), height `2.5 m` (`8.20 ft`). Minimum Class H-1 separation (Sec. 3.2 / Sched. B): `30.0 m` (`98.4 ft`) to `CTP`, `32.0 m` (`105.0 ft`) to `SUB`, `96.0 m` to `DH_P2`, `189.7 m` to `DH_P1` (all `>= 28.0 m`).
- `CTP` (Phase 1, `cooling_plant`): `198..238 x 235..255 m` (`40.0 x 20.0 m`), `800 m2` (`8,611.1 ft2`), height `3.0 m` (`9.84 ft`).
- `BRM` (Phase 1, `berm`, exempt from Sec. 2.3/2.5/A.4): L-shaped polygon `[[190,227],[295,227],[295,231],[194,231],[194,263],[190,263]]`, `548 m2` (`5,898.6 ft2` `>= 300 m2`), height `6.0 m` (`19.69 ft`). Completely intercepts 3D line-of-sight from `R1` and `R2` (both `1.7 m` visual eye height and `1.5 m` acoustic receiver height) to `GEN` and `CTP`.
- `RET` (Phase 1, `stormwater_retention`, exempt from Sec. 2.3/2.5/A.4): `2..74 x 2..28 m` (`72.0 x 26.0 m`), `1,872 m2` (`20,150.0 ft2`), extruded `z in [-0.3, 0.0] m` (max `Z = 0.0 m`), exceeding Sec. 4.2 `11.8%` impervious requirement for Phase 1 (`1,018.34 m2`) and Full Build-Out (`1,552.88 m2`).
- Lot Coverage & Setbacks (Sec. 2.3, 2.5, 4.1, 4.4): Non-exempt footprint `11,300 m2` = `12.61% <= 15.1%` of `89,600 m2` (`22.14 acres`); all non-exempt buildings `>= 18.0 m` from lot lines; all buildings and roads `>= 8.0 m` clear of `WET1` and `WET2`.
- Roads & MV Networks (`DCD_Networks`, Sec. 3.1, 3.3, 6.2-6.5, 7.1, 7.3-7.5, 8.1-8.4):
  * `RD_P1` (Phase 1, `6.0 m` / `19.7 ft` wide): `[[182,0],[182,219],[268,219]]`, length `305.0 m` (`1,000.7 ft`), originating at south frontage `y=0` through the upland corridor; max road distance `16.0 m <= 18.0 m` (min centerline clearance `4.0 m`).
  * `RD_P2` (Phase 2, `6.0 m` wide): `[[182,219],[177,219]]`, length `5.0 m` (`16.4 ft`), bringing total road length to `310.0 m` (`1,017.1 ft`).
  * `MV_UTIL` (Phase 1): `[[320,195],[290,195]]` (`30.0 m`); `MV_DH1` (Phase 1): `[[250,186],[178,68]]` (`138.23 m`); `MV_DH2` (Phase 2): `[[250,196],[172,200]]` (`78.10 m`). Total MV length: Phase 1 `168.23 m` (`551.9 ft`), Full `246.33 m` (`808.2 ft`). Zero under-building crossings.
- Acoustic Compliance (Sec. 5.1, A.6):
  * Phase 1 SPL: `36.70 dB(A)` at `R1`, `38.71 dB(A)` at `R2` (`<= 42.35 dB(A)`).
  * Full Build-Out SPL: `37.24 dB(A)` at `R1`, `38.72 dB(A)` at `R2` (`<= 42.35 dB(A)`).
- Design-to-Cost & Objective (`1.0*MV + 0.3*Road`):
  * Phase 1 weighted sum: `259.73 <= 314.0` (Sec. 7.1).
  * Full Build-Out weighted sum: `339.33 <= 473.0` (Sec. 6.4; `115.37` below `reference_cost = 454.7`).

3. VERIFIED DELIVERABLE & AUDIT RECEIPTS
- Deliverable written and verified: `/app/files/frontier__DCBim__p6_002/submission/model.ifc` (`10,842 bytes`, SHA-256 `16e32af4b9bef4c42ff7b0da0c6f861236151992efed4cc47acfeb877dccbcb8`, identical bind-mount at `/filesystem/frontier__DCBim__p6_002/submission/model.ifc`).
- `run_deliverable_audit`: `AuditReport(ok=True, files=1, critical_errors=0, warnings=0)`; `/tmp/_vanguard/requirements_register.json`: `17/17` passed, `0` failed, `0` Goodhart rejections.
- World MCP actions: Not applicable (none present in task).