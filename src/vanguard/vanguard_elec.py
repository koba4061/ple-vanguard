"""First-principles Electrical Engineering solvers (Type A) & physical invariants (Type B) (E-01..E-23).

Covers Short-Circuit/Per-Unit/Symmetrical Components, Protection Coordination (IEEE C37.112 / IEC 60255)
& Cable Adiabatic Withstand (IEC 60949 / Onderdonk), Power Triangle/Unbalance/K-Factor/Motor Start,
Solar PV String Sizing & Peukert UPS/DC Drop, Grounding (Dwight/Sverak/Wenner), and Point Illuminance.
Pure Python stdlib (no copyrighted code tables).
"""

from __future__ import annotations

import cmath
import math
from pathlib import Path
from typing import Any, Mapping, Sequence


# ---------------------------------------------------------------------------
# E-01..E-05: Fault & Short-Circuit Analysis
# ---------------------------------------------------------------------------
def pu_impedance_base_convert(
    z_pu_old: complex | float,
    v_base_old_kv: float,
    s_base_old_mva: float,
    v_base_new_kv: float,
    s_base_new_mva: float,
) -> dict[str, Any]:
    """Convert per-unit impedance to a new (V_kV, S_MVA) base with ohmic invariance check (E-01)."""
    if min(v_base_old_kv, s_base_old_mva, v_base_new_kv, s_base_new_mva) <= 0.0:
        raise ValueError("All base voltage and MVA values must be > 0")
    z_old = complex(z_pu_old)
    z_new = z_old * ((v_base_old_kv / v_base_new_kv) ** 2) * (s_base_new_mva / s_base_old_mva)
    z_base_old = (v_base_old_kv ** 2) / s_base_old_mva
    z_base_new = (v_base_new_kv ** 2) / s_base_new_mva
    ohmic_err = abs(z_new * z_base_new - z_old * z_base_old)
    return {
        "z_pu_new": z_new,
        "r_pu_new": z_new.real,
        "x_pu_new": z_new.imag,
        "z_base_new_ohm": z_base_new,
        "ohmic_invariance_ok": ohmic_err <= 1e-9 * max(abs(z_old * z_base_old), 1.0),
    }


def thevenin_fault_stack(
    series_impedances_ohm: Sequence[tuple[float, float]],
    v_ll_v: float,
    *,
    parallel_motor_impedances_ohm: Sequence[tuple[float, float]] = (),
    c_factor: float = 1.0,
) -> dict[str, Any]:
    """Combine utility/xfmr/cable series impedances + parallel motor branches for 3-phase fault (E-02, E-05)."""
    if v_ll_v <= 0.0 or c_factor <= 0.0:
        raise ValueError("v_ll_v and c_factor must be > 0")
    z_sys = sum(complex(r, x) for r, x in series_impedances_ohm)
    if abs(z_sys) <= 0.0:
        raise ValueError("Series impedance sum must be non-zero")
    y_tot = 1.0 / z_sys
    for rm, xm in parallel_motor_impedances_ohm:
        zm = complex(rm, xm)
        if abs(zm) > 0.0:
            y_tot += 1.0 / zm
    z_th = 1.0 / y_tot
    i_k_3ph = (c_factor * v_ll_v) / (math.sqrt(3.0) * abs(z_th))
    xr = (z_th.imag / z_th.real) if abs(z_th.real) > 1e-12 else math.inf
    return {
        "z_th_ohm": z_th,
        "r_th_ohm": z_th.real,
        "x_th_ohm": z_th.imag,
        "z_th_mag_ohm": abs(z_th),
        "x_over_r": xr,
        "i_sc_3ph_sym_a": i_k_3ph,
        "s_sc_3ph_mva": math.sqrt(3.0) * v_ll_v * i_k_3ph / 1e6,
    }


def asym_short_circuit_factors(
    i_sym_rms_a: float,
    x_over_r: float,
    *,
    freq_hz: float = 60.0,
    time_s: float | None = None,
) -> dict[str, Any]:
    """Compute IEC 60909 peak factor kappa & i_p and IEEE 141 asymmetrical RMS factor (E-03)."""
    if i_sym_rms_a <= 0.0 or x_over_r <= 0.0 or freq_hz <= 0.0:
        raise ValueError("i_sym_rms_a, x_over_r, and freq_hz must be > 0")
    kappa = 1.02 + 0.98 * math.exp(-3.0 / x_over_r)
    i_peak = kappa * math.sqrt(2.0) * i_sym_rms_a
    t = (0.5 / freq_hz) if time_s is None else float(time_s)
    omega = 2.0 * math.pi * freq_hz
    m_rms = math.sqrt(1.0 + 2.0 * math.exp(-2.0 * omega * t / x_over_r))
    return {
        "kappa_iec60909": kappa,
        "i_peak_asym_a": i_peak,
        "m_rms_ieee": m_rms,
        "i_asym_rms_a": m_rms * i_sym_rms_a,
        "bounds_ok": (1.02 <= kappa < 2.0) and (1.0 <= m_rms <= math.sqrt(3.0) + 1e-9),
    }


def symmetrical_components_faults(
    v_ll_v: float,
    z1_ohm: complex,
    z2_ohm: complex,
    z0_ohm: complex,
    *,
    z_fault_ohm: complex = 0j,
    c_factor: float = 1.0,
) -> dict[str, Any]:
    """Compute 3-phase, SLG, LL, and LLG fault currents via Fortescue symmetrical components (E-04)."""
    if v_ll_v <= 0.0:
        raise ValueError("v_ll_v must be > 0")
    v_f = c_factor * v_ll_v / math.sqrt(3.0)
    z1, z2, z0, zf = complex(z1_ohm), complex(z2_ohm), complex(z0_ohm), complex(z_fault_ohm)
    i_3ph = v_f / (z1 + zf)
    i_slg_0 = v_f / (z1 + z2 + z0 + 3.0 * zf)
    i_slg = 3.0 * i_slg_0
    i_ll = math.sqrt(3.0) * v_f / (z1 + z2 + zf)
    z_par = (z2 * (z0 + 3.0 * zf)) / (z2 + z0 + 3.0 * zf)
    i1_llg = v_f / (z1 + z_par)
    i0_llg = -i1_llg * z2 / (z2 + z0 + 3.0 * zf)
    i_llg_ground = 3.0 * i0_llg
    return {
        "i_3ph_a": abs(i_3ph),
        "i_slg_a": abs(i_slg),
        "i_ll_a": abs(i_ll),
        "i_llg_ground_a": abs(i_llg_ground),
        "ll_to_3ph_ratio": abs(i_ll) / max(abs(i_3ph), 1e-15),
    }


# ---------------------------------------------------------------------------
# E-06..E-08: Protection Coordination & Cable Adiabatic Short-Circuit Withstand
# ---------------------------------------------------------------------------
_IEEE_CURVES: dict[str, tuple[float, float, float]] = {
    "moderately_inverse": (0.0515, 0.1140, 0.02),
    "very_inverse": (19.61, 0.491, 2.0),
    "extremely_inverse": (28.2, 0.1217, 2.0),
}
_IEC_CURVES: dict[str, tuple[float, float]] = {
    "standard_inverse": (0.14, 0.02),
    "very_inverse": (13.5, 1.0),
    "extremely_inverse": (80.0, 2.0),
    "long_time_inverse": (120.0, 1.0),
}


def overcurrent_trip_time(
    fault_current_a: float,
    pickup_current_a: float,
    time_dial: float,
    *,
    standard: str = "IEEE",
    curve: str = "very_inverse",
) -> dict[str, Any]:
    """Compute ANSI 51 inverse-time overcurrent relay trip time per IEEE C37.112 or IEC 60255 (E-06)."""
    if pickup_current_a <= 0.0 or time_dial <= 0.0:
        raise ValueError("pickup_current_a and time_dial must be > 0")
    m = fault_current_a / pickup_current_a
    if m <= 1.0:
        return {"multiple_m": m, "will_trip": False, "trip_time_s": math.inf}
    std = standard.upper()
    c_key = curve.lower()
    if std == "IEEE":
        if c_key not in _IEEE_CURVES:
            raise ValueError(f"Unknown IEEE curve {curve!r}")
        a, b, p = _IEEE_CURVES[c_key]
        t_s = time_dial * (a / (m ** p - 1.0) + b)
    elif std == "IEC":
        if c_key not in _IEC_CURVES:
            raise ValueError(f"Unknown IEC curve {curve!r}")
        k, alpha = _IEC_CURVES[c_key]
        t_s = time_dial * (k / (m ** alpha - 1.0))
    else:
        raise ValueError("standard must be 'IEEE' or 'IEC'")
    return {"multiple_m": m, "will_trip": True, "trip_time_s": t_s}


def check_cti_coordination_sweep(
    upstream_cfg: Mapping[str, Any],
    downstream_cfg: Mapping[str, Any],
    i_min_a: float,
    i_max_a: float,
    *,
    cti_min_s: float = 0.25,
    n_points: int = 50,
) -> dict[str, Any]:
    """Sweep fault current [i_min_a, i_max_a] to verify upstream-downstream CTI >= cti_min_s (E-07)."""
    if i_min_a <= 0.0 or i_max_a <= i_min_a:
        raise ValueError("Require 0 < i_min_a < i_max_a")
    min_margin = math.inf
    worst_i = i_min_a
    for idx in range(max(2, n_points)):
        frac = idx / (max(2, n_points) - 1)
        curr = i_min_a * ((i_max_a / i_min_a) ** frac)
        t_up = overcurrent_trip_time(curr, **upstream_cfg)["trip_time_s"]
        t_dn = overcurrent_trip_time(curr, **downstream_cfg)["trip_time_s"]
        if math.isfinite(t_dn):
            margin = t_up - t_dn
            if margin < min_margin:
                min_margin = margin
                worst_i = curr
    return {
        "passed": min_margin >= cti_min_s - 1e-9,
        "min_cti_s": min_margin,
        "worst_current_a": worst_i,
        "required_cti_s": cti_min_s,
    }


def cable_adiabatic_withstand(
    fault_current_a: float,
    clearing_time_s: float,
    area_mm2: float,
    *,
    material: str = "copper",
    t_initial_c: float = 90.0,
    t_final_c: float = 250.0,
) -> dict[str, Any]:
    """Check cable adiabatic short-circuit withstand I^2*t <= k^2*S^2 (IEC 60949 & Onderdonk) (E-08)."""
    if min(fault_current_a, clearing_time_s, area_mm2) <= 0.0 or t_final_c <= t_initial_c:
        raise ValueError("Require positive I, t, area and t_final_c > t_initial_c")
    mat = material.lower()
    if mat in ("cu", "copper"):
        k_mat, beta, c_icea = 226.0, 234.5, 0.0297
    elif mat in ("al", "aluminum", "aluminium"):
        k_mat, beta, c_icea = 148.0, 228.0, 0.0125
    else:
        raise ValueError("material must be 'copper' or 'aluminum'")
    k_iec = k_mat * math.sqrt(math.log((t_final_c + beta) / (t_initial_c + beta)))
    i_max_iec = k_iec * area_mm2 / math.sqrt(clearing_time_s)
    area_cmil = area_mm2 * 1973.5252
    i_max_icea = area_cmil * math.sqrt((c_icea / clearing_time_s) * math.log10((t_final_c + beta) / (t_initial_c + beta)))
    s_min_mm2 = fault_current_a * math.sqrt(clearing_time_s) / k_iec
    return {
        "passed": fault_current_a <= i_max_iec + 1e-9,
        "k_factor_iec60949": k_iec,
        "i_max_allowable_iec_a": i_max_iec,
        "i_max_allowable_icea_a": i_max_icea,
        "s_min_required_mm2": s_min_mm2,
        "adiabatic_time_valid": clearing_time_s <= 5.0,
    }


# ---------------------------------------------------------------------------
# E-09..E-14: Power Triangle, Unbalance, Transformer Regulation/K-Factor, Motor Start
# ---------------------------------------------------------------------------
def power_triangle_3ph(
    *,
    v_ll_v: float | None = None,
    i_line_a: float | None = None,
    p_w: float | None = None,
    q_var: float | None = None,
    s_va: float | None = None,
    pf: float | None = None,
    lagging: bool = True,
) -> dict[str, Any]:
    """Solve balanced 3-phase AC power triangle (P, Q, S, PF) with conservation check (E-09)."""
    if s_va is None and v_ll_v is not None and i_line_a is not None:
        s_va = math.sqrt(3.0) * v_ll_v * i_line_a
    if p_w is not None and q_var is not None:
        s_va = math.hypot(p_w, q_var)
        pf = p_w / s_va if s_va > 0 else 1.0
    elif s_va is not None and pf is not None:
        if not (-1.0 <= pf <= 1.0):
            raise ValueError("pf must be in [-1, 1]")
        p_w = s_va * abs(pf)
        q_mag = s_va * math.sqrt(max(0.0, 1.0 - pf * pf))
        q_var = q_mag if lagging else -q_mag
    elif p_w is not None and pf is not None:
        if abs(pf) <= 0.0 or abs(pf) > 1.0:
            raise ValueError("pf must be in (0, 1]")
        s_va = abs(p_w) / abs(pf)
        q_mag = s_va * math.sqrt(max(0.0, 1.0 - pf * pf))
        q_var = q_mag if lagging else -q_mag
    else:
        raise ValueError("Provide (p_w, q_var), (s_va, pf), (p_w, pf), or (v_ll_v, i_line_a, pf)")

    res = abs(s_va ** 2 - (p_w ** 2 + q_var ** 2)) / max(s_va ** 2, 1e-12)
    return {"p_w": p_w, "q_var": q_var, "s_va": s_va, "pf": p_w / max(s_va, 1e-12), "conservation_ok": res <= 1e-9}


def check_voltage_and_panel_unbalance(
    phase_values: Sequence[float],
    *,
    complex_phasors: Sequence[complex] | None = None,
    mode: str = "voltage",
) -> dict[str, Any]:
    """Compute NEMA MG 1 voltage unbalance %, true VUF |V2|/|V1|, or panelboard load imbalance % (E-10, E-11)."""
    if len(phase_values) != 3:
        raise ValueError("Require exactly 3 phase values (A, B, C or AB, BC, CA)")
    vals = [float(v) for v in phase_values]
    avg = sum(vals) / 3.0
    if avg <= 0.0:
        raise ValueError("Average phase magnitude must be > 0")
    max_dev_pct = max(abs(v - avg) for v in vals) / avg * 100.0
    spread_pct = (max(vals) - min(vals)) / avg * 100.0
    out: dict[str, Any] = {
        "avg": avg,
        "nema_lvur_or_dev_pct": max_dev_pct,
        "spread_imbalance_pct": spread_pct,
    }
    if mode.lower() == "voltage":
        out["nema_derating_required"] = max_dev_pct > 1.0
        out["nema_prohibited_gt_5pct"] = max_dev_pct > 5.0
    else:
        out["panel_balance_within_10pct"] = max_dev_pct <= 10.0
    if complex_phasors is not None and len(complex_phasors) == 3:
        a = cmath.rect(1.0, math.radians(120.0))
        a2 = a * a
        va, vb, vc = (complex(x) for x in complex_phasors)
        v1 = (va + a * vb + a2 * vc) / 3.0
        v2 = (va + a2 * vb + a * vc) / 3.0
        out["true_vuf_pct"] = (abs(v2) / max(abs(v1), 1e-15)) * 100.0
    return out


def transformer_reg_and_kfactor(
    *,
    pct_r: float | None = None,
    pct_x: float | None = None,
    pf: float = 0.85,
    lagging: bool = True,
    harmonic_currents: Mapping[int, float] | None = None,
    i_rated_a: float | None = None,
    p_ec_r_pu: float = 0.10,
) -> dict[str, Any]:
    """Compute transformer voltage regulation %VR and IEEE C57.110 K-factor / harmonic derating (E-12, E-13)."""
    out: dict[str, Any] = {}
    if pct_r is not None and pct_x is not None:
        sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
        sgn = 1.0 if lagging else -1.0
        out["voltage_regulation_pct"] = pct_r * pf + sgn * pct_x * sin_phi
    if harmonic_currents:
        sum_i2 = sum(float(i_h) ** 2 for i_h in harmonic_currents.values())
        sum_i2_h2 = sum((float(i_h) ** 2) * (int(h) ** 2) for h, i_h in harmonic_currents.items())
        if sum_i2 <= 0.0:
            raise ValueError("harmonic_currents must contain non-zero current")
        f_hl = sum_i2_h2 / sum_i2
        i_max_pu = math.sqrt((1.0 + p_ec_r_pu) / (1.0 + f_hl * p_ec_r_pu))
        out.update({"f_hl": f_hl, "i_max_derated_pu": i_max_pu})
        if i_rated_a is not None and i_rated_a > 0.0:
            out["k_factor"] = sum_i2_h2 / (i_rated_a ** 2)
    return out


def motor_start_voltage_dip(
    s_lr_kva: float,
    s_sc_bus_kva: float,
    *,
    limit_pct: float = 15.0,
) -> dict[str, Any]:
    """Compute DOL motor starting voltage dip % and quadratic starting torque factor (E-14)."""
    if s_lr_kva <= 0.0 or s_sc_bus_kva <= 0.0:
        raise ValueError("s_lr_kva and s_sc_bus_kva must be > 0")
    vd_pct = (s_lr_kva / (s_sc_bus_kva + s_lr_kva)) * 100.0
    v_pu = 1.0 - vd_pct / 100.0
    return {
        "voltage_dip_pct": vd_pct,
        "terminal_voltage_pu": v_pu,
        "starting_torque_ratio": v_pu ** 2,
        "passed": vd_pct <= limit_pct + 1e-9,
    }


# ---------------------------------------------------------------------------
# E-15..E-18: Solar PV, BESS/UPS Peukert & DC Voltage Drop
# ---------------------------------------------------------------------------
def pv_string_sizing_and_ratio(
    voc_stc_v: float,
    vmp_stc_v: float,
    beta_voc_pct_per_c: float,
    t_amb_min_c: float,
    t_cell_max_c: float,
    v_sys_max_v: float,
    v_mppt_min_v: float,
    *,
    beta_vmp_pct_per_c: float | None = None,
    n_total_modules: int | None = None,
    p_mod_stc_w: float | None = None,
    p_inv_ac_w: float | None = None,
) -> dict[str, Any]:
    """Compute cold Voc / hot Vmp temperature-corrected PV string bounds [N_min, N_max] & DC/AC ratio (E-15, E-16)."""
    b_vmp = beta_voc_pct_per_c if beta_vmp_pct_per_c is None else beta_vmp_pct_per_c
    voc_cold = voc_stc_v * (1.0 + (beta_voc_pct_per_c / 100.0) * (t_amb_min_c - 25.0))
    vmp_hot = vmp_stc_v * (1.0 + (b_vmp / 100.0) * (t_cell_max_c - 25.0))
    n_max = math.floor(v_sys_max_v / voc_cold)
    n_min = math.ceil(v_mppt_min_v / vmp_hot)
    out: dict[str, Any] = {
        "voc_cold_v": voc_cold,
        "vmp_hot_v": vmp_hot,
        "n_series_min": n_min,
        "n_series_max": n_max,
        "feasible": n_min <= n_max,
    }
    if n_total_modules and p_mod_stc_w and p_inv_ac_w:
        dc_ac = (n_total_modules * p_mod_stc_w) / p_inv_ac_w
        out["dc_ac_ratio"] = dc_ac
        out["dc_ac_typical_1_10_to_1_35"] = 1.10 <= dc_ac <= 1.35
    return out


def battery_peukert_runtime_and_dc_vd(
    p_ac_load_w: float,
    v_dc_v: float,
    capacity_ah: float,
    *,
    eta_inv: float = 0.92,
    ref_hours_h: float = 20.0,
    peukert_k: float = 1.05,
    dod_frac: float = 0.80,
    dc_one_way_len_m: float | None = None,
    r_dc_ohm_per_m: float | None = None,
) -> dict[str, Any]:
    """Compute Peukert battery/UPS runtime, usable energy, and 2-wire DC voltage drop (E-17, E-18)."""
    if min(p_ac_load_w, v_dc_v, capacity_ah, ref_hours_h) <= 0.0 or not (0.0 < eta_inv <= 1.0) or peukert_k < 1.0:
        raise ValueError("Invalid battery/UPS parameters")
    i_dc = p_ac_load_w / (eta_inv * v_dc_v)
    t_full_h = ref_hours_h * ((capacity_ah / (i_dc * ref_hours_h)) ** peukert_k)
    t_usable_h = t_full_h * dod_frac
    e_usable_wh = v_dc_v * capacity_ah * dod_frac * eta_inv
    out: dict[str, Any] = {
        "i_dc_a": i_dc,
        "runtime_full_h": t_full_h,
        "runtime_usable_dod_h": t_usable_h,
        "usable_energy_wh": e_usable_wh,
    }
    if dc_one_way_len_m is not None and r_dc_ohm_per_m is not None:
        dv = 2.0 * i_dc * dc_one_way_len_m * r_dc_ohm_per_m
        vd_pct = (dv / v_dc_v) * 100.0
        out.update({"dc_vdrop_v": dv, "dc_vdrop_pct": vd_pct, "dc_vdrop_within_3pct": vd_pct <= 3.0})
    return out


# ---------------------------------------------------------------------------
# E-19..E-21: Grounding (Dwight, IEEE 80 Sverak, IEEE 81 Wenner)
# ---------------------------------------------------------------------------
def grounding_dwight_sverak_wenner(
    *,
    rho_ohm_m: float | None = None,
    rod_length_m: float | None = None,
    rod_radius_m: float | None = None,
    rod_spacing_m: float | None = None,
    grid_area_m2: float | None = None,
    grid_total_len_m: float | None = None,
    grid_depth_m: float | None = None,
    wenner_spacing_a_m: float | None = None,
    wenner_r_ohm: float | None = None,
    wenner_depth_b_m: float = 0.0,
) -> dict[str, Any]:
    """Compute Wenner soil resistivity (IEEE 81), Dwight rod resistance, and Sverak grid resistance (E-19..E-21)."""
    out: dict[str, Any] = {}
    if wenner_spacing_a_m is not None and wenner_r_ohm is not None:
        a = float(wenner_spacing_a_m)
        b = float(wenner_depth_b_m)
        if b <= 0.0:
            rho_w = 2.0 * math.pi * a * wenner_r_ohm
        else:
            rho_w = (4.0 * math.pi * a * wenner_r_ohm) / (
                1.0 + 2.0 * a / math.sqrt(a * a + 4.0 * b * b) - a / math.sqrt(a * a + b * b)
            )
        out["wenner_rho_ohm_m"] = rho_w
        if rho_ohm_m is None:
            rho_ohm_m = rho_w

    if rho_ohm_m is not None and rod_length_m is not None and rod_radius_m is not None:
        if rod_length_m <= rod_radius_m:
            raise ValueError("Require rod_length_m >> rod_radius_m (pass RADIUS, not diameter)")
        r1 = (rho_ohm_m / (2.0 * math.pi * rod_length_m)) * (math.log(4.0 * rod_length_m / rod_radius_m) - 1.0)
        out["dwight_single_rod_ohm"] = r1
        if rod_spacing_m is not None and rod_spacing_m > 0.0:
            out["dwight_two_parallel_rods_ohm"] = 0.5 * r1 + rho_ohm_m / (4.0 * math.pi * rod_spacing_m)

    if rho_ohm_m is not None and grid_area_m2 is not None and grid_total_len_m is not None and grid_depth_m is not None:
        rg = rho_ohm_m * (
            1.0 / grid_total_len_m
            + (1.0 / math.sqrt(20.0 * grid_area_m2)) * (1.0 + 1.0 / (1.0 + grid_depth_m * math.sqrt(20.0 / grid_area_m2)))
        )
        out["sverak_grid_resistance_ohm"] = rg
        out["sverak_depth_in_ieee80_range"] = 0.25 <= grid_depth_m <= 2.5
    return out


# ---------------------------------------------------------------------------
# E-22..E-23: Point-by-Point Illuminance & IEEE 141 Load Factors
# ---------------------------------------------------------------------------
def lighting_cos3_and_load_factors(
    *,
    intensity_cd: float | None = None,
    mount_height: float | None = None,
    horiz_offset: float = 0.0,
    connected_load: float | None = None,
    indiv_max_demands: Sequence[float] | None = None,
    system_coincident_demand: float | None = None,
) -> dict[str, Any]:
    """Compute point-by-point inverse-square cos^3(theta) illuminance & IEEE 141 load factors (E-22, E-23)."""
    out: dict[str, Any] = {}
    if intensity_cd is not None and mount_height is not None:
        if mount_height <= 0.0:
            raise ValueError("mount_height must be > 0")
        d3 = (mount_height ** 2 + horiz_offset ** 2) ** 1.5
        out["e_horizontal"] = intensity_cd * mount_height / d3
        out["e_vertical"] = intensity_cd * abs(horiz_offset) / d3
    if indiv_max_demands and system_coincident_demand is not None:
        sum_d = sum(float(x) for x in indiv_max_demands)
        if system_coincident_demand <= 0.0:
            raise ValueError("system_coincident_demand must be > 0")
        div_f = sum_d / system_coincident_demand
        coinc_f = 1.0 / div_f
        out.update(
            {
                "sum_individual_demands": sum_d,
                "diversity_factor_ieee": div_f,
                "coincidence_factor": coinc_f,
                "diversity_ge_1_ok": div_f >= 1.0 - 1e-9,
            }
        )
        if connected_load is not None and connected_load > 0.0:
            df = system_coincident_demand / connected_load
            out["demand_factor"] = df
            out["demand_le_1_ok"] = 0.0 < df <= 1.0 + 1e-9
    return out


def mv_neher_mcgrath_and_shield_check(
    *,
    tc_max_c: float | None = None,
    ta_c: float | None = None,
    delta_td_c: float = 0.0,
    r_dc_ohm_per_ft: float | None = None,
    yc_skin_prox: float = 0.0,
    r_ca_eff_thermal_ohm_ft: float | None = None,
    shield_loss_factor_qs: float = 1.0,
    soil_rho_actual: float | None = None,
    soil_rho_base: float = 90.0,
    base_ampacity_a: float | None = None,
    load_current_a: float | None = None,
    v_ll_volts: float | None = None,
    length_kft: float | None = None,
    r_ohm_per_kft: float | None = None,
    x_ohm_per_kft: float | None = None,
    power_factor: float = 0.90,
    n_parallel: int = 1,
    max_vd_pct: float = 5.0,
) -> dict[str, Any]:
    """Compute Neher-McGrath MV cable ampacity (NEC 310.60 / IEEE 835), soil-rho scaling, and 3-phase MV R*cos+X*sin VD (E-24)."""
    out: dict[str, Any] = {}
    if None not in (tc_max_c, ta_c, r_dc_ohm_per_ft, r_ca_eff_thermal_ohm_ft):
        dt = float(tc_max_c) - (float(ta_c) + float(delta_td_c))  # type: ignore[arg-type]
        if dt <= 0.0:
            raise ValueError("Effective temperature rise (Tc - Ta - dTd) must be > 0")
        r_ac = float(r_dc_ohm_per_ft) * (1.0 + max(0.0, float(yc_skin_prox)))  # type: ignore[arg-type]
        denom = r_ac * float(r_ca_eff_thermal_ohm_ft) * max(1.0, float(shield_loss_factor_qs))  # type: ignore[arg-type]
        if denom <= 0.0:
            raise ValueError("Thermal resistance denominator must be > 0")
        i_nm = math.sqrt(dt / denom)
        out["neher_mcgrath_ampacity_a"] = i_nm
        if load_current_a is not None:
            per_cond = float(load_current_a) / max(1, int(n_parallel))
            out["neher_mcgrath_passed"] = i_nm >= per_cond - 1e-9
            out["neher_mcgrath_margin_a"] = i_nm - per_cond
    if soil_rho_actual is not None and base_ampacity_a is not None and float(soil_rho_actual) > 0.0:
        # First-order soil resistivity ampacity adjustment: sqrt(rho_base / rho_actual)
        factor = math.sqrt(float(soil_rho_base) / float(soil_rho_actual))
        adj_amp = float(base_ampacity_a) * factor
        out["soil_rho_factor"] = factor
        out["rho_adjusted_ampacity_a"] = adj_amp
    if None not in (load_current_a, v_ll_volts, length_kft, r_ohm_per_kft, x_ohm_per_kft):
        pf = max(-1.0, min(1.0, float(power_factor)))
        sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
        i_per = float(load_current_a) / max(1, int(n_parallel))  # type: ignore[arg-type]
        dv_ll = math.sqrt(3.0) * i_per * float(length_kft) * (float(r_ohm_per_kft) * pf + float(x_ohm_per_kft) * sin_phi)  # type: ignore[arg-type]
        vd_pct = 100.0 * dv_ll / float(v_ll_volts)  # type: ignore[arg-type]
        i2r_kw = 3.0 * (i_per ** 2) * max(1, int(n_parallel)) * float(r_ohm_per_kft) * float(length_kft) / 1000.0  # type: ignore[arg-type]
        out.update(
            {
                "mv_vd_volts_ll": dv_ll,
                "mv_vd_pct": vd_pct,
                "mv_vd_passed": vd_pct <= float(max_vd_pct) + 1e-9,
                "mv_vd_margin_pct": float(max_vd_pct) - vd_pct,
                "mv_line_loss_kw": i2r_kw,
            }
        )
    return out


VANGUARD_ELEC_SOURCE: str = Path(__file__).read_text(encoding="utf-8")
