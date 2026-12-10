"""First-principles Mechanical Engineering solvers (Type A) & physical invariants (Type B) (M-01..M-34).

Covers Psychrometrics, Heat Exchangers (e-NTU), Pipe Networks & Water Hammer, Heat Transfer,
Refrigeration/HVAC Thermodynamics, CFD/FEA Verification (Roache GCI, y+, Peclet),
ASME UG-27 Pressure Vessels, SDOF Vibration, and Acoustics/Maekawa Barriers.
Pure Python stdlib (no copyrighted code tables).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping, Sequence


# ---------------------------------------------------------------------------
# M-01..M-05: Psychrometrics (ASHRAE Fundamentals Ch. 1 — Hyland-Wexler)
# ---------------------------------------------------------------------------
def _hyland_wexler_pws_pa(temp_c: float) -> float:
    """Saturation vapor pressure of liquid water over 0..200 C (Pa) per ASHRAE Hyland-Wexler."""
    t_k = float(temp_c) + 273.15
    if t_k < 273.15 or t_k > 473.15:
        # Sub-zero ice branch (200..273.15 K)
        if 173.15 <= t_k < 273.15:
            ln_p = (
                -5674.5359 / t_k
                + 6.3925247
                - 9.6778430e-3 * t_k
                + 6.2215701e-7 * (t_k ** 2)
                + 2.0747825e-9 * (t_k ** 3)
                - 9.4840240e-13 * (t_k ** 4)
                + 4.1635019 * math.log(t_k)
            )
            return math.exp(ln_p)
        raise ValueError(f"Temperature {temp_c} C outside Hyland-Wexler range [-100, 200] C")
    ln_p = (
        -5800.2206 / t_k
        + 1.3914993
        - 4.8640239e-2 * t_k
        + 4.1764768e-5 * (t_k ** 2)
        - 1.4452093e-8 * (t_k ** 3)
        + 6.5459673 * math.log(t_k)
    )
    return math.exp(ln_p)


def psychrometric_state(
    t_db: float,
    rh_frac: float,
    *,
    p_atm: float | None = None,
    units: str = "SI",
) -> dict[str, Any]:
    """Compute moist-air state (p_ws, W, h, v, rho_moist, T_dp) via ASHRAE Hyland-Wexler (M-01..M-05).

    Args:
        t_db: Dry-bulb temperature (C for SI, F for US).
        rh_frac: Relative humidity as fraction in [0, 1] (values > 1 raise ValueError).
        p_atm: Atmospheric pressure (Pa for SI, default 101325; psia for US, default 14.696).
        units: ``"SI"`` or ``"US"``.
    """
    u = units.upper()
    if not (0.0 <= rh_frac <= 1.0):
        raise ValueError(f"rh_frac must be in [0, 1] (got {rh_frac}); convert % by dividing by 100")

    t_c = float(t_db) if u == "SI" else (float(t_db) - 32.0) * 5.0 / 9.0
    p_pa = (101325.0 if p_atm is None else float(p_atm)) if u == "SI" else (
        (14.6959488 if p_atm is None else float(p_atm)) * 6894.757293168
    )
    p_ws_pa = _hyland_wexler_pws_pa(t_c)
    p_w_pa = rh_frac * p_ws_pa
    if p_w_pa >= p_pa:
        raise ValueError("Water vapor partial pressure >= total atmospheric pressure (boiling limit)")

    w = 0.621945 * p_w_pa / (p_pa - p_w_pa)
    w_sat = 0.621945 * p_ws_pa / max(p_pa - p_ws_pa, 1e-9) if p_ws_pa < p_pa else math.inf
    h_kj_kg = 1.006 * t_c + w * (2501.0 + 1.86 * t_c)
    t_k = t_c + 273.15
    v_m3_kg = (0.287042 * t_k / (p_pa / 1000.0)) * (1.0 + 1.607858 * w)
    rho_moist_kg_m3 = (1.0 + w) / v_m3_kg

    # Exact dew-point by bisection on Hyland-Wexler (fallback -100 C if rh==0)
    if rh_frac <= 0.0:
        t_dp_c = -100.0
    elif rh_frac >= 1.0:
        t_dp_c = t_c
    else:
        lo, hi = -99.0, t_c
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if _hyland_wexler_pws_pa(mid) < p_w_pa:
                lo = mid
            else:
                hi = mid
        t_dp_c = 0.5 * (lo + hi)

    invariant_ok = (t_dp_c <= t_c + 1e-6) and (0.0 <= w <= w_sat + 1e-9)
    if u == "US":
        return {
            "units": "US",
            "t_db_f": float(t_db),
            "t_dp_f": t_dp_c * 9.0 / 5.0 + 32.0,
            "rh_frac": rh_frac,
            "p_atm_psia": p_pa / 6894.757293168,
            "p_ws_psia": p_ws_pa / 6894.757293168,
            "p_w_psia": p_w_pa / 6894.757293168,
            "humidity_ratio_lb_per_lb": w,
            "humidity_ratio_grains_per_lb": w * 7000.0,
            "enthalpy_btu_per_lb_da": 0.240 * float(t_db) + w * (1061.0 + 0.444 * float(t_db)),
            "specific_volume_ft3_per_lb_da": v_m3_kg * 16.018463,
            "rho_moist_lb_per_ft3": rho_moist_kg_m3 / 16.018463,
            "invariant_ok": invariant_ok,
        }
    return {
        "units": "SI",
        "t_db_c": t_c,
        "t_dp_c": t_dp_c,
        "rh_frac": rh_frac,
        "p_atm_pa": p_pa,
        "p_ws_pa": p_ws_pa,
        "p_w_pa": p_w_pa,
        "humidity_ratio_kg_per_kg": w,
        "enthalpy_kj_per_kg_da": h_kj_kg,
        "specific_volume_m3_per_kg_da": v_m3_kg,
        "rho_moist_kg_per_m3": rho_moist_kg_m3,
        "invariant_ok": invariant_ok,
    }


def psychrometric_adiabatic_mixing(
    m_da_1: float,
    t1_c: float,
    w1: float,
    m_da_2: float,
    t2_c: float,
    w2: float,
    *,
    p_atm_pa: float = 101325.0,
) -> dict[str, Any]:
    """Compute dry-air mass-weighted adiabatic mixing of two moist-air streams & residuals (M-06, M-07)."""
    if m_da_1 <= 0.0 or m_da_2 <= 0.0:
        raise ValueError("Dry-air mass flow rates must be > 0")
    h1 = 1.006 * t1_c + w1 * (2501.0 + 1.86 * t1_c)
    h2 = 1.006 * t2_c + w2 * (2501.0 + 1.86 * t2_c)
    m3 = m_da_1 + m_da_2
    w3 = (m_da_1 * w1 + m_da_2 * w2) / m3
    h3 = (m_da_1 * h1 + m_da_2 * h2) / m3
    t3_c = (h3 - 2501.0 * w3) / (1.006 + 1.86 * w3)
    p_ws3 = _hyland_wexler_pws_pa(t3_c)
    w_sat3 = 0.621945 * p_ws3 / max(p_atm_pa - p_ws3, 1e-9)
    fog_risk = w3 > w_sat3
    mass_res = abs((m_da_1 * w1 + m_da_2 * w2) - m3 * w3)
    energy_res = abs((m_da_1 * h1 + m_da_2 * h2) - m3 * h3)
    return {
        "m_da_3": m3,
        "t3_c": t3_c,
        "w3": w3,
        "h3_kj_per_kg_da": h3,
        "fog_condensation_warning": fog_risk,
        "mass_balance_residual": mass_res,
        "energy_balance_residual": energy_res,
        "passed": (mass_res <= 1e-9) and (energy_res <= 1e-9),
    }


# ---------------------------------------------------------------------------
# M-08..M-11: Heat Exchangers (e-NTU all 7 geometries, UA with fouling, 2nd Law)
# ---------------------------------------------------------------------------
def heat_exchanger_effectiveness_ntu(
    c_hot: float,
    c_cold: float,
    ua: float,
    *,
    config: str = "counterflow",
    t_hot_in: float | None = None,
    t_cold_in: float | None = None,
) -> dict[str, Any]:
    """Unified e-NTU heat exchanger solver for all 7 standard geometries + 2nd-Law check (M-08..M-11).

    ``config`` in ``{"counterflow", "parallel", "shell_and_tube", "crossflow_unmixed",
    "crossflow_cmin_mixed", "crossflow_cmax_mixed", "phase_change"}``.
    """
    if c_hot <= 0.0 or c_cold <= 0.0 or ua < 0.0:
        raise ValueError("c_hot, c_cold must be > 0 and ua >= 0")
    c_min = min(c_hot, c_cold)
    c_max = max(c_hot, c_cold)
    c_r = 0.0 if config == "phase_change" else (c_min / c_max)
    ntu = ua / c_min
    cfg = config.lower()

    if ntu == 0.0:
        eps = 0.0
    elif cfg == "phase_change" or c_r == 0.0:
        eps = 1.0 - math.exp(-ntu)
    elif cfg == "counterflow":
        if abs(1.0 - c_r) < 1e-9:
            eps = ntu / (1.0 + ntu)
        else:
            e_term = math.exp(-ntu * (1.0 - c_r))
            eps = (1.0 - e_term) / (1.0 - c_r * e_term)
    elif cfg == "parallel":
        eps = (1.0 - math.exp(-ntu * (1.0 + c_r))) / (1.0 + c_r)
    elif cfg == "shell_and_tube":
        s = math.sqrt(1.0 + c_r * c_r)
        e_term = math.exp(-ntu * s)
        eps = 2.0 / (1.0 + c_r + s * (1.0 + e_term) / max(1.0 - e_term, 1e-15))
    elif cfg == "crossflow_unmixed":
        eps = 1.0 - math.exp((ntu ** 0.22 / c_r) * (math.exp(-c_r * (ntu ** 0.78)) - 1.0))
    elif cfg == "crossflow_cmin_mixed":
        eps = (1.0 / c_r) * (1.0 - math.exp(-c_r * (1.0 - math.exp(-ntu))))
    elif cfg == "crossflow_cmax_mixed":
        eps = 1.0 - math.exp(-(1.0 / c_r) * (1.0 - math.exp(-c_r * ntu)))
    else:
        raise ValueError(f"Unsupported heat exchanger config: {config!r}")

    out: dict[str, Any] = {
        "config": cfg,
        "c_min": c_min,
        "c_max": c_max,
        "c_r": c_r,
        "ntu": ntu,
        "effectiveness": eps,
        "bounds_ok": 0.0 <= eps <= 1.0 + 1e-12,
    }
    if t_hot_in is not None and t_cold_in is not None:
        q_max = c_min * (t_hot_in - t_cold_in)
        q = eps * q_max
        t_hot_out = t_hot_in - q / c_hot
        t_cold_out = t_cold_in + q / c_cold
        q_h = c_hot * (t_hot_in - t_hot_out)
        q_c = c_cold * (t_cold_out - t_cold_in)
        rel_res = abs(q_h - q_c) / max(abs(q_h), abs(q_c), 1e-12)
        second_law_ok = (t_cold_in <= t_cold_out <= t_hot_in + 1e-9) and (t_cold_in - 1e-9 <= t_hot_out <= t_hot_in)
        if cfg == "parallel" and t_hot_in > t_cold_in:
            second_law_ok = second_law_ok and (t_cold_out <= t_hot_out + 1e-9)
        out.update(
            {
                "q_actual": q,
                "t_hot_out": t_hot_out,
                "t_cold_out": t_cold_out,
                "energy_balance_rel_residual": rel_res,
                "second_law_ok": second_law_ok,
            }
        )
    return out


def overall_ua_cylindrical_fouling(
    h_i: float,
    a_i: float,
    h_o: float,
    a_o: float,
    d_o: float,
    d_i: float,
    k_wall: float,
    length: float,
    *,
    rf_i: float = 0.0,
    rf_o: float = 0.0,
) -> dict[str, Any]:
    """Compute clean and fouled overall heat-transfer conductance UA for cylindrical tube wall (M-10)."""
    if min(h_i, a_i, h_o, a_o, d_i, k_wall, length) <= 0.0 or d_o <= d_i:
        raise ValueError("Invalid positive geometry/thermal parameters (require d_o > d_i > 0)")
    r_conv_i = 1.0 / (h_i * a_i)
    r_conv_o = 1.0 / (h_o * a_o)
    r_wall = math.log(d_o / d_i) / (2.0 * math.pi * k_wall * length)
    r_foul_i = rf_i / a_i
    r_foul_o = rf_o / a_o
    r_clean = r_conv_i + r_wall + r_conv_o
    r_dirty = r_clean + r_foul_i + r_foul_o
    return {
        "ua_clean": 1.0 / r_clean,
        "ua_dirty": 1.0 / r_dirty,
        "r_total_dirty": r_dirty,
        "fouling_penalty_pct": (1.0 - (1.0 / r_dirty) / (1.0 / r_clean)) * 100.0,
    }


# ---------------------------------------------------------------------------
# M-12..M-16: Pipe Networks & Transient Hydraulics
# ---------------------------------------------------------------------------
def hazen_williams_head_loss(
    flow: float,
    diameter: float,
    length: float,
    c_hw: float,
    *,
    units: str = "SI",
) -> dict[str, Any]:
    """Compute Hazen-Williams pipe friction head loss (M-12).

    - ``SI``: flow [m^3/s], diameter [m], length [m] -> head_loss [m]
    - ``US_GPM``: flow [gpm], diameter [in], length [ft] -> head_loss [ft]
    - ``US_CFS``: flow [cfs], diameter [ft], length [ft] -> head_loss [ft]
    """
    if min(flow, diameter, length, c_hw) <= 0.0:
        raise ValueError("flow, diameter, length, and c_hw must all be > 0")
    u = units.upper()
    if u == "SI":
        hf = 10.67 * length * (flow ** 1.852) / ((c_hw ** 1.852) * (diameter ** 4.87))
        vel = flow / (0.25 * math.pi * diameter * diameter)
        return {"head_loss_m": hf, "velocity_m_s": vel, "validity_warning": diameter < 0.05 or vel > 3.0}
    if u == "US_GPM":
        hf = 0.2083 * length * ((100.0 / c_hw) ** 1.852) * (flow ** 1.852) / (diameter ** 4.8655)
        vel = 0.4085 * flow / (diameter * diameter)
        return {"head_loss_ft": hf, "velocity_fps": vel, "validity_warning": diameter < 2.0 or vel > 10.0}
    if u == "US_CFS":
        hf = 4.727 * length * (flow ** 1.852) / ((c_hw ** 1.852) * (diameter ** 4.8704))
        vel = flow / (0.25 * math.pi * diameter * diameter)
        return {"head_loss_ft": hf, "velocity_fps": vel, "validity_warning": diameter < (2.0 / 12.0) or vel > 10.0}
    raise ValueError(f"Unsupported units {units!r}; use 'SI', 'US_GPM', or 'US_CFS'")


def hardy_cross_pipe_network(
    pipe_k: Mapping[str, float],
    initial_q: Mapping[str, float],
    loops: Sequence[Sequence[tuple[str, int]]],
    *,
    exponent_n: float = 1.852,
    tol: float = 1e-7,
    max_iter: int = 200,
) -> dict[str, Any]:
    """Solve looped pipe network flows via Hardy-Cross iteration with KVL residual check (M-13).

    ``loops`` is a list of loops; each loop is a sequence of ``(pipe_id, sign)`` (+1 CW, -1 CCW).
    """
    q = {k: float(v) for k, v in initial_q.items()}
    max_loop_hf = math.inf
    iters = 0
    for iters in range(1, max_iter + 1):
        max_loop_hf = 0.0
        for loop in loops:
            num = 0.0
            den = 0.0
            for pid, sgn in loop:
                qi = sgn * q[pid]
                ki = float(pipe_k[pid])
                hf = ki * qi * (abs(qi) ** (exponent_n - 1.0))
                num += hf
                den += exponent_n * ki * (abs(qi) ** (exponent_n - 1.0))
            max_loop_hf = max(max_loop_hf, abs(num))
            if den > 1e-18:
                dq = -num / den
                for pid, sgn in loop:
                    q[pid] += sgn * dq
        if max_loop_hf <= tol:
            break
    return {
        "flows": q,
        "iterations": iters,
        "max_loop_head_residual": max_loop_hf,
        "converged": max_loop_hf <= tol,
    }


def pipe_equivalent_resistance(
    resistances: Sequence[float],
    *,
    arrangement: str = "parallel",
    exponent_n: float = 2.0,
) -> float:
    """Compute series or parallel equivalent pipe resistance K_eq for h_f = K * Q^n (M-14)."""
    ks = [float(k) for k in resistances]
    if not ks or any(k <= 0.0 for k in ks):
        raise ValueError("All pipe resistances K must be > 0")
    arr = arrangement.lower()
    if arr == "series":
        return sum(ks)
    if arr == "parallel":
        return sum(k ** (-1.0 / exponent_n) for k in ks) ** (-exponent_n)
    raise ValueError(f"arrangement must be 'series' or 'parallel', got {arrangement!r}")


def joukowsky_water_hammer(
    delta_v_m_s: float,
    pipe_length_m: float,
    d_in_m: float,
    wall_t_m: float,
    e_pipe_pa: float,
    *,
    rho_kg_m3: float = 998.0,
    k_fluid_pa: float = 2.15e9,
    c1_restraint: float = 0.91,
    valve_closure_s: float | None = None,
    p_static_pa: float | None = None,
    p_vapor_pa: float = 2338.0,
) -> dict[str, Any]:
    """Compute elastic-pipe water-hammer wave speed c, critical closure time t_c, and Joukowsky surge (M-15)."""
    if min(pipe_length_m, d_in_m, wall_t_m, e_pipe_pa, rho_kg_m3, k_fluid_pa) <= 0.0:
        raise ValueError("Physical pipe/fluid parameters must be > 0")
    c_rigid = math.sqrt(k_fluid_pa / rho_kg_m3)
    c_wave = math.sqrt((k_fluid_pa / rho_kg_m3) / (1.0 + (k_fluid_pa * d_in_m / (e_pipe_pa * wall_t_m)) * c1_restraint))
    t_crit = 2.0 * pipe_length_m / c_wave
    dp_full = rho_kg_m3 * c_wave * abs(delta_v_m_s)
    if valve_closure_s is not None and valve_closure_s > t_crit:
        dp_eff = dp_full * (t_crit / valve_closure_s)
        regime = "slow_closure_attenuated"
    else:
        dp_eff = dp_full
        regime = "rapid_closure_full_joukowsky"
    dh_m = dp_eff / (rho_kg_m3 * 9.80665)
    cavitation_risk = bool(p_static_pa is not None and (p_static_pa - dp_eff) <= p_vapor_pa)
    return {
        "wave_speed_m_s": c_wave,
        "rigid_acoustic_limit_m_s": c_rigid,
        "critical_closure_time_s": t_crit,
        "delta_p_pa": dp_eff,
        "delta_head_m": dh_m,
        "regime": regime,
        "column_separation_warning": cavitation_risk,
    }


def thermal_pipe_expansion(
    length_m: float,
    delta_t_k: float,
    alpha_per_k: float,
    *,
    e_pa: float | None = None,
    d_o_m: float | None = None,
    d_i_m: float | None = None,
) -> dict[str, Any]:
    """Compute free thermal expansion dL, constrained axial stress, and metal-area anchor force (M-16)."""
    dl = alpha_per_k * length_m * delta_t_k
    out: dict[str, Any] = {"delta_length_m": dl}
    if e_pa is not None:
        sigma_pa = e_pa * alpha_per_k * delta_t_k
        out["constrained_stress_pa"] = sigma_pa
        if d_o_m is not None and d_i_m is not None:
            if d_o_m <= d_i_m:
                raise ValueError("d_o_m must exceed d_i_m")
            a_metal = 0.25 * math.pi * (d_o_m ** 2 - d_i_m ** 2)
            out["metal_area_m2"] = a_metal
            out["anchor_force_n"] = sigma_pa * a_metal
    return out


# ---------------------------------------------------------------------------
# M-17..M-21: Heat Transfer (Conduction, Critical Radius, Convection, Radiation)
# ---------------------------------------------------------------------------
def composite_thermal_resistance(
    layers: Sequence[tuple[float, float]],
    *,
    geometry: str = "plane",
    area_m2: float = 1.0,
    length_m: float = 1.0,
    r_inner_m: float | None = None,
    h_in: float | None = None,
    h_out: float | None = None,
    t_in_c: float | None = None,
    t_out_c: float | None = None,
) -> dict[str, Any]:
    """Compute 1D composite plane/cylindrical thermal resistance, critical radius, and heat rate (M-17, M-18).

    ``layers`` is a sequence of ``(thickness_m, k_w_mk)`` from inside to outside.
    """
    geom = geometry.lower()
    r_layers: list[float] = []
    r_curr = float(r_inner_m) if r_inner_m is not None else 0.0
    if geom == "plane":
        if h_in:
            r_layers.append(1.0 / (h_in * area_m2))
        for thk, k in layers:
            r_layers.append(thk / (k * area_m2))
        if h_out:
            r_layers.append(1.0 / (h_out * area_m2))
        r_cr = None
    elif geom == "cylinder":
        if r_inner_m is None or r_inner_m <= 0.0:
            raise ValueError("cylinder geometry requires r_inner_m > 0")
        if h_in:
            r_layers.append(1.0 / (2.0 * math.pi * r_curr * length_m * h_in))
        for thk, k in layers:
            r_next = r_curr + thk
            r_layers.append(math.log(r_next / r_curr) / (2.0 * math.pi * k * length_m))
            r_curr = r_next
        if h_out:
            r_layers.append(1.0 / (2.0 * math.pi * r_curr * length_m * h_out))
        r_cr = (layers[-1][1] / h_out) if (layers and h_out) else None
    else:
        raise ValueError(f"geometry must be 'plane' or 'cylinder', got {geometry!r}")

    r_tot = sum(r_layers)
    out: dict[str, Any] = {
        "r_total_k_per_w": r_tot,
        "layer_resistances": r_layers,
        "critical_radius_m": r_cr,
    }
    if t_in_c is not None and t_out_c is not None:
        out["q_watts"] = (t_in_c - t_out_c) / r_tot
    return out


def internal_convection_nusselt(
    re_d: float,
    pr: float,
    *,
    heating: bool = True,
    darcy_f: float | None = None,
    laminar_bc: str = "const_t",
) -> dict[str, Any]:
    """Compute internal circular-pipe Nusselt number via laminar/Gnielinski/Dittus-Boelter (M-19, M-20)."""
    if re_d <= 0.0 or pr <= 0.0:
        raise ValueError("re_d and pr must be > 0")
    if re_d < 2300.0:
        nu = 3.66 if laminar_bc == "const_t" else 4.36
        return {"nusselt": nu, "correlation": f"laminar_{laminar_bc}", "regime": "laminar"}
    if darcy_f is not None or re_d < 10000.0:
        f = float(darcy_f) if darcy_f is not None else (0.790 * math.log(re_d) - 1.64) ** (-2.0)
        nu = ((f / 8.0) * (re_d - 1000.0) * pr) / (1.0 + 12.7 * math.sqrt(f / 8.0) * (pr ** (2.0 / 3.0) - 1.0))
        return {"nusselt": nu, "darcy_f": f, "correlation": "gnielinski", "regime": "transitional_or_turbulent"}
    n_exp = 0.4 if heating else 0.3
    nu = 0.023 * (re_d ** 0.8) * (pr ** n_exp)
    return {"nusselt": nu, "correlation": "dittus_boelter", "regime": "turbulent"}


def check_biot_lumped_capacitance(h_w_m2k: float, l_char_m: float, k_solid_w_mk: float) -> dict[str, Any]:
    """Compute Biot number Bi = h*L_c/k_solid and check lumped-capacitance validity Bi < 0.1 (M-19)."""
    if min(h_w_m2k, l_char_m, k_solid_w_mk) <= 0.0:
        raise ValueError("h, l_char, and k_solid must be > 0")
    bi = h_w_m2k * l_char_m / k_solid_w_mk
    return {"biot": bi, "lumped_capacitance_valid": bi < 0.1}


def radiation_gray_two_surface(
    t1_k: float,
    t2_k: float,
    eps1: float,
    eps2: float,
    a1_m2: float,
    a2_m2: float,
    f12: float,
) -> dict[str, Any]:
    """Compute net gray-body thermal radiation exchange (W) & view-factor reciprocity F21 (M-21)."""
    sigma = 5.670374419e-8
    if min(t1_k, t2_k, a1_m2, a2_m2) <= 0.0 or not (0.0 < eps1 <= 1.0 and 0.0 < eps2 <= 1.0):
        raise ValueError("Temperatures (K), areas, and emissivities (0, 1] must be valid")
    if not (0.0 < f12 <= 1.0):
        raise ValueError("View factor f12 must be in (0, 1]")
    f21 = a1_m2 * f12 / a2_m2
    denom = (1.0 - eps1) / (eps1 * a1_m2) + 1.0 / (a1_m2 * f12) + (1.0 - eps2) / (eps2 * a2_m2)
    q12 = sigma * (t1_k ** 4 - t2_k ** 4) / denom
    return {
        "q12_watts": q12,
        "f21": f21,
        "reciprocity_ok": f21 <= 1.0 + 1e-9,
    }


# ---------------------------------------------------------------------------
# M-22..M-26: Refrigeration & HVAC Thermodynamics
# ---------------------------------------------------------------------------
def check_carnot_cop_and_convert(
    t_low_k: float,
    t_high_k: float,
    *,
    actual_cop: float | None = None,
    mode: str = "cooling",
) -> dict[str, Any]:
    """Verify 2nd-Law Carnot COP ceiling and convert COP / EER / kW-per-ton (M-22, M-23)."""
    if t_low_k <= 0.0 or t_high_k <= t_low_k:
        raise ValueError("Require absolute temperatures T_high > T_low > 0 (K or R)")
    cop_r_max = t_low_k / (t_high_k - t_low_k)
    cop_max = cop_r_max if mode.lower() == "cooling" else (cop_r_max + 1.0)
    out: dict[str, Any] = {"carnot_cop_max": cop_max, "mode": mode.lower()}
    if actual_cop is not None:
        if actual_cop <= 0.0:
            raise ValueError("actual_cop must be > 0")
        out.update(
            {
                "actual_cop": actual_cop,
                "eer": 3.4121416 * actual_cop,
                "kw_per_ton": 3.5168525 / actual_cop,
                "carnot_fraction": actual_cop / cop_max,
                "second_law_passed": actual_cop < cop_max,
            }
        )
    return out


def ahri_550_590_iplv(
    a_100: float,
    b_75: float,
    c_50: float,
    d_25: float,
    *,
    metric: str = "kw_per_ton",
) -> dict[str, Any]:
    """Compute AHRI 550/590 IPLV/NPLV (harmonic mean for kW/ton; arithmetic for COP/EER) (M-24)."""
    vals = (float(a_100), float(b_75), float(c_50), float(d_25))
    if any(v <= 0.0 for v in vals):
        raise ValueError("All 4 load-point efficiency values must be > 0")
    weights = (0.01, 0.42, 0.45, 0.12)
    m = metric.lower()
    if m in ("kw_per_ton", "kw/ton"):
        iplv = 1.0 / sum(w / v for w, v in zip(weights, vals))
        return {"iplv_kw_per_ton": iplv, "iplv_cop": 3.5168525 / iplv, "method": "harmonic"}
    if m in ("cop", "eer"):
        iplv = sum(w * v for w, v in zip(weights, vals))
        out = {f"iplv_{m}": iplv, "method": "arithmetic"}
        if m == "cop":
            out["iplv_kw_per_ton"] = 3.5168525 / iplv
        else:
            out["iplv_kw_per_ton"] = 12.0 / iplv
        return out
    raise ValueError("metric must be 'kw_per_ton', 'cop', or 'eer'")


def isentropic_compressor_power(
    p1_abs_pa: float,
    p2_abs_pa: float,
    vdot1_m3_s: float,
    t1_k: float,
    *,
    gamma_k: float = 1.4,
    eta_isentropic: float = 0.80,
) -> dict[str, Any]:
    """Compute ideal-gas isentropic & actual shaft compressor power and discharge temperature (M-26)."""
    if min(p1_abs_pa, p2_abs_pa, vdot1_m3_s, t1_k) <= 0.0 or gamma_k <= 1.0 or not (0.0 < eta_isentropic <= 1.0):
        raise ValueError("Invalid compressor thermodynamic parameters (use absolute pressures and K)")
    pr = p2_abs_pa / p1_abs_pa
    exp = (gamma_k - 1.0) / gamma_k
    w_s = (gamma_k / (gamma_k - 1.0)) * p1_abs_pa * vdot1_m3_s * ((pr ** exp) - 1.0)
    w_act = w_s / eta_isentropic
    w_iso = p1_abs_pa * vdot1_m3_s * math.log(pr)
    t2s = t1_k * (pr ** exp)
    t2_act = t1_k + (t2s - t1_k) / eta_isentropic
    return {
        "pressure_ratio": pr,
        "w_isentropic_w": w_s,
        "w_actual_w": w_act,
        "w_isothermal_w": w_iso,
        "t2_isentropic_k": t2s,
        "t2_actual_k": t2_act,
        "second_law_ok": (w_act >= w_s >= w_iso - 1e-9) if pr >= 1.0 else True,
    }


# ---------------------------------------------------------------------------
# M-27..M-30: CFD & FEA Numerical Verification (Roache GCI, y+, Mesh Quality, Pe)
# ---------------------------------------------------------------------------
def roache_gci_convergence(
    phi_fine: float,
    phi_med: float,
    phi_coarse: float,
    r21: float,
    r32: float,
    *,
    fs: float = 1.25,
) -> dict[str, Any]:
    """Compute Roache Grid Convergence Index (GCI), observed order p, and asymptotic range check (M-27)."""
    if r21 <= 1.0 or r32 <= 1.0:
        raise ValueError("Grid refinement ratios r21 and r32 must be > 1.0")
    d21 = phi_med - phi_fine
    d32 = phi_coarse - phi_med
    if abs(d21) < 1e-15 or abs(d32) < 1e-15:
        return {"converged_exact": True, "gci_12_pct": 0.0, "phi_ext_21": phi_fine}

    ratio_r = d21 / d32
    s = 1.0 if (d32 / d21) > 0.0 else -1.0
    if 0.0 < ratio_r < 1.0:
        conv_type = "monotonic"
    elif -1.0 < ratio_r < 0.0:
        conv_type = "oscillatory"
    else:
        conv_type = "divergent"

    # Fixed-point iteration for observed order p (handles non-uniform r21 != r32)
    p = abs(math.log(abs(d32 / d21))) / math.log(r21)
    if abs(r21 - r32) > 1e-9:
        for _ in range(100):
            arg = (r21 ** p - s) / max(abs(r32 ** p - s), 1e-15)
            q_p = math.log(max(arg, 1e-15))
            p_new = abs(math.log(abs(d32 / d21)) + q_p) / math.log(r21)
            if abs(p_new - p) < 1e-9:
                p = p_new
                break
            p = 0.5 * p + 0.5 * p_new

    eps_21 = abs((phi_med - phi_fine) / max(abs(phi_fine), 1e-15))
    eps_32 = abs((phi_coarse - phi_med) / max(abs(phi_med), 1e-15))
    gci_12 = fs * eps_21 / max(r21 ** p - 1.0, 1e-15)
    gci_23 = fs * eps_32 / max(r32 ** p - 1.0, 1e-15)
    phi_ext = (r21 ** p * phi_fine - phi_med) / max(r21 ** p - 1.0, 1e-15)
    asymp_ratio = gci_23 / max((r21 ** p) * gci_12, 1e-15)
    return {
        "observed_order_p": p,
        "convergence_type": conv_type,
        "gci_12_pct": gci_12 * 100.0,
        "gci_23_pct": gci_23 * 100.0,
        "phi_ext_21": phi_ext,
        "asymptotic_range_ratio": asymp_ratio,
        "in_asymptotic_range": 0.90 <= asymp_ratio <= 1.10,
        "refinement_ratio_ok": min(r21, r32) >= 1.3,
    }


def cfd_wall_yplus_first_cell(
    u_inf_m_s: float,
    rho_kg_m3: float,
    mu_pa_s: float,
    char_length_m: float,
    target_yplus: float,
    *,
    cell_peclet_dx_m: float | None = None,
    diffusivity_gamma: float | None = None,
) -> dict[str, Any]:
    """Compute wall y+ first-cell height (Delta y_1 = 2*y_1 for cell-centered FVM) & cell Peclet (M-28, M-30)."""
    if min(u_inf_m_s, rho_kg_m3, mu_pa_s, char_length_m, target_yplus) <= 0.0:
        raise ValueError("All CFD parameters must be > 0")
    nu = mu_pa_s / rho_kg_m3
    re_l = u_inf_m_s * char_length_m / nu
    cf = 0.058 * (re_l ** (-0.2))
    tau_w = 0.5 * cf * rho_kg_m3 * (u_inf_m_s ** 2)
    u_tau = math.sqrt(tau_w / rho_kg_m3)
    y1_center = target_yplus * nu / u_tau
    dy1_total = 2.0 * y1_center
    in_buffer_zone = 5.0 < target_yplus < 30.0
    out: dict[str, Any] = {
        "re_l": re_l,
        "cf_est": cf,
        "u_tau_m_s": u_tau,
        "y1_cell_center_m": y1_center,
        "delta_y1_total_height_m": dy1_total,
        "buffer_layer_warning": in_buffer_zone,
    }
    if cell_peclet_dx_m is not None and diffusivity_gamma is not None:
        pe_cell = abs(u_inf_m_s) * cell_peclet_dx_m / diffusivity_gamma
        out["cell_peclet"] = pe_cell
        out["central_diff_stable"] = pe_cell <= 2.0
    return out


# ---------------------------------------------------------------------------
# M-31..M-34: Pressure Vessel (ASME UG-27), SDOF Vibration & Acoustics
# ---------------------------------------------------------------------------
def asme_ug27_pressure_vessel(
    pressure_pa: float,
    inner_radius_m: float,
    allowable_stress_pa: float,
    joint_eff: float,
    *,
    geometry: str = "cylinder",
    corrosion_allowance_m: float = 0.0,
) -> dict[str, Any]:
    """Compute ASME BPVC Sec VIII Div 1 UG-27 minimum wall thickness & thin-wall stress check (M-31)."""
    if min(pressure_pa, inner_radius_m, allowable_stress_pa) <= 0.0 or not (0.0 < joint_eff <= 1.0):
        raise ValueError("Invalid vessel pressure/geometry/stress/joint_eff inputs")
    se = allowable_stress_pa * joint_eff
    g = geometry.lower()
    if g == "cylinder":
        if se - 0.6 * pressure_pa <= 0.0:
            raise ValueError("Pressure exceeds ASME UG-27 cylinder thin-wall limit")
        t_circ = (pressure_pa * inner_radius_m) / (se - 0.6 * pressure_pa)
        t_long = (pressure_pa * inner_radius_m) / (2.0 * se + 0.4 * pressure_pa)
        t_req = max(t_circ, t_long)
        valid_ug27 = (t_req <= 0.5 * inner_radius_m) and (pressure_pa <= 0.385 * se)
    elif g == "sphere":
        if 2.0 * se - 0.2 * pressure_pa <= 0.0:
            raise ValueError("Pressure exceeds ASME UG-27 sphere thin-wall limit")
        t_req = (pressure_pa * inner_radius_m) / (2.0 * se - 0.2 * pressure_pa)
        valid_ug27 = (t_req <= 0.356 * inner_radius_m) and (pressure_pa <= 0.665 * se)
    else:
        raise ValueError("geometry must be 'cylinder' or 'sphere'")
    return {
        "t_required_m": t_req,
        "t_nominal_with_ca_m": t_req + max(0.0, corrosion_allowance_m),
        "ug27_thin_wall_valid": valid_ug27,
        "hoop_stress_at_t_req_pa": pressure_pa * inner_radius_m / t_req if g == "cylinder" else pressure_pa * inner_radius_m / (2.0 * t_req),
    }


def sdof_vibration_transmissibility(
    forcing_freq_hz: float,
    *,
    stiffness_n_m: float | None = None,
    mass_kg: float | None = None,
    static_deflection_m: float | None = None,
    damping_ratio_zeta: float = 0.05,
) -> dict[str, Any]:
    """Compute SDOF natural frequency f_n, transmissibility TR, and vibration isolation efficiency (M-32)."""
    if static_deflection_m is not None:
        if static_deflection_m <= 0.0:
            raise ValueError("static_deflection_m must be > 0")
        fn = (1.0 / (2.0 * math.pi)) * math.sqrt(9.80665 / static_deflection_m)
    elif stiffness_n_m is not None and mass_kg is not None:
        if stiffness_n_m <= 0.0 or mass_kg <= 0.0:
            raise ValueError("stiffness_n_m and mass_kg must be > 0")
        fn = (1.0 / (2.0 * math.pi)) * math.sqrt(stiffness_n_m / mass_kg)
    else:
        raise ValueError("Provide either static_deflection_m or (stiffness_n_m, mass_kg)")
    r = forcing_freq_hz / fn
    z = max(0.0, float(damping_ratio_zeta))
    tr = math.sqrt((1.0 + (2.0 * z * r) ** 2) / (((1.0 - r * r) ** 2) + (2.0 * z * r) ** 2))
    in_isolation = r > math.sqrt(2.0)
    return {
        "natural_freq_hz": fn,
        "freq_ratio_r": r,
        "transmissibility": tr,
        "in_isolation_region": in_isolation,
        "isolation_efficiency_pct": (1.0 - tr) * 100.0 if in_isolation else 0.0,
    }


def acoustics_db_and_maekawa(
    levels_db: Sequence[float] = (),
    *,
    source_level_db: float | None = None,
    r1_m: float | None = None,
    r2_m: float | None = None,
    source_type: str = "point",
    barrier_path_diff_m: float | None = None,
    freq_hz: float | None = None,
    sound_speed_m_s: float = 343.0,
) -> dict[str, Any]:
    """Compute uncorrelated dB logarithmic addition, distance attenuation, and Maekawa barrier IL (M-33, M-34)."""
    out: dict[str, Any] = {}
    if levels_db:
        l_tot = 10.0 * math.log10(sum(10.0 ** (float(lv) / 10.0) for lv in levels_db))
        out["combined_db"] = l_tot
        out["bounds_ok"] = max(levels_db) - 1e-9 <= l_tot <= max(levels_db) + 10.0 * math.log10(len(levels_db)) + 1e-9
    if source_level_db is not None and r1_m is not None and r2_m is not None:
        if r1_m <= 0.0 or r2_m <= 0.0:
            raise ValueError("Distances r1_m and r2_m must be > 0")
        coeff = 20.0 if source_type.lower() == "point" else 10.0
        out["attenuated_db"] = source_level_db - coeff * math.log10(r2_m / r1_m)
    if barrier_path_diff_m is not None and freq_hz is not None:
        if freq_hz <= 0.0:
            raise ValueError("freq_hz must be > 0")
        lam = sound_speed_m_s / freq_hz
        fresnel_n = 2.0 * barrier_path_diff_m / lam
        il_db = 10.0 * math.log10(3.0 + 20.0 * max(0.0, fresnel_n))
        out["fresnel_number"] = fresnel_n
        out["maekawa_il_db"] = min(il_db, 24.0)
        out["maekawa_il_uncapped_db"] = il_db
    return out


VANGUARD_MECH_SOURCE: str = Path(__file__).read_text(encoding="utf-8")
