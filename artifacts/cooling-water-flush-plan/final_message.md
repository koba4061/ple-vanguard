## Authoritative PE Engineering Disposition (Zero-Cost Verified Synthesis)

### Governing Sources
- {"file": "specs/23_25_16_PCW_Cleaning_Flushing_and_Passivation_Rev3.docx", "revision": "Rev 3 (2026-07-14)", "role": "Primary execution, hydraulics, chemistry, cascade, accounting 
- {"file": "specs/23_21_16_Hydronic_Piping_excerpt_Rev3.docx", "revision": "Rev 3 (2026-07-14)", "role": "Pipe roughness, hydrostatic test 1.5x MAOP (127.5 psig), no-retest rule"}
- {"file": "specs/01_91_13_General_Commissioning_Requirements_excerpt.docx", "revision": "Rev 2 (2026-05-28)", "role": "Evidence rule (cl.1.3), 2-crew limit (cl.1.7), turnover criter
- {"file": "standards/UFC_3-230-13_Industrial_Water_Treatment_Operation_and_Maintenance_2023.pdf", "revision": "2023-03-01", "role": "Adopted water treatment standard (5-3.4, 5-7.3, 
- {"file": "standards/DOE-HDBK-1012-3-92_Fluid_Flow_Volume_3.pdf", "revision": "1992", "role": "Darcy-Weisbach, Colebrook-White, parallel pump curves"}
- {"file": "standards/40_CFR_403_General_Pretreatment_Regulations_2024.pdf", "revision": "2024", "role": "Pretreatment prohibitions (403.5(b)(5) <=104 F, pH>=5.0)"}
- {"file": "standards/29_CFR_1910.1200_Hazard_Communication_2024.pdf", "revision": "2024", "role": "HazCom program (e), labels (f), SDS (g), training (h)"}
- {"file": "schedules/M-601_PCW_Pipe_Schedule_RevC.xlsx", "revision": "Rev C", "role": "True pipe IDs, lengths, legs, L/D, metallurgy"}

### Excluded Superseded / Distractor Records
- [SUPERSEDED - EXCLUDED] {"file": "standards/UFC_3-240-13FN_Industrial_Water_Treatment_2005_CANCELLED.pdf", "reason": "Explicitly cancelled; superseded by UFC 3-230-13 (2023)"}
- [SUPERSEDED - EXCLUDED] {"file": "drawings/M-PID-103_Pcw_Cdu_Distribution_RevA_SUPERSEDED.dxf", "reason": "Superseded by Rev C (omits lines 4023 & 4033)"}
- [SUPERSEDED - EXCLUDED] {"file": "site/SW-03_Sanitary_Sewer_Discharge_Authorization.pdf", "reason": "Rev A 540,000 gal cap superseded by Rev B 500,000 gal (local limits retained via Re
- [SUPERSEDED - EXCLUDED] {"file": "standards/40_CFR_122_NPDES_Permit_Programs_2024.pdf", "reason": "NPDES direct surface-water discharge not adopted; no Tull Creek/stormwater discharge 
- [SUPERSEDED - EXCLUDED] {"file": "specs/22_11_23_Domestic_Water_Pumps_excerpt.docx", "reason": "Out of scope (domestic cold/hot water booster pumps)"}
- [SUPERSEDED - EXCLUDED] {"file": "correspondence/RFI-009_Response_Roof_Curb_Flashing.docx", "reason": "Out of scope (architectural roof curb flashing)"}
- [SUPERSEDED - EXCLUDED] {"file": "vendor_data/VD-08_Air_Cooled_Chiller_Submittal.pdf", "reason": "Out of scope (unrelated comfort chiller ACCH-500)"}

### Packaged Schedules & Calculation Workbooks
- `flush_plan.csv`: 52 data rows, cols=['circuit_id', 'stage', 'skid_id', 'skids_parallel', 'flow_gpm', 'governing_segment', 'governing_id_in', 'velocity_fps']
- `chemistry_plan.csv`: 40 data rows, cols=['circuit_id', 'stage', 'program', 'product_id', 'active_species', 'target_ppm', 'basis_volume_gal', 'product_quantity']
- `acceptance_matrix.csv`: 117 data rows, cols=['circuit_id', 'gate', 'parameter', 'method', 'sample_point_tag', 'threshold_op', 'threshold_value', 'units']
- `schedule.csv`: 57 data rows, cols=['activity_id', 'circuit_id', 'stage', 'predecessor_ids', 'start_h', 'finish_h', 'skid_id', 'crew_id']
- `constraint_register.csv`: 39 data rows, cols=['id', 'document', 'clause', 'requirement', 'value', 'items_bound']

### Authoritative Engineering Report Excerpt (`submission.zip::MOP.md`)
# Method of Procedure (MOP) & Design Basis — Tull Creek Data Hall PCW Cleaning, Flushing, Passivation & Turnover

## 1. Executive Summary & Committed Engineering Disposition
- **Scope**: Cleaning, flushing, chemical treatment, 14-day (`336 h`) passivation hold, and `RETAIN_AND_TOP_UP` turnover of all 8 Process Cooling Water circuits (`C1`–`C8`, total flush volume `71,249.0 gal`, total system volume `84,509.0 gal`).
- **Optimal Treatment Programme**: `CL-100` + `PD-45` (`4.0 ppm`) on carbon-steel/copper circuits (`C1`–`C5`, `C7`); low-alkalinity `CL-210` (`pH 8.2 <= 8.5`) + `PD-45` (`4.0 ppm`) on aluminum/galvanized-wetted circuits (`C6`, `C8`); universal **`Polysilicate` (`PS-330`)** at `40.0 ppm SiO2` (`PASSIVATE`) / `80.0 ppm SiO2` (`FINAL_FILL`), paired with **`Tolyltriazole` (`TA-90`)** (`10.0` -> `11.0 ppm`) on copper-wetted circuits (`C4`–`C7`). `NB-700` is strictly disqualified (`Cl + SO4 = 860 > 800 ppm` per `SW-02` and `UFC 3-230-13 6-2.2.2`). `MO-500` is rejected on cost (`+$10.54/1,000 gal`), caustic `SA-100` requirement, `0.5 mg/L` Mo sewer limit, and `pH 8.5–9.5` conflict with `TA-90` (`pH 6.5–7.9`) and `C6`/`C8` (`<= 8.5`).
- **Total Programme Duration & Cost**: Completes hydrostatic testing at `4.00 h` (`<= 144 h`), chemical cleaning at `124.78 h` (`<= 528 h`), passivation hold at `601.78 h` (`<= 1056 h`), and full system turnover (`TM-4`) at **`615.70 h`** (`Day 25.7 <= 47 d / 1128 h`). Total programme cost is **`$55,402.91`** (`Skids: $12,050.00`, `Crews: $22,140.00`, `Water: $5,017.68`, `Effluent: $9,133.22`, `Chemicals: $7,062.00`).

## 2. Document Order of Precedence, Conflict Resolutions & Excluded Documents
Per contractual order of precedence (`Site Instructions / RFIs > Rev C Schedules & Drawings > Specs 23 25 16 / 23 21 16 / 01 91 13 > Adopted Standards`), the following conflicts were resolved:
- **Sewer Cap (`SW-03 Rev B` vs `SW-03 Rev A` & `RFI-031`)**: `SW-03 Rev B` (2026-07-21) supersedes Rev A and `RFI-031`'s stale `540,000 gal` cap to **`500,000 gal`**; Rev A local pollutant limits (`pH 6.0–9.0`, `Temp <= 104 degF`, `Cu <= 1.0 mg/L`, `Zn <= 1.0 mg/L`, `Mo <= 0.5 mg/L`, `TSS <= 300 mg/L`) remain in force per Rev B Section 3.
- **Wate