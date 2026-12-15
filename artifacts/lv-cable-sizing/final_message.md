## Authoritative PE Engineering Disposition (Zero-Cost Verified Synthesis)

### Governing Sources
- {"file": "drawings/G-001_code_of_record_and_general_notes.dxf", "revision": "IFC 12 June 2026", "role": "Fixes Codes of Record (14 July 2025): UFC 1-200-01 Ch4, IBC 2024, NFPA 70 (
- {"file": "criteria/UFC_1-200-01_DoD_Building_Code_2024-12-17.pdf", "revision": "01 Sep 2022 Change 4 (17 Dec 2024)", "role": "Adopting document for IBC 2024 and directs NFPA 70 ref
- {"file": "criteria/UFC_3-501-01_Electrical_Engineering_2024-11-27.pdf", "revision": "27 Nov 2024", "role": "Cites NFPA 70 (2023); mandatory VD limits, VD load rules (3-2.7.4.3), se
- {"file": "criteria/UFC_3-520-01_Interior_Electrical_Systems_2025-01-16.pdf", "revision": "16 Jan 2025", "role": "Material rules (3-6.3.1), temp ratings, routing, 10 ft / 10% reduct
- {"file": "owner/NSA-WR_EDS-26_electrical_design_standard_rev4.pdf", "revision": "Rev 4, 12 June 2026", "role": "Installation standard: ampacity methods (Ch 5), length rules (4.2.4)
- {"file": "specs/26_05_19_low_voltage_conductors.pdf", "revision": "IFC 12 June 2026", "role": "XHHW-2 90C, BOD Cascadia Wire 2026-1, compression AL/CU lugs"}
- {"file": "specs/26_05_33_raceways_and_boxes.pdf", "revision": "IFC 12 June 2026", "role": "Interior RSC, roof tray CT-R1 (18 in usable width), EPC-40 duct bank"}
- {"file": "specs/26_24_16_panelboards.pdf", "revision": "IFC 12 June 2026", "role": "Fixed equipment procurement limits"}

### Excluded Superseded / Distractor Records
- [SUPERSEDED - EXCLUDED] {"file": "owner/NSA-WR_EDS-26_electrical_design_standard_rev2_SUPERSEDED.pdf", "reason": "SUPERSEDED in its entirety by EDS-26 Rev 4 (12 June 2026). Had obsolet
- [SUPERSEDED - EXCLUDED] {"file": "drawings/E-601_one_line_REV_A_SUPERSEDED.pdf", "reason": "SUPERSEDED 65% review sheet (8 Feb 2026), superseded by Rev C (E-601_one_line_diagram.dxf, 1
- [SUPERSEDED - EXCLUDED] {"file": "vendor/Meridian_Cable_building_wire_datasheet.pdf", "reason": "NON-BOD DISTRACTOR explicitly marked 'NOT THE BASIS OF DESIGN' (26 05 19 §1.3 requires 
- [SUPERSEDED - EXCLUDED] {"file": "drawings/E-401_fire_alarm_riser.dxf", "reason": "OUT OF SCOPE DISTRACTOR explicitly noted 'FIRE ALARM CIRCUITS ARE POWER-LIMITED AND ARE NOT PART OF T

### Requirements & Margin Summary
- Verified requirements: 37/37 passed
- [PASS] REQ-001: Adopt IBC 2024 edition via UFC 1-200-01 Change 4
- [PASS] REQ-002: Adopt NFPA 70 (NEC) 2023 edition via UFC 3-501-01
- [PASS] REQ-003: Order of precedence: most restrictive requirement governs when criteria differ
- [PASS] REQ-004: EDS-26 Rev 4 supersedes EDS-26 Rev 2 in its entirety
- [PASS] REQ-005: One-line diagram Rev C governs over superseded Rev A
- [PASS] REQ-006: Basis-of-design conductor data is Cascadia Wire Engineering Data Section 4 Issue 2026-1
- [PASS] REQ-007: Single-conductor XHHW-2 90C wet/dry sunlight-resistant 600V insulation for phase conductors
- [PASS] REQ-008: Equipment grounding conductors must be THHN/THWN-2 copper, green
- [PASS] REQ-009: Conductors #6 AWG and smaller must be copper; aluminium permitted #4 AWG and larger
- [PASS] REQ-010: Minimum branch and feeder conductor size is #12 AWG

### Packaged Schedules & Calculation Workbooks
- `wire_schedule.csv`: 32 data rows, cols=['circuit', 'description', 'from', 'to', 'install_class', 'length_ft', 'sets', 'size']
- `calc_book.xlsx`: sheets=['front_sheet', 'duct_assignment', 'cost_ledger']
- `constraint_register.xlsx`: sheets=['constraint_register']

### Authoritative Engineering Report Excerpt (`submission.zip::design_basis.md`)
```json
{
  "codes_of_record": {
    "nfpa70_edition": "2023",
    "ibc_edition": "2024",
    "adopted_by": "UFC 1-200-01 DoD Building Code (1 Sep 2022, Change 4 of 17 Dec 2024)",
    "precedence": "Where two governing documents set different limits for the same parameter, the most restrictive requirement governs (EDS-26 Rev 4 \u00a71.1, G-001)."
  },
  "environment": {
    "outdoor_design_dry_bulb_c": 42,
    "roof_ambient_c": 46,
    "earth_ambient_c": 27.4464,
    "soil_thermal_resistivity_k_m_w": 0.6,
    "solar_irradiance_w_m2": 1030.0
  },
  "sources": {
    "outdoor_design_dry_bulb_c": "NOAA_daily_normals_1991-2020_USW00003145.csv via EDS-26 Rev 4 \u00a75.4",
    "roof_ambient_c": "M-501-C & EDS-26 Rev 4 \u00a75.4 (outdoor + 4 K)",
    "earth_ambient_c": "NOAA_daily_normals_1991-2020_USW00003145.csv via EDS-26 Rev 4 \u00a75.3.2 (annual mean + 3 K)",
    "soil_thermal_resistivity_k_m_w": "GEO-4210-T \u00a72.2 (fluidised thermal backfill 0.60 K.m/W; native 0.95 K.m/W rejected)",
    "solar_irradiance_w_m2": "EDS-26 Rev 4 \u00a75.4"
  },
  "voltage_drop": {
    "start_point": "T-1 secondary lugs (point of government ownership, WRPU letter & UFC 3-501-01 \u00a73-2.7.4.2)",
    "transformer_reset": false,
    "feeder_chain_pct": {
      "SE-1_to_MSB-1": 1.1142,
      "SE-1_F-01_to_MCC-1": 2.6459,
      "SE-1_F-02_to_DP-2": 1.4975,
      "SE-1_F-02_F-06_F-07_to_LP-1": 2.8387,
      "SE-1_F-05_to_DP-3": 2.6519,
      "SE-1_F-10_to_ATS-1": 2.4853
    },
    "branch_limit_pct": 3.0,
    "total_limit_pct": 5.0
  },
  "cost": {
    "conductor_usd": 97442.18,
    "termination_usd": 9424.24,
    "raceway_usd": 47920.2,
    "material_usd": 101805.48,
    "labor_usd": 52981.14,
    "total_usd": 154786.62
  },
  "duct_assignment": {
    "SE-1": [
      "D1",
      "D2",
      "D3",
      "D4",
      "D5"
    ],
    "F-10": [
      "D9",
      "D10"
    ],
    "F-05": [
      "E1",
      "E2",
      "E3"
    ]
  },
  "mutual_heating_rise_k": {
    "SE-1": 25.944,
    "F-10": 26.414,
    "F-05": 1.535
  }
}
```

# Design Basis — Project P-4210, Building 4210 Consolidated Support Facility

## 1. Codes of Record, Adoption Chain, and Excluded Documents
This design complies wi