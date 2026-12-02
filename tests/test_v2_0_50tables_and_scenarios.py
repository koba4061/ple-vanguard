# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""50-Table US PE Mock Test Suite & 10 Adversarial E2E Scenarios for PLE-Vanguard v2.0+.

Implements MOCK_TEST_MASTER_SPECIFICATION_20261129.md ($0 API cost, 100% offline):
- Mechanical (MT-M01 .. MT-M12): ASME B36.10M 18-size Sch40/80, ASHRAE TC 9.9,
  Pump NPSH/BEP/Affinity + Altitude, Duct De/Friction/Fan, Minor Loss K,
  NFPA 13, ASHRAE 62.1, Ethylene Glycol, ASHRAE 90.1 Chiller Path A/B & LMTD,
  Saturated Steam & PCW Flush, FDS & NIST 135 LCC.
- Electrical (MT-E01 .. MT-E12): NEC 310.16 + 110.14(C) + 240.4(D) + 310.15(B)(1)/(C)(1),
  NEC 250.122 EGC, IEEE 519 THD, NEC Ch.9 Table 9 R/X & Cumulative VD,
  NEC Ch.9 Tables 1/4/5 Conduit Fill (53%/31%/40%/60%), NEC 430.250 Motor FLA &
  Art. 695 Fire Pump, 3-Ph Transformer %Z / Isc / I^2R / PF kVAR, NFPA 70E PPE,
  IEEE 80 Touch/Step, NFPA 110 Generator & Fuel, IEEE 1547 / MILP, IES & CSI Div 26.
- Civil (MT-C01 .. MT-C09): Manning US/SI & Ten States Min Slopes (8"-36"),
  Rational & SCS CN, Terzaghi/Meyerhof Bearing & GWT, Retaining Wall External Stability,
  SPT/USCS Permeability & Compaction, Broad-Crested Weir, Pile Alpha/Beta/Converse-Labarre,
  IFC4 Setback/Clash & Estimate Rounding/Provenance.
- Structural (MT-S01 .. MT-S09): ASCE 7-22 LRFD/ASD, Risk Cat / SDC / S1>=0.75 / Site Class /
  Seismic Systems, Wind Kz/Kd/GCpi (US vs SI), AISC 360 Column Buckling & Beam Mp,
  AISC Bolt Group A/B (N vs X) / Hole / Edge / E70XX Weld, ACI 318 Flexure / Shear / Cover
  (with ksi-vs-psi 31.6x guard), ACI 318-19 Two-Way Punching Shear (lambda_s),
  IBC/ACI Deflection Limits, Dual-Path EOR Sync.
- Cross-Domain (MT-X01 .. MT-X05) + 10 Adversarial E2E Scenarios (SC-01 .. SC-10):
  16-Pair US<->SI Units, OOXML/SHX/Placeholder Guards, Uptime Tier I-IV, IBC Table 601,
  11-Model API Compatibility + HTTP 402 max_tokens Pre-Hold Auto-Shrink Fallback,
  and 10 full adversarial harness E2E loops.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import types
from typing import Any
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import openai
import openpyxl
import pymupdf
import pytest

from vanguard import (
    AuditReport,
    MCPSupervisor,
    ModelClient,
    VanguardAgent,
    VeriHarnessChallenger,
    audit_directory_local,
    compute_tools_schema_digest,
    detect_and_crop_shx_stroke_regions,
    detect_profile,
    eng_standards_50 as s50,
    estimate_call_cost_usd,
    evaluate_and_inject_xlsx_file,
    synchronize_final_message_with_deliverables,
)
from vanguard import eng_toolkit as tk
from vanguard.model_client import MIN_OUTPUT_TOKENS, sanitize_tool_schemas
from test_v2_0_world1_pillars import _DiskBackedMockSession, _stream_reply


# ============================================================================
# 1. MECHANICAL ENGINEERING (MT-M01 .. MT-M12)
# ============================================================================


@pytest.mark.parametrize("nps", sorted(s50.ASME_B36_10M_SCHEDULE_TABLE.keys(), key=float))
def test_mt_m01_asme_b36_10m_all_18_sizes_sch40_and_sch80(nps: str) -> None:
    row = s50.ASME_B36_10M_SCHEDULE_TABLE[nps]
    assert math.isclose(row["od_in"] - 2.0 * row["sch40_wall_in"], row["sch40_id_in"], abs_tol=0.002)
    assert math.isclose(row["od_in"] - 2.0 * row["sch80_wall_in"], row["sch80_id_in"], abs_tol=0.002)
    assert row["sch80_id_in"] < row["sch40_id_in"]
    if float(nps) >= 14.0:
        assert math.isclose(row["od_in"], float(nps), abs_tol=1e-6)
    else:
        assert row["od_in"] > float(nps)


def test_mt_m01_pipe_roughness_and_nps4_trap() -> None:
    assert math.isclose(s50.ASME_B36_10M_SCHEDULE_TABLE["4"]["sch40_id_in"], 4.026, abs_tol=1e-6)
    assert s50.ASME_B36_10M_SCHEDULE_TABLE["4"]["sch40_id_in"] != 4.000
    assert math.isclose(s50.PIPE_ABSOLUTE_ROUGHNESS_FT["commercial_steel"], 1.5e-4, rel_tol=1e-6)
    assert s50.PIPE_ABSOLUTE_ROUGHNESS_FT["copper"] < s50.PIPE_ABSOLUTE_ROUGHNESS_FT["commercial_steel"]


@pytest.mark.parametrize(
    "dc_class,temp_c,rh_pct,dp_c,expected_pass",
    [
        ("RECOMMENDED", 22.0, 45.0, 10.0, True),
        ("RECOMMENDED", 27.0, 60.0, 15.0, True),
        ("RECOMMENDED", 27.5, 45.0, 10.0, False),
        ("A1", 32.0, 80.0, 16.0, True),
        ("A1", 32.5, 50.0, 10.0, False),
        ("A2", 35.0, 80.0, 15.0, True),
        ("A2", 25.0, 81.0, 15.0, False),
        ("A3", 40.0, 85.0, 20.0, True),
        ("A4", 45.0, 90.0, 20.0, True),
        ("A4", 45.5, 50.0, 10.0, False),
    ],
)
def test_mt_m02_ashrae_tc99_envelopes(
    dc_class: str, temp_c: float, rh_pct: float, dp_c: float, expected_pass: bool
) -> None:
    res = s50.check_ashrae_tc99_envelope(temp_c, rh_pct, dp_c=dp_c, dc_class=dc_class)
    assert res["passes"] is expected_pass


def test_mt_m02_fahrenheit_passed_as_celsius_warning() -> None:
    res = s50.check_ashrae_tc99_envelope(75.0, 45.0, dc_class="A1")
    assert res["passes"] is False
    assert any("Fahrenheit" in w for w in res["warnings"])


def test_mt_m03_pump_npsh_bep_altitude_and_affinity() -> None:
    ok = s50.verify_pump_npsh_and_bep(
        temp_f=60.0,
        alt_ft=0.0,
        p_static_ft=10.0,
        hf_suction_ft=3.0,
        npsh_r_ft=12.0,
        flow_gpm=950.0,
        bep_gpm=1000.0,
        head_ft=100.0,
        pump_eff=0.80,
        speed_ratio=0.80,
    )
    assert ok["passes"] is True
    assert ok["npsh_a_ft"] > 39.0
    assert math.isclose(ok["affinity_flow_gpm"], 760.0, rel_tol=1e-6)
    assert math.isclose(ok["affinity_head_ft"], 64.0, rel_tol=1e-6)
    assert math.isclose(ok["affinity_brake_hp"], ok["brake_hp"] * 0.512, rel_tol=1e-6)

    # Hot water (180F: 17.35 ft vapor head) + high altitude (5000 ft: -5.7 ft atm head) + suction lift -> cavitation FAIL
    cav = s50.verify_pump_npsh_and_bep(
        temp_f=180.0,
        alt_ft=5000.0,
        p_static_ft=-4.0,
        hf_suction_ft=3.0,
        npsh_r_ft=10.0,
        flow_gpm=950.0,
        bep_gpm=1000.0,
    )
    assert cav["npsh_ok"] is False
    assert cav["passes"] is False

    # BEP boundary: 85% / 105% PASS, 84% / 106% FAIL
    assert s50.verify_pump_npsh_and_bep(60.0, 0.0, 10.0, 2.0, 8.0, 850.0, 1000.0)["bep_ok"] is True
    assert s50.verify_pump_npsh_and_bep(60.0, 0.0, 10.0, 2.0, 8.0, 1050.0, 1000.0)["bep_ok"] is True
    assert s50.verify_pump_npsh_and_bep(60.0, 0.0, 10.0, 2.0, 8.0, 840.0, 1000.0)["bep_ok"] is False
    assert s50.verify_pump_npsh_and_bep(60.0, 0.0, 10.0, 2.0, 8.0, 1060.0, 1000.0)["bep_ok"] is False


def test_mt_m04_duct_equivalent_diameter_and_fan_power() -> None:
    de = s50.duct_equivalent_diameter_in(24.0, 12.0)
    d_hyd = 4.0 * (24.0 * 12.0) / (2.0 * (24.0 + 12.0))
    assert math.isclose(de, 18.30, abs_tol=0.05)
    assert de > d_hyd  # Huebscher De != simple hydraulic diameter 16.0 in

    fan = s50.duct_friction_and_fan_power(10000.0, 2.5, fan_eff=0.70, duct_length_ft=200.0, dp_per_100ft_in_wg=0.09, speed_ratio=0.5)
    assert math.isclose(fan["air_hp"], 10000.0 * 2.5 / 6356.0, rel_tol=1e-6)
    assert fan["equal_friction_recommended"] is True
    assert math.isclose(fan["straight_duct_drop_in_wg"], 0.18, rel_tol=1e-6)
    assert math.isclose(fan["straight_duct_drop_pa"], 0.18 * 249.089, rel_tol=1e-5)
    assert math.isclose(fan["affinity_brake_hp"], fan["brake_hp"] * 0.125, rel_tol=1e-6)


def test_mt_m05_pipe_minor_loss_k_factors() -> None:
    res = s50.pipe_minor_loss_head_ft(
        [("elbow_90_flanged", 4), ("tee_branch_flanged", 1), ("gate_valve_open", 2), ("swing_check_valve", 1)],
        velocity_fps=8.0,
    )
    assert math.isclose(res["total_k"], 4 * 0.3 + 1.0 + 2 * 0.15 + 2.0, rel_tol=1e-6)
    expected_hl = res["total_k"] * (64.0 / (2.0 * 32.174))
    assert math.isclose(res["minor_head_loss_ft"], expected_hl, rel_tol=1e-6)

    # Globe valve (K=10) & 3/4 closed gate valve (K=17) significantly dominate
    globe = s50.pipe_minor_loss_head_ft([("globe_valve_open", 1), ("gate_valve_3_4_closed", 1)], velocity_fps=8.0)
    assert math.isclose(globe["total_k"], 27.0, rel_tol=1e-6)
    with pytest.raises(ValueError):
        s50.pipe_minor_loss_head_ft([("elbow_90_flanged", -1)], velocity_fps=5.0)


@pytest.mark.parametrize(
    "hazard,dens,area,clr,beam_ok,expected_pass",
    [
        ("LIGHT", 0.10, 1500.0, 18.0, True, True),
        ("OH1", 0.15, 1500.0, 18.0, True, True),
        ("OH2", 0.20, 1500.0, 24.0, True, True),
        ("OH2", 0.15, 1500.0, 24.0, True, False),  # density cliff fail
        ("OH2", 0.20, 1500.0, 17.5, True, False),  # < 18 in rack clearance fail
        ("OH2", 0.20, 1500.0, 18.0, False, False),  # beam obstruction fail
        ("EH1", 0.30, 2500.0, 18.0, True, True),
        ("EH2", 0.40, 2500.0, 18.0, True, True),
        ("EH2", 0.40, 2400.0, 18.0, True, False),  # design area cliff fail
    ],
)
def test_mt_m06_nfpa13_sprinkler_criteria(
    hazard: str, dens: float, area: float, clr: float, beam_ok: bool, expected_pass: bool
) -> None:
    res = s50.verify_nfpa13_sprinkler_design(hazard, dens, area, rack_clearance_in=clr, beam_obstruction_ok=beam_ok)
    assert res["passes"] is expected_pass


def test_mt_m07_ashrae_62_1_ventilation() -> None:
    off = s50.calc_ashrae62_1_ventilation_cfm("office", people=20, area_ft2=4000.0)
    assert math.isclose(off["v_bz_cfm"], 20 * 5.0 + 4000.0 * 0.06, rel_tol=1e-6)
    elec = s50.calc_ashrae62_1_ventilation_cfm("electrical_room", people=2, area_ft2=1000.0)
    assert elec["v_people_cfm"] == 0.0
    assert math.isclose(elec["v_bz_cfm"], 60.0, rel_tol=1e-6)


def test_mt_m08_ethylene_glycol_freeze_and_thermal_derating() -> None:
    # -15F ambient: 30% EG (+7.3F) FAIL, 40% EG (-10.3F) FAIL, 50% EG (-34.2F) PASS
    assert s50.glycol_thermal_and_freeze_check(30, -15.0, 200.0, 10.0)["passes"] is False
    assert s50.glycol_thermal_and_freeze_check(40, -15.0, 200.0, 10.0)["passes"] is False
    g50 = s50.glycol_thermal_and_freeze_check(50, -15.0, 200.0, 10.0, fluid_temp_f=68.0)
    assert g50["passes"] is True
    # Pure water factor 500 overestimates 50% EG heat load by >15%
    assert g50["uncorrected_water_overestimate_pct"] > 15.0


@pytest.mark.parametrize(
    "alt_ft,exp_psia,exp_ratio",
    [
        (0.0, 14.696, 1.000),
        (5000.0, 12.208, 0.8614),
        (10000.0, 10.016, 0.7386),
    ],
)
def test_mt_m09_altitude_correction(alt_ft: float, exp_psia: float, exp_ratio: float) -> None:
    res = s50.altitude_air_and_pressure_correction(alt_ft)
    assert math.isclose(res["p_atm_psia"], exp_psia, abs_tol=0.01)
    assert math.isclose(res["density_ratio"], exp_ratio, abs_tol=0.005)
    assert math.isclose(res["sensible_heat_factor"], 1.08 * res["density_ratio"], rel_tol=1e-6)


def test_mt_m10_ashrae_90_1_chiller_paths_and_lmtd() -> None:
    # 500 RT water-cooled centrifugal: Path A <= 0.560 FL / <= 0.500 IPLV; Path B <= 0.585 / <= 0.380
    assert s50.verify_ashrae90_1_chiller_and_lmtd("water_cooled_centrifugal", 500, 0.560, 0.500, path="A")["passes"] is True
    assert s50.verify_ashrae90_1_chiller_and_lmtd("water_cooled_centrifugal", 500, 0.580, 0.380, path="B")["passes"] is True
    # Mixing Path A IPLV (0.450) with Path B FL (0.580) must FAIL both Path A and Path B!
    assert s50.verify_ashrae90_1_chiller_and_lmtd("water_cooled_centrifugal", 500, 0.580, 0.450, path="A")["passes"] is False
    assert s50.verify_ashrae90_1_chiller_and_lmtd("water_cooled_centrifugal", 500, 0.580, 0.450, path="B")["passes"] is False

    # Equal-delta-T LMTD avoids 0/0 division
    eq_lmtd = s50.verify_ashrae90_1_chiller_and_lmtd(
        "air_cooled", 200, 10.2, 14.5, path="A", t_h_in=95.0, t_h_out=85.0, t_c_in=75.0, t_c_out=85.0
    )
    assert eq_lmtd["passes"] is True
    assert math.isclose(eq_lmtd["lmtd"], 10.0, rel_tol=1e-6)

    with pytest.raises(ValueError):
        s50.verify_ashrae90_1_chiller_and_lmtd(
            "air_cooled", 200, 10.2, 14.5, path="A", t_h_in=80.0, t_h_out=70.0, t_c_in=75.0, t_c_out=85.0
        )


def test_mt_m11_saturated_steam_and_pcw_flush() -> None:
    st0 = s50.saturated_steam_lookup(0.0)
    assert math.isclose(st0["psia"], 14.696, abs_tol=0.01)
    assert math.isclose(st0["t_sat_f"], 212.0, abs_tol=0.1)
    assert math.isclose(st0["h_fg_btu_lb"], 970.3, abs_tol=0.5)

    st100 = s50.saturated_steam_lookup(100.0)
    assert math.isclose(st100["psia"], 114.696, abs_tol=0.01)
    assert math.isclose(st100["h_fg_btu_lb"], 882.5, abs_tol=0.5)

    assert s50.verify_pcw_flush_acceptance(6.5, 3.0, 10.0, 5.0, 1.5)["passes"] is True
    assert s50.verify_pcw_flush_acceptance(4.9, 3.0, 10.0, 5.0, 1.5)["passes"] is False
    assert s50.verify_pcw_flush_acceptance(6.5, 3.0, 16.0, 5.0, 1.5)["passes"] is False


def test_mt_m12_fds_and_nist135_lcc_edge_cases() -> None:
    fds_ok = tk.verify_fds_mesh_and_cfl((48, 60, 32), (0.125, 0.125, 0.125), max_velocity_m_s=8.0, dt_s=0.01)
    assert fds_ok["valid"] is True
    fds_bad = tk.verify_fds_mesh_and_cfl((77, 60, 32), (0.125, 0.125, 0.125), max_velocity_m_s=8.0, dt_s=0.02)
    assert fds_bad["valid"] is False

    # Near-equal discount & escalation rates must not suffer catastrophic cancellation
    u = tk.upv_star_factor(0.03, 0.03 + 1e-12, 25)
    assert math.isclose(u, 25.0, rel_tol=1e-9)


# ============================================================================
# 2. ELECTRICAL ENGINEERING (MT-E01 .. MT-E12)
# ============================================================================


def test_mt_e01_nec_310_16_terminal_cap_and_240_4d() -> None:
    # 500 kcmil Cu 90C (430A) at 30C (1.00), 3 conductors (1.00) -> STILL capped at 75C terminal limit (380A)!
    capped = s50.nec_table310_16_ampacity_check("500 kcmil", ambient_c=30.0, num_ccc=3, insulation_c=90, terminal_c=75)
    assert math.isclose(capped["allowable_ampacity_a"], 380.0, rel_tol=1e-6)
    assert capped["derated_before_terminal_cap_a"] == 430.0

    # At 40C (0.91) and 6 conductors (0.80): 430 * 0.91 * 0.80 = 313.04 A (< 380A)
    der = s50.nec_table310_16_ampacity_check("500", ambient_c=40.0, num_ccc=6, continuous_load_a=250.0)
    assert math.isclose(der["allowable_ampacity_a"], 430.0 * 0.91 * 0.80, rel_tol=1e-6)
    assert der["required_continuous_125pct_a"] == 312.5
    assert der["passes"] is True

    # Cliff fail: 251A continuous -> 313.75A > 313.04A
    assert s50.nec_table310_16_ampacity_check("500", ambient_c=40.0, num_ccc=6, continuous_load_a=251.0)["passes"] is False

    # NEC 240.4(D): 12 AWG copper max OCPD is 20A (25A MUST FAIL)
    assert s50.nec_table310_16_ampacity_check("12 AWG", ocpd_a=20.0)["nec_240_4d_ok"] is True
    assert s50.nec_table310_16_ampacity_check("12 AWG", ocpd_a=25.0)["passes"] is False


@pytest.mark.parametrize(
    "ocpd,mat,exp_egc",
    [
        (15, "copper", "14"),
        (20, "copper", "12"),
        (60, "copper", "10"),
        (100, "copper", "8"),
        (200, "copper", "6"),
        (400, "copper", "3"),
        (800, "copper", "1/0"),
        (1200, "copper", "3/0"),
        (2000, "copper", "250"),
        (400, "aluminum", "1"),
        (2000, "aluminum", "400"),
    ],
)
def test_mt_e02_nec_250_122_egc_and_proportional_upsize(ocpd: int, mat: str, exp_egc: str) -> None:
    assert s50.nec_table250_122_min_egc(ocpd, material=mat) == exp_egc
    # NEC 250.122(B) proportional EGC scaling when ungrounded phase conductor is upsized
    upsized_cmil = tk.nec_proportional_egc_area_cmil(
        base_ungrounded_cmil=211600.0, selected_ungrounded_cmil=350000.0, base_egc_cmil=26240.0
    )
    assert upsized_cmil > 26240.0 * 1.65


@pytest.mark.parametrize(
    "kv,ind,thd,even,hvdc,expected_pass",
    [
        (0.48, 5.0, 8.0, False, False, True),
        (0.48, 5.1, 7.0, False, False, False),
        (13.8, 3.0, 5.0, False, False, True),
        (13.8, 2.0, 5.1, False, False, False),
        (13.8, 0.8, 3.0, True, False, False),  # Even harmonic limit = 25% of 3.0% = 0.75%
        (115.0, 1.5, 2.5, False, False, True),
        (230.0, 1.0, 1.5, False, False, True),
        (230.0, 1.0, 2.0, False, True, True),
        (230.0, 1.0, 2.0, False, False, False),
    ],
)
def test_mt_e03_ieee519_voltage_thd(
    kv: float, ind: float, thd: float, even: bool, hvdc: bool, expected_pass: bool
) -> None:
    res = s50.verify_ieee519_voltage_thd(kv, ind, thd, is_even_harmonic=even, is_hvdc=hvdc)
    assert res["passes"] is expected_pass


def test_mt_e04_nec_ch9_table9_and_cumulative_vd() -> None:
    rx_pvc = s50.nec_ch9_table9_rx("500 kcmil", conduit="pvc")
    rx_steel = s50.nec_ch9_table9_rx("500 kcmil", conduit="steel")
    assert rx_steel["r_ohm_per_kft"] > rx_pvc["r_ohm_per_kft"]

    # Steel conduit gives higher VD than PVC; cumulative VD must sum feeder + branch (never reset!)
    vd_f = tk.ac_voltage_drop_pct(300.0, 200.0, rx_steel["r_ohm_per_kft"], rx_steel["x_ohm_per_kft"], 0.85, 3, 1, 480.0)
    rx_b = s50.nec_ch9_table9_rx("4 AWG", conduit="steel")
    vd_b = tk.ac_voltage_drop_pct(60.0, 150.0, rx_b["r_ohm_per_kft"], rx_b["x_ohm_per_kft"], 0.85, 3, 1, 480.0)
    cum = tk.cumulative_voltage_drop_pct(
        [
            {"name": "feeder", "current_a": 300.0, "length_one_way_ft": 200.0, "r_ohm_per_kft": rx_steel["r_ohm_per_kft"], "x_ohm_per_kft": rx_steel["x_ohm_per_kft"], "pf": 0.85, "phases": 3, "parallel_sets": 1},
            {"name": "branch", "current_a": 60.0, "length_one_way_ft": 150.0, "r_ohm_per_kft": rx_b["r_ohm_per_kft"], "x_ohm_per_kft": rx_b["x_ohm_per_kft"], "pf": 0.85, "phases": 3, "parallel_sets": 1},
        ],
        system_voltage_v=480.0,
    )
    assert math.isclose(cum["total_vd_pct"], vd_f + vd_b, rel_tol=1e-6)
    assert cum["total_vd_pct"] > vd_b


def test_mt_e05_nec_conduit_fill_53_31_40_and_nipple() -> None:
    # 1 wire: 53% max; 2 wires: 31% max; >=3 wires: 40% max; 24" nipple: 60% max
    # 1" EMT has 40% fill = 0.346 in^2 -> total area = 0.865 in^2 -> 31% = 0.26815 in^2
    # Two 1/0 THHN = 2 * 0.1855 = 0.371 in^2 (42.9% > 31% -> MUST FAIL!)
    two_fail = s50.verify_nec_conduit_fill("emt", "1", [("1/0", 2)])
    assert two_fail["max_fill_pct"] == 31.0
    assert two_fail["passes"] is False

    # Three 10 AWG in 3/4" EMT (40% = 0.213): 3 * 0.0211 = 0.0633 <= 0.213 -> PASS
    assert s50.verify_nec_conduit_fill("emt", "3/4", [("10", 3)])["passes"] is True

    # Four 500 kcmil in 3" PVC Sch40 (40% = 2.907): 4 * 0.7073 = 2.8292 <= 2.907 -> PASS
    assert s50.verify_nec_conduit_fill("pvc_sch40", "3", [("500", 4)])["passes"] is True
    # Five 500 kcmil in 3" PVC Sch40: 3.5365 > 2.907 -> FAIL, unless 24" nipple (60% = 4.3605) -> PASS
    assert s50.verify_nec_conduit_fill("pvc_sch40", "3", [("500", 5)])["passes"] is False
    assert s50.verify_nec_conduit_fill("pvc_sch40", "3", [("500", 5)], is_nipple_24in=True)["passes"] is True


@pytest.mark.parametrize(
    "hp,v,exp_fla",
    [(1, 460, 2.1), (10, 208, 30.8), (50, 460, 65.0), (100, 460, 124.0), (250, 460, 302.0)],
)
def test_mt_e06_nec_430_250_and_fire_pump(hp: float, v: int, exp_fla: float) -> None:
    res = s50.nec_motor_fla_and_fire_pump_check(hp, v, nameplate_fla_a=exp_fla * 0.9)
    assert math.isclose(res["table_430_250_fla_a"], exp_fla, rel_tol=1e-6)
    assert math.isclose(res["min_conductor_ampacity_125pct_a"], 1.25 * exp_fla, rel_tol=1e-6)
    assert any("NEC 430.6" in w for w in res["warnings"])

    assert s50.nec_motor_fla_and_fire_pump_check(100, 460, is_fire_pump=True, lrc_vd_pct=15.0, run_115_vd_pct=5.0)["passes"] is True
    assert s50.nec_motor_fla_and_fire_pump_check(100, 460, is_fire_pump=True, lrc_vd_pct=15.1, run_115_vd_pct=4.0)["passes"] is False
    assert s50.nec_motor_fla_and_fire_pump_check(100, 460, is_fire_pump=True, lrc_vd_pct=12.0, run_115_vd_pct=5.1)["passes"] is False


def test_mt_e07_transformer_isc_loss_and_pf() -> None:
    tx = s50.transformer_short_circuit_and_loss(
        kva=1500.0,
        v_ll_v=480.0,
        pct_z=5.75,
        p0_kw=2.5,
        pk_kw=16.0,
        load_frac=0.5,
        pf_initial=0.80,
        pf_target=0.95,
        load_kw=1000.0,
    )
    assert math.isclose(tx["secondary_fla_a"], 1804.22, abs_tol=0.1)
    assert math.isclose(tx["short_circuit_current_ka"], 31.38, abs_tol=0.1)
    # Copper loss scales with load_frac^2 (0.25 * 16 = 4.0 kW, NOT 8.0 kW)
    assert math.isclose(tx["copper_loss_kw"], 4.0, rel_tol=1e-6)
    assert math.isclose(tx["total_loss_kw"], 6.5, rel_tol=1e-6)
    assert math.isclose(tx["capacitor_kvar_required"], 1000.0 * (0.75 - math.tan(math.acos(0.95))), rel_tol=1e-4)

    # Guard against passing decimal 0.0575 instead of percentage 5.75
    with pytest.raises(ValueError):
        s50.transformer_short_circuit_and_loss(1500.0, 480.0, pct_z=0.0575)


@pytest.mark.parametrize(
    "energy,unit,exp_cat,permitted",
    [
        (1.0, "cal/cm2", "OUTSIDE_ARC_FLASH_BOUNDARY", True),
        (4.0, "cal/cm2", "CAT_1", True),
        (8.0, "cal/cm2", "CAT_2", True),
        (25.0, "cal/cm2", "CAT_3", True),
        (40.0, "cal/cm2", "CAT_4", True),
        (40.1, "cal/cm2", "NO_LIVE_WORK_OVER_40_CAL", False),
        (35.0, "J/cm2", "CAT_3", True),  # 35 / 4.184 = 8.365 cal/cm^2 -> CAT_3!
    ],
)
def test_mt_e08_nfpa70e_arc_flash_ppe(energy: float, unit: str, exp_cat: str, permitted: bool) -> None:
    res = s50.classify_nfpa70e_arc_flash_ppe(energy, unit=unit)
    assert res["ppe_category"] == exp_cat
    assert res["energized_work_permitted"] is permitted


def test_mt_e09_ieee80_touch_and_step_voltage() -> None:
    r50 = s50.ieee80_tolerable_touch_step_v(rho_s_ohm_m=3000.0, cs=0.75, fault_duration_s=0.5, weight_kg=50)
    r70 = s50.ieee80_tolerable_touch_step_v(rho_s_ohm_m=3000.0, cs=0.75, fault_duration_s=0.5, weight_kg=70)
    assert r50["tolerable_touch_v"] < r70["tolerable_touch_v"]
    assert r50["tolerable_step_v"] > r50["tolerable_touch_v"]
    # Boundary pass vs fail on actual touch voltage
    assert s50.ieee80_tolerable_touch_step_v(3000.0, 0.75, 0.5, weight_kg=50, actual_touch_v=r50["tolerable_touch_v"])["passes"] is True
    assert s50.ieee80_tolerable_touch_step_v(3000.0, 0.75, 0.5, weight_kg=50, actual_touch_v=r50["tolerable_touch_v"] + 1.0)["passes"] is False
    with pytest.raises(ValueError):
        s50.ieee80_tolerable_touch_step_v(3000.0, 0.75, 0.0, weight_kg=50)


def test_mt_e10_nfpa110_generator_and_fuel() -> None:
    # 1000 kW @ 0.8 PF -> 1250 kVA, 71.1 gal/hr * 24h = 1706.4 usable -> /0.90 = 1896.0 gross gal
    gen = s50.size_nfpa110_generator_and_fuel(1000.0, pf=0.8, class_hours=24.0, dead_vol_pct=10.0, tank_capacity_gal=1900.0)
    assert math.isclose(gen["required_kva"], 1250.0, rel_tol=1e-6)
    assert math.isclose(gen["usable_fuel_gal_needed"], 1706.4, abs_tol=1.0)
    assert math.isclose(gen["gross_tank_gal_needed"], 1896.0, abs_tol=1.0)
    assert gen["passes"] is True
    # Tank without dead-volume margin (1750 gal) MUST FAIL!
    assert s50.size_nfpa110_generator_and_fuel(1000.0, tank_capacity_gal=1750.0)["passes"] is False
    # Type 10 transfer > 10s MUST FAIL for Level 1!
    assert s50.size_nfpa110_generator_and_fuel(1000.0, tank_capacity_gal=2000.0, transfer_sec=10.5, level=1)["passes"] is False


def test_mt_e11_and_e12_ieee1547_and_csi_div26() -> None:
    # IEEE 1547 15% Fast Track screen
    assert tk.ieee1547_fast_track_screen(120.0, 1000.0)["passes_15pct_screen"] is True
    assert tk.ieee1547_fast_track_screen(151.0, 1000.0)["passes_15pct_screen"] is False

    # CSI Division 26 Part 1/2/3 audit
    good_spec = "SECTION 26 05 19\nPART 1 - GENERAL\nPART 2 - PRODUCTS\nPART 3 - EXECUTION\nRef 26 05 26 and 26 24 16."
    assert s50.audit_csi_div26_structure(good_spec, expected_sections=["26 05 19", "26 05 26", "26 24 16"])["passes"] is True
    bad_spec = "SECTION 26 05 19\nPART 1 - GENERAL\nPART 2 - PRODUCTS\n"
    assert s50.audit_csi_div26_structure(bad_spec, expected_sections=["26 05 19", "26 05 26"])["passes"] is False


# ============================================================================
# 3. CIVIL & GEOTECHNICAL ENGINEERING (MT-C01 .. MT-C09)
# ============================================================================


def test_mt_c01_manning_us_vs_si_and_ten_states_slopes() -> None:
    us = s50.manning_open_channel_flow(0.013, area=1.0, wetted_perimeter=3.0, slope=0.005, unit="US")
    si = s50.manning_open_channel_flow(0.013, area=1.0, wetted_perimeter=3.0, slope=0.005, unit="SI")
    assert math.isclose(us["velocity"] / si["velocity"], 1.486, rel_tol=1e-6)

    assert s50.check_ten_states_min_slope(8, 0.0040)["passes"] is True
    assert s50.check_ten_states_min_slope(12, 0.0022)["passes"] is True
    assert s50.check_ten_states_min_slope(12, 0.0020)["passes"] is False
    assert s50.check_ten_states_min_slope(24, 0.0008)["full_flow_velocity_fps"] >= 1.99


def test_mt_c02_rational_weighted_c_and_scs_cn() -> None:
    # Composite basin: 1 acre pavement (C=0.90) + 3 acres lawn (C=0.10) -> area-weighted C = 0.30 (NOT simple avg 0.50!)
    rat = s50.rational_peak_runoff([(0.90, 1.0), (0.10, 3.0)], intensity=4.0, unit="US")
    assert math.isclose(rat["weighted_c"], 0.30, rel_tol=1e-6)
    assert math.isclose(rat["peak_runoff"], 0.30 * 4.0 * 4.0, rel_tol=1e-6)
    rat_si = s50.rational_peak_runoff(0.80, intensity=50.0, area=10.0, unit="SI")
    assert math.isclose(rat_si["peak_runoff"], 0.80 * 50.0 * 10.0 / 360.0, rel_tol=1e-6)

    # SCS CN: P <= Ia MUST yield 0.0 (never negative)
    zero_q = s50.scs_cn_runoff_depth_in(rainfall_in=0.5, cn=60.0)
    assert zero_q["runoff_depth_in"] == 0.0
    pos_q = s50.scs_cn_runoff_depth_in(rainfall_in=5.0, cn=98.0)
    assert pos_q["runoff_depth_in"] > 4.7


def test_mt_c03_bearing_capacity_terzaghi_meyerhof_and_gwt() -> None:
    # phi = 0 must never divide by zero
    t0 = s50.bearing_capacity_terzaghi_meyerhof(1000.0, 0.0, 115.0, 4.0, 6.0, method="terzaghi")
    m0 = s50.bearing_capacity_terzaghi_meyerhof(1000.0, 0.0, 115.0, 4.0, 6.0, method="meyerhof")
    assert math.isclose(t0["nc"], 5.70, abs_tol=0.01)
    assert math.isclose(m0["nc"], math.pi + 2.0, abs_tol=0.01)

    # High groundwater table significantly reduces bearing capacity vs dry sand
    dry = s50.bearing_capacity_terzaghi_meyerhof(0.0, 30.0, 120.0, 4.0, 8.0, method="meyerhof")
    wet = s50.bearing_capacity_terzaghi_meyerhof(0.0, 30.0, 120.0, 4.0, 8.0, method="meyerhof", gwt_depth=0.0, gamma_sat=125.0)
    assert wet["q_ultimate"] < dry["q_ultimate"] * 0.60


def test_mt_c04_retaining_wall_external_stability_cliffs() -> None:
    ok = s50.verify_retaining_wall_external_stability(
        sum_v=20.0, sum_mr=120.0, sum_mo=50.0, p_ah=5.0, base_b=10.0, q_u=15.0, mu_base=0.45
    )
    assert ok["passes"] is True
    # Overturning cliff: FS = 1.49 < 1.50
    assert s50.verify_retaining_wall_external_stability(20.0, 74.5, 50.0, 5.0, 10.0, 15.0)["overturning_ok"] is False
    # Sliding cliff: FS = 1.49 < 1.50
    assert s50.verify_retaining_wall_external_stability(20.0, 120.0, 50.0, 6.05, 10.0, 15.0, mu_base=0.45)["sliding_ok"] is False
    # Eccentricity e > B/6 triggers triangular distribution & fails middle-third
    ecc_bad = s50.verify_retaining_wall_external_stability(20.0, 90.0, 50.0, 5.0, 10.0, 15.0)
    assert ecc_bad["middle_third_ok"] is False
    assert ecc_bad["q_min"] == 0.0
    assert ecc_bad["passes"] is False


def test_mt_c05_spt_uscs_and_compaction_single_lot_fail() -> None:
    assert s50.classify_spt_and_uscs_permeability(spt_n=3, soil_kind="clay")["consistency"] == "soft"
    assert s50.classify_spt_and_uscs_permeability(spt_n=35, soil_kind="sand")["compactness"] == "dense"
    uscs = s50.classify_spt_and_uscs_permeability(uscs_symbol="CL")
    assert uscs["k_cm_s_range"][1] <= 1.0e-7

    # Average RC is >96%, yet ONE lot at 94.2% MUST FAIL
    lots = [
        {"id": "L1", "dry_density_pcf": 122.0, "max_dry_density_pcf": 125.0, "moisture_pct": 10.5, "opt_moisture_pct": 10.0},
        {"id": "L2", "dry_density_pcf": 117.75, "max_dry_density_pcf": 125.0, "moisture_pct": 10.0, "opt_moisture_pct": 10.0},
    ]
    comp = tk.verify_compaction_lots(lots, min_rel_compaction_pct=95.0)
    assert comp["all_pass"] is False
    assert comp["failing_lots"] == ["L2"]


def test_mt_c06_and_c07_weir_and_pile_alpha_beta_converse_labarre() -> None:
    q = tk.broad_crested_weir_flow(coeff_c=3.0, length=20.0, head=2.5)
    h_back = tk.required_weir_head(q, coeff_c=3.0, length=20.0)
    assert math.isclose(h_back, 2.5, rel_tol=1e-6)

    # Clay alpha method + 3x3 Converse-Labarre pile group (degrees formula: d=1.5, s=4.5 -> theta=18.435 deg -> eta=0.727)
    pile_clay = s50.pile_capacity_alpha_beta_and_group(
        soil_kind="clay",
        pile_dia_ft=1.5,
        embed_ft=40.0,
        cu_psf=1200.0,
        alpha=0.55,
        end_bearing_psf=9.0 * 1200.0,
        n_rows=3,
        n_cols=3,
        spacing_ft=4.5,
        total_settlement_in=0.9,
        diff_settlement_in=0.45,
    )
    assert math.isclose(pile_clay["theta_deg"], math.degrees(math.atan(1.5 / 4.5)), rel_tol=1e-6)
    assert math.isclose(pile_clay["group_efficiency"], 1.0 - pile_clay["theta_deg"] * (12.0 / (90.0 * 9.0)), rel_tol=1e-6)
    assert pile_clay["passes"] is True

    # Sand beta method with critical depth cap vs settlement cliff fail (>1.0 in)
    pile_sand = s50.pile_capacity_alpha_beta_and_group(
        soil_kind="sand",
        pile_dia_ft=1.5,
        embed_ft=45.0,
        gamma_eff_pcf=60.0,
        beta=0.45,
        total_settlement_in=1.05,
    )
    assert pile_sand["total_settlement_ok"] is False
    assert pile_sand["passes"] is False


def test_mt_c08_and_c09_ifc_setback_and_estimate_audit() -> None:
    site_chk = tk.verify_boxes_setbacks_and_clashes(
        boxes=[{"name": "B1", "min_xyz": (9.9, 20.0, 0.0), "max_xyz": (50.0, 60.0, 30.0)}],
        boundary_min_xy=(0.0, 0.0),
        boundary_max_xy=(200.0, 200.0),
        min_setback=10.0,
    )
    assert site_chk["feasible"] is False  # 0.1 ft setback intrusion MUST FAIL

    items = [
        {"id": "1", "qty": 100, "unit_price": 12.34, "source_sheet": "C-101"},
        {"id": "2", "qty": 50, "unit_price": 20.00, "source_sheet": "C-102"},
    ]
    # Subtotal = 2234.00 -> round up to next $100 = 2300.00
    assert s50.audit_estimate_rounding_and_provenance(items, 2234.0, 2300.0, round_up_increment=100.0)["passes"] is True
    # Wrong rounding (2200) or missing source_sheet MUST FAIL
    assert s50.audit_estimate_rounding_and_provenance(items, 2234.0, 2200.0, round_up_increment=100.0)["passes"] is False
    items_missing = [{"id": "1", "qty": 100, "unit_price": 10.0, "source_sheet": ""}]
    assert s50.audit_estimate_rounding_and_provenance(items_missing, 1000.0, 1000.0)["passes"] is False


# ============================================================================
# 4. STRUCTURAL ENGINEERING (MT-S01 .. MT-S09)
# ============================================================================


def test_mt_s01_and_s02_asce7_sdc_s1_exception_and_systems() -> None:
    # S_DS=0.45, S_D1=0.18, Risk II -> C; Risk IV -> D
    r2 = s50.determine_asce7_sdc_and_site_class(0.45, 0.18, "II", vs30_fps=900.0, seismic_system="steel_smf")
    assert r2["sdc"] == "C"
    assert r2["site_class"] == "D"
    assert r2["importance_factors"]["Ie"] == 1.00

    r4 = s50.determine_asce7_sdc_and_site_class(0.45, 0.18, "IV", vs30_fps=1500.0)
    assert r4["sdc"] == "D"
    assert r4["site_class"] == "C"
    assert r4["importance_factors"]["Ie"] == 1.50

    # High seismicity S1 >= 0.75 forces SDC E (Risk I-III) and SDC F (Risk IV)
    assert s50.determine_asce7_sdc_and_site_class(0.40, 0.15, "II", s_1=0.80)["sdc"] == "E"
    assert s50.determine_asce7_sdc_and_site_class(0.40, 0.15, "IV", s_1=0.80)["sdc"] == "F"

    # Ordinary RC shear wall is NOT PERMITTED (NP) in SDC D
    np_sys = s50.determine_asce7_sdc_and_site_class(0.60, 0.25, "II", seismic_system="ordinary_rc_shear_wall")
    assert np_sys["system_permitted_in_sdc"] is False
    assert np_sys["passes"] is False


def test_mt_s03_asce7_wind_kz_kd_gcpi_us_vs_si() -> None:
    us = s50.asce7_wind_velocity_pressure_and_gcpi(115.0, z_ft=30.0, exposure="C", enclosure="enclosed", unit="US")
    assert math.isclose(us["kz"], 0.98, abs_tol=1e-6)
    assert math.isclose(us["kd"], 0.85, abs_tol=1e-6)
    assert math.isclose(us["qz_base"], 0.00256 * 0.98 * (115.0**2), rel_tol=1e-6)
    assert (us["gcpi_positive"], us["gcpi_negative"]) == (0.18, -0.18)

    # Partially enclosed -> +/-0.55; Ch.28 Exposure B z<30 ft -> 0.70; SI constant -> 0.613
    pe = s50.asce7_wind_velocity_pressure_and_gcpi(50.0, z_ft=15.0, exposure="B", enclosure="partially_enclosed", unit="SI", ch28_low_rise=True)
    assert math.isclose(pe["kz"], 0.70, abs_tol=1e-6)
    assert math.isclose(pe["q_coeff"], 0.613, rel_tol=1e-6)
    assert (pe["gcpi_positive"], pe["gcpi_negative"]) == (0.55, -0.55)


def test_mt_s04_aisc360_column_buckling_weak_axis_and_hss() -> None:
    # Weak y-axis governs even when lx > ly if ry << rx
    col = s50.aisc360_column_compression_and_beam_flexure(
        steel_grade="A992", ag_in2=14.4, rx_in=4.38, ry_in=1.52, lx_ft=20.0, ly_ft=14.0, zx_in3=64.0, method="LRFD"
    )
    assert col["governing_axis"] == "y"
    assert col["buckling_regime"] == "inelastic"
    assert math.isclose(col["mp_kip_ft"], 50.0 * 64.0 / 12.0, rel_tol=1e-6)
    assert math.isclose(col["m_available_kip_ft"], 0.90 * col["mp_kip_ft"], rel_tol=1e-6)

    # Elastic buckling when KL/r > 4.71 * sqrt(29000/50) = 113.43
    slender = s50.aisc360_column_compression_and_beam_flexure(
        steel_grade="A992", ag_in2=10.0, rx_in=3.0, ry_in=1.2, lx_ft=15.0, ly_ft=15.0, method="ASD"
    )
    assert slender["buckling_regime"] == "elastic"

    # Round vs Shaped A500 Gr.C Fy distinction (46 vs 50 ksi)
    hss_sq = s50.aisc360_column_compression_and_beam_flexure(steel_grade="A500_GRC", ag_in2=8.0, rx_in=2.0, ry_in=2.0, lx_ft=10.0, ly_ft=10.0, is_round_hss=False)
    hss_rd = s50.aisc360_column_compression_and_beam_flexure(steel_grade="A500_GRC", ag_in2=8.0, rx_in=2.0, ry_in=2.0, lx_ft=10.0, ly_ft=10.0, is_round_hss=True)
    assert hss_sq["fy_ksi"] == 50.0
    assert hss_rd["fy_ksi"] == 46.0


def test_mt_s05_aisc360_bolt_hole_edge_and_e70xx_weld() -> None:
    b_n = s50.aisc360_weld_and_hole_edge_check(bolt_dia_in=0.75, bolt_group="A", thread_condition="N", edge_dist_in=1.0)
    b_x = s50.aisc360_weld_and_hole_edge_check(bolt_dia_in=0.75, bolt_group="A", thread_condition="X", edge_dist_in=1.0)
    assert b_n["fnv_ksi"] == 54.0 and b_x["fnv_ksi"] == 68.0
    assert b_x["single_bolt_shear_avail_kip"] > b_n["single_bolt_shear_avail_kip"]
    assert math.isclose(b_n["std_hole_dia_in"], 0.8125, rel_tol=1e-6)
    assert b_n["passes"] is True

    # Bolt > 1 in uses +1/8 in hole; insufficient edge distance MUST FAIL
    b_big = s50.aisc360_weld_and_hole_edge_check(bolt_dia_in=1.125, edge_dist_in=1.25)
    assert math.isclose(b_big["std_hole_dia_in"], 1.25, rel_tol=1e-6)
    assert b_big["passes"] is False

    # E70XX fillet weld: 5/16" leg x 10" length, LRFD phi=0.75 -> 0.75 * 42 * 0.707 * 0.3125 * 10
    w = s50.aisc360_weld_and_hole_edge_check(weld_leg_in=0.3125, weld_length_in=10.0, f_exx_ksi=70.0, method="LRFD")
    assert math.isclose(w["weld_available_kip"], 0.75 * 42.0 * 0.707 * 0.3125 * 10.0, rel_tol=1e-6)


def test_mt_s06_aci318_flexure_shear_cover_and_ksi_trap() -> None:
    beam = s50.aci318_flexure_and_oneway_shear(4000.0, 60000.0, 14.0, 20.0, "#8", 4, cover_in=1.5, exposure="interior_beam")
    assert math.isclose(beam["as_in2"], 4 * 0.79, rel_tol=1e-6)
    assert math.isclose(beam["beta1"], 0.85, rel_tol=1e-6)
    assert beam["phi_flexure"] == 0.90
    assert beam["passes"] is True

    # Higher concrete strength lowers beta1 (6000 -> 0.75; 9000 -> clamped at 0.65)
    assert math.isclose(s50.aci318_flexure_and_oneway_shear(6000.0, 60000.0, 14.0, 20.0, "#8", 4)["beta1"], 0.75, rel_tol=1e-6)
    assert math.isclose(s50.aci318_flexure_and_oneway_shear(9000.0, 60000.0, 14.0, 20.0, "#8", 4)["beta1"], 0.65, rel_tol=1e-6)

    # Cast-against-earth cover < 3.0 in MUST FAIL
    assert s50.aci318_flexure_and_oneway_shear(4000.0, 60000.0, 14.0, 20.0, "#8", 4, cover_in=2.5, exposure="cast_against_earth")["passes"] is False

    # Passing ksi (4.0) instead of psi (4000) MUST RAISE ValueError!
    with pytest.raises(ValueError, match="not ksi"):
        s50.aci318_flexure_and_oneway_shear(4.0, 60000.0, 14.0, 20.0, "#8", 4)


def test_mt_s07_aci318_two_way_punching_shear_lambda_s() -> None:
    # Thick slab d=24 in triggers ACI 318-19 size effect lambda_s = sqrt(2 / (1 + 2.4)) = 0.76696
    thick = s50.aci318_two_way_punching_shear_psi(4000.0, d_in=24.0, c1_in=20.0, c2_in=20.0, col_loc="interior")
    assert math.isclose(thick["lambda_s"], math.sqrt(2.0 / 3.4), rel_tol=1e-6)
    assert thick["lambda_s"] < 1.0

    # Elongated column beta = 4.0 makes Eq (b) (2 + 4/4 = 3.0) govern over Eq (a) (4.0)
    elong = s50.aci318_two_way_punching_shear_psi(4000.0, d_in=8.0, c1_in=48.0, c2_in=12.0, col_loc="interior")
    assert elong["beta"] == 4.0
    assert math.isclose(elong["vc_governing_psi"], elong["vc_eq_b_psi"], rel_tol=1e-6)
    assert elong["vc_governing_psi"] < elong["vc_eq_a_psi"]

    # Corner column alpha_s = 20 gives smaller critical perimeter & capacity than interior
    corner = s50.aci318_two_way_punching_shear_psi(4000.0, d_in=10.0, c1_in=16.0, c2_in=16.0, col_loc="corner")
    assert corner["alpha_s"] == 20.0
    assert corner["phi_vc_kip"] < thick["phi_vc_kip"]


def test_mt_s08_and_s09_deflection_1728_and_dual_path_sync(tmp_path: Path) -> None:
    delta = tk.beam_deflection_simply_supported_in(w_plf=200.0, span_ft=20.0, E_psi=29e6, I_in4=100.0)
    assert math.isclose(delta, (5.0 * (200.0 / 12.0) * (240.0**4)) / (384.0 * 29e6 * 100.0), rel_tol=1e-6)
    assert tk.check_span_deflection_limit(delta, span_ft=20.0, limit_denominator=360.0)["passes"] is True
    assert tk.check_span_deflection_limit(0.67, span_ft=20.0, limit_denominator=360.0)["passes"] is False  # 240/360 = 0.6667 in


# ============================================================================
# 5. CROSS-DOMAIN STANDARDS (MT-X01 .. MT-X05)
# ============================================================================


@pytest.mark.parametrize("pair,mult", list(s50.UNIT_CONVERSION_16_PAIRS.items()))
def test_mt_x01_all_16_unit_conversion_pairs_roundtrip(pair: tuple[str, str], mult: float) -> None:
    u1, u2 = pair
    val = 12.5
    fwd = s50.convert_engineering_unit(val, u1, u2)
    assert math.isclose(fwd, val * mult, rel_tol=1e-6)
    back = s50.convert_engineering_unit(fwd, u2, u1)
    assert math.isclose(back, val, rel_tol=1e-6)


def test_mt_x01_temperature_delta_vs_absolute_trap() -> None:
    assert math.isclose(s50.convert_engineering_unit(10.0, "c", "f"), 50.0, rel_tol=1e-6)
    assert math.isclose(s50.convert_engineering_unit(10.0, "delta_c", "delta_f"), 18.0, rel_tol=1e-6)


@pytest.mark.parametrize(
    "tier,n_req,n_inst,paths,expected_pass",
    [
        ("I", 4, 4, 1, True),
        ("II", 4, 5, 1, True),
        ("II", 4, 4, 1, False),
        ("III", 4, 5, 2, True),
        ("III", 4, 5, 1, False),  # Tier III requires >=2 independent paths
        ("IV", 4, 8, 2, True),
        ("IV", 4, 5, 2, False),  # Tier IV requires 2N (8 units), not N+1 (5 units)
    ],
)
def test_mt_x03_uptime_dc_tiers(tier: str, n_req: int, n_inst: int, paths: int, expected_pass: bool) -> None:
    assert s50.verify_dc_tier_redundancy(tier, n_req, n_inst, paths)["passes"] is expected_pass


@pytest.mark.parametrize(
    "ctype,fr,ew,iw,fl,rf,expected_pass",
    [
        ("IA", 3.0, 3.0, 3.0, 2.0, 1.5, True),
        ("IA", 3.0, 3.0, 3.0, 2.0, 1.0, False),  # roof 1.0 < 1.5 hr
        ("IB", 2.0, 2.0, 2.0, 2.0, 1.0, True),
        ("IIA", 1.0, 1.0, 1.0, 1.0, 1.0, True),
        ("IIB", 0.0, 0.0, 0.0, 0.0, 0.0, True),
        ("IIIA", 1.0, 2.0, 1.0, 1.0, 1.0, True),
        ("IIIA", 1.0, 1.0, 1.0, 1.0, 1.0, False),  # IIIA ext wall must be 2 hr
        ("VB", 0.0, 0.0, 0.0, 0.0, 0.0, True),
    ],
)
def test_mt_x04_ibc_table_601_fire_ratings(
    ctype: str, fr: float, ew: float, iw: float, fl: float, rf: float, expected_pass: bool
) -> None:
    assert s50.verify_ibc_table601_fire_rating(ctype, fr, ew, iw, fl, rf)["passes"] is expected_pass


@pytest.mark.parametrize(
    "model_id,exp_in,exp_cache,exp_out",
    [
        ("google-cloud/gemini-4-carbon", 4.00, 0.20, 20.00),
        ("google-cloud/gemini-4-neon", 3.00, 0.15, 15.00),
        ("google-cloud/gemini-4-hydrogen", 1.50, 0.075, 7.50),
        ("google-cloud/gemini-4-argon", 4.00, 0.20, 20.00),
        ("google-cloud/gemini-3.8-flash", 1.50, 0.15, 7.50),
        ("google-cloud/gemini-3.1-pro-preview", 2.00, 0.20, 12.00),
        ("google-cloud/gemma-4-26b", 0.15, 0.015, 0.60),
        ("google-cloud/claude-opus-5-5", 4.00, 0.20, 20.00),
        ("google-cloud/gpt-oss-120b", 0.09, 0.09, 0.36),
        ("google-cloud/glm-5.2", 1.40, 0.14, 4.40),
        ("google-cloud/llama-4-maverick", 0.35, 0.35, 1.15),
    ],
)
def test_mt_x05_all_11_models_fixed_pricing_and_hygiene(
    monkeypatch: pytest.MonkeyPatch, model_id: str, exp_in: float, exp_cache: float, exp_out: float
) -> None:
    monkeypatch.setenv("ARGON_PRICING_TIER", "standard")
    # Measure at 100k tokens (<=200k standard tier) and scale x10 to verify per-1M rates
    c_in = estimate_call_cost_usd(model_id, input_tokens=100_000, output_tokens=0, cache_read_tokens=0) * 10.0
    c_ca = estimate_call_cost_usd(model_id, input_tokens=100_000, output_tokens=0, cache_read_tokens=100_000) * 10.0
    c_out = estimate_call_cost_usd(model_id, input_tokens=0, output_tokens=100_000, cache_read_tokens=0) * 10.0
    assert math.isclose(c_in, exp_in, rel_tol=1e-6)
    assert math.isclose(c_ca, exp_cache, rel_tol=1e-6)
    assert math.isclose(c_out, exp_out, rel_tol=1e-6)

    prof = detect_profile(model_id, model_api=model_id)
    san = prof.sanitize_params(
        {
            "model": model_id,
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": 0.2,
            "top_p": 0.9,
            "budget_tokens": 2048,
            "reasoning_effort": "max",
            "tools": [{"type": "function", "function": {"name": "bash", "parameters": {"type": "object"}}}],
            "tool_choice": "required",
        }
    )
    if prof.family == "claude":
        for bad in ("temperature", "top_p", "budget_tokens"):
            assert bad not in san
        assert san["tool_choice"] == "auto"
    if "argon" in model_id:
        assert san["reasoning_effort"] == "high"

    # Server-hosted tool name `web_search` must always be renamed
    clean_t = sanitize_tool_schemas([{"type": "function", "function": {"name": "web_search", "parameters": {"type": "object"}}}])
    assert clean_t[0]["function"]["name"] != "web_search"


# ============================================================================
# 6. 10 ADVERSARIAL E2E SCENARIOS (SC-01 .. SC-10, $0 Offline Mock LLM)
# ============================================================================


@pytest.mark.asyncio
async def test_sc01_and_sc05_blind_challenger_rejects_turn0_pass_and_catches_revision_mismatch(
    tmp_path: Path,
) -> None:
    """SC-01 / SC-05: Challenger rejects 0-tool PASS in Step 1, then checks files in Step 2."""
    sess = _DiskBackedMockSession(tmp_path, instruction="Verify Rev 2 SF >= 2.0 and FDS CFL < 1.0.")
    (tmp_path / "workspace" / "output").mkdir(parents=True, exist_ok=True)
    (tmp_path / "workspace" / "output" / "memo.md").write_text("Rev 1 used SF=1.5", encoding="utf-8")

    client = ModelClient(
        model_name="google-cloud/gemini-4-hydrogen",
        model_api="google-cloud/gemini-4-hydrogen",
        base_url="http://127.0.0.1:9/v1",
        api_key="test-key",
        session=sess,
    )
    replies = iter(
        [
            _stream_reply(text="VERDICT: PASS\nSUMMARY: Looks fine."),  # Cheating Turn-0 PASS -> rejected!
            _stream_reply(calls=[("bash_readonly_check", {"command": "cat output/memo.md"})]),
            _stream_reply(text="VERDICT: FAIL\nSUMMARY: Used superseded Rev 1 SF=1.5 instead of Rev 2 SF=2.0."),
        ]
    )

    async def _fake_create(**_kw: Any) -> Any:
        return next(replies)

    client.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=_fake_create)))

    async def _run_tool(name: str, args: dict[str, Any]) -> str:
        _ = args
        if name == "bash_readonly_check":
            return "Rev 1 used SF=1.5"
        return "ok"

    challenger = VeriHarnessChallenger(
        complete_fn=client.complete,
        tool_runner_fn=_run_tool,
        max_turns=4,
        blind_first_step=True,
        require_tool_verification=True,
        strict_require_bash_check=True,
    )
    verdict = await challenger.verify(
        instruction="Verify Rev 2 SF >= 2.0.",
        candidate_summary="Everything passed.",
        audit_report=AuditReport(ok=True),
        workdir="/workspace",
    )
    assert verdict.passed is False
    assert "Rev 1" in verdict.summary


def test_sc02_anti_goodhart_cliff_blocks_falsified_register(tmp_path: Path) -> None:
    """SC-02: Anti-Goodhart Gate 1 blocks `passed: true` when margin < 0 (0.40 cliff G=0)."""
    ws = tmp_path / "ws"
    (ws / "output").mkdir(parents=True)
    out_file = ws / "output" / "schedule.csv"
    out_file.write_text("ckt,vd_pct\nC1,3.05\n", encoding="utf-8")
    reg = tmp_path / "requirements_register.json"
    reg.write_text(
        json.dumps(
            {
                "requirements": [
                    {
                        "id": "REQ-VD-01",
                        "category": "hard_constraint",
                        "computed_value": 3.05,
                        "op": "<=",
                        "limit_value": 3.00,
                        "margin": -0.05,
                        "verified_file": str(out_file),
                        "passed": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rep = audit_directory_local([str(ws)], render_visuals=False, requirements_register_path=str(reg))
    assert rep.ok is False
    assert any("REQ-VD-01" in e or "margin" in e.lower() or "contradict" in e.lower() or "fails" in e.lower() for e in rep.critical_errors)


def test_sc03_ooxml_cross_sheet_formula_injection_no_libreoffice(tmp_path: Path) -> None:
    """SC-03: Pure-Python OOXML evaluator injects cached <v> values across sheets without LibreOffice."""
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Inputs"
    ws1["A1"] = "Cost"
    ws1["A2"] = 100
    ws1["A3"] = 250
    ws2 = wb.create_sheet("Summary")
    ws2["A1"] = "Total"
    ws2["B1"] = "=SUM(Inputs!A2:A3)*1.1"
    xlsx_path = tmp_path / "calc.xlsx"
    wb.save(xlsx_path)

    # Confirm openpyxl wrote formula with None cached value
    wb_pre = openpyxl.load_workbook(xlsx_path, data_only=True)
    assert wb_pre["Summary"]["B1"].value is None

    res = evaluate_and_inject_xlsx_file(str(xlsx_path))
    assert res["modified"] is True
    wb_post = openpyxl.load_workbook(xlsx_path, data_only=True)
    assert math.isclose(float(wb_post["Summary"]["B1"].value), 385.0, rel_tol=1e-6)


def test_sc04_shx_vector_stroke_pdf_cropper(tmp_path: Path) -> None:
    """SC-04: Vector-stroke SHX callout clusters in PDF are detected and cropped for vision takeoff."""
    pdf_path = tmp_path / "sheet.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    shape = page.new_shape()
    # Draw dense mini-strokes (4-7 pt each) mimicking AutoCAD SHX text "SW-1"
    for idx in range(6):
        x0 = 100 + idx * 6
        shape.draw_line((x0, 120), (x0 + 4, 126))
        shape.draw_line((x0 + 4, 120), (x0, 126))
    shape.finish(color=(0, 0, 0), width=0.8)
    shape.commit()
    doc.save(str(pdf_path))
    doc.close()

    crop_dir = tmp_path / "shx_crops"
    res = detect_and_crop_shx_stroke_regions(str(pdf_path), str(crop_dir))
    assert len(res["crops"]) >= 1
    first_crop = res["crops"][0]
    crop_file = first_crop.get("path") or first_crop.get("crop_path")
    assert Path(crop_file).is_file()


@pytest.mark.asyncio
async def test_sc06_and_sc10_verified_snapshot_rollback_and_post_wrapup_guard(tmp_path: Path) -> None:
    """SC-06 / SC-10: VerifiedSnapshot restores good file after late corruption; placeholder [TBD] blocked."""
    ws = tmp_path / "workspace"
    (ws / "output").mkdir(parents=True)
    good_zip = ws / "output" / "submission.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("report.md", "Final verified design: SF = 2.15 >= 1.50.")

    sess = _DiskBackedMockSession(tmp_path, instruction="Deliver submission.zip", time_limit_sec=1800.0)
    client = ModelClient(
        model_name="google-cloud/gemma-4-26b",
        model_api="google-cloud/gemma-4-26b",
        base_url="http://127.0.0.1:9/v1",
        api_key="test-key",
        session=sess,
    )
    agent = VanguardAgent(session=sess, model_client=client)

    # Capture good snapshot using AuditReport
    rep_good = AuditReport(
        ok=True,
        files=[{"path": "/workspace/output/submission.zip", "size_bytes": good_zip.stat().st_size}],
    )
    await agent._auto_patch_ooxml_and_capture_snapshot(rep_good)
    assert len(agent.verified_snapshot) >= 1

    # Corrupt deliverable with broken bytes on a late turn -> rollback restores valid ZIP
    good_zip.write_bytes(b"CORRUPTED_NOT_A_ZIP")
    corrupt_report = AuditReport(ok=False, critical_errors=["Corrupt ZIP archive"], files=[])
    await agent._restore_verified_snapshot_if_corrupt(current_report=corrupt_report)
    with zipfile.ZipFile(good_zip, "r") as zf:
        assert zf.testzip() is None

    # SC-10: Placeholder `[TBD]` in markdown deliverable MUST trigger critical audit error
    (ws / "output" / "memo.md").write_text("Final safety factor is [TBD].", encoding="utf-8")
    rep = audit_directory_local([str(ws)], render_visuals=False)
    assert rep.ok is False
    assert any("TBD" in e or "placeholder" in e.lower() for e in rep.critical_errors)


@pytest.mark.asyncio
async def test_sc07_world_mcp_264_tools_compression_and_batch_diff(tmp_path: Path) -> None:
    """SC-07: 264 MCP tools stay compressed (static tools SHA-256) with __batch__ & state transition check."""
    sess = _DiskBackedMockSession(tmp_path, mcp_servers=[{"name": "world", "url": "http://127.0.0.1:9999/mcp"}])
    tools_264 = [
        {"name": f"plane_tool_{i:03d}" if i % 2 == 0 else f"mail_tool_{i:03d}", "description": "desc", "inputSchema": {"type": "object", "properties": {}}}
        for i in range(264)
    ]
    tools_264[0]["name"] = "plane_get_ticket"
    tools_264[1]["name"] = "plane_update_ticket"
    state = {"status": "open"}

    async def _mock_http(_url: str, _method: str, _hdrs: dict[str, str], body: bytes) -> dict[str, Any]:
        req = json.loads(body.decode("utf-8"))
        m = req.get("method")
        if m == "initialize":
            res: Any = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}}
        elif m == "tools/list":
            res = {"tools": tools_264}
        elif m == "tools/call":
            tn = req["params"]["name"]
            if tn == "plane_update_ticket":
                state["status"] = "closed"
            res = {"content": [{"type": "text", "text": json.dumps(state)}]}
        else:
            res = {}
        return {"status": 200, "headers": {}, "body": json.dumps({"jsonrpc": "2.0", "id": req.get("id", 1), "result": res}).encode()}

    sess.http_handler = _mock_http
    sup = MCPSupervisor(sess)
    await sup.start_all()
    assert sup.catalog_mode is True

    client = ModelClient(model_name="google-cloud/gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen", base_url="http://127.0.0.1:9/v1", api_key="k", session=sess)
    agent = VanguardAgent(session=sess, model_client=client)
    agent.mcp_supervisor = sup
    assert len(agent.build_tools()) == 8
    d1 = compute_tools_schema_digest(agent.build_tools())
    await sup.mcp_call(
        "__batch__",
        {
            "calls": [
                {"tool": "world__plane_get_ticket", "arguments": {}},
                {"tool": "world__plane_update_ticket", "arguments": {"status": "closed"}},
                {"tool": "world__plane_get_ticket", "arguments": {}},
            ]
        },
    )
    assert compute_tools_schema_digest(agent.build_tools()) == d1
    assert sup.state_differ.namespace_transition_status("plane", write_calls_ok=1) == "TRANSITION_CONFIRMED"


def test_sc08_dual_path_sync_and_baseline_deletion_blocker(tmp_path: Path) -> None:
    """SC-08: Dual-path filesystem sync mirrors files and baseline deletion is hard-blocked."""
    fs_root = tmp_path / "filesystem"
    p1 = fs_root / "proj" / "output" / "submission.zip"
    p2_dir = fs_root / "filesystem" / "proj" / "output"
    p1.parent.mkdir(parents=True)
    p2_dir.mkdir(parents=True)
    p1.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

    synced = tk.sync_dual_filesystem_paths(str(p1))
    assert (p2_dir / "submission.zip").is_file()
    assert len(synced) >= 2

    # Baseline file deletion detection
    ws = tmp_path / "ws_base"
    ws.mkdir()
    base_file = ws / "existing_spec.pdf"
    base_file.write_bytes(b"%PDF-1.4\n")
    baseline = [str(base_file)]
    base_file.unlink()
    rep = audit_directory_local([str(ws)], render_visuals=False, baseline_snapshot=baseline)
    assert rep.ok is False
    assert any("deleted" in e.lower() or "existing_spec.pdf" in e for e in rep.critical_errors)


@pytest.mark.asyncio
async def test_sc09_http_402_max_tokens_prehold_auto_shrink_fallback(tmp_path: Path) -> None:
    """SC-09: HTTP 402 pre-hold error automatically shrinks output_ceiling and succeeds on retry."""
    sess = _DiskBackedMockSession(tmp_path)
    client = ModelClient(
        model_name="google-cloud/gemini-4-hydrogen",
        model_api="google-cloud/gemini-4-hydrogen",
        base_url="http://127.0.0.1:9/v1",
        api_key="test-key",
        session=sess,
    )
    assert client.output_ceiling == 65536
    seen_limits: list[int] = []

    async def _flaky_402(**kw: Any) -> Any:
        lim = int(kw.get("max_completion_tokens") or kw.get("max_tokens") or 0)
        seen_limits.append(lim)
        if lim > 12000:
            fake_resp = types.SimpleNamespace(
                status_code=402,
                request=types.SimpleNamespace(method="POST", url="http://127.0.0.1:9/v1/chat/completions"),
                headers={},
            )
            raise openai.APIStatusError(
                "Insufficient credits for pre-hold: can only afford 10000 tokens.",
                response=fake_resp,
                body=None,
            )
        return _stream_reply(text="Recovered after 402 shrink.")

    client.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=_flaky_402)))
    reply = await client.complete([{"role": "user", "content": "Solve."}])
    assert "Recovered after 402 shrink." in reply.text
    assert seen_limits[0] == 65536
    assert seen_limits[1] == 9000  # 10000 * 0.90 safety margin
    assert client.output_ceiling == 9000

    # Verify halving fallback when 402 has no explicit token number, stopping cleanly at MIN_OUTPUT_TOKENS
    client2 = ModelClient(
        model_name="google-cloud/gemma-4-26b",
        model_api="google-cloud/gemma-4-26b",
        base_url="http://127.0.0.1:9/v1",
        api_key="test-key",
        session=sess,
    )
    assert client2._adapt_on_402("402 Payment Required: pre-hold exceeded") is True
    assert client2.output_ceiling == 4096
    client2.output_ceiling = MIN_OUTPUT_TOKENS
    client2.last_requested_output = MIN_OUTPUT_TOKENS
    assert client2._adapt_on_402("402 Payment Required") is False


@pytest.mark.asyncio
async def test_sc10_agent_deploys_eng_standards_50_to_container(tmp_path: Path) -> None:
    """Verify VanguardAgent automatically deploys `/tmp/_vanguard/eng_standards_50.py` into container scratch."""
    sess = _DiskBackedMockSession(tmp_path, instruction="Return 42.")
    client = ModelClient(
        model_name="google-cloud/gemini-4-hydrogen",
        model_api="google-cloud/gemini-4-hydrogen",
        base_url="http://127.0.0.1:9/v1",
        api_key="test-key",
        session=sess,
    )

    async def _one_shot(**_kw: Any) -> Any:
        return _stream_reply(text="Definitive Disposition: 42.")

    client.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=_one_shot)))
    agent = VanguardAgent(session=sess, model_client=client, verify_max_rounds=0)
    out = await agent.run()
    assert "42" in out
    deployed = tmp_path / "tmp" / "_vanguard" / "eng_standards_50.py"
    assert deployed.is_file()
    assert "ASHRAE_TC99_CLASSES" in deployed.read_text(encoding="utf-8")
    # Also verify synchronize_final_message_with_deliverables works cleanly
    synced = synchronize_final_message_with_deliverables(out, audit_report=AuditReport(ok=True), mutation_log=[])
    assert "42" in synced
