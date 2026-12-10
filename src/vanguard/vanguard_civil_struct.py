"""First-principles Civil (C-01..C-20) & Structural (S-01..S-11) solvers & physical invariants.

Covers Geotech (Boussinesq, 2:1 stress, Terzaghi Tv/U%, elastic settlement, Darcy/piping, infinite slope,
Rankine/Coulomb Ka/Kp), Hydraulics (specific energy/Froude, hydraulic jump, orifice, partial pipe,
Kirpich tc, Modified Puls routing), Earthwork/Curves (prismoidal, shrink-swell, horiz/vert curves),
and Structural (composite sections/transformed beam, standard beam cases, AISC H1/Cb/KL/r/P-Delta,
eccentric footing uplift, rigid diaphragm CR/torsion, ACI ld/rho_min, anchor interaction).
Pure Python stdlib (no copyrighted code tables).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping, Sequence


# ---------------------------------------------------------------------------
# C-01..C-06: Geotechnical Stress Distribution, Time-Rate Consolidation & Elastic Settlement
# ---------------------------------------------------------------------------
def boussinesq_and_2to1_stress(
    *,
    mode: str,
    depth_z: float,
    load_q: float,
    radius_r: float = 0.0,
    width_b: float = 0.0,
    length_l: float = 0.0,
    offset_x: float = 0.0,
) -> dict[str, Any]:
    """Compute vertical stress increment via Boussinesq (point/strip/rect_corner) or 2:1 method (C-01..C-04)."""
    if depth_z <= 0.0:
        raise ValueError("depth_z must be > 0")
    m = mode.lower()
    if m == "point":
        ds = (3.0 * load_q / (2.0 * math.pi * depth_z * depth_z)) * ((1.0 + (radius_r / depth_z) ** 2) ** (-2.5))
        return {"delta_sigma_z": ds, "mode": m}
    if m == "strip":
        a = offset_x + 0.5 * width_b
        b = offset_x - 0.5 * width_b
        term = (
            math.atan(a / depth_z)
            - math.atan(b / depth_z)
            + depth_z * a / (a * a + depth_z * depth_z)
            - depth_z * b / (b * b + depth_z * depth_z)
        )
        ds = (load_q / math.pi) * term
        return {"delta_sigma_z": ds, "mode": m, "bounds_ok": 0.0 <= ds <= load_q + 1e-9}
    if m == "rect_corner":
        mm = width_b / depth_z
        nn = length_l / depth_z
        s = math.sqrt(mm * mm + nn * nn + 1.0)
        t1 = (2.0 * mm * nn * s / (mm * mm + nn * nn + mm * mm * nn * nn + 1.0)) * (
            (mm * mm + nn * nn + 2.0) / (mm * mm + nn * nn + 1.0)
        )
        denom = mm * mm + nn * nn - mm * mm * nn * nn + 1.0
        ang = math.atan2(2.0 * mm * nn * s, denom)
        if ang < 0.0:
            ang += math.pi
        iw = (t1 + ang) / (4.0 * math.pi)
        return {"influence_iw": iw, "delta_sigma_z": load_q * iw, "mode": m, "bounds_ok": 0.0 <= iw <= 0.25 + 1e-9}
    if m == "2to1":
        if length_l > 0.0:
            ds = load_q * width_b * length_l / ((width_b + depth_z) * (length_l + depth_z))
        else:
            ds = load_q * width_b / (width_b + depth_z)
        return {"delta_sigma_z": ds, "mode": m}
    raise ValueError("mode must be 'point', 'strip', 'rect_corner', or '2to1'")


def terzaghi_time_rate_and_elastic_settlement(
    *,
    cv: float | None = None,
    time_t: float | None = None,
    layer_thickness_h: float | None = None,
    double_drained: bool = True,
    u_target_frac: float | None = None,
    q0: float | None = None,
    width_b: float | None = None,
    e_soil: float | None = None,
    nu_poisson: float = 0.30,
    i_s: float = 1.0,
) -> dict[str, Any]:
    """Compute Terzaghi time-rate consolidation Tv <-> U% and elastic immediate settlement S_i (C-05, C-06)."""
    out: dict[str, Any] = {}
    if layer_thickness_h is not None and cv is not None:
        h_dr = 0.5 * layer_thickness_h if double_drained else float(layer_thickness_h)
        out["h_dr"] = h_dr
        if time_t is not None:
            tv = cv * time_t / (h_dr * h_dr)
            if tv <= 0.2827:
                u = min(1.0, math.sqrt(4.0 * tv / math.pi))
            else:
                u = max(0.0, min(1.0, 1.0 - 10.0 ** ((1.781 - tv) / 0.933 - 2.0)))
            out.update({"t_v": tv, "u_frac": u, "u_pct": u * 100.0})
        if u_target_frac is not None:
            if not (0.0 < u_target_frac < 1.0):
                raise ValueError("u_target_frac must be in (0, 1)")
            tv_req = (math.pi / 4.0) * (u_target_frac ** 2) if u_target_frac <= 0.60 else (
                1.781 - 0.933 * math.log10(100.0 * (1.0 - u_target_frac))
            )
            out.update({"t_v_required": tv_req, "time_required": tv_req * h_dr * h_dr / cv})
    if q0 is not None and width_b is not None and e_soil is not None:
        out["elastic_settlement"] = q0 * width_b * ((1.0 - nu_poisson ** 2) / e_soil) * i_s
    return out


# ---------------------------------------------------------------------------
# C-07..C-10: Seepage, Piping, Infinite Slope & Rankine/Coulomb Earth Pressure
# ---------------------------------------------------------------------------
def seepage_darcy_and_piping(
    k_perm: float,
    delta_h: float,
    flow_len_l: float,
    area_a: float,
    *,
    porosity_n: float = 0.35,
    g_s: float = 2.65,
    void_ratio_e: float | None = None,
) -> dict[str, Any]:
    """Compute Darcy discharge Q=kiA, actual seepage velocity v_s=v/n, and piping FS = i_c/i (C-07, C-08)."""
    if min(k_perm, flow_len_l, area_a) <= 0.0 or not (0.0 < porosity_n < 1.0):
        raise ValueError("Invalid seepage parameters")
    i_grad = delta_h / flow_len_l
    v_darcy = k_perm * i_grad
    v_seep = v_darcy / porosity_n
    e = (porosity_n / (1.0 - porosity_n)) if void_ratio_e is None else float(void_ratio_e)
    i_crit = (g_s - 1.0) / (1.0 + e)
    fs_pipe = i_crit / abs(i_grad) if abs(i_grad) > 0.0 else math.inf
    return {
        "hydraulic_gradient_i": i_grad,
        "discharge_q": v_darcy * area_a,
        "darcy_velocity": v_darcy,
        "seepage_velocity": v_seep,
        "critical_gradient_ic": i_crit,
        "fs_piping": fs_pipe,
        "piping_safe_ge_3": fs_pipe >= 3.0,
    }


def infinite_slope_and_earth_pressure(
    phi_deg: float,
    *,
    slope_beta_deg: float = 0.0,
    cohesion_c: float = 0.0,
    gamma_soil: float = 19.0,
    depth_z: float = 2.0,
    seepage_hw: float = 0.0,
    gamma_w: float = 9.81,
    wall_angle_theta_deg: float = 90.0,
    wall_friction_delta_deg: float = 0.0,
) -> dict[str, Any]:
    """Compute infinite slope FS (with parallel seepage cos^2(beta)) and Rankine/Coulomb Ka, Kp (C-09, C-10)."""
    phi = math.radians(phi_deg)
    beta = math.radians(slope_beta_deg)
    theta = math.radians(wall_angle_theta_deg)
    delta = math.radians(wall_friction_delta_deg)
    out: dict[str, Any] = {}

    if slope_beta_deg > 0.0:
        driving = gamma_soil * depth_z * math.sin(beta) * math.cos(beta)
        resisting = cohesion_c + (gamma_soil * depth_z - gamma_w * seepage_hw) * (math.cos(beta) ** 2) * math.tan(phi)
        out["infinite_slope_fs"] = resisting / max(driving, 1e-12)

    if abs(slope_beta_deg) <= phi_deg:
        cb = math.cos(beta)
        rad = math.sqrt(max(0.0, cb * cb - math.cos(phi) ** 2))
        out["ka_rankine"] = cb * (cb - rad) / max(cb + rad, 1e-12)
        out["kp_rankine"] = cb * (cb + rad) / max(cb - rad, 1e-12)
        # Coulomb Ka / Kp
        num_a = math.sin(theta + phi) ** 2
        sq_a = math.sqrt(
            max(0.0, (math.sin(phi + delta) * math.sin(phi - beta)) / max(math.sin(theta - delta) * math.sin(theta + beta), 1e-12))
        )
        out["ka_coulomb"] = num_a / ((math.sin(theta) ** 2) * math.sin(theta - delta) * ((1.0 + sq_a) ** 2))
        sq_p = math.sqrt(
            max(0.0, (math.sin(phi + delta) * math.sin(phi + beta)) / max(math.sin(theta + delta) * math.sin(theta + beta), 1e-12))
        )
        den_p = (math.sin(theta) ** 2) * math.sin(theta + delta) * ((1.0 - sq_p) ** 2)
        out["kp_coulomb"] = (math.sin(theta - phi) ** 2) / max(den_p, 1e-12)
        out["coulomb_kp_high_delta_warning"] = wall_friction_delta_deg > 0.5 * phi_deg
    return out


# ---------------------------------------------------------------------------
# C-11..C-16: Open-Channel Hydraulics, Partial Pipe, Kirpich & Modified Puls
# ---------------------------------------------------------------------------
def open_channel_energy_and_jump(
    q_discharge: float,
    width_b: float,
    depth_y1: float,
    *,
    g: float = 9.80665,
) -> dict[str, Any]:
    """Compute rectangular open-channel E, Fr, critical depth y_c, and hydraulic jump y_2 & dE (C-11, C-12)."""
    if min(q_discharge, width_b, depth_y1, g) <= 0.0:
        raise ValueError("q_discharge, width_b, depth_y1, and g must be > 0")
    q_unit = q_discharge / width_b
    v1 = q_unit / depth_y1
    fr1 = v1 / math.sqrt(g * depth_y1)
    e1 = depth_y1 + (v1 ** 2) / (2.0 * g)
    yc = (q_unit ** 2 / g) ** (1.0 / 3.0)
    e_min = 1.5 * yc
    out: dict[str, Any] = {
        "v1": v1,
        "froude_1": fr1,
        "regime_1": "supercritical" if fr1 > 1.0 else ("critical" if abs(fr1 - 1.0) < 1e-6 else "subcritical"),
        "specific_energy_e1": e1,
        "critical_depth_yc": yc,
        "e_min": e_min,
    }
    if fr1 > 1.0:
        y2 = 0.5 * depth_y1 * (math.sqrt(1.0 + 8.0 * fr1 * fr1) - 1.0)
        v2 = q_unit / y2
        fr2 = v2 / math.sqrt(g * y2)
        de = ((y2 - depth_y1) ** 3) / (4.0 * depth_y1 * y2)
        m1 = 0.5 * depth_y1 * depth_y1 + (q_unit ** 2) / (g * depth_y1)
        m2 = 0.5 * y2 * y2 + (q_unit ** 2) / (g * y2)
        out.update(
            {
                "sequent_depth_y2": y2,
                "froude_2": fr2,
                "jump_energy_loss_de": de,
                "momentum_conservation_ok": abs(m1 - m2) / max(m1, 1e-12) <= 1e-6,
            }
        )
    return out


def orifice_partial_pipe_and_kirpich(
    *,
    orifice_cd: float | None = None,
    orifice_area: float | None = None,
    orifice_head: float | None = None,
    g: float = 9.80665,
    pipe_dia: float | None = None,
    flow_depth_y: float | None = None,
    kirpich_len: float | None = None,
    kirpich_slope_dec: float | None = None,
    kirpich_units: str = "SI",
) -> dict[str, Any]:
    """Compute orifice discharge, circular pipe partial-full geometry, and Kirpich t_c (C-13..C-15)."""
    out: dict[str, Any] = {}
    if orifice_cd is not None and orifice_area is not None and orifice_head is not None:
        out["orifice_q"] = orifice_cd * orifice_area * math.sqrt(2.0 * g * max(0.0, orifice_head))
    if pipe_dia is not None and flow_depth_y is not None:
        if not (0.0 < flow_depth_y <= pipe_dia):
            raise ValueError("Require 0 < flow_depth_y <= pipe_dia")
        theta = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - 2.0 * flow_depth_y / pipe_dia)))
        area = (pipe_dia ** 2 / 8.0) * (theta - math.sin(theta))
        perim = 0.5 * pipe_dia * theta
        top_w = pipe_dia * math.sin(0.5 * theta)
        out.update({"theta_rad": theta, "area": area, "wetted_perimeter": perim, "hydraulic_radius": area / perim, "top_width": top_w})
    if kirpich_len is not None and kirpich_slope_dec is not None:
        if kirpich_len <= 0.0 or kirpich_slope_dec <= 0.0:
            raise ValueError("kirpich_len and kirpich_slope_dec (decimal, not %) must be > 0")
        k = 0.0195 if kirpich_units.upper() == "SI" else 0.0078
        out["kirpich_tc_min"] = k * (kirpich_len ** 0.77) * (kirpich_slope_dec ** (-0.385))
    return out


def modified_puls_detention_route(
    inflows: Sequence[float],
    dt_s: float,
    storage_table: Sequence[float],
    outflow_table: Sequence[float],
    *,
    s_init: float = 0.0,
    o_init: float = 0.0,
) -> dict[str, Any]:
    """Route inflow hydrograph through detention basin via Modified Puls with mass balance check (C-16)."""
    if len(storage_table) != len(outflow_table) or len(storage_table) < 2:
        raise ValueError("storage_table and outflow_table must have equal length >= 2")
    si_curve = [2.0 * float(s) / dt_s + float(o) for s, o in zip(storage_table, outflow_table)]

    def _interp(val: float, xs: Sequence[float], ys: Sequence[float]) -> float:
        if val <= xs[0]:
            return float(ys[0])
        if val >= xs[-1]:
            return float(ys[-1])
        for i in range(len(xs) - 1):
            if xs[i] <= val <= xs[i + 1]:
                f = (val - xs[i]) / max(xs[i + 1] - xs[i], 1e-15)
                return float(ys[i]) + f * (float(ys[i + 1]) - float(ys[i]))
        return float(ys[-1])

    outs = [float(o_init)]
    stors = [float(s_init)]
    for k in range(len(inflows) - 1):
        rhs = float(inflows[k]) + float(inflows[k + 1]) + (2.0 * stors[-1] / dt_s - outs[-1])
        o_next = _interp(rhs, si_curve, outflow_table)
        s_next = 0.5 * dt_s * (rhs - o_next)
        outs.append(o_next)
        stors.append(s_next)

    vol_in = sum(0.5 * (inflows[k] + inflows[k + 1]) * dt_s for k in range(len(inflows) - 1))
    vol_out = sum(0.5 * (outs[k] + outs[k + 1]) * dt_s for k in range(len(outs) - 1))
    ds = stors[-1] - stors[0]
    rel_err = abs((vol_in - vol_out) - ds) / max(vol_in, 1e-12)
    return {
        "outflows": outs,
        "storages": stors,
        "peak_inflow": max(inflows),
        "peak_outflow": max(outs),
        "mass_balance_ok": rel_err <= 1e-4,
    }


# ---------------------------------------------------------------------------
# C-17..C-20: Earthwork Volumes, Shrink-Swell & Route Curves
# ---------------------------------------------------------------------------
def earthwork_volume_and_curves(
    *,
    a1: float | None = None,
    a2: float | None = None,
    a_mid: float | None = None,
    length_l: float | None = None,
    cut_bcy: float | None = None,
    fill_ccy: float | None = None,
    shrink_factor: float | None = None,
    curve_radius_r: float | None = None,
    delta_deg: float | None = None,
    vcurve_len: float | None = None,
    g1_dec: float | None = None,
    g2_dec: float | None = None,
    y_bvc: float = 0.0,
) -> dict[str, Any]:
    """Compute AEA/Prismoidal earthwork, shrink-swell borrow, and horizontal/vertical curve geometry (C-17..C-20)."""
    out: dict[str, Any] = {}
    if a1 is not None and a2 is not None and length_l is not None:
        out["v_avg_end_area"] = length_l * 0.5 * (a1 + a2)
        if a_mid is not None:
            out["v_prismoidal"] = (length_l / 6.0) * (a1 + 4.0 * a_mid + a2)
    if cut_bcy is not None and fill_ccy is not None and shrink_factor is not None:
        if shrink_factor <= 0.0:
            raise ValueError("shrink_factor must be > 0")
        out["net_borrow_bcy"] = (fill_ccy / shrink_factor) - cut_bcy
    if curve_radius_r is not None and delta_deg is not None:
        d_rad = math.radians(delta_deg)
        out.update(
            {
                "horiz_tangent_T": curve_radius_r * math.tan(0.5 * d_rad),
                "horiz_arc_L": curve_radius_r * d_rad,
                "horiz_long_chord_LC": 2.0 * curve_radius_r * math.sin(0.5 * d_rad),
                "horiz_middle_ordinate_M": curve_radius_r * (1.0 - math.cos(0.5 * d_rad)),
                "horiz_external_E": curve_radius_r * (1.0 / math.cos(0.5 * d_rad) - 1.0),
            }
        )
    if vcurve_len is not None and g1_dec is not None and g2_dec is not None:
        a_diff = g2_dec - g1_dec
        x_hl = (-g1_dec * vcurve_len / a_diff) if abs(a_diff) > 1e-12 else None
        on_curve = bool(x_hl is not None and 0.0 <= x_hl <= vcurve_len)
        y_hl = (y_bvc + g1_dec * x_hl + (a_diff / (2.0 * vcurve_len)) * (x_hl ** 2)) if on_curve else None
        out.update(
            {
                "vert_y_evc": y_bvc + 0.5 * (g1_dec + g2_dec) * vcurve_len,
                "vert_mid_offset_em": a_diff * vcurve_len / 8.0,
                "vert_x_high_low": x_hl,
                "vert_high_low_on_curve": on_curve,
                "vert_y_high_low": y_hl,
            }
        )
    return out


# ---------------------------------------------------------------------------
# S-01..S-02 & S-11: Composite Section Properties, Transformed Beam & Standard Beams
# ---------------------------------------------------------------------------
def composite_section_properties(
    parts: Sequence[Mapping[str, float]],
) -> dict[str, Any]:
    """Compute composite section centroid, parallel-axis I_x, S_top, S_bot, Z_x, and r_x (S-01, S-11).

    Each part dict has ``b`` (effective width; for transformed concrete pass ``b_eff / n``),
    ``h`` (height), and ``y_center`` (centroid coordinate from bottom datum).
    """
    if not parts:
        raise ValueError("parts must not be empty")
    total_a = 0.0
    sum_ay = 0.0
    y_min = math.inf
    y_max = -math.inf
    rects: list[tuple[float, float, float, float]] = []  # (b, y_bot, y_top, y_c)
    for p in parts:
        b = float(p["b"])
        h = float(p["h"])
        yc = float(p["y_center"])
        a = b * h
        total_a += a
        sum_ay += a * yc
        yb, yt = yc - 0.5 * h, yc + 0.5 * h
        y_min = min(y_min, yb)
        y_max = max(y_max, yt)
        rects.append((b, yb, yt, yc))
    y_bar = sum_ay / total_a
    ix = sum((b * ((yt - yb) ** 3) / 12.0) + b * (yt - yb) * ((yc - y_bar) ** 2) for b, yb, yt, yc in rects)
    c_top = max(y_max - y_bar, 1e-12)
    c_bot = max(y_bar - y_min, 1e-12)
    s_min = min(ix / c_top, ix / c_bot)
    rx = math.sqrt(ix / total_a)

    # Exact plastic neutral axis y_pna by bisection where area below == total_a / 2
    lo, hi = y_min, y_max
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        a_below = sum(b * max(0.0, min(yt, mid) - yb) for b, yb, yt, _ in rects)
        if a_below < 0.5 * total_a:
            lo = mid
        else:
            hi = mid
    y_pna = 0.5 * (lo + hi)
    zx = 0.0
    for b, yb, yt, _ in rects:
        if yt <= y_pna:
            zx += b * (yt - yb) * (y_pna - 0.5 * (yb + yt))
        elif yb >= y_pna:
            zx += b * (yt - yb) * (0.5 * (yb + yt) - y_pna)
        else:
            zx += b * (y_pna - yb) * 0.5 * (y_pna - yb) + b * (yt - y_pna) * 0.5 * (yt - y_pna)
    return {
        "area": total_a,
        "y_bar": y_bar,
        "i_x": ix,
        "s_top": ix / c_top,
        "s_bot": ix / c_bot,
        "y_pna": y_pna,
        "z_x": zx,
        "r_x": rx,
        "shape_factor_ge_1_ok": (zx / s_min) >= 1.0 - 1e-9,
    }


def standard_beam_cases(
    case: str,
    length: float,
    load_val: float,
    e_mod: float,
    i_inertia: float,
) -> dict[str, Any]:
    """Compute exact max moment & deflection for standard beam cases in consistent units (S-02).

    ``case`` in ``{"cantilever_point", "cantilever_uniform", "fixed_fixed_point",
    "fixed_fixed_uniform", "propped_point", "propped_uniform", "simple_point", "simple_uniform"}``.
    """
    if min(length, e_mod, i_inertia) <= 0.0:
        raise ValueError("length, e_mod, and i_inertia must be > 0")
    ei = e_mod * i_inertia
    c = case.lower()
    if c == "cantilever_point":
        return {"m_max": load_val * length, "deflection_max": load_val * (length ** 3) / (3.0 * ei)}
    if c == "cantilever_uniform":
        return {"m_max": 0.5 * load_val * (length ** 2), "deflection_max": load_val * (length ** 4) / (8.0 * ei)}
    if c == "fixed_fixed_point":
        return {"m_max": load_val * length / 8.0, "deflection_max": load_val * (length ** 3) / (192.0 * ei)}
    if c == "fixed_fixed_uniform":
        return {"m_end": load_val * (length ** 2) / 12.0, "m_mid": load_val * (length ** 2) / 24.0, "deflection_max": load_val * (length ** 4) / (384.0 * ei)}
    if c == "propped_point":
        return {"m_fixed": 3.0 * load_val * length / 16.0, "m_mid": 5.0 * load_val * length / 32.0, "deflection_max": math.sqrt(5.0) * load_val * (length ** 3) / (240.0 * ei)}
    if c == "propped_uniform":
        return {"m_fixed": load_val * (length ** 2) / 8.0, "m_pos_max": 9.0 * load_val * (length ** 2) / 128.0, "deflection_max": load_val * (length ** 4) / (185.0 * ei)}
    if c == "simple_point":
        return {"m_max": load_val * length / 4.0, "deflection_max": load_val * (length ** 3) / (48.0 * ei)}
    if c == "simple_uniform":
        return {"m_max": load_val * (length ** 2) / 8.0, "deflection_max": 5.0 * load_val * (length ** 4) / (384.0 * ei)}
    raise ValueError(f"Unknown beam case: {case!r}")


# ---------------------------------------------------------------------------
# S-03..S-06: AISC 360 Interaction (H1), LTB Cb, Slenderness, P-Delta (B1/B2)
# ---------------------------------------------------------------------------
def aisc_h1_cb_pdelta(
    *,
    pr: float | None = None,
    pc: float | None = None,
    mrx: float = 0.0,
    mcx: float = 1.0,
    mry: float = 0.0,
    mcy: float = 1.0,
    cb_moments: tuple[float, float, float, float] | None = None,
    k_eff: float | None = None,
    length_l: float | None = None,
    radius_r: float | None = None,
    e_mod: float | None = None,
    p_e1: float | None = None,
    c_m: float = 1.0,
    alpha_method: float = 1.0,
) -> dict[str, Any]:
    """Compute AISC 360 H1-1a/b interaction, LTB C_b, Euler F_e, and P-delta B1 (S-03..S-06)."""
    out: dict[str, Any] = {}
    if pr is not None and pc is not None:
        if pc <= 0.0 or mcx <= 0.0 or mcy <= 0.0:
            raise ValueError("Capacities pc, mcx, mcy must be > 0")
        ratio_p = abs(pr) / pc
        m_term = abs(mrx) / mcx + abs(mry) / mcy
        if ratio_p >= 0.2:
            dcr = ratio_p + (8.0 / 9.0) * m_term
            eq = "H1-1a"
        else:
            dcr = 0.5 * ratio_p + m_term
            eq = "H1-1b"
        out.update({"h1_eq": eq, "dcr": dcr, "h1_passed": dcr <= 1.0 + 1e-9})
    if cb_moments is not None:
        mmax, ma, mb, mc = (abs(float(x)) for x in cb_moments)
        cb = (12.5 * mmax) / max(2.5 * mmax + 3.0 * ma + 4.0 * mb + 3.0 * mc, 1e-12)
        out["c_b"] = max(1.0, cb)
    if k_eff is not None and length_l is not None and radius_r is not None:
        kl_r = k_eff * length_l / radius_r
        out["kl_over_r"] = kl_r
        out["compression_slenderness_ok"] = kl_r <= 200.0
        if e_mod is not None:
            out["euler_fe"] = (math.pi ** 2) * e_mod / (kl_r ** 2)
    if pr is not None and p_e1 is not None:
        denom = 1.0 - alpha_method * abs(pr) / p_e1
        if denom <= 0.0:
            out.update({"b1": math.inf, "pdelta_stable": False})
        else:
            out.update({"b1": max(1.0, c_m / denom), "pdelta_stable": True})
    return out


# ---------------------------------------------------------------------------
# S-07..S-10: Eccentric Footing, Rigid Diaphragm CR/Torsion, ACI ld & Anchor
# ---------------------------------------------------------------------------
def eccentric_footing_bearing(
    p_load: float,
    width_b: float,
    length_l: float,
    *,
    m_about_y: float = 0.0,
    m_about_x: float = 0.0,
) -> dict[str, Any]:
    """Compute eccentric footing bearing pressure including e > B/6 uplift redistribution (S-07)."""
    if min(p_load, width_b, length_l) <= 0.0:
        raise ValueError("p_load, width_b, and length_l must be > 0")
    ex = abs(m_about_y) / p_load
    ey = abs(m_about_x) / p_load
    kern_val = 6.0 * ex / width_b + 6.0 * ey / length_l
    if kern_val <= 1.0 + 1e-9:
        q_avg = p_load / (width_b * length_l)
        return {
            "in_kern": True,
            "ex": ex,
            "ey": ey,
            "q_max": q_avg * (1.0 + kern_val),
            "q_min": q_avg * (1.0 - kern_val),
            "overturning_stable": True,
        }
    if ey <= 1e-9 and ex < 0.5 * width_b:
        b_eff = 3.0 * (0.5 * width_b - ex)
        q_max = 2.0 * p_load / (length_l * b_eff)
        return {
            "in_kern": False,
            "uplift_redistribution": "uniaxial_x",
            "ex": ex,
            "b_eff": b_eff,
            "q_max": q_max,
            "q_min": 0.0,
            "overturning_stable": True,
        }
    if ex <= 1e-9 and ey < 0.5 * length_l:
        l_eff = 3.0 * (0.5 * length_l - ey)
        q_max = 2.0 * p_load / (width_b * l_eff)
        return {
            "in_kern": False,
            "uplift_redistribution": "uniaxial_y",
            "ey": ey,
            "l_eff": l_eff,
            "q_max": q_max,
            "q_min": 0.0,
            "overturning_stable": True,
        }
    return {
        "in_kern": False,
        "ex": ex,
        "ey": ey,
        "overturning_stable": (ex < 0.5 * width_b) and (ey < 0.5 * length_l),
        "note": "Biaxial uplift outside kern requires iterative neutral-axis compression zone solver.",
    }


def rigid_diaphragm_cr_torsion(
    walls_x: Sequence[Mapping[str, Any]],
    walls_y: Sequence[Mapping[str, Any]],
    *,
    v_y: float = 0.0,
    x_cm: float = 0.0,
    plan_lx: float = 0.0,
    include_accidental_5pct: bool = True,
) -> dict[str, Any]:
    """Compute rigid diaphragm Center of Rigidity (CR) and ASCE 7 torsional shear distribution (S-08).

    Note: ``X_CR = sum(k_yi * x_i) / sum(k_yi)`` (Y-resisting walls control X_CR).
    Favorable torsional shear is never subtracted from direct shear.
    """
    sum_ky = sum(float(w["k"]) for w in walls_y)
    sum_kx = sum(float(w["k"]) for w in walls_x)
    if sum_ky <= 0.0:
        raise ValueError("walls_y must have positive total stiffness")
    x_cr = sum(float(w["k"]) * float(w["x"]) for w in walls_y) / sum_ky
    y_cr = (sum(float(w["k"]) * float(w["y"]) for w in walls_x) / sum_kx) if sum_kx > 0.0 else 0.0
    j_r = sum(float(w["k"]) * ((float(w["x"]) - x_cr) ** 2) for w in walls_y) + sum(
        float(w["k"]) * ((float(w["y"]) - y_cr) ** 2) for w in walls_x
    )
    e_x = x_cm - x_cr
    e_acc = 0.05 * plan_lx if include_accidental_5pct else 0.0
    t_cases = [v_y * (e_x + e_acc), v_y * (e_x - e_acc)] if include_accidental_5pct else [v_y * e_x]

    wall_results: list[dict[str, Any]] = []
    for w in walls_y:
        ki = float(w["k"])
        xi = float(w["x"])
        v_dir = v_y * (ki / sum_ky)
        v_t_vals = [t * ki * (xi - x_cr) / max(j_r, 1e-12) for t in t_cases]
        # Governing design shear: add unfavorable torsion, never subtract favorable torsion
        v_design = max(
            abs(v_dir) + max(0.0, (vt if v_dir >= 0 else -vt))
            for vt in v_t_vals
        )
        wall_results.append({"id": w.get("id", ""), "v_direct": v_dir, "v_torsion_cases": v_t_vals, "v_design": v_design})
    return {
        "x_cr": x_cr,
        "y_cr": y_cr,
        "j_r": j_r,
        "eccentricity_x": e_x,
        "walls_y_shears": wall_results,
    }


def aci_development_length_and_anchor(
    *,
    fc_val: float | None = None,
    fy_val: float | None = None,
    bar_dia: float | None = None,
    units: str = "US",
    psi_t: float = 1.0,
    psi_e: float = 1.0,
    psi_s: float = 1.0,
    psi_g: float = 1.0,
    lam: float = 1.0,
    cb_plus_ktr_over_db: float = 2.5,
    n_ua: float | None = None,
    phi_nn: float | None = None,
    v_ua: float | None = None,
    phi_vn: float | None = None,
    zeta: float = 5.0 / 3.0,
) -> dict[str, Any]:
    """Compute ACI 318 tension development length l_d, rho_min, and anchor tension-shear interaction (S-09, S-10)."""
    out: dict[str, Any] = {}
    if fc_val is not None and fy_val is not None and bar_dia is not None:
        confinement = min(2.5, max(0.5, float(cb_plus_ktr_over_db)))
        psi_te = min(1.7, psi_t * psi_e)
        if units.upper() == "US":
            sqrt_fc = min(100.0, math.sqrt(fc_val))
            ld = max(12.0, (3.0 / 40.0) * (fy_val / (lam * sqrt_fc)) * (psi_te * psi_s * psi_g / confinement) * bar_dia)
            rho_min = max(3.0 * math.sqrt(fc_val) / fy_val, 200.0 / fy_val)
            out.update({"ld_in": ld, "rho_min": rho_min})
        else:
            sqrt_fc = min(8.3, math.sqrt(fc_val))
            ld = max(300.0, (1.0 / 1.1) * (fy_val / (lam * sqrt_fc)) * (psi_te * psi_s * psi_g / confinement) * bar_dia)
            rho_min = max(0.25 * math.sqrt(fc_val) / fy_val, 1.4 / fy_val)
            out.update({"ld_mm": ld, "rho_min": rho_min})
    if None not in (n_ua, phi_nn, v_ua, phi_vn):
        rn = abs(float(n_ua)) / float(phi_nn)  # type: ignore[arg-type]
        rv = abs(float(v_ua)) / float(phi_vn)  # type: ignore[arg-type]
        ellip = (rn ** zeta) + (rv ** zeta)
        trilin_ok = (rn <= 1.0 and rv <= 1.0) if (rn <= 0.2 or rv <= 0.2) else ((rn + rv) <= 1.2 + 1e-9)
        out.update({"anchor_elliptical_ratio": ellip, "anchor_elliptical_passed": ellip <= 1.0 + 1e-9, "anchor_trilinear_passed": trilin_ok})
    return out


def foundation_downdrag_uplift_and_distortion(
    *,
    dead_load_total: float | None = None,
    submerged_volume: float | None = None,
    gamma_water: float = 62.4,
    uplift_fs_min: float = 1.5,
    pile_axial_demand: float | None = None,
    downdrag_force: float = 0.0,
    positive_shaft_resistance: float | None = None,
    tip_resistance: float | None = None,
    resistance_factor: float = 1.0,
    delta_settlement: float | None = None,
    span_length: float | None = None,
    max_angular_distortion: float = 1.0 / 300.0,
) -> dict[str, Any]:
    """Check foundation hydrostatic buoyancy FS, deep-pile negative skin friction (downdrag), and differential angular distortion (C-21)."""
    out: dict[str, Any] = {}
    if dead_load_total is not None and submerged_volume is not None:
        uplift_force = max(0.0, float(submerged_volume)) * float(gamma_water)
        fs_uplift = float("inf") if uplift_force <= 1e-12 else float(dead_load_total) / uplift_force
        out.update(
            {
                "uplift_force": uplift_force,
                "uplift_fs": fs_uplift,
                "uplift_passed": fs_uplift >= float(uplift_fs_min) - 1e-9,
                "uplift_margin": fs_uplift - float(uplift_fs_min),
            }
        )
    if pile_axial_demand is not None and positive_shaft_resistance is not None and tip_resistance is not None:
        # Downdrag (negative skin friction) acts as downward demand; only positive resistance below neutral plane counts
        total_demand = float(pile_axial_demand) + max(0.0, float(downdrag_force))
        factored_cap = float(resistance_factor) * (max(0.0, float(positive_shaft_resistance)) + max(0.0, float(tip_resistance)))
        dcr = float("inf") if factored_cap <= 1e-12 else total_demand / factored_cap
        out.update(
            {
                "pile_total_demand_with_downdrag": total_demand,
                "pile_factored_capacity": factored_cap,
                "pile_dcr": dcr,
                "pile_passed": dcr <= 1.0 + 1e-9,
                "pile_margin": factored_cap - total_demand,
            }
        )
    if delta_settlement is not None and span_length is not None and float(span_length) > 0.0:
        ang = abs(float(delta_settlement)) / float(span_length)
        out.update(
            {
                "angular_distortion": ang,
                "angular_distortion_limit": float(max_angular_distortion),
                "angular_distortion_passed": ang <= float(max_angular_distortion) + 1e-12,
                "angular_distortion_margin": float(max_angular_distortion) - ang,
            }
        )
    return out


def roof_deck_ponding_and_uplift_check(
    *,
    primary_span_ft: float | None = None,
    secondary_span_ft: float | None = None,
    secondary_spacing_ft: float | None = None,
    i_primary_in4: float | None = None,
    i_secondary_in4: float | None = None,
    e_ksi: float = 29000.0,
    m_demand: float | None = None,
    m_capacity: float | None = None,
    p_reaction: float | None = None,
    p_web_crippling_cap: float | None = None,
    uplift_demand_psf: float | None = None,
    fastener_pullout_lb: float | None = None,
    fastener_pullover_lb: float | None = None,
    fastener_trib_area_ft2: float | None = None,
    delivered_thickness_in: float | None = None,
    design_thickness_in: float | None = None,
) -> dict[str, Any]:
    """Check AISC Appendix 2 roof ponding stability (Cp + 0.9*Cs <= 0.25), AISI combined bending + web crippling, uplift fasteners, and SDI 95% min thickness (S-12)."""
    out: dict[str, Any] = {}
    if None not in (primary_span_ft, secondary_span_ft, secondary_spacing_ft, i_primary_in4, i_secondary_in4):
        lp = float(primary_span_ft)  # type: ignore[arg-type]
        ls = float(secondary_span_ft)  # type: ignore[arg-type]
        s = float(secondary_spacing_ft)  # type: ignore[arg-type]
        ip = float(i_primary_in4)  # type: ignore[arg-type]
        isec = float(i_secondary_in4)  # type: ignore[arg-type]
        # AISC Appendix 2 (US customary with E=29,000 ksi -> 32 * Ls * Lp^4 / (1e7 * Ip), 32 * S * Ls^4 / (1e7 * Is))
        scale = 29000.0 / float(e_ksi)
        cp = (32.0 * ls * (lp ** 4) / (1e7 * ip)) * scale
        cs = (32.0 * s * (ls ** 4) / (1e7 * isec)) * scale
        idx = cp + 0.9 * cs
        out.update(
            {
                "ponding_cp": cp,
                "ponding_cs": cs,
                "ponding_index": idx,
                "ponding_passed": idx <= 0.25 + 1e-9,
                "ponding_margin": 0.25 - idx,
            }
        )
    if None not in (m_demand, m_capacity, p_reaction, p_web_crippling_cap):
        # AISI S100 combined bending + web crippling linear interaction (1.07*(P/Pn) + (M/Mn) <= 1.42 for single web / conservative check)
        rm = abs(float(m_demand)) / float(m_capacity)  # type: ignore[arg-type]
        rp = abs(float(p_reaction)) / float(p_web_crippling_cap)  # type: ignore[arg-type]
        comb = 1.07 * rp + rm
        out.update(
            {
                "bending_dcr": rm,
                "web_crippling_dcr": rp,
                "combined_bw_index": comb,
                "combined_bw_passed": (rm <= 1.0 + 1e-9) and (rp <= 1.0 + 1e-9) and (comb <= 1.42 + 1e-9),
            }
        )
    if None not in (uplift_demand_psf, fastener_pullout_lb, fastener_pullover_lb, fastener_trib_area_ft2):
        gov_fast = min(float(fastener_pullout_lb), float(fastener_pullover_lb))  # type: ignore[arg-type]
        cap_psf = gov_fast / float(fastener_trib_area_ft2)  # type: ignore[arg-type]
        u_dcr = float(uplift_demand_psf) / cap_psf if cap_psf > 1e-12 else float("inf")  # type: ignore[arg-type]
        out.update(
            {
                "uplift_capacity_psf": cap_psf,
                "uplift_dcr": u_dcr,
                "uplift_passed": u_dcr <= 1.0 + 1e-9,
                "uplift_margin_psf": cap_psf - float(uplift_demand_psf),  # type: ignore[arg-type]
            }
        )
    if delivered_thickness_in is not None and design_thickness_in is not None and float(design_thickness_in) > 0.0:
        ratio_t = float(delivered_thickness_in) / float(design_thickness_in)
        out.update({"thickness_ratio": ratio_t, "sdi_95pct_thickness_passed": ratio_t >= 0.95 - 1e-9})
    return out


VANGUARD_CIVIL_STRUCT_SOURCE: str = Path(__file__).read_text(encoding="utf-8")
