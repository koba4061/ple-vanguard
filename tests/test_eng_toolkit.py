# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Comprehensive unit tests for ``vanguard.eng_toolkit``."""

from __future__ import annotations

import itertools
import math
from pathlib import Path
import random
import re
import subprocess
import sys
from typing import Any
import warnings
import zipfile

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from vanguard import eng_toolkit as tk  # noqa: E402

# Secret scanner check mirroring upstream submission gate without secret-like literals
SECRET_SCANNER_RE = re.compile(
    r"(?:sk-(?:ant-|proj-)?|AIza|gh[pousr]_|hf_|xox[baprs]-)[A-Za-z0-9_-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)


def _write_minimal_xlsx(
    path: Path,
    cell_xml: str = '<c r="A1"><f>1+1</f><v>2</v></c>',
) -> None:
    """Create a valid minimal OOXML .xlsx file using pure stdlib zipfile."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/spreadsheetml" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Summary" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/spreadsheetml">'
        f'<sheetData><row r="1">{cell_xml}</row></sheetData>'
        "</worksheet>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


# ============================================================================
# 1. Unit Conversion & Dimensional Assertions
# ============================================================================


def test_unit_constants_and_temperature_conversions() -> None:
    assert tk.IN_PER_FT == 12.0
    assert tk.IN2_PER_FT2 == 144.0
    assert tk.IN3_PER_FT3 == 1728.0
    assert tk.LBF_PER_KIP == 1000.0
    assert tk.PSI_TO_PSF == 144.0
    assert tk.PSF_TO_PSI == pytest.approx(1.0 / 144.0, rel=1e-15)
    assert tk.FT_H2O_TO_PSI == 0.4335
    assert tk.KW_TO_BTUH == 3412.142
    assert tk.TON_REFRIG_TO_BTUH == 12000.0

    assert tk.C_TO_F(0.0) == pytest.approx(32.0)
    assert tk.C_TO_F(100.0) == pytest.approx(212.0)
    assert tk.C_TO_F(-40.0) == pytest.approx(-40.0)
    assert tk.F_TO_C(32.0) == pytest.approx(0.0)
    assert tk.F_TO_C(212.0) == pytest.approx(100.0)
    assert tk.F_TO_C(-40.0) == pytest.approx(-40.0)
    assert tk.F_TO_C(tk.C_TO_F(37.5)) == pytest.approx(37.5, rel=1e-14)


def test_beam_deflection_simply_supported_in_and_limits() -> None:
    # Steel W-beam: w = 1200 plf (100 lbf/in), L = 20 ft (240 in), E = 29e6 psi, I = 500 in^4
    defl = tk.beam_deflection_simply_supported_in(
        w_plf=1200.0,
        span_ft=20.0,
        E_psi=29_000_000.0,
        I_in4=500.0,
    )
    expected = (5.0 * 100.0 * (240.0**4)) / (384.0 * 29_000_000.0 * 500.0)
    assert defl == pytest.approx(expected, rel=1e-14)
    # Verify 1728x trap avoided (L^4 in^4 / 12 in/ft = 1728 factor)
    wrong_no_1728 = (5.0 * 1200.0 * (20.0**4)) / (384.0 * 29_000_000.0 * 500.0)
    assert defl == pytest.approx(wrong_no_1728 * 1728.0, rel=1e-14)

    chk = tk.check_span_deflection_limit(defl, span_ft=20.0, limit_denominator=360.0)
    assert chk["allowable_in"] == pytest.approx(240.0 / 360.0)
    assert chk["passes"] is True

    with pytest.raises(ValueError):
        tk.beam_deflection_simply_supported_in(100.0, 20.0, E_psi=0.0, I_in4=100.0)
    with pytest.raises(ValueError):
        tk.beam_deflection_simply_supported_in(100.0, -5.0, E_psi=29e6, I_in4=100.0)


# ============================================================================
# 2. NIST Handbook 135 (FEMP) Life-Cycle Costing
# ============================================================================


def test_spv_upv_and_upv_star_factors_including_edge_cases() -> None:
    assert tk.spv_factor(0.03, 0) == 1.0
    assert tk.spv_factor(0.03, 25) == pytest.approx(1.0 / (1.03**25), rel=1e-14)

    # UPV matches brute-force sum
    d = 0.03
    expected_upv = sum((1.0 + d) ** (-t) for t in range(1, 26))
    assert tk.upv_factor(d, 25) == pytest.approx(expected_upv, rel=1e-13)
    assert tk.upv_factor(0.0, 25) == pytest.approx(25.0, rel=1e-15)
    assert tk.upv_factor(1e-14, 25) == pytest.approx(
        sum((1.0 + 1e-14) ** (-t) for t in range(1, 26)), rel=1e-14
    )

    # UPV* matches brute-force sum for general d != e
    e = 0.015
    expected_upv_star = sum(((1.0 + e) / (1.0 + d)) ** t for t in range(1, 26))
    assert tk.upv_star_factor(d, e, 25) == pytest.approx(expected_upv_star, rel=1e-13)

    # UPV* edge-case: d == e exactly and |d - e| < 1e-12
    assert tk.upv_star_factor(0.03, 0.03, 25) == pytest.approx(25.0, rel=1e-15)
    near_e = 0.03 + 5e-13
    expected_near = math.fsum(((1.0 + near_e) / (1.0 + 0.03)) ** t for t in range(1, 26))
    assert tk.upv_star_factor(0.03, near_e, 25) == pytest.approx(expected_near, rel=1e-15)
    assert tk.upv_star_factor(0.03, 0.0, 20) == pytest.approx(tk.upv_factor(0.03, 20), rel=1e-14)


def test_compute_nist135_lcc_breakdown_and_femp_25yr_warning() -> None:
    res = tk.compute_nist135_lcc(
        initial_cost=250_000.0,
        discount_rate=0.03,
        years=25,
        annual_energy_cost=18_000.0,
        annual_water_cost=4_500.0,
        annual_omr_cost=3_200.0,
        energy_escalation_rate=0.01,
        water_escalation_rate=0.02,
        omr_escalation_rate=0.0,
        replacements=[(15, 40_000.0)],
        residual_value=15_000.0,
    )
    for key in (
        "initial",
        "energy_pv",
        "water_pv",
        "omr_pv",
        "replacement_pv",
        "residual_pv",
        "total_lcc",
    ):
        assert key in res

    assert res["femp_25yr_exceeded"] is False
    assert res["warnings"] == []
    assert res["replacement_pv"] == pytest.approx(40_000.0 * tk.spv_factor(0.03, 15))
    assert res["residual_pv"] == pytest.approx(15_000.0 * tk.spv_factor(0.03, 25))
    expected_total = (
        res["initial"]
        + res["energy_pv"]
        + res["water_pv"]
        + res["omr_pv"]
        + res["replacement_pv"]
        - res["residual_pv"]
    )
    assert res["total_lcc"] == pytest.approx(expected_total, rel=1e-14)

    # Test FEMP > 25 year warning & optional capping
    with pytest.warns(UserWarning, match="25-year"):
        res_30 = tk.compute_nist135_lcc(
            initial_cost=100_000.0,
            discount_rate=0.03,
            years=30,
            annual_omr_cost=1_000.0,
            replacements=[(28, 10_000.0)],
            cap_years_at_25=True,
        )
    assert res_30["femp_25yr_exceeded"] is True
    assert res_30["effective_years"] == 25
    assert res_30["replacement_pv"] == 0.0
    assert len(res_30["warnings"]) == 2


# ============================================================================
# 3. Electrical Engineering & Discrete MILP Optimizer
# ============================================================================


def test_ac_voltage_drop_and_cumulative_subpanel_tracking() -> None:
    # 3-phase 480V, 100A, 200 ft, R=0.19, X=0.054, PF=0.85
    dv_3ph = tk.ac_voltage_drop_volts(
        current_a=100.0,
        length_one_way_ft=200.0,
        r_ohm_per_kft=0.19,
        x_ohm_per_kft=0.054,
        pf=0.85,
        phases=3,
        parallel_sets=1,
    )
    z_e = 0.19 * 0.85 + 0.054 * math.sqrt(1.0 - 0.85**2)
    assert dv_3ph == pytest.approx(math.sqrt(3.0) * 100.0 * 0.2 * z_e, rel=1e-14)

    # Parallel sets halve voltage drop
    dv_par2 = tk.ac_voltage_drop_volts(100.0, 200.0, 0.19, 0.054, pf=0.85, phases=3, parallel_sets=2)
    assert dv_par2 == pytest.approx(0.5 * dv_3ph, rel=1e-14)

    # 1-phase uses factor 2.0
    dv_1ph = tk.ac_voltage_drop_volts(50.0, 150.0, 1.21, 0.058, pf=0.90, phases=1)
    z_e_1 = 1.21 * 0.90 + 0.058 * math.sqrt(1.0 - 0.90**2)
    assert dv_1ph == pytest.approx(2.0 * 50.0 * 0.15 * z_e_1, rel=1e-14)

    pct = tk.ac_voltage_drop_pct(
        100.0, 200.0, 0.19, 0.054, pf=0.85, phases=3, parallel_sets=1, system_voltage_v=480.0
    )
    assert pct == pytest.approx(100.0 * dv_3ph / 480.0, rel=1e-14)

    # Cumulative feeder + subpanel feeder + branch (never reset at subpanel!)
    cum = tk.cumulative_voltage_drop_pct(
        [
            {"name": "Main-Feeder", "role": "feeder", "vd_pct": 1.4},
            {"name": "Sub-Feeder", "role": "feeder", "vd_pct": 0.9},
            {"name": "Branch-Circuit", "role": "branch", "vd_pct": 2.4},
        ],
        system_voltage_v=480.0,
    )
    assert cum["feeder_vd_pct"] == pytest.approx(2.3)
    assert cum["branch_vd_pct"] == pytest.approx(2.4)
    assert cum["total_vd_pct"] == pytest.approx(4.7)
    assert cum["nec_compliant"] is True  # Branch <= 3% and Total <= 5%
    assert cum["ufc_compliant"] is False  # Feeder 2.3% > 2.0% UFC limit!


def test_neher_mcgrath_and_ieee1547_screening() -> None:
    amp = tk.neher_mcgrath_ampacity_scale(
        tc_max_c=90.0,
        ta_ambient_c=20.0,
        delta_td_c=0.5,
        r_ac_ohm_ft=2.7e-5,
        rca_thermal_ohm_ft=12.0,
    )
    assert amp == pytest.approx(math.sqrt((90.0 - 20.5) / (2.7e-5 * 12.0)), rel=1e-14)
    assert tk.neher_mcgrath_ampacity_scale(90.0, 89.5, 0.5, 2.7e-5, 12.0) == 0.0
    with pytest.raises(ValueError):
        tk.neher_mcgrath_ampacity_scale(75.0, 80.0, 0.0, 2.7e-5, 12.0)

    scr_pass = tk.ieee1547_fast_track_screen(120.0, 1000.0, daytime_min_load_kw=250.0)
    assert scr_pass["passes_15pct_screen"] is True
    assert scr_pass["supplemental_review_required"] is False

    scr_fail = tk.ieee1547_fast_track_screen(180.0, 1000.0, daytime_min_load_kw=250.0)
    assert scr_fail["passes_15pct_screen"] is False
    assert scr_fail["supplemental_review_required"] is True


def _brute_force_catalog_opt(
    costs: list[list[float]],
    feasible: list[list[bool]],
    max_k: int,
) -> float | None:
    """Exhaustive subset enumeration oracle for verifying exact MILP optimality."""
    n_items = len(costs)
    n_opts = len(costs[0])
    best = math.inf
    for k in range(1, min(max_k, n_opts) + 1):
        for subset in itertools.combinations(range(n_opts), k):
            total = 0.0
            ok = True
            for i in range(n_items):
                feas_c = [costs[i][j] for j in subset if feasible[i][j]]
                if not feas_c:
                    ok = False
                    break
                total += min(feas_c)
            if ok and total < best:
                best = total
    return best if math.isfinite(best) else None


def test_solve_discrete_catalog_milp_exactness_and_edge_cases() -> None:
    costs = [
        [10.0, 22.0, 100.0, 40.0],
        [100.0, 15.0, 28.0, 35.0],
        [100.0, 31.0, 12.0, 33.0],
        [14.0, 24.0, 19.0, 29.0],
    ]
    feas = [
        [True, True, False, True],
        [False, True, True, True],
        [False, True, True, True],
        [True, True, True, True],
    ]

    # Unconstrained: picks [0, 1, 2, 0] -> 10 + 15 + 12 + 14 = 51 (3 distinct options)
    r_uncon = tk.solve_discrete_catalog_milp(costs, feas, max_distinct_options=None)
    assert r_uncon["feasible"] is True
    assert r_uncon["total_cost"] == pytest.approx(51.0)
    assert r_uncon["num_distinct_options"] == 3

    # Constrained to K=2 distinct options
    r_k2 = tk.solve_discrete_catalog_milp(costs, feas, max_distinct_options=2, force_backend="python")
    oracle_k2 = _brute_force_catalog_opt(costs, feas, 2)
    assert oracle_k2 is not None
    assert r_k2["feasible"] is True
    assert r_k2["num_distinct_options"] <= 2
    assert r_k2["total_cost"] == pytest.approx(oracle_k2, rel=1e-13)

    # Randomized verification against brute-force oracle across 25 synthetic problems
    rng = random.Random(20261121)
    for _ in range(25):
        n_items = rng.randint(4, 10)
        n_opts = rng.randint(4, 8)
        max_k = rng.randint(1, 3)
        c_mat = [[round(rng.uniform(5.0, 120.0), 3) for _ in range(n_opts)] for _ in range(n_items)]
        f_mat = [[rng.random() < 0.55 for _ in range(n_opts)] for _ in range(n_items)]
        oracle = _brute_force_catalog_opt(c_mat, f_mat, max_k)
        sol = tk.solve_discrete_catalog_milp(c_mat, f_mat, max_distinct_options=max_k)
        if oracle is None:
            assert sol["feasible"] is False
            assert sol["total_cost"] is None
        else:
            assert sol["feasible"] is True
            assert sol["num_distinct_options"] <= max_k
            assert sol["total_cost"] == pytest.approx(oracle, rel=1e-12)
            for i, chosen_j in enumerate(sol["selected_options"]):
                assert f_mat[i][chosen_j] is True

    # Disjoint feasibility with K=1 -> infeasible
    infeas = tk.solve_discrete_catalog_milp(
        [[10.0, 20.0], [20.0, 10.0]],
        [[True, False], [False, True]],
        max_distinct_options=1,
    )
    assert infeas["feasible"] is False

    # Empty items edge case
    empty_res = tk.solve_discrete_catalog_milp([], [], max_distinct_options=2)
    assert empty_res["feasible"] is True
    assert empty_res["total_cost"] == 0.0


# ============================================================================
# 4. Mechanical, Fire (FDS) & Hydronic Helpers
# ============================================================================


def test_fds_characteristic_fire_diameter_and_mesh_classes() -> None:
    # 2500 kW fire in standard 20 degC air
    res = tk.fds_characteristic_fire_diameter(
        q_kw=2500.0,
        candidate_dx_m=[0.08, 0.20, 0.50],
    )
    expected_d_star = (2500.0 / (1.204 * 1.005 * 293.15 * math.sqrt(9.81))) ** 0.4
    assert res["d_star_m"] == pytest.approx(expected_d_star, rel=1e-14)
    assert res["d_star_over_dx"][0.08] == pytest.approx(expected_d_star / 0.08)
    assert res["resolution_classes"][0.08] == "fine"
    assert res["resolution_classes"][0.20] == "moderate"
    assert res["resolution_classes"][0.50] == "coarse"


def test_hydronic_velocity_reynolds_and_cooling_tower_balance() -> None:
    vel = tk.pipe_velocity_fps(flow_gpm=250.0, inner_diameter_in=4.026)
    assert vel == pytest.approx(0.4085 * 250.0 / (4.026**2), rel=1e-4)

    re_num = tk.reynolds_number(vel, inner_diameter_in=4.026, kinematic_viscosity_ft2_s=1.08e-5)
    assert re_num == pytest.approx(vel * (4.026 / 12.0) / 1.08e-5, rel=1e-14)
    assert re_num > 4000.0  # Turbulent flushing regime

    ct = tk.cooling_tower_balance(
        flow_gpm=1500.0,
        t_hot_f=95.0,
        t_cold_f=85.0,
        t_wb_f=78.0,
        cycles_of_concentration=4.0,
        drift_pct=0.005,
    )
    assert ct["range_f"] == pytest.approx(10.0)
    assert ct["approach_f"] == pytest.approx(7.0)
    assert ct["effectiveness"] == pytest.approx(10.0 / 17.0)
    assert ct["heat_rejected_btuh"] == pytest.approx(500.0 * 1500.0 * 10.0)
    assert ct["heat_rejected_tons"] == pytest.approx(625.0)
    assert ct["evap_gpm"] == pytest.approx(0.00085 * 1500.0 * 10.0)
    assert ct["blowdown_gpm"] == pytest.approx(ct["evap_gpm"] / 3.0)
    assert ct["makeup_gpm"] == pytest.approx(
        ct["evap_gpm"] + ct["blowdown_gpm"] + 1500.0 * 0.00005
    )


# ============================================================================
# 5. Civil / Geotechnical & Structural Helpers
# ============================================================================


def test_terzaghi_1d_consolidation_all_three_regimes() -> None:
    h0 = 12.0
    e0 = 0.85
    cc = 0.32
    cr = 0.06

    # Regime 1: Normally consolidated (sigma_v0 >= sigma_p)
    s_nc = tk.terzaghi_1d_consolidation_settlement(
        h0_ft=h0, e0=e0, sigma_v0_psf=2000.0, delta_sigma_psf=1000.0, sigma_p_psf=2000.0, cc=cc, cr=cr
    )
    assert s_nc == pytest.approx((h0 / (1.0 + e0)) * cc * math.log10(3000.0 / 2000.0), rel=1e-14)

    # Regime 2: Overconsolidated staying <= sigma_p
    s_oc1 = tk.terzaghi_1d_consolidation_settlement(
        h0_ft=h0, e0=e0, sigma_v0_psf=1500.0, delta_sigma_psf=800.0, sigma_p_psf=3000.0, cc=cc, cr=cr
    )
    assert s_oc1 == pytest.approx((h0 / (1.0 + e0)) * cr * math.log10(2300.0 / 1500.0), rel=1e-14)

    # Regime 3: Overconsolidated crossing sigma_p
    s_oc2 = tk.terzaghi_1d_consolidation_settlement(
        h0_ft=h0, e0=e0, sigma_v0_psf=1500.0, delta_sigma_psf=2500.0, sigma_p_psf=2500.0, cc=cc, cr=cr
    )
    expected_oc2 = (h0 / (1.0 + e0)) * (
        cr * math.log10(2500.0 / 1500.0) + cc * math.log10(4000.0 / 2500.0)
    )
    assert s_oc2 == pytest.approx(expected_oc2, rel=1e-14)
    assert tk.terzaghi_1d_consolidation_settlement_in(
        h0, e0, 1500.0, 2500.0, 2500.0, cc, cr
    ) == pytest.approx(12.0 * expected_oc2, rel=1e-14)


def test_weir_flow_asce7_diaphragm_fpx_and_sdi_flexibility() -> None:
    assert tk.broad_crested_weir_flow(3.0, 25.0, 4.0) == pytest.approx(3.0 * 25.0 * 8.0)
    assert tk.sdi_flexibility_factor_from_g_prime(25.0) == pytest.approx(40.0)

    # 3-story building (Roof, Level 3, Level 2) ordered top_to_bottom
    # Chosen so Roof triggers upper cap (0.4 * SDS * Ie * w_px) and lowest triggers min cap (0.2 * ...)
    s_ds = 1.0
    i_e = 1.0
    forces_top_down = [500.0, 150.0, 50.0]
    weights_top_down = [1000.0, 1000.0, 2000.0]
    res_td = tk.asce7_seismic_diaphragm_fpx(
        story_forces_kip=forces_top_down,
        story_weights_kip=weights_top_down,
        w_px_kip=800.0,
        s_ds=s_ds,
        i_e=i_e,
    )
    assert len(res_td) == 3
    # Roof: ratio = 0.50 -> unclipped 400 kip -> clipped to max 0.4 * 1.0 * 800 = 320 kip
    assert res_td[0]["governed_by"] == "max"
    assert res_td[0]["f_px_kip"] == pytest.approx(320.0)
    # Level 3: ratio = 650 / 2000 = 0.325 -> within [0.2, 0.4] -> 260 kip
    assert res_td[1]["governed_by"] == "formula"
    assert res_td[1]["f_px_kip"] == pytest.approx(260.0)
    # Level 2: ratio = 700 / 4000 = 0.175 -> below 0.2 -> clipped to min 160 kip
    assert res_td[2]["governed_by"] == "min"
    assert res_td[2]["f_px_kip"] == pytest.approx(160.0)

    # Verify bottom_to_top order yields identical physical forces in reversed order
    res_bu = tk.asce7_seismic_diaphragm_fpx(
        story_forces_kip=list(reversed(forces_top_down)),
        story_weights_kip=list(reversed(weights_top_down)),
        w_px_kip=800.0,
        s_ds=s_ds,
        i_e=i_e,
        order="bottom_to_top",
    )
    assert [r["f_px_kip"] for r in res_bu] == pytest.approx([160.0, 260.0, 320.0])


# ============================================================================
# 6. Deliverable, CAD/BIM/XLSX & Dual-Path Container Helpers
# ============================================================================


def test_sync_dual_filesystem_paths_bidirectional(tmp_path: Path) -> None:
    single_proj_out = tmp_path / "filesystem" / "site_alpha" / "output"
    double_proj_in = tmp_path / "filesystem" / "filesystem" / "site_alpha" / "input"
    single_proj_out.mkdir(parents=True)
    double_proj_in.mkdir(parents=True)

    # 1. Write to single /filesystem/<proj>/output/report.md -> mirrors to double
    primary_file = single_proj_out / "report.md"
    payload = b"# Engineering Summary\nTotal = 42.0\n"
    primary_file.write_bytes(payload)

    synced = tk.sync_dual_filesystem_paths(str(primary_file))
    expected_mirror = tmp_path / "filesystem" / "filesystem" / "site_alpha" / "output" / "report.md"
    assert len(synced) == 2
    assert expected_mirror.is_file()
    assert expected_mirror.read_bytes() == payload

    # 2. Update in double /filesystem/filesystem/... -> mirrors back to single
    updated_payload = b"# Revised Summary\nTotal = 48.5\n"
    expected_mirror.write_bytes(updated_payload)
    synced_back = tk.sync_dual_filesystem_paths(str(expected_mirror))
    assert len(synced_back) == 2
    assert primary_file.read_bytes() == updated_payload


    # Verify directory-level sync as well
    sub_file = single_proj_out / "nested" / "schedule.csv"
    sub_file.parent.mkdir(parents=True, exist_ok=True)
    sub_file.write_bytes(b"id,val\n1,100\n")
    dir_synced = tk.sync_dual_filesystem_paths(str(single_proj_out))
    assert len(dir_synced) == 4
    assert (
        tmp_path / "filesystem" / "filesystem" / "site_alpha" / "output" / "nested" / "schedule.csv"
    ).read_bytes() == b"id,val\n1,100\n"

    # 3. Also support (<workdir>, <workdir>/filesystem) layout (/app/files + /app/files/filesystem)
    w_root = tmp_path / "app" / "files"
    (w_root / "output").mkdir(parents=True)
    (w_root / "filesystem").mkdir(parents=True)
    sheet_pdf = w_root / "output" / "L-101.pdf"
    sheet_pdf.write_bytes(b"%PDF-1.4\n%test\n%%EOF\n")
    w_synced = tk.sync_dual_filesystem_paths(str(sheet_pdf))
    w_mirror = w_root / "filesystem" / "output" / "L-101.pdf"
    assert len(w_synced) == 2
    assert w_mirror.is_file()
    assert w_mirror.read_bytes() == sheet_pdf.read_bytes()
    w_mirror.write_bytes(b"%PDF-1.4\n%updated\n%%EOF\n")
    w_back = tk.sync_dual_filesystem_paths(str(w_mirror))
    assert len(w_back) == 2
    assert sheet_pdf.read_bytes() == b"%PDF-1.4\n%updated\n%%EOF\n"


def test_recalculate_xlsx_via_soffice_and_workbook_inspector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uncached_xlsx = tmp_path / "calc.xlsx"
    _write_minimal_xlsx(uncached_xlsx, cell_xml='<c r="A1"><f>10+20</f></c>')
    orig_bytes = uncached_xlsx.read_bytes()

    info_before = tk.inspect_xlsx_workbook(str(uncached_xlsx))
    assert info_before["formula_count"] == 1
    assert "Summary!A1" in info_before["uncached_cells"]
    assert info_before["ok"] is False

    # Simulate missing soffice -> returns False without touching original file
    monkeypatch.setattr(tk.shutil, "which", lambda _name: None)
    assert tk.recalculate_xlsx_via_soffice(str(uncached_xlsx), str(tmp_path / "scratch")) is False

    # Simulate corrupt/empty soffice output -> rejected safely without overwriting original file
    monkeypatch.setattr(tk.shutil, "which", lambda name: "/usr/bin/soffice" if name == "soffice" else None)

    def _corrupt_soffice_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        (outdir / Path(cmd[-1]).name).write_bytes(b"not-a-valid-zip")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(tk.subprocess, "run", _corrupt_soffice_run)
    assert tk.recalculate_xlsx_via_soffice(str(uncached_xlsx), str(tmp_path / "scratch")) is False
    assert uncached_xlsx.read_bytes() == orig_bytes

    # Simulate valid soffice recalculation populating cached value <v>30</v>
    def _fake_soffice_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        outdir_idx = cmd.index("--outdir") + 1
        outdir = Path(cmd[outdir_idx])
        src_arg = Path(cmd[-1])
        _write_minimal_xlsx(outdir / src_arg.name, cell_xml='<c r="A1"><f>10+20</f><v>30</v></c>')
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(tk.subprocess, "run", _fake_soffice_run)
    assert tk.recalculate_xlsx_via_soffice(str(uncached_xlsx), str(tmp_path / "scratch")) is True

    info_after = tk.inspect_xlsx_workbook(str(uncached_xlsx))
    assert info_after["uncached_cells"] == []
    assert info_after["error_cells"] == []
    assert info_after["ok"] is True


def test_cad_bim_stdlib_fallbacks_and_source_export(tmp_path: Path) -> None:
    # AABB intersection + NFPA 13 18-inch (1.5 ft) clearance check
    assert tk.aabb_intersects((0, 0, 0), (2, 2, 2), (1.5, 0, 0), (3, 2, 2)) is True
    assert tk.aabb_intersects((0, 0, 0), (2, 2, 8), (0, 0, 9.0), (2, 2, 10.0), clearance=0.0) is False
    assert tk.aabb_intersects((0, 0, 0), (2, 2, 8), (0, 0, 9.0), (2, 2, 10.0), clearance=1.5) is True

    dxf_file = tmp_path / "sample.dxf"
    dxf_file.write_text("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n2\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    dxf_info = tk.inspect_dxf_drawing(str(dxf_file))
    assert dxf_info["insunits_code"] == 2
    assert dxf_info["insunits_name"] == "Feet"

    ifc_file = tmp_path / "sample.ifc"
    ifc_file.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    ifc_info = tk.extract_ifc_world_aabbs(str(ifc_file))
    assert ifc_info["valid_header"] is True

    libs = tk.probe_available_libraries()
    assert isinstance(libs, dict) and "scipy" in libs

    # Verify ENG_TOOLKIT_SOURCE is non-empty, executes standalone without external deps, and has no secrets/CRLF
    assert isinstance(tk.ENG_TOOLKIT_SOURCE, str) and len(tk.ENG_TOOLKIT_SOURCE) > 1000
    assert "\r\n" not in tk.ENG_TOOLKIT_SOURCE
    assert SECRET_SCANNER_RE.search(tk.ENG_TOOLKIT_SOURCE) is None

    standalone_ns: dict[str, Any] = {"__name__": "eng_toolkit_standalone"}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        exec(compile(tk.ENG_TOOLKIT_SOURCE, "<eng_toolkit>", "exec"), standalone_ns)
    assert standalone_ns["IN3_PER_FT3"] == 1728.0
    assert standalone_ns["sdi_flexibility_factor_from_g_prime"](20.0) == pytest.approx(50.0)
