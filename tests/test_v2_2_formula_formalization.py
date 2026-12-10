"""Comprehensive analytical-solution, invariant, and auto-gate tests for Wave 1..4 formula formalization."""

from __future__ import annotations

import json
import math
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vanguard import agent_loop, container_audit, toolkit_registry
from vanguard import vanguard_civil_struct as vcs
from vanguard import vanguard_elec as ve
from vanguard import vanguard_invariants as vi
from vanguard import vanguard_mech as vm


# ---------------------------------------------------------------------------
# Wave 1: Cross-Cutting Invariants, Registry & Auto-Gates
# ---------------------------------------------------------------------------
def test_x01_to_x05_dimensional_and_reconciliation():
    # kPa * m^2 == kN
    res = vi.check_dimensional_consistency({"kPa": 1, "m": 2}, {"kN": 1})
    assert res["passed"] is True
    assert math.isclose(res["scale_ratio_lhs_over_rhs"], 1.0, rel_tol=1e-9)
    assert vi.check_dimensional_consistency({"m": 1}, {"s": 1})["passed"] is False
    assert vi.check_dimensional_consistency({"m": 1}, {}, operation="transcendental")["passed"] is False
    assert vi.check_dimensional_consistency({"m": 1, "ft": -1}, {}, operation="transcendental")["passed"] is True

    # Prefix slip & US/SI slip
    slip_k = vi.detect_prefix_or_unit_slip(1500.0, 1.5)
    assert slip_k["slip_detected"] is True and slip_k["kind"] == "PREFIX_SLIP_SUSPECT" and slip_k["power_of_10"] == 3
    slip_ft = vi.detect_prefix_or_unit_slip(3.048, 10.0)
    assert slip_ft["slip_detected"] is True and slip_ft["kind"] == "UNIT_FACTOR_SLIP_SUSPECT"
    assert vi.detect_prefix_or_unit_slip(-42.0, 42.0)["kind"] == "SIGN_INVERSION"

    # Hybrid sig-fig reconciliation
    assert vi.reconcile_scalar_pair("12.34", 12.344)["passed"] is True
    assert vi.reconcile_scalar_pair("8.5%", 0.085)["passed"] is True
    bad = vi.reconcile_scalar_pair("12.34", 12340.0)
    assert bad["passed"] is False and bad["diagnostic"]["kind"] == "PREFIX_SLIP_SUSPECT"


def test_x06_to_x15_conservation_dag_cpm_and_vv():
    # Network conservation A*q = b
    ok = vi.verify_network_conservation(
        ["A", "B", "C"], [("A", "B", 10.0), ("B", "C", 6.0)], {"A": -10.0, "B": 4.0, "C": 6.0}
    )
    assert ok["passed"] is True
    bad = vi.verify_network_conservation(
        ["A", "B", "C"], [("A", "B", 10.0), ("B", "C", 5.0)], {"A": -10.0, "B": 4.0, "C": 6.0}
    )
    assert bad["passed"] is False

    # Kirchhoff loop conservation
    assert vi.verify_kirchhoff_loops([("A", "B", 5.0), ("B", "C", 3.0), ("A", "C", 8.0)])["passed"] is True
    assert vi.verify_kirchhoff_loops([("A", "B", 5.0), ("B", "C", 3.0), ("A", "C", 9.0)])["passed"] is False

    # 6-DOF static equilibrium (simple beam: 10 kN midspan on L=4 m, reactions 5 kN at x=0 and x=4)
    eq = vi.verify_static_equilibrium_6dof(
        [((0.0, 0.0, 0.0), (0.0, 5.0, 0.0)), ((2.0, 0.0, 0.0), (0.0, -10.0, 0.0)), ((4.0, 0.0, 0.0), (0.0, 5.0, 0.0))]
    )
    assert eq["passed"] is True

    # DAG & CPM
    tasks = [
        {"id": "T1", "duration": 4.0, "predecessors": []},
        {"id": "T2", "duration": 3.0, "predecessors": ["T1"]},
        {"id": "T3", "duration": 6.0, "predecessors": ["T1"]},
        {"id": "T4", "duration": 2.0, "predecessors": ["T2", "T3"]},
    ]
    cpm = vi.verify_dag_and_cpm(tasks)
    assert cpm["passed"] is True and cpm["makespan"] == 12.0
    assert cpm["critical_tasks"] == ["T1", "T3", "T4"]
    assert cpm["schedule"]["T2"]["tf"] == 3.0

    # Cycle detection
    cyc = vi.verify_dag_and_cpm([{"id": "A", "duration": 1, "predecessors": ["B"]}, {"id": "B", "duration": 1, "predecessors": ["A"]}])
    assert cyc["passed"] is False and cyc["acyclic"] is False

    # Sweep-line resource cap (back-to-back [0,5) and [5,10) must NOT collide)
    sw_ok = vi.verify_resource_cap_sweepline(
        [{"id": "A", "start": 0, "end": 5, "resources": {"pump": 1}}, {"id": "B", "start": 5, "end": 10, "resources": {"pump": 1}}],
        {"pump": 1},
    )
    assert sw_ok["passed"] is True and sw_ok["peaks"]["pump"] == 1.0
    sw_bad = vi.verify_resource_cap_sweepline(
        [{"id": "A", "start": 0, "end": 6, "resources": {"pump": 1}}, {"id": "B", "start": 5, "end": 10, "resources": {"pump": 1}}],
        {"pump": 1},
    )
    assert sw_bad["passed"] is False

    # Linear V&V, GUM, domain, monotonicity, Pareto
    assert vi.verify_linear_solution_vv([[2.0, 1.0], [1.0, 3.0]], [1.0, 2.0], [4.0, 7.0])["passed"] is True
    gum = vi.propagate_uncertainty_gum(lambda x, y: x + 2.0 * y, [10.0, 5.0], [0.3, 0.2], benchmark_val=20.2, benchmark_sigma=0.1)
    assert math.isclose(gum["sigma_y"], math.hypot(0.3, 0.4), rel_tol=1e-6) and gum["passed"] is True
    assert vi.check_interpolation_domain(5.0, [0.0, 10.0])["passed"] is True
    assert vi.check_interpolation_domain(12.0, [0.0, 10.0])["severity"] == "fail"
    assert vi.verify_monotonicity([1, 2, 3], [10, 20, 30], direction=1)["passed"] is True
    assert vi.verify_pareto_frontier([[1.0, 5.0], [2.0, 3.0], [4.0, 1.0]])["passed"] is True
    assert vi.verify_pareto_frontier([[1.0, 5.0], [2.0, 6.0]])["passed"] is False


def test_toolkit_registry_and_compact_index():
    md = agent_loop._build_toolkit_index_markdown()
    assert len(md) < 10_000, f"Compact TOOLKIT_INDEX.md should stay well under 14k limit, got {len(md)}"
    assert "toolkit_registry.py search" in md
    assert "vanguard_mech.py" in md and "vanguard_elec.py" in md and "vanguard_civil_struct.py" in md

    hits = toolkit_registry.search_toolkit("roache gci")
    assert hits and hits[0]["name"] == "roache_gci_convergence"
    help_txt = toolkit_registry.help_toolkit("hardy_cross_pipe_network")
    assert "vanguard_mech.hardy_cross_pipe_network" in help_txt


def test_container_audit_type_c_math_gates(tmp_path: Path):
    out_dir = tmp_path / "output"
    out_dir.mkdir()

    # CSV ragged + duplicate ID + subtotal mismatch
    (out_dir / "schedule_bad.csv").write_text(
        "id,item,cost_usd\nA1,Pump,100\nA1,Valve,200\nTotal,,999\n", encoding="utf-8"
    )
    (out_dir / "ragged.csv").write_text("a,b\n1,2,3\n", encoding="utf-8")

    # JSON DAG cycle
    (out_dir / "mop_schedule.json").write_text(
        json.dumps({"steps": [{"id": "S1", "predecessors": ["S2"]}, {"id": "S2", "predecessors": ["S1"]}]}),
        encoding="utf-8",
    )

    # DOCX broken field error
    docx_path = out_dir / "report.docx"
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>See Error! Reference source not found. for details.</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )

    rep = container_audit.audit_directory_local([str(out_dir)])
    all_warns = "\n".join(rep.warnings)
    all_crit = "\n".join(rep.critical_errors)
    assert "[CSV_DUPLICATE_ID]" in all_warns
    assert "[CSV_SUBTOTAL_MISMATCH]" in all_warns
    assert "[CSV_RAGGED_ROW]" in all_warns
    assert "[DAG_CYCLE_DETECTED]" in all_warns
    assert "[DOCX_BROKEN_FIELD]" in all_crit


# ---------------------------------------------------------------------------
# Wave 2: Mechanical Engineering (M-01..M-34)
# ---------------------------------------------------------------------------
def test_wave2_mechanical_analytical_solutions():
    # Hyland-Wexler benchmark points (0 C -> 611.2 Pa, 100 C -> 101325 Pa)
    s0 = vm.psychrometric_state(0.0, 1.0)
    assert math.isclose(s0["p_ws_pa"], 611.2, rel_tol=2e-3)
    s20 = vm.psychrometric_state(20.0, 0.5)
    assert math.isclose(s20["enthalpy_kj_per_kg_da"], 38.6, rel_tol=2e-2) and s20["invariant_ok"]
    mix = vm.psychrometric_adiabatic_mixing(2.0, 10.0, 0.005, 3.0, 25.0, 0.010)
    assert mix["passed"] is True and math.isclose(mix["w3"], 0.008, rel_tol=1e-9)

    # e-NTU: counterflow Cr=1 limit, geometry ordering
    cf1 = vm.heat_exchanger_effectiveness_ntu(1000.0, 1000.0, 2000.0, config="counterflow", t_hot_in=80.0, t_cold_in=20.0)
    assert math.isclose(cf1["effectiveness"], 2.0 / 3.0, rel_tol=1e-9) and cf1["second_law_ok"]
    par = vm.heat_exchanger_effectiveness_ntu(1000.0, 2000.0, 2000.0, config="parallel", t_hot_in=80.0, t_cold_in=20.0)
    st = vm.heat_exchanger_effectiveness_ntu(1000.0, 2000.0, 2000.0, config="shell_and_tube")
    cf = vm.heat_exchanger_effectiveness_ntu(1000.0, 2000.0, 2000.0, config="counterflow")
    assert par["effectiveness"] <= st["effectiveness"] <= cf["effectiveness"]
    assert par["second_law_ok"] is True

    # Hardy-Cross loop convergence & parallel equivalent resistance
    hc = vm.hardy_cross_pipe_network({"p1": 2.0, "p2": 2.0}, {"p1": 8.0, "p2": -2.0}, [[("p1", 1), ("p2", 1)]], exponent_n=2.0)
    assert hc["converged"] and math.isclose(hc["flows"]["p1"], 5.0, rel_tol=1e-5)
    assert math.isclose(vm.pipe_equivalent_resistance([4.0, 4.0], arrangement="parallel", exponent_n=2.0), 1.0, rel_tol=1e-9)

    # Joukowsky water hammer & thermal expansion
    wh = vm.joukowsky_water_hammer(2.0, 500.0, 0.2, 0.01, 200e9)
    assert 1000.0 < wh["wave_speed_m_s"] < wh["rigid_acoustic_limit_m_s"]
    te = vm.thermal_pipe_expansion(100.0, 50.0, 12e-6, e_pa=200e9, d_o_m=0.1143, d_i_m=0.1023)
    assert math.isclose(te["delta_length_m"], 0.06, rel_tol=1e-9) and te["anchor_force_n"] > 0

    # Composite cylinder + critical radius + Biot + radiation
    cr = vm.composite_thermal_resistance([(0.05, 0.04)], geometry="cylinder", r_inner_m=0.05, h_out=10.0)
    assert math.isclose(cr["critical_radius_m"], 0.004, rel_tol=1e-9)
    assert vm.check_biot_lumped_capacitance(10.0, 0.01, 50.0)["lumped_capacitance_valid"] is True
    rad = vm.radiation_gray_two_surface(400.0, 300.0, 0.8, 0.8, 2.0, 4.0, 0.5)
    assert rad["q12_watts"] > 0 and math.isclose(rad["f21"], 0.25, rel_tol=1e-9)

    # Carnot & AHRI 550/590 IPLV harmonic vs arithmetic equivalence
    carn = vm.check_carnot_cop_and_convert(280.0, 310.0, actual_cop=5.0)
    assert carn["second_law_passed"] is True
    iplv_kw = vm.ahri_550_590_iplv(0.60, 0.50, 0.45, 0.55, metric="kw_per_ton")
    cops = [3.5168525 / x for x in (0.60, 0.50, 0.45, 0.55)]
    iplv_cop = vm.ahri_550_590_iplv(*cops, metric="cop")
    assert math.isclose(iplv_kw["iplv_kw_per_ton"], iplv_cop["iplv_kw_per_ton"], rel_tol=1e-9)

    # Roache GCI exact 2nd-order recovery: phi(h) = 10 + h^2 on h = 1, 2, 4 -> p=2, phi_ext=10
    gci = vm.roache_gci_convergence(11.0, 14.0, 26.0, 2.0, 2.0)
    assert math.isclose(gci["observed_order_p"], 2.0, rel_tol=1e-6)
    assert math.isclose(gci["phi_ext_21"], 10.0, rel_tol=1e-6)
    assert gci["convergence_type"] == "monotonic"

    # y+, ASME UG-27, SDOF TR(r=sqrt(2))==1.0, dB addition (70+70=73.01)
    yp = vm.cfd_wall_yplus_first_cell(10.0, 1.2, 1.8e-5, 1.0, 1.0, cell_peclet_dx_m=0.001, diffusivity_gamma=2e-5)
    assert math.isclose(yp["delta_y1_total_height_m"], 2.0 * yp["y1_cell_center_m"], rel_tol=1e-12)
    pv = vm.asme_ug27_pressure_vessel(1.0e6, 0.5, 138e6, 1.0)
    assert pv["ug27_thin_wall_valid"] is True and pv["t_required_m"] > 0
    fn = (1.0 / (2.0 * math.pi)) * math.sqrt(1000.0 / 10.0)
    vib = vm.sdof_vibration_transmissibility(fn * math.sqrt(2.0), stiffness_n_m=1000.0, mass_kg=10.0, damping_ratio_zeta=0.2)
    assert math.isclose(vib["transmissibility"], 1.0, rel_tol=1e-9)
    ac = vm.acoustics_db_and_maekawa([70.0, 70.0], source_level_db=80.0, r1_m=1.0, r2_m=2.0, barrier_path_diff_m=0.5, freq_hz=500.0)
    assert math.isclose(ac["combined_db"], 73.0103, abs_tol=1e-3) and math.isclose(ac["attenuated_db"], 73.9794, abs_tol=1e-3)


# ---------------------------------------------------------------------------
# Wave 3: Electrical Engineering (E-01..E-23)
# ---------------------------------------------------------------------------
def test_wave3_electrical_analytical_solutions():
    pu = ve.pu_impedance_base_convert(0.05j, 13.8, 10.0, 13.8, 100.0)
    assert pu["ohmic_invariance_ok"] and math.isclose(pu["x_pu_new"], 0.5, rel_tol=1e-9)

    th = ve.thevenin_fault_stack([(0.01, 0.05), (0.02, 0.03)], 480.0)
    asym = ve.asym_short_circuit_factors(th["i_sc_3ph_sym_a"], th["x_over_r"])
    assert asym["bounds_ok"] is True

    sym = ve.symmetrical_components_faults(480.0, 0.01 + 0.05j, 0.01 + 0.05j, 0.01 + 0.05j)
    assert math.isclose(sym["ll_to_3ph_ratio"], math.sqrt(3.0) / 2.0, rel_tol=1e-9)

    # Protection CTI sweep & cable adiabatic IEC vs ICEA agreement
    cti = ve.check_cti_coordination_sweep(
        {"pickup_current_a": 400.0, "time_dial": 3.0, "standard": "IEEE", "curve": "very_inverse"},
        {"pickup_current_a": 200.0, "time_dial": 1.0, "standard": "IEEE", "curve": "very_inverse"},
        600.0,
        5000.0,
    )
    assert cti["passed"] is True
    cab = ve.cable_adiabatic_withstand(5000.0, 0.2, 50.0, material="copper")
    assert cab["passed"] is True
    assert math.isclose(cab["i_max_allowable_iec_a"], cab["i_max_allowable_icea_a"], rel_tol=0.02)

    # Power triangle, unbalance, K-factor, motor start
    pt = ve.power_triangle_3ph(p_w=8000.0, q_var=6000.0)
    assert pt["conservation_ok"] and math.isclose(pt["s_va"], 10000.0, rel_tol=1e-9)
    unb = ve.check_voltage_and_panel_unbalance([480.0, 480.0, 480.0])
    assert math.isclose(unb["nema_lvur_or_dev_pct"], 0.0, abs_tol=1e-9)
    kf = ve.transformer_reg_and_kfactor(pct_r=1.0, pct_x=5.0, pf=0.8, harmonic_currents={1: 100.0})
    assert math.isclose(kf["f_hl"], 1.0, rel_tol=1e-9) and math.isclose(kf["i_max_derated_pu"], 1.0, rel_tol=1e-9)
    ms = ve.motor_start_voltage_dip(500.0, 4500.0)
    assert math.isclose(ms["voltage_dip_pct"], 10.0, rel_tol=1e-9) and math.isclose(ms["starting_torque_ratio"], 0.81, rel_tol=1e-9)

    # PV, Peukert (k=1 exact Ah), Grounding, Lighting
    pv = ve.pv_string_sizing_and_ratio(49.5, 41.0, -0.28, -10.0, 65.0, 1000.0, 250.0, n_total_modules=200, p_mod_stc_w=550.0, p_inv_ac_w=90000.0)
    assert pv["feasible"] is True and pv["n_series_max"] == math.floor(1000.0 / pv["voc_cold_v"])
    bat = ve.battery_peukert_runtime_and_dc_vd(1000.0, 48.0, 100.0, eta_inv=1.0, peukert_k=1.0, dod_frac=1.0, dc_one_way_len_m=10.0, r_dc_ohm_per_m=0.001)
    assert math.isclose(bat["runtime_full_h"], 4.8, rel_tol=1e-9)
    gnd = ve.grounding_dwight_sverak_wenner(wenner_spacing_a_m=5.0, wenner_r_ohm=3.0, rod_length_m=3.0, rod_radius_m=0.008, grid_area_m2=400.0, grid_total_len_m=200.0, grid_depth_m=0.5)
    assert math.isclose(gnd["wenner_rho_ohm_m"], 2.0 * math.pi * 15.0, rel_tol=1e-9) and gnd["sverak_depth_in_ieee80_range"]
    lgt = ve.lighting_cos3_and_load_factors(intensity_cd=1000.0, mount_height=10.0, horiz_offset=0.0, connected_load=100.0, indiv_max_demands=[40.0, 50.0], system_coincident_demand=75.0)
    assert math.isclose(lgt["e_horizontal"], 10.0, rel_tol=1e-9) and math.isclose(lgt["diversity_factor_ieee"], 1.2, rel_tol=1e-9)


# ---------------------------------------------------------------------------
# Wave 4: Civil & Structural Engineering (C-01..C-20, S-01..S-11)
# ---------------------------------------------------------------------------
def test_wave4_civil_and_structural_analytical_solutions():
    # Boussinesq rect_corner shallow pi-quadrant fix -> Iw approaches 0.25
    rc = vcs.boussinesq_and_2to1_stress(mode="rect_corner", depth_z=0.1, load_q=100.0, width_b=10.0, length_l=10.0)
    assert rc["bounds_ok"] and math.isclose(rc["influence_iw"], 0.25, abs_tol=1e-3)
    # Terzaghi Tv <-> U round-trip
    tr1 = vcs.terzaghi_time_rate_and_elastic_settlement(cv=0.1, layer_thickness_h=4.0, double_drained=True, u_target_frac=0.50)
    tr2 = vcs.terzaghi_time_rate_and_elastic_settlement(cv=0.1, layer_thickness_h=4.0, double_drained=True, time_t=tr1["time_required"])
    assert math.isclose(tr2["u_frac"], 0.50, rel_tol=1e-6)

    # Darcy/piping & Rankine Ka*Kp == 1
    sp = vcs.seepage_darcy_and_piping(1e-4, 2.0, 10.0, 5.0, porosity_n=0.4)
    assert sp["seepage_velocity"] > sp["darcy_velocity"] and sp["piping_safe_ge_3"]
    ep = vcs.infinite_slope_and_earth_pressure(30.0)
    assert math.isclose(ep["ka_rankine"] * ep["kp_rankine"], 1.0, rel_tol=1e-9)

    # Hydraulic jump momentum conservation & Kirpich SI vs US match
    hj = vcs.open_channel_energy_and_jump(10.0, 2.0, 0.5)
    assert hj["momentum_conservation_ok"] is True and hj["froude_2"] < 1.0
    k_si = vcs.orifice_partial_pipe_and_kirpich(kirpich_len=304.8, kirpich_slope_dec=0.02, kirpich_units="SI")["kirpich_tc_min"]
    k_us = vcs.orifice_partial_pipe_and_kirpich(kirpich_len=1000.0, kirpich_slope_dec=0.02, kirpich_units="US")["kirpich_tc_min"]
    assert math.isclose(k_si, k_us, rel_tol=2e-3)

    # Modified Puls mass balance & Prismoidal pyramid exactness
    mp = vcs.modified_puls_detention_route([0, 5, 10, 5, 0, 0], 60.0, [0, 500, 2000], [0, 3, 12])
    assert mp["mass_balance_ok"] is True and mp["peak_outflow"] <= mp["peak_inflow"]
    ew = vcs.earthwork_volume_and_curves(a1=0.0, a2=12.0, a_mid=3.0, length_l=6.0)
    assert math.isclose(ew["v_prismoidal"], 24.0, rel_tol=1e-9)

    # Structural: rectangle Z/S == 1.5, beam stiffness ordering, AISC H1 transition continuity
    sec = vcs.composite_section_properties([{"b": 4.0, "h": 6.0, "y_center": 3.0}])
    assert math.isclose(sec["z_x"] / sec["s_top"], 1.5, rel_tol=1e-9)
    d_ff = vcs.standard_beam_cases("fixed_fixed_uniform", 10.0, 1.0, 1e6, 100.0)["deflection_max"]
    d_pr = vcs.standard_beam_cases("propped_uniform", 10.0, 1.0, 1e6, 100.0)["deflection_max"]
    d_sm = vcs.standard_beam_cases("simple_uniform", 10.0, 1.0, 1e6, 100.0)["deflection_max"]
    d_cn = vcs.standard_beam_cases("cantilever_uniform", 10.0, 1.0, 1e6, 100.0)["deflection_max"]
    assert d_ff < d_pr < d_sm < d_cn
    h1a = vcs.aisc_h1_cb_pdelta(pr=20.0, pc=100.0, mrx=90.0, mcx=100.0, cb_moments=(100, 100, 100, 100))
    assert math.isclose(h1a["dcr"], 1.0, rel_tol=1e-9) and math.isclose(h1a["c_b"], 1.0, rel_tol=1e-9)

    # Eccentric footing continuity at e = B/6 & rigid diaphragm X_CR
    ft_in = vcs.eccentric_footing_bearing(120.0, 6.0, 4.0, m_about_y=120.0)  # e=1.0 == B/6
    ft_out = vcs.eccentric_footing_bearing(120.0, 6.0, 4.0, m_about_y=180.0)  # e=1.5 > B/6
    assert ft_in["in_kern"] and math.isclose(ft_in["q_max"], 10.0, rel_tol=1e-9)
    assert (not ft_out["in_kern"]) and math.isclose(ft_out["q_max"], 2.0 * 120.0 / (4.0 * 4.5), rel_tol=1e-9)

    cr = vcs.rigid_diaphragm_cr_torsion(
        [{"id": "X1", "k": 100.0, "y": 0.0}],
        [{"id": "Y1", "k": 100.0, "x": 0.0}, {"id": "Y2", "k": 300.0, "x": 40.0}],
        v_y=100.0,
        x_cm=20.0,
        plan_lx=40.0,
        include_accidental_5pct=False,
    )
    assert math.isclose(cr["x_cr"], 30.0, rel_tol=1e-9)
    aci = vcs.aci_development_length_and_anchor(fc_val=4000.0, fy_val=60000.0, bar_dia=0.75, units="US", n_ua=5.0, phi_nn=10.0, v_ua=5.0, phi_vn=10.0)
    assert aci["ld_in"] >= 12.0 and aci["anchor_elliptical_passed"] is True
