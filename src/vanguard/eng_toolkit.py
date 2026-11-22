# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Self-contained US physical-engineering toolkit for PLE-Vanguard.

Designed to be deployed standalone to ``/tmp/_vanguard/eng_toolkit.py`` inside
isolated task containers while also being importable on the host harness as
``vanguard.eng_toolkit``.

Design guarantees:
- Zero external hard dependencies (100% Python stdlib at import time).
- Gracefully leverages ``numpy``, ``scipy``, ``openpyxl``, ``ezdxf``, and
  ``ifcopenshell`` when available inside a task container, with pure-Python
  fallbacks whenever optional packages are absent.
- Explicit unit suffixes on parameters and outputs to prevent US Customary / SI
  dimensional conversion traps.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
from pathlib import Path
import posixpath
import shutil
import subprocess
from typing import Any, Sequence
import warnings
import xml.etree.ElementTree as ET
import zipfile

# ============================================================================
# 1. Unit Conversion Constants & Dimensional Assertions
# ============================================================================

IN_PER_FT: float = 12.0
IN2_PER_FT2: float = 144.0
IN3_PER_FT3: float = 1728.0
IN4_PER_FT4: float = 20736.0
LBF_PER_KIP: float = 1000.0
PSI_TO_PSF: float = 144.0
PSF_TO_PSI: float = 1.0 / 144.0
KSI_TO_PSI: float = 1000.0
PSI_TO_KSI: float = 1.0 / 1000.0
FT_H2O_TO_PSI: float = 0.4335
PSI_TO_FT_H2O: float = 1.0 / FT_H2O_TO_PSI
KW_TO_BTUH: float = 3412.142
BTUH_TO_KW: float = 1.0 / KW_TO_BTUH
TON_REFRIG_TO_BTUH: float = 12000.0
BTUH_TO_TON_REFRIG: float = 1.0 / TON_REFRIG_TO_BTUH
US_GAL_TO_IN3: float = 231.0
US_GAL_TO_FT3: float = US_GAL_TO_IN3 / IN3_PER_FT3


def _ensure_finite(name: str, value: float) -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return val


def C_TO_F(temp_c: float | Any) -> float | Any:
    """Convert temperature from degrees Celsius to degrees Fahrenheit."""
    if hasattr(temp_c, "__array__"):
        return (temp_c * 9.0 / 5.0) + 32.0
    val = _ensure_finite("temp_c", temp_c)
    return (val * 9.0 / 5.0) + 32.0


def F_TO_C(temp_f: float | Any) -> float | Any:
    """Convert temperature from degrees Fahrenheit to degrees Celsius."""
    if hasattr(temp_f, "__array__"):
        return (temp_f - 32.0) * 5.0 / 9.0
    val = _ensure_finite("temp_f", temp_f)
    return (val - 32.0) * 5.0 / 9.0


c_to_f = C_TO_F
f_to_c = F_TO_C


def assert_positive_finite(name: str, value: float, allow_zero: bool = False) -> float:
    """Validate that a physical quantity is finite and > 0 (or >= 0 if allow_zero)."""
    val = _ensure_finite(name, value)
    if allow_zero:
        if val < 0.0:
            raise ValueError(f"{name} must be >= 0, got {val}")
    else:
        if val <= 0.0:
            raise ValueError(f"{name} must be > 0, got {val}")
    return val


def beam_deflection_simply_supported_in(
    w_plf: float,
    span_ft: float,
    E_psi: float,
    I_in4: float,
) -> float:
    """Compute midspan deflection (inches) of a uniformly loaded simple-span beam.

    Automatically converts uniform load ``w_plf`` (lbf/ft) via ``w_plf / 12.0``
    to ``lbf/in`` and ``span_ft`` (ft) via ``span_ft * 12.0`` to ``in``:
        delta_in = 5 * w_pli * L_in^4 / (384 * E_psi * I_in4)
    """
    w_val = _ensure_finite("w_plf", w_plf)
    span_val = assert_positive_finite("span_ft", span_ft, allow_zero=True)
    e_val = assert_positive_finite("E_psi", E_psi, allow_zero=False)
    i_val = assert_positive_finite("I_in4", I_in4, allow_zero=False)

    w_lbf_per_in = w_val / IN_PER_FT
    span_in = span_val * IN_PER_FT
    return (5.0 * w_lbf_per_in * (span_in**4)) / (384.0 * e_val * i_val)


def check_span_deflection_limit(
    deflection_in: float,
    span_ft: float,
    limit_denominator: float = 360.0,
) -> dict[str, Any]:
    """Compare beam/deck deflection in inches against an L / N serviceability limit."""
    defl = abs(_ensure_finite("deflection_in", deflection_in))
    span_in = assert_positive_finite("span_ft", span_ft, allow_zero=False) * IN_PER_FT
    denom = assert_positive_finite("limit_denominator", limit_denominator, allow_zero=False)
    allowable_in = span_in / denom
    actual_ratio = (span_in / defl) if defl > 0.0 else math.inf
    return {
        "deflection_in": defl,
        "allowable_in": allowable_in,
        "utilization": defl / allowable_in if allowable_in > 0.0 else math.inf,
        "actual_l_over": actual_ratio,
        "passes": defl <= allowable_in,
    }


# ============================================================================
# 2. NIST Handbook 135 (FEMP) Life-Cycle Costing
# ============================================================================


def spv_factor(discount_rate: float, year: float) -> float:
    """Single Present Value (SPV) factor: 1 / (1 + d)^t."""
    d = _ensure_finite("discount_rate", discount_rate)
    t = assert_positive_finite("year", year, allow_zero=True)
    if d <= -1.0:
        raise ValueError(f"discount_rate must be > -1.0, got {d}")
    if t == 0.0:
        return 1.0
    return (1.0 + d) ** (-t)


def upv_factor(discount_rate: float, years: int) -> float:
    """Uniform Present Value (UPV) factor for constant real annual cashflows over N years."""
    d = _ensure_finite("discount_rate", discount_rate)
    if d <= -1.0:
        raise ValueError(f"discount_rate must be > -1.0, got {d}")
    if not isinstance(years, int) or isinstance(years, bool) or years < 0:
        raise ValueError(f"years must be a non-negative int, got {years!r}")
    if years == 0:
        return 0.0
    if abs(d) < 1e-12:
        return float(years) - 0.5 * d * float(years) * float(years + 1)
    return (1.0 - (1.0 + d) ** (-years)) / d


def upv_star_factor(discount_rate: float, escalation_rate: float, years: int) -> float:
    """Modified Uniform Present Value (UPV*) factor per NIST Handbook 135.

    Computes sum_{t=1..N} ((1 + e) / (1 + d))^t in closed form with safe
    series handling when |discount_rate - escalation_rate| < 1e-12.
    """
    d = _ensure_finite("discount_rate", discount_rate)
    e = _ensure_finite("escalation_rate", escalation_rate)
    if d <= -1.0:
        raise ValueError(f"discount_rate must be > -1.0, got {d}")
    if e <= -1.0:
        raise ValueError(f"escalation_rate must be > -1.0, got {e}")
    if not isinstance(years, int) or isinstance(years, bool) or years < 0:
        raise ValueError(f"years must be a non-negative int, got {years!r}")
    if years == 0:
        return 0.0

    if abs(d - e) < 1e-12:
        delta = (e - d) / (1.0 + d)
        return float(years) + 0.5 * delta * float(years) * float(years + 1)

    q = (1.0 + e) / (1.0 + d)
    return ((1.0 + e) / (d - e)) * (1.0 - (q**years))


def compute_nist135_lcc(
    initial_cost: float,
    discount_rate: float,
    years: int = 25,
    *,
    annual_energy_cost: float = 0.0,
    annual_water_cost: float = 0.0,
    annual_omr_cost: float = 0.0,
    energy_escalation_rate: float = 0.0,
    water_escalation_rate: float = 0.0,
    omr_escalation_rate: float = 0.0,
    energy_upv_star_override: float | None = None,
    water_upv_star_override: float | None = None,
    replacements: Sequence[tuple[float, float] | dict[str, float]] | None = None,
    residual_value: float = 0.0,
    residual_escalation_rate: float = 0.0,
    cap_years_at_25: bool = False,
) -> dict[str, Any]:
    """Compute NIST Handbook 135 / FEMP Present-Value Life-Cycle Cost (LCC).

    Formula:
        total_lcc = initial + energy_pv + water_pv + omr_pv + replacement_pv - residual_pv

    Here a positive ``residual_value`` represents remaining/salvage value at the
    end of the study period (credited back via ``- residual_pv``); a negative
    ``residual_value`` represents net disposal/decommissioning cost.

    Per FEMP rules, the maximum service study period is 25 years. When
    ``years > 25``, ``femp_25yr_exceeded`` is set to ``True``, a warning is
    recorded in ``warnings`` (and emitted via ``warnings.warn``), and if
    ``cap_years_at_25=True`` the study horizon is capped to 25 years.
    """
    init_val = _ensure_finite("initial_cost", initial_cost)
    d = _ensure_finite("discount_rate", discount_rate)
    if d <= -1.0:
        raise ValueError(f"discount_rate must be > -1.0, got {d}")
    if not isinstance(years, int) or isinstance(years, bool) or years < 0:
        raise ValueError(f"years must be a non-negative int, got {years!r}")

    e_ann = _ensure_finite("annual_energy_cost", annual_energy_cost)
    w_ann = _ensure_finite("annual_water_cost", annual_water_cost)
    omr_ann = _ensure_finite("annual_omr_cost", annual_omr_cost)
    res_val = _ensure_finite("residual_value", residual_value)
    res_esc = _ensure_finite("residual_escalation_rate", residual_escalation_rate)
    if res_esc <= -1.0:
        raise ValueError(f"residual_escalation_rate must be > -1.0, got {res_esc}")

    warn_list: list[str] = []
    femp_exceeded = years > 25
    effective_years = years
    if femp_exceeded:
        msg = (
            f"Study period years={years} exceeds NIST Handbook 135 / FEMP 25-year "
            "maximum service period rule."
        )
        if cap_years_at_25:
            effective_years = 25
            msg += " Capped effective_years to 25."
        warn_list.append(msg)
        warnings.warn(msg, UserWarning, stacklevel=2)

    e_factor = (
        _ensure_finite("energy_upv_star_override", energy_upv_star_override)
        if energy_upv_star_override is not None
        else upv_star_factor(d, energy_escalation_rate, effective_years)
    )
    w_factor = (
        _ensure_finite("water_upv_star_override", water_upv_star_override)
        if water_upv_star_override is not None
        else upv_star_factor(d, water_escalation_rate, effective_years)
    )
    omr_factor = upv_star_factor(d, omr_escalation_rate, effective_years)

    energy_pv = e_ann * e_factor
    water_pv = w_ann * w_factor
    omr_pv = omr_ann * omr_factor

    replacement_pv = 0.0
    if replacements:
        for item in replacements:
            if isinstance(item, dict):
                rep_yr = _ensure_finite("replacement.year", item["year"])
                rep_cost = _ensure_finite("replacement.cost", item["cost"])
                rep_esc = _ensure_finite(
                    "replacement.escalation_rate", item.get("escalation_rate", 0.0)
                )
            else:
                if len(item) != 2:
                    raise ValueError(f"Replacement tuple must be (year, cost), got {item!r}")
                rep_yr = _ensure_finite("replacement.year", item[0])
                rep_cost = _ensure_finite("replacement.cost", item[1])
                rep_esc = 0.0
            if rep_yr < 0.0:
                raise ValueError(f"Replacement year must be >= 0, got {rep_yr}")
            if rep_esc <= -1.0:
                raise ValueError(f"Replacement escalation_rate must be > -1.0, got {rep_esc}")
            if rep_yr > float(effective_years):
                warn_list.append(
                    f"Skipped replacement at year {rep_yr} beyond study horizon ({effective_years} yr)."
                )
                continue
            replacement_pv += rep_cost * (((1.0 + rep_esc) / (1.0 + d)) ** rep_yr)

    if effective_years == 0:
        residual_pv = res_val
    else:
        residual_pv = res_val * (((1.0 + res_esc) / (1.0 + d)) ** effective_years)

    total_lcc = math.fsum(
        [init_val, energy_pv, water_pv, omr_pv, replacement_pv, -residual_pv]
    )

    return {
        "initial": init_val,
        "energy_pv": energy_pv,
        "water_pv": water_pv,
        "omr_pv": omr_pv,
        "replacement_pv": replacement_pv,
        "residual_pv": residual_pv,
        "total_lcc": total_lcc,
        "years": years,
        "effective_years": effective_years,
        "femp_25yr_exceeded": femp_exceeded,
        "warnings": warn_list,
    }


# ============================================================================
# 3. Electrical Engineering (NEC / UFC / IEEE 1547 + Discrete MILP Optimizer)
# ============================================================================


def ac_voltage_drop_volts(
    current_a: float,
    length_one_way_ft: float,
    r_ohm_per_kft: float,
    x_ohm_per_kft: float,
    pf: float = 0.85,
    phases: int = 3,
    parallel_sets: int = 1,
) -> float:
    """Compute AC voltage drop (volts) using exact effective impedance Z_e.

    Z_e = R * cos(theta) + X * sin(theta), with phase multiplier sqrt(3) for
    3-phase line-to-line systems and 2.0 for 1-phase 2-wire loops.
    """
    curr = assert_positive_finite("current_a", current_a, allow_zero=True)
    length_ft = assert_positive_finite("length_one_way_ft", length_one_way_ft, allow_zero=True)
    r_val = assert_positive_finite("r_ohm_per_kft", r_ohm_per_kft, allow_zero=True)
    x_val = _ensure_finite("x_ohm_per_kft", x_ohm_per_kft)
    pf_val = _ensure_finite("pf", pf)
    if not (0.0 <= pf_val <= 1.0):
        raise ValueError(f"pf must be within [0.0, 1.0], got {pf_val}")
    if phases not in (1, 3):
        raise ValueError(f"phases must be 1 or 3, got {phases!r}")
    if not isinstance(parallel_sets, int) or isinstance(parallel_sets, bool) or parallel_sets < 1:
        raise ValueError(f"parallel_sets must be an int >= 1, got {parallel_sets!r}")

    cos_theta = pf_val
    sin_theta = math.sqrt(max(0.0, 1.0 - pf_val * pf_val))
    z_eff_ohm_per_kft = r_val * cos_theta + x_val * sin_theta
    phase_mult = math.sqrt(3.0) if phases == 3 else 2.0
    return (
        phase_mult
        * (curr / float(parallel_sets))
        * (length_ft / 1000.0)
        * z_eff_ohm_per_kft
    )


def ac_voltage_drop_pct(
    current_a: float,
    length_one_way_ft: float,
    r_ohm_per_kft: float,
    x_ohm_per_kft: float,
    pf: float = 0.85,
    phases: int = 3,
    parallel_sets: int = 1,
    system_voltage_v: float | None = None,
) -> float:
    """Compute AC voltage drop as a percentage (0..100) of ``system_voltage_v``."""
    if system_voltage_v is None:
        raise ValueError("system_voltage_v must be provided and > 0")
    v_sys = assert_positive_finite("system_voltage_v", system_voltage_v, allow_zero=False)
    dv = ac_voltage_drop_volts(
        current_a=current_a,
        length_one_way_ft=length_one_way_ft,
        r_ohm_per_kft=r_ohm_per_kft,
        x_ohm_per_kft=x_ohm_per_kft,
        pf=pf,
        phases=phases,
        parallel_sets=parallel_sets,
    )
    return 100.0 * dv / v_sys


def cumulative_voltage_drop_pct(
    segments: list[dict[str, Any]],
    system_voltage_v: float,
) -> dict[str, Any]:
    """Accumulate feeder + branch voltage drops from service origin without resetting.

    Each segment dict may provide either:
    - ``vd_pct`` directly, or
    - ``vd_volts`` (with optional per-segment ``system_voltage_v``), or
    - ``current_a``, ``length_one_way_ft`` (or ``length_ft``), ``r_ohm_per_kft``,
      and optional ``x_ohm_per_kft`` (default 0.0), ``pf`` (default 0.85),
      ``phases`` (default 3), ``parallel_sets`` (default 1), ``role``
      (``"feeder"`` or ``"branch"``), and ``name``.
    """
    v_sys_default = assert_positive_finite("system_voltage_v", system_voltage_v, allow_zero=False)
    enriched: list[dict[str, Any]] = []
    cum_pct = 0.0
    cum_equiv_volts = 0.0
    feeder_pct = 0.0
    branch_pct = 0.0
    max_single_branch_pct = 0.0

    for idx, seg in enumerate(segments):
        name = str(seg.get("name", f"segment_{idx + 1}"))
        role = str(seg.get("role", seg.get("type", "unspecified"))).strip().lower()
        seg_v_sys = assert_positive_finite(
            "segment.system_voltage_v",
            seg.get("system_voltage_v", seg.get("voltage_v", v_sys_default)),
            allow_zero=False,
        )

        if "vd_pct" in seg and seg["vd_pct"] is not None:
            vd_pct = _ensure_finite("segment.vd_pct", seg["vd_pct"])
            vd_volts = (
                _ensure_finite("segment.vd_volts", seg["vd_volts"])
                if seg.get("vd_volts") is not None
                else (vd_pct / 100.0) * seg_v_sys
            )
        elif "vd_volts" in seg and seg["vd_volts"] is not None:
            vd_volts = _ensure_finite("segment.vd_volts", seg["vd_volts"])
            vd_pct = 100.0 * vd_volts / seg_v_sys
        else:
            length_ft = seg.get("length_one_way_ft", seg.get("length_ft"))
            if length_ft is None:
                raise ValueError(
                    f"Segment {name!r} must specify length_one_way_ft (or vd_volts / vd_pct)"
                )
            vd_volts = ac_voltage_drop_volts(
                current_a=seg["current_a"],
                length_one_way_ft=length_ft,
                r_ohm_per_kft=seg["r_ohm_per_kft"],
                x_ohm_per_kft=seg.get("x_ohm_per_kft", 0.0),
                pf=seg.get("pf", 0.85),
                phases=seg.get("phases", 3),
                parallel_sets=seg.get("parallel_sets", 1),
            )
            vd_pct = 100.0 * vd_volts / seg_v_sys

        cum_pct += vd_pct
        cum_equiv_volts += (vd_pct / 100.0) * v_sys_default
        if role == "feeder":
            feeder_pct += vd_pct
        elif role == "branch":
            branch_pct += vd_pct
            if vd_pct > max_single_branch_pct:
                max_single_branch_pct = vd_pct

        enriched.append(
            {
                "name": name,
                "role": role,
                "system_voltage_v": seg_v_sys,
                "vd_volts": vd_volts,
                "vd_pct": vd_pct,
                "cumulative_vd_volts": cum_equiv_volts,
                "cumulative_vd_pct": cum_pct,
            }
        )

    nec_branch_ok = branch_pct <= 3.0 and max_single_branch_pct <= 3.0
    nec_total_ok = cum_pct <= 5.0
    ufc_feeder_ok = feeder_pct <= 2.0
    ufc_branch_ok = nec_branch_ok

    return {
        "segments": enriched,
        "feeder_vd_pct": feeder_pct,
        "branch_vd_pct": branch_pct,
        "total_vd_volts": cum_equiv_volts,
        "total_vd_pct": cum_pct,
        "nec_branch_ok": nec_branch_ok,
        "nec_total_ok": nec_total_ok,
        "nec_compliant": nec_branch_ok and nec_total_ok,
        "ufc_feeder_ok": ufc_feeder_ok,
        "ufc_branch_ok": ufc_branch_ok,
        "ufc_compliant": ufc_feeder_ok and ufc_branch_ok and nec_total_ok,
    }


def neher_mcgrath_ampacity_scale(
    tc_max_c: float,
    ta_ambient_c: float,
    delta_td_c: float,
    r_ac_ohm_ft: float,
    rca_thermal_ohm_ft: float,
) -> float:
    """Compute steady-state conductor ampacity (A) via the Neher-McGrath equation.

    Equation (NEC 310.15(B) / Annex B in coherent ohm/ft & thermal-ohm*ft units):
        I = sqrt((Tc - (Ta + delta_Td)) / (R_ac * R'_ca))

    where ``r_ac_ohm_ft`` = R_dc * (1 + Y_c) [ohm/ft] and ``rca_thermal_ohm_ft``
    is effective thermal resistance between conductor and ambient [degC*ft/W].
    """
    tc = _ensure_finite("tc_max_c", tc_max_c)
    ta = _ensure_finite("ta_ambient_c", ta_ambient_c)
    dtd = assert_positive_finite("delta_td_c", delta_td_c, allow_zero=True)
    r_ac = assert_positive_finite("r_ac_ohm_ft", r_ac_ohm_ft, allow_zero=False)
    r_ca = assert_positive_finite("rca_thermal_ohm_ft", rca_thermal_ohm_ft, allow_zero=False)

    temp_margin = tc - (ta + dtd)
    if temp_margin < 0.0:
        raise ValueError(
            f"tc_max_c ({tc}) must be >= ta_ambient_c + delta_td_c ({ta + dtd})"
        )
    if temp_margin == 0.0:
        return 0.0
    return math.sqrt(temp_margin / (r_ac * r_ca))


def ieee1547_fast_track_screen(
    der_total_kw: float,
    line_section_peak_load_kw: float,
    daytime_min_load_kw: float | None = None,
) -> dict[str, Any]:
    """Evaluate IEEE 1547 / SGIP 15% peak-load & 100% minimum-load Fast-Track screens."""
    der_kw = assert_positive_finite("der_total_kw", der_total_kw, allow_zero=True)
    peak_kw = assert_positive_finite(
        "line_section_peak_load_kw", line_section_peak_load_kw, allow_zero=False
    )
    peak_ratio = der_kw / peak_kw
    passes_15pct = peak_ratio <= 0.15

    min_load_ratio: float | None = None
    passes_min_load: bool | None = None
    if daytime_min_load_kw is not None:
        min_kw = assert_positive_finite(
            "daytime_min_load_kw", daytime_min_load_kw, allow_zero=False
        )
        min_load_ratio = der_kw / min_kw
        passes_min_load = min_load_ratio <= 1.0

    supplemental_required = (not passes_15pct) or (passes_min_load is False)
    return {
        "der_total_kw": der_kw,
        "peak_load_ratio": peak_ratio,
        "peak_load_pct": 100.0 * peak_ratio,
        "passes_15pct_screen": passes_15pct,
        "min_load_ratio": min_load_ratio,
        "passes_100pct_min_load_screen": passes_min_load,
        "supplemental_review_required": supplemental_required,
    }


def _infeasible_milp_result(solver_name: str) -> dict[str, Any]:
    return {
        "feasible": False,
        "status": "infeasible",
        "total_cost": None,
        "selected_options": [],
        "distinct_options": [],
        "num_distinct_options": 0,
        "item_costs": [],
        "solver": solver_name,
    }


def _build_milp_result(
    costs: list[list[float]],
    selected: list[int],
    solver_name: str,
) -> dict[str, Any]:
    item_costs = [costs[i][selected[i]] for i in range(len(costs))]
    distinct = sorted(set(selected))
    return {
        "feasible": True,
        "status": "optimal",
        "total_cost": math.fsum(item_costs),
        "selected_options": selected,
        "distinct_options": distinct,
        "num_distinct_options": len(distinct),
        "item_costs": item_costs,
        "solver": solver_name,
    }


def _solve_catalog_milp_scipy(
    costs: list[list[float]],
    feasible: list[list[bool]],
    max_k: int,
) -> dict[str, Any] | None:
    """Solve catalog selection MILP via scipy.optimize.milp when available."""
    try:
        import numpy as np  # type: ignore
        from scipy.optimize import Bounds, LinearConstraint, milp  # type: ignore
        from scipy.sparse import csc_matrix  # type: ignore
    except ImportError:
        return None

    n_items = len(costs)
    n_opts = len(costs[0])
    # Variables: first n_items * n_opts are x_{i,j}, followed by n_opts y_j variables.
    n_x = n_items * n_opts
    n_vars = n_x + n_opts

    c = np.zeros(n_vars, dtype=float)
    ub = np.ones(n_vars, dtype=float)
    for i in range(n_items):
        row_off = i * n_opts
        for j in range(n_opts):
            c[row_off + j] = costs[i][j]
            if not feasible[i][j]:
                ub[row_off + j] = 0.0

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    lb_con: list[float] = []
    ub_con: list[float] = []
    r_idx = 0

    # 1. Assignment constraints: sum_j x_{i,j} == 1 for each item i
    for i in range(n_items):
        row_off = i * n_opts
        for j in range(n_opts):
            if feasible[i][j]:
                rows.append(r_idx)
                cols.append(row_off + j)
                vals.append(1.0)
        lb_con.append(1.0)
        ub_con.append(1.0)
        r_idx += 1

    # 2. Strong disaggregated linking constraints: x_{i,j} - y_j <= 0
    for i in range(n_items):
        row_off = i * n_opts
        for j in range(n_opts):
            if feasible[i][j]:
                rows.append(r_idx)
                cols.append(row_off + j)
                vals.append(1.0)
                rows.append(r_idx)
                cols.append(n_x + j)
                vals.append(-1.0)
                lb_con.append(-np.inf)
                ub_con.append(0.0)
                r_idx += 1

    # 3. Cardinality limit: sum_j y_j <= max_k
    for j in range(n_opts):
        rows.append(r_idx)
        cols.append(n_x + j)
        vals.append(1.0)
    lb_con.append(-np.inf)
    ub_con.append(float(max_k))
    r_idx += 1

    a_mat = csc_matrix((vals, (rows, cols)), shape=(r_idx, n_vars))
    constraints = LinearConstraint(a_mat, lb_con, ub_con)
    integrality = np.ones(n_vars, dtype=int)
    bounds = Bounds(np.zeros(n_vars, dtype=float), ub)

    res = milp(c=c, integrality=integrality, bounds=bounds, constraints=constraints)
    if not res.success or res.x is None:
        return _infeasible_milp_result("scipy.optimize.milp")

    sol = res.x
    selected: list[int] = []
    for i in range(n_items):
        row_off = i * n_opts
        best_j = max(
            (j for j in range(n_opts) if feasible[i][j]),
            key=lambda j: sol[row_off + j],
        )
        selected.append(int(best_j))

    if len(set(selected)) > max_k:
        return None
    return _build_milp_result(costs, selected, "scipy.optimize.milp")


def _solve_catalog_bnb_python(
    costs: list[list[float]],
    feasible: list[list[bool]],
    max_k: int,
) -> dict[str, Any]:
    """Exact pure-Python Branch-and-Bound solver for discrete catalog selection."""
    n_items = len(costs)
    n_opts = len(costs[0])
    all_opts_mask = (1 << n_opts) - 1

    sorted_opts: list[list[tuple[float, int, int]]] = []
    feas_masks: list[int] = []
    for i in range(n_items):
        opts_i: list[tuple[float, int, int]] = []
        fmask = 0
        for j in range(n_opts):
            if feasible[i][j]:
                bit = 1 << j
                fmask |= bit
                opts_i.append((costs[i][j], j, bit))
        if fmask == 0:
            return _infeasible_milp_result("python_bnb")
        opts_i.sort(key=lambda t: (t[0], t[1]))
        sorted_opts.append(opts_i)
        feas_masks.append(fmask)

    def eval_mask(mask: int) -> float | None:
        terms: list[float] = []
        for i in range(n_items):
            if (feas_masks[i] & mask) == 0:
                return None
            for c_ij, _, bit in sorted_opts[i]:
                if mask & bit:
                    terms.append(c_ij)
                    break
        return math.fsum(terms)

    best_cost = math.inf
    best_mask = 0

    # Fast greedy forward + 1-swap heuristic to tighten initial best_cost
    greedy_mask = 0
    for _ in range(min(max_k, n_opts)):
        best_cand_bit = 0
        best_cand_score: tuple[int, float] | None = None
        for j in range(n_opts):
            bit = 1 << j
            if greedy_mask & bit:
                continue
            cand = greedy_mask | bit
            covered = 0
            cost_terms: list[float] = []
            for i in range(n_items):
                if feas_masks[i] & cand:
                    covered += 1
                    for c_ij, _, b_opt in sorted_opts[i]:
                        if cand & b_opt:
                            cost_terms.append(c_ij)
                            break
            score = (covered, -math.fsum(cost_terms))
            if best_cand_score is None or score > best_cand_score:
                best_cand_score = score
                best_cand_bit = bit
        if best_cand_bit == 0:
            break
        greedy_mask |= best_cand_bit
        g_val = eval_mask(greedy_mask)
        if g_val is not None and g_val < best_cost:
            best_cost = g_val
            best_mask = greedy_mask

    if best_mask != 0 and max_k >= 1:
        improved = True
        while improved:
            improved = False
            for j_out in range(n_opts):
                bit_out = 1 << j_out
                if not (best_mask & bit_out):
                    continue
                base_without = best_mask ^ bit_out
                # Try dropping j_out directly (fewer options) or swapping with j_in
                drop_val = eval_mask(base_without)
                if drop_val is not None and drop_val < best_cost:
                    best_cost = drop_val
                    best_mask = base_without
                    improved = True
                    break
                for j_in in range(n_opts):
                    bit_in = 1 << j_in
                    if best_mask & bit_in:
                        continue
                    swap_mask = base_without | bit_in
                    s_val = eval_mask(swap_mask)
                    if s_val is not None and s_val < best_cost:
                        best_cost = s_val
                        best_mask = swap_mask
                        improved = True
                        break
                if improved:
                    break

    def search(chosen_mask: int, allowed_mask: int) -> None:
        nonlocal best_cost, best_mask

        # 1. Forced-choice unit propagation
        while True:
            chosen_cnt = chosen_mask.bit_count()
            if chosen_cnt > max_k:
                return
            if chosen_cnt == max_k:
                allowed_mask = chosen_mask
            changed = False
            for i in range(n_items):
                avail = feas_masks[i] & allowed_mask
                if avail == 0:
                    return
                if (avail & (avail - 1)) == 0 and (chosen_mask & avail) == 0:
                    chosen_mask |= avail
                    changed = True
            if not changed:
                break

        # 2. Leaf check when no undecided options remain
        if chosen_mask == allowed_mask:
            leaf_cost = eval_mask(chosen_mask)
            if leaf_cost is not None and leaf_cost < best_cost:
                best_cost = leaf_cost
                best_mask = chosen_mask
            return

        # 3. Exact monotone lower bound over allowed_mask (safe with math.fsum)
        lb_terms: list[float] = []
        chosen_covers_all = True
        chosen_terms: list[float] = []
        base_vals: list[float] = []

        for i in range(n_items):
            opts_i = sorted_opts[i]
            for c_ij, _, bit in opts_i:
                if allowed_mask & bit:
                    lb_terms.append(c_ij)
                    break

            if feas_masks[i] & chosen_mask:
                for c_ij, _, bit in opts_i:
                    if chosen_mask & bit:
                        chosen_terms.append(c_ij)
                        base_vals.append(c_ij)
                        break
            else:
                chosen_covers_all = False
                for c_ij, _, bit in reversed(opts_i):
                    if allowed_mask & bit:
                        base_vals.append(c_ij)
                        break

        lb_simple = math.fsum(lb_terms)
        if lb_simple >= best_cost:
            return

        if chosen_covers_all:
            c_now = math.fsum(chosen_terms)
            if c_now < best_cost:
                best_cost = c_now
                best_mask = chosen_mask
                if lb_simple >= best_cost:
                    return

        # 4. Uncapacitated K-median top-rem marginal-savings bound + branch selection
        undecided_mask = allowed_mask ^ chosen_mask
        rem = max_k - chosen_mask.bit_count()
        savings_per_opt: list[tuple[float, int]] = []
        temp_mask = undecided_mask
        while temp_mask:
            low_bit = temp_mask & -temp_mask
            j = low_bit.bit_length() - 1
            temp_mask ^= low_bit
            sav_terms: list[float] = []
            for i in range(n_items):
                if feas_masks[i] & low_bit:
                    diff = base_vals[i] - costs[i][j]
                    if diff > 0.0:
                        sav_terms.append(diff)
            savings_per_opt.append((math.fsum(sav_terms), low_bit))

        savings_per_opt.sort(key=lambda t: t[0], reverse=True)
        max_possible_saving = math.fsum(s for s, _ in savings_per_opt[:rem])
        lb_kmedian = math.fsum(base_vals) - max_possible_saving
        tol = 1e-12 * (1.0 + abs(best_cost)) if math.isfinite(best_cost) else 0.0
        if math.isfinite(best_cost) and lb_kmedian >= best_cost - tol and lb_simple >= best_cost:
            return
        if math.isfinite(best_cost) and lb_kmedian > best_cost + tol:
            return

        branch_bit = savings_per_opt[0][1]
        # Branch 1: include branch_bit; Branch 2: exclude branch_bit
        search(chosen_mask | branch_bit, allowed_mask)
        search(chosen_mask, allowed_mask ^ branch_bit)

    search(0, all_opts_mask)

    if not math.isfinite(best_cost) or best_mask == 0:
        return _infeasible_milp_result("python_bnb")

    selected: list[int] = []
    for i in range(n_items):
        for _, j, bit in sorted_opts[i]:
            if best_mask & bit:
                selected.append(j)
                break
    return _build_milp_result(costs, selected, "python_bnb")


def solve_discrete_catalog_milp(
    item_option_costs: Sequence[Sequence[float]],
    item_option_feasible: Sequence[Sequence[bool | int]],
    max_distinct_options: int | None = None,
    *,
    force_backend: str | None = None,
) -> dict[str, Any]:
    """Solve optimal discrete equipment/cable catalog selection with cardinality cap.

    Minimizes ``sum_i cost[i][opt[i]]`` subject to ``feasible[i][opt[i]] == True``
    for all items ``i = 0..N-1`` and ``|{opt[i]}| <= max_distinct_options``.

    Uses ``scipy.optimize.milp`` when installed, and seamlessly falls back to an
    exact pure-Python Branch-and-Bound solver when ``scipy`` is absent (or when
    ``force_backend="python"``).
    """
    n_items = len(item_option_costs)
    if len(item_option_feasible) != n_items:
        raise ValueError(
            f"Row count mismatch: costs has {n_items} items vs feasible {len(item_option_feasible)}"
        )

    if n_items == 0:
        if max_distinct_options is not None and (
            not isinstance(max_distinct_options, int)
            or isinstance(max_distinct_options, bool)
            or max_distinct_options < 0
        ):
            raise ValueError(f"max_distinct_options must be >= 0, got {max_distinct_options!r}")
        return {
            "feasible": True,
            "status": "optimal",
            "total_cost": 0.0,
            "selected_options": [],
            "distinct_options": [],
            "num_distinct_options": 0,
            "item_costs": [],
            "solver": "direct",
        }

    n_opts = len(item_option_costs[0])
    if n_opts == 0:
        return _infeasible_milp_result("direct")

    costs: list[list[float]] = []
    feas: list[list[bool]] = []
    for i in range(n_items):
        if len(item_option_costs[i]) != n_opts or len(item_option_feasible[i]) != n_opts:
            raise ValueError(f"Inconsistent option count at item {i} (expected {n_opts})")
        c_row = [_ensure_finite(f"cost[{i}][{j}]", item_option_costs[i][j]) for j in range(n_opts)]
        f_row = [bool(item_option_feasible[i][j]) for j in range(n_opts)]
        if not any(f_row):
            return _infeasible_milp_result("direct")
        costs.append(c_row)
        feas.append(f_row)

    if max_distinct_options is not None:
        if (
            not isinstance(max_distinct_options, int)
            or isinstance(max_distinct_options, bool)
            or max_distinct_options < 0
        ):
            raise ValueError(
                f"max_distinct_options must be a non-negative int or None, got {max_distinct_options!r}"
            )
        if max_distinct_options == 0:
            return _infeasible_milp_result("direct")

    if force_backend not in (None, "auto", "scipy", "python"):
        raise ValueError(f"Unsupported force_backend: {force_backend!r}")

    # Independent per-item minimum check (exact when unconstrained or already <= K)
    indep_sel = [
        min((j for j in range(n_opts) if feas[i][j]), key=lambda j: (costs[i][j], j))
        for i in range(n_items)
    ]
    if max_distinct_options is None or len(set(indep_sel)) <= max_distinct_options:
        return _build_milp_result(costs, indep_sel, "direct")

    if force_backend in (None, "auto", "scipy"):
        scipy_res = _solve_catalog_milp_scipy(costs, feas, max_distinct_options)
        if scipy_res is not None:
            return scipy_res
        if force_backend == "scipy":
            raise ImportError("scipy is not installed in the active Python environment")

    return _solve_catalog_bnb_python(costs, feas, max_distinct_options)


# ============================================================================
# 4. Mechanical, Fire (FDS) & Hydronic Helpers
# ============================================================================


def fds_characteristic_fire_diameter(
    q_kw: float,
    rho_inf: float = 1.204,
    cp_kj_kgk: float = 1.005,
    t_inf_k: float = 293.15,
    g: float = 9.81,
    candidate_dx_m: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Compute NIST FDS characteristic fire diameter D* and mesh resolution ratios.

    Formula (NUREG-1824 / NIST SP 1018):
        D* = (Q_dot / (rho_inf * c_p * T_inf * sqrt(g)))^(2/5)

    Classifies candidate grid sizes ``dx`` by ``D* / dx``:
    - ``coarse``: ``D* / dx < 4.0``
    - ``moderate``: ``4.0 <= D* / dx < 10.0``
    - ``fine``: ``D* / dx >= 10.0`` (NUREG-1824 fine validation range is 10..16)
    """
    q_val = assert_positive_finite("q_kw", q_kw, allow_zero=True)
    rho = assert_positive_finite("rho_inf", rho_inf, allow_zero=False)
    cp = assert_positive_finite("cp_kj_kgk", cp_kj_kgk, allow_zero=False)
    t_inf = assert_positive_finite("t_inf_k", t_inf_k, allow_zero=False)
    grav = assert_positive_finite("g", g, allow_zero=False)

    denom = rho * cp * t_inf * math.sqrt(grav)
    d_star_m = (q_val / denom) ** 0.4 if q_val > 0.0 else 0.0

    dx_list = (
        list(candidate_dx_m)
        if candidate_dx_m is not None
        else [0.025, 0.05, 0.075, 0.10, 0.15, 0.20, 0.25, 0.50]
    )

    d_star_over_dx: dict[float, float] = {}
    resolution_classes: dict[float, str] = {}
    candidates: list[dict[str, Any]] = []
    for raw_dx in dx_list:
        dx = assert_positive_finite("candidate_dx_m", raw_dx, allow_zero=False)
        ratio = d_star_m / dx
        if ratio < 4.0:
            cls = "coarse"
        elif ratio < 10.0:
            cls = "moderate"
        else:
            cls = "fine"
        d_star_over_dx[dx] = ratio
        resolution_classes[dx] = cls
        candidates.append(
            {
                "dx_m": dx,
                "d_star_over_dx": ratio,
                "classification": cls,
                "within_nureg1824_4_to_16": 4.0 <= ratio <= 16.0,
            }
        )

    return {
        "d_star_m": d_star_m,
        "d_star_over_dx": d_star_over_dx,
        "resolution_classes": resolution_classes,
        "candidates": candidates,
        "recommended_dx_fine_m": (d_star_m / 16.0, d_star_m / 10.0),
        "recommended_dx_moderate_m": (d_star_m / 10.0, d_star_m / 4.0),
    }


def pipe_velocity_fps(flow_gpm: float, inner_diameter_in: float) -> float:
    """Compute fluid velocity (ft/s) in a circular pipe from US GPM and ID (in).

    Exact continuity conversion (1 US gal = 231 in^3):
        V = (231 / (180 * pi)) * GPM / d_in^2 ~= 0.4085 * GPM / d_in^2
    """
    gpm = assert_positive_finite("flow_gpm", flow_gpm, allow_zero=True)
    d_in = assert_positive_finite("inner_diameter_in", inner_diameter_in, allow_zero=False)
    coeff = US_GAL_TO_IN3 / (60.0 * 0.25 * math.pi * IN_PER_FT)
    return coeff * gpm / (d_in * d_in)


def reynolds_number(
    velocity_fps: float,
    inner_diameter_in: float,
    kinematic_viscosity_ft2_s: float = 1.08e-5,
) -> float:
    """Compute dimensionless pipe Reynolds number Re = V * D / nu."""
    v_fps = assert_positive_finite("velocity_fps", velocity_fps, allow_zero=True)
    d_in = assert_positive_finite("inner_diameter_in", inner_diameter_in, allow_zero=False)
    nu = assert_positive_finite(
        "kinematic_viscosity_ft2_s", kinematic_viscosity_ft2_s, allow_zero=False
    )
    d_ft = d_in / IN_PER_FT
    return (v_fps * d_ft) / nu


def cooling_tower_balance(
    flow_gpm: float,
    t_hot_f: float,
    t_cold_f: float,
    t_wb_f: float,
    cycles_of_concentration: float = 4.0,
    drift_pct: float = 0.005,
    *,
    evap_factor_per_deg_f: float = 0.00085,
) -> dict[str, float]:
    """Compute ASHRAE / CTI cooling tower thermal and water mass balance.

    Note: ``drift_pct`` is expressed as a percentage of circulating flow (e.g.,
    ``0.005`` = 0.005% of ``flow_gpm``, i.e. ``flow_gpm * 0.005 / 100.0``).
    """
    gpm = assert_positive_finite("flow_gpm", flow_gpm, allow_zero=True)
    th = _ensure_finite("t_hot_f", t_hot_f)
    tc = _ensure_finite("t_cold_f", t_cold_f)
    twb = _ensure_finite("t_wb_f", t_wb_f)
    coc = _ensure_finite("cycles_of_concentration", cycles_of_concentration)
    drift_p = assert_positive_finite("drift_pct", drift_pct, allow_zero=True)
    evap_k = assert_positive_finite("evap_factor_per_deg_f", evap_factor_per_deg_f, allow_zero=False)

    if coc <= 1.0:
        raise ValueError(f"cycles_of_concentration must be > 1.0, got {coc}")
    range_f = th - tc
    if range_f < 0.0:
        raise ValueError(f"t_hot_f ({th}) must be >= t_cold_f ({tc})")
    approach_f = tc - twb
    if approach_f < 0.0:
        raise ValueError(f"t_cold_f ({tc}) must be >= t_wb_f ({twb})")

    denom = range_f + approach_f
    effectiveness = (range_f / denom) if denom > 0.0 else 0.0

    heat_rejected_btuh = 500.0 * gpm * range_f
    heat_rejected_tons = heat_rejected_btuh / TON_REFRIG_TO_BTUH

    evap_gpm = evap_k * gpm * range_f
    blowdown_gpm = evap_gpm / (coc - 1.0)
    drift_gpm = gpm * (drift_p / 100.0)
    makeup_gpm = evap_gpm + blowdown_gpm + drift_gpm

    return {
        "range_f": range_f,
        "approach_f": approach_f,
        "effectiveness": effectiveness,
        "heat_rejected_btuh": heat_rejected_btuh,
        "heat_rejected_tons": heat_rejected_tons,
        "evap_gpm": evap_gpm,
        "blowdown_gpm": blowdown_gpm,
        "drift_gpm": drift_gpm,
        "makeup_gpm": makeup_gpm,
    }


# ============================================================================
# 5. Civil / Geotechnical & Structural Helpers
# ============================================================================


def terzaghi_1d_consolidation_settlement(
    h0_ft: float,
    e0: float,
    sigma_v0_psf: float,
    delta_sigma_psf: float,
    sigma_p_psf: float,
    cc: float,
    cr: float,
) -> float:
    """Compute primary 1D consolidation settlement in feet (multiply by 12 for inches).

    Handles all 3 consolidation stress regimes continuously:
    1. Normally consolidated (``sigma_v0_psf >= sigma_p_psf``): virgin ``Cc`` curve.
    2. Overconsolidated staying ``<= sigma_p_psf``: recompression ``Cr`` curve.
    3. Overconsolidated crossing ``sigma_p_psf``: two-limb ``Cr`` + ``Cc`` curve.
    """
    h0 = assert_positive_finite("h0_ft", h0_ft, allow_zero=True)
    e_init = assert_positive_finite("e0", e0, allow_zero=True)
    sv0 = assert_positive_finite("sigma_v0_psf", sigma_v0_psf, allow_zero=False)
    dsig = assert_positive_finite("delta_sigma_psf", delta_sigma_psf, allow_zero=True)
    sp = assert_positive_finite("sigma_p_psf", sigma_p_psf, allow_zero=False)
    cc_val = assert_positive_finite("cc", cc, allow_zero=True)
    cr_val = assert_positive_finite("cr", cr, allow_zero=True)

    if h0 == 0.0 or dsig == 0.0:
        return 0.0

    svf = sv0 + dsig
    coeff = h0 / (1.0 + e_init)

    if sv0 >= sp:
        # Regime 1: Normally consolidated
        return coeff * cc_val * math.log10(svf / sv0)
    if svf <= sp:
        # Regime 2: Overconsolidated remaining on recompression curve
        return coeff * cr_val * math.log10(svf / sv0)
    # Regime 3: Overconsolidated crossing preconsolidation pressure sigma'_p
    return coeff * (cr_val * math.log10(sp / sv0) + cc_val * math.log10(svf / sp))


def terzaghi_1d_consolidation_settlement_in(
    h0_ft: float,
    e0: float,
    sigma_v0_psf: float,
    delta_sigma_psf: float,
    sigma_p_psf: float,
    cc: float,
    cr: float,
) -> float:
    """Compute primary 1D consolidation settlement converted directly to inches."""
    return IN_PER_FT * terzaghi_1d_consolidation_settlement(
        h0_ft=h0_ft,
        e0=e0,
        sigma_v0_psf=sigma_v0_psf,
        delta_sigma_psf=delta_sigma_psf,
        sigma_p_psf=sigma_p_psf,
        cc=cc,
        cr=cr,
    )


def broad_crested_weir_flow(coeff_c: float, length_ft: float, head_ft: float) -> float:
    """Compute emergency spillway / broad-crested weir discharge Q = C * L * H^1.5 (cfs)."""
    c_val = assert_positive_finite("coeff_c", coeff_c, allow_zero=False)
    l_val = assert_positive_finite("length_ft", length_ft, allow_zero=True)
    h_val = assert_positive_finite("head_ft", head_ft, allow_zero=True)
    if l_val == 0.0 or h_val == 0.0:
        return 0.0
    return c_val * l_val * (h_val**1.5)


def asce7_seismic_diaphragm_fpx(
    story_forces_kip: list[float],
    story_weights_kip: list[float],
    w_px_kip: float | Sequence[float],
    s_ds: float,
    i_e: float = 1.0,
    *,
    order: str = "top_to_bottom",
) -> list[dict[str, Any]]:
    """Compute ASCE 7 §12.10.1.1 seismic diaphragm design forces F_px at each level.

    Ordering convention (controlled by ``order``, default ``"top_to_bottom"``):
    - ``order="top_to_bottom"`` (default): index 0 is the highest level (Roof / level n)
      and index -1 is the lowest elevated diaphragm level (level 1). Running sums
      accumulate from index 0 downward through level x.
    - ``order="bottom_to_top"``: index 0 is the lowest elevated diaphragm level (level 1)
      and index -1 is the highest level (Roof / level n). Sums at index x accumulate
      from index x upward through index n-1.

    Strictly clips every level's ``f_px_kip`` to ``[0.2 * S_DS * I_e * w_px, 0.4 * S_DS * I_e * w_px]``.
    ``w_px_kip`` may be either a uniform scalar ``float`` applied at every level
    or a per-level sequence matching ``len(story_forces_kip)``.
    """
    n = len(story_forces_kip)
    if len(story_weights_kip) != n:
        raise ValueError(
            f"Length mismatch: story_forces_kip ({n}) != story_weights_kip ({len(story_weights_kip)})"
        )
    if order not in ("top_to_bottom", "bottom_to_top"):
        raise ValueError(f"order must be 'top_to_bottom' or 'bottom_to_top', got {order!r}")

    sds_val = assert_positive_finite("s_ds", s_ds, allow_zero=True)
    ie_val = assert_positive_finite("i_e", i_e, allow_zero=False)

    forces = [assert_positive_finite(f"story_forces_kip[{i}]", f, allow_zero=True) for i, f in enumerate(story_forces_kip)]
    weights = [assert_positive_finite(f"story_weights_kip[{i}]", w, allow_zero=False) for i, w in enumerate(story_weights_kip)]

    if isinstance(w_px_kip, (int, float)) and not isinstance(w_px_kip, bool):
        w_px_val = assert_positive_finite("w_px_kip", float(w_px_kip), allow_zero=True)
        w_px_list = [w_px_val] * n
    else:
        if len(w_px_kip) != n:
            raise ValueError(
                f"Sequence w_px_kip length ({len(w_px_kip)}) must match story count ({n})"
            )
        w_px_list = [
            assert_positive_finite(f"w_px_kip[{i}]", float(w), allow_zero=True)
            for i, w in enumerate(w_px_kip)
        ]

    if n == 0:
        return []

    results: list[dict[str, Any]] = [None] * n  # type: ignore[list-item]
    iter_indices = range(n) if order == "top_to_bottom" else range(n - 1, -1, -1)

    cum_f = 0.0
    cum_w = 0.0
    for idx in iter_indices:
        cum_f += forces[idx]
        cum_w += weights[idx]
        w_px_i = w_px_list[idx]
        ratio = cum_f / cum_w
        f_unclipped = ratio * w_px_i
        f_min = 0.2 * sds_val * ie_val * w_px_i
        f_max = 0.4 * sds_val * ie_val * w_px_i

        if f_unclipped < f_min:
            f_clipped = f_min
            governed = "min"
        elif f_unclipped > f_max:
            f_clipped = f_max
            governed = "max"
        else:
            f_clipped = f_unclipped
            governed = "formula"

        results[idx] = {
            "index": idx,
            "order": order,
            "w_px_kip": w_px_i,
            "cum_force_kip": cum_f,
            "cum_weight_kip": cum_w,
            "accel_ratio": ratio,
            "f_px_unclipped_kip": f_unclipped,
            "f_px_min_kip": f_min,
            "f_px_max_kip": f_max,
            "f_px_kip": f_clipped,
            "governed_by": governed,
        }

    return results


def sdi_flexibility_factor_from_g_prime(g_prime_kip_per_in: float) -> float:
    """Compute SDI roof/floor deck flexibility factor F = 1000 / G' from stiffness G' (kip/in)."""
    gp = assert_positive_finite("g_prime_kip_per_in", g_prime_kip_per_in, allow_zero=False)
    return 1000.0 / gp


# ============================================================================
# 6. Deliverable, CAD/BIM/XLSX Inspection & Dual-Path Container Helpers
# ============================================================================

_XLSX_ERROR_TOKENS = (
    "#REF!",
    "#DIV/0!",
    "#VALUE!",
    "#NAME?",
    "#N/A",
    "#NUM!",
    "#NULL!",
    "#GETTING_DATA",
)


def probe_available_libraries() -> dict[str, bool]:
    """Detect optional Python libraries and CLI binaries inside the active container."""
    status: dict[str, bool] = {}
    for mod_name in ("numpy", "scipy", "openpyxl", "ezdxf", "ifcopenshell", "shapely", "docx", "fitz"):
        try:
            __import__(mod_name)
            status[mod_name] = True
        except ImportError:
            status[mod_name] = False
    status["soffice"] = bool(shutil.which("soffice") or shutil.which("libreoffice"))
    status["pdftoppm"] = bool(shutil.which("pdftoppm"))
    return status


def _is_valid_xlsx_archive(xlsx_path: Path) -> bool:
    try:
        if not xlsx_path.is_file() or xlsx_path.stat().st_size == 0:
            return False
        with zipfile.ZipFile(xlsx_path, "r") as zf:
            if zf.testzip() is not None:
                return False
            return "xl/workbook.xml" in zf.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def recalculate_xlsx_via_soffice(
    xlsx_path: str,
    scratch_dir: str = "/tmp/_vanguard/recalc",
) -> bool:
    """Recalculate cached Excel formula values via headless LibreOffice in ``scratch_dir``.

    Safely runs ``soffice --headless --convert-to xlsx`` using an isolated
    ``UserInstallation`` profile under ``scratch_dir``, verifies the recalculated
    archive is valid and non-empty, and overwrites ``xlsx_path`` only on success.
    """
    src = Path(xlsx_path)
    if not src.is_file() or src.stat().st_size == 0:
        return False

    soffice_bin = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice_bin:
        return False

    path_hash = hashlib.md5(str(src.resolve()).encode("utf-8", errors="replace")).hexdigest()[:10]
    work_dir = Path(scratch_dir) / f"recalc_{path_hash}_{os.getpid()}"
    lo_prof = work_dir / "lo_profile"
    out_dir = work_dir / "out"

    try:
        lo_prof.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        src_copy = work_dir / src.name
        shutil.copy2(src, src_copy)

        prof_uri = lo_prof.resolve().as_uri()
        proc = subprocess.run(
            [
                soffice_bin,
                f"-env:UserInstallation={prof_uri}",
                "--headless",
                "--convert-to",
                "xlsx",
                "--outdir",
                str(out_dir),
                str(src_copy),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            return False

        recalc_candidate = out_dir / src.name
        if not recalc_candidate.is_file():
            alt_candidate = out_dir / f"{src.stem}.xlsx"
            if alt_candidate.is_file():
                recalc_candidate = alt_candidate

        if not _is_valid_xlsx_archive(recalc_candidate):
            return False

        shutil.copyfile(recalc_candidate, src)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _norm_path_str(p: Path) -> str:
    return str(p).replace("\\", "/")


def _copy_file_byte_identical(src: Path, dst: Path) -> None:
    if dst.exists():
        try:
            if os.path.samefile(src, dst):
                return
        except OSError:
            pass
    dst.parent.mkdir(parents=True, exist_ok=True)
    payload = src.read_bytes()
    dst.write_bytes(payload)


def sync_dual_filesystem_paths(primary_path: str) -> list[str]:
    """Mirror ``primary_path`` byte-identically across ``/filesystem/`` and ``/filesystem/filesystem/``.

    Supports both container-root paths (``/filesystem/<proj>/...``) and arbitrary
    prefixed paths (``<root>/filesystem/<proj>/...``). Works whether ``primary_path``
    points inside the single-``filesystem`` tree or the nested
    ``filesystem/filesystem`` tree, and supports both individual files and directories.

    Returns the list of synced paths (using forward slashes). Returns ``[]`` if
    ``primary_path`` does not exist, or ``[norm(primary_path)]`` if no dual
    ``filesystem/filesystem`` root pair exists.
    """
    if not primary_path:
        return []
    src = Path(primary_path)
    if not src.exists():
        return []

    parts = src.parts
    fs_idx: int | None = None
    for idx, part in enumerate(parts):
        if part == "filesystem":
            fs_idx = idx
            break

    if fs_idx is None:
        return [_norm_path_str(src)]

    is_double = (fs_idx + 1 < len(parts)) and (parts[fs_idx + 1] == "filesystem")
    single_root = Path(*parts[: fs_idx + 1])
    double_root = single_root / "filesystem"
    rel_parts = parts[fs_idx + 2 :] if is_double else parts[fs_idx + 1 :]

    if not rel_parts or not (single_root.is_dir() and double_root.is_dir()):
        return [_norm_path_str(src)]

    target_root = single_root if is_double else double_root
    mirror = target_root.joinpath(*rel_parts)

    synced: list[str] = []
    if src.is_file():
        _copy_file_byte_identical(src, mirror)
        synced.append(_norm_path_str(src))
        synced.append(_norm_path_str(mirror))
    elif src.is_dir():
        for root, _, filenames in os.walk(src):
            root_p = Path(root)
            sub_rel = root_p.relative_to(src)
            for fn in sorted(filenames):
                s_file = root_p / fn
                m_file = mirror / sub_rel / fn
                _copy_file_byte_identical(s_file, m_file)
                synced.append(_norm_path_str(s_file))
                synced.append(_norm_path_str(m_file))
    return synced


def inspect_xlsx_workbook(xlsx_path: str) -> dict[str, Any]:
    """Inspect an ``.xlsx`` workbook for formula errors and uncached ``None`` formulas.

    Uses ``openpyxl`` (checking both ``data_only=False`` and ``data_only=True``)
    when installed, and falls back to pure-stdlib OOXML parsing otherwise.
    """
    p = Path(xlsx_path)
    if not p.is_file():
        raise FileNotFoundError(f"Workbook not found: {xlsx_path}")

    openpyxl_sheets: list[str] = []
    openpyxl_formulas = 0
    openpyxl_uncached: list[str] = []
    openpyxl_errors: list[str] = []
    has_openpyxl = False
    try:
        import openpyxl  # type: ignore

        has_openpyxl = True
        wb_f = openpyxl.load_workbook(p, data_only=False)
        wb_v = openpyxl.load_workbook(p, data_only=True)
        try:
            openpyxl_sheets = list(wb_f.sheetnames)
            for sh in openpyxl_sheets:
                ws_f = wb_f[sh]
                ws_v = wb_v[sh]
                for row in ws_f.iter_rows():
                    for cell_f in row:
                        coord = cell_f.coordinate
                        cell_v = ws_v[coord]
                        fv = cell_f.value
                        vv = cell_v.value
                        is_f = (isinstance(fv, str) and fv.startswith("=")) or (
                            getattr(cell_f, "data_type", "") == "f"
                        )
                        if is_f:
                            openpyxl_formulas += 1
                            if vv is None:
                                openpyxl_uncached.append(f"{sh}!{coord}")
                        for text_val in (fv, vv):
                            if isinstance(text_val, str) and any(
                                tok in text_val for tok in _XLSX_ERROR_TOKENS
                            ):
                                openpyxl_errors.append(f"{sh}!{coord}:{text_val}")
                                break
        finally:
            wb_f.close()
            wb_v.close()
    except ImportError:
        pass
    except Exception:
        pass

    sheets_std: list[str] = []
    formula_count_std = 0
    uncached_std: list[str] = []
    errors_std: list[str] = []

    def _local(tag: str) -> str:
        return tag.rsplit("}", 1)[1] if "}" in tag else tag

    with zipfile.ZipFile(io.BytesIO(p.read_bytes()), "r") as zf:
        names = set(zf.namelist())
        rel_map: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for rel in ET.fromstring(zf.read("xl/_rels/workbook.xml.rels")).iter():
                if _local(rel.tag) == "Relationship":
                    rid = rel.attrib.get("Id", "")
                    tgt = rel.attrib.get("Target", "").lstrip("/")
                    if tgt and not tgt.startswith("xl/"):
                        tgt = posixpath.normpath(posixpath.join("xl", tgt))
                    if rid and tgt:
                        rel_map[rid] = tgt
        sheet_pairs: list[tuple[str, str]] = []
        if "xl/workbook.xml" in names:
            for sh_el in ET.fromstring(zf.read("xl/workbook.xml")).iter():
                if _local(sh_el.tag) == "sheet":
                    sname = sh_el.attrib.get("name", "Sheet")
                    sheets_std.append(sname)
                    rid = next(
                        (v for k, v in sh_el.attrib.items() if k.endswith("}id") or k == "r:id"),
                        "",
                    )
                    tgt = rel_map.get(rid, "")
                    if tgt in names:
                        sheet_pairs.append((sname, tgt))
        for sname, member in sheet_pairs:
            for cell in ET.fromstring(zf.read(member)).iter():
                if _local(cell.tag) != "c":
                    continue
                coord = cell.attrib.get("r", "?")
                ctype = cell.attrib.get("t", "")
                has_f = False
                has_v = False
                f_txt = ""
                v_txt = ""
                for ch in cell:
                    ln = _local(ch.tag)
                    if ln == "f":
                        has_f = True
                        f_txt = ch.text or ""
                    elif ln == "v":
                        has_v = True
                        v_txt = ch.text or ""
                if has_f:
                    formula_count_std += 1
                    if not has_v or v_txt == "":
                        uncached_std.append(f"{sname}!{coord}")
                if ctype == "e" or any(tok in f_txt or tok == v_txt.strip() for tok in _XLSX_ERROR_TOKENS):
                    errors_std.append(f"{sname}!{coord}:{v_txt or f_txt}")

    merged_sheets = openpyxl_sheets or sheets_std
    merged_formulas = max(openpyxl_formulas, formula_count_std)
    merged_uncached = list(dict.fromkeys([*uncached_std, *openpyxl_uncached]))
    merged_errors = list(dict.fromkeys([*errors_std, *openpyxl_errors]))
    return {
        "backend": "openpyxl+ooxml" if has_openpyxl else "stdlib_ooxml",
        "sheets": merged_sheets,
        "formula_count": merged_formulas,
        "uncached_cells": merged_uncached,
        "error_cells": merged_errors,
        "ok": len(merged_errors) == 0 and len(merged_uncached) == 0,
    }


def inspect_dxf_drawing(dxf_path: str) -> dict[str, Any]:
    """Inspect a DXF drawing using ``ezdxf`` when available (with stdlib fallback).

    Extracts ``$INSUNITS``, layer names, entity counts, and WCS-transformed
    ``INSERT`` block reference attributes.
    """
    p = Path(dxf_path)
    if not p.is_file():
        raise FileNotFoundError(f"DXF file not found: {dxf_path}")

    insunits_map = {
        0: "Unitless",
        1: "Inches",
        2: "Feet",
        4: "Millimeters",
        5: "Centimeters",
        6: "Meters",
    }

    try:
        import ezdxf  # type: ignore

        doc = ezdxf.readfile(str(p))
        code = int(doc.header.get("$INSUNITS", 0))
        msp = doc.modelspace()
        counts: dict[str, int] = {}
        inserts: list[dict[str, Any]] = []
        for ent in msp:
            dxftype = ent.dxftype()
            counts[dxftype] = counts.get(dxftype, 0) + 1
            if dxftype == "INSERT":
                pt = ent.dxf.insert
                attribs = {a.dxf.tag: a.dxf.text for a in getattr(ent, "attribs", [])}
                inserts.append(
                    {
                        "block_name": ent.dxf.name,
                        "wcs_xyz": (float(pt.x), float(pt.y), float(pt.z)),
                        "attribs": attribs,
                    }
                )
        return {
            "backend": "ezdxf",
            "insunits_code": code,
            "insunits_name": insunits_map.get(code, f"Code_{code}"),
            "layers": sorted(layer.dxf.name for layer in doc.layers),
            "entity_counts": counts,
            "inserts": inserts,
        }
    except ImportError:
        text = p.read_text(encoding="utf-8", errors="replace").splitlines()
        code = 0
        for idx, line in enumerate(text):
            if line.strip() == "$INSUNITS" and idx + 2 < len(text):
                try:
                    code = int(text[idx + 2].strip())
                except ValueError:
                    code = 0
                break
        return {
            "backend": "stdlib_dxf",
            "insunits_code": code,
            "insunits_name": insunits_map.get(code, f"Code_{code}"),
            "layers": [],
            "entity_counts": {},
            "inserts": [],
        }


def aabb_intersects(
    min_a: Sequence[float],
    max_a: Sequence[float],
    min_b: Sequence[float],
    max_b: Sequence[float],
    clearance: float = 0.0,
) -> bool:
    """Check 3D axis-aligned bounding-box intersection with optional clearance margin."""
    if len(min_a) != 3 or len(max_a) != 3 or len(min_b) != 3 or len(max_b) != 3:
        raise ValueError("3D AABB bounds must each have length 3")
    clr = _ensure_finite("clearance", clearance)
    return (
        (float(min_a[0]) - clr <= float(max_b[0]) and float(max_a[0]) + clr >= float(min_b[0]))
        and (float(min_a[1]) - clr <= float(max_b[1]) and float(max_a[1]) + clr >= float(min_b[1]))
        and (float(min_a[2]) - clr <= float(max_b[2]) and float(max_a[2]) + clr >= float(min_b[2]))
    )


def extract_ifc_world_aabbs(
    ifc_path: str,
    entity_type: str = "IfcProduct",
) -> dict[str, Any]:
    """Extract world-coordinate 3D AABBs from an IFC4/IFC2x3 file via ``ifcopenshell``.

    Always sets ``USE_WORLD_COORDS = True`` so ``IfcBuildingStorey`` and local
    placements are properly transformed into global coordinates. Falls back to
    basic ISO-10303-21 header inspection when ``ifcopenshell`` is not installed.
    """
    p = Path(ifc_path)
    if not p.is_file():
        raise FileNotFoundError(f"IFC file not found: {ifc_path}")

    try:
        import ifcopenshell  # type: ignore
        import ifcopenshell.geom  # type: ignore
    except ImportError:
        raw = p.read_text(encoding="utf-8", errors="replace")
        valid_header = ("ISO-10303-21" in raw[:4096]) or ("ifcXML" in raw[:4096])
        return {
            "backend": "stdlib_ifc",
            "valid_header": valid_header,
            "unit_scale_to_m": None,
            "elements": [],
        }

    ifc = ifcopenshell.open(str(p))
    unit_scale: float | None = None
    try:
        import ifcopenshell.util.unit  # type: ignore

        unit_scale = float(ifcopenshell.util.unit.calculate_unit_scale(ifc))
    except Exception:
        unit_scale = None

    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)

    elements_out: list[dict[str, Any]] = []
    try:
        import numpy as np  # type: ignore

        has_np = True
    except ImportError:
        np = None  # type: ignore
        has_np = False

    for elem in ifc.by_type(entity_type):
        if not getattr(elem, "Representation", None):
            continue
        try:
            shape = ifcopenshell.geom.create_shape(settings, elem)
            verts = shape.geometry.verts
            if not verts:
                continue
            if has_np:
                arr = np.asarray(verts, dtype=float).reshape((-1, 3))
                mn = tuple(float(x) for x in arr.min(axis=0))
                mx = tuple(float(x) for x in arr.max(axis=0))
            else:
                xs = verts[0::3]
                ys = verts[1::3]
                zs = verts[2::3]
                mn = (float(min(xs)), float(min(ys)), float(min(zs)))
                mx = (float(max(xs)), float(max(ys)), float(max(zs)))
            elements_out.append(
                {
                    "global_id": getattr(elem, "GlobalId", ""),
                    "ifc_type": elem.is_a(),
                    "name": getattr(elem, "Name", "") or "",
                    "min_xyz": mn,
                    "max_xyz": mx,
                }
            )
        except Exception:
            continue

    return {
        "backend": "ifcopenshell",
        "valid_header": True,
        "unit_scale_to_m": unit_scale,
        "elements": elements_out,
    }


ENG_TOOLKIT_SOURCE: str = (
    Path(__file__).read_text(encoding="utf-8") if "__file__" in globals() else ""
)

__all__ = [
    "BTUH_TO_KW",
    "BTUH_TO_TON_REFRIG",
    "C_TO_F",
    "ENG_TOOLKIT_SOURCE",
    "FT_H2O_TO_PSI",
    "F_TO_C",
    "IN2_PER_FT2",
    "IN3_PER_FT3",
    "IN4_PER_FT4",
    "IN_PER_FT",
    "KSI_TO_PSI",
    "KW_TO_BTUH",
    "LBF_PER_KIP",
    "PSF_TO_PSI",
    "PSI_TO_FT_H2O",
    "PSI_TO_KSI",
    "PSI_TO_PSF",
    "TON_REFRIG_TO_BTUH",
    "US_GAL_TO_FT3",
    "US_GAL_TO_IN3",
    "aabb_intersects",
    "ac_voltage_drop_pct",
    "ac_voltage_drop_volts",
    "asce7_seismic_diaphragm_fpx",
    "assert_positive_finite",
    "beam_deflection_simply_supported_in",
    "broad_crested_weir_flow",
    "c_to_f",
    "check_span_deflection_limit",
    "compute_nist135_lcc",
    "cooling_tower_balance",
    "cumulative_voltage_drop_pct",
    "extract_ifc_world_aabbs",
    "f_to_c",
    "fds_characteristic_fire_diameter",
    "ieee1547_fast_track_screen",
    "inspect_dxf_drawing",
    "inspect_xlsx_workbook",
    "neher_mcgrath_ampacity_scale",
    "pipe_velocity_fps",
    "probe_available_libraries",
    "recalculate_xlsx_via_soffice",
    "reynolds_number",
    "sdi_flexibility_factor_from_g_prime",
    "solve_discrete_catalog_milp",
    "spv_factor",
    "sync_dual_filesystem_paths",
    "terzaghi_1d_consolidation_settlement",
    "terzaghi_1d_consolidation_settlement_in",
    "upv_factor",
    "upv_star_factor",
]
