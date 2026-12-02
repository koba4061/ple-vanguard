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
import uuid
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
    higher-order Taylor series handling when |discount_rate - escalation_rate| < 1e-6
    so relative accuracy stays < 1e-14 across all study horizons.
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

    delta = (e - d) / (1.0 + d)
    if abs(d - e) < 1e-6 or abs(delta) < 1e-6:
        n = float(years)
        c1 = 0.5 * n * (n + 1.0)
        c2 = n * (n + 1.0) * (n - 1.0) / 6.0
        c3 = n * (n + 1.0) * (n - 1.0) * (n - 2.0) / 24.0
        return math.fsum(
            [
                n,
                c1 * delta,
                c2 * (delta * delta),
                c3 * (delta * delta * delta),
            ]
        )

    if abs(delta) < 1e-2:
        return -((1.0 + e) / (d - e)) * math.expm1(
            float(years) * math.log1p(delta)
        )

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


def broad_crested_weir_flow(
    coeff_c: float,
    length: float | None = None,
    head: float | None = None,
    *,
    length_ft: float | None = None,
    head_ft: float | None = None,
) -> float:
    """Compute broad-crested weir discharge Q = C * L * H^1.5 for H > 0 (0.0 for H <= 0)."""
    c_val = assert_positive_finite("coeff_c", coeff_c, allow_zero=False)
    eff_len = length if length is not None else length_ft
    eff_head = head if head is not None else head_ft
    if eff_len is None:
        raise ValueError("length (or length_ft) must be provided")
    if eff_head is None:
        raise ValueError("head (or head_ft) must be provided")
    l_val = assert_positive_finite("length", eff_len, allow_zero=True)
    h_val = _ensure_finite("head", eff_head)
    if l_val == 0.0 or h_val <= 0.0:
        return 0.0
    return c_val * l_val * (h_val**1.5)


def required_weir_head(
    flow_q: float,
    coeff_c: float,
    length: float | None = None,
    *,
    length_ft: float | None = None,
) -> float:
    """Compute required hydraulic head H = (Q / (C * L))^(2/3) over a broad-crested weir."""
    q_val = assert_positive_finite("flow_q", flow_q, allow_zero=True)
    c_val = assert_positive_finite("coeff_c", coeff_c, allow_zero=False)
    eff_len = length if length is not None else length_ft
    if eff_len is None:
        raise ValueError("length (or length_ft) must be provided")
    l_val = assert_positive_finite("length", eff_len, allow_zero=False)
    if q_val == 0.0:
        return 0.0
    return (q_val / (c_val * l_val)) ** (2.0 / 3.0)


def verify_diaphragm_equilibrium_and_load_factors(
    design_philosophy: str,
    wind_factor_used: float,
    total_applied_shear: float,
    wall_reactions: Sequence[float],
    wall_coords: Sequence[float] | None = None,
    load_centroid: float | None = None,
    rel_tol: float = 1e-3,
) -> dict[str, Any]:
    """Verify ASCE 7 LRFD/ASD wind load factor consistency plus shear & torsional equilibrium.

    - LRFD (ASCE 7-16/7-22 §2.3): strength-level wind load factor must be ~1.0 (rejects 0.6 ASD!).
    - ASD  (ASCE 7-16/7-22 §2.4): allowable-stress wind load factor must be ~0.6 (rejects 1.0 LRFD!).
    - Shear equilibrium: |sum(wall_reactions) - total_applied_shear| <= rel_tol * max(1.0, |V|).
    - Moment equilibrium (when wall_coords and load_centroid are provided):
      |sum(R_i * x_i) - total_applied_shear * load_centroid| <= rel_tol * moment_scale.
    """
    wf = _ensure_finite("wind_factor_used", wind_factor_used)
    v_applied = _ensure_finite("total_applied_shear", total_applied_shear)
    rtol = assert_positive_finite("rel_tol", rel_tol, allow_zero=False)
    reactions = [_ensure_finite(f"wall_reactions[{i}]", r) for i, r in enumerate(wall_reactions)]

    errors: list[str] = []
    phil = str(design_philosophy or "").strip().upper()
    factor_tol = max(rtol, 0.02)

    if phil in ("LRFD", "ULTIMATE", "STRENGTH"):
        if abs(wf - 1.0) > factor_tol:
            hint = " (0.6 is the ASD factor per ASCE 7 §2.4!)" if abs(wf - 0.6) <= 0.05 else ""
            errors.append(
                f"LRFD design philosophy requires wind load factor ~1.0 per ASCE 7 §2.3, got {wf}{hint}"
            )
    elif phil in ("ASD", "ALLOWABLE"):
        if abs(wf - 0.6) > factor_tol:
            hint = " (1.0 is the LRFD factor per ASCE 7 §2.3!)" if abs(wf - 1.0) <= 0.05 else ""
            errors.append(
                f"ASD design philosophy requires wind load factor ~0.6 per ASCE 7 §2.4, got {wf}{hint}"
            )
    else:
        errors.append(
            f"Unsupported design_philosophy {design_philosophy!r}; expected 'LRFD' or 'ASD'."
        )

    if not reactions and abs(v_applied) > rtol:
        errors.append("wall_reactions cannot be empty when total_applied_shear is non-zero.")

    sum_reactions = math.fsum(reactions)
    shear_residual = sum_reactions - v_applied
    shear_scale = max(1.0, abs(v_applied))
    if abs(shear_residual) > rtol * shear_scale:
        errors.append(
            f"Diaphragm force equilibrium violated: sum(wall_reactions)={sum_reactions:.6g} vs "
            f"total_applied_shear={v_applied:.6g} (residual={shear_residual:.6g})"
        )

    moment_residual: float | None = None
    if wall_coords is not None or load_centroid is not None:
        if wall_coords is None or load_centroid is None:
            errors.append(
                "Both wall_coords and load_centroid must be supplied to verify moment equilibrium."
            )
        elif len(wall_coords) != len(reactions):
            errors.append(
                f"Length mismatch: wall_coords ({len(wall_coords)}) != wall_reactions ({len(reactions)})."
            )
        else:
            coords = [_ensure_finite(f"wall_coords[{i}]", x) for i, x in enumerate(wall_coords)]
            x_load = _ensure_finite("load_centroid", load_centroid)
            resisting_moment = math.fsum(r * x for r, x in zip(reactions, coords))
            applied_moment = v_applied * x_load
            moment_residual = resisting_moment - applied_moment
            char_arm = max([1.0, abs(x_load), *(abs(x) for x in coords)])
            moment_scale = max(1.0, abs(applied_moment), abs(v_applied) * char_arm)
            if abs(moment_residual) > rtol * moment_scale:
                errors.append(
                    f"Diaphragm moment equilibrium violated: sum(R_i * x_i)={resisting_moment:.6g} vs "
                    f"V * x_centroid={applied_moment:.6g} (residual={moment_residual:.6g})"
                )

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "shear_residual": float(shear_residual),
        "moment_residual": None if moment_residual is None else float(moment_residual),
    }


def enforce_lv_schedule_g1_compliance(
    circuits: Sequence[dict[str, Any]],
    catalog: Sequence[dict[str, Any]],
    *,
    voltage_ll: float = 480.0,
    phases: int = 3,
    max_branch_vd_pct: float = 3.0,
    max_total_vd_pct: float = 5.0,
    margin_pct: float = 0.05,
    max_parallel_sets: int = 8,
) -> dict[str, Any]:
    """Select/upsize smallest compliant cable + parallel sets across an LV circuit schedule.

    Enforces for 100% of circuits:
    - ``derated_ampacity >= required_amps`` (honoring ``required_amps`` or ``1.25 * load_amps``
      when ``continuous=True``, while computing voltage drop at actual ``load_amps``)
    - ``branch_vd_pct <= max_branch_vd_pct - margin_pct``
    - ``feeder_vd_pct + branch_vd_pct <= max_total_vd_pct - margin_pct``
    """
    v_default = assert_positive_finite("voltage_ll", voltage_ll, allow_zero=False)
    if phases not in (1, 3):
        raise ValueError(f"phases must be 1 or 3, got {phases!r}")
    max_b_vd = assert_positive_finite("max_branch_vd_pct", max_branch_vd_pct, allow_zero=False)
    max_t_vd = assert_positive_finite("max_total_vd_pct", max_total_vd_pct, allow_zero=False)
    marg = assert_positive_finite("margin_pct", margin_pct, allow_zero=True)
    if not isinstance(max_parallel_sets, int) or isinstance(max_parallel_sets, bool) or max_parallel_sets < 1:
        raise ValueError(f"max_parallel_sets must be an int >= 1, got {max_parallel_sets!r}")
    if not catalog:
        raise ValueError("catalog must be non-empty")

    norm_cat: list[dict[str, Any]] = []
    for idx, entry in enumerate(catalog):
        size_label = str(entry.get("size") or entry.get("gauge") or f"opt_{idx}")
        amp75 = assert_positive_finite(
            f"catalog[{idx}].ampacity_75c",
            entry.get("ampacity_75c", entry.get("ampacity", 0.0)),
            allow_zero=False,
        )
        r_val = assert_positive_finite(
            f"catalog[{idx}].r_ohm_per_kft", entry["r_ohm_per_kft"], allow_zero=True
        )
        x_val = _ensure_finite(
            f"catalog[{idx}].x_ohm_per_kft", entry.get("x_ohm_per_kft", 0.0)
        )
        raw_cost = entry.get("unit_cost_per_ft")
        u_cost = _ensure_finite(f"catalog[{idx}].unit_cost_per_ft", raw_cost) if raw_cost is not None else None
        norm_cat.append(
            {
                "idx": idx,
                "size": size_label,
                "ampacity_75c": amp75,
                "r_ohm_per_kft": r_val,
                "x_ohm_per_kft": x_val,
                "unit_cost_per_ft": u_cost,
                "allow_parallel": bool(entry.get("allow_parallel", True)),
            }
        )

    eff_branch_cap = max_b_vd - marg
    eff_total_cap = max_t_vd - marg

    updated_circuits: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    margins_seen: list[float] = []

    for c_idx, ckt in enumerate(circuits):
        cid = str(ckt.get("id") or ckt.get("circuit_id") or ckt.get("name") or f"CKT-{c_idx + 1}")
        load_a = assert_positive_finite(
            f"{cid}.load_amps", ckt.get("load_amps", ckt.get("current_a", 0.0)), allow_zero=True
        )
        if ckt.get("required_amps") is not None:
            req_a = max(
                load_a,
                assert_positive_finite(f"{cid}.required_amps", ckt["required_amps"], allow_zero=True),
            )
        elif bool(ckt.get("continuous", False)):
            req_a = 1.25 * load_a
        else:
            req_a = load_a

        len_ft = assert_positive_finite(
            f"{cid}.length_ft",
            ckt.get("length_ft", ckt.get("length_one_way_ft", 0.0)),
            allow_zero=True,
        )
        feeder_vd = assert_positive_finite(
            f"{cid}.feeder_vd_pct", ckt.get("feeder_vd_pct", 0.0), allow_zero=True
        )
        derating = assert_positive_finite(
            f"{cid}.derating_factor", ckt.get("derating_factor", 1.0), allow_zero=False
        )
        pf = _ensure_finite(f"{cid}.power_factor", ckt.get("power_factor", ckt.get("pf", 0.85)))
        ckt_phases = int(ckt.get("phases", phases))
        ckt_v = assert_positive_finite(
            f"{cid}.voltage_ll", ckt.get("voltage_ll", ckt.get("voltage_v", v_default)), allow_zero=False
        )
        ckt_max_sets = int(ckt.get("max_parallel_sets", max_parallel_sets))

        best_choice: dict[str, Any] | None = None
        best_rank: tuple[float, int, float, int] | None = None
        fallback_choice: dict[str, Any] | None = None
        fallback_deficit = math.inf

        for n_sets in range(1, max(1, ckt_max_sets) + 1):
            for cat in norm_cat:
                if n_sets > 1 and not cat["allow_parallel"]:
                    continue
                derated_amp = n_sets * cat["ampacity_75c"] * derating
                b_vd = ac_voltage_drop_pct(
                    current_a=load_a,
                    length_one_way_ft=len_ft,
                    r_ohm_per_kft=cat["r_ohm_per_kft"],
                    x_ohm_per_kft=cat["x_ohm_per_kft"],
                    pf=pf,
                    phases=ckt_phases,
                    parallel_sets=n_sets,
                    system_voltage_v=ckt_v,
                )
                t_vd = feeder_vd + b_vd
                b_margin = max_b_vd - b_vd
                t_margin = max_t_vd - t_vd
                vd_margin = min(b_margin, t_margin)

                amp_ok = derated_amp >= req_a - 1e-9
                vd_ok = (b_vd <= eff_branch_cap + 1e-12) and (t_vd <= eff_total_cap + 1e-12)

                eff_cost_per_ft = (
                    float(n_sets) * cat["unit_cost_per_ft"]
                    if cat["unit_cost_per_ft"] is not None
                    else float(n_sets) * cat["ampacity_75c"]
                )
                cand = {
                    "cat": cat,
                    "parallel_sets": n_sets,
                    "derated_ampacity": derated_amp,
                    "branch_vd_pct": b_vd,
                    "total_vd_pct": t_vd,
                    "vd_margin_pct": vd_margin,
                    "eff_cost_per_ft": eff_cost_per_ft,
                    "amp_ok": amp_ok,
                    "vd_ok": vd_ok,
                }

                if amp_ok and vd_ok:
                    rank = (
                        eff_cost_per_ft,
                        n_sets,
                        float(n_sets) * cat["ampacity_75c"],
                        cat["idx"],
                    )
                    if best_rank is None or rank < best_rank:
                        best_rank = rank
                        best_choice = cand
                else:
                    amp_def = max(0.0, req_a - derated_amp)
                    vd_def = max(0.0, b_vd - eff_branch_cap, t_vd - eff_total_cap)
                    deficit_score = amp_def * 100.0 + vd_def
                    if deficit_score < fallback_deficit:
                        fallback_deficit = deficit_score
                        fallback_choice = cand

        chosen = best_choice if best_choice is not None else fallback_choice
        assert chosen is not None
        cat_sel = chosen["cat"]
        is_compliant = best_choice is not None
        margins_seen.append(float(chosen["vd_margin_pct"]))

        u_cost = cat_sel["unit_cost_per_ft"]
        total_cable_cost = (
            len_ft * float(chosen["parallel_sets"]) * u_cost if u_cost is not None else None
        )

        rec = dict(ckt)
        rec.update(
            {
                "id": cid,
                "size": cat_sel["size"],
                "cable_size": cat_sel["size"],
                "parallel_sets": int(chosen["parallel_sets"]),
                "required_amps": req_a,
                "ampacity_75c": cat_sel["ampacity_75c"],
                "derated_ampacity": chosen["derated_ampacity"],
                "feeder_vd_pct": feeder_vd,
                "branch_vd_pct": chosen["branch_vd_pct"],
                "total_vd_pct": chosen["total_vd_pct"],
                "vd_margin_pct": chosen["vd_margin_pct"],
                "unit_cost_per_ft": u_cost,
                "circuit_cable_cost": total_cable_cost,
                "compliant": is_compliant,
            }
        )
        updated_circuits.append(rec)

        if not is_compliant:
            reasons: list[str] = []
            if not chosen["amp_ok"]:
                reasons.append(
                    f"derated_ampacity {chosen['derated_ampacity']:.2f}A < required_amps {req_a:.2f}A"
                )
            if chosen["branch_vd_pct"] > eff_branch_cap + 1e-12:
                reasons.append(
                    f"branch_vd_pct {chosen['branch_vd_pct']:.3f}% > {eff_branch_cap:.3f}%"
                )
            if chosen["total_vd_pct"] > eff_total_cap + 1e-12:
                reasons.append(
                    f"total_vd_pct {chosen['total_vd_pct']:.3f}% > {eff_total_cap:.3f}%"
                )
            violations.append(
                {
                    "id": cid,
                    "reasons": reasons,
                    "best_attempt_size": cat_sel["size"],
                    "best_attempt_parallel_sets": int(chosen["parallel_sets"]),
                    "derated_ampacity": chosen["derated_ampacity"],
                    "branch_vd_pct": chosen["branch_vd_pct"],
                    "total_vd_pct": chosen["total_vd_pct"],
                }
            )

    return {
        "all_compliant": len(violations) == 0,
        "min_margin_pct": float(min(margins_seen)) if margins_seen else 0.0,
        "circuits": updated_circuits,
        "violations": violations,
    }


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
    for mod_name in ("numpy", "scipy", "openpyxl", "ezdxf", "ifcopenshell", "shapely", "docx"):
        try:
            __import__(mod_name)
            status[mod_name] = True
        except ImportError:
            status[mod_name] = False
    try:
        __import__("pymupdf")
        status["pymupdf"] = True
        status["fitz"] = True
    except ImportError:
        status["pymupdf"] = False
        try:
            __import__("fitz")
            status["fitz"] = True
        except ImportError:
            status["fitz"] = False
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

    single_root: Path | None = None
    double_root: Path | None = None
    rel_parts: tuple[str, ...] = ()
    is_double = False

    if fs_idx is not None:
        cand_double = (fs_idx + 1 < len(parts)) and (parts[fs_idx + 1] == "filesystem")
        cand_s = Path(*parts[: fs_idx + 1])
        cand_d = cand_s / "filesystem"
        cand_rel = parts[fs_idx + 2 :] if cand_double else parts[fs_idx + 1 :]
        if cand_rel and cand_s.is_dir() and cand_d.is_dir():
            single_root = cand_s
            double_root = cand_d
            rel_parts = cand_rel
            is_double = cand_double
        elif fs_idx >= 1 and parts[fs_idx + 1 :]:
            parent_root = Path(*parts[:fs_idx])
            if (
                parent_root.name != "filesystem"
                and parent_root.is_dir()
                and cand_s.is_dir()
                and not cand_d.is_dir()
                and ((parent_root / "output").is_dir() or (cand_s / "output").is_dir())
            ):
                single_root = parent_root
                double_root = cand_s
                rel_parts = parts[fs_idx + 1 :]
                is_double = True
    else:
        cur = src.parent
        for _ in range(6):
            if cur == cur.parent:
                break
            cand_d = cur / "filesystem"
            if (
                cur.name != "filesystem"
                and cand_d.is_dir()
                and not (cand_d / "filesystem").is_dir()
                and ((cur / "output").is_dir() or (cand_d / "output").is_dir())
            ):
                single_root = cur
                double_root = cand_d
                rel_parts = src.relative_to(cur).parts
                is_double = False
                break
            cur = cur.parent

    if single_root is None or double_root is None or not rel_parts:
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

    try:
        ifc = ifcopenshell.open(str(p))
    except Exception:
        raw = p.read_text(encoding="utf-8", errors="replace")
        valid_header = ("ISO-10303-21" in raw[:4096]) or ("ifcXML" in raw[:4096])
        return {
            "backend": "stdlib_ifc",
            "valid_header": valid_header,
            "unit_scale_to_m": None,
            "elements": [],
        }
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


_IFC_GUID_ALPHABET: str = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"


def _new_ifc_guid(ifc_mod: Any = None) -> str:
    """Generate a compliant 22-character IFC4 ``IfcGloballyUniqueId``."""
    if ifc_mod is not None and hasattr(ifc_mod, "guid") and hasattr(ifc_mod.guid, "new"):
        return str(ifc_mod.guid.new())
    num = uuid.uuid4().int
    chars = [_IFC_GUID_ALPHABET[(num >> 126) & 0x03]]
    for k in range(1, 22):
        shift = 126 - 6 * k
        chars.append(_IFC_GUID_ALPHABET[(num >> shift) & 0x3F])
    return "".join(chars)


def _create_ifc_local_placement(
    f: Any,
    rel_to: Any = None,
    xyz: Sequence[float] = (0.0, 0.0, 0.0),
) -> Any:
    pt = f.create_entity(
        "IfcCartesianPoint",
        Coordinates=(float(xyz[0]), float(xyz[1]), float(xyz[2])),
    )
    axis_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    axis_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    a2p = f.create_entity(
        "IfcAxis2Placement3D",
        Location=pt,
        Axis=axis_z,
        RefDirection=axis_x,
    )
    return f.create_entity(
        "IfcLocalPlacement",
        PlacementRelTo=rel_to,
        RelativePlacement=a2p,
    )


def _accumulated_placement_xyz(placement: Any) -> tuple[float, float, float]:
    """Sum pure translation offsets up an ``IfcLocalPlacement`` chain."""
    tx, ty, tz = 0.0, 0.0, 0.0
    cur = placement
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        rel = getattr(cur, "RelativePlacement", None)
        loc = getattr(rel, "Location", None) if rel is not None else None
        coords = getattr(loc, "Coordinates", None) if loc is not None else None
        if coords is not None and len(coords) >= 2:
            tx += float(coords[0])
            ty += float(coords[1])
            if len(coords) >= 3:
                tz += float(coords[2])
        cur = getattr(cur, "PlacementRelTo", None)
    return (tx, ty, tz)


def create_ifc4_project_skeleton(
    project_name: str = "EngineeringProject",
    site_name: str = "Site",
    building_name: str = "Building",
    storey_name: str = "Level 0",
    length_unit: str = "METRE",
) -> dict[str, Any]:
    """Create a valid IFC4 spatial skeleton using core ``create_entity`` calls only.

    Builds ``IfcProject``, ``IfcUnitAssignment`` (``METRE`` or ``FOOT``), 3D
    ``IfcGeometricRepresentationContext`` (``ContextType="Model"``) + ``"Body"``
    ``IfcGeometricRepresentationSubContext``, and ``IfcSite -> IfcBuilding ->
    IfcBuildingStorey`` aggregated via ``IfcRelAggregates`` with 3D
    ``IfcLocalPlacement`` at origin.
    """
    import ifcopenshell  # type: ignore

    unit_key = str(length_unit or "METRE").strip().upper()
    if unit_key in ("METRE", "METER", "METRES", "METERS", "M"):
        norm_unit = "METRE"
    elif unit_key in ("FOOT", "FEET", "FT"):
        norm_unit = "FOOT"
    else:
        raise ValueError(f"length_unit must be 'METRE' or 'FOOT', got {length_unit!r}")

    f = ifcopenshell.file(schema="IFC4")

    si_len = f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    si_area = f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    si_vol = f.create_entity("IfcSIUnit", UnitType="VOLUMEUNIT", Name="CUBIC_METRE")
    si_angle = f.create_entity("IfcSIUnit", UnitType="PLANEANGLEUNIT", Name="RADIAN")

    if norm_unit == "METRE":
        assigned_units = [si_len, si_area, si_vol, si_angle]
    else:
        dim_l1 = f.create_entity(
            "IfcDimensionalExponents",
            LengthExponent=1,
            MassExponent=0,
            TimeExponent=0,
            ElectricCurrentExponent=0,
            ThermodynamicTemperatureExponent=0,
            AmountOfSubstanceExponent=0,
            LuminousIntensityExponent=0,
        )
        dim_l2 = f.create_entity(
            "IfcDimensionalExponents",
            LengthExponent=2,
            MassExponent=0,
            TimeExponent=0,
            ElectricCurrentExponent=0,
            ThermodynamicTemperatureExponent=0,
            AmountOfSubstanceExponent=0,
            LuminousIntensityExponent=0,
        )
        dim_l3 = f.create_entity(
            "IfcDimensionalExponents",
            LengthExponent=3,
            MassExponent=0,
            TimeExponent=0,
            ElectricCurrentExponent=0,
            ThermodynamicTemperatureExponent=0,
            AmountOfSubstanceExponent=0,
            LuminousIntensityExponent=0,
        )
        foot_unit = f.create_entity(
            "IfcConversionBasedUnit",
            Dimensions=dim_l1,
            UnitType="LENGTHUNIT",
            Name="FOOT",
            ConversionFactor=f.create_entity(
                "IfcMeasureWithUnit",
                ValueComponent=f.create_entity("IfcLengthMeasure", 0.3048),
                UnitComponent=si_len,
            ),
        )
        sqft_unit = f.create_entity(
            "IfcConversionBasedUnit",
            Dimensions=dim_l2,
            UnitType="AREAUNIT",
            Name="SQUARE_FOOT",
            ConversionFactor=f.create_entity(
                "IfcMeasureWithUnit",
                ValueComponent=f.create_entity("IfcAreaMeasure", 0.09290304),
                UnitComponent=si_area,
            ),
        )
        cuft_unit = f.create_entity(
            "IfcConversionBasedUnit",
            Dimensions=dim_l3,
            UnitType="VOLUMEUNIT",
            Name="CUBIC_FOOT",
            ConversionFactor=f.create_entity(
                "IfcMeasureWithUnit",
                ValueComponent=f.create_entity("IfcVolumeMeasure", 0.028316846592),
                UnitComponent=si_vol,
            ),
        )
        assigned_units = [foot_unit, sqft_unit, cuft_unit, si_angle]

    unit_assignment = f.create_entity("IfcUnitAssignment", Units=assigned_units)

    origin_3d = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    dir_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    dir_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    wcs = f.create_entity(
        "IfcAxis2Placement3D",
        Location=origin_3d,
        Axis=dir_z,
        RefDirection=dir_x,
    )
    ctx = f.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Model",
        ContextType="Model",
        CoordinateSpaceDimension=3,
        Precision=1e-5,
        WorldCoordinateSystem=wcs,
    )
    body_ctx = f.create_entity(
        "IfcGeometricRepresentationSubContext",
        ContextIdentifier="Body",
        ContextType="Model",
        ParentContext=ctx,
        TargetView="MODEL_VIEW",
    )

    proj = f.create_entity(
        "IfcProject",
        GlobalId=_new_ifc_guid(ifcopenshell),
        Name=str(project_name),
        RepresentationContexts=[ctx],
        UnitsInContext=unit_assignment,
    )

    site_lp = _create_ifc_local_placement(f, None, (0.0, 0.0, 0.0))
    site = f.create_entity(
        "IfcSite",
        GlobalId=_new_ifc_guid(ifcopenshell),
        Name=str(site_name),
        ObjectPlacement=site_lp,
        CompositionType="ELEMENT",
    )

    bldg_lp = _create_ifc_local_placement(f, site_lp, (0.0, 0.0, 0.0))
    bldg = f.create_entity(
        "IfcBuilding",
        GlobalId=_new_ifc_guid(ifcopenshell),
        Name=str(building_name),
        ObjectPlacement=bldg_lp,
        CompositionType="ELEMENT",
    )

    storey_lp = _create_ifc_local_placement(f, bldg_lp, (0.0, 0.0, 0.0))
    storey = f.create_entity(
        "IfcBuildingStorey",
        GlobalId=_new_ifc_guid(ifcopenshell),
        Name=str(storey_name),
        ObjectPlacement=storey_lp,
        CompositionType="ELEMENT",
        Elevation=0.0,
    )

    f.create_entity(
        "IfcRelAggregates",
        GlobalId=_new_ifc_guid(ifcopenshell),
        Name="ProjectToSite",
        RelatingObject=proj,
        RelatedObjects=[site],
    )
    f.create_entity(
        "IfcRelAggregates",
        GlobalId=_new_ifc_guid(ifcopenshell),
        Name="SiteToBuilding",
        RelatingObject=site,
        RelatedObjects=[bldg],
    )
    f.create_entity(
        "IfcRelAggregates",
        GlobalId=_new_ifc_guid(ifcopenshell),
        Name="BuildingToStorey",
        RelatingObject=bldg,
        RelatedObjects=[storey],
    )

    return {
        "model": f,
        "project": proj,
        "context": ctx,
        "body_context": body_ctx,
        "site": site,
        "building": bldg,
        "storey": storey,
    }


def _wrap_ifc_property_value(f: Any, val: Any) -> Any:
    if val is None or hasattr(val, "is_a"):
        return val
    if isinstance(val, bool):
        return f.create_entity("IfcBoolean", bool(val))
    if isinstance(val, int):
        return f.create_entity("IfcInteger", int(val))
    if isinstance(val, float):
        return f.create_entity("IfcReal", _ensure_finite("pset_float", val))
    s_val = str(val)
    if len(s_val) > 255:
        return f.create_entity("IfcText", s_val)
    return f.create_entity("IfcLabel", s_val)


def add_ifc_extruded_box(
    bundle_or_model: Any,
    body_context: Any = None,
    spatial_container: Any = None,
    *,
    ifc_class: str = "IfcBuildingElementProxy",
    name: str = "Element",
    min_xyz: Sequence[float] = (0.0, 0.0, 0.0),
    size_xyz: Sequence[float] = (10.0, 10.0, 4.0),
    pset_name: str | None = None,
    pset_props: dict[str, Any] | None = None,
) -> Any:
    """Create an axis-aligned 3D extruded solid with exact corner AABB ``[min_xyz, min_xyz + size_xyz]``.

    Uses ``IfcArbitraryClosedProfileDef`` with 2D ``IfcPolyline``
    ``(0,0)->(dx,0)->(dx,dy)->(0,dy)->(0,0)`` extruded along ``+Z`` by ``dz``
    and placed at ``min_xyz`` (compensating for any parent container offset),
    preventing center-vs-corner off-by-``dx/2`` placement errors.
    """
    try:
        import ifcopenshell as _ifc_mod  # type: ignore
    except ImportError:
        _ifc_mod = None

    if isinstance(bundle_or_model, dict):
        f = bundle_or_model["model"]
        if body_context is None:
            body_context = bundle_or_model.get("body_context") or bundle_or_model.get("context")
        if spatial_container is None:
            spatial_container = (
                bundle_or_model.get("storey")
                or bundle_or_model.get("building")
                or bundle_or_model.get("site")
            )
    else:
        f = bundle_or_model

    if body_context is None:
        raise ValueError("body_context must be provided (or present in bundle_or_model)")
    if len(min_xyz) != 3:
        raise ValueError(f"min_xyz must have length 3, got {min_xyz!r}")
    if len(size_xyz) != 3:
        raise ValueError(f"size_xyz must have length 3, got {size_xyz!r}")

    mx = _ensure_finite("min_xyz[0]", min_xyz[0])
    my = _ensure_finite("min_xyz[1]", min_xyz[1])
    mz = _ensure_finite("min_xyz[2]", min_xyz[2])
    dx = assert_positive_finite("size_xyz[0]", size_xyz[0], allow_zero=False)
    dy = assert_positive_finite("size_xyz[1]", size_xyz[1], allow_zero=False)
    dz = assert_positive_finite("size_xyz[2]", size_xyz[2], allow_zero=False)

    parent_lp = (
        getattr(spatial_container, "ObjectPlacement", None)
        if spatial_container is not None
        else None
    )
    px, py, pz = _accumulated_placement_xyz(parent_lp)
    elem_lp = _create_ifc_local_placement(f, parent_lp, (mx - px, my - py, mz - pz))

    p0 = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0))
    p1 = f.create_entity("IfcCartesianPoint", Coordinates=(dx, 0.0))
    p2 = f.create_entity("IfcCartesianPoint", Coordinates=(dx, dy))
    p3 = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, dy))
    polyline = f.create_entity("IfcPolyline", Points=[p0, p1, p2, p3, p0])
    profile = f.create_entity(
        "IfcArbitraryClosedProfileDef",
        ProfileType="AREA",
        ProfileName=f"{name}_Profile",
        OuterCurve=polyline,
    )

    solid_origin = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    solid_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    solid_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    solid_pos = f.create_entity(
        "IfcAxis2Placement3D",
        Location=solid_origin,
        Axis=solid_z,
        RefDirection=solid_x,
    )
    extrude_dir = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    solid = f.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=profile,
        Position=solid_pos,
        ExtrudedDirection=extrude_dir,
        Depth=dz,
    )

    shape_rep = f.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=body_context,
        RepresentationIdentifier="Body",
        RepresentationType="SweptSolid",
        Items=[solid],
    )
    prod_shape = f.create_entity(
        "IfcProductDefinitionShape",
        Representations=[shape_rep],
    )

    spatial_classes = {"IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcSpace"}
    entity_kwargs: dict[str, Any] = {
        "GlobalId": _new_ifc_guid(_ifc_mod),
        "Name": str(name),
        "ObjectPlacement": elem_lp,
        "Representation": prod_shape,
    }
    if ifc_class in spatial_classes:
        entity_kwargs["CompositionType"] = "ELEMENT"

    elem = f.create_entity(ifc_class, **entity_kwargs)

    if spatial_container is not None:
        if ifc_class in spatial_classes:
            existing_agg = None
            for rel in f.by_type("IfcRelAggregates"):
                if getattr(rel, "RelatingObject", None) == spatial_container:
                    existing_agg = rel
                    break
            if existing_agg is not None:
                existing_agg.RelatedObjects = list(existing_agg.RelatedObjects) + [elem]
            else:
                f.create_entity(
                    "IfcRelAggregates",
                    GlobalId=_new_ifc_guid(_ifc_mod),
                    Name="SpatialAggregation",
                    RelatingObject=spatial_container,
                    RelatedObjects=[elem],
                )
        else:
            existing_cont = None
            for rel in f.by_type("IfcRelContainedInSpatialStructure"):
                if getattr(rel, "RelatingStructure", None) == spatial_container:
                    existing_cont = rel
                    break
            if existing_cont is not None:
                existing_cont.RelatedElements = list(existing_cont.RelatedElements) + [elem]
            else:
                f.create_entity(
                    "IfcRelContainedInSpatialStructure",
                    GlobalId=_new_ifc_guid(_ifc_mod),
                    Name="PhysicalContainment",
                    RelatingStructure=spatial_container,
                    RelatedElements=[elem],
                )

    if pset_name or pset_props:
        eff_pset_name = str(pset_name or "Pset_ElementCustom")
        prop_entities = [
            f.create_entity(
                "IfcPropertySingleValue",
                Name=str(pk),
                NominalValue=_wrap_ifc_property_value(f, pv),
            )
            for pk, pv in (pset_props or {}).items()
        ]
        pset = f.create_entity(
            "IfcPropertySet",
            GlobalId=_new_ifc_guid(_ifc_mod),
            Name=eff_pset_name,
            HasProperties=prop_entities,
        )
        f.create_entity(
            "IfcRelDefinesByProperties",
            GlobalId=_new_ifc_guid(_ifc_mod),
            Name=f"{eff_pset_name}_Rel",
            RelatedObjects=[elem],
            RelatingPropertyDefinition=pset,
        )

    return elem


def verify_boxes_setbacks_and_clashes(
    boxes: Sequence[dict[str, Any]],
    *,
    boundary_min_xy: Sequence[float] | None = None,
    boundary_max_xy: Sequence[float] | None = None,
    min_setback: float = 0.0,
    min_separation: float = 0.0,
    tol: float = 1e-6,
) -> dict[str, Any]:
    """Pure-Python 2D XY setback, 2D minimum separation, and 3D AABB clash verifier.

    Each item in ``boxes`` provides ``"name"``, ``"min_xyz": (x0, y0, z0)``, and
    either ``"max_xyz": (x1, y1, z1)`` or ``"size_xyz": (dx, dy, dz)``.
    """
    setback_req = assert_positive_finite("min_setback", min_setback, allow_zero=True)
    sep_req = assert_positive_finite("min_separation", min_separation, allow_zero=True)
    eps = assert_positive_finite("tol", tol, allow_zero=True)

    bmin_xy: tuple[float, float] | None = None
    bmax_xy: tuple[float, float] | None = None
    if boundary_min_xy is not None:
        if len(boundary_min_xy) < 2:
            raise ValueError("boundary_min_xy must have at least 2 elements")
        bmin_xy = (
            _ensure_finite("boundary_min_xy[0]", boundary_min_xy[0]),
            _ensure_finite("boundary_min_xy[1]", boundary_min_xy[1]),
        )
    if boundary_max_xy is not None:
        if len(boundary_max_xy) < 2:
            raise ValueError("boundary_max_xy must have at least 2 elements")
        bmax_xy = (
            _ensure_finite("boundary_max_xy[0]", boundary_max_xy[0]),
            _ensure_finite("boundary_max_xy[1]", boundary_max_xy[1]),
        )

    parsed_boxes: list[dict[str, Any]] = []
    for idx, b in enumerate(boxes):
        bname = str(b.get("name") or f"box_{idx + 1}")
        mn_raw = b["min_xyz"]
        if len(mn_raw) != 3:
            raise ValueError(f"Box {bname!r} min_xyz must have length 3")
        x0 = _ensure_finite(f"{bname}.min_x", mn_raw[0])
        y0 = _ensure_finite(f"{bname}.min_y", mn_raw[1])
        z0 = _ensure_finite(f"{bname}.min_z", mn_raw[2])

        if "max_xyz" in b and b["max_xyz"] is not None:
            mx_raw = b["max_xyz"]
            if len(mx_raw) != 3:
                raise ValueError(f"Box {bname!r} max_xyz must have length 3")
            x1 = _ensure_finite(f"{bname}.max_x", mx_raw[0])
            y1 = _ensure_finite(f"{bname}.max_y", mx_raw[1])
            z1 = _ensure_finite(f"{bname}.max_z", mx_raw[2])
            if x1 < x0 - eps or y1 < y0 - eps or z1 < z0 - eps:
                raise ValueError(f"Box {bname!r} has max_xyz < min_xyz")
        elif "size_xyz" in b and b["size_xyz"] is not None:
            sz_raw = b["size_xyz"]
            if len(sz_raw) != 3:
                raise ValueError(f"Box {bname!r} size_xyz must have length 3")
            x1 = x0 + assert_positive_finite(f"{bname}.dx", sz_raw[0], allow_zero=True)
            y1 = y0 + assert_positive_finite(f"{bname}.dy", sz_raw[1], allow_zero=True)
            z1 = z0 + assert_positive_finite(f"{bname}.dz", sz_raw[2], allow_zero=True)
        else:
            raise ValueError(f"Box {bname!r} must specify either 'max_xyz' or 'size_xyz'")

        parsed_boxes.append({"name": bname, "min": (x0, y0, z0), "max": (x1, y1, z1)})

    setback_violations: list[dict[str, Any]] = []
    separation_violations: list[dict[str, Any]] = []
    clashes_3d: list[dict[str, Any]] = []
    margins: list[float] = []

    for pb in parsed_boxes:
        x0, y0, _ = pb["min"]
        x1, y1, _ = pb["max"]
        bname = pb["name"]
        if bmin_xy is not None:
            bx0, by0 = bmin_xy
            for edge, clear in (("min_x", x0 - bx0), ("min_y", y0 - by0)):
                m = clear - setback_req
                margins.append(m)
                if clear < setback_req - eps:
                    setback_violations.append(
                        {
                            "name": bname,
                            "edge": edge,
                            "clearance": clear,
                            "required_setback": setback_req,
                            "deficit": setback_req - clear,
                        }
                    )
        if bmax_xy is not None:
            bx1, by1 = bmax_xy
            for edge, clear in (("max_x", bx1 - x1), ("max_y", by1 - y1)):
                m = clear - setback_req
                margins.append(m)
                if clear < setback_req - eps:
                    setback_violations.append(
                        {
                            "name": bname,
                            "edge": edge,
                            "clearance": clear,
                            "required_setback": setback_req,
                            "deficit": setback_req - clear,
                        }
                    )

    n_boxes = len(parsed_boxes)
    for i in range(n_boxes):
        a = parsed_boxes[i]
        ax0, ay0, az0 = a["min"]
        ax1, ay1, az1 = a["max"]
        for j in range(i + 1, n_boxes):
            b = parsed_boxes[j]
            bx0, by0, bz0 = b["min"]
            bx1, by1, bz1 = b["max"]

            ox = min(ax1, bx1) - max(ax0, bx0)
            oy = min(ay1, by1) - max(ay0, by0)
            oz = min(az1, bz1) - max(az0, bz0)

            gap_x = max(0.0, max(ax0 - bx1, bx0 - ax1))
            gap_y = max(0.0, max(ay0 - by1, by0 - ay1))
            gap_z = max(0.0, max(az0 - bz1, bz0 - az1))

            if ox > eps and oy > eps and oz > eps:
                penetration = min(ox, oy, oz)
                margins.append(-penetration)
                clashes_3d.append(
                    {
                        "box_a": a["name"],
                        "box_b": b["name"],
                        "overlap_xyz": (ox, oy, oz),
                        "overlap_volume": ox * oy * oz,
                    }
                )
            elif sep_req == 0.0:
                margins.append(math.sqrt(gap_x * gap_x + gap_y * gap_y + gap_z * gap_z))

            if sep_req > 0.0:
                if ox > eps and oy > eps:
                    dist_xy = -min(ox, oy)
                else:
                    dist_xy = math.hypot(gap_x, gap_y)
                margins.append(dist_xy - sep_req)
                if dist_xy < sep_req - eps:
                    separation_violations.append(
                        {
                            "box_a": a["name"],
                            "box_b": b["name"],
                            "distance_xy": dist_xy,
                            "required_separation": sep_req,
                            "deficit": sep_req - dist_xy,
                        }
                    )

    feasible = (
        len(setback_violations) == 0
        and len(separation_violations) == 0
        and len(clashes_3d) == 0
    )
    min_margin = float(min(margins)) if margins else 0.0
    return {
        "feasible": feasible,
        "min_margin": min_margin,
        "setback_violations": setback_violations,
        "separation_violations": separation_violations,
        "clashes_3d": clashes_3d,
    }


def solve_sparse_or_dense_linear(
    K: Any,
    f: Sequence[float] | Any,
    *,
    max_dense_dof: int = 400,
) -> list[float]:
    """Solve linear system ``K @ u = f`` using sparse CSC ``spsolve`` above ``max_dense_dof``.

    Automatically routes large FEM / thermal / hydraulic stiffness systems (``n > max_dense_dof``
    or already-sparse ``scipy.sparse`` matrices) through ``scipy.sparse.linalg.spsolve``, falling
    back to ``numpy.linalg.solve`` or pure-Python partial-pivoting Gaussian elimination.
    """
    rhs = [float(v) for v in f]
    n = len(rhs)
    if n == 0:
        return []
    for idx, val in enumerate(rhs):
        if not math.isfinite(val):
            raise ValueError(f"Non-finite RHS entry f[{idx}]={val!r}")

    try:
        import numpy as np  # type: ignore
    except ImportError:
        np = None  # type: ignore[assignment]

    if np is not None:
        try:
            import scipy.sparse as sp  # type: ignore
            import scipy.sparse.linalg as spla  # type: ignore
        except ImportError:
            sp = None  # type: ignore[assignment]
            spla = None  # type: ignore[assignment]

        if sp is not None and spla is not None and (sp.issparse(K) or n > max_dense_dof):
            K_csc = K.tocsc() if sp.issparse(K) else sp.csc_matrix(np.asarray(K, dtype=float))
            if K_csc.shape != (n, n):
                raise ValueError(f"Matrix shape {K_csc.shape} does not match RHS length {n}")
            sol = np.asarray(spla.spsolve(K_csc, np.asarray(rhs, dtype=float)), dtype=float).reshape(-1)
            if sol.shape[0] != n or not bool(np.all(np.isfinite(sol))):
                raise ValueError("Sparse linear solve produced singular/NaN solution")
            return [float(x) for x in sol.tolist()]

        K_arr = np.asarray(K, dtype=float)
        if K_arr.shape != (n, n):
            raise ValueError(f"Matrix shape {K_arr.shape} does not match RHS length {n}")
        if not bool(np.all(np.isfinite(K_arr))):
            raise ValueError("Non-finite entries in matrix K")
        sol_dense = np.linalg.solve(K_arr, np.asarray(rhs, dtype=float))
        if not bool(np.all(np.isfinite(sol_dense))):
            raise ValueError("Dense linear solve produced non-finite solution")
        return [float(x) for x in sol_dense.tolist()]

    # Pure-Python partial-pivoting Gaussian elimination fallback
    aug: list[list[float]] = []
    for r_idx, row in enumerate(K):
        row_vals = [float(v) for v in row]
        if len(row_vals) != n:
            raise ValueError(f"Row {r_idx} has length {len(row_vals)}, expected {n}")
        for c_idx, val in enumerate(row_vals):
            if not math.isfinite(val):
                raise ValueError(f"Non-finite entry K[{r_idx}][{c_idx}]={val!r}")
        aug.append(row_vals + [rhs[r_idx]])

    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) <= 1e-15:
            raise ValueError(f"Singular matrix at pivot column {col}")
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        piv_val = aug[col][col]
        for r in range(col + 1, n):
            factor = aug[r][col] / piv_val
            if factor == 0.0:
                continue
            for c in range(col, n + 1):
                aug[r][c] -= factor * aug[col][c]

    out = [0.0] * n
    for r in range(n - 1, -1, -1):
        acc = aug[r][n]
        for c in range(r + 1, n):
            acc -= aug[r][c] * out[c]
        out[r] = acc / aug[r][r]
    return out


def inspect_tabular_schemas(
    root_dir: str | Path,
    *,
    max_files: int = 30,
    sample_rows: int = 2,
) -> list[dict[str, Any]]:
    """One-call schema discovery across ``.csv``, ``.tsv``, and ``.xlsx`` files under ``root_dir``.

    Eliminates multi-turn exploratory shell loops by returning headers, row counts, and sample
    rows for CSV/TSV tables alongside worksheet summaries from ``inspect_xlsx_workbook``.
    """
    import csv

    base = Path(root_dir)
    if not base.exists():
        return []

    skip_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv", "_vanguard", ".apps_data"}
    candidates: list[Path] = []
    if base.is_file():
        candidates.append(base)
    else:
        for dp, dns, fns in os.walk(base, followlinks=False):
            dns[:] = sorted(d for d in dns if d not in skip_dirs)
            for fn in sorted(fns):
                ext = os.path.splitext(fn)[1].lower()
                if ext in {".csv", ".tsv", ".xlsx"}:
                    candidates.append(Path(dp) / fn)
                    if len(candidates) >= max_files:
                        break
            if len(candidates) >= max_files:
                break

    results: list[dict[str, Any]] = []
    for fpath in candidates[:max_files]:
        ext = fpath.suffix.lower()
        rel = fpath.name if base.is_file() else str(fpath.relative_to(base)).replace("\\", "/")
        if ext in {".csv", ".tsv"}:
            delim = "\t" if ext == ".tsv" else ","
            headers: list[str] = []
            samples: list[list[str]] = []
            row_count = 0
            try:
                with fpath.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
                    reader = csv.reader(fh, delimiter=delim)
                    for idx, row in enumerate(reader):
                        if idx == 0:
                            headers = [str(c) for c in row[:40]]
                        else:
                            row_count += 1
                            if len(samples) < sample_rows:
                                samples.append([str(c)[:120] for c in row[:40]])
                results.append(
                    {
                        "rel_path": rel,
                        "format": ext.lstrip("."),
                        "headers": headers,
                        "data_rows": row_count,
                        "sample_rows": samples,
                    }
                )
            except OSError as exc:
                results.append({"rel_path": rel, "format": ext.lstrip("."), "error": str(exc)})
        elif ext == ".xlsx":
            wb_info = inspect_xlsx_workbook(str(fpath))
            results.append(
                {
                    "rel_path": rel,
                    "format": "xlsx",
                    "sheets": wb_info.get("sheets", []),
                    "formula_error_cells": wb_info.get(
                        "error_cells", wb_info.get("formula_error_cells", [])
                    ),
                    "uncached_cells": wb_info.get("uncached_cells", []),
                }
            )
    return results


# ============================================================================
# 7. PLE-Vanguard v2.0 Domain-First Verifiers & Action-Masked MILP Solvers
# ============================================================================

# Exact ASME B36.10M / B36.19M Pipe Outer Diameter (in) and Wall Thickness (in)
_ASME_PIPE_OD_IN: dict[str, float] = {
    "0.5": 0.840,
    "1/2": 0.840,
    "0.75": 1.050,
    "3/4": 1.050,
    "1": 1.315,
    "1.25": 1.660,
    "1-1/4": 1.660,
    "1.5": 1.900,
    "1-1/2": 1.900,
    "2": 2.375,
    "2.5": 2.875,
    "2-1/2": 2.875,
    "3": 3.500,
    "4": 4.500,
    "5": 5.563,
    "6": 6.625,
    "8": 8.625,
    "10": 10.750,
    "12": 12.750,
    "14": 14.000,
    "16": 16.000,
    "18": 18.000,
    "20": 20.000,
    "24": 24.000,
    "30": 30.000,
    "36": 36.000,
}

_ASME_PIPE_WALL_IN: dict[str, dict[str, float]] = {
    "0.5": {"10S": 0.083, "40": 0.109, "STD": 0.109, "80": 0.147, "XS": 0.147},
    "0.75": {"10S": 0.083, "40": 0.113, "STD": 0.113, "80": 0.154, "XS": 0.154},
    "1": {"10S": 0.109, "40": 0.133, "STD": 0.133, "80": 0.179, "XS": 0.179},
    "1.25": {"10S": 0.109, "40": 0.140, "STD": 0.140, "80": 0.191, "XS": 0.191},
    "1.5": {"10S": 0.109, "40": 0.145, "STD": 0.145, "80": 0.200, "XS": 0.200},
    "2": {"10S": 0.109, "40": 0.154, "STD": 0.154, "80": 0.218, "XS": 0.218},
    "2.5": {"10S": 0.120, "40": 0.203, "STD": 0.203, "80": 0.276, "XS": 0.276},
    "3": {"10S": 0.120, "40": 0.216, "STD": 0.216, "80": 0.300, "XS": 0.300},
    "4": {"10S": 0.120, "40": 0.237, "STD": 0.237, "80": 0.337, "XS": 0.337},
    "5": {"10S": 0.134, "40": 0.258, "STD": 0.258, "80": 0.375, "XS": 0.375},
    "6": {"10S": 0.134, "40": 0.280, "STD": 0.280, "80": 0.432, "XS": 0.432},
    "8": {"10S": 0.148, "40": 0.322, "STD": 0.322, "80": 0.500, "XS": 0.500},
    "10": {"10S": 0.165, "40": 0.365, "STD": 0.365, "80": 0.594, "XS": 0.500},
    "12": {"10S": 0.180, "40": 0.406, "STD": 0.375, "80": 0.688, "XS": 0.500},
    "14": {"10S": 0.188, "40": 0.438, "STD": 0.375, "80": 0.750, "XS": 0.500},
    "16": {"10S": 0.188, "40": 0.500, "STD": 0.375, "80": 0.844, "XS": 0.500},
    "18": {"10S": 0.188, "40": 0.562, "STD": 0.375, "80": 0.938, "XS": 0.500},
    "20": {"10S": 0.218, "40": 0.594, "STD": 0.375, "80": 1.031, "XS": 0.500},
    "24": {"10S": 0.250, "40": 0.688, "STD": 0.375, "80": 1.219, "XS": 0.500},
    "30": {"10S": 0.312, "STD": 0.375, "XS": 0.500},
    "36": {"10S": 0.312, "40": 0.750, "STD": 0.375, "XS": 0.500},
}


def asme_b36_10m_pipe_id_in(nps: float | str, schedule: str = "40") -> float:
    """Return exact ASME B36.10M / B36.19M internal diameter (in) = OD - 2*t_wall."""
    raw_k = str(nps).strip().rstrip('"').strip()
    if raw_k in ("1/2", "0.50"):
        key = "0.5"
    elif raw_k in ("3/4", "0.75"):
        key = "0.75"
    elif raw_k in ("1-1/4", "1.25"):
        key = "1.25"
    elif raw_k in ("1-1/2", "1.50"):
        key = "1.5"
    elif raw_k in ("2-1/2", "2.50"):
        key = "2.5"
    else:
        try:
            fv = float(raw_k)
            key = str(int(fv)) if fv.is_integer() else str(fv)
        except ValueError:
            key = raw_k

    if key not in _ASME_PIPE_OD_IN or key not in _ASME_PIPE_WALL_IN:
        raise ValueError(f"Unsupported ASME NPS {nps!r}")

    sch = str(schedule or "40").strip().upper().replace("SCH", "").strip()
    if sch == "40S":
        sch = "STD" if key in ("12", "14", "16", "18", "20", "24") else "40"
    elif sch == "80S":
        sch = "XS"
    walls = _ASME_PIPE_WALL_IN[key]
    if sch not in walls:
        raise ValueError(f"Unsupported schedule {schedule!r} for NPS {key} (available={sorted(walls)})")
    return _ASME_PIPE_OD_IN[key] - 2.0 * walls[sch]


def colebrook_white_friction_factor(
    reynolds: float,
    rel_roughness: float = 0.00015,
) -> float:
    """Compute Darcy-Weisbach friction factor f via exact Colebrook-White iteration."""
    re_val = assert_positive_finite("reynolds", reynolds, allow_zero=False)
    ed = assert_positive_finite("rel_roughness", rel_roughness, allow_zero=True)
    if re_val < 2300.0:
        return 64.0 / re_val
    # Swamee-Jain initial seed followed by fixed-point / Newton refinement
    term = (ed / 3.7) + (5.74 / (re_val**0.9))
    inv_sqrt_f = -2.0 * math.log10(max(1e-16, term))
    for _ in range(15):
        f_cur = 1.0 / (inv_sqrt_f * inv_sqrt_f)
        rhs = -2.0 * math.log10((ed / 3.7) + (2.51 / (re_val * math.sqrt(f_cur))))
        if abs(rhs - inv_sqrt_f) <= 1e-14:
            inv_sqrt_f = rhs
            break
        inv_sqrt_f = rhs
    return 1.0 / (inv_sqrt_f * inv_sqrt_f)


def darcy_weisbach_head_loss_ft(
    flow_gpm: float,
    inner_diameter_in: float,
    length_ft: float,
    *,
    roughness_ft: float = 0.00015,
    kinematic_viscosity_ft2_s: float = 1.08e-5,
    fluid_density_kg_m3: float = 998.0,
    specific_gravity: float = 1.0,
    k_minor: float = 0.0,
) -> dict[str, float]:
    """Compute Darcy-Weisbach pipe velocity, Reynolds, f, head loss (ft), dP (psi), and wall shear (Pa)."""
    gpm = assert_positive_finite("flow_gpm", flow_gpm, allow_zero=True)
    d_in = assert_positive_finite("inner_diameter_in", inner_diameter_in, allow_zero=False)
    l_ft = assert_positive_finite("length_ft", length_ft, allow_zero=True)
    eps_ft = assert_positive_finite("roughness_ft", roughness_ft, allow_zero=True)
    k_m = assert_positive_finite("k_minor", k_minor, allow_zero=True)
    rho = assert_positive_finite("fluid_density_kg_m3", fluid_density_kg_m3, allow_zero=False)
    sg = assert_positive_finite("specific_gravity", specific_gravity, allow_zero=False)

    if gpm == 0.0:
        return {
            "velocity_fps": 0.0,
            "reynolds": 0.0,
            "friction_factor": 0.0,
            "head_loss_ft": 0.0,
            "pressure_drop_psi": 0.0,
            "wall_shear_stress_pa": 0.0,
        }

    v_fps = pipe_velocity_fps(gpm, d_in)
    re_num = reynolds_number(v_fps, d_in, kinematic_viscosity_ft2_s)
    d_ft = d_in / IN_PER_FT
    f_dw = colebrook_white_friction_factor(re_num, eps_ft / d_ft)
    vel_head_ft = (v_fps * v_fps) / (2.0 * 32.174)
    h_loss_ft = (f_dw * (l_ft / d_ft) + k_m) * vel_head_ft
    dp_psi = h_loss_ft * FT_H2O_TO_PSI * sg
    v_m_s = v_fps * 0.3048
    tau_w_pa = 0.125 * f_dw * rho * (v_m_s * v_m_s)
    return {
        "velocity_fps": v_fps,
        "reynolds": re_num,
        "friction_factor": f_dw,
        "head_loss_ft": h_loss_ft,
        "pressure_drop_psi": dp_psi,
        "wall_shear_stress_pa": tau_w_pa,
    }


def stage_parallel_flushing_zones(
    zones: Sequence[dict[str, Any]],
    pump_max_gpm: float,
    pump_max_head_ft: float,
    *,
    header_id_in: float,
    header_length_ft: float = 0.0,
    system_type: str = "closed_loop",
    static_lift_ft: float = 0.0,
    min_flush_fps: float = 5.0,
    max_flush_fps: float = 8.0,
    min_reynolds: float = 4000.0,
) -> dict[str, Any]:
    """Stage parallel hydronic/PCW branches within pump capacity and check header scour velocity.

    Enforces `static_head_ft = 0.0` when `system_type == 'closed_loop'` (preventing
    false static elevation penalties on closed circulation loops!). Flags
    `requires_main_header_bypass_loop = True` if staged branch flow cannot achieve
    `min_flush_fps` inside `header_id_in`.
    """
    q_cap = assert_positive_finite("pump_max_gpm", pump_max_gpm, allow_zero=False)
    h_cap = assert_positive_finite("pump_max_head_ft", pump_max_head_ft, allow_zero=False)
    hdr_id = assert_positive_finite("header_id_in", header_id_in, allow_zero=False)
    hdr_len = assert_positive_finite("header_length_ft", header_length_ft, allow_zero=True)
    v_min = assert_positive_finite("min_flush_fps", min_flush_fps, allow_zero=False)
    v_max = assert_positive_finite("max_flush_fps", max_flush_fps, allow_zero=False)
    if v_max < v_min:
        raise ValueError("max_flush_fps must be >= min_flush_fps")

    sys_norm = str(system_type or "closed_loop").strip().lower()
    eff_static_ft = 0.0 if "closed" in sys_norm else assert_positive_finite("static_lift_ft", static_lift_ft, allow_zero=True)

    gpm_per_fps_coeff = (60.0 * 0.25 * math.pi * IN_PER_FT) / US_GAL_TO_IN3
    header_min_flush_gpm = gpm_per_fps_coeff * (hdr_id * hdr_id) * v_min

    zone_reqs: list[dict[str, Any]] = []
    infeasible_zones: list[str] = []
    for idx, z in enumerate(zones):
        zid = str(z.get("id") or z.get("name") or f"ZONE-{idx + 1}")
        z_id_in = (
            asme_b36_10m_pipe_id_in(z["nps"], z.get("schedule", "40"))
            if "nps" in z and "id_in" not in z
            else assert_positive_finite(f"{zid}.id_in", z["id_in"], allow_zero=False)
        )
        z_len = assert_positive_finite(f"{zid}.length_ft", z.get("length_ft", 100.0), allow_zero=True)
        z_k = assert_positive_finite(f"{zid}.k_minor", z.get("k_minor", 0.0), allow_zero=True)
        target_fps = min(v_max, max(v_min, float(z.get("target_fps", v_min * 1.08))))
        q_req = gpm_per_fps_coeff * (z_id_in * z_id_in) * target_fps

        hyd_z = darcy_weisbach_head_loss_ft(q_req, z_id_in, z_len, k_minor=z_k)
        hyd_hdr = darcy_weisbach_head_loss_ft(q_req, hdr_id, hdr_len)
        solo_head_ft = eff_static_ft + hyd_z["head_loss_ft"] + hyd_hdr["head_loss_ft"]
        re_ok = hyd_z["reynolds"] >= min_reynolds
        feasible_solo = (q_req <= q_cap) and (solo_head_ft <= h_cap) and re_ok
        if not feasible_solo:
            infeasible_zones.append(zid)

        zone_reqs.append(
            {
                "id": zid,
                "id_in": z_id_in,
                "length_ft": z_len,
                "k_minor": z_k,
                "required_gpm": q_req,
                "velocity_fps": hyd_z["velocity_fps"],
                "reynolds": hyd_z["reynolds"],
                "branch_head_loss_ft": hyd_z["head_loss_ft"],
                "solo_total_head_ft": solo_head_ft,
                "feasible_solo": feasible_solo,
            }
        )

    # Greedy FFD stage packing subject to BOTH total flow <= pump_max_gpm AND combined header+branch head <= pump_max_head_ft
    stages: list[dict[str, Any]] = []
    for zr in sorted(zone_reqs, key=lambda r: r["required_gpm"], reverse=True):
        placed = False
        for st in stages:
            cand_q = st["total_gpm"] + zr["required_gpm"]
            if cand_q > q_cap:
                continue
            hdr_loss = darcy_weisbach_head_loss_ft(cand_q, hdr_id, hdr_len)["head_loss_ft"]
            cand_max_branch = max(st["max_branch_head_ft"], zr["branch_head_loss_ft"])
            cand_total_head = eff_static_ft + hdr_loss + cand_max_branch
            if cand_total_head <= h_cap:
                st["zones"].append(zr["id"])
                st["total_gpm"] = cand_q
                st["max_branch_head_ft"] = cand_max_branch
                st["total_head_ft"] = cand_total_head
                placed = True
                break
        if not placed:
            hdr_loss = darcy_weisbach_head_loss_ft(zr["required_gpm"], hdr_id, hdr_len)["head_loss_ft"]
            stages.append(
                {
                    "stage": len(stages) + 1,
                    "zones": [zr["id"]],
                    "total_gpm": zr["required_gpm"],
                    "max_branch_head_ft": zr["branch_head_loss_ft"],
                    "total_head_ft": eff_static_ft + hdr_loss + zr["branch_head_loss_ft"],
                }
            )

    max_stage_gpm = max((s["total_gpm"] for s in stages), default=0.0)
    needs_header_bypass = header_min_flush_gpm > max_stage_gpm + 1e-6
    return {
        "all_zones_feasible": len(infeasible_zones) == 0,
        "infeasible_zones": infeasible_zones,
        "static_head_used_ft": eff_static_ft,
        "header_min_flush_gpm": header_min_flush_gpm,
        "requires_main_header_bypass_loop": needs_header_bypass,
        "header_dedicated_flush_feasible": header_min_flush_gpm <= q_cap,
        "num_stages": len(stages),
        "stages": stages,
        "zone_details": zone_reqs,
    }


def fisher_real_discount_rate(nominal_rate: float, inflation_rate: float) -> float:
    """Convert nominal discount rate and general inflation rate to real discount rate."""
    d_nom = _ensure_finite("nominal_rate", nominal_rate)
    inf_r = _ensure_finite("inflation_rate", inflation_rate)
    if inf_r <= -1.0:
        raise ValueError("inflation_rate must be > -1.0")
    return ((1.0 + d_nom) / (1.0 + inf_r)) - 1.0


def linear_salvage_residual_value(
    replacement_cost: float,
    service_life_years: float,
    age_at_study_end_years: float,
) -> float:
    """Compute NIST 135 linear remaining-service-life salvage value at end of study."""
    cost = assert_positive_finite("replacement_cost", replacement_cost, allow_zero=True)
    life = assert_positive_finite("service_life_years", service_life_years, allow_zero=False)
    age = assert_positive_finite("age_at_study_end_years", age_at_study_end_years, allow_zero=True)
    rem_frac = max(0.0, (life - age) / life)
    return cost * rem_frac


def is_235_smooth(n: int) -> bool:
    """Return True if integer `n >= 1` factors exclusively into primes `2, 3, 5` (FDS FFT Poisson rule)."""
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        return False
    rem = n
    for p in (2, 3, 5):
        while rem % p == 0:
            rem //= p
    return rem == 1


def verify_fds_mesh_and_cfl(
    cell_counts_ijk: tuple[int, int, int],
    dx_dy_dz_m: tuple[float, float, float],
    *,
    max_velocity_m_s: float = 5.0,
    dt_s: float | None = None,
    parent_dx_m: float | None = None,
) -> dict[str, Any]:
    """Verify FDS FFT Poisson `2,3,5`-smooth grid dimensions, multi-mesh integer ratio, and CFL < 1."""
    ni, nj, nk = (int(cell_counts_ijk[0]), int(cell_counts_ijk[1]), int(cell_counts_ijk[2]))
    dx, dy, dz = (
        assert_positive_finite("dx", dx_dy_dz_m[0]),
        assert_positive_finite("dy", dx_dy_dz_m[1]),
        assert_positive_finite("dz", dx_dy_dz_m[2]),
    )
    vmax = assert_positive_finite("max_velocity_m_s", max_velocity_m_s, allow_zero=True)

    fft_j_ok = is_235_smooth(nj)
    fft_k_ok = is_235_smooth(nk)
    aspect_ratio = max(dx, dy, dz) / min(dx, dy, dz)
    min_edge = min(dx, dy, dz)
    cfl_max_dt = (0.8 * min_edge / vmax) if vmax > 0 else math.inf
    cfl_val = (dt_s * vmax / min_edge) if (dt_s is not None and vmax > 0) else 0.0
    cfl_ok = cfl_val < 1.0

    alignment_ok = True
    refinement_compute_factor = 1.0
    if parent_dx_m is not None:
        pdx = assert_positive_finite("parent_dx_m", parent_dx_m)
        ratio = pdx / dx
        nearest_int = round(ratio)
        alignment_ok = nearest_int >= 1 and abs(ratio - nearest_int) <= 1e-6
        # Halving dx in 3D LES multiplies cells by 2^3 = 8 and halves dt -> ~16x compute!
        refinement_compute_factor = ratio**4

    return {
        "total_cells": ni * nj * nk,
        "fft_poisson_jk_smooth": fft_j_ok and fft_k_ok,
        "ijk_smooth_flags": (is_235_smooth(ni), fft_j_ok, fft_k_ok),
        "max_cell_aspect_ratio": aspect_ratio,
        "aspect_ratio_ok": aspect_ratio <= 2.0 + 1e-9,
        "cfl_number": cfl_val,
        "cfl_ok": cfl_ok,
        "recommended_max_dt_s": cfl_max_dt,
        "multimesh_integer_aligned": alignment_ok,
        "refinement_compute_scaling_factor": refinement_compute_factor,
        "valid": fft_j_ok and fft_k_ok and (aspect_ratio <= 2.0 + 1e-9) and cfl_ok and alignment_ok,
    }


def nec_ampacity_derated(
    base_ampacity_90c: float,
    terminal_ampacity_75c: float,
    *,
    temp_derating: float = 1.0,
    bundling_derating: float = 1.0,
    terminal_ampacity_60c: float | None = None,
    terminal_rating_c: int = 75,
) -> float:
    """Compute effective NEC 310.15(B)/(C) + 110.14(C) conductor ampacity."""
    a90 = assert_positive_finite("base_ampacity_90c", base_ampacity_90c)
    a75 = assert_positive_finite("terminal_ampacity_75c", terminal_ampacity_75c)
    ft = assert_positive_finite("temp_derating", temp_derating)
    fb = assert_positive_finite("bundling_derating", bundling_derating)
    derated = a90 * ft * fb
    if terminal_rating_c <= 60:
        cap = (
            assert_positive_finite("terminal_ampacity_60c", terminal_ampacity_60c)
            if terminal_ampacity_60c is not None
            else a75
        )
    elif terminal_rating_c == 75:
        cap = a75
    else:
        cap = a90
    return min(derated, cap)


def nec_proportional_egc_area_cmil(
    base_ungrounded_cmil: float,
    selected_ungrounded_cmil: float,
    base_egc_cmil: float,
) -> float:
    """Compute NEC 250.122(B) proportionally upsized Equipment Grounding Conductor area (cmil)."""
    u_base = assert_positive_finite("base_ungrounded_cmil", base_ungrounded_cmil)
    u_sel = assert_positive_finite("selected_ungrounded_cmil", selected_ungrounded_cmil)
    egc_b = assert_positive_finite("base_egc_cmil", base_egc_cmil)
    if u_sel <= u_base + 1e-9:
        return egc_b
    return egc_b * (u_sel / u_base)


def optimize_nec_circuit_schedule_milp(
    circuits: Sequence[dict[str, Any]],
    catalog: Sequence[dict[str, Any]],
    *,
    max_distinct_sizes: int | None = None,
    voltage_ll: float = 480.0,
    phases: int = 3,
    max_branch_vd_pct: float = 3.0,
    max_total_vd_pct: float = 5.0,
    max_conduit_fill_pct: float = 40.0,
    min_parallel_cmil: float = 105600.0,  # NEC 310.10(G): 1/0 AWG minimum for parallel sets
) -> dict[str, Any]:
    """Two-Stage Action-Masked NEC Circuit Schedule MILP Optimizer (`G=1` -> `O' -> 1`).

    Stage A masks every `(circuit_i, option_j)` against:
    - NEC 310.15 + 110.14(C) derated ampacity >= `1.25 * continuous_amps + noncontinuous_amps`
    - NEC 310.10(G) parallel sets (`>= 2`) permitted ONLY for `>= 1/0 AWG` (`105,600 cmil`)
    - AC effective-impedance `Z_e` voltage drop at `1.0x` operating current (branch & cumulative)
    - NEC Ch. 9 Table 1 conduit fill `<= max_conduit_fill_pct` (40%) if area fields are supplied.
    Stage B solves exact global cost minimization with `max_distinct_sizes` via `solve_discrete_catalog_milp`.
    """
    if not circuits:
        return {"feasible": True, "total_cost": 0.0, "selected_circuits": [], "distinct_sizes": []}
    if not catalog:
        raise ValueError("catalog must be non-empty")

    v_def = assert_positive_finite("voltage_ll", voltage_ll)
    costs_matrix: list[list[float]] = []
    feas_matrix: list[list[bool]] = []
    eval_cache: list[list[dict[str, Any]]] = []

    for c_idx, ckt in enumerate(circuits):
        cid = str(ckt.get("id") or f"CKT-{c_idx + 1}")
        i_op = assert_positive_finite(f"{cid}.load_amps", ckt.get("load_amps", ckt.get("current_a", 0.0)), allow_zero=True)
        if ckt.get("required_amps") is not None:
            i_req = assert_positive_finite(f"{cid}.required_amps", ckt["required_amps"], allow_zero=True)
        elif bool(ckt.get("continuous", True)):
            i_req = 1.25 * i_op
        else:
            i_req = i_op

        len_ft = assert_positive_finite(f"{cid}.length_ft", ckt.get("length_ft", 0.0), allow_zero=True)
        feeder_vd = assert_positive_finite(f"{cid}.feeder_vd_pct", ckt.get("feeder_vd_pct", 0.0), allow_zero=True)
        f_temp = assert_positive_finite(f"{cid}.temp_derating", ckt.get("temp_derating", 1.0))
        f_bund = assert_positive_finite(f"{cid}.bundling_derating", ckt.get("bundling_derating", 1.0))
        term_c = int(ckt.get("terminal_rating_c", 75))
        pf = _ensure_finite(f"{cid}.pf", ckt.get("pf", 0.85))
        ckt_ph = int(ckt.get("phases", phases))
        ckt_v = assert_positive_finite(f"{cid}.voltage_ll", ckt.get("voltage_ll", v_def))
        n_cond_per_set = int(ckt.get("current_carrying_conductors_per_set", 3 if ckt_ph == 3 else 2))
        conduit_area_in2 = ckt.get("conduit_internal_area_in2")

        c_row: list[float] = []
        f_row: list[bool] = []
        d_row: list[dict[str, Any]] = []

        for opt in catalog:
            n_sets = int(opt.get("parallel_sets", 1))
            cmil = float(opt.get("area_cmil", min_parallel_cmil))
            a75 = assert_positive_finite("ampacity_75c", opt.get("ampacity_75c", opt.get("ampacity", 0.0)))
            a90 = float(opt.get("ampacity_90c", a75))
            a60 = opt.get("ampacity_60c")
            per_set_amp = nec_ampacity_derated(
                a90,
                a75,
                temp_derating=f_temp,
                bundling_derating=f_bund,
                terminal_ampacity_60c=float(a60) if a60 is not None else None,
                terminal_rating_c=term_c,
            )
            eff_amp = n_sets * per_set_amp
            parallel_rule_ok = (n_sets == 1) or (cmil >= min_parallel_cmil - 1e-6)
            amp_ok = eff_amp >= i_req - 1e-9

            b_vd = ac_voltage_drop_pct(
                current_a=i_op,
                length_one_way_ft=len_ft,
                r_ohm_per_kft=float(opt["r_ohm_per_kft"]),
                x_ohm_per_kft=float(opt.get("x_ohm_per_kft", 0.0)),
                pf=pf,
                phases=ckt_ph,
                parallel_sets=n_sets,
                system_voltage_v=ckt_v,
            )
            t_vd = feeder_vd + b_vd
            vd_ok = (b_vd <= max_branch_vd_pct + 1e-12) and (t_vd <= max_total_vd_pct + 1e-12)

            fill_pct = 0.0
            fill_ok = True
            if conduit_area_in2 is not None and opt.get("insulated_area_in2") is not None:
                c_area = assert_positive_finite("conduit_internal_area_in2", conduit_area_in2)
                w_area = assert_positive_finite("insulated_area_in2", opt["insulated_area_in2"])
                egc_area = float(opt.get("egc_insulated_area_in2", 0.0))
                total_wire_area = (n_cond_per_set * w_area + egc_area)  # per raceway set
                fill_pct = 100.0 * total_wire_area / c_area
                fill_ok = fill_pct <= max_conduit_fill_pct + 1e-9

            is_feas = parallel_rule_ok and amp_ok and vd_ok and fill_ok
            unit_cost = float(opt.get("unit_cost_per_ft", a75))
            opt_cost = len_ft * float(n_sets) * unit_cost

            c_row.append(opt_cost)
            f_row.append(is_feas)
            d_row.append(
                {
                    "id": cid,
                    "size": str(opt.get("size") or opt.get("gauge") or ""),
                    "parallel_sets": n_sets,
                    "derated_ampacity": eff_amp,
                    "required_amps": i_req,
                    "branch_vd_pct": b_vd,
                    "total_vd_pct": t_vd,
                    "conduit_fill_pct": fill_pct,
                    "cost": opt_cost,
                }
            )

        costs_matrix.append(c_row)
        feas_matrix.append(f_row)
        eval_cache.append(d_row)

    milp_res = solve_discrete_catalog_milp(
        costs_matrix, feas_matrix, max_distinct_options=max_distinct_sizes
    )
    if not milp_res["feasible"]:
        return {**milp_res, "selected_circuits": [], "distinct_sizes": []}

    sel_indices = milp_res["selected_options"]
    sel_circuits = [eval_cache[i][sel_indices[i]] for i in range(len(circuits))]
    distinct_sizes = sorted({c["size"] for c in sel_circuits})
    min_margin = min(
        min(
            c["derated_ampacity"] - c["required_amps"],
            max_branch_vd_pct - c["branch_vd_pct"],
            max_total_vd_pct - c["total_vd_pct"],
        )
        for c in sel_circuits
    )
    return {
        **milp_res,
        "selected_circuits": sel_circuits,
        "distinct_sizes": distinct_sizes,
        "min_margin": min_margin,
    }


def verify_ieee1547_interconnection_matrix(
    settings: dict[str, Any],
    *,
    category: str = "II",
) -> dict[str, Any]:
    """Audit DER protection & Enter-Service settings against IEEE 1547-2018 (catching 2003 legacy traps)."""
    _ = category
    errors: list[str] = []
    warnings_out: list[str] = []

    # Catch classic IEEE 1547-2003 legacy OF1 = 60.5 Hz @ 0.16s error!
    of1_hz = settings.get("of1_hz")
    of1_s = settings.get("of1_time_s")
    if of1_hz is not None and abs(float(of1_hz) - 60.5) <= 0.15 and (of1_s is None or float(of1_s) < 1.0):
        errors.append(
            f"Legacy IEEE 1547-2003 OF1 setting detected ({of1_hz} Hz @ {of1_s}s); "
            "IEEE 1547-2018 Table 18 default OF1 is 61.2 Hz @ 300.0s (and OF2 is 62.0 Hz @ 0.16s)."
        )

    of2_hz = settings.get("of2_hz")
    if of2_hz is not None and not (61.8 <= float(of2_hz) <= 66.0):
        errors.append(f"OF2 frequency {of2_hz} Hz outside IEEE 1547-2018 allowable range [61.8, 66.0] Hz.")

    uf1_hz = settings.get("uf1_hz")
    if uf1_hz is not None and not (50.0 <= float(uf1_hz) <= 59.0):
        errors.append(f"UF1 frequency {uf1_hz} Hz outside IEEE 1547-2018 allowable range [50.0, 59.0] Hz.")

    es_v_min = settings.get("enter_service_v_min_pu")
    if es_v_min is not None and float(es_v_min) < 0.917 - 1e-4:
        errors.append(f"Enter Service min voltage {es_v_min} p.u. < IEEE 1547-2018 minimum 0.917 p.u.")

    es_f_max = settings.get("enter_service_f_max_hz")
    if es_f_max is not None and float(es_f_max) > 60.1 + 1e-4:
        errors.append(f"Enter Service max frequency {es_f_max} Hz > IEEE 1547-2018 default 60.1 Hz.")

    es_delay = settings.get("enter_service_delay_s")
    if es_delay is not None and float(es_delay) < 0.0:
        errors.append("enter_service_delay_s cannot be negative.")
    elif es_delay is not None and float(es_delay) < 300.0 and not settings.get("utility_override_delay"):
        warnings_out.append(f"Enter Service delay {es_delay}s < IEEE 1547-2018 default 300s.")

    ai_s = settings.get("anti_islanding_trip_s")
    if ai_s is not None and float(ai_s) > 2.0 + 1e-6:
        errors.append(f"Anti-islanding clearing time {ai_s}s exceeds IEEE 1547-2018 2.0s maximum.")

    pto_granted = bool(settings.get("pto_recommended", False))
    witness_ok = bool(settings.get("witness_test_passed", True))
    open_punch = int(settings.get("open_punchlist_items", 0) or 0)
    if pto_granted and (not witness_ok or open_punch > 0):
        errors.append(
            f"Premature PTO/backfeed recommended while witness_test_passed={witness_ok} "
            f"and open_punchlist_items={open_punch} (hold PTO until witness test & punch list pass!)."
        )

    return {
        "compliant": len(errors) == 0,
        "errors": errors,
        "warnings": warnings_out,
    }


def parse_ies_lm63_photometry(ies_text: str) -> dict[str, Any]:
    """Parse an IESNA LM-63 `.ies` photometric file (`TILT=NONE` and `TILT=INCLUDE` safe)."""
    lines = [ln.strip() for ln in (ies_text or "").splitlines() if ln.strip()]
    tilt_idx: int | None = None
    keywords: dict[str, str] = {}
    for idx, ln in enumerate(lines):
        if ln.upper().startswith("TILT="):
            tilt_idx = idx
            break
        if ln.startswith("[") and "]" in ln:
            k_end = ln.index("]")
            key = ln[1:k_end].strip()
            val = ln[k_end + 1 :].strip()
            keywords[key] = f"{keywords[key]}; {val}" if key in keywords else val

    if tilt_idx is None:
        raise ValueError("Invalid IES LM-63 file: missing TILT= line")

    tilt_mode = lines[tilt_idx].split("=", 1)[1].strip().upper()
    cursor = tilt_idx + 1
    if tilt_mode == "INCLUDE":
        # Skip lamp-to-luminaire geometry, # tilt angles, angles list, multipliers list
        cursor += 1
        n_tilt = int(float(lines[cursor].split()[0]))
        cursor += 1
        tilt_tokens: list[float] = []
        while len(tilt_tokens) < 2 * n_tilt and cursor < len(lines):
            tilt_tokens.extend(float(x) for x in lines[cursor].split())
            cursor += 1

    nums: list[float] = []
    for ln in lines[cursor:]:
        for tok in ln.replace(",", " ").split():
            nums.append(float(tok))

    if len(nums) < 13:
        raise ValueError("Truncated IES LM-63 numeric header")

    num_lamps = int(nums[0])
    lumens_per_lamp = nums[1]
    candela_mult = nums[2]
    n_vert = int(nums[3])
    n_horiz = int(nums[4])
    photo_type = int(nums[5])
    units_type = int(nums[6])  # 1 = feet, 2 = meters
    width, length, height = nums[7], nums[8], nums[9]
    ballast_factor = nums[10]
    input_watts = nums[12]

    p_idx = 13
    v_angles = nums[p_idx : p_idx + n_vert]
    p_idx += n_vert
    h_angles = nums[p_idx : p_idx + n_horiz]
    p_idx += n_horiz

    scale = candela_mult * ballast_factor
    candela_matrix: list[list[float]] = []
    for _ in range(n_horiz):
        row = [v * scale for v in nums[p_idx : p_idx + n_vert]]
        p_idx += n_vert
        candela_matrix.append(row)

    # Integrate total luminaire flux across vertical zones: Phi = 2*pi * sum(I_avg * (cos(theta1) - cos(theta2)))
    total_lumens_calc = 0.0
    if n_vert >= 2 and candela_matrix:
        avg_v_candela = [
            math.fsum(candela_matrix[h][v] for h in range(n_horiz)) / float(n_horiz)
            for v in range(n_vert)
        ]
        for v in range(n_vert - 1):
            th1 = math.radians(v_angles[v])
            th2 = math.radians(v_angles[v + 1])
            zone_sr = 2.0 * math.pi * (math.cos(th1) - math.cos(th2))
            i_mid = 0.5 * (avg_v_candela[v] + avg_v_candela[v + 1])
            total_lumens_calc += i_mid * zone_sr

    rated_lamp_lumens = (
        total_lumens_calc
        if lumens_per_lamp < 0
        else float(num_lamps) * lumens_per_lamp
    )
    return {
        "keywords": keywords,
        "tilt_mode": tilt_mode,
        "absolute_photometry": lumens_per_lamp < 0,
        "num_lamps": num_lamps,
        "lumens_per_lamp": lumens_per_lamp,
        "candela_multiplier": candela_mult,
        "ballast_factor": ballast_factor,
        "input_watts": input_watts,
        "photometric_type": photo_type,
        "units": "feet" if units_type == 1 else "meters",
        "dimensions": (width, length, height),
        "vertical_angles_deg": v_angles,
        "horizontal_angles_deg": h_angles,
        "candela_matrix_cd": candela_matrix,
        "integrated_luminaire_lumens": total_lumens_calc,
        "rated_total_lumens": rated_lamp_lumens,
        "efficacy_lm_per_w": (total_lumens_calc / input_watts) if input_watts > 0 else 0.0,
    }


def zonal_cavity_illuminance_fc(
    room_length_ft: float,
    room_width_ft: float,
     luminaire_mount_height_ft: float,
    workplane_height_ft: float,
    *,
    num_luminaires: int,
    lumens_per_luminaire: float,
    cu: float,
    llf: float = 0.85,
    watts_per_luminaire: float = 0.0,
) -> dict[str, float]:
    """Compute IES Zonal Cavity RCR (using `h_rc = h_mount - h_workplane`), average fc, and LPD (W/ft^2)."""
    L = assert_positive_finite("room_length_ft", room_length_ft)
    W = assert_positive_finite("room_width_ft", room_width_ft)
    hm = assert_positive_finite("luminaire_mount_height_ft", luminaire_mount_height_ft)
    hw = assert_positive_finite("workplane_height_ft", workplane_height_ft, allow_zero=True)
    if hm <= hw:
        raise ValueError(f"luminaire_mount_height_ft ({hm}) must exceed workplane_height_ft ({hw})")
    h_rc = hm - hw
    area_ft2 = L * W
    rcr = 5.0 * h_rc * (L + W) / area_ft2
    avg_fc = (float(num_luminaires) * lumens_per_luminaire * cu * llf) / area_ft2
    lpd_w_ft2 = (float(num_luminaires) * watts_per_luminaire) / area_ft2
    return {
        "area_ft2": area_ft2,
        "cavity_height_ft": h_rc,
        "room_cavity_ratio": rcr,
        "average_illuminance_fc": avg_fc,
        "lpd_w_per_ft2": lpd_w_ft2,
    }


def elastic_bolt_group_max_shear_kip(
    bolts_xy_in: Sequence[tuple[float, float]],
    vx_kip: float,
    vy_kip: float,
    load_point_xy_in: tuple[float, float],
) -> dict[str, Any]:
    """Compute AISC 360 elastic eccentric bolt group direct + torsional resultant shear forces (kip)."""
    if not bolts_xy_in:
        raise ValueError("bolts_xy_in must be non-empty")
    n = len(bolts_xy_in)
    cx = math.fsum(float(p[0]) for p in bolts_xy_in) / n
    cy = math.fsum(float(p[1]) for p in bolts_xy_in) / n
    j_in2 = math.fsum((float(p[0]) - cx) ** 2 + (float(p[1]) - cy) ** 2 for p in bolts_xy_in)

    rx_load = float(load_point_xy_in[0]) - cx
    ry_load = float(load_point_xy_in[1]) - cy
    # Moment M_z = r_x * V_y - r_y * V_x (kip-in)
    mz_kip_in = rx_load * float(vy_kip) - ry_load * float(vx_kip)

    bolt_forces: list[dict[str, float]] = []
    max_r = 0.0
    for bx, by in bolts_xy_in:
        dx = float(bx) - cx
        dy = float(by) - cy
        fx_d = float(vx_kip) / n
        fy_d = float(vy_kip) / n
        if j_in2 > 1e-12:
            fx_m = -mz_kip_in * dy / j_in2
            fy_m = mz_kip_in * dx / j_in2
        else:
            fx_m, fy_m = 0.0, 0.0
        fx = fx_d + fx_m
        fy = fy_d + fy_m
        res = math.hypot(fx, fy)
        if res > max_r:
            max_r = res
        bolt_forces.append({"x_in": float(bx), "y_in": float(by), "rx_kip": fx, "ry_kip": fy, "resultant_kip": res})

    return {
        "centroid_xy_in": (cx, cy),
        "polar_j_in2": j_in2,
        "torsion_moment_kip_in": mz_kip_in,
        "max_bolt_shear_kip": max_r,
        "bolts": bolt_forces,
    }


def aisc_tension_splice_checks(
    gross_width_in: float,
    thickness_in: float,
    bolt_dia_in: float,
    num_bolts_per_line: int,
    *,
    fy_ksi: float = 36.0,
    fu_ksi: float = 58.0,
    shear_lag_u: float = 1.0,
    edge_dist_in: float | None = None,
    spacing_in: float | None = None,
    num_lines: int = 1,
) -> dict[str, Any]:
    """Compute AISC 360 LRFD tension yielding, net-section rupture (`d_bolt + 1/8 in`), and bearing/tearout."""
    wg = assert_positive_finite("gross_width_in", gross_width_in)
    t = assert_positive_finite("thickness_in", thickness_in)
    db = assert_positive_finite("bolt_dia_in", bolt_dia_in)
    nb_line = max(1, int(num_bolts_per_line))
    n_lines = max(1, int(num_lines))
    fy = assert_positive_finite("fy_ksi", fy_ksi)
    fu = assert_positive_finite("fu_ksi", fu_ksi)
    u_fac = assert_positive_finite("shear_lag_u", shear_lag_u)

    ag_in2 = wg * t
    # AISC 360 Table J3.3 standard hole = d + 1/16 in (for d < 1 in) or d + 1/8 in (for d >= 1 in),
    # PLUS §B4.3b +1/16 in net-area allowance!
    std_hole_in = db + (0.0625 if db < 1.0 else 0.125)
    net_hole_width_in = std_hole_in + 0.0625
    an_in2 = max(0.0, (wg - float(nb_line) * net_hole_width_in) * t)
    ae_in2 = u_fac * an_in2

    phi_ty_kip = 0.90 * fy * ag_in2
    phi_tr_kip = 0.75 * fu * ae_in2

    phi_bearing_kip: float | None = None
    if edge_dist_in is not None:
        le = assert_positive_finite("edge_dist_in", edge_dist_in)
        # §J3.10 clear distance uses physical hole diameter `std_hole_in` (WITHOUT the extra +1/16 net allowance!)
        lc_edge = max(0.0, le - 0.5 * std_hole_in)
        rn_edge = min(1.2 * lc_edge * t * fu, 2.4 * db * t * fu)
        rn_total = float(nb_line) * rn_edge
        if n_lines > 1 and spacing_in is not None:
            sp = assert_positive_finite("spacing_in", spacing_in)
            lc_int = max(0.0, sp - std_hole_in)
            rn_int = min(1.2 * lc_int * t * fu, 2.4 * db * t * fu)
            rn_total += float(nb_line * (n_lines - 1)) * rn_int
        phi_bearing_kip = 0.75 * rn_total

    governing = min(
        x for x in (phi_ty_kip, phi_tr_kip, phi_bearing_kip) if x is not None
    )
    return {
        "ag_in2": ag_in2,
        "an_in2": an_in2,
        "ae_in2": ae_in2,
        "std_hole_dia_in": std_hole_in,
        "net_deduction_width_in": net_hole_width_in,
        "phi_pn_yield_kip": phi_ty_kip,
        "phi_pn_rupture_kip": phi_tr_kip,
        "phi_rn_bearing_kip": phi_bearing_kip,
        "governing_capacity_kip": governing,
    }


def verify_shoring_wall_stability(
    excavation_depth_ft: float,
    embedment_depth_ft: float,
    gamma_total_pcf: float,
    phi_deg: float,
    *,
    water_table_depth_ft: float | None = None,
    surcharge_psf: float = 0.0,
    min_fos: float = 1.5,
    gamma_water_pcf: float = 62.4,
) -> dict[str, Any]:
    """Check cantilever/toe shoring stability including UNREDUCED hydrostatic water pressure (`62.4 pcf`)."""
    H = assert_positive_finite("excavation_depth_ft", excavation_depth_ft)
    D = assert_positive_finite("embedment_depth_ft", embedment_depth_ft)
    gamma = assert_positive_finite("gamma_total_pcf", gamma_total_pcf)
    phi_r = math.radians(assert_positive_finite("phi_deg", phi_deg, allow_zero=True))
    q_s = assert_positive_finite("surcharge_psf", surcharge_psf, allow_zero=True)
    gw = assert_positive_finite("gamma_water_pcf", gamma_water_pcf)

    ka = (1.0 - math.sin(phi_r)) / (1.0 + math.sin(phi_r))
    kp = (1.0 + math.sin(phi_r)) / (1.0 - math.sin(phi_r)) if phi_r < math.pi / 2 else 1.0
    total_z = H + D
    zw = total_z if water_table_depth_ft is None else max(0.0, min(total_z, float(water_table_depth_ft)))
    gamma_sub = max(10.0, gamma - gw)

    # Numerical integration (200 slices) of effective horizontal active stress + FULL hydrostatic water pressure
    # vs passive toe resistance on dredge side over y in [0, H + D], taking moments about toe y = H + D
    n_slices = 200
    dz = total_z / n_slices
    active_force_plf = 0.0
    overturning_moment_ft_lbf = 0.0
    passive_force_plf = 0.0
    resisting_moment_ft_lbf = 0.0

    for i in range(n_slices):
        z = (i + 0.5) * dz
        arm_to_toe = total_z - z
        sigma_v_eff = (gamma * z) if z <= zw else (gamma * zw + gamma_sub * (z - zw))
        u_water_active = 0.0 if z <= zw else gw * (z - zw)
        pa = ka * (sigma_v_eff + q_s) + u_water_active
        df_a = pa * dz
        active_force_plf += df_a
        overturning_moment_ft_lbf += df_a * arm_to_toe

        if z > H:
            z_dredge = z - H
            # Assuming dewatered excavation at H (`zw_dredge = 0`) or hydrostatic balance below dredge
            pp_eff = kp * (gamma_sub if water_table_depth_ft is not None and water_table_depth_ft <= H else gamma) * z_dredge
            u_water_passive = gw * z_dredge if (water_table_depth_ft is not None and water_table_depth_ft <= H) else 0.0
            df_p = (pp_eff + u_water_passive) * dz
            passive_force_plf += df_p
            resisting_moment_ft_lbf += df_p * arm_to_toe

    fos_moment = (
        resisting_moment_ft_lbf / overturning_moment_ft_lbf
        if overturning_moment_ft_lbf > 0
        else math.inf
    )
    return {
        "ka": ka,
        "kp": kp,
        "active_force_plf": active_force_plf,
        "passive_force_plf": passive_force_plf,
        "overturning_moment_lb_ft_per_ft": overturning_moment_ft_lbf,
        "resisting_moment_lb_ft_per_ft": resisting_moment_ft_lbf,
        "fos_passive_moment": fos_moment,
        "passes": fos_moment >= min_fos - 1e-9,
    }


def verify_compaction_lots(
    lots: Sequence[dict[str, Any]],
    *,
    min_rel_compaction_pct: float = 95.0,
    moisture_tol_minus_pct: float = 2.0,
    moisture_tol_plus_pct: float = 2.0,
) -> dict[str, Any]:
    """Evaluate ASTM D1557/D698 (+ optional ASTM D4718 oversize rock correction) compaction compliance."""
    evaluated: list[dict[str, Any]] = []
    failing_ids: list[str] = []

    for idx, lot in enumerate(lots):
        lid = str(lot.get("id") or f"LOT-{idx + 1}")
        w_pct = float(lot["moisture_pct"])
        if "dry_density_pcf" in lot and lot["dry_density_pcf"] is not None:
            gamma_d = float(lot["dry_density_pcf"])
        else:
            gamma_wet = float(lot["wet_density_pcf"])
            gamma_d = gamma_wet / (1.0 + w_pct / 100.0)

        mdd = float(lot["max_dry_density_pcf"])
        omc = float(lot["opt_moisture_pct"])

        # Optional ASTM D4718 oversize gravel correction (`oversize_frac`, `oversize_specific_gravity`)
        pc = float(lot.get("oversize_fraction", 0.0) or 0.0)
        if pc > 0.0:
            gm = float(lot.get("oversize_specific_gravity", 2.65))
            mdd = 1.0 / ((1.0 - pc) / mdd + pc / (0.90 * gm * 62.4))

        rc_pct = 100.0 * gamma_d / mdd
        rc_ok = rc_pct >= min_rel_compaction_pct - 1e-9
        w_ok = (omc - moisture_tol_minus_pct - 1e-9) <= w_pct <= (omc + moisture_tol_plus_pct + 1e-9)
        lot_ok = rc_ok and w_ok
        if not lot_ok:
            failing_ids.append(lid)
        evaluated.append(
            {
                "id": lid,
                "dry_density_pcf": gamma_d,
                "corrected_mdd_pcf": mdd,
                "relative_compaction_pct": rc_pct,
                "moisture_offset_pct": w_pct - omc,
                "rc_ok": rc_ok,
                "moisture_ok": w_ok,
                "passes": lot_ok,
            }
        )

    return {
        "all_pass": len(failing_ids) == 0,
        "failing_lots": failing_ids,
        "lots": evaluated,
    }


def audit_ifc_3d_clashes(
    ifc_path: str,
    *,
    tolerance_m: float = 0.002,
    mep_tolerance_m: float = 0.005,
    max_samples: int = 20,
) -> dict[str, Any]:
    """Run deterministic 3D clash inspection on an IFC file via `ifcopenshell.geom.tree()`.

    Checks both MEP (`IfcDistributionElement`) vs. Building (`IfcBuildingElement`) hard
    intersections and MEP-vs-MEP overlaps, returning element-pair names so solvers can
    repair every clash before promoting a staged `.ifc` into `output/`.
    """
    import ifcopenshell  # type: ignore
    import ifcopenshell.geom  # type: ignore

    ifc = ifcopenshell.open(str(ifc_path))
    settings = ifcopenshell.geom.settings()
    try:
        settings.set("use-world-coords", True)
    except Exception:
        settings.set(settings.USE_WORLD_COORDS, True)

    tree = ifcopenshell.geom.tree()
    iterator = ifcopenshell.geom.iterator(settings, ifc)
    geom_count = 0
    if iterator.initialize():
        while True:
            tree.add_element(iterator.get_native())
            geom_count += 1
            if not iterator.next():
                break

    def _pair_names(c_obj: Any) -> tuple[str, str]:
        ea = getattr(c_obj, "a", None)
        eb = getattr(c_obj, "b", None)
        na = getattr(ea, "Name", None) or getattr(ea, "GlobalId", None) or str(ea)
        nb = getattr(eb, "Name", None) or getattr(eb, "GlobalId", None) or str(eb)
        return str(na), str(nb)

    flow_elems = list(ifc.by_type("IfcDistributionElement"))
    bldg_elems = list(ifc.by_type("IfcBuildingElement"))

    mep_vs_bldg: list[tuple[str, str]] = []
    if flow_elems and bldg_elems and geom_count >= 2:
        raw_mb = tree.clash_intersection_many(
            flow_elems, bldg_elems, tolerance=float(tolerance_m), check_all=True
        )
        mep_vs_bldg = [_pair_names(c) for c in list(raw_mb)]

    mep_vs_mep: list[tuple[str, str]] = []
    if len(flow_elems) >= 2 and geom_count >= 2:
        raw_mm = tree.clash_intersection_many(
            flow_elems, flow_elems, tolerance=float(mep_tolerance_m), check_all=True
        )
        mep_vs_mep = [_pair_names(c) for c in list(raw_mm)]

    return {
        "ok": len(mep_vs_bldg) == 0 and len(mep_vs_mep) == 0,
        "geometry_elements": geom_count,
        "mep_vs_building_count": len(mep_vs_bldg),
        "mep_vs_mep_count": len(mep_vs_mep),
        "mep_vs_building_samples": mep_vs_bldg[:max_samples],
        "mep_vs_mep_samples": mep_vs_mep[:max_samples],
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
    "add_ifc_extruded_box",
    "aisc_tension_splice_checks",
    "audit_ifc_3d_clashes",
    "asce7_seismic_diaphragm_fpx",
    "asme_b36_10m_pipe_id_in",
    "assert_positive_finite",
    "beam_deflection_simply_supported_in",
    "broad_crested_weir_flow",
    "c_to_f",
    "check_span_deflection_limit",
    "colebrook_white_friction_factor",
    "compute_nist135_lcc",
    "cooling_tower_balance",
    "create_ifc4_project_skeleton",
    "cumulative_voltage_drop_pct",
    "darcy_weisbach_head_loss_ft",
    "elastic_bolt_group_max_shear_kip",
    "enforce_lv_schedule_g1_compliance",
    "extract_ifc_world_aabbs",
    "f_to_c",
    "fds_characteristic_fire_diameter",
    "fisher_real_discount_rate",
    "ieee1547_fast_track_screen",
    "inspect_dxf_drawing",
    "inspect_tabular_schemas",
    "inspect_xlsx_workbook",
    "is_235_smooth",
    "linear_salvage_residual_value",
    "nec_ampacity_derated",
    "nec_proportional_egc_area_cmil",
    "neher_mcgrath_ampacity_scale",
    "optimize_nec_circuit_schedule_milp",
    "parse_ies_lm63_photometry",
    "pipe_velocity_fps",
    "probe_available_libraries",
    "recalculate_xlsx_via_soffice",
    "required_weir_head",
    "reynolds_number",
    "sdi_flexibility_factor_from_g_prime",
    "solve_discrete_catalog_milp",
    "solve_sparse_or_dense_linear",
    "spv_factor",
    "stage_parallel_flushing_zones",
    "sync_dual_filesystem_paths",
    "terzaghi_1d_consolidation_settlement",
    "terzaghi_1d_consolidation_settlement_in",
    "upv_factor",
    "upv_star_factor",
    "verify_boxes_setbacks_and_clashes",
    "verify_compaction_lots",
    "verify_diaphragm_equilibrium_and_load_factors",
    "verify_fds_mesh_and_cfl",
    "verify_ieee1547_interconnection_matrix",
    "verify_shoring_wall_stability",
    "zonal_cavity_illuminance_fc",
]
