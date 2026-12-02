# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Comprehensive US PE 50-Table Reference Data & Deterministic Verifiers for PLE-Vanguard.

Self-contained pure-Python standard-library module (zero external dependencies)
covering Mechanical, Electrical, Civil/Geotechnical, Structural, and Cross-Domain
standards for Stage 2 general physical-engineering verification:

- Mechanical (Tables M-1..M-12): ASHRAE TC 9.9, Water Vapor Pressure / NPSH / BEP,
  Duct Equivalent Diameter & Fan Laws, Pipe Roughness & Minor Loss K-Factors,
  ASME B36.10M (1"-24" Sch 40/80), NFPA 13 Sprinkler Density/Area/Clearance,
  ASHRAE 62.1 Ventilation, Ethylene Glycol Thermal/Freeze Properties, Altitude
  Atmospheric & Density Correction, ASHRAE 90.1 Chiller Path A/B & LMTD,
  Saturated Steam Table (0-200 psig), and PCW Flush Acceptance.
- Electrical (Tables E-1..E-12): NEC 2023 Table 310.16 / 240.4(D) / 110.14(C) /
  310.15(B)(1) / 310.15(C)(1), NEC Table 250.122 EGC, IEEE 519 Voltage THD,
  NEC Chapter 9 Tables 1/4/5/9 (Conduit Fill & AC R/X), NEC Table 430.250 Motor
  FLA & Article 695 Fire Pump, 3-Phase Transformer %Z & Short-Circuit / Loss / PF,
  NFPA 70E Arc Flash PPE, IEEE 80 Grounding Touch/Step Voltage, NFPA 110 Generator
  & Fuel Sizing, and CSI MasterFormat Division 26 SectionFormat Audit.
- Civil / Geotechnical (Tables C-1..C-9): Manning Open-Channel & Ten States
  Minimum Slopes, Rational Method & NRCS SCS Curve Number (CN), Terzaghi / Meyerhof
  Bearing Capacity & Rankine Ka/Kp, Retaining Wall External Stability, SPT / USCS
  Permeability, Pile Capacity (Alpha/Beta & Converse-Labarre Group Efficiency),
  and Estimate Rounding/Provenance Audit.
- Structural (Tables S-1..S-11): ASCE 7-22 Risk Category Importance Factors,
  Seismic Design Category (Table 11.6-1/2), Site Class Vs30, Seismic Systems
  (Table 12.2-1), Wind Kz / Kd / GCpi (Ch. 26), ASTM Steel Grades, AISC 360-22
  Column Buckling / Beam Flexure / Bolt Group / Hole / Edge / E70XX Fillet Weld,
  and ACI 318-19 Rebar / Cover / Flexure / One-Way & Two-Way Punching Shear.
- Cross-Domain (Tables X-1..X-5): 16-Pair US Customary <-> SI Unit Conversions,
  Uptime Institute Data Center Tier I-IV Redundancy, and IBC Table 601 Fire Ratings.

Zero Task-ID Branching: 100% general-purpose engineering standards & physics.
"""

from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any, Sequence


def _req_finite(name: str, val: float) -> float:
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"{name} must be finite, got {val!r}")
    return f


def _req_pos(name: str, val: float, *, allow_zero: bool = False) -> float:
    f = _req_finite(name, val)
    if allow_zero:
        if f < 0.0:
            raise ValueError(f"{name} must be >= 0, got {f}")
    else:
        if f <= 0.0:
            raise ValueError(f"{name} must be > 0, got {f}")
    return f


def _interp_table(points: Sequence[tuple[float, float]], x: float) -> float:
    """Piecewise linear interpolation over sorted (x, y) pairs with endpoint clamp."""
    if not points:
        raise ValueError("Interpolation table is empty")
    if x <= points[0][0]:
        return float(points[0][1])
    if x >= points[-1][0]:
        return float(points[-1][1])
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        if x0 <= x <= x1:
            if x1 == x0:
                return float(y0)
            t = (x - x0) / (x1 - x0)
            return float(y0 + t * (y1 - y0))
    return float(points[-1][1])


# ============================================================================
# 1. MECHANICAL ENGINEERING (Tables M-2 .. M-12)
# ============================================================================

# Table M-2: ASHRAE TC 9.9 Air-Cooled Data Center Envelopes
ASHRAE_TC99_CLASSES: dict[str, dict[str, float]] = {
    "RECOMMENDED": {
        "t_min_c": 18.0,
        "t_max_c": 27.0,
        "dp_min_c": -9.0,
        "dp_max_c": 15.0,
        "rh_min_pct": 0.0,
        "rh_max_pct": 60.0,
    },
    "A1": {
        "t_min_c": 15.0,
        "t_max_c": 32.0,
        "dp_min_c": -12.0,
        "dp_max_c": 17.0,
        "rh_min_pct": 8.0,
        "rh_max_pct": 80.0,
    },
    "A2": {
        "t_min_c": 10.0,
        "t_max_c": 35.0,
        "dp_min_c": -12.0,
        "dp_max_c": 21.0,
        "rh_min_pct": 8.0,
        "rh_max_pct": 80.0,
    },
    "A3": {
        "t_min_c": 5.0,
        "t_max_c": 40.0,
        "dp_min_c": -12.0,
        "dp_max_c": 24.0,
        "rh_min_pct": 8.0,
        "rh_max_pct": 85.0,
    },
    "A4": {
        "t_min_c": 5.0,
        "t_max_c": 45.0,
        "dp_min_c": -12.0,
        "dp_max_c": 24.0,
        "rh_min_pct": 8.0,
        "rh_max_pct": 90.0,
    },
}

# Table M-3: Water Density (lbm/ft^3), Vapor Pressure (psia), Vapor Head (ft)
WATER_VAPOR_PRESSURE_TABLE_F: tuple[tuple[float, float, float, float], ...] = (
    (32.0, 62.41, 0.0890, 0.2056),
    (40.0, 62.42, 0.1220, 0.2818),
    (50.0, 62.41, 0.1780, 0.4112),
    (60.0, 62.36, 0.2560, 0.5914),
    (70.0, 62.30, 0.3630, 0.8385),
    (80.0, 62.22, 0.5070, 1.1712),
    (90.0, 62.11, 0.6980, 1.6124),
    (100.0, 62.00, 0.9500, 2.1945),
    (110.0, 61.86, 1.2750, 2.9453),
    (120.0, 61.71, 1.6930, 3.9108),
    (130.0, 61.55, 2.2230, 5.1351),
    (140.0, 61.38, 2.8890, 6.6736),
    (150.0, 61.20, 3.7180, 8.5886),
    (160.0, 61.00, 4.7410, 10.9517),
    (170.0, 60.80, 5.9920, 13.8415),
    (180.0, 60.58, 7.5100, 17.3481),
    (190.0, 60.36, 9.3400, 21.5754),
    (200.0, 60.12, 11.5260, 26.6251),
    (212.0, 59.83, 14.6960, 33.9478),
)

# Table M-4: Pipe Absolute Roughness (ft)
PIPE_ABSOLUTE_ROUGHNESS_FT: dict[str, float] = {
    "copper": 5.0e-6,
    "brass": 5.0e-6,
    "glass": 5.0e-6,
    "pvc": 5.0e-6,
    "hdpe": 5.0e-6,
    "stainless_steel": 5.0e-5,
    "commercial_steel": 1.5e-4,
    "welded_steel": 1.5e-4,
    "asphalted_cast_iron": 4.0e-4,
    "galvanized_iron": 5.0e-4,
    "cast_iron": 8.5e-4,
    "concrete_smooth": 1.0e-3,
    "concrete_normal": 3.0e-3,
}

# Table M-5: ASME B36.10M Pipe Dimensions (OD, Sch40 Wall, Sch40 ID, Sch80 Wall, Sch80 ID) in inches
ASME_B36_10M_SCHEDULE_TABLE: dict[str, dict[str, float]] = {
    "1": {"od_in": 1.315, "sch40_wall_in": 0.133, "sch40_id_in": 1.049, "sch80_wall_in": 0.179, "sch80_id_in": 0.957},
    "1.25": {"od_in": 1.660, "sch40_wall_in": 0.140, "sch40_id_in": 1.380, "sch80_wall_in": 0.191, "sch80_id_in": 1.278},
    "1.5": {"od_in": 1.900, "sch40_wall_in": 0.145, "sch40_id_in": 1.610, "sch80_wall_in": 0.200, "sch80_id_in": 1.500},
    "2": {"od_in": 2.375, "sch40_wall_in": 0.154, "sch40_id_in": 2.067, "sch80_wall_in": 0.218, "sch80_id_in": 1.939},
    "2.5": {"od_in": 2.875, "sch40_wall_in": 0.203, "sch40_id_in": 2.469, "sch80_wall_in": 0.276, "sch80_id_in": 2.323},
    "3": {"od_in": 3.500, "sch40_wall_in": 0.216, "sch40_id_in": 3.068, "sch80_wall_in": 0.300, "sch80_id_in": 2.900},
    "3.5": {"od_in": 4.000, "sch40_wall_in": 0.226, "sch40_id_in": 3.548, "sch80_wall_in": 0.318, "sch80_id_in": 3.364},
    "4": {"od_in": 4.500, "sch40_wall_in": 0.237, "sch40_id_in": 4.026, "sch80_wall_in": 0.337, "sch80_id_in": 3.826},
    "5": {"od_in": 5.563, "sch40_wall_in": 0.258, "sch40_id_in": 5.047, "sch80_wall_in": 0.375, "sch80_id_in": 4.813},
    "6": {"od_in": 6.625, "sch40_wall_in": 0.280, "sch40_id_in": 6.065, "sch80_wall_in": 0.432, "sch80_id_in": 5.761},
    "8": {"od_in": 8.625, "sch40_wall_in": 0.322, "sch40_id_in": 7.981, "sch80_wall_in": 0.500, "sch80_id_in": 7.625},
    "10": {"od_in": 10.750, "sch40_wall_in": 0.365, "sch40_id_in": 10.020, "sch80_wall_in": 0.500, "sch80_id_in": 9.750},
    "12": {"od_in": 12.750, "sch40_wall_in": 0.406, "sch40_id_in": 11.938, "sch80_wall_in": 0.562, "sch80_id_in": 11.626},
    "14": {"od_in": 14.000, "sch40_wall_in": 0.437, "sch40_id_in": 13.126, "sch80_wall_in": 0.594, "sch80_id_in": 12.812},
    "16": {"od_in": 16.000, "sch40_wall_in": 0.500, "sch40_id_in": 15.000, "sch80_wall_in": 0.656, "sch80_id_in": 14.688},
    "18": {"od_in": 18.000, "sch40_wall_in": 0.562, "sch40_id_in": 16.876, "sch80_wall_in": 0.750, "sch80_id_in": 16.500},
    "20": {"od_in": 20.000, "sch40_wall_in": 0.594, "sch40_id_in": 18.812, "sch80_wall_in": 0.812, "sch80_id_in": 18.376},
    "24": {"od_in": 24.000, "sch40_wall_in": 0.687, "sch40_id_in": 22.626, "sch80_wall_in": 0.969, "sch80_id_in": 22.062},
}

# Table M-6: Pipe Fittings & Valves Minor Loss K-Factors
PIPE_MINOR_LOSS_K_FACTORS: dict[str, float] = {
    "elbow_90_threaded": 1.5,
    "elbow_90_flanged": 0.3,
    "elbow_90_lr_threaded": 0.7,
    "elbow_90_lr_flanged": 0.2,
    "elbow_45_threaded": 0.4,
    "tee_line_flanged": 0.2,
    "tee_line_threaded": 0.9,
    "tee_branch_threaded": 2.0,
    "tee_branch_flanged": 1.0,
    "gate_valve_open": 0.15,
    "ball_valve_open": 0.05,
    "globe_valve_open": 10.0,
    "angle_valve_open": 2.0,
    "swing_check_valve": 2.0,
    "gate_valve_half_closed": 2.1,
    "gate_valve_3_4_closed": 17.0,
    "ball_valve_2_3_closed": 200.0,
}

# Table M-7: NFPA 13 Automatic Sprinkler Hazard Design Criteria
NFPA_13_HAZARD_TABLE: dict[str, dict[str, float]] = {
    "LIGHT": {"min_density_gpm_ft2": 0.10, "design_area_ft2": 1500.0},
    "OH1": {"min_density_gpm_ft2": 0.15, "design_area_ft2": 1500.0},
    "OH2": {"min_density_gpm_ft2": 0.20, "design_area_ft2": 1500.0},
    "EH1": {"min_density_gpm_ft2": 0.30, "design_area_ft2": 2500.0},
    "EH2": {"min_density_gpm_ft2": 0.40, "design_area_ft2": 2500.0},
}

# Table M-8: ASHRAE 62.1 Table 6-1 Ventilation Rates (CFM/person, CFM/ft^2)
ASHRAE_62_1_VENTILATION_TABLE: dict[str, dict[str, float]] = {
    "office": {"rp_cfm_per_person": 5.0, "ra_cfm_per_ft2": 0.06, "default_density_per_1000ft2": 5.0},
    "electrical_room": {"rp_cfm_per_person": 0.0, "ra_cfm_per_ft2": 0.06, "default_density_per_1000ft2": 0.0},
    "mechanical_room": {"rp_cfm_per_person": 0.0, "ra_cfm_per_ft2": 0.06, "default_density_per_1000ft2": 0.0},
    "conference": {"rp_cfm_per_person": 5.0, "ra_cfm_per_ft2": 0.06, "default_density_per_1000ft2": 50.0},
    "corridor": {"rp_cfm_per_person": 0.0, "ra_cfm_per_ft2": 0.06, "default_density_per_1000ft2": 0.0},
    "storage": {"rp_cfm_per_person": 0.0, "ra_cfm_per_ft2": 0.12, "default_density_per_1000ft2": 0.0},
}

# Table M-9: Ethylene Glycol Aqueous Solution Properties
ETHYLENE_GLYCOL_TABLE: dict[int, dict[str, float]] = {
    0: {"freeze_f": 32.0, "sg_60f": 1.000, "cp_68f": 1.00, "mu_68f_cp": 1.00, "cp_20f": 1.00, "mu_20f_cp": 1.79},
    30: {"freeze_f": 7.3, "sg_60f": 1.037, "cp_68f": 0.88, "mu_68f_cp": 2.17, "cp_20f": 0.86, "mu_20f_cp": 5.50},
    40: {"freeze_f": -10.3, "sg_60f": 1.049, "cp_68f": 0.85, "mu_68f_cp": 2.80, "cp_20f": 0.83, "mu_20f_cp": 8.00},
    50: {"freeze_f": -34.2, "sg_60f": 1.060, "cp_68f": 0.81, "mu_68f_cp": 3.80, "cp_20f": 0.79, "mu_20f_cp": 12.00},
}

# Table M-10: Altitude vs Atmospheric Pressure (psia) & Air Density (lb/ft^3)
ALTITUDE_ATMOSPHERE_TABLE_FT: tuple[tuple[float, float, float, float], ...] = (
    (0.0, 59.0, 14.696, 0.0765),
    (1000.0, 55.5, 14.175, 0.0743),
    (2000.0, 52.0, 13.664, 0.0721),
    (3000.0, 48.4, 13.167, 0.0700),
    (4000.0, 44.8, 12.681, 0.0679),
    (5000.0, 41.2, 12.208, 0.0659),
    (6000.0, 37.6, 11.747, 0.0639),
    (7000.0, 34.0, 11.298, 0.0620),
    (8000.0, 30.5, 10.860, 0.0601),
    (9000.0, 26.9, 10.433, 0.0583),
    (10000.0, 23.4, 10.016, 0.0565),
)

# Table M-11: ASHRAE 90.1 Chiller Efficiency Thresholds
ASHRAE_90_1_CHILLER_TABLE: dict[str, list[dict[str, float]]] = {
    "air_cooled": [
        {"max_tons": 150.0, "path_a_fl_min_eer": 10.100, "path_a_iplv_min_eer": 13.700, "path_b_fl_min_eer": 9.700, "path_b_iplv_min_eer": 15.800},
        {"max_tons": math.inf, "path_a_fl_min_eer": 10.100, "path_a_iplv_min_eer": 14.000, "path_b_fl_min_eer": 9.700, "path_b_iplv_min_eer": 16.100},
    ],
    "water_cooled_centrifugal": [
        {"max_tons": 150.0, "path_a_fl_max_kw_ton": 0.610, "path_a_iplv_max_kw_ton": 0.550, "path_b_fl_max_kw_ton": 0.695, "path_b_iplv_max_kw_ton": 0.440},
        {"max_tons": 300.0, "path_a_fl_max_kw_ton": 0.610, "path_a_iplv_max_kw_ton": 0.550, "path_b_fl_max_kw_ton": 0.635, "path_b_iplv_max_kw_ton": 0.400},
        {"max_tons": 400.0, "path_a_fl_max_kw_ton": 0.560, "path_a_iplv_max_kw_ton": 0.520, "path_b_fl_max_kw_ton": 0.595, "path_b_iplv_max_kw_ton": 0.390},
        {"max_tons": math.inf, "path_a_fl_max_kw_ton": 0.560, "path_a_iplv_max_kw_ton": 0.500, "path_b_fl_max_kw_ton": 0.585, "path_b_iplv_max_kw_ton": 0.380},
    ],
}

# Table M-12: Saturated Steam Table (psig, psia, T_sat_F, h_f, h_fg, h_g)
SATURATED_STEAM_TABLE_PSIG: tuple[tuple[float, float, float, float, float, float], ...] = (
    (0.0, 14.7, 212.0, 180.0, 970.3, 1150.4),
    (10.0, 24.7, 239.4, 207.8, 952.1, 1159.9),
    (20.0, 34.7, 259.3, 227.9, 939.0, 1166.9),
    (30.0, 44.7, 274.5, 243.8, 928.6, 1172.4),
    (40.0, 54.7, 287.1, 257.0, 919.8, 1176.8),
    (50.0, 64.7, 298.0, 268.3, 912.0, 1180.3),
    (60.0, 74.7, 307.6, 278.4, 905.1, 1183.5),
    (80.0, 94.7, 324.2, 295.6, 893.0, 1188.6),
    (100.0, 114.7, 338.1, 310.0, 882.5, 1192.5),
    (120.0, 134.7, 350.3, 322.6, 873.1, 1195.7),
    (150.0, 164.7, 366.1, 339.0, 860.4, 1199.4),
    (200.0, 214.7, 387.8, 362.0, 837.8, 1199.7),
)


def check_ashrae_tc99_envelope(
    temp_c: float,
    rh_pct: float,
    *,
    dp_c: float | None = None,
    dc_class: str = "A1",
) -> dict[str, Any]:
    """Verify server inlet temperature/humidity against ASHRAE TC 9.9 envelopes (Table M-2)."""
    t_c = _req_finite("temp_c", temp_c)
    rh = _req_finite("rh_pct", rh_pct)
    key = dc_class.strip().upper()
    if key not in ASHRAE_TC99_CLASSES:
        raise ValueError(f"Unknown ASHRAE TC 9.9 class {dc_class!r}; expected one of {sorted(ASHRAE_TC99_CLASSES)}")
    env = ASHRAE_TC99_CLASSES[key]
    warnings_list: list[str] = []
    if t_c > 55.0:
        warnings_list.append(
            f"temp_c={t_c:.1f} exceeds 55 C; verify Fahrenheit was not passed as Celsius."
        )
    t_ok = (env["t_min_c"] - 1e-9) <= t_c <= (env["t_max_c"] + 1e-9)
    rh_ok = (env["rh_min_pct"] - 1e-9) <= rh <= (env["rh_max_pct"] + 1e-9)
    dp_ok = True
    if dp_c is not None:
        dp_v = _req_finite("dp_c", dp_c)
        dp_ok = (env["dp_min_c"] - 1e-9) <= dp_v <= (env["dp_max_c"] + 1e-9)
    return {
        "dc_class": key,
        "temp_c": t_c,
        "rh_pct": rh,
        "dp_c": dp_c,
        "temp_ok": t_ok,
        "rh_ok": rh_ok,
        "dp_ok": dp_ok,
        "passes": bool(t_ok and rh_ok and dp_ok),
        "warnings": warnings_list,
    }


def interpolate_water_vapor_pressure_ft(temp_f: float) -> dict[str, float]:
    """Interpolate water density, vapor pressure (psia), and vapor head (ft) from Table M-3."""
    tf = _req_finite("temp_f", temp_f)
    if tf < 32.0 or tf > 212.0:
        raise ValueError(f"temp_f must be in [32, 212] F for liquid water, got {tf}")
    rho = _interp_table([(r[0], r[1]) for r in WATER_VAPOR_PRESSURE_TABLE_F], tf)
    psia = _interp_table([(r[0], r[2]) for r in WATER_VAPOR_PRESSURE_TABLE_F], tf)
    head_ft = _interp_table([(r[0], r[3]) for r in WATER_VAPOR_PRESSURE_TABLE_F], tf)
    return {
        "temp_f": tf,
        "density_lbm_ft3": rho,
        "vapor_pressure_psia": psia,
        "vapor_head_ft": head_ft,
    }


def altitude_air_and_pressure_correction(altitude_ft: float) -> dict[str, float]:
    """Compute US Standard Atmosphere pressure, air density ratio, and 1.08 sensible factor (Table M-10)."""
    alt = _req_pos("altitude_ft", altitude_ft, allow_zero=True)
    if alt > 10000.0:
        raise ValueError(f"altitude_ft exceeds table range 10,000 ft: {alt}")
    temp_f = _interp_table([(r[0], r[1]) for r in ALTITUDE_ATMOSPHERE_TABLE_FT], alt)
    p_psia = _interp_table([(r[0], r[2]) for r in ALTITUDE_ATMOSPHERE_TABLE_FT], alt)
    rho = _interp_table([(r[0], r[3]) for r in ALTITUDE_ATMOSPHERE_TABLE_FT], alt)
    rho_ratio = rho / ALTITUDE_ATMOSPHERE_TABLE_FT[0][3]
    p_atm_ft_h2o = p_psia * 2.3067
    return {
        "altitude_ft": alt,
        "std_temp_f": temp_f,
        "p_atm_psia": p_psia,
        "p_atm_ft_h2o": p_atm_ft_h2o,
        "air_density_lb_ft3": rho,
        "density_ratio": rho_ratio,
        "sensible_heat_factor": 1.08 * rho_ratio,
    }


def verify_pump_npsh_and_bep(
    temp_f: float,
    alt_ft: float,
    p_static_ft: float,
    hf_suction_ft: float,
    npsh_r_ft: float,
    flow_gpm: float,
    bep_gpm: float,
    *,
    head_ft: float | None = None,
    pump_eff: float = 0.75,
    speed_ratio: float = 1.0,
    min_margin_ft: float = 2.0,
) -> dict[str, Any]:
    """Verify centrifugal pump NPSH_A > NPSH_R + margin, BEP 85-105%, hydraulic power, & affinity laws (M-3/M-10)."""
    vp = interpolate_water_vapor_pressure_ft(temp_f)
    atm = altitude_air_and_pressure_correction(alt_ft)
    p_stat = _req_finite("p_static_ft", p_static_ft)
    hf_s = _req_pos("hf_suction_ft", hf_suction_ft, allow_zero=True)
    n_r = _req_pos("npsh_r_ft", npsh_r_ft, allow_zero=True)
    q = _req_pos("flow_gpm", flow_gpm)
    bep = _req_pos("bep_gpm", bep_gpm)
    eta = _req_pos("pump_eff", pump_eff)
    if eta > 1.0:
        raise ValueError(f"pump_eff must be in (0, 1], got {eta}")
    sr = _req_pos("speed_ratio", speed_ratio)
    margin_req = _req_pos("min_margin_ft", min_margin_ft, allow_zero=True)

    p_atm_head = atm["p_atm_psia"] * 144.0 / vp["density_lbm_ft3"]
    npsh_a = p_atm_head + p_stat - hf_s - vp["vapor_head_ft"]
    npsh_margin = npsh_a - n_r
    npsh_ok = npsh_margin >= margin_req - 1e-9

    bep_pct = 100.0 * q / bep
    bep_ok = (85.0 - 1e-9) <= bep_pct <= (105.0 + 1e-9)

    water_hp: float | None = None
    brake_hp: float | None = None
    affinity_flow = q * sr
    affinity_head: float | None = None
    affinity_bhp: float | None = None
    if head_ft is not None:
        h = _req_pos("head_ft", head_ft)
        sg = vp["density_lbm_ft3"] / 62.4
        water_hp = (q * h * sg) / 3960.0
        brake_hp = water_hp / eta
        affinity_head = h * (sr**2)
        affinity_bhp = brake_hp * (sr**3)

    return {
        "p_atm_head_ft": p_atm_head,
        "vapor_head_ft": vp["vapor_head_ft"],
        "npsh_a_ft": npsh_a,
        "npsh_r_ft": n_r,
        "npsh_margin_ft": npsh_margin,
        "npsh_ok": npsh_ok,
        "bep_pct": bep_pct,
        "bep_ok": bep_ok,
        "water_hp": water_hp,
        "brake_hp": brake_hp,
        "affinity_flow_gpm": affinity_flow,
        "affinity_head_ft": affinity_head,
        "affinity_brake_hp": affinity_bhp,
        "passes": bool(npsh_ok and bep_ok),
    }


def duct_equivalent_diameter_in(width_in: float, height_in: float) -> float:
    """ASHRAE Huebscher equivalent circular duct diameter D_e = 1.30*(a*b)^0.625 / (a+b)^0.25."""
    a = _req_pos("width_in", width_in)
    b = _req_pos("height_in", height_in)
    return 1.30 * ((a * b) ** 0.625) / ((a + b) ** 0.25)


def duct_friction_and_fan_power(
    cfm: float,
    total_dp_in_wg: float,
    *,
    fan_eff: float = 0.70,
    duct_length_ft: float = 100.0,
    dp_per_100ft_in_wg: float = 0.08,
    speed_ratio: float = 1.0,
) -> dict[str, Any]:
    """Compute air HP (CFM*dP/6356), brake HP, equal-friction pressure drop, and fan affinity laws (M-3)."""
    q = _req_pos("cfm", cfm)
    dp = _req_pos("total_dp_in_wg", total_dp_in_wg)
    eta = _req_pos("fan_eff", fan_eff)
    if eta > 1.0:
        raise ValueError(f"fan_eff must be in (0, 1], got {eta}")
    length_ft = _req_pos("duct_length_ft", duct_length_ft, allow_zero=True)
    rate = _req_pos("dp_per_100ft_in_wg", dp_per_100ft_in_wg)
    sr = _req_pos("speed_ratio", speed_ratio)

    air_hp = (q * dp) / 6356.0
    brake_hp = air_hp / eta
    friction_drop = rate * (length_ft / 100.0)
    equal_friction_in_range = (0.08 - 1e-9) <= rate <= (0.10 + 1e-9)
    return {
        "air_hp": air_hp,
        "brake_hp": brake_hp,
        "brake_kw": brake_hp * 0.7457,
        "straight_duct_drop_in_wg": friction_drop,
        "straight_duct_drop_pa": friction_drop * 249.089,
        "equal_friction_recommended": equal_friction_in_range,
        "affinity_cfm": q * sr,
        "affinity_dp_in_wg": dp * (sr**2),
        "affinity_brake_hp": brake_hp * (sr**3),
    }


def pipe_minor_loss_head_ft(
    fittings: Sequence[tuple[str, int] | dict[str, Any]],
    velocity_fps: float,
    *,
    g_fps2: float = 32.174,
) -> dict[str, Any]:
    """Compute total minor loss coefficient sum(K) and head loss h_L = sum(K) * v^2 / (2g) (Table M-6)."""
    v = _req_pos("velocity_fps", velocity_fps, allow_zero=True)
    g = _req_pos("g_fps2", g_fps2)
    total_k = 0.0
    breakdown: list[dict[str, Any]] = []
    for item in fittings:
        if isinstance(item, dict):
            name = str(item["type"]).strip().lower()
            qty = int(item.get("count", 1))
            k_each = float(item["k"]) if "k" in item and item["k"] is not None else PIPE_MINOR_LOSS_K_FACTORS[name]
        else:
            name = str(item[0]).strip().lower()
            qty = int(item[1])
            if name not in PIPE_MINOR_LOSS_K_FACTORS:
                raise KeyError(f"Unknown fitting type {name!r}")
            k_each = PIPE_MINOR_LOSS_K_FACTORS[name]
        if qty < 0:
            raise ValueError(f"Fitting count cannot be negative: {qty}")
        sub_k = k_each * qty
        total_k += sub_k
        breakdown.append({"type": name, "count": qty, "k_each": k_each, "k_subtotal": sub_k})
    head_loss_ft = total_k * (v**2) / (2.0 * g)
    return {
        "total_k": total_k,
        "velocity_head_ft": (v**2) / (2.0 * g),
        "minor_head_loss_ft": head_loss_ft,
        "breakdown": breakdown,
    }


def verify_nfpa13_sprinkler_design(
    hazard_class: str,
    design_density_gpm_ft2: float,
    design_area_ft2: float,
    *,
    rack_clearance_in: float = 18.0,
    beam_obstruction_ok: bool = True,
) -> dict[str, Any]:
    """Verify NFPA 13 sprinkler design density, remote area, minimum demand GPM, and 18-in clearance (M-7)."""
    key = hazard_class.strip().upper()
    if key not in NFPA_13_HAZARD_TABLE:
        raise ValueError(f"Unknown NFPA 13 hazard class {hazard_class!r}")
    req = NFPA_13_HAZARD_TABLE[key]
    dens = _req_pos("design_density_gpm_ft2", design_density_gpm_ft2)
    area = _req_pos("design_area_ft2", design_area_ft2)
    clr = _req_pos("rack_clearance_in", rack_clearance_in, allow_zero=True)

    density_ok = dens >= req["min_density_gpm_ft2"] - 1e-9
    area_ok = area >= req["design_area_ft2"] - 1e-9
    clearance_ok = clr >= 18.0 - 1e-9
    min_demand_gpm = req["min_density_gpm_ft2"] * req["design_area_ft2"]
    actual_demand_gpm = dens * area
    return {
        "hazard_class": key,
        "required_density_gpm_ft2": req["min_density_gpm_ft2"],
        "required_area_ft2": req["design_area_ft2"],
        "min_demand_gpm": min_demand_gpm,
        "actual_demand_gpm": actual_demand_gpm,
        "density_ok": density_ok,
        "area_ok": area_ok,
        "clearance_ok": clearance_ok,
        "beam_obstruction_ok": bool(beam_obstruction_ok),
        "passes": bool(density_ok and area_ok and clearance_ok and beam_obstruction_ok),
    }


def calc_ashrae62_1_ventilation_cfm(
    category: str,
    people: float,
    area_ft2: float,
) -> dict[str, float]:
    """Compute ASHRAE 62.1 breathing-zone outdoor airflow V_bz = Rp*Pz + Ra*Az (Table M-8)."""
    key = category.strip().lower()
    if key not in ASHRAE_62_1_VENTILATION_TABLE:
        raise ValueError(f"Unknown ASHRAE 62.1 category {category!r}")
    pz = _req_pos("people", people, allow_zero=True)
    az = _req_pos("area_ft2", area_ft2, allow_zero=True)
    row = ASHRAE_62_1_VENTILATION_TABLE[key]
    v_people = row["rp_cfm_per_person"] * pz
    v_area = row["ra_cfm_per_ft2"] * az
    v_bz_cfm = v_people + v_area
    return {
        "rp_cfm_per_person": row["rp_cfm_per_person"],
        "ra_cfm_per_ft2": row["ra_cfm_per_ft2"],
        "v_people_cfm": v_people,
        "v_area_cfm": v_area,
        "v_bz_cfm": v_bz_cfm,
        "v_bz_l_s": v_bz_cfm / 2.11888,
    }


def glycol_thermal_and_freeze_check(
    pct_eg: int,
    min_ambient_f: float,
    gpm: float,
    delta_t_f: float,
    *,
    fluid_temp_f: float = 68.0,
) -> dict[str, Any]:
    """Verify ethylene glycol freeze protection and SG*cp-corrected hydronic heat load (Table M-9)."""
    if pct_eg not in ETHYLENE_GLYCOL_TABLE:
        raise ValueError(f"pct_eg must be one of {sorted(ETHYLENE_GLYCOL_TABLE)}, got {pct_eg}")
    t_amb = _req_finite("min_ambient_f", min_ambient_f)
    q_gpm = _req_pos("gpm", gpm)
    dt = _req_pos("delta_t_f", delta_t_f)
    tf = _req_finite("fluid_temp_f", fluid_temp_f)

    row = ETHYLENE_GLYCOL_TABLE[pct_eg]
    freeze_ok = t_amb >= row["freeze_f"] + 1e-9
    # Linearly blend between 20F and 68F
    frac = max(0.0, min(1.0, (tf - 20.0) / (68.0 - 20.0)))
    cp = row["cp_20f"] + frac * (row["cp_68f"] - row["cp_20f"])
    mu_cp = row["mu_20f_cp"] + frac * (row["mu_68f_cp"] - row["mu_20f_cp"])
    sg = row["sg_60f"]
    heat_btuh_corrected = 500.0 * sg * cp * q_gpm * dt
    heat_btuh_uncorrected_water = 500.0 * q_gpm * dt
    derate_factor = sg * cp
    return {
        "pct_eg": pct_eg,
        "freeze_point_f": row["freeze_f"],
        "freeze_ok": freeze_ok,
        "specific_gravity": sg,
        "specific_heat_btu_lb_f": cp,
        "viscosity_cp": mu_cp,
        "heat_factor_corrected": 500.0 * derate_factor,
        "heat_btuh_corrected": heat_btuh_corrected,
        "heat_tons_corrected": heat_btuh_corrected / 12000.0,
        "uncorrected_water_overestimate_pct": (
            (heat_btuh_uncorrected_water - heat_btuh_corrected) / heat_btuh_corrected * 100.0
        ),
        "passes": freeze_ok,
    }


def verify_ashrae90_1_chiller_and_lmtd(
    chiller_type: str,
    tons: float,
    full_load_val: float,
    iplv_val: float,
    *,
    path: str = "A",
    t_h_in: float | None = None,
    t_h_out: float | None = None,
    t_c_in: float | None = None,
    t_c_out: float | None = None,
    flow_arrangement: str = "counterflow",
) -> dict[str, Any]:
    """Verify ASHRAE 90.1 single-path (Path A or B) chiller compliance and optional HX LMTD (Table M-11)."""
    ctype = chiller_type.strip().lower()
    if ctype not in ASHRAE_90_1_CHILLER_TABLE:
        raise ValueError(f"Unknown chiller_type {chiller_type!r}")
    p = path.strip().upper()
    if p not in ("A", "B"):
        raise ValueError(f"path must be 'A' or 'B' (mixing paths is prohibited), got {path!r}")
    rt = _req_pos("tons", tons)
    fl = _req_pos("full_load_val", full_load_val)
    iplv = _req_pos("iplv_val", iplv_val)

    tier = next(r for r in ASHRAE_90_1_CHILLER_TABLE[ctype] if rt < r["max_tons"])
    if ctype == "air_cooled":
        req_fl = tier["path_a_fl_min_eer"] if p == "A" else tier["path_b_fl_min_eer"]
        req_iplv = tier["path_a_iplv_min_eer"] if p == "A" else tier["path_b_iplv_min_eer"]
        fl_ok = fl >= req_fl - 1e-9
        iplv_ok = iplv >= req_iplv - 1e-9
        cop_fl = fl / 3.412142
    else:
        req_fl = tier["path_a_fl_max_kw_ton"] if p == "A" else tier["path_b_fl_max_kw_ton"]
        req_iplv = tier["path_a_iplv_max_kw_ton"] if p == "A" else tier["path_b_iplv_max_kw_ton"]
        fl_ok = fl <= req_fl + 1e-9
        iplv_ok = iplv <= req_iplv + 1e-9
        cop_fl = 3.51685 / fl

    lmtd: float | None = None
    if all(v is not None for v in (t_h_in, t_h_out, t_c_in, t_c_out)):
        thi, tho, tci, tco = float(t_h_in), float(t_h_out), float(t_c_in), float(t_c_out)  # type: ignore[arg-type]
        arr = flow_arrangement.strip().lower()
        if arr == "counterflow":
            dt1 = thi - tco
            dt2 = tho - tci
        elif arr == "parallel":
            dt1 = thi - tci
            dt2 = tho - tco
        else:
            raise ValueError(f"flow_arrangement must be 'counterflow' or 'parallel', got {flow_arrangement!r}")
        if dt1 <= 0.0 or dt2 <= 0.0:
            raise ValueError(f"Temperature cross in heat exchanger: dt1={dt1}, dt2={dt2}")
        if abs(dt1 - dt2) <= 1e-9:
            lmtd = 0.5 * (dt1 + dt2)
        else:
            lmtd = (dt1 - dt2) / math.log(dt1 / dt2)

    return {
        "chiller_type": ctype,
        "path": p,
        "tons": rt,
        "required_fl": req_fl,
        "required_iplv": req_iplv,
        "fl_ok": fl_ok,
        "iplv_ok": iplv_ok,
        "cop_full_load": cop_fl,
        "lmtd": lmtd,
        "passes": bool(fl_ok and iplv_ok),
    }


def saturated_steam_lookup(psig: float) -> dict[str, float]:
    """Interpolate saturated steam properties from gauge pressure 0-200 psig (Table M-12)."""
    pg = _req_pos("psig", psig, allow_zero=True)
    if pg > 200.0:
        raise ValueError(f"psig exceeds table range 200 psig: {pg}")
    return {
        "psig": pg,
        "psia": pg + 14.696,
        "t_sat_f": _interp_table([(r[0], r[2]) for r in SATURATED_STEAM_TABLE_PSIG], pg),
        "h_f_btu_lb": _interp_table([(r[0], r[3]) for r in SATURATED_STEAM_TABLE_PSIG], pg),
        "h_fg_btu_lb": _interp_table([(r[0], r[4]) for r in SATURATED_STEAM_TABLE_PSIG], pg),
        "h_g_btu_lb": _interp_table([(r[0], r[5]) for r in SATURATED_STEAM_TABLE_PSIG], pg),
    }


def verify_pcw_flush_acceptance(
    flush_vel_fps: float,
    passivation_vel_fps: float,
    tss_mg_l: float,
    turbidity_ntu: float,
    fe_mg_l: float,
    *,
    min_flush_fps: float = 5.0,
    max_flush_fps: float = 8.0,
    max_passivation_fps: float = 5.0,
    max_tss_mg_l: float = 15.0,
    max_turbidity_ntu: float = 10.0,
    max_fe_mg_l: float = 3.0,
) -> dict[str, Any]:
    """Verify PCW flushing velocity, passivation velocity, and water quality acceptance (Table M-12)."""
    vf = _req_pos("flush_vel_fps", flush_vel_fps)
    vp = _req_pos("passivation_vel_fps", passivation_vel_fps, allow_zero=True)
    tss = _req_pos("tss_mg_l", tss_mg_l, allow_zero=True)
    ntu = _req_pos("turbidity_ntu", turbidity_ntu, allow_zero=True)
    fe = _req_pos("fe_mg_l", fe_mg_l, allow_zero=True)

    checks = {
        "flush_vel_ok": (min_flush_fps - 1e-9) <= vf <= (max_flush_fps + 1e-9),
        "passivation_vel_ok": vp <= max_passivation_fps + 1e-9,
        "tss_ok": tss < max_tss_mg_l + 1e-9,
        "turbidity_ok": ntu < max_turbidity_ntu + 1e-9,
        "fe_ok": fe < max_fe_mg_l + 1e-9,
    }
    return {**checks, "passes": all(checks.values())}


# ============================================================================
# 2. ELECTRICAL ENGINEERING (Tables E-2 .. E-12)
# ============================================================================

# Table E-2: NEC Table 310.16 Copper Ampacity (75C, 90C)
NEC_310_16_COPPER_AMPACITY: dict[str, tuple[float, float]] = {
    "14": (20.0, 25.0),
    "12": (25.0, 30.0),
    "10": (35.0, 40.0),
    "8": (50.0, 55.0),
    "6": (65.0, 75.0),
    "4": (85.0, 95.0),
    "3": (100.0, 115.0),
    "2": (115.0, 130.0),
    "1": (130.0, 145.0),
    "1/0": (150.0, 170.0),
    "2/0": (175.0, 195.0),
    "3/0": (200.0, 225.0),
    "4/0": (230.0, 260.0),
    "250": (255.0, 290.0),
    "300": (285.0, 320.0),
    "350": (310.0, 350.0),
    "400": (335.0, 380.0),
    "500": (380.0, 430.0),
}

NEC_240_4D_SMALL_CONDUCTOR_MAX_OCPD: dict[str, float] = {
    "14": 15.0,
    "12": 20.0,
    "10": 30.0,
}

# Table E-3: NEC Table 250.122 Minimum EGC (max_ocpd_a, copper_size, aluminum_size)
NEC_250_122_MIN_EGC: tuple[tuple[int, str, str], ...] = (
    (15, "14", "12"),
    (20, "12", "10"),
    (60, "10", "8"),
    (100, "8", "6"),
    (200, "6", "4"),
    (300, "4", "2"),
    (400, "3", "1"),
    (500, "2", "1/0"),
    (600, "1", "2/0"),
    (800, "1/0", "3/0"),
    (1000, "2/0", "4/0"),
    (1200, "3/0", "250"),
    (1600, "4/0", "350"),
    (2000, "250", "400"),
)

# Table E-4: IEEE 519 Voltage Distortion Limits at PCC
IEEE_519_VOLTAGE_THD_LIMITS: tuple[tuple[float, float, float], ...] = (
    (1.0, 5.0, 8.0),
    (69.0, 3.0, 5.0),
    (161.0, 1.5, 2.5),
    (math.inf, 1.0, 1.5),
)

# Table E-5: NEC Chapter 9 Table 9 Copper AC Resistance & Reactance (ohms per 1000 ft, 75C)
NEC_CH9_TABLE9_COPPER_RX: dict[str, dict[str, float]] = {
    "12": {"xl": 0.054, "pvc": 2.00, "aluminum": 2.00, "steel": 2.00},
    "10": {"xl": 0.050, "pvc": 1.20, "aluminum": 1.20, "steel": 1.20},
    "8": {"xl": 0.052, "pvc": 0.78, "aluminum": 0.78, "steel": 0.78},
    "6": {"xl": 0.051, "pvc": 0.49, "aluminum": 0.49, "steel": 0.49},
    "4": {"xl": 0.048, "pvc": 0.31, "aluminum": 0.31, "steel": 0.31},
    "2": {"xl": 0.045, "pvc": 0.19, "aluminum": 0.20, "steel": 0.20},
    "1/0": {"xl": 0.044, "pvc": 0.12, "aluminum": 0.13, "steel": 0.12},
    "2/0": {"xl": 0.043, "pvc": 0.10, "aluminum": 0.10, "steel": 0.10},
    "3/0": {"xl": 0.042, "pvc": 0.077, "aluminum": 0.082, "steel": 0.079},
    "4/0": {"xl": 0.041, "pvc": 0.062, "aluminum": 0.067, "steel": 0.063},
    "250": {"xl": 0.041, "pvc": 0.052, "aluminum": 0.057, "steel": 0.054},
    "350": {"xl": 0.040, "pvc": 0.038, "aluminum": 0.043, "steel": 0.039},
    "500": {"xl": 0.039, "pvc": 0.027, "aluminum": 0.032, "steel": 0.029},
}

# Table E-6: NEC 310.15(B)(1) Ambient Temp Correction & 310.15(C)(1) Bundling
NEC_310_15_B1_TEMP_CORRECTION: tuple[tuple[float, float, float, float, float], ...] = (
    (21.0, 25.0, 1.08, 1.05, 1.04),
    (26.0, 30.0, 1.00, 1.00, 1.00),
    (31.0, 35.0, 0.91, 0.94, 0.96),
    (36.0, 40.0, 0.82, 0.88, 0.91),
    (41.0, 45.0, 0.71, 0.82, 0.87),
    (46.0, 50.0, 0.58, 0.75, 0.82),
    (51.0, 55.0, 0.41, 0.67, 0.76),
    (56.0, 60.0, 0.00, 0.58, 0.71),
)

NEC_310_15_C1_BUNDLING: tuple[tuple[int, float], ...] = (
    (3, 1.00),
    (6, 0.80),
    (9, 0.70),
    (20, 0.50),
    (30, 0.45),
    (40, 0.40),
    (9999, 0.35),
)

# Table E-7: NEC Chapter 9 Table 4 (40% fill area in^2) & Table 5 (THHN area in^2)
NEC_CH9_TABLE4_40PCT_FILL_IN2: dict[str, dict[str, float]] = {
    "emt": {
        "3/4": 0.213,
        "1": 0.346,
        "1-1/4": 0.598,
        "1-1/2": 0.814,
        "2": 1.342,
        "2-1/2": 2.343,
        "3": 3.538,
        "3-1/2": 4.618,
        "4": 5.901,
    },
    "pvc_sch40": {
        "3/4": 0.203,
        "1": 0.333,
        "1-1/4": 0.581,
        "1-1/2": 0.794,
        "2": 1.316,
        "2-1/2": 1.878,
        "3": 2.907,
        "3-1/2": 3.895,
        "4": 5.022,
    },
}

NEC_CH9_TABLE5_THHN_AREA_IN2: dict[str, float] = {
    "12": 0.0133,
    "10": 0.0211,
    "8": 0.0366,
    "6": 0.0507,
    "4": 0.0824,
    "3": 0.0973,
    "2": 0.1158,
    "1": 0.1562,
    "1/0": 0.1855,
    "2/0": 0.2223,
    "3/0": 0.2679,
    "4/0": 0.3237,
    "250": 0.3970,
    "350": 0.5242,
    "500": 0.7073,
}

# Table E-8: NEC Table 430.250 Three-Phase Motor FLA (HP -> {208, 230, 460})
NEC_430_250_3PH_MOTOR_FLA: dict[float, dict[int, float]] = {
    0.5: {208: 2.4, 230: 2.2, 460: 1.1},
    0.75: {208: 3.5, 230: 3.2, 460: 1.6},
    1.0: {208: 4.6, 230: 4.2, 460: 2.1},
    1.5: {208: 6.6, 230: 6.0, 460: 3.0},
    2.0: {208: 7.5, 230: 6.8, 460: 3.4},
    3.0: {208: 10.6, 230: 9.6, 460: 4.8},
    5.0: {208: 16.7, 230: 15.2, 460: 7.6},
    7.5: {208: 24.2, 230: 22.0, 460: 11.0},
    10.0: {208: 30.8, 230: 28.0, 460: 14.0},
    15.0: {208: 46.2, 230: 42.0, 460: 21.0},
    20.0: {208: 59.4, 230: 54.0, 460: 27.0},
    25.0: {208: 74.8, 230: 68.0, 460: 34.0},
    30.0: {208: 88.0, 230: 80.0, 460: 40.0},
    40.0: {208: 114.0, 230: 104.0, 460: 52.0},
    50.0: {208: 143.0, 230: 130.0, 460: 65.0},
    60.0: {208: 169.0, 230: 154.0, 460: 77.0},
    75.0: {208: 211.0, 230: 192.0, 460: 96.0},
    100.0: {208: 273.0, 230: 248.0, 460: 124.0},
    125.0: {208: 343.0, 230: 312.0, 460: 156.0},
    150.0: {208: 396.0, 230: 360.0, 460: 180.0},
    200.0: {208: 528.0, 230: 480.0, 460: 240.0},
    250.0: {460: 302.0},
}

# Table E-9: Standard 3-Phase Distribution Transformer Nominal %Z
STANDARD_3PH_TRANSFORMER_IMPEDANCE_PCT: dict[float, float] = {
    75.0: 3.0,
    112.5: 3.5,
    150.0: 4.0,
    225.0: 4.5,
    300.0: 5.0,
    500.0: 5.5,
    750.0: 5.75,
    1000.0: 5.75,
    1500.0: 5.75,
    2000.0: 5.75,
    2500.0: 6.0,
}

# Table E-10: NFPA 70E Arc Flash PPE Thresholds (cal/cm^2)
NFPA_70E_PPE_CATEGORIES: tuple[tuple[float, str], ...] = (
    (1.2, "OUTSIDE_ARC_FLASH_BOUNDARY"),
    (4.0, "CAT_1"),
    (8.0, "CAT_2"),
    (25.0, "CAT_3"),
    (40.0, "CAT_4"),
)

# Table E-12: Diesel Generator Fuel Consumption (kW -> (25%, 50%, 75%, 100%) gal/hr)
DIESEL_GEN_FUEL_GAL_HR: tuple[tuple[float, float, float, float, float], ...] = (
    (20.0, 0.6, 0.9, 1.3, 1.6),
    (30.0, 1.3, 1.8, 2.4, 2.9),
    (40.0, 1.6, 2.3, 3.2, 4.0),
    (60.0, 1.8, 2.9, 3.8, 4.8),
    (75.0, 2.4, 3.4, 4.6, 6.1),
    (100.0, 2.6, 4.1, 5.8, 7.4),
    (150.0, 3.6, 5.9, 8.4, 10.9),
    (200.0, 4.7, 7.7, 11.0, 14.4),
    (250.0, 5.7, 9.5, 13.6, 18.0),
    (300.0, 6.8, 11.3, 16.1, 21.5),
    (400.0, 8.9, 14.9, 21.3, 28.6),
    (500.0, 11.0, 18.5, 26.4, 35.7),
    (750.0, 16.3, 27.4, 39.3, 53.4),
    (1000.0, 21.6, 36.4, 52.1, 71.1),
    (1500.0, 32.2, 54.3, 77.8, 106.5),
    (2000.0, 42.8, 72.2, 103.5, 141.9),
)


def _norm_wire_size(size: str) -> str:
    s = str(size).strip().upper().replace("AWG", "").replace("KCMIL", "").replace("#", "").strip()
    return s


def nec_table310_16_ampacity_check(
    size: str,
    *,
    ambient_c: float = 30.0,
    num_ccc: int = 3,
    insulation_c: int = 90,
    terminal_c: int = 75,
    ocpd_a: float | None = None,
    continuous_load_a: float | None = None,
) -> dict[str, Any]:
    """Full NEC Table 310.16 + 310.15(B)(1) + 310.15(C)(1) + 110.14(C) + 240.4(D) check (E-2/E-6)."""
    key = _norm_wire_size(size)
    if key not in NEC_310_16_COPPER_AMPACITY:
        raise KeyError(f"Wire size {size!r} not found in NEC Table 310.16")
    base_75, base_90 = NEC_310_16_COPPER_AMPACITY[key]
    base_ins = base_90 if insulation_c >= 90 else base_75
    term_cap = base_75 if terminal_c <= 75 else base_90

    t_amb = _req_finite("ambient_c", ambient_c)
    t_factor = 1.0
    for lo, hi, f60, f75, f90 in NEC_310_15_B1_TEMP_CORRECTION:
        if lo <= t_amb <= hi:
            t_factor = f90 if insulation_c >= 90 else (f75 if insulation_c >= 75 else f60)
            break
    else:
        if t_amb < 21.0:
            t_factor = 1.04 if insulation_c >= 90 else 1.05
        else:
            t_factor = 0.0

    n_ccc = int(num_ccc)
    if n_ccc < 1:
        raise ValueError("num_ccc must be >= 1")
    b_factor = 0.35
    for max_n, bf in NEC_310_15_C1_BUNDLING:
        if n_ccc <= max_n:
            b_factor = bf
            break

    derated_raw = base_ins * t_factor * b_factor
    allowable_a = min(derated_raw, term_cap)

    small_cond_ok = True
    if ocpd_a is not None and key in NEC_240_4D_SMALL_CONDUCTOR_MAX_OCPD:
        small_cond_ok = float(ocpd_a) <= NEC_240_4D_SMALL_CONDUCTOR_MAX_OCPD[key] + 1e-9

    load_ok = True
    required_a: float | None = None
    if continuous_load_a is not None:
        required_a = 1.25 * _req_pos("continuous_load_a", continuous_load_a, allow_zero=True)
        load_ok = allowable_a >= required_a - 1e-9

    return {
        "size": key,
        "base_75c_a": base_75,
        "base_90c_a": base_90,
        "temp_factor": t_factor,
        "bundling_factor": b_factor,
        "derated_before_terminal_cap_a": derated_raw,
        "terminal_cap_a": term_cap,
        "allowable_ampacity_a": allowable_a,
        "required_continuous_125pct_a": required_a,
        "nec_240_4d_ok": small_cond_ok,
        "load_ok": load_ok,
        "passes": bool(small_cond_ok and load_ok and allowable_a > 0.0),
    }


def nec_table250_122_min_egc(ocpd_a: float, *, material: str = "copper") -> str:
    """Lookup minimum EGC size from NEC Table 250.122 (Table E-3)."""
    rating = _req_pos("ocpd_a", ocpd_a)
    mat = material.strip().lower()
    if mat not in ("copper", "aluminum"):
        raise ValueError(f"material must be 'copper' or 'aluminum', got {material!r}")
    for max_a, cu, al in NEC_250_122_MIN_EGC:
        if rating <= max_a + 1e-9:
            return cu if mat == "copper" else al
    raise ValueError(f"ocpd_a={rating} exceeds Table 250.122 2000A entry")


def verify_ieee519_voltage_thd(
    kv_pcc: float,
    individual_harmonic_pct: float,
    thd_pct: float,
    *,
    is_even_harmonic: bool = False,
    is_hvdc: bool = False,
) -> dict[str, Any]:
    """Verify voltage harmonic distortion at PCC per IEEE 519 Table 1 (Table E-4)."""
    kv = _req_pos("kv_pcc", kv_pcc)
    ind = _req_pos("individual_harmonic_pct", individual_harmonic_pct, allow_zero=True)
    thd = _req_pos("thd_pct", thd_pct, allow_zero=True)
    lim_ind, lim_thd = 1.0, 1.5
    for max_kv, li, lt in IEEE_519_VOLTAGE_THD_LIMITS:
        if kv <= max_kv:
            lim_ind, lim_thd = li, lt
            break
    if kv > 161.0 and is_hvdc:
        lim_thd = 2.0
    if is_even_harmonic:
        lim_ind *= 0.25
    ind_ok = ind <= lim_ind + 1e-9
    thd_ok = thd <= lim_thd + 1e-9
    return {
        "kv_pcc": kv,
        "limit_individual_pct": lim_ind,
        "limit_thd_pct": lim_thd,
        "individual_ok": ind_ok,
        "thd_ok": thd_ok,
        "passes": bool(ind_ok and thd_ok),
    }


def nec_ch9_table9_rx(size: str, *, conduit: str = "pvc") -> dict[str, float]:
    """Return NEC Chapter 9 Table 9 copper AC resistance R and reactance X_L (ohm/1000 ft) (Table E-5)."""
    key = _norm_wire_size(size)
    cond = conduit.strip().lower()
    if key not in NEC_CH9_TABLE9_COPPER_RX:
        raise KeyError(f"Wire size {size!r} not in NEC Ch.9 Table 9 subset")
    if cond not in ("pvc", "aluminum", "steel"):
        raise ValueError(f"conduit must be 'pvc', 'aluminum', or 'steel', got {conduit!r}")
    row = NEC_CH9_TABLE9_COPPER_RX[key]
    return {"size": key, "conduit": cond, "r_ohm_per_kft": row[cond], "x_ohm_per_kft": row["xl"]}  # type: ignore[dict-item]


def verify_nec_conduit_fill(
    conduit_type: str,
    trade_size: str,
    conductors: Sequence[str | tuple[str, int]],
    *,
    is_nipple_24in: bool = False,
) -> dict[str, Any]:
    """Verify NEC Chapter 9 Tables 1/4/5 conduit fill (53% 1-wire, 31% 2-wire, 40% >=3-wire) (E-6/E-7)."""
    ctype = conduit_type.strip().lower()
    tsize = str(trade_size).strip().replace('"', "")
    if ctype not in NEC_CH9_TABLE4_40PCT_FILL_IN2:
        raise ValueError(f"Unknown conduit_type {conduit_type!r}; expected 'emt' or 'pvc_sch40'")
    if tsize not in NEC_CH9_TABLE4_40PCT_FILL_IN2[ctype]:
        raise KeyError(f"Unknown trade_size {trade_size!r} for {ctype}")

    area_40 = NEC_CH9_TABLE4_40PCT_FILL_IN2[ctype][tsize]
    total_conduit_area = area_40 / 0.40

    total_wire_area = 0.0
    total_count = 0
    for item in conductors:
        if isinstance(item, tuple):
            sz, qty = _norm_wire_size(item[0]), int(item[1])
        else:
            sz, qty = _norm_wire_size(item), 1
        if qty < 0:
            raise ValueError("Conductor quantity cannot be negative")
        if sz not in NEC_CH9_TABLE5_THHN_AREA_IN2:
            raise KeyError(f"Conductor size {sz!r} not in NEC Ch.9 Table 5")
        total_wire_area += NEC_CH9_TABLE5_THHN_AREA_IN2[sz] * qty
        total_count += qty

    if is_nipple_24in:
        max_fill_pct = 60.0
    elif total_count <= 1:
        max_fill_pct = 53.0
    elif total_count == 2:
        max_fill_pct = 31.0
    else:
        max_fill_pct = 40.0

    allowable_area_in2 = total_conduit_area * (max_fill_pct / 100.0)
    actual_fill_pct = (total_wire_area / total_conduit_area) * 100.0
    passes = total_wire_area <= allowable_area_in2 + 1e-9
    return {
        "conduit_type": ctype,
        "trade_size": tsize,
        "conductor_count": total_count,
        "total_wire_area_in2": total_wire_area,
        "allowable_area_in2": allowable_area_in2,
        "max_fill_pct": max_fill_pct,
        "actual_fill_pct": actual_fill_pct,
        "passes": passes,
    }


def nec_motor_fla_and_fire_pump_check(
    hp: float,
    voltage_v: int,
    *,
    is_fire_pump: bool = False,
    nameplate_fla_a: float | None = None,
    lrc_vd_pct: float | None = None,
    run_115_vd_pct: float | None = None,
) -> dict[str, Any]:
    """Lookup NEC Table 430.250 3-phase motor FLA and verify NEC 430.6 / Art. 695 fire-pump limits (E-8)."""
    hp_f = float(hp)
    v_int = int(voltage_v)
    if hp_f not in NEC_430_250_3PH_MOTOR_FLA or v_int not in NEC_430_250_3PH_MOTOR_FLA[hp_f]:
        raise KeyError(f"No NEC Table 430.250 entry for {hp_f} HP at {v_int}V")
    table_fla = NEC_430_250_3PH_MOTOR_FLA[hp_f][v_int]
    min_conductor_ampacity = 1.25 * table_fla

    warnings_list: list[str] = []
    if nameplate_fla_a is not None and float(nameplate_fla_a) < table_fla:
        warnings_list.append(
            f"NEC 430.6(A)(1): Use Table 430.250 FLA ({table_fla} A), not lower nameplate ({nameplate_fla_a} A), for conductor/OCPD sizing."
        )

    lrc_ok = True
    run_ok = True
    if is_fire_pump:
        if lrc_vd_pct is not None:
            lrc_ok = _req_pos("lrc_vd_pct", lrc_vd_pct, allow_zero=True) <= 15.0 + 1e-9
        if run_115_vd_pct is not None:
            run_ok = _req_pos("run_115_vd_pct", run_115_vd_pct, allow_zero=True) <= 5.0 + 1e-9

    return {
        "hp": hp_f,
        "voltage_v": v_int,
        "table_430_250_fla_a": table_fla,
        "min_conductor_ampacity_125pct_a": min_conductor_ampacity,
        "is_fire_pump": bool(is_fire_pump),
        "fire_pump_lrc_vd_ok": lrc_ok,
        "fire_pump_run_vd_ok": run_ok,
        "warnings": warnings_list,
        "passes": bool(lrc_ok and run_ok),
    }


def transformer_short_circuit_and_loss(
    kva: float,
    v_ll_v: float,
    *,
    pct_z: float | None = None,
    p0_kw: float = 0.0,
    pk_kw: float = 0.0,
    load_frac: float = 1.0,
    pf_initial: float | None = None,
    pf_target: float | None = None,
    load_kw: float | None = None,
) -> dict[str, Any]:
    """Compute 3-phase transformer FLA, infinite-bus short-circuit current, I^2R loss, & PF correction kVAR (E-9)."""
    s_kva = _req_pos("kva", kva)
    v_ll = _req_pos("v_ll_v", v_ll_v)
    z_pct = (
        _req_pos("pct_z", pct_z)
        if pct_z is not None
        else STANDARD_3PH_TRANSFORMER_IMPEDANCE_PCT.get(s_kva, 5.75)
    )
    if z_pct < 0.5:
        raise ValueError(f"pct_z={z_pct} looks like per-unit decimal instead of percentage (e.g. 5.75 for 5.75%)")
    lf = _req_pos("load_frac", load_frac, allow_zero=True)
    p0 = _req_pos("p0_kw", p0_kw, allow_zero=True)
    pk = _req_pos("pk_kw", pk_kw, allow_zero=True)

    sec_fla = (s_kva * 1000.0) / (math.sqrt(3.0) * v_ll)
    i_sc_a = sec_fla / (z_pct / 100.0)
    copper_loss_kw = pk * (lf**2)
    total_loss_kw = p0 + copper_loss_kw

    qc_kvar: float | None = None
    if pf_initial is not None and pf_target is not None and load_kw is not None:
        pf1 = _req_pos("pf_initial", pf_initial)
        pf2 = _req_pos("pf_target", pf_target)
        if not (0.0 < pf1 <= 1.0 and 0.0 < pf2 <= 1.0):
            raise ValueError("Power factors must be in (0, 1]")
        if pf2 < pf1:
            raise ValueError("pf_target must be >= pf_initial for capacitor PF correction")
        p_load = _req_pos("load_kw", load_kw)
        qc_kvar = p_load * (math.tan(math.acos(pf1)) - math.tan(math.acos(pf2)))

    return {
        "kva": s_kva,
        "v_ll_v": v_ll,
        "pct_z": z_pct,
        "secondary_fla_a": sec_fla,
        "short_circuit_current_a": i_sc_a,
        "short_circuit_current_ka": i_sc_a / 1000.0,
        "core_loss_kw": p0,
        "copper_loss_kw": copper_loss_kw,
        "total_loss_kw": total_loss_kw,
        "capacitor_kvar_required": qc_kvar,
    }


def classify_nfpa70e_arc_flash_ppe(
    incident_energy: float,
    *,
    unit: str = "cal/cm2",
) -> dict[str, Any]:
    """Classify NFPA 70E Arc Flash PPE Category (1-4) with automatic J/cm^2 -> cal/cm^2 conversion (E-10)."""
    val = _req_pos("incident_energy", incident_energy, allow_zero=True)
    u = unit.strip().lower().replace(" ", "")
    if u in ("cal/cm2", "cal/cm^2", "cal"):
        cal = val
    elif u in ("j/cm2", "j/cm^2", "j"):
        cal = val / 4.184
    else:
        raise ValueError(f"Unsupported unit {unit!r}; use 'cal/cm2' or 'j/cm2'")

    cat = "NO_LIVE_WORK_OVER_40_CAL"
    for lim, label in NFPA_70E_PPE_CATEGORIES:
        if cal <= lim + 1e-9:
            cat = label
            break
    return {
        "incident_energy_cal_cm2": cal,
        "incident_energy_j_cm2": cal * 4.184,
        "ppe_category": cat,
        "energized_work_permitted": cat != "NO_LIVE_WORK_OVER_40_CAL",
    }


def ieee80_tolerable_touch_step_v(
    rho_s_ohm_m: float,
    cs: float,
    fault_duration_s: float,
    *,
    weight_kg: int = 50,
    actual_touch_v: float | None = None,
    actual_step_v: float | None = None,
) -> dict[str, Any]:
    """Compute IEEE 80 tolerable touch & step voltages for 50 kg (0.116) or 70 kg (0.157) body weight (E-11)."""
    rho_s = _req_pos("rho_s_ohm_m", rho_s_ohm_m, allow_zero=True)
    cs_v = _req_pos("cs", cs)
    t_s = _req_pos("fault_duration_s", fault_duration_s)
    if weight_kg == 50:
        k_body = 0.116
    elif weight_kg == 70:
        k_body = 0.157
    else:
        raise ValueError(f"weight_kg must be 50 or 70 per IEEE 80, got {weight_kg}")

    ib = k_body / math.sqrt(t_s)
    e_touch = (1000.0 + 1.5 * cs_v * rho_s) * ib
    e_step = (1000.0 + 6.0 * cs_v * rho_s) * ib
    touch_ok = True if actual_touch_v is None else (_req_pos("actual_touch_v", actual_touch_v, allow_zero=True) <= e_touch + 1e-9)
    step_ok = True if actual_step_v is None else (_req_pos("actual_step_v", actual_step_v, allow_zero=True) <= e_step + 1e-9)
    return {
        "weight_kg": weight_kg,
        "tolerable_touch_v": e_touch,
        "tolerable_step_v": e_step,
        "touch_ok": touch_ok,
        "step_ok": step_ok,
        "passes": bool(touch_ok and step_ok),
    }


def size_nfpa110_generator_and_fuel(
    load_kw: float,
    *,
    pf: float = 0.8,
    class_hours: float = 24.0,
    dead_vol_pct: float = 10.0,
    tank_capacity_gal: float | None = None,
    transfer_sec: float = 10.0,
    level: int = 1,
) -> dict[str, Any]:
    """Size NFPA 110 standby generator kVA and diesel fuel tank accounting for dead volume (Table E-12)."""
    kw = _req_pos("load_kw", load_kw)
    pf_v = _req_pos("pf", pf)
    if pf_v > 1.0:
        raise ValueError(f"pf must be in (0, 1], got {pf_v}")
    hrs = _req_pos("class_hours", class_hours)
    dead = _req_pos("dead_vol_pct", dead_vol_pct, allow_zero=True)
    if dead >= 50.0:
        raise ValueError(f"dead_vol_pct unrealistically large: {dead}")
    t_sec = _req_pos("transfer_sec", transfer_sec, allow_zero=True)

    kva_req = kw / pf_v
    gal_per_hr = _interp_table([(r[0], r[4]) for r in DIESEL_GEN_FUEL_GAL_HR], kw)
    if kw > DIESEL_GEN_FUEL_GAL_HR[-1][0]:
        gal_per_hr = (DIESEL_GEN_FUEL_GAL_HR[-1][4] / DIESEL_GEN_FUEL_GAL_HR[-1][0]) * kw
    usable_gal_needed = gal_per_hr * hrs
    gross_tank_gal_needed = usable_gal_needed / (1.0 - dead / 100.0)
    tank_ok = True if tank_capacity_gal is None else (_req_pos("tank_capacity_gal", tank_capacity_gal) >= gross_tank_gal_needed - 1e-9)
    type10_ok = t_sec <= 10.0 + 1e-9 if level == 1 else True

    return {
        "load_kw": kw,
        "required_kva": kva_req,
        "fuel_rate_gal_hr": gal_per_hr,
        "usable_fuel_gal_needed": usable_gal_needed,
        "gross_tank_gal_needed": gross_tank_gal_needed,
        "tank_ok": tank_ok,
        "type10_transfer_ok": type10_ok,
        "passes": bool(tank_ok and type10_ok),
    }


def audit_csi_div26_structure(
    section_text: str,
    *,
    expected_sections: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Audit CSI MasterFormat Division 26 text for Part 1/2/3 structure & section cross-references (E-12)."""
    text = section_text or ""
    has_p1 = bool(re.search(r"PART\s*1\b.*GENERAL", text, re.I))
    has_p2 = bool(re.search(r"PART\s*2\b.*PRODUCTS?", text, re.I))
    has_p3 = bool(re.search(r"PART\s*3\b.*EXECUTION", text, re.I))
    missing_sections: list[str] = []
    if expected_sections:
        for sec in expected_sections:
            norm = re.sub(r"\s+", r"\\s*", sec.strip())
            if not re.search(norm, text, re.I):
                missing_sections.append(sec)
    passes = has_p1 and has_p2 and has_p3 and not missing_sections
    return {
        "has_part1_general": has_p1,
        "has_part2_products": has_p2,
        "has_part3_execution": has_p3,
        "missing_sections": missing_sections,
        "passes": passes,
    }


# ============================================================================
# 3. CIVIL & GEOTECHNICAL ENGINEERING (Tables C-2 .. C-9)
# ============================================================================

MANNING_N_TABLE: dict[str, tuple[float, float]] = {
    "pvc": (0.009, 0.011),
    "concrete_finished": (0.012, 0.015),
    "concrete_rough": (0.014, 0.018),
    "cmp": (0.022, 0.030),
    "earth_straight": (0.020, 0.030),
    "natural_stream": (0.030, 0.050),
}

RATIONAL_C_TABLE: dict[str, tuple[float, float]] = {
    "pavement": (0.70, 0.95),
    "roof": (0.75, 0.95),
    "commercial": (0.70, 0.90),
    "urban_residential": (0.50, 0.70),
    "suburban_residential": (0.30, 0.50),
    "lawn_flat_sandy": (0.05, 0.10),
    "lawn_steep_heavy": (0.20, 0.40),
}

# Table C-3: Terzaghi Bearing Capacity Factors (phi_deg -> (Nc, Nq, Ngamma))
TERZAGHI_BEARING_FACTORS: tuple[tuple[float, float, float, float], ...] = (
    (0.0, 5.70, 1.00, 0.00),
    (5.0, 7.34, 1.64, 0.14),
    (10.0, 9.61, 2.69, 0.56),
    (15.0, 12.86, 4.45, 1.52),
    (20.0, 17.69, 7.44, 3.64),
    (25.0, 25.13, 12.72, 8.34),
    (30.0, 37.16, 22.46, 19.13),
    (35.0, 57.75, 41.44, 45.41),
    (40.0, 95.66, 81.27, 115.31),
    (45.0, 172.29, 173.28, 325.34),
)

# Table C-5: NRCS SCS Curve Number (AMC II)
SCS_CN_TABLE: dict[str, dict[str, int]] = {
    "paved": {"A": 98, "B": 98, "C": 98, "D": 98},
    "gravel": {"A": 76, "B": 85, "C": 89, "D": 91},
    "dirt": {"A": 72, "B": 82, "C": 87, "D": 89},
    "lawn_good": {"A": 39, "B": 61, "C": 74, "D": 80},
    "lawn_fair": {"A": 49, "B": 69, "C": 79, "D": 84},
    "lawn_poor": {"A": 68, "B": 79, "C": 86, "D": 89},
    "residential_1_4_acre": {"A": 61, "B": 75, "C": 83, "D": 87},
    "woods_good": {"A": 30, "B": 55, "C": 70, "D": 77},
}

# Table C-7: USCS Permeability k (cm/s) ranges (min, max)
USCS_PERMEABILITY_CM_S: dict[str, tuple[float, float]] = {
    "GW": (1.0e-2, 1.0),
    "GP": (1.0e-2, 1.0),
    "GM": (1.0e-5, 1.0e-3),
    "GC": (1.0e-5, 1.0e-3),
    "SW": (1.0e-4, 1.0e-1),
    "SP": (1.0e-4, 1.0e-1),
    "SM": (1.0e-7, 1.0e-5),
    "SC": (1.0e-7, 1.0e-5),
    "ML": (1.0e-9, 1.0e-4),
    "MH": (1.0e-9, 1.0e-4),
    "CL": (1.0e-11, 1.0e-7),
    "CH": (1.0e-11, 1.0e-7),
}

# Table C-8: Ten States Standards Sanitary Sewer Minimum Slopes (%, n=0.013, V>=2.0 fps)
TEN_STATES_MIN_SLOPE_PCT: dict[int, float] = {
    8: 0.40,
    10: 0.28,
    12: 0.22,
    14: 0.17,
    15: 0.15,
    16: 0.14,
    18: 0.12,
    21: 0.10,
    24: 0.08,
    27: 0.067,
    30: 0.058,
    33: 0.052,
    36: 0.046,
}


def manning_open_channel_flow(
    n: float,
    area: float,
    wetted_perimeter: float,
    slope: float,
    *,
    unit: str = "US",
) -> dict[str, float]:
    """Compute open-channel velocity & discharge via Manning's equation with US (1.486) vs SI (1.0) guard (C-2)."""
    n_v = _req_pos("n", n)
    a_v = _req_pos("area", area)
    p_v = _req_pos("wetted_perimeter", wetted_perimeter)
    s_v = _req_pos("slope", slope)
    u = unit.strip().upper()
    if u == "US":
        k_unit = 1.486
    elif u == "SI":
        k_unit = 1.0
    else:
        raise ValueError(f"unit must be 'US' or 'SI', got {unit!r}")
    r_h = a_v / p_v
    vel = (k_unit / n_v) * (r_h ** (2.0 / 3.0)) * math.sqrt(s_v)
    return {
        "hydraulic_radius": r_h,
        "velocity": vel,
        "discharge": vel * a_v,
        "unit_constant": k_unit,
    }


def check_ten_states_min_slope(pipe_dia_in: int, slope_ft_per_ft: float) -> dict[str, Any]:
    """Verify gravity sanitary sewer minimum slope per Ten States Standards (n=0.013, V>=2.0 fps) (Table C-8)."""
    d = int(pipe_dia_in)
    if d not in TEN_STATES_MIN_SLOPE_PCT:
        raise KeyError(f"Pipe size {d} in not in Ten States table {sorted(TEN_STATES_MIN_SLOPE_PCT)}")
    s_actual = _req_pos("slope_ft_per_ft", slope_ft_per_ft)
    min_pct = TEN_STATES_MIN_SLOPE_PCT[d]
    min_s = min_pct / 100.0
    d_ft = d / 12.0
    area_ft2 = math.pi * (d_ft**2) / 4.0
    pw_ft = math.pi * d_ft
    hyd = manning_open_channel_flow(0.013, area_ft2, pw_ft, s_actual, unit="US")
    return {
        "pipe_dia_in": d,
        "min_slope_pct": min_pct,
        "min_slope_ft_per_ft": min_s,
        "actual_slope_pct": s_actual * 100.0,
        "full_flow_velocity_fps": hyd["velocity"],
        "full_flow_cfs": hyd["discharge"],
        "passes": s_actual >= min_s - 1e-12,
    }


def rational_peak_runoff(
    c_or_subareas: float | Sequence[tuple[float, float]],
    intensity: float,
    area: float | None = None,
    *,
    unit: str = "US",
) -> dict[str, float]:
    """Compute Rational Method peak runoff Q=CiA (US: cfs, in/hr, acres) or Q=CiA/360 (SI: m^3/s, mm/hr, ha) (C-2)."""
    i_v = _req_pos("intensity", intensity, allow_zero=True)
    if isinstance(c_or_subareas, (int, float)):
        c_eff = _req_pos("c", float(c_or_subareas))
        if c_eff > 1.0:
            raise ValueError(f"Runoff coefficient C must be <= 1.0, got {c_eff}")
        if area is None:
            raise ValueError("area is required when c_or_subareas is a scalar")
        a_tot = _req_pos("area", area)
    else:
        if not c_or_subareas:
            raise ValueError("subareas cannot be empty")
        a_tot = 0.0
        ca_sum = 0.0
        for c_i, a_i in c_or_subareas:
            ci = _req_pos("c_i", c_i)
            ai = _req_pos("a_i", a_i)
            if ci > 1.0:
                raise ValueError(f"Runoff coefficient must be <= 1.0, got {ci}")
            a_tot += ai
            ca_sum += ci * ai
        c_eff = ca_sum / a_tot

    u = unit.strip().upper()
    if u == "US":
        q = c_eff * i_v * a_tot
    elif u == "SI":
        q = (c_eff * i_v * a_tot) / 360.0
    else:
        raise ValueError(f"unit must be 'US' or 'SI', got {unit!r}")
    return {"weighted_c": c_eff, "total_area": a_tot, "peak_runoff": q}


def scs_cn_runoff_depth_in(
    rainfall_in: float,
    cn: float,
    *,
    ia_ratio: float = 0.2,
) -> dict[str, float]:
    """Compute NRCS (SCS) runoff depth Q = (P - Ia)^2 / (P - Ia + S) with Q=0 when P <= Ia (Table C-5)."""
    p = _req_pos("rainfall_in", rainfall_in, allow_zero=True)
    cn_v = _req_pos("cn", cn)
    if cn_v > 100.0:
        raise ValueError(f"CN must be in (0, 100], got {cn_v}")
    s_in = (1000.0 / cn_v) - 10.0
    ia_in = _req_pos("ia_ratio", ia_ratio, allow_zero=True) * s_in
    if p <= ia_in:
        q_in = 0.0
    else:
        q_in = ((p - ia_in) ** 2) / (p - ia_in + s_in)
    return {"cn": cn_v, "s_in": s_in, "ia_in": ia_in, "runoff_depth_in": q_in}


def bearing_capacity_terzaghi_meyerhof(
    c: float,
    phi_deg: float,
    gamma: float,
    df: float,
    b: float,
    *,
    method: str = "meyerhof",
    shape: str = "strip",
    length: float | None = None,
    gwt_depth: float | None = None,
    gamma_sat: float | None = None,
    gamma_w: float = 62.4,
) -> dict[str, float]:
    """Compute shallow footing ultimate bearing capacity q_u with GWT effective-weight correction (Table C-3)."""
    c_v = _req_pos("c", c, allow_zero=True)
    phi = _req_pos("phi_deg", phi_deg, allow_zero=True)
    if phi > 45.0:
        raise ValueError(f"phi_deg must be in [0, 45], got {phi}")
    gam = _req_pos("gamma", gamma)
    df_v = _req_pos("df", df, allow_zero=True)
    b_v = _req_pos("b", b)
    gw = _req_pos("gamma_w", gamma_w)
    g_sat = _req_pos("gamma_sat", gamma_sat) if gamma_sat is not None else gam
    g_sub = max(1e-6, g_sat - gw)

    # Effective overburden q_eff at footing base and effective gamma_b in zone [Df, Df + B]
    if gwt_depth is None:
        q_eff = gam * df_v
        gamma_eff_b = gam
    else:
        zw = _req_pos("gwt_depth", gwt_depth, allow_zero=True)
        if zw <= df_v:
            q_eff = gam * zw + g_sub * (df_v - zw)
            gamma_eff_b = g_sub
        elif zw < df_v + b_v:
            q_eff = gam * df_v
            d_below = zw - df_v
            gamma_eff_b = g_sub + (d_below / b_v) * (gam - g_sub)
        else:
            q_eff = gam * df_v
            gamma_eff_b = gam

    m = method.strip().lower()
    sh = shape.strip().lower()
    phi_r = math.radians(phi)
    ka = math.tan(math.radians(45.0 - phi / 2.0)) ** 2
    kp = 1.0 / ka

    if m == "terzaghi":
        nc = _interp_table([(r[0], r[1]) for r in TERZAGHI_BEARING_FACTORS], phi)
        nq = _interp_table([(r[0], r[2]) for r in TERZAGHI_BEARING_FACTORS], phi)
        ng = _interp_table([(r[0], r[3]) for r in TERZAGHI_BEARING_FACTORS], phi)
        sc = 1.3 if sh in ("square", "circle") else 1.0
        sg = 0.8 if sh == "square" else (0.6 if sh == "circle" else 1.0)
        q_u = c_v * nc * sc + q_eff * nq + 0.5 * gamma_eff_b * b_v * ng * sg
    elif m == "meyerhof":
        if phi == 0.0:
            nq = 1.0
            nc = math.pi + 2.0
            ng = 0.0
        else:
            nq = math.exp(math.pi * math.tan(phi_r)) * (math.tan(math.radians(45.0 + phi / 2.0)) ** 2)
            nc = (nq - 1.0) / math.tan(phi_r)
            ng = (nq - 1.0) * math.tan(1.4 * phi_r)
        bl_ratio = 0.0 if sh == "strip" else (1.0 if sh in ("square", "circle") else (b_v / _req_pos("length", length or b_v)))
        sc = 1.0 + 0.2 * kp * bl_ratio
        sq = 1.0 + 0.1 * kp * bl_ratio if phi > 10.0 else 1.0
        sg = sq
        dc = 1.0 + 0.2 * math.sqrt(kp) * (df_v / b_v)
        dq = 1.0 + 0.1 * math.sqrt(kp) * (df_v / b_v) if phi > 10.0 else 1.0
        dg = dq
        q_u = c_v * nc * sc * dc + q_eff * nq * sq * dq + 0.5 * gamma_eff_b * b_v * ng * sg * dg
    else:
        raise ValueError(f"method must be 'terzaghi' or 'meyerhof', got {method!r}")

    return {
        "nc": nc,
        "nq": nq,
        "ngamma": ng,
        "rankine_ka": ka,
        "rankine_kp": kp,
        "q_eff_overburden": q_eff,
        "gamma_eff_below_base": gamma_eff_b,
        "q_ultimate": q_u,
    }


def verify_retaining_wall_external_stability(
    sum_v: float,
    sum_mr: float,
    sum_mo: float,
    p_ah: float,
    base_b: float,
    q_u: float,
    *,
    mu_base: float = 0.45,
    c_a: float = 0.0,
    p_p: float = 0.0,
    min_fs_ot: float = 1.5,
    min_fs_sl: float = 1.5,
    min_fs_bc: float = 2.5,
) -> dict[str, Any]:
    """Verify retaining wall overturning, sliding, bearing, and middle-third eccentricity (Table C-4)."""
    v = _req_pos("sum_v", sum_v)
    mr = _req_pos("sum_mr", sum_mr)
    mo = _req_pos("sum_mo", sum_mo)
    pah = _req_pos("p_ah", p_ah)
    b = _req_pos("base_b", base_b)
    qu = _req_pos("q_u", q_u)

    fs_ot = mr / mo
    fs_sl = (v * _req_pos("mu_base", mu_base, allow_zero=True) + b * _req_pos("c_a", c_a, allow_zero=True) + _req_pos("p_p", p_p, allow_zero=True)) / pah
    x_bar = (mr - mo) / v
    ecc = (b / 2.0) - x_bar
    middle_third_ok = abs(ecc) <= (b / 6.0) + 1e-9

    if middle_third_ok:
        q_max = (v / b) * (1.0 + 6.0 * abs(ecc) / b)
        q_min = (v / b) * (1.0 - 6.0 * abs(ecc) / b)
    else:
        # Cracked base triangular pressure distribution when e > B/6
        eff_len = 3.0 * (b / 2.0 - abs(ecc))
        q_max = (2.0 * v / eff_len) if eff_len > 0 else math.inf
        q_min = 0.0

    fs_bc = qu / q_max if q_max > 0 else math.inf
    ot_ok = fs_ot >= min_fs_ot - 1e-9
    sl_ok = fs_sl >= min_fs_sl - 1e-9
    bc_ok = fs_bc >= min_fs_bc - 1e-9
    return {
        "fs_overturning": fs_ot,
        "fs_sliding": fs_sl,
        "fs_bearing": fs_bc,
        "eccentricity": ecc,
        "b_over_6": b / 6.0,
        "middle_third_ok": middle_third_ok,
        "q_max": q_max,
        "q_min": q_min,
        "overturning_ok": ot_ok,
        "sliding_ok": sl_ok,
        "bearing_ok": bc_ok,
        "passes": bool(ot_ok and sl_ok and bc_ok and middle_third_ok),
    }


def classify_spt_and_uscs_permeability(
    *,
    spt_n: float | None = None,
    soil_kind: str = "sand",
    uscs_symbol: str | None = None,
) -> dict[str, Any]:
    """Classify SPT N-value consistency/compactness & USCS hydraulic conductivity range (Tables C-6/C-7)."""
    out: dict[str, Any] = {}
    if spt_n is not None:
        n = _req_pos("spt_n", spt_n, allow_zero=True)
        sk = soil_kind.strip().lower()
        if sk in ("clay", "cohesive"):
            if n < 2:
                out.update({"consistency": "very_soft", "qu_kpa_range": (0.0, 25.0)})
            elif n < 4:
                out.update({"consistency": "soft", "qu_kpa_range": (25.0, 50.0)})
            elif n < 8:
                out.update({"consistency": "medium", "qu_kpa_range": (50.0, 100.0)})
            elif n < 15:
                out.update({"consistency": "stiff", "qu_kpa_range": (100.0, 200.0)})
            elif n <= 30:
                out.update({"consistency": "very_stiff", "qu_kpa_range": (200.0, 400.0)})
            else:
                out.update({"consistency": "hard", "qu_kpa_range": (400.0, math.inf)})
        else:
            if n < 4:
                out.update({"compactness": "very_loose", "dr_pct_range": (0.0, 15.0), "phi_deg_range": (25.0, 28.0)})
            elif n < 10:
                out.update({"compactness": "loose", "dr_pct_range": (15.0, 35.0), "phi_deg_range": (28.0, 30.0)})
            elif n < 30:
                out.update({"compactness": "medium_dense", "dr_pct_range": (35.0, 65.0), "phi_deg_range": (30.0, 36.0)})
            elif n <= 50:
                out.update({"compactness": "dense", "dr_pct_range": (65.0, 85.0), "phi_deg_range": (36.0, 41.0)})
            else:
                out.update({"compactness": "very_dense", "dr_pct_range": (85.0, 100.0), "phi_deg_range": (41.0, 45.0)})
    if uscs_symbol is not None:
        sym = uscs_symbol.strip().upper()
        if sym not in USCS_PERMEABILITY_CM_S:
            raise KeyError(f"Unknown USCS symbol {uscs_symbol!r}")
        k_lo, k_hi = USCS_PERMEABILITY_CM_S[sym]
        out["uscs_symbol"] = sym
        out["k_cm_s_range"] = (k_lo, k_hi)
        out["k_ft_day_range"] = (k_lo * 2834.65, k_hi * 2834.65)
    return out


def pile_capacity_alpha_beta_and_group(
    *,
    soil_kind: str,
    pile_dia_ft: float,
    embed_ft: float,
    cu_psf: float | None = None,
    alpha: float = 0.5,
    gamma_eff_pcf: float | None = None,
    beta: float = 0.4,
    critical_depth_diameters: float = 15.0,
    end_bearing_psf: float = 0.0,
    n_rows: int = 1,
    n_cols: int = 1,
    spacing_ft: float | None = None,
    total_settlement_in: float | None = None,
    diff_settlement_in: float | None = None,
) -> dict[str, Any]:
    """Compute single-pile axial capacity (alpha clay / beta sand), Converse-Labarre efficiency, & settlement check (C-9)."""
    d = _req_pos("pile_dia_ft", pile_dia_ft)
    l_emb = _req_pos("embed_ft", embed_ft)
    perim = math.pi * d
    area_b = math.pi * (d**2) / 4.0
    sk = soil_kind.strip().lower()

    if sk in ("clay", "cohesive"):
        cu = _req_pos("cu_psf", cu_psf if cu_psf is not None else 0.0)
        q_s = _req_pos("alpha", alpha) * cu * perim * l_emb
    elif sk in ("sand", "cohesionless"):
        g_eff = _req_pos("gamma_eff_pcf", gamma_eff_pcf if gamma_eff_pcf is not None else 0.0)
        b_fac = _req_pos("beta", beta)
        z_crit = _req_pos("critical_depth_diameters", critical_depth_diameters) * d
        if l_emb <= z_crit:
            avg_sigma = 0.5 * g_eff * l_emb
            q_s = b_fac * avg_sigma * perim * l_emb
        else:
            q_s_upper = b_fac * (0.5 * g_eff * z_crit) * perim * z_crit
            q_s_lower = b_fac * (g_eff * z_crit) * perim * (l_emb - z_crit)
            q_s = q_s_upper + q_s_lower
    else:
        raise ValueError(f"soil_kind must be 'clay' or 'sand', got {soil_kind!r}")

    q_b = _req_pos("end_bearing_psf", end_bearing_psf, allow_zero=True) * area_b
    q_single_kip = (q_s + q_b) / 1000.0

    m = max(1, int(n_cols))
    n = max(1, int(n_rows))
    if m * n == 1:
        eta_g = 1.0
        theta_deg = 0.0
    else:
        sp = _req_pos("spacing_ft", spacing_ft if spacing_ft is not None else 3.0 * d)
        # Converse-Labarre strictly uses theta in DEGREES matching 90 deg denominator
        theta_deg = math.degrees(math.atan(d / sp))
        eta_g = 1.0 - theta_deg * (((n - 1) * m + (m - 1) * n) / (90.0 * m * n))

    q_group_kip = eta_g * (m * n) * q_single_kip
    tot_ok = True if total_settlement_in is None else (_req_pos("total_settlement_in", total_settlement_in, allow_zero=True) <= 1.0 + 1e-9)
    diff_ok = True if diff_settlement_in is None else (_req_pos("diff_settlement_in", diff_settlement_in, allow_zero=True) <= 0.5 + 1e-9)
    return {
        "q_shaft_kip": q_s / 1000.0,
        "q_base_kip": q_b / 1000.0,
        "q_single_ult_kip": q_single_kip,
        "theta_deg": theta_deg,
        "group_efficiency": eta_g,
        "q_group_ult_kip": q_group_kip,
        "total_settlement_ok": tot_ok,
        "diff_settlement_ok": diff_ok,
        "passes": bool(tot_ok and diff_ok),
    }


def audit_estimate_rounding_and_provenance(
    line_items: Sequence[dict[str, Any]],
    reported_subtotal: float,
    reported_bond_total: float,
    *,
    round_up_increment: float | None = None,
    require_source_sheet: bool = True,
) -> dict[str, Any]:
    """Verify engineer's estimate arithmetic subtotal, ceiling rounding rule, and sheet provenance (C-1/C-8)."""
    computed_sub = 0.0
    missing_sources: list[str] = []
    for idx, item in enumerate(line_items):
        qty = _req_pos(f"item[{idx}].qty", item["qty"], allow_zero=True)
        unit_price = _req_pos(f"item[{idx}].unit_price", item["unit_price"], allow_zero=True)
        computed_sub += qty * unit_price
        if require_source_sheet and not str(item.get("source_sheet") or "").strip():
            missing_sources.append(str(item.get("id") or f"ROW-{idx + 1}"))

    sub_ok = abs(computed_sub - float(reported_subtotal)) <= max(0.01, 1e-6 * computed_sub)
    if round_up_increment is not None and round_up_increment > 0:
        inc = float(round_up_increment)
        expected_bond = math.ceil((computed_sub - 1e-9) / inc) * inc
    else:
        expected_bond = computed_sub
    bond_ok = abs(expected_bond - float(reported_bond_total)) <= 0.01
    return {
        "computed_subtotal": computed_sub,
        "expected_bond_total": expected_bond,
        "subtotal_ok": sub_ok,
        "bond_rounding_ok": bond_ok,
        "missing_source_sheets": missing_sources,
        "passes": bool(sub_ok and bond_ok and not missing_sources),
    }


# ============================================================================
# 4. STRUCTURAL ENGINEERING (Tables S-2 .. S-11)
# ============================================================================

# Table S-2: ASCE 7-22 Risk Category Importance Factors
ASCE7_IMPORTANCE_FACTORS: dict[str, dict[str, float]] = {
    "I": {"Ie": 1.00, "Is": 0.80, "Ii": 0.80, "Iw": 1.00},
    "II": {"Ie": 1.00, "Is": 1.00, "Ii": 1.00, "Iw": 1.00},
    "III": {"Ie": 1.25, "Is": 1.10, "Ii": 1.15, "Iw": 1.00},
    "IV": {"Ie": 1.50, "Is": 1.20, "Ii": 1.25, "Iw": 1.00},
}

# Table S-3: AISC 360-22 High-Strength Bolt Nominal Strengths (ksi)
AISC_BOLT_GROUP_STRENGTH_KSI: dict[str, dict[str, float]] = {
    "A": {"fnt": 90.0, "fnv_n": 54.0, "fnv_x": 68.0},
    "B": {"fnt": 113.0, "fnv_n": 68.0, "fnv_x": 84.0},
}

# Table S-4: ACI 318 Rebar Properties (#3 .. #11)
ACI_REBAR_TABLE: dict[str, dict[str, float]] = {
    "#3": {"dia_in": 0.375, "area_in2": 0.11, "wt_plf": 0.376},
    "#4": {"dia_in": 0.500, "area_in2": 0.20, "wt_plf": 0.668},
    "#5": {"dia_in": 0.625, "area_in2": 0.31, "wt_plf": 1.043},
    "#6": {"dia_in": 0.750, "area_in2": 0.44, "wt_plf": 1.502},
    "#7": {"dia_in": 0.875, "area_in2": 0.60, "wt_plf": 2.044},
    "#8": {"dia_in": 1.000, "area_in2": 0.79, "wt_plf": 2.670},
    "#9": {"dia_in": 1.128, "area_in2": 1.00, "wt_plf": 3.400},
    "#10": {"dia_in": 1.270, "area_in2": 1.27, "wt_plf": 4.303},
    "#11": {"dia_in": 1.410, "area_in2": 1.56, "wt_plf": 5.313},
}

# Table S-6: ASCE 7-22 Table 12.2-1 Seismic Force-Resisting Systems
ASCE7_SEISMIC_SYSTEMS: dict[str, dict[str, Any]] = {
    "steel_smf": {"R": 8.0, "Omega0": 3.0, "Cd": 5.5, "sdc_d_limit_ft": math.inf},
    "steel_imf": {"R": 4.5, "Omega0": 3.0, "Cd": 4.0, "sdc_d_limit_ft": 35.0},
    "steel_omf": {"R": 3.5, "Omega0": 3.0, "Cd": 3.0, "sdc_d_limit_ft": 35.0},
    "steel_scbf": {"R": 6.0, "Omega0": 2.0, "Cd": 5.0, "sdc_d_limit_ft": 160.0},
    "steel_ocbf": {"R": 3.25, "Omega0": 2.0, "Cd": 3.25, "sdc_d_limit_ft": 35.0},
    "steel_ebf": {"R": 8.0, "Omega0": 2.0, "Cd": 4.0, "sdc_d_limit_ft": math.inf},
    "steel_brbf": {"R": 8.0, "Omega0": 2.5, "Cd": 5.0, "sdc_d_limit_ft": math.inf},
    "steel_spsw": {"R": 8.0, "Omega0": 2.5, "Cd": 6.5, "sdc_d_limit_ft": math.inf},
    "special_rc_shear_wall": {"R": 6.0, "Omega0": 2.5, "Cd": 5.0, "sdc_d_limit_ft": math.inf},
    "ordinary_rc_shear_wall": {"R": 5.0, "Omega0": 2.5, "Cd": 4.5, "sdc_d_limit_ft": 0.0},
}

# Table S-7: ASTM Structural Steel Grades (Fy, Fu in ksi)
ASTM_STEEL_GRADES_KSI: dict[str, dict[str, float]] = {
    "A36": {"fy": 36.0, "fu": 58.0},
    "A992": {"fy": 50.0, "fu": 65.0},
    "A572_GR42": {"fy": 42.0, "fu": 60.0},
    "A572_GR50": {"fy": 50.0, "fu": 65.0},
    "A572_GR60": {"fy": 60.0, "fu": 75.0},
    "A500_GRB_SHAPED": {"fy": 46.0, "fu": 58.0},
    "A500_GRC_SHAPED": {"fy": 50.0, "fu": 62.0},
    "A500_GRB_ROUND": {"fy": 42.0, "fu": 58.0},
    "A500_GRC_ROUND": {"fy": 46.0, "fu": 62.0},
}

# Table S-8: ASCE 7-22 Table 26.10-1 Kz (z_ft, Exp B, Exp C, Exp D)
ASCE7_WIND_KZ_TABLE: tuple[tuple[float, float, float, float], ...] = (
    (15.0, 0.57, 0.85, 1.03),
    (20.0, 0.62, 0.90, 1.08),
    (25.0, 0.66, 0.94, 1.12),
    (30.0, 0.70, 0.98, 1.16),
    (40.0, 0.74, 1.04, 1.22),
    (50.0, 0.79, 1.09, 1.27),
    (60.0, 0.83, 1.13, 1.31),
    (70.0, 0.86, 1.17, 1.34),
    (80.0, 0.90, 1.21, 1.38),
    (90.0, 0.92, 1.24, 1.40),
    (100.0, 0.95, 1.26, 1.43),
    (120.0, 1.00, 1.31, 1.48),
)

ASCE7_WIND_KD_TABLE: dict[str, float] = {
    "building_mwfrs": 0.85,
    "building_cc": 0.85,
    "arched_roof": 0.85,
    "rooftop_equipment": 0.85,
    "square_tank": 0.90,
    "hexagonal_tank": 0.95,
    "round_tank": 1.00,
}

ASCE7_WIND_GCPI_TABLE: dict[str, tuple[float, float]] = {
    "enclosed": (0.18, -0.18),
    "partially_enclosed": (0.55, -0.55),
    "partially_open": (0.18, -0.18),
    "open": (0.0, 0.0),
}

# Table S-10: AISC Minimum Edge Distances (Table J3.4) & Column Effective Length K (C-A-7.1)
AISC_MIN_EDGE_DISTANCE_IN: dict[float, float] = {
    0.500: 0.750,
    0.625: 0.875,
    0.750: 1.000,
    0.875: 1.125,
    1.000: 1.250,
    1.125: 1.500,
    1.250: 1.625,
}

AISC_COLUMN_K_TABLE: dict[str, dict[str, float]] = {
    "pinned_pinned_braced": {"theoretical": 1.0, "recommended": 1.0},
    "fixed_fixed_braced": {"theoretical": 0.5, "recommended": 0.65},
    "fixed_pinned_braced": {"theoretical": 0.7, "recommended": 0.80},
    "fixed_free_sway": {"theoretical": 2.0, "recommended": 2.1},
    "fixed_translation_sway": {"theoretical": 1.0, "recommended": 1.2},
}


def determine_asce7_sdc_and_site_class(
    s_ds: float,
    s_d1: float,
    risk_category: str = "II",
    *,
    s_1: float = 0.0,
    vs30_fps: float | None = None,
    seismic_system: str | None = None,
) -> dict[str, Any]:
    """Determine ASCE 7-22 Seismic Design Category (Tables 11.6-1/2 + S1>=0.75), Site Class, & system check (S-2/S-6/S-9)."""
    rc = risk_category.strip().upper()
    if rc not in ASCE7_IMPORTANCE_FACTORS:
        raise ValueError(f"Unknown risk_category {risk_category!r}")
    sds = _req_pos("s_ds", s_ds, allow_zero=True)
    sd1 = _req_pos("s_d1", s_d1, allow_zero=True)
    s1_val = _req_pos("s_1", s_1, allow_zero=True)

    is_rc4 = rc == "IV"
    if sds < 0.167:
        sdc_sds = "A"
    elif sds < 0.33:
        sdc_sds = "C" if is_rc4 else "B"
    elif sds < 0.50:
        sdc_sds = "D" if is_rc4 else "C"
    else:
        sdc_sds = "D"

    if sd1 < 0.067:
        sdc_sd1 = "A"
    elif sd1 < 0.133:
        sdc_sd1 = "C" if is_rc4 else "B"
    elif sd1 < 0.20:
        sdc_sd1 = "D" if is_rc4 else "C"
    else:
        sdc_sd1 = "D"

    sdc = max(sdc_sds, sdc_sd1)
    if s1_val >= 0.75:
        sdc = "F" if is_rc4 else "E"

    site_class: str | None = None
    if vs30_fps is not None:
        vs = _req_pos("vs30_fps", vs30_fps)
        if vs > 5000.0:
            site_class = "A"
        elif vs > 2500.0:
            site_class = "B"
        elif vs > 1200.0:
            site_class = "C"
        elif vs >= 600.0:
            site_class = "D"
        else:
            site_class = "E"

    sys_info: dict[str, Any] | None = None
    sys_permitted = True
    if seismic_system is not None:
        skey = seismic_system.strip().lower()
        if skey not in ASCE7_SEISMIC_SYSTEMS:
            raise KeyError(f"Unknown seismic_system {seismic_system!r}")
        sys_info = dict(ASCE7_SEISMIC_SYSTEMS[skey])
        if sdc in ("D", "E", "F") and sys_info["sdc_d_limit_ft"] == 0.0:
            sys_permitted = False

    return {
        "risk_category": rc,
        "importance_factors": dict(ASCE7_IMPORTANCE_FACTORS[rc]),
        "sdc_from_sds": sdc_sds,
        "sdc_from_sd1": sdc_sd1,
        "sdc": sdc,
        "site_class": site_class,
        "seismic_system": sys_info,
        "system_permitted_in_sdc": sys_permitted,
        "passes": sys_permitted,
    }


def asce7_wind_velocity_pressure_and_gcpi(
    v_wind: float,
    z_ft: float,
    exposure: str = "C",
    enclosure: str = "enclosed",
    *,
    structure_type: str = "building_mwfrs",
    k_zt: float = 1.0,
    unit: str = "US",
    ch28_low_rise: bool = False,
) -> dict[str, Any]:
    """Compute ASCE 7-22 velocity pressure q_z (0.00256 US vs 0.613 SI), K_z, K_d, and +/- GC_pi (Table S-8)."""
    v = _req_pos("v_wind", v_wind)
    z = _req_pos("z_ft", z_ft, allow_zero=True)
    exp = exposure.strip().upper()
    if exp not in ("B", "C", "D"):
        raise ValueError(f"exposure must be 'B', 'C', or 'D', got {exposure!r}")
    enc = enclosure.strip().lower()
    if enc not in ASCE7_WIND_GCPI_TABLE:
        raise ValueError(f"Unknown enclosure {enclosure!r}")
    st = structure_type.strip().lower()
    if st not in ASCE7_WIND_KD_TABLE:
        raise ValueError(f"Unknown structure_type {structure_type!r}")

    col = {"B": 1, "C": 2, "D": 3}[exp]
    kz = _interp_table([(r[0], r[col]) for r in ASCE7_WIND_KZ_TABLE], max(15.0, z))
    if exp == "B" and ch28_low_rise and z < 30.0:
        kz = 0.70

    kd = ASCE7_WIND_KD_TABLE[st]
    kzt = _req_pos("k_zt", k_zt)
    u = unit.strip().upper()
    if u == "US":
        q_coeff = 0.00256
    elif u == "SI":
        q_coeff = 0.613
    else:
        raise ValueError(f"unit must be 'US' or 'SI', got {unit!r}")

    qz = q_coeff * kz * kzt * (v**2)
    qz_with_kd = qz * kd
    gcpi_pos, gcpi_neg = ASCE7_WIND_GCPI_TABLE[enc]
    return {
        "kz": kz,
        "kd": kd,
        "kzt": kzt,
        "q_coeff": q_coeff,
        "qz_base": qz,
        "qz_with_kd": qz_with_kd,
        "gcpi_positive": gcpi_pos,
        "gcpi_negative": gcpi_neg,
    }


def aisc360_column_compression_and_beam_flexure(
    *,
    steel_grade: str = "A992",
    ag_in2: float,
    rx_in: float,
    ry_in: float,
    kx: float = 1.0,
    ky: float = 1.0,
    lx_ft: float,
    ly_ft: float,
    zx_in3: float | None = None,
    method: str = "LRFD",
    e_ksi: float = 29000.0,
    is_round_hss: bool = False,
) -> dict[str, Any]:
    """Compute AISC 360-22 Ch.E column buckling (governing x/y axis) & Ch.F plastic flexure Mp (S-7/S-10)."""
    gkey = steel_grade.strip().upper().replace(" ", "_")
    if gkey in ("A500_GRB", "A500_GRC"):
        gkey = f"{gkey}_{'ROUND' if is_round_hss else 'SHAPED'}"
    if gkey not in ASTM_STEEL_GRADES_KSI:
        raise KeyError(f"Unknown steel_grade {steel_grade!r}")
    fy = ASTM_STEEL_GRADES_KSI[gkey]["fy"]
    fu = ASTM_STEEL_GRADES_KSI[gkey]["fu"]
    e_val = _req_pos("e_ksi", e_ksi)
    ag = _req_pos("ag_in2", ag_in2)

    kl_r_x = (_req_pos("kx", kx) * _req_pos("lx_ft", lx_ft) * 12.0) / _req_pos("rx_in", rx_in)
    kl_r_y = (_req_pos("ky", ky) * _req_pos("ly_ft", ly_ft) * 12.0) / _req_pos("ry_in", ry_in)
    gov_kl_r = max(kl_r_x, kl_r_y)
    gov_axis = "y" if kl_r_y >= kl_r_x else "x"

    fe = (math.pi**2) * e_val / (gov_kl_r**2)
    slenderness_lim = 4.71 * math.sqrt(e_val / fy)
    if gov_kl_r <= slenderness_lim:
        fcr = (0.658 ** (fy / fe)) * fy
        regime = "inelastic"
    else:
        fcr = 0.877 * fe
        regime = "elastic"

    pn_kip = fcr * ag
    m = method.strip().upper()
    if m == "LRFD":
        p_avail = 0.90 * pn_kip
    elif m == "ASD":
        p_avail = pn_kip / 1.67
    else:
        raise ValueError(f"method must be 'LRFD' or 'ASD', got {method!r}")

    mp_kip_ft: float | None = None
    m_avail_kip_ft: float | None = None
    if zx_in3 is not None:
        zx = _req_pos("zx_in3", zx_in3)
        mp_kip_ft = (fy * zx) / 12.0
        m_avail_kip_ft = (0.90 * mp_kip_ft) if m == "LRFD" else (mp_kip_ft / 1.67)

    return {
        "steel_grade": gkey,
        "fy_ksi": fy,
        "fu_ksi": fu,
        "kl_r_x": kl_r_x,
        "kl_r_y": kl_r_y,
        "governing_kl_r": gov_kl_r,
        "governing_axis": gov_axis,
        "fe_ksi": fe,
        "fcr_ksi": fcr,
        "buckling_regime": regime,
        "pn_kip": pn_kip,
        "p_available_kip": p_avail,
        "mp_kip_ft": mp_kip_ft,
        "m_available_kip_ft": m_avail_kip_ft,
    }


def aisc360_weld_and_hole_edge_check(
    *,
    bolt_dia_in: float | None = None,
    bolt_group: str = "A",
    thread_condition: str = "N",
    edge_dist_in: float | None = None,
    weld_leg_in: float | None = None,
    weld_length_in: float | None = None,
    f_exx_ksi: float = 70.0,
    method: str = "LRFD",
) -> dict[str, Any]:
    """Check AISC 360 bolt Table J3.2/J3.3/J3.4 (Fnv, hole dia, min edge) & Table J2.5 fillet weld (S-3/S-10)."""
    m = method.strip().upper()
    if m not in ("LRFD", "ASD"):
        raise ValueError(f"method must be 'LRFD' or 'ASD', got {method!r}")
    out: dict[str, Any] = {"method": m}
    edge_ok = True

    if bolt_dia_in is not None:
        db = _req_pos("bolt_dia_in", bolt_dia_in)
        grp = bolt_group.strip().upper()
        if grp not in AISC_BOLT_GROUP_STRENGTH_KSI:
            raise ValueError(f"bolt_group must be 'A' or 'B', got {bolt_group!r}")
        tc = thread_condition.strip().upper()
        if tc not in ("N", "X"):
            raise ValueError(f"thread_condition must be 'N' or 'X', got {thread_condition!r}")
        fnv = AISC_BOLT_GROUP_STRENGTH_KSI[grp]["fnv_n" if tc == "N" else "fnv_x"]
        fnt = AISC_BOLT_GROUP_STRENGTH_KSI[grp]["fnt"]
        ab = math.pi * (db**2) / 4.0
        rn_shear = fnv * ab
        r_avail_shear = (0.75 * rn_shear) if m == "LRFD" else (rn_shear / 2.00)
        std_hole = db + (0.0625 if db <= 1.0 + 1e-9 else 0.125)
        min_edge = AISC_MIN_EDGE_DISTANCE_IN.get(round(db, 3), 1.25 * db)
        if edge_dist_in is not None:
            edge_ok = _req_pos("edge_dist_in", edge_dist_in) >= min_edge - 1e-9
        out.update(
            {
                "bolt_dia_in": db,
                "fnv_ksi": fnv,
                "fnt_ksi": fnt,
                "single_bolt_shear_avail_kip": r_avail_shear,
                "std_hole_dia_in": std_hole,
                "min_edge_dist_in": min_edge,
                "edge_dist_ok": edge_ok,
            }
        )

    if weld_leg_in is not None and weld_length_in is not None:
        w = _req_pos("weld_leg_in", weld_leg_in)
        lw = _req_pos("weld_length_in", weld_length_in)
        fexx = _req_pos("f_exx_ksi", f_exx_ksi)
        fnw = 0.60 * fexx
        awe = 0.707 * w * lw
        rn_weld = fnw * awe
        r_avail_weld = (0.75 * rn_weld) if m == "LRFD" else (rn_weld / 2.00)
        out.update(
            {
                "weld_fnw_ksi": fnw,
                "weld_effective_area_in2": awe,
                "weld_rn_kip": rn_weld,
                "weld_available_kip": r_avail_weld,
            }
        )

    out["passes"] = edge_ok
    return out


def aci318_flexure_and_oneway_shear(
    fc_psi: float,
    fy_psi: float,
    b_in: float,
    d_in: float,
    rebar_size: str,
    n_bars: int,
    *,
    cover_in: float | None = None,
    exposure: str = "interior_beam",
    lam: float = 1.0,
) -> dict[str, Any]:
    """Compute ACI 318-19 singly-reinforced flexure (phi*Mn), one-way shear (phi*Vc), & cover check (S-4/S-11).

    Strictly guards against passing ksi instead of psi into sqrt(f'c).
    """
    fc = _req_pos("fc_psi", fc_psi)
    if fc < 1000.0:
        raise ValueError(
            f"fc_psi={fc} is < 1000 psi; ACI 318 formulas require psi (e.g. 4000), not ksi ({fc} ksi -> {fc*1000} psi)!"
        )
    fy = _req_pos("fy_psi", fy_psi)
    if fy < 10000.0:
        raise ValueError(f"fy_psi={fy} looks like ksi; pass psi (e.g. 60000).")
    b = _req_pos("b_in", b_in)
    d = _req_pos("d_in", d_in)
    rkey = rebar_size.strip()
    if not rkey.startswith("#"):
        rkey = f"#{rkey}"
    if rkey not in ACI_REBAR_TABLE:
        raise KeyError(f"Unknown rebar_size {rebar_size!r}")
    nb = int(n_bars)
    if nb < 1:
        raise ValueError("n_bars must be >= 1")

    bar = ACI_REBAR_TABLE[rkey]
    as_in2 = bar["area_in2"] * nb
    beta1 = max(0.65, min(0.85, 0.85 - 0.05 * max(0.0, (fc - 4000.0) / 1000.0)))
    a_in = (as_in2 * fy) / (0.85 * fc * b)
    c_in = a_in / beta1
    eps_t = 0.003 * (d - c_in) / c_in if c_in > 0 else math.inf
    phi_flex = 0.90 if eps_t >= 0.005 else (0.65 if eps_t <= 0.002 else 0.65 + (eps_t - 0.002) * (0.25 / 0.003))
    mn_kip_ft = (as_in2 * fy * (d - 0.5 * a_in)) / 12000.0
    phi_mn_kip_ft = phi_flex * mn_kip_ft

    vc_kip = (2.0 * _req_pos("lam", lam) * math.sqrt(fc) * b * d) / 1000.0
    phi_vc_kip = 0.75 * vc_kip
    ec_psi = 57000.0 * math.sqrt(fc)
    fr_psi = 7.5 * lam * math.sqrt(fc)

    # Minimum cover check (ACI 318 Table 20.5.1.3.1)
    exp = exposure.strip().lower()
    bar_num = int(rkey.lstrip("#"))
    if exp == "cast_against_earth":
        min_cover = 3.0
    elif exp == "exposed_earth_weather":
        min_cover = 2.0 if bar_num >= 6 else 1.5
    elif exp == "interior_slab":
        min_cover = 0.75
    else:
        min_cover = 1.5
    cover_ok = True if cover_in is None else (_req_pos("cover_in", cover_in, allow_zero=True) >= min_cover - 1e-9)

    return {
        "as_in2": as_in2,
        "beta1": beta1,
        "a_in": a_in,
        "epsilon_t": eps_t,
        "phi_flexure": phi_flex,
        "phi_mn_kip_ft": phi_mn_kip_ft,
        "phi_vc_kip": phi_vc_kip,
        "ec_psi": ec_psi,
        "fr_psi": fr_psi,
        "min_cover_in": min_cover,
        "cover_ok": cover_ok,
        "passes": bool(cover_ok and eps_t >= 0.004),
    }


def aci318_two_way_punching_shear_psi(
    fc_psi: float,
    d_in: float,
    c1_in: float,
    c2_in: float,
    col_loc: str = "interior",
    *,
    lam: float = 1.0,
    vu_kip: float | None = None,
) -> dict[str, Any]:
    """Compute ACI 318-19 Table 22.6.5.2 two-way punching shear v_c (min of 3 eqs with lambda_s size effect) (S-11)."""
    fc = _req_pos("fc_psi", fc_psi)
    if fc < 1000.0:
        raise ValueError(f"fc_psi={fc} must be in psi (e.g. 4000), not ksi.")
    d = _req_pos("d_in", d_in)
    c1 = _req_pos("c1_in", c1_in)
    c2 = _req_pos("c2_in", c2_in)
    loc = col_loc.strip().lower()
    if loc == "interior":
        alpha_s = 40.0
        b_o = 2.0 * (c1 + d) + 2.0 * (c2 + d)
    elif loc == "edge":
        alpha_s = 30.0
        b_o = 2.0 * (c1 + 0.5 * d) + (c2 + d)
    elif loc == "corner":
        alpha_s = 20.0
        b_o = (c1 + 0.5 * d) + (c2 + 0.5 * d)
    else:
        raise ValueError(f"col_loc must be 'interior', 'edge', or 'corner', got {col_loc!r}")

    beta = max(c1, c2) / min(c1, c2)
    lambda_s = min(1.0, math.sqrt(2.0 / (1.0 + d / 10.0)))
    lam_v = _req_pos("lam", lam)
    root_fc = math.sqrt(fc)

    vc_a = 4.0 * lam_v * lambda_s * root_fc
    vc_b = (2.0 + 4.0 / beta) * lam_v * lambda_s * root_fc
    vc_c = (2.0 + (alpha_s * d) / b_o) * lam_v * lambda_s * root_fc
    vc_psi = min(vc_a, vc_b, vc_c)
    phi_vc_kip = 0.75 * vc_psi * b_o * d / 1000.0
    passes = True if vu_kip is None else (_req_pos("vu_kip", vu_kip, allow_zero=True) <= phi_vc_kip + 1e-9)

    return {
        "beta": beta,
        "alpha_s": alpha_s,
        "b_o_in": b_o,
        "lambda_s": lambda_s,
        "vc_eq_a_psi": vc_a,
        "vc_eq_b_psi": vc_b,
        "vc_eq_c_psi": vc_c,
        "vc_governing_psi": vc_psi,
        "phi_vc_kip": phi_vc_kip,
        "passes": passes,
    }


# ============================================================================
# 5. CROSS-DOMAIN STANDARDS & 16-PAIR UNIT CONVERSIONS (Tables X-1 .. X-5)
# ============================================================================

# Table X-1: 16 Critical US Customary <-> SI Conversion Factors (from_unit, to_unit) -> multiplier
UNIT_CONVERSION_16_PAIRS: dict[tuple[str, str], float] = {
    ("psi", "ft_h2o"): 2.3067,
    ("rt", "btuh"): 12000.0,
    ("rt", "kw"): 3.51685,
    ("in_wg", "pa"): 249.089,
    ("psi", "in_wg"): 27.6799,
    ("cfs", "gpm"): 448.831,
    ("hp", "kw"): 0.7457,
    ("hp", "btuh"): 2544.43,
    ("cp", "lb_ft_s"): 6.71969e-4,
    ("cal_cm2", "j_cm2"): 4.184,
    ("fc", "lux"): 10.7639,
    ("kcmil", "mm2"): 0.506707,
    ("acre", "ft2"): 43560.0,
    ("acre", "ha"): 0.404686,
    ("cm_s", "ft_day"): 2834.65,
    ("ksi", "psi"): 1000.0,
    ("ksi", "mpa"): 6.89476,
    ("kip", "lbf"): 1000.0,
    ("kip", "kn"): 4.44822,
    ("ft3", "in3"): 1728.0,
    ("psf", "kpa"): 0.0478803,
    ("pcf", "kn_m3"): 0.157087,
}

# Table X-3: Uptime Institute Data Center Tier Standards
UPTIME_DC_TIER_TABLE: dict[str, dict[str, Any]] = {
    "I": {"availability_pct": 99.671, "max_downtime_hr_yr": 28.8, "min_paths": 1, "redundancy": "N"},
    "II": {"availability_pct": 99.741, "max_downtime_hr_yr": 22.0, "min_paths": 1, "redundancy": "N+1"},
    "III": {"availability_pct": 99.982, "max_downtime_hr_yr": 1.6, "min_paths": 2, "redundancy": "N+1"},
    "IV": {"availability_pct": 99.995, "max_downtime_hr_yr": 0.433, "min_paths": 2, "redundancy": "2N"},
}

# Table X-4: IBC Table 601 Minimum Fire-Resistance Ratings (hours)
IBC_TABLE_601_FIRE_RATINGS: dict[str, dict[str, float]] = {
    "IA": {"frame": 3.0, "ext_wall": 3.0, "int_wall": 3.0, "floor": 2.0, "roof": 1.5},
    "IB": {"frame": 2.0, "ext_wall": 2.0, "int_wall": 2.0, "floor": 2.0, "roof": 1.0},
    "IIA": {"frame": 1.0, "ext_wall": 1.0, "int_wall": 1.0, "floor": 1.0, "roof": 1.0},
    "IIB": {"frame": 0.0, "ext_wall": 0.0, "int_wall": 0.0, "floor": 0.0, "roof": 0.0},
    "IIIA": {"frame": 1.0, "ext_wall": 2.0, "int_wall": 1.0, "floor": 1.0, "roof": 1.0},
    "VB": {"frame": 0.0, "ext_wall": 0.0, "int_wall": 0.0, "floor": 0.0, "roof": 0.0},
}


def convert_engineering_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert any of the 16 critical US<->SI engineering unit pairs (plus delta-T vs abs-T) (Table X-1)."""
    v = _req_finite("value", value)
    u1 = from_unit.strip().lower().replace("/", "_").replace("^", "").replace(" ", "")
    u2 = to_unit.strip().lower().replace("/", "_").replace("^", "").replace(" ", "")
    if u1 == u2:
        return v
    if (u1, u2) == ("c", "f"):
        return v * 9.0 / 5.0 + 32.0
    if (u1, u2) == ("f", "c"):
        return (v - 32.0) * 5.0 / 9.0
    if (u1, u2) == ("delta_c", "delta_f"):
        return v * 9.0 / 5.0
    if (u1, u2) == ("delta_f", "delta_c"):
        return v * 5.0 / 9.0
    if (u1, u2) in UNIT_CONVERSION_16_PAIRS:
        return v * UNIT_CONVERSION_16_PAIRS[(u1, u2)]
    if (u2, u1) in UNIT_CONVERSION_16_PAIRS:
        return v / UNIT_CONVERSION_16_PAIRS[(u2, u1)]
    raise KeyError(f"Unsupported unit conversion pair: {from_unit!r} -> {to_unit!r}")


def verify_dc_tier_redundancy(
    tier: str,
    n_required: int,
    n_installed: int,
    num_independent_paths: int,
) -> dict[str, Any]:
    """Verify Uptime Institute Data Center Tier I-IV component redundancy & path count (Table X-3)."""
    tkey = tier.strip().upper().replace("TIER", "").strip()
    if tkey not in UPTIME_DC_TIER_TABLE:
        raise ValueError(f"Unknown tier {tier!r}; expected I, II, III, or IV")
    req = UPTIME_DC_TIER_TABLE[tkey]
    n_req = int(n_required)
    n_inst = int(n_installed)
    paths = int(num_independent_paths)
    if n_req < 1:
        raise ValueError("n_required must be >= 1")

    if tkey == "I":
        min_units = n_req
    elif tkey in ("II", "III"):
        min_units = n_req + 1
    else:
        min_units = 2 * n_req

    units_ok = n_inst >= min_units
    paths_ok = paths >= req["min_paths"]
    return {
        "tier": tkey,
        "required_min_units": min_units,
        "required_min_paths": req["min_paths"],
        "target_availability_pct": req["availability_pct"],
        "max_downtime_hr_yr": req["max_downtime_hr_yr"],
        "units_ok": units_ok,
        "paths_ok": paths_ok,
        "passes": bool(units_ok and paths_ok),
    }


def verify_ibc_table601_fire_rating(
    const_type: str,
    frame_hr: float,
    ext_wall_hr: float,
    int_wall_hr: float,
    floor_hr: float,
    roof_hr: float,
) -> dict[str, Any]:
    """Verify building fire-resistance ratings (hours) against IBC Table 601 (Table X-4)."""
    key = const_type.strip().upper().replace("TYPE", "").replace("-", "").replace(" ", "")
    if key not in IBC_TABLE_601_FIRE_RATINGS:
        raise ValueError(f"Unknown IBC construction type {const_type!r}")
    req = IBC_TABLE_601_FIRE_RATINGS[key]
    checks = {
        "frame_ok": _req_pos("frame_hr", frame_hr, allow_zero=True) >= req["frame"] - 1e-9,
        "ext_wall_ok": _req_pos("ext_wall_hr", ext_wall_hr, allow_zero=True) >= req["ext_wall"] - 1e-9,
        "int_wall_ok": _req_pos("int_wall_hr", int_wall_hr, allow_zero=True) >= req["int_wall"] - 1e-9,
        "floor_ok": _req_pos("floor_hr", floor_hr, allow_zero=True) >= req["floor"] - 1e-9,
        "roof_ok": _req_pos("roof_hr", roof_hr, allow_zero=True) >= req["roof"] - 1e-9,
    }
    return {
        "construction_type": key,
        "required_hours": dict(req),
        **checks,
        "passes": all(checks.values()),
    }


ENG_STANDARDS_50_SOURCE: str = (
    Path(__file__).read_text(encoding="utf-8") if "__file__" in globals() else ""
)
