"""Cross-cutting mathematical invariants, network conservation, DAG/CPM, and V&V checks (X-01..X-15).

Pure-Python (stdlib + optional numpy/scipy) task-agnostic verification library.
Auto-deployed into `/tmp/_vanguard/vanguard_invariants.py` alongside `eng_toolkit.py`.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

# ---------------------------------------------------------------------------
# X-01: SI Exponent-Vector Dimensional Algebra (NIST SP 811)
# Vector order: [L (m), M (kg), T (s), I (A), Theta (K), N (mol), J (cd)]
# ---------------------------------------------------------------------------
_SI_BASE_UNITS: dict[str, tuple[float, tuple[float, ...]]] = {
    "1": (1.0, (0, 0, 0, 0, 0, 0, 0)),
    "rad": (1.0, (0, 0, 0, 0, 0, 0, 0)),
    "m": (1.0, (1, 0, 0, 0, 0, 0, 0)),
    "mm": (1e-3, (1, 0, 0, 0, 0, 0, 0)),
    "cm": (1e-2, (1, 0, 0, 0, 0, 0, 0)),
    "km": (1e3, (1, 0, 0, 0, 0, 0, 0)),
    "ft": (0.3048, (1, 0, 0, 0, 0, 0, 0)),
    "in": (0.0254, (1, 0, 0, 0, 0, 0, 0)),
    "kg": (1.0, (0, 1, 0, 0, 0, 0, 0)),
    "g": (1e-3, (0, 1, 0, 0, 0, 0, 0)),
    "lb": (0.45359237, (0, 1, 0, 0, 0, 0, 0)),
    "s": (1.0, (0, 0, 1, 0, 0, 0, 0)),
    "min": (60.0, (0, 0, 1, 0, 0, 0, 0)),
    "h": (3600.0, (0, 0, 1, 0, 0, 0, 0)),
    "hr": (3600.0, (0, 0, 1, 0, 0, 0, 0)),
    "A": (1.0, (0, 0, 0, 1, 0, 0, 0)),
    "K": (1.0, (0, 0, 0, 0, 1, 0, 0)),
    "mol": (1.0, (0, 0, 0, 0, 0, 1, 0)),
    "cd": (1.0, (0, 0, 0, 0, 0, 0, 1)),
    "N": (1.0, (1, 1, -2, 0, 0, 0, 0)),
    "kN": (1e3, (1, 1, -2, 0, 0, 0, 0)),
    "lbf": (4.4482216152605, (1, 1, -2, 0, 0, 0, 0)),
    "kip": (4448.2216152605, (1, 1, -2, 0, 0, 0, 0)),
    "Pa": (1.0, (-1, 1, -2, 0, 0, 0, 0)),
    "kPa": (1e3, (-1, 1, -2, 0, 0, 0, 0)),
    "MPa": (1e6, (-1, 1, -2, 0, 0, 0, 0)),
    "GPa": (1e9, (-1, 1, -2, 0, 0, 0, 0)),
    "bar": (1e5, (-1, 1, -2, 0, 0, 0, 0)),
    "psi": (6894.757293168, (-1, 1, -2, 0, 0, 0, 0)),
    "ksi": (6894757.293168, (-1, 1, -2, 0, 0, 0, 0)),
    "psf": (47.88025898033584, (-1, 1, -2, 0, 0, 0, 0)),
    "J": (1.0, (2, 1, -2, 0, 0, 0, 0)),
    "kJ": (1e3, (2, 1, -2, 0, 0, 0, 0)),
    "MJ": (1e6, (2, 1, -2, 0, 0, 0, 0)),
    "BTU": (1055.05585262, (2, 1, -2, 0, 0, 0, 0)),
    "Wh": (3600.0, (2, 1, -2, 0, 0, 0, 0)),
    "kWh": (3.6e6, (2, 1, -2, 0, 0, 0, 0)),
    "W": (1.0, (2, 1, -3, 0, 0, 0, 0)),
    "kW": (1e3, (2, 1, -3, 0, 0, 0, 0)),
    "MW": (1e6, (2, 1, -3, 0, 0, 0, 0)),
    "hp": (745.6998715822702, (2, 1, -3, 0, 0, 0, 0)),
    "V": (1.0, (2, 1, -3, -1, 0, 0, 0)),
    "kV": (1e3, (2, 1, -3, -1, 0, 0, 0)),
    "ohm": (1.0, (2, 1, -3, -2, 0, 0, 0)),
    "Hz": (1.0, (0, 0, -1, 0, 0, 0, 0)),
    "m2": (1.0, (2, 0, 0, 0, 0, 0, 0)),
    "m3": (1.0, (3, 0, 0, 0, 0, 0, 0)),
    "L": (1e-3, (3, 0, 0, 0, 0, 0, 0)),
    "gal": (0.003785411784, (3, 0, 0, 0, 0, 0, 0)),
}


def check_dimensional_consistency(
    lhs_units: Mapping[str, float],
    rhs_units: Mapping[str, float],
    *,
    operation: str = "eq",
) -> dict[str, Any]:
    """Verify SI 7-base dimensional exponent equality or transcendental dimensionlessness (X-01).

    Each side maps unit symbols (e.g. ``{"kPa": 1, "m": 2}``) to their exponent.
    For ``operation="transcendental"``, checks that ``lhs_units`` is dimensionless (all zeros).
    """
    def _vec(spec: Mapping[str, float]) -> tuple[float, tuple[float, ...]]:
        scale = 1.0
        exp = [0.0] * 7
        for sym, p in spec.items():
            if sym not in _SI_BASE_UNITS:
                raise ValueError(f"Unknown unit symbol: {sym!r}")
            s_u, e_u = _SI_BASE_UNITS[sym]
            scale *= s_u ** float(p)
            for idx in range(7):
                exp[idx] += e_u[idx] * float(p)
        return scale, tuple(round(v, 9) for v in exp)

    s_lhs, e_lhs = _vec(lhs_units)
    if operation == "transcendental":
        passed = all(abs(v) < 1e-9 for v in e_lhs)
        return {
            "passed": passed,
            "operation": operation,
            "lhs_exponents": e_lhs,
            "lhs_si_scale": s_lhs,
            "message": "OK (dimensionless)" if passed else f"Transcendental argument is not dimensionless: {e_lhs}",
        }

    s_rhs, e_rhs = _vec(rhs_units)
    diff = tuple(round(a - b, 9) for a, b in zip(e_lhs, e_rhs))
    passed = all(abs(d) < 1e-9 for d in diff)
    return {
        "passed": passed,
        "operation": operation,
        "lhs_exponents": e_lhs,
        "rhs_exponents": e_rhs,
        "exponent_diff": diff,
        "scale_ratio_lhs_over_rhs": s_lhs / s_rhs if s_rhs else math.nan,
        "message": "OK" if passed else f"Dimensional mismatch [L,M,T,I,Th,N,J] diff={diff}",
    }


# ---------------------------------------------------------------------------
# X-02 & X-03: 10^(3k) Prefix-Slip & US-vs-SI Constant-Slip Diagnostics
# ---------------------------------------------------------------------------
_CANONICAL_UNIT_FACTORS: dict[str, float] = {
    "ft_to_m": 0.3048,
    "in_to_mm": 25.4,
    "lb_to_kg": 0.45359237,
    "lbf_to_N": 4.4482216,
    "psi_to_kPa": 6.8947573,
    "BTU_per_Wh": 3.4121416,
    "g_SI": 9.80665,
    "g_US": 32.17405,
    "deltaF_per_deltaC": 1.8,
    "ft3_per_cy": 27.0,
    "in3_per_ft3": 1728.0,
    "fc_to_lux": 10.76391,
    "kW_per_ton": 3.5168525,
}


def detect_prefix_or_unit_slip(
    observed: float,
    reference: float,
    *,
    log_tol: float = 0.05,
    factor_rel_tol: float = 0.02,
) -> dict[str, Any]:
    """Detect 10^(3k) SI prefix slips (X-02) and canonical US<->SI factor slips (X-03)."""
    if not (math.isfinite(observed) and math.isfinite(reference)):
        return {"slip_detected": False, "kind": "non_finite", "ratio": math.nan}
    if observed == 0.0 or reference == 0.0:
        return {"slip_detected": False, "kind": "zero_value", "ratio": math.nan}

    ratio = abs(observed) / abs(reference)
    rel_err = abs(observed - reference) / abs(reference)
    if rel_err <= 0.05:
        return {"slip_detected": False, "kind": "match", "ratio": ratio, "rel_err": rel_err}

    # Check sign inversion first
    if abs(observed + reference) / abs(reference) <= 0.01:
        return {"slip_detected": True, "kind": "SIGN_INVERSION", "ratio": -ratio, "rel_err": rel_err}

    # Check percent vs decimal (100x)
    for k100, label in ((100.0, "SCALE_100X_HIGH"), (0.01, "SCALE_100X_LOW")):
        if abs(ratio - k100) / k100 <= factor_rel_tol:
            return {"slip_detected": True, "kind": label, "ratio": ratio, "rel_err": rel_err}

    # X-02: 10^(3k) prefix slip
    log_r = math.log10(ratio)
    for k in (-3, -2, -1, 1, 2, 3):
        if abs(log_r - 3 * k) <= log_tol:
            return {
                "slip_detected": True,
                "kind": "PREFIX_SLIP_SUSPECT",
                "power_of_10": 3 * k,
                "ratio": ratio,
                "rel_err": rel_err,
            }

    # X-03: US<->SI canonical factor slip
    best_name = None
    best_err = float("inf")
    for name, c in _CANONICAL_UNIT_FACTORS.items():
        for tag, val in ((name, c), (f"inv_{name}", 1.0 / c)):
            err = abs(ratio - val) / val
            if err <= factor_rel_tol and err < best_err:
                best_err = err
                best_name = tag
    if best_name is not None:
        return {
            "slip_detected": True,
            "kind": "UNIT_FACTOR_SLIP_SUSPECT",
            "matched_factor": best_name,
            "factor_rel_err": best_err,
            "ratio": ratio,
            "rel_err": rel_err,
        }

    return {"slip_detected": False, "kind": "none", "ratio": ratio, "rel_err": rel_err}


# ---------------------------------------------------------------------------
# X-04 & X-05: Hybrid Sig-Fig & Rel/Abs Cross-File Numerical Reconciliation
# ---------------------------------------------------------------------------
def _infer_decimal_places(raw: str | float | int) -> int | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip().replace(",", "").replace("$", "").replace("%", "").strip()
    if not s or "e" in s.lower():
        return None
    if "." in s:
        frac = s.split(".", 1)[1]
        digits = "".join(ch for ch in frac if ch.isdigit())
        return len(digits)
    return 0


def reconcile_scalar_pair(
    val_a: float | str,
    val_b: float | str,
    *,
    rel_tol: float = 1e-4,
    abs_tol: float = 1e-9,
    decimals_a: int | None = None,
    decimals_b: int | None = None,
) -> dict[str, Any]:
    """Reconcile two reported engineering numbers accounting for rounding precision (X-04, X-05)."""
    def _parse(v: float | str) -> tuple[float, bool]:
        if isinstance(v, str):
            s = v.strip()
            is_pct = s.endswith("%")
            cleaned = s.replace(",", "").replace("$", "").rstrip("%").strip()
            return float(cleaned), is_pct
        return float(v), False

    xa, pct_a = _parse(val_a)
    xb, pct_b = _parse(val_b)
    if pct_a and not pct_b:
        xa_cmp, xb_cmp = xa / 100.0, xb
    elif pct_b and not pct_a:
        xa_cmp, xb_cmp = xa, xb / 100.0
    else:
        xa_cmp, xb_cmp = xa, xb

    da = decimals_a if decimals_a is not None else _infer_decimal_places(val_a)
    db = decimals_b if decimals_b is not None else _infer_decimal_places(val_b)
    round_tol = (0.5 * (10.0 ** (-da)) if da is not None else 0.0) + (
        0.5 * (10.0 ** (-db)) if db is not None else 0.0
    )
    if pct_a ^ pct_b:
        round_tol *= 0.01

    tol = max(rel_tol * max(abs(xa_cmp), abs(xb_cmp)), abs_tol, round_tol)
    diff = abs(xa_cmp - xb_cmp)
    passed = diff <= tol
    diag = None if passed else detect_prefix_or_unit_slip(xa_cmp, xb_cmp)
    return {
        "passed": passed,
        "val_a": xa_cmp,
        "val_b": xb_cmp,
        "abs_diff": diff,
        "tolerance": tol,
        "diagnostic": diag,
    }


# ---------------------------------------------------------------------------
# X-06: Directed-Graph Incidence Conservation (A * q = b)
# ---------------------------------------------------------------------------
def verify_network_conservation(
    nodes: Sequence[str],
    edges: Sequence[tuple[str, str, float]],
    external_injections: Mapping[str, float],
    *,
    slack_nodes: Sequence[str] = (),
    tol: float = 1e-6,
) -> dict[str, Any]:
    """Verify nodal flow/mass/energy/power conservation A*q = b on a directed graph (X-06).

    Each edge is ``(tail, head, flow)`` where positive flow leaves ``tail`` and enters ``head``.
    ``external_injections[n]`` is net external outflow (+) or inflow (-) at node ``n`` so that
    ``inflow - outflow = external_injections[n]`` (i.e. A*q = b).
    """
    slack_set = set(slack_nodes)
    net_in: dict[str, float] = {n: 0.0 for n in nodes}
    max_edge_mag = 0.0
    for u, v, q in edges:
        if u not in net_in or v not in net_in:
            raise ValueError(f"Edge ({u!r}, {v!r}) references unknown node")
        qf = float(q)
        net_in[u] -= qf
        net_in[v] += qf
        max_edge_mag = max(max_edge_mag, abs(qf))

    residuals: dict[str, float] = {}
    max_res = 0.0
    max_b = 0.0
    for n in nodes:
        b_i = float(external_injections.get(n, 0.0))
        max_b = max(max_b, abs(b_i))
        if n in slack_set:
            continue
        r_i = net_in[n] - b_i
        residuals[n] = r_i
        max_res = max(max_res, abs(r_i))

    denom = max(max_b, max_edge_mag, 1e-12)
    rel_res = max_res / denom

    sum_b = sum(float(external_injections.get(n, 0.0)) for n in nodes)
    sum_abs_b = sum(abs(float(external_injections.get(n, 0.0))) for n in nodes)
    global_rel = 0.0 if slack_set else abs(sum_b) / max(sum_abs_b, 1e-12)

    passed = (rel_res <= tol) and (global_rel <= tol)
    return {
        "passed": passed,
        "max_abs_residual": max_res,
        "relative_residual": rel_res,
        "global_balance_residual": sum_b,
        "global_relative_residual": global_rel,
        "node_residuals": residuals,
    }


# ---------------------------------------------------------------------------
# X-07: Kirchhoff Loop / Cycle-Basis Conservation (C * dPhi = 0)
# ---------------------------------------------------------------------------
def verify_kirchhoff_loops(
    edges: Sequence[tuple[str, str, float]],
    *,
    tol: float = 1e-5,
) -> dict[str, Any]:
    """Verify that oriented potential drops sum to zero around every fundamental cycle (X-07).

    Each edge is ``(u, v, delta_phi)`` where ``delta_phi = phi(u) - phi(v)``.
    Uses a spanning-tree fundamental cycle basis without requiring external graph libraries.
    """
    adj: dict[str, list[tuple[str, float, int]]] = defaultdict(list)
    for idx, (u, v, dp) in enumerate(edges):
        dpf = float(dp)
        adj[u].append((v, dpf, idx))
        adj[v].append((u, -dpf, idx))

    visited: set[str] = set()
    phi: dict[str, float] = {}
    loop_residuals: list[dict[str, Any]] = []
    max_dp = max((abs(float(e[2])) for e in edges), default=0.0)

    for start in list(adj.keys()):
        if start in visited:
            continue
        visited.add(start)
        phi[start] = 0.0
        queue: deque[str] = deque([start])
        tree_edges: set[int] = set()
        while queue:
            curr = queue.popleft()
            for nxt, dp, eidx in adj[curr]:
                if nxt not in visited:
                    visited.add(nxt)
                    phi[nxt] = phi[curr] - dp
                    tree_edges.add(eidx)
                    queue.append(nxt)
                elif eidx not in tree_edges:
                    # Chord edge forms a fundamental cycle
                    tree_edges.add(eidx)
                    res = (phi[curr] - phi[nxt]) - dp
                    loop_residuals.append(
                        {"chord_edge_index": eidx, "u": curr, "v": nxt, "residual": res}
                    )

    max_res = max((abs(r["residual"]) for r in loop_residuals), default=0.0)
    rel_res = max_res / max(max_dp, 1e-12)
    return {
        "passed": rel_res <= tol,
        "cycle_count": len(loop_residuals),
        "max_abs_residual": max_res,
        "relative_residual": rel_res,
        "cycles": loop_residuals,
    }


# ---------------------------------------------------------------------------
# X-08: 6-DOF Rigid-Body Static Equilibrium Residual
# ---------------------------------------------------------------------------
def verify_static_equilibrium_6dof(
    forces: Sequence[tuple[Sequence[float], Sequence[float]]],
    moments: Sequence[Sequence[float]] = (),
    *,
    tol_f: float = 1e-4,
    tol_m: float = 1e-4,
) -> dict[str, Any]:
    """Verify 3D (or 2D padded) rigid-body static equilibrium: sum(F)=0 and sum(r x F + M)=0 (X-08).

    ``forces`` is a sequence of ``((rx, ry, rz), (Fx, Fy, Fz))`` tuples (2D tuples auto-pad z=0).
    """
    def _vec3(v: Sequence[float]) -> tuple[float, float, float]:
        if len(v) == 2:
            return (float(v[0]), float(v[1]), 0.0)
        if len(v) == 3:
            return (float(v[0]), float(v[1]), float(v[2]))
        raise ValueError(f"Expected 2D or 3D vector, got length {len(v)}")

    pts = [_vec3(r) for r, _ in forces]
    fvs = [_vec3(f) for _, f in forces]
    mvs = [_vec3(m) for m in moments]

    # Reference point at centroid of application points to avoid cancellation
    if pts:
        r0 = (
            sum(p[0] for p in pts) / len(pts),
            sum(p[1] for p in pts) / len(pts),
            sum(p[2] for p in pts) / len(pts),
        )
    else:
        r0 = (0.0, 0.0, 0.0)

    sf = [0.0, 0.0, 0.0]
    sm = [0.0, 0.0, 0.0]
    norm_f_sum = 0.0
    norm_m_sum = 0.0

    for (rx, ry, rz), (fx, fy, fz) in zip(pts, fvs):
        sf[0] += fx
        sf[1] += fy
        sf[2] += fz
        f_mag = math.sqrt(fx * fx + fy * fy + fz * fz)
        norm_f_sum += f_mag
        dx, dy, dz = rx - r0[0], ry - r0[1], rz - r0[2]
        r_mag = math.sqrt(dx * dx + dy * dy + dz * dz)
        norm_m_sum += r_mag * f_mag
        sm[0] += dy * fz - dz * fy
        sm[1] += dz * fx - dx * fz
        sm[2] += dx * fy - dy * fx

    for mx, my, mz in mvs:
        sm[0] += mx
        sm[1] += my
        sm[2] += mz
        norm_m_sum += math.sqrt(mx * mx + my * my + mz * mz)

    f_res = math.sqrt(sf[0] ** 2 + sf[1] ** 2 + sf[2] ** 2)
    m_res = math.sqrt(sm[0] ** 2 + sm[1] ** 2 + sm[2] ** 2)
    rel_f = f_res / max(norm_f_sum, 1e-12)
    rel_m = m_res / max(norm_m_sum, 1e-12)
    return {
        "passed": (rel_f <= tol_f) and (rel_m <= tol_m),
        "sum_force": tuple(sf),
        "sum_moment": tuple(sm),
        "force_residual_norm": f_res,
        "moment_residual_norm": m_res,
        "relative_force_residual": rel_f,
        "relative_moment_residual": rel_m,
        "reference_point": r0,
    }


# ---------------------------------------------------------------------------
# X-09 & X-10: Schedule / MOP DAG Acyclicity (Kahn) & CPM Forward/Backward Pass
# ---------------------------------------------------------------------------
def verify_dag_and_cpm(
    tasks: Sequence[Mapping[str, Any]],
    *,
    tol: float = 1e-6,
) -> dict[str, Any]:
    """Verify DAG acyclicity (Kahn's algorithm, X-09) and compute/verify CPM schedule (X-10).

    Each task dict must have ``id`` (str), ``duration`` (float >= 0), and optional
    ``predecessors`` (list of task IDs or ``(pred_id, lag)`` pairs).
    Optional reported fields ``es, ef, ls, lf, tf`` are verified against computed values.
    """
    task_map: dict[str, Mapping[str, Any]] = {}
    errors: list[str] = []
    for t in tasks:
        tid = str(t["id"])
        if tid in task_map:
            errors.append(f"Duplicate task ID: {tid}")
        dur = float(t.get("duration", 0.0))
        if dur < 0.0 or not math.isfinite(dur):
            errors.append(f"Invalid duration for {tid}: {dur}")
        task_map[tid] = t

    succ: dict[str, list[tuple[str, float]]] = {tid: [] for tid in task_map}
    preds: dict[str, list[tuple[str, float]]] = {tid: [] for tid in task_map}
    in_deg: dict[str, int] = {tid: 0 for tid in task_map}

    for tid, t in task_map.items():
        for raw_p in t.get("predecessors") or ():
            if isinstance(raw_p, (list, tuple)) and len(raw_p) == 2:
                pid, lag = str(raw_p[0]), float(raw_p[1])
            else:
                pid, lag = str(raw_p), 0.0
            if pid == tid:
                errors.append(f"Self-loop on task {tid}")
                continue
            if pid not in task_map:
                errors.append(f"Task {tid} references unknown predecessor {pid}")
                continue
            succ[pid].append((tid, lag))
            preds[tid].append((pid, lag))
            in_deg[tid] += 1

    if errors:
        return {"passed": False, "acyclic": False, "errors": errors}

    # Kahn topological sort
    q = deque(sorted(tid for tid, d in in_deg.items() if d == 0))
    topo: list[str] = []
    in_deg_work = dict(in_deg)
    while q:
        u = q.popleft()
        topo.append(u)
        for v, _ in succ[u]:
            in_deg_work[v] -= 1
            if in_deg_work[v] == 0:
                q.append(v)

    if len(topo) != len(task_map):
        remaining = sorted(set(task_map.keys()) - set(topo))
        return {
            "passed": False,
            "acyclic": False,
            "errors": [f"Cycle detected involving tasks: {remaining[:10]}"],
            "cycle_nodes": remaining,
        }

    # Forward pass
    es: dict[str, float] = {}
    ef: dict[str, float] = {}
    for u in topo:
        dur = float(task_map[u].get("duration", 0.0))
        es[u] = max((ef[p] + lag for p, lag in preds[u]), default=0.0)
        ef[u] = es[u] + dur
    makespan = max(ef.values(), default=0.0)

    # Backward pass
    ls: dict[str, float] = {}
    lf: dict[str, float] = {}
    for u in reversed(topo):
        dur = float(task_map[u].get("duration", 0.0))
        lf[u] = min((ls[v] - lag for v, lag in succ[u]), default=makespan)
        ls[u] = lf[u] - dur

    schedule: dict[str, dict[str, float]] = {}
    critical_tasks: list[str] = []
    mismatches: list[str] = []
    for u in topo:
        tf = ls[u] - es[u]
        schedule[u] = {"es": es[u], "ef": ef[u], "ls": ls[u], "lf": lf[u], "tf": tf}
        if abs(tf) <= tol:
            critical_tasks.append(u)
        t = task_map[u]
        for key, calc in (("es", es[u]), ("ef", ef[u]), ("ls", ls[u]), ("lf", lf[u]), ("tf", tf)):
            if key in t and t[key] is not None:
                if abs(float(t[key]) - calc) > tol:
                    mismatches.append(f"{u}.{key}: reported={t[key]} vs computed={calc:.6g}")

    return {
        "passed": len(mismatches) == 0,
        "acyclic": True,
        "makespan": makespan,
        "topo_order": topo,
        "critical_tasks": critical_tasks,
        "schedule": schedule,
        "mismatches": mismatches,
    }


# ---------------------------------------------------------------------------
# X-11: Sweep-Line Resource-Cap Interval Overlap Check
# ---------------------------------------------------------------------------
def verify_resource_cap_sweepline(
    intervals: Sequence[Mapping[str, Any]],
    resource_caps: Mapping[str, float],
    *,
    tol: float = 1e-9,
) -> dict[str, Any]:
    """Verify half-open task intervals [start, end) never exceed resource capacities (X-11).

    Each interval dict has ``id``, ``start``, ``end``, and ``resources`` (dict of name->demand).
    Back-to-back intervals ``[0, 5)`` and ``[5, 10)`` do not collide.
    """
    events_by_res: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
    for item in intervals:
        s = float(item["start"])
        e = float(item["end"])
        tid = str(item.get("id", ""))
        if e < s:
            raise ValueError(f"Interval {tid!r} has end < start ({e} < {s})")
        if e == s:
            continue
        for rname, demand in (item.get("resources") or {}).items():
            d = float(demand)
            if d == 0.0:
                continue
            events_by_res[str(rname)].append((s, +d, tid))
            events_by_res[str(rname)].append((e, -d, tid))

    violations: list[dict[str, Any]] = []
    peaks: dict[str, float] = {}
    for rname, evs in events_by_res.items():
        # Sort by (time, delta) so negative deltas (ends) precede positive deltas (starts)
        evs.sort(key=lambda x: (x[0], x[1]))
        curr = 0.0
        peak = 0.0
        cap = float(resource_caps.get(rname, math.inf))
        for t, delta, tid in evs:
            curr += delta
            if curr > peak:
                peak = curr
            if curr > cap + tol:
                violations.append(
                    {"resource": rname, "time": t, "usage": curr, "cap": cap, "task_id": tid}
                )
        peaks[rname] = peak

    return {
        "passed": len(violations) == 0,
        "peaks": peaks,
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# X-12: Linear Solver Condition Number & Backward Error Gate
# ---------------------------------------------------------------------------
def verify_linear_solution_vv(
    A: Sequence[Sequence[float]],
    x: Sequence[float],
    b: Sequence[float],
    *,
    backward_tol: float = 1e-10,
    forward_tol: float = 1e-3,
    warn_cond: float = 1e10,
) -> dict[str, Any]:
    """Verify normwise relative backward error and condition-number forward error bound (X-12)."""
    n = len(b)
    if len(A) != n or len(x) != n:
        raise ValueError("Dimension mismatch among A, x, b")

    # Pure-Python infinity norms
    norm_x = max((abs(float(v)) for v in x), default=0.0)
    norm_b = max((abs(float(v)) for v in b), default=0.0)
    norm_A = max((sum(abs(float(a)) for a in row) for row in A), default=0.0)

    res = [
        sum(float(A[i][j]) * float(x[j]) for j in range(n)) - float(b[i])
        for i in range(n)
    ]
    norm_r = max((abs(v) for v in res), default=0.0)
    eta = norm_r / max(norm_A * norm_x + norm_b, 1e-30)

    cond_est: float | None = None
    try:
        import numpy as np  # type: ignore

        cond_est = float(np.linalg.cond(np.asarray(A, dtype=float), p=np.inf))
    except Exception:
        cond_est = None

    est_fwd = (cond_est * eta) if (cond_est is not None and math.isfinite(cond_est)) else None
    passed = (eta <= backward_tol) and (est_fwd is None or est_fwd <= forward_tol)
    return {
        "passed": passed,
        "backward_error_eta": eta,
        "residual_inf_norm": norm_r,
        "cond_inf": cond_est,
        "estimated_forward_error": est_fwd,
        "ill_conditioned_warning": bool(cond_est is not None and cond_est > warn_cond),
    }


# ---------------------------------------------------------------------------
# X-13: JCGM 100 (GUM) Uncertainty Propagation & ASME V&V 20 Validation
# ---------------------------------------------------------------------------
def propagate_uncertainty_gum(
    func: Callable[..., float],
    nominal: Sequence[float],
    sigmas: Sequence[float],
    *,
    benchmark_val: float | None = None,
    benchmark_sigma: float = 0.0,
    num_sigma: float = 0.0,
    k_coverage: float = 2.0,
) -> dict[str, Any]:
    """Propagate independent input uncertainties via central-FD Jacobian (GUM, X-13)."""
    x0 = [float(v) for v in nominal]
    s0 = [float(s) for s in sigmas]
    if len(x0) != len(s0):
        raise ValueError("nominal and sigmas must have equal length")

    y0 = float(func(*x0))
    eps_cbrt = (2.220446049250313e-16) ** (1.0 / 3.0)
    jacobian: list[float] = []
    var_sum = 0.0
    for i, (xi, si) in enumerate(zip(x0, s0)):
        h = eps_cbrt * max(abs(xi), 1.0)
        xp = list(x0)
        xm = list(x0)
        xp[i] = xi + h
        xm[i] = xi - h
        df_dxi = (float(func(*xp)) - float(func(*xm))) / (2.0 * h)
        jacobian.append(df_dxi)
        var_sum += (df_dxi * si) ** 2

    sigma_y = math.sqrt(var_sum)
    out: dict[str, Any] = {
        "y_nominal": y0,
        "sigma_y": sigma_y,
        "expanded_uncertainty": k_coverage * sigma_y,
        "jacobian": jacobian,
    }
    if benchmark_val is not None:
        u_val = math.sqrt(float(benchmark_sigma) ** 2 + float(num_sigma) ** 2 + sigma_y ** 2)
        err = abs(float(benchmark_val) - y0)
        out["asme_vv20_u_val"] = u_val
        out["benchmark_abs_error"] = err
        out["passed"] = err <= k_coverage * u_val
    return out


# ---------------------------------------------------------------------------
# X-14: Out-of-Range Extrapolation Guard
# ---------------------------------------------------------------------------
def check_interpolation_domain(
    query: float | Sequence[float],
    domain_samples: Sequence[float] | Sequence[Sequence[float]],
    *,
    rel_eps: float = 1e-9,
    soft_margin_frac: float = 0.05,
) -> dict[str, Any]:
    """Verify query point lies within 1D/ND tabular domain without extrapolation (X-14)."""
    if not domain_samples:
        raise ValueError("domain_samples must not be empty")
    if isinstance(query, (int, float)):
        xs = [float(v) for v in domain_samples]  # type: ignore[arg-type]
        lo, hi = min(xs), max(xs)
        span = max(hi - lo, 1e-12)
        eps = rel_eps * span
        q = float(query)
        in_box = (lo - eps) <= q <= (hi + eps)
        dist = 0.0 if in_box else (lo - q if q < lo else q - hi)
        frac = dist / span
        return {
            "passed": in_box,
            "severity": "ok" if in_box else ("warn" if frac <= soft_margin_frac else "fail"),
            "domain_min": lo,
            "domain_max": hi,
            "outside_fraction": frac,
        }

    q_vec = [float(v) for v in query]
    pts = [[float(c) for c in row] for row in domain_samples]  # type: ignore[union-attr]
    dim = len(q_vec)
    mins = [min(p[d] for p in pts) for d in range(dim)]
    maxs = [max(p[d] for p in pts) for d in range(dim)]
    outside_dims: list[int] = []
    max_frac = 0.0
    for d in range(dim):
        span = max(maxs[d] - mins[d], 1e-12)
        eps = rel_eps * span
        if not ((mins[d] - eps) <= q_vec[d] <= (maxs[d] + eps)):
            outside_dims.append(d)
            dist = mins[d] - q_vec[d] if q_vec[d] < mins[d] else q_vec[d] - maxs[d]
            max_frac = max(max_frac, dist / span)
    in_box = len(outside_dims) == 0
    return {
        "passed": in_box,
        "severity": "ok" if in_box else ("warn" if max_frac <= soft_margin_frac else "fail"),
        "outside_dims": outside_dims,
        "outside_fraction": max_frac,
    }


# ---------------------------------------------------------------------------
# X-15: Monotonicity & Pareto Frontier Dominance Verification
# ---------------------------------------------------------------------------
def verify_monotonicity(
    xs: Sequence[float],
    ys: Sequence[float],
    *,
    direction: int = 1,
    rel_tol: float = 1e-9,
) -> dict[str, Any]:
    """Verify y(x) is monotonically non-decreasing (+1) or non-increasing (-1) (X-15)."""
    if len(xs) != len(ys) or len(xs) < 2:
        raise ValueError("xs and ys must have equal length >= 2")
    if direction not in (-1, 1):
        raise ValueError("direction must be +1 or -1")
    pairs = sorted(zip((float(a) for a in xs), (float(b) for b in ys)), key=lambda t: t[0])
    scale = max((abs(y) for _, y in pairs), default=1.0)
    tol = rel_tol * max(scale, 1.0)
    violations: list[dict[str, Any]] = []
    for i in range(len(pairs) - 1):
        x0, y0 = pairs[i]
        x1, y1 = pairs[i + 1]
        if direction * (y1 - y0) < -tol:
            violations.append({"index": i, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
    return {"passed": len(violations) == 0, "direction": direction, "violations": violations}


def verify_pareto_frontier(
    points: Sequence[Sequence[float]],
    *,
    minimize: Sequence[bool] | None = None,
    tol: float = 1e-9,
) -> dict[str, Any]:
    """Verify that every point in `points` is mutually non-dominated (Pareto optimal, X-15)."""
    if not points:
        return {"passed": True, "dominated_indices": []}
    k = len(points[0])
    signs = [1.0 if (minimize is None or minimize[m]) else -1.0 for m in range(k)]
    norm_pts = [[signs[m] * float(p[m]) for m in range(k)] for p in points]

    dominated: list[dict[str, Any]] = []
    for b_idx, b in enumerate(norm_pts):
        for a_idx, a in enumerate(norm_pts):
            if a_idx == b_idx:
                continue
            if all(a[m] <= b[m] + tol for m in range(k)) and any(a[m] < b[m] - tol for m in range(k)):
                dominated.append({"dominated_index": b_idx, "dominated_by": a_idx})
                break
    return {"passed": len(dominated) == 0, "dominated": dominated}


VANGUARD_INVARIANTS_SOURCE: str = Path(__file__).read_text(encoding="utf-8")
