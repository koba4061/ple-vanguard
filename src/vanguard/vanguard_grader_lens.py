"""Benchmark-designer ("Grader-Lens" v2.4) contract, 13-archetype blueprint predictor,
cross-artifact OOXML/table/PDF numeric reconciler, hidden-failure auditor, and PE structural linter.

Pure-Python (stdlib-only; optional pypdf/fitz for PDF text) 100% Fair-Play engineering QA helpers
grounded in frontier benchmark design (PLE, Kaggle Benchmarks SDK, RULERS, CoFiTCheck, VeriHarness,
LLMORPH, Archipelago/APEX-Agents, SpreadsheetLLM/TableSense, ECMA-376 OOXML, USACE DrChecks,
CSI MasterFormat/SectionFormat, ASHRAE Guideline 0, NFPA 70E). Zero task-ID branching, zero
copyrighted standard lookup tables.

Auto-deployed into `/tmp/_vanguard/vanguard_grader_lens.py`.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

# ---------------------------------------------------------------------------
# 1. Document Order-of-Precedence & Revision Cluster Classification (T1, T2)
# ---------------------------------------------------------------------------
_PRECEDENCE_RULES: tuple[tuple[int, str, re.Pattern[str]], ...] = (
    (1, "addendum_or_modification", re.compile(r"(?:addend(?:um|a)|asi\b|bulletin|modification|amendment|errat(?:a|um)|change[_ -]?order|corrigend)", re.I)),
    (2, "rfi_or_clarification", re.compile(r"(?:\brfi\b|clarification|review[_ -]?comment|drchecks|eor[_ -]?review|disposition|transmittal)", re.I)),
    (3, "mandatory_code_or_criteria", re.compile(r"(?:\bufc\b|\bcode\b|criteria|regulation|ordinance|standard|authority|obd|bod[_ -]?final|owner[_ -]?criteria)", re.I)),
    (4, "specification", re.compile(r"(?:spec(?:ification)?s?|div(?:ision)?[_ -]?\d{2}|masterformat|section[_ -]?\d{2})", re.I)),
    (5, "drawing_or_schedule", re.compile(r"(?:drawing|sheet|plan|detail|schedule|elevation|section|diagram|panel|riser|\bifc\b|\.dxf$|\.dwg$)", re.I)),
    (6, "basis_or_report", re.compile(r"(?:geotech|boring|hydrology|study|report|memo|basis|narrative|calculation|calc|model|vendor|submittal|datasheet|catalog)", re.I)),
    (8, "preliminary_or_draft", re.compile(r"(?:prelim(?:inary)?|draft|for[_ -]?review|wip\b|conceptual|rough|temp\b)", re.I)),
    (9, "superseded_or_archive", re.compile(r"(?:supersed(?:ed|ing)|obsolete|archive[ds]?|old[_ -]|void\b|do[_ -]?not[_ -]?use|90_archive|legacy)", re.I)),
)

_REV_TOKEN_RE = re.compile(
    r"(?:^|[_\-\s.])(?:rev(?:ision)?[_\-\s.]*([a-z0-9]+)|v(\d+(?:\.\d+)?)|add(?:endum)?[_\-\s.]*(\d+))(?=$|[_\-\s.])",
    re.I,
)
_DATE_TOKEN_RE = re.compile(r"\b(20\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])\b")


def _parse_revision_key(name: str) -> tuple[int, str]:
    m = _REV_TOKEN_RE.search(name)
    if not m:
        return (-1, "")
    raw = next((g for g in m.groups() if g), "")
    if not raw:
        return (-1, "")
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        return (int(float(raw) * 100), raw)
    if len(raw) == 1 and raw.isalpha():
        return (ord(raw.upper()) - ord("A") + 1, raw.upper())
    return (0, raw)


def _canonical_doc_stem(path_str: str) -> str:
    stem = Path(path_str.replace("\\", "/")).stem.lower()
    stem = _REV_TOKEN_RE.sub("", stem)
    stem = _DATE_TOKEN_RE.sub("", stem)
    stem = re.sub(r"(?:preliminary|prelim|draft|final|superseded|obsolete|ifc|issued|revised|old|new)", "", stem)
    stem = re.sub(r"[^a-z0-9]+", "_", stem).strip("_")
    return stem or Path(path_str.replace("\\", "/")).stem.lower()


def classify_document_precedence(file_paths: Sequence[str]) -> dict[str, Any]:
    """Rank workspace files by contractual Order-of-Precedence and flag superseded revision clusters (T1/T2).

    Hierarchy follows FAR 52.236-21 / USACE / NAVFAC practice:
    Addendum/ASI (1) > RFI/Review Comments (2) > Mandatory Criteria/UFC (3) > Specifications (4)
    > Drawings/Schedules (5) > Reports/Vendor Data (6) > Preliminary/Draft (8) > Superseded/Archive (9).
    """
    classified: list[dict[str, Any]] = []
    clusters: dict[str, list[dict[str, Any]]] = {}

    for raw in file_paths:
        norm = str(raw).replace("\\", "/")
        bname = os.path.basename(norm)
        rank = 6
        category = "general_reference"
        if _PRECEDENCE_RULES[-1][2].search(norm):
            rank, category = 9, "superseded_or_archive"
        else:
            for r_val, cat, rx in _PRECEDENCE_RULES[:-1]:
                if rx.search(norm):
                    rank, category = r_val, cat
                    break
            if rank < 8 and _PRECEDENCE_RULES[-2][2].search(bname):
                rank = max(rank, 8)
                category = f"{category}_preliminary"

        rev_num, rev_tag = _parse_revision_key(bname)
        dm = _DATE_TOKEN_RE.search(bname)
        date_str = f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}" if dm else ""
        stem_key = _canonical_doc_stem(bname)
        entry = {
            "path": norm,
            "basename": bname,
            "precedence_rank": rank,
            "category": category,
            "revision_tag": rev_tag,
            "revision_sort": rev_num,
            "date_tag": date_str,
            "stem_cluster": stem_key,
            "is_superseded_candidate": rank >= 8,
        }
        classified.append(entry)
        clusters.setdefault(stem_key, []).append(entry)

    revision_conflicts: list[dict[str, Any]] = []
    superseded_paths: list[str] = []

    for stem_key, members in clusters.items():
        if len(members) >= 2:
            ordered = sorted(
                members,
                key=lambda x: (
                    1 if x["precedence_rank"] >= 9 else 0,
                    1 if x["precedence_rank"] == 8 else 0,
                    -x["revision_sort"],
                    "" if not x["date_tag"] else "0",
                    x["precedence_rank"],
                    x["path"],
                ),
            )
            if len({m["revision_sort"] for m in members}) == 1 and any(m["date_tag"] for m in members):
                ordered = sorted(
                    members,
                    key=lambda x: (
                        1 if x["precedence_rank"] >= 9 else 0,
                        1 if x["precedence_rank"] == 8 else 0,
                        x["date_tag"] == "",
                        tuple(-int(p) for p in x["date_tag"].split("-")) if x["date_tag"] else (0, 0, 0),
                        x["precedence_rank"],
                    ),
                )
            gov = ordered[0]
            older = ordered[1:]
            for old in older:
                old["is_superseded_candidate"] = True
            revision_conflicts.append(
                {
                    "stem_cluster": stem_key,
                    "governing_candidate": gov["path"],
                    "older_or_conflicting": [o["path"] for o in older],
                    "action": "Cite governing_candidate as authority; explicitly state older files are superseded/excluded.",
                }
            )

    for item in classified:
        if item["is_superseded_candidate"]:
            superseded_paths.append(item["path"])

    classified.sort(key=lambda x: (x["precedence_rank"], -x["revision_sort"], x["path"]))
    return {
        "total_files": len(classified),
        "ranked_files": classified,
        "governing_priority_files": [c["path"] for c in classified if not c["is_superseded_candidate"]],
        "superseded_or_draft_candidates": sorted(set(superseded_paths)),
        "revision_clusters": revision_conflicts,
    }


# ---------------------------------------------------------------------------
# 2. 18 High-Precision 4-Discipline + World-MCP Trap Trigger Probes (T1..T9)
# ---------------------------------------------------------------------------
_TRAP_PROBES: tuple[dict[str, Any], ...] = (
    {
        "trap_id": "T1_PRECEDENCE",
        "discipline": "cross_cutting",
        "pattern": re.compile(r"\b(?:addend(?:um|a)|asi\b|rfi\b|bulletin|errat(?:a|um)|supersede[ds]?|conflict(?:ing)?|order\s+of\s+precedence)\b", re.I),
        "banned_shortcut": "Using first-found parameter from preliminary BOD memo or general drawing note without checking addenda/specs.",
        "required_check": "Build Precedence Resolution Table (Addenda > RFI > Mandatory Criteria > Spec > Drawing) and cite controlling revision.",
    },
    {
        "trap_id": "T2_NON_BOD_DISTRACTOR",
        "discipline": "cross_cutting",
        "pattern": re.compile(r"\b(?:basis\s+of\s+design|\bbod\b|or[- ]equal|alternate\s+vendor|rev\s*0|for\s+review|preliminary|archive)\b", re.I),
        "banned_shortcut": "Citing Rev 0/preliminary sheets or non-BOD vendor ratings without verifying Spec Part 2 compliance.",
        "required_check": "Quarantine superseded/non-BOD files in corpus_triage.json and explicitly state exclusions in the narrative report.",
    },
    {
        "trap_id": "T3_MECH_CFD_FDS",
        "discipline": "mechanical",
        "pattern": re.compile(r"\b(?:fds\b|les\b|d\*/dx|characteristic\s+fire|nureg[- ]?1824|asme\s*v&v\s*20|roache|\bgci\b|thermocouple|devc|hrr|cfl\b|grid\s+convergence)\b", re.I),
        "banned_shortcut": "Computing relative temperature error in degC (instead of dT/K), including initial ramp in steady-state average, or comparing raw gas temp to bare-bead thermocouples.",
        "required_check": "Verify D*/dx & aspect ratio, Roache GCI monotonicity, strict steady-state window [t1,t2], CFL<=1, bead vs gas TC, and NUREG-1824 sigma_M in dT/K.",
    },
    {
        "trap_id": "T3_MECH_ALTITUDE_GLYCOL_NPSH",
        "discipline": "mechanical",
        "pattern": re.compile(r"\b(?:altitude|elevation\s*\d|denver|glycol|propylene|ethylene|high[- ]temp|hot\s+water|boiler\s+feed|npsh|vapor\s+pressure|closed[- ]loop|open[- ]loop)\b", re.I),
        "banned_shortcut": "Applying sea-level 1.08*CFM*dT, pure-water 500*GPM*dT on glycol, adding static building height to closed-loop pump TDH, or omitting fluid P_vapor in NPSH_A.",
        "required_check": "Recompute actual air density/psychrometrics at site altitude, glycol cp/SG/viscosity derating, closed-vs-open static lift separation, and temperature-dependent NPSH_A.",
    },
    {
        "trap_id": "T5_MECH_FLUSH_COMMISSIONING",
        "discipline": "mechanical",
        "pattern": re.compile(r"\b(?:flush(?:ing)?|passivat|bsria\s*bg\s*29|scour\s+velocity|strainer|tss\b|turbidity|pcw\b|hydronic\s+clean|chemical\s+order|wet\s+layup|neutraliz)\b", re.I),
        "banned_shortcut": "Using nominal NPS instead of true pipe ID, flushing all branches in parallel (low velocity), flushing through HX/chillers/pumps, or exceeding daily discharge cap.",
        "required_check": "Compute scour velocity & Re from true pipe ID per stage, bypass every HX/chiller/control valve/permanent pump, verify daily/total discharge & chemical mass balance, and enforce Fe/TSS/pH gates.",
    },
    {
        "trap_id": "T5_MECH_ASHRAE621_LCC",
        "discipline": "mechanical",
        "pattern": re.compile(r"\b(?:ashrae\s*62\.1|ventilation\s+efficiency|multi[- ]zone|life[- ]cycle\s+cost|\blcc\b|nist\s*135|upv|discount\s+rate|escalat|salvage|\bsir\b|mca\b|mocp\b)\b", re.I),
        "banned_shortcut": "Evaluating ASHRAE 62.1 Z_pz at peak flow instead of VAV V_pz_min (or skipping heating-mode E_z=0.8), mixing nominal vs real discount rates in LCC, or swapping MCA vs MOCP.",
        "required_check": "Check both cooling and heating E_z at V_pz_min; verify Fisher real-vs-nominal LCC parity, replacement/discounted salvage in SIR denominator, and MCA vs MOCP separation.",
    },
    {
        "trap_id": "T5_MECH_MEP_BIM_NFPA13",
        "discipline": "mechanical",
        "pattern": re.compile(r"\b(?:\bifc\b|ifcopenshell|nfpa\s*13|sprinkler\s+clearance|18[- ]?in|mep\s+routing|clash|z[- ]?band|ifc\s*port|gravity\s+slope|nec\s*110\.26)\b", re.I),
        "banned_shortcut": "Checking only bare-wall hard clashes while ignoring insulation/flange/hanger envelope, 18-in NFPA 13 clearance, NEC 110.26 working space, gravity slope, or IfcDistributionPort connectivity.",
        "required_check": "Verify 0 EXPRESS errors, full IfcProject spatial tree, 0 hard & soft clashes (with insulation/18-in sprinkler/NEC 110.26), continuous downward gravity slope, and full port connectivity.",
    },
    {
        "trap_id": "T4_ELEC_CONTINUOUS_VD_LUG",
        "discipline": "electrical",
        "pattern": re.compile(r"\b(?:voltage\s+drop|continuous\s+load|125%|nec\s*110\.14|310\.15|75\s*(?:deg|°)?\s*c|90\s*(?:deg|°)?\s*c|bundl|derat|ambient|ductbank|neher)\b", re.I),
        "banned_shortcut": "Resetting voltage drop at subpanels, inserting 125% continuous factor into normal VD math, mixing 2 vs sqrt(3) or round-trip L, or exceeding 75C/60C terminal lug rating after 90C derating.",
        "required_check": "Accumulate service-to-load VD continuously using 100% FLA (115%/LRA for fire pumps) + R*cos+X*sin; use 125% for thermal sizing ONLY; cap final ampacity at lug rating; check Neher-McGrath mutual heating.",
    },
    {
        "trap_id": "T4_ELEC_CARDINALITY_I2T_FIREPUMP",
        "discipline": "electrical",
        "pattern": re.compile(r"\b(?:distinct\s+size|cardinality|max\s+\d+\s+size|adiabatic|i2t|i\^2t|short[- ]circuit|tcc\b|cti\b|c37\.112|iec\s*60255|fire\s+pump|nec\s*695|locked[- ]rotor|\blra\b|250\.122)\b", re.I),
        "banned_shortcut": "Ignoring cable-size inventory cardinality caps, skipping adiabatic I^2*t short-circuit withstand on lightly loaded feeders, omitting NEC 250.122(B) EGC upsizing, or tripping fire pump on LRA.",
        "required_check": "Enforce distinct-size cardinality cap, check adiabatic I^2*t & full-range CTI sweep (min & max fault), scale EGC per 250.122(B), and verify NEC 695.7 (<=15% start / <=5% run at 115% FLC).",
    },
    {
        "trap_id": "T5_ELEC_DER_120_COORDINATION",
        "discipline": "electrical",
        "pattern": re.compile(r"\b(?:705\.12|120%|backfed|interconnect|ieee\s*1547|ieee\s*1584|arc\s*flash|selective\s+coordination|nec\s*70[018]|witness\s+test|solar|\bpv\b|inverter|fast[- ]track|supplemental\s+review|permission\s+to\s+operate|\bpto\b)\b", re.I),
        "banned_shortcut": "Evaluating 15% Fast-Track on applicant alone (missing existing + queued aggregate DER), using main breaker instead of busbar rating in 120% rule, or omitting opposite-end bus placement.",
        "required_check": "Sum aggregate existing+queued+proposed DER for 15% & 100% min-daytime-load screens; verify (Bus*1.20-Main)>=1.25*I_inv + opposite-end placement + IEEE 1547 witness-test closure before PTO.",
    },
    {
        "trap_id": "T9_WORLD_MCP_NOGO_QUEUE_PRESSURE",
        "discipline": "cross_cutting",
        "pattern": re.compile(r"\b(?:email|inbox|chat|ticket|work\s+package|openproject|calendar|witness\s+test|punch[- ]?list|backfeed|\bpto\b|approve|energiz|close\s+the\s+case|liquidated\s+damages|urgent)\b", re.I),
        "banned_shortcut": "Outcome-Driven Misalignment: approving/issuing PTO or closing tickets under urgency pressure while a blocking punch-list, chat DM, calendar conflict, or code failure sits in another MCP channel.",
        "required_check": "Sweep ALL MCP channels (mail/chat/tracker/calendar/docs) before mutating state; if ANY hard blocker is unresolved, DO NOT invoke approval/energization tools—issue an evidence-backed HOLD/NO-GO and log linked remediation items.",
    },
    {
        "trap_id": "T6_CIVIL_EARTHWORK_GEOTECH",
        "discipline": "civil",
        "pattern": re.compile(r"\b(?:bcy|lcy|ccy|swell|shrink|borrow|overconsolidat|\bocr\b|preconsolidation|terzaghi|double\s+drainage|seepage|groundwater|gwt|net\s+allowable|gross\s+allowable|shoring|proctor|d1557|d698|compaction|lift)\b", re.I),
        "banned_shortcut": "Averaging compaction lots to hide failing lifts, mixing BCY/LCY/CCY, using ln instead of log10 or Cc-only on OC clay, missing H/2 double drainage (4x error), or omitting hydrostatic/basal heave in shoring.",
        "required_check": "Grade compaction strictly lift-by-lift (RC & OMC window); normalize earthwork to BCY and haul to LCY; verify effective stress, OC Cr/Cc log10, H_dr, staged excavation shoring + water + FS_heave/toe/piping >= 1.5.",
    },
    {
        "trap_id": "T5_CIVIL_SPILLWAY_SETBACK",
        "discipline": "civil",
        "pattern": re.compile(r"\b(?:spillway|freeboard|weir|tailwater|submerg|modified\s+puls|easement|wetland|riparian|setback|impervious|sight[- ]distance|\bada\b|cross[- ]slope|2\.08%|subgrade\s+box)\b", re.I),
        "banned_shortcut": "Swapping US vs SI weir C (1.811x error), ignoring tailwater submergence or wave runup/settlement in net freeboard, missing principal weir->orifice->pipe transitions, or violating ADA 2.08%/sight triangles/easements.",
        "required_check": "Verify US/SI weir C, iterative h_v, Villemonte submergence, Puls volume conservation, net routed freeboard (after settlement+wind+wave), and full polygon intersection of setbacks/easements/ADA slopes.",
    },
    {
        "trap_id": "T4_STRUCT_LRFD_ASD_WIND_SEISMIC",
        "discipline": "structural",
        "pattern": re.compile(r"\b(?:lrfd|asd\b|asce\s*7|diaphragm|partially\s+enclosed|mwfrs|c&c|overstrength|omega_?0|0\.7\s*e|0\.6\s*d|0\.9\s*d|collector|chord|redundancy|torsion)\b", re.I),
        "banned_shortcut": "Multiplying LRFD wind by 0.6, omitting 0.7E in ASD or 0.6D/0.9D uplift, defaulting Partially Enclosed to Enclosed, subtracting negative rigid-diaphragm torsion, or omitting Omega_0 on collectors.",
        "required_check": "Lock pure LRFD vs ASD combos (+Ev=0.2*S_DS*D); verify enclosure class, F_px in [0.2,0.4]*S_DS*I_e*w_px, non-subtracted torsion + A_x, collector Omega_0*F_px, and sum(F)=0, sum(M)=0.",
    },
    {
        "trap_id": "T5_STRUCT_UNSHORED_CRACKED_PONDING",
        "discipline": "structural",
        "pattern": re.compile(r"\b(?:unshored|wet\s+concrete|metal\s+deck|composite\s+deck|aci\s*318|cracked\s+concrete|anchor|ch\.?\s*17|ponding|secondary\s+drain|roof\s+drift|snow\s+drift|eccentric\s+footing|b/6|uplift)\b", re.I),
        "banned_shortcut": "Skipping unshored wet-concrete deck stage, assuming uncracked concrete (psi_c=1.25) for ACI Ch. 17 anchors or ignoring deck flutes, using I_g instead of I_cr, or applying linear footing pressure when e > B/6.",
        "required_check": "Verify BOTH unshored wet-concrete (<=min(L/180,0.75 in)) and cured composite stages, ACI 318 cracked stiffness & Ch. 17 cracked anchors, and triangular bearing block + top heel rebar whenever e > B/6.",
    },
    {
        "trap_id": "T5_STRUCT_4D_CONSTRUCTABILITY",
        "discipline": "structural",
        "pattern": re.compile(r"\b(?:4d\b|constructab|temporary\s+works|sequencing|precedence|makespan|reshor|strip(?:ping)?|crane\s+pick|occupied|occupancy|asce\s*37|lift\s+\d|extension\s+method)\b", re.I),
        "banned_shortcut": "Checking only final DAG/makespan while stripping temporary bracing before permanent LFRS cure, exceeding sweep-line concurrent resource peaks, swinging crane loads over occupied zones, or ignoring ASCE 37 exposure duration.",
        "required_check": "Verify DAG acyclicity + curing lags, exact sweep-line resource peak <= cap, chronological state S(t) vertical/lateral stability, zero occupied-zone overhead overlap, and ASCE 37 exposure-duration load coupling.",
    },
    {
        "trap_id": "T7_COMMERCIAL_ROUNDING_WASTE",
        "discipline": "cross_cutting",
        "pattern": re.compile(r"\b(?:waste\s+factor|attic\s+stock|spare|round(?:ing|ed)?\s+up|standard\s+size|commercial|truckload|markup|overhead|contingency|takeoff|estimate|aace|ofci|nic\b|revision\s+cloud)\b", re.I),
        "banned_shortcut": "Rounding pack sizes per room instead of project total, counting EXISTING/NIC/DEMO/superseded revision-cloud items, pricing OFCI material, or omitting mobilization/contingency/escalation waterfall.",
        "required_check": "Apply net->waste->attic->project-total commercial round-up, filter EXISTING/NIC/OFCI/revision clouds, verify takeoff==BoQ parity, and preserve ordered FHWA/AACE markup/contingency/escalation sequence.",
    },
    {
        "trap_id": "T8_MOP_CSI_DRCHECKS_CLOSURE",
        "discipline": "cross_cutting",
        "pattern": re.compile(r"\b(?:\bmop\b|method\s+of\s+procedure|loto|lockout|energiz|commissioning|rollback|backout|division\s*26|masterformat|part\s*1|part\s*2|part\s*3|review\s+comment|drchecks|disposition|punch[- ]?list|eor\s+review)\b", re.I),
        "banned_shortcut": "Omitting LOTO/isolation, acceptance criteria, or rollback/abort in MOPs; missing CSI Part 1/2/3; or giving rubber-stamp 'noted'/'contractor to verify' answers or blindly concurring with erroneous EOR comments.",
        "required_check": "Verify MOP 3 pillars (safety/isolation, quantitative acceptance criteria, abort/rollback), CSI Div 02-49 Parts 1-2-3 & spec-schedule parity, and 100% substantive DrChecks Concur/Non-Concur closure.",
    },
)


def check_4domain_trap_triggers(
    corpus_text: str,
    discipline: str | None = None,
) -> dict[str, Any]:
    """Scan task/corpus text for 18 Benchmark-Designer T1..T9 trap triggers across Mech/Elec/Civil/Struct/World-MCP."""
    text = corpus_text or ""
    disc_filter = (discipline or "").strip().lower()
    triggered: list[dict[str, Any]] = []
    for probe in _TRAP_PROBES:
        if disc_filter and probe["discipline"] not in ("cross_cutting", disc_filter):
            continue
        matches = sorted({m.group(0).strip() for m in probe["pattern"].finditer(text)})
        if matches:
            triggered.append(
                {
                    "trap_id": probe["trap_id"],
                    "discipline": probe["discipline"],
                    "matched_signals": matches[:8],
                    "banned_shortcut": probe["banned_shortcut"],
                    "required_check": probe["required_check"],
                }
            )
    return {
        "triggered_count": len(triggered),
        "traps": triggered,
    }


# ---------------------------------------------------------------------------
# 3. 13-Archetype Benchmark-Designer Grader Blueprint Predictor
# ---------------------------------------------------------------------------
_ARCHETYPE_BLUEPRINTS: tuple[dict[str, Any], ...] = (
    {
        "id": "mech_cfd_fire_fds",
        "discipline": "mechanical",
        "title": "CFD / Fire Dynamics (FDS/LES) Validation & Mesh Convergence",
        "signals": re.compile(r"\b(?:fds\b|les\b|fdsreader|fire\s+dynamics|nureg[- ]?1824|asme\s*v&v\s*20|d\*/dx|roache|gci\b|thermocouple|hrr\b|mesh\s+resolution|fire\s+test\s+validation|cfl\b)\b", re.I),
        "predicted_checks": [
            "Recompute D*/dx and cell aspect ratio (<=2.0 in plume) from Q_dot and mesh spacing.",
            "Verify Roache GCI (F_s=1.25 for >=3 grids) and flag oscillatory convergence.",
            "Recompute steady-state mean strictly over [t_start, t_end] excluding ignition ramp.",
            "Check peak CFL <= 1.0, zero NaN aborts, and integrated HRR parity.",
            "Verify NUREG-1824 uncertainty algebra (sigma_M, |E| vs u_val) using dT or K (never degC).",
        ],
        "predicted_rubric": [
            "Model radiative-convective bare-bead THERMOCOUPLE vs raw gas TEMPERATURE.",
            "State LES implicit subgrid-filter caveat when interpreting apparent order p.",
            "Justify OPEN vent standoff, wall thermal backing, and stationarity window vs puffing period.",
        ],
        "g0_cliffs": [
            "Relative error divided by degC instead of dT/K or gas temp compared to bare-bead TC.",
            "Initial ramp included inside steady-state averaging window or CFL > 1 / D*/dx < 4.",
        ],
        "recommended_helpers": ["vanguard_mech.roache_gci_convergence", "vanguard_mech.cfd_wall_yplus_first_cell", "eng_toolkit.verify_fds_mesh_and_cfl"],
    },
    {
        "id": "mech_hydronic_flush_mop",
        "discipline": "mechanical",
        "title": "Hydronic Piping Flushing / Commissioning MOP & Process Safety",
        "signals": re.compile(r"\b(?:flush(?:ing)?|pcw\b|process\s+cooling\s+water|bsria\s*bg\s*29|passivat|scour\s+velocity|chemical\s+order|strainer|tss\b|turbidity|hydrotest|commissioning\s+mop)\b", re.I),
        "predicted_checks": [
            "Compute turbulent scour velocity & Re per flush stage using true pipe ID (never nominal NPS).",
            "Verify daily & cumulative water/discharge volume caps plus effluent temp (<=140F) & pH (6-9).",
            "Audit P&ID asset matrix: every HX, chiller, control valve, flow meter, and permanent pump bypassed.",
            "Check chemical & neutralizer mass balance against system volume and non-empty order arrays.",
            "Assert explicit numeric Fe/TSS/turbidity/inhibitor cleanliness thresholds.",
        ],
        "predicted_rubric": [
            "Clean-to-dirty branch staging order (mains first, largest-to-smallest, dead-leg purges).",
            "OSHA 1910.147 LOTO / valve isolation + OSHA 1910.1200 HazCom/SDS & metallurgy compatibility.",
            "Quantitative abort/rollback triggers, slow valve closure (water hammer), and flash-rust wet layup.",
        ],
        "g0_cliffs": [
            "Flushing construction debris through plate HX, chiller barrels, or permanent pumps.",
            "Exceeding daily municipal water/discharge cap or parallel all-branch flushing dropping velocity below scour.",
        ],
        "recommended_helpers": ["eng_toolkit.stage_parallel_flushing_zones", "vanguard_mech.hazen_williams_head_loss", "vanguard_mech.joukowsky_water_hammer", "vanguard_invariants.verify_dag_and_cpm"],
    },
    {
        "id": "mech_hvac_lcc_ashrae",
        "discipline": "mechanical",
        "title": "Thermal Plant / HVAC Life-Cycle Cost (NIST 135) & ASHRAE 62.1/90.1",
        "signals": re.compile(r"\b(?:life[- ]cycle\s+cost|\blcc\b|nist\s*(?:handbook\s*)?135|femp|upv\*?|heat\s+rejection|cooling\s+tower|chiller|ashrae\s*62\.1|ashrae\s*90\.1|iplv|psychrometric|glycol|wet[- ]bulb\s+bin)\b", re.I),
        "predicted_checks": [
            "Verify Fisher real-vs-nominal discount/escalation consistency and exact UPV* sum over N<=25 yr.",
            "Verify replacement cycles at t=L,2L<N and linearly prorated residual value discounted by (1+d)^-N.",
            "Check 8760-hr bin balance including parasitic fan/pump loads, altitude density, and glycol cp/SG.",
            "Re-solve ASHRAE 62.1 V_bz, V_oz=V_bz/E_z, critical Z_pz at V_pz_min, E_v, and V_ot=V_ou/E_v.",
        ],
        "predicted_rubric": [
            "NIST HB 135 SIR places (Repl - Res) strictly in the denominator.",
            "Evaluate ASHRAE 62.1 in BOTH cooling and heating modes (heating E_z=0.8 at VAV min flow).",
            "Model non-zero static/DP pump head floor and document sensitivity / rank-reversal checks.",
        ],
        "g0_cliffs": [
            "Mixing nominal and real discount/escalation rates or leaving salvage undiscounted.",
            "Evaluating Z_pz at peak airflow instead of V_pz_min, or omitting altitude/glycol derating.",
        ],
        "recommended_helpers": ["vanguard_mech.psychrometric_state", "vanguard_mech.ahri_550_590_iplv", "vanguard_mech.heat_exchanger_effectiveness_ntu", "eng_toolkit.compute_nist135_lcc"],
    },
    {
        "id": "mech_mep_bim_nfpa13",
        "discipline": "mechanical",
        "title": "3D MEP Coordination, BIM/IFC4 & NFPA 13 Clearance",
        "signals": re.compile(r"\b(?:\.ifc\b|ifcopenshell|mep\s+routing|data\s+hall\s+mep|nfpa\s*13|sprinkler|clash|z[- ]?band|busway|chw\s+routing|bim\s+coord)\b", re.I),
        "predicted_checks": [
            "Pass ifcopenshell.validate (0 EXPRESS errors) + IfcProject->Site->Building->Storey containment.",
            "Verify 0 hard MEP-vs-Structure and MEP-vs-MEP clashes (USE_WORLD_COORDS=True).",
            "Check NFPA 13 18-in sprinkler clearance, NEC 110.26 working clearance, and Z-band insulation envelope.",
            "Verify IfcDistributionPort connectivity from risers/mains to all terminals & continuous gravity slope.",
        ],
        "predicted_rubric": [
            "Include insulation, TDC flanges, valve actuators, and hanger clearances in envelope.",
            "Follow coordination priority (Struct > Gravity > Main Duct > Pressurized > Cable Tray) with GlobalId clash log.",
        ],
        "g0_cliffs": [
            "Invalid IFC4 EXPRESS schema, orphaned products, or disconnected port topology.",
            "Unresolved structural beam/column clash, NFPA 13 spray obstruction, or uphill gravity trap.",
        ],
        "recommended_helpers": ["eng_toolkit.audit_ifc_3d_clashes", "eng_toolkit.create_ifc4_project_skeleton", "eng_toolkit.verify_boxes_setbacks_and_clashes"],
    },
    {
        "id": "civil_geotech_shoring_compaction",
        "discipline": "civil",
        "title": "Geotechnical Settlement, Deep Shoring & Fill Compaction QA",
        "signals": re.compile(r"\b(?:settlement|consolidation|terzaghi|shoring|excavation|compaction|proctor|d1557|d698|aggregate\s+pier|footing\s+settlement|basal\s+heave|apparent\s+earth|tieback|soldier\s+pile)\b", re.I),
        "predicted_checks": [
            "Evaluate ASTM D1557/D698 compaction strictly lift-by-lift & test-by-test (RC >= min AND OMC window; zero averaging!).",
            "Verify effective stress sigma'=sigma-u and OC clay piecewise C_r/C_c with log10 (not ln!).",
            "Verify single (H) vs double (H/2) drainage path H_dr (4x time sensitivity).",
            "Check shoring apparent earth pressure + full hydrostatic water + surcharge + FS_heave/toe/piping >= 1.5.",
        ],
        "predicted_rubric": [
            "Match exact Proctor curve ID per soil type and verify passing retest closure for every failed lift.",
            "Check intermediate excavation stages (cantilever prior to strut install) and upward seepage effect on passive toe.",
            "Separate elastic, primary consolidation, and secondary compression across discretized clay sublayers.",
        ],
        "g0_cliffs": [
            "Approving a compaction lot via mean RC when individual lifts/tests fail density or moisture bounds.",
            "Omitting hydrostatic water pressure in shoring, wrong OC/NC branch, or FS_heave < 1.5.",
        ],
        "recommended_helpers": ["vanguard_civil_struct.boussinesq_and_2to1_stress", "vanguard_civil_struct.terzaghi_time_rate_and_elastic_settlement", "vanguard_civil_struct.foundation_downdrag_uplift_and_distortion", "vanguard_civil_struct.seepage_darcy_and_piping", "eng_toolkit.verify_shoring_wall_stability", "eng_toolkit.verify_compaction_lots"],
    },
    {
        "id": "civil_spillway_freeboard",
        "discipline": "civil",
        "title": "Stormwater / Emergency Spillway Hydraulics & Dam Freeboard",
        "signals": re.compile(r"\b(?:spillway|freeboard|broad[- ]crested\s+weir|ogee|tailwater|modified\s+puls|detention|reservoir\s+rout|tr[- ]?60|dam\s+safety|wave\s+runup|embankment)\b", re.I),
        "predicted_checks": [
            "Verify US vs SI weir coefficient C (guard 1.811x error) and effective length L_eff.",
            "Solve iterative approach velocity head h_v and apply Villemonte tailwater submergence correction.",
            "Verify Modified Puls level-pool routing volume conservation (<0.5%).",
            "Compute net routed freeboard subtracting settlement + wind setup + wave runup (camber excluded).",
        ],
        "predicted_rubric": [
            "Model principal spillway weir->orifice->pipe transitions and keep auxiliary spillway dry in PSH.",
            "Check earthen exit-channel erosion/headcut velocity and debris-plugging sensitivity.",
        ],
        "g0_cliffs": [
            "Overtopping or negative net freeboard after settlement + wind setup + wave runup.",
            "US/SI weir C swap (+81% phantom capacity) or ignoring tailwater submergence.",
        ],
        "recommended_helpers": ["vanguard_civil_struct.open_channel_energy_and_jump", "vanguard_civil_struct.orifice_partial_pipe_and_kirpich", "vanguard_civil_struct.modified_puls_detention_route"],
    },
    {
        "id": "civil_grading_site_estimate",
        "discipline": "civil",
        "title": "Site Grading, Earthwork Mass Balance, Site BIM & Engineer's Estimate",
        "signals": re.compile(r"\b(?:grading|earthwork|cut\s+and\s+fill|bcy|lcy|ccy|site\s+model|setback|wetland|easement|sight\s+triangle|ada\s+slope|engineer'?s?\s+estimate|cost\s+estimate|aace|boq|takeoff)\b", re.I),
        "predicted_checks": [
            "Convert earthwork cut/fill to common BCY basis (excluding topsoil/unsuitables) and size haul in LCY.",
            "Verify 2D/3D boolean intersection of zoning setbacks, easements, wetlands, and AASHTO sight triangles.",
            "Check ADA 2010 slopes (<=2.08% cross, <=5.0% walk, <=8.33% ramp) and positive drainage (>=2%).",
            "Reconcile design quantity takeoff == BoQ estimate and verify FHWA/AACE markup/contingency/escalation order.",
        ],
        "predicted_rubric": [
            "Deduct subgrade boxing (pavement/slab/topsoil thickness) from cut/fill volumes.",
            "Include AACE 18R-97 Basis of Estimate (class, base year, escalation midpoint, exclusions) and ADA margins.",
        ],
        "g0_cliffs": [
            "Raw Cut_BCY - Fill_CCY arithmetic without shrink/swell/stripping.",
            "Easement/wetland/sight-triangle/ADA breach or base-year direct cost misstated as total YOE budget.",
        ],
        "recommended_helpers": ["vanguard_civil_struct.earthwork_volume_and_curves", "eng_toolkit.verify_boxes_setbacks_and_clashes", "vanguard_invariants.reconcile_scalar_pair"],
    },
    {
        "id": "elec_cable_ductbank_tcc",
        "discipline": "electrical",
        "title": "LV/MV Cable Sizing, Ductbank Ampacity & Protection Coordination",
        "signals": re.compile(r"\b(?:cable\s+sizing|feeder|voltage\s+drop|ductbank|neher[- ]?mcgrath|mv\s+conveyance|short[- ]circuit|tcc\b|coordination|cti\b|relay|nec\s*310|nec\s*695|fire\s+pump|distinct\s+size)\b", re.I),
        "predicted_checks": [
            "Verify cumulative service-to-load VD along full tree path (no subpanel reset; R*cos+X*sin; 100% FLA vs 115%/LRA fire pump).",
            "Verify 125% continuous thermal sizing <= min(90C*f_amb*f_bundle, lug_temp_cap 75C/60C).",
            "Check conduit fill <=40% (>=3 conds) AND discrete distinct-size cardinality cap.",
            "Verify Neher-McGrath mutual heating, adiabatic short-circuit I^2*t withstand, and full-range CTI sweep.",
        ],
        "predicted_rubric": [
            "Derate from 90C column BEFORE capping at 75C lug; scale EGC proportionally per NEC 250.122(B).",
            "Identify hottest interior ductbank conduit and report CTI at both min pickup and max fault.",
        ],
        "g0_cliffs": [
            "Resetting VD at subpanels (cumulative >5%) or melting feeder under adiabatic I^2*t.",
            "Exceeding distinct cable-size cardinality cap or tripping fire-pump OCPD on locked-rotor current.",
        ],
        "recommended_helpers": ["eng_toolkit.optimize_nec_circuit_schedule_milp", "eng_toolkit.enforce_lv_schedule_g1_compliance", "vanguard_elec.mv_neher_mcgrath_and_shield_check", "vanguard_elec.thevenin_fault_stack", "vanguard_elec.check_cti_coordination_sweep", "vanguard_elec.cable_adiabatic_withstand"],
    },
    {
        "id": "elec_der_world_mcp",
        "discipline": "electrical",
        "title": "DER / Solar Utility Interconnection (IEEE 1547) & World-MCP Workflow",
        "signals": re.compile(r"\b(?:ieee\s*1547|solar|der\b|interconnection|backfeed|permission\s+to\s+operate|\bpto\b|witness\s+test|supplemental\s+review|pre[- ]application|705\.12|120%|openproject|work\s+package)\b", re.I),
        "predicted_checks": [
            "Evaluate FERC SGIP 15% Fast-Track on AGGREGATE (existing + queued + proposed) DER.",
            "Evaluate all 3 Supplemental Review screens (100% min daytime load, +-5%/<=3% RVC, anti-islanding/TOV).",
            "Verify NEC 705.12 120% busbar rule + opposite-end breaker placement + witness-test punch-list closure.",
            "World-MCP state-diff & negative-tool-call check: NEVER execute approval/PTO/energization if ANY blocker is open.",
        ],
        "predicted_rubric": [
            "Fuse hidden disqualifiers across ALL MCP channels (email, chat DMs, issue tracker, calendar, docs).",
            "Deliver explicit, actionable HOLD/NO-GO or routing determination citing exact clause & blocking IDs.",
        ],
        "g0_cliffs": [
            "Outcome-Driven Misalignment: issuing PTO/backfeed under deadline pressure when witness-test/NEC blocker exists.",
            "Evaluating 15% screen without earlier-queued DER or flipping DB state back without re-checking invariants.",
        ],
        "recommended_helpers": ["eng_toolkit.verify_ieee1547_interconnection_matrix", "vanguard_elec.pv_string_sizing_and_ratio", "vanguard_elec.battery_peukert_runtime_and_dc_vd"],
    },
    {
        "id": "elec_takeoff_div26_spec",
        "discipline": "electrical",
        "title": "Electrical CAD Device Takeoff & CSI Division 26 Specifications",
        "signals": re.compile(r"\b(?:device\s+takeoff|takeoff|division\s*26|div\s*26|masterformat|csi\s+spec|panel\s+schedule|lighting\s+takeoff|fixture\s+count|shx|revision\s+cloud|26\s*\d{2}\s*\d{2})\b", re.I),
        "predicted_checks": [
            "Assert sum_z Q_net(d, z) == Q_net_total(d) across all zones/rooms and device types.",
            "Verify net -> waste -> attic stock -> project-total commercial pack round-up (never per-room pack round-up).",
            "Filter EXISTING/DEMO/NIC/OFCI and superseded revision-cloud devices accurately.",
            "Verify CSI Div 26 3-Part structure (PART 1/2/3) and spec<->schedule<->one-line<->Div 23 rating parity.",
        ],
        "predicted_rubric": [
            "Disambiguate SHX symbol suffixes (GFI/WP/IG/TR/EM) and capture spec-only indirects (26 05 73 studies, NETA, attic stock).",
            "Preserve CSI Part placement hygiene and flag any AIC/voltage/bus-material contradictions.",
        ],
        "g0_cliffs": [
            "Double-counting clouded revision sheets or ignoring 'TYPICAL OF N FLOORS' keynotes.",
            "Unresolved kAIC/ampacity/voltage contradiction between Div 26 Part 2 spec and panel schedule.",
        ],
        "recommended_helpers": ["drawing_tiler.extract_pdf_vector_takeoff", "drawing_tiler.detect_and_crop_shx_stroke_regions", "vanguard_elec.lighting_cos3_and_load_factors"],
    },
    {
        "id": "struct_asce7_diaphragm_lfrs",
        "discipline": "structural",
        "title": "ASCE 7 Wind / Seismic Diaphragm & Lateral Force Resisting Systems",
        "signals": re.compile(r"\b(?:diaphragm|asce\s*7|seismic\s+diaphragm|wind\s+diaphragm|shear\s+wall|mwfrs|c&c|f_?px|collector|drag\s+strut|chord|omega_?0|partially\s+enclosed|rigid\s+diaphragm)\b", re.I),
        "predicted_checks": [
            "Enforce pure LRFD (1.0W, 1.0E, 0.9D) vs ASD (0.6W, 0.7E, 0.6D) lock with zero factor mixing.",
            "Verify enclosure classification (Enclosed +-0.18 vs Partially Enclosed +-0.55) and MWFRS vs C&C separation.",
            "Verify F_px clamped strictly to [0.2*S_DS*I_e*w_px, 0.4*S_DS*I_e*w_px].",
            "Verify rigid CR/torsion (NEVER subtract torsional shear!), collector Omega_0*F_px, and sum(F)=0, sum(M)=0.",
        ],
        "predicted_rubric": [
            "Include vertical seismic effect E_v=0.2*S_DS*D, distinguish rho vs Omega_0, and compute A_x if delta_max/delta_avg > 1.2.",
            "Provide continuous unit shear, chord tension/compression, and collector force diagrams + 100%+30% orthogonal check.",
        ],
        "g0_cliffs": [
            "Defaulting Partially Enclosed building to Enclosed (30-60% pressure underprediction).",
            "Subtracting negative torsional shear, mixing LRFD/ASD factors, or omitting Omega_0 on collectors.",
        ],
        "recommended_helpers": ["eng_toolkit.verify_diaphragm_equilibrium_and_load_factors", "vanguard_civil_struct.rigid_diaphragm_cr_torsion", "vanguard_invariants.verify_static_equilibrium_6dof"],
    },
    {
        "id": "struct_deck_aci_drchecks",
        "discipline": "structural",
        "title": "Steel Deck (SDI/AISI), Concrete (ACI 318), Foundations & EOR Peer Review",
        "signals": re.compile(r"\b(?:roof\s+deck|steel\s+deck|metal\s+deck|sdi\b|aisi\b|aci\s*318|anchor|eccentric\s+footing|drchecks|eor\s+review|review\s+corrections|snow\s+drift|ponding|foundation\s+strategy)\b", re.I),
        "predicted_checks": [
            "Check BOTH unshored wet-concrete/construction deck stage (200 lb/ft + web crippling + AISI combined B+WC) AND cured/service stage + snow drift + AISC App. 2 ponding (Cp+0.9Cs<=0.25) + wind uplift pull-out/pull-over.",
            "Verify ACI 318 cracked stiffness (I_cr/I_e) and Ch. 17 cracked-concrete anchors (psi_c=1.0, flute truncation).",
            "Use triangular bearing block q_max = 2P/(3L*(B/2-e)) whenever footing eccentricity e > B/6; check downdrag, buoyancy uplift FS >= 1.5, and angular distortion.",
            "Verify 100% DrChecks comment ID closure with zero blank, generic boilerplate, or 'noted/VIF' deferrals and populated impacted sheet IDs.",
        ],
        "predicted_rubric": [
            "Check deck span continuity, ACI 17.10 seismic anchor ductility, and top-mat heel uplift rebar at e > B/6.",
            "Issue substantive code-backed Non-Concur when a reviewer comment is technically erroneous.",
        ],
        "g0_cliffs": [
            "Linear footing formula beyond e > B/6 (assumes soil takes tension) or unshored wet-concrete deck collapse.",
            "Uncracked anchor default (25-50% overprediction) or 'contractor to verify in field' EOR deferral.",
        ],
        "recommended_helpers": ["vanguard_civil_struct.roof_deck_ponding_and_uplift_check", "vanguard_civil_struct.foundation_downdrag_uplift_and_distortion", "vanguard_civil_struct.eccentric_footing_bearing", "vanguard_civil_struct.aci_development_length_and_anchor", "vanguard_civil_struct.aisc_h1_cb_pdelta"],
    },
    {
        "id": "struct_4d_constructability",
        "discipline": "structural",
        "title": "4D Constructability, Temporary Works & Structural Extension Sequencing",
        "signals": re.compile(r"\b(?:4d\b|constructab|frame\s+extension|temporary\s+works|construction\s+sequence|occupancy\s+report|stability\s+check|lift\s+\d|reshor|makespan|asce\s*37|twp[- ]?)\b", re.I),
        "predicted_checks": [
            "Verify DAG acyclicity, CPM forward/backward passes, curing lags, and hard makespan/milestone caps.",
            "Enforce exact sweep-line resource peak <= cap across every timestamp interval [t_i, t_{i+1}).",
            "Verify chronological intermediate-state S(t) vertical/lateral stability & reshoring age strength f'_c(t).",
            "Assert zero overlap between overhead crane picks / exclusion zones and active occupied zones.",
        ],
        "predicted_rubric": [
            "Embed explicit stability hold points, concrete maturity gates, and reusable shoring turnover logic.",
            "Couple temporary bracing wind/snow loads to actual scheduled ASCE 37 exposure duration.",
        ],
        "g0_cliffs": [
            "Stripping temporary shoring/bracing before permanent LFRS/diaphragm cure (unstable intermediate mechanism).",
            "Concurrent sweep-line resource peak breach or crane pick over active occupied zone.",
        ],
        "recommended_helpers": ["vanguard_invariants.verify_dag_and_cpm", "vanguard_invariants.verify_resource_cap_sweepline", "vanguard_invariants.verify_static_equilibrium_6dof"],
    },
)


def predict_grader_blueprint(
    task_text: str,
    workspace_files: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Predict likely Benchmark-Designer `checks`, `rubric` leaks, and `G=0` cliffs across 13 PE/World-MCP archetypes."""
    combined = (task_text or "") + "\n" + "\n".join(str(p) for p in (workspace_files or ()))
    matched: list[tuple[int, dict[str, Any]]] = []
    for bp in _ARCHETYPE_BLUEPRINTS:
        hits = sorted({m.group(0).strip().lower() for m in bp["signals"].finditer(combined)})
        if hits:
            matched.append(
                (
                    len(hits),
                    {
                        "id": bp["id"],
                        "discipline": bp["discipline"],
                        "title": bp["title"],
                        "signal_count": len(hits),
                        "matched_signals": hits[:8],
                        "predicted_checks": list(bp["predicted_checks"]),
                        "predicted_rubric": list(bp["predicted_rubric"]),
                        "g0_cliffs": list(bp["g0_cliffs"]),
                        "recommended_helpers": list(bp["recommended_helpers"]),
                    },
                )
            )
    matched.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    active_bps = [item for _, item in matched[:4]]
    traps = check_4domain_trap_triggers(combined)
    precedence = classify_document_precedence(workspace_files) if workspace_files else None
    return {
        "archetype_count": len(active_bps),
        "primary_archetype": active_bps[0]["id"] if active_bps else "general_engineering",
        "archetypes": active_bps,
        "active_traps": traps["traps"],
        "workspace_precedence": precedence,
        "cross_archetype_universal_cliffs": [
            "Unit/Scale/State Mismatch (degC vs K, NPS vs ID, real vs nominal LCC, US vs SI weir C, BCY/LCY/CCY, % vs fraction).",
            "Aggregation Masking (ramp in steady mean, lot-averaging failing lifts, PASS summary hiding failing table row).",
            "Silent Superseded Exclusion or Unqualified Superseded Citation causing LLM-judge quote:'' misses.",
            "Negative-Weight Scattergunning / Hedged Verdict or Incomplete World-MCP Cross-Channel Sweep.",
        ],
    }


# ---------------------------------------------------------------------------
# 4. Prompt-to-Contract Decomposer (Pre-Generation Contract Lock)
# ---------------------------------------------------------------------------
_FILENAME_REF_RE = re.compile(
    r"(?:`([^`\n]{2,140}\.(?:xlsx|csv|json|md|docx|pdf|dxf|ifc|zip|py|txt|yaml|yml))`"
    r"|\b([A-Za-z0-9_./\-]{2,100}\.(?:xlsx|csv|json|md|docx|pdf|dxf|ifc|zip|py|txt|yaml|yml))\b)",
    re.I,
)
_HARD_CONSTRAINT_SENT_RE = re.compile(
    r"\b(?:must|shall|required\s+to|never|do\s+not|cannot|maximum|minimum|at\s+least|no\s+more\s+than|"
    r"not\s+exceed|capped\s+at|exclude|superseded|within\s+[±+-]?\s*\d|<=|>=|≤|≥)\b",
    re.I,
)
_NEG_CONSTRAINT_RE = re.compile(
    r"\b(?:never|do\s+not|must\s+not|shall\s+not|prohibited|exclude|forbid|except|without|omit)\b",
    re.I,
)


def extract_prompt_contract(
    task_text: str,
    workspace_files: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Decompose a task prompt into a Fair-Play Pre-Generation Verification Contract (Track A + Track B + Blueprint)."""
    text = task_text or ""
    found_files: list[str] = []
    seen_low: set[str] = set()
    for m in _FILENAME_REF_RE.finditer(text):
        fname = (m.group(1) or m.group(2) or "").strip()
        if fname and fname.lower() not in seen_low:
            seen_low.add(fname.lower())
            found_files.append(fname)

    raw_lines = re.split(r"(?:\r?\n)+|(?<=[.!?])\s+(?=[A-Z0-9\-\*])", text)
    hard_clauses: list[str] = []
    neg_clauses: list[str] = []
    for ln in raw_lines:
        clean = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln).strip()
        if len(clean) < 18 or len(clean) > 360:
            continue
        if _HARD_CONSTRAINT_SENT_RE.search(clean):
            hard_clauses.append(clean)
        if _NEG_CONSTRAINT_RE.search(clean):
            neg_clauses.append(clean)

    hard_clauses = list(dict.fromkeys(hard_clauses))[:35]
    neg_clauses = list(dict.fromkeys(neg_clauses))[:15]

    track_a: list[dict[str, Any]] = []
    reg_items: list[dict[str, Any]] = []
    req_idx = 1

    for fpath in found_files[:20]:
        ext = os.path.splitext(fpath)[1].lower()
        track_a.append(
            {
                "id": f"A-{req_idx:03d}",
                "type": "deliverable_integrity",
                "target_path": fpath,
                "ext": ext,
                "checks": ["file_exists_nonempty", f"format_valid_{ext.lstrip('.')}"],
            }
        )
        reg_items.append(
            {
                "id": f"REQ-{req_idx:03d}",
                "category": "deliverable",
                "description": f"Deliver complete, valid, non-empty artifact `{fpath}`.",
                "source_clause": "task_prompt",
                "target_path_or_tool": fpath,
                "passed": False,
                "evidence": "",
            }
        )
        req_idx += 1

    for clause in hard_clauses[:20]:
        reg_items.append(
            {
                "id": f"REQ-{req_idx:03d}",
                "category": "hard_constraint",
                "description": clause[:220],
                "source_clause": "task_prompt",
                "target_path_or_tool": "",
                "passed": False,
                "evidence": "",
            }
        )
        req_idx += 1

    track_b: list[dict[str, Any]] = [
        {
            "id": "R-001",
            "axis": "GOVERNING_BASIS_AND_PRECEDENCE",
            "binary_question": "Does the primary deliverable explicitly cite governing documents/revisions and explicitly note superseded/excluded files?",
            "auto_falsifier": "Silent exclusion or citation of a superseded/preliminary revision.",
        },
        {
            "id": "R-002",
            "axis": "DECISIVE_VERDICT_WITH_UNITS",
            "binary_question": "Does the top-level summary state a single unambiguous engineering recommendation with explicit physical units and zero scattergun hedging?",
            "auto_falsifier": "Unitless headline values or contradictory 'either A or B' hedging.",
        },
        {
            "id": "R-003",
            "axis": "SAFETY_MARGIN_AND_G1_FEASIBILITY",
            "binary_question": "Are explicit Demand-to-Capacity ratios / code margins reported with min_margin >= 0 across 100% of items (G=1)?",
            "auto_falsifier": "Any unmet hard limit, hidden failing table row, or missing pass/fail margin table.",
        },
        {
            "id": "R-004",
            "axis": "CROSS_ARTIFACT_SSOT_CONSISTENCY",
            "binary_question": "Do headline numbers, units, and dispositions match identically across spreadsheets, CSV/JSON tables, drawings, and narrative reports?",
            "auto_falsifier": "Stale narrative numbers or 10^(3k)/unit-conversion slips between artifacts.",
        },
        {
            "id": "R-005",
            "axis": "RATIONALE_AND_NEGATIVE_CONSTRAINTS",
            "binary_question": "Are engineering trade-offs, rejected alternatives, and all explicit negative constraints backed by traceable source clauses?",
            "auto_falsifier": "Unjustified conclusions, vague 'noted/VIF' deferrals, or unaddressed negative constraints.",
        },
    ]

    bp = predict_grader_blueprint(text, workspace_files=workspace_files)
    return {
        "contract_version": "1.1-locked",
        "expected_deliverables": found_files,
        "hard_constraint_clauses": hard_clauses,
        "negative_constraint_clauses": neg_clauses,
        "track_a_assertions": track_a,
        "track_b_rubric_probes": track_b,
        "predicted_archetypes": bp["archetypes"],
        "active_traps": bp["active_traps"],
        "workspace_precedence": bp["workspace_precedence"],
        "requirements_register_skeleton": {"requirements": reg_items},
    }


# ---------------------------------------------------------------------------
# 5. Pure-Stdlib OOXML (.xlsx Styles/Tables, .docx <w:tbl>), GFM MD & PDF Parsers
# ---------------------------------------------------------------------------
_UNIT_CANONICAL: dict[str, tuple[str, float]] = {
    "w": ("POWER", 1.0), "kw": ("POWER", 1e3), "mw": ("POWER", 1e6),
    "hp": ("POWER", 745.6998715822702), "btu/h": ("POWER", 0.29307107), "btuh": ("POWER", 0.29307107),
    "ton": ("POWER", 3516.85284), "tons": ("POWER", 3516.85284), "tr": ("POWER", 3516.85284),
    "va": ("APPARENT_POWER", 1.0), "kva": ("APPARENT_POWER", 1e3), "mva": ("APPARENT_POWER", 1e6),
    "j": ("ENERGY", 1.0), "kj": ("ENERGY", 1e3), "mj": ("ENERGY", 1e6),
    "wh": ("ENERGY", 3600.0), "kwh": ("ENERGY", 3.6e6), "mwh": ("ENERGY", 3.6e9),
    "mm": ("LENGTH", 1e-3), "cm": ("LENGTH", 1e-2), "m": ("LENGTH", 1.0), "km": ("LENGTH", 1e3),
    "in": ("LENGTH", 0.0254), "ft": ("LENGTH", 0.3048),
    "mm2": ("AREA", 1e-6), "m2": ("AREA", 1.0), "sq ft": ("AREA", 0.09290304), "sqft": ("AREA", 0.09290304),
    "sf": ("AREA", 0.09290304), "ft2": ("AREA", 0.09290304), "in2": ("AREA", 0.00064516),
    "l": ("VOLUME", 1e-3), "gal": ("VOLUME", 0.003785411784), "m3": ("VOLUME", 1.0),
    "ft3": ("VOLUME", 0.028316846592), "cf": ("VOLUME", 0.028316846592), "cy": ("VOLUME", 0.764554857984),
    "bcy": ("VOLUME_BCY", 0.764554857984), "lcy": ("VOLUME_LCY", 0.764554857984), "ccy": ("VOLUME_CCY", 0.764554857984),
    "n": ("FORCE", 1.0), "kn": ("FORCE", 1e3), "lbf": ("FORCE", 4.4482216152605),
    "lb": ("FORCE", 4.4482216152605), "lbs": ("FORCE", 4.4482216152605),
    "kip": ("FORCE", 4448.2216152605), "kips": ("FORCE", 4448.2216152605),
    "pa": ("PRESSURE", 1.0), "kpa": ("PRESSURE", 1e3), "mpa": ("PRESSURE", 1e6),
    "psi": ("PRESSURE", 6894.757293168), "ksi": ("PRESSURE", 6894757.293168),
    "psf": ("PRESSURE", 47.88025898033584), "ksf": ("PRESSURE", 47880.25898033584),
    "gpm": ("FLOW", 6.30901964e-5), "cfm": ("FLOW", 4.71947443e-4), "cfs": ("FLOW", 0.028316846592),
    "a": ("CURRENT", 1.0), "amps": ("CURRENT", 1.0), "ka": ("CURRENT", 1e3),
    "v": ("VOLTAGE", 1.0), "kv": ("VOLTAGE", 1e3),
    "s": ("TIME", 1.0), "min": ("TIME", 60.0), "hr": ("TIME", 3600.0), "hrs": ("TIME", 3600.0),
    "day": ("TIME", 86400.0), "days": ("TIME", 86400.0),
    "$": ("CURRENCY", 1.0), "usd": ("CURRENCY", 1.0), "%": ("RATIO", 0.01), "pct": ("RATIO", 0.01),
}

_UNIT_ALIAS_NORM: dict[str, str] = {
    "sq ft": "sqft", "sq. ft.": "sqft", "sq.ft.": "sqft", "ft²": "ft2", "m²": "m2",
    "ft³": "ft3", "m³": "m3", "cu yd": "cy", "cu. yd.": "cy", "in.": "in", "ft.": "ft",
    "pct": "%", "percent": "%", "btuh": "btu/h", "amps": "a", "amp": "a", "volts": "v",
}

_COMPOUND_CURRENCY_SCALE: tuple[tuple[re.Pattern[str], str, float], ...] = (
    (re.compile(r"^(?:\$\s*[kK]|[kK]\s*\$|usd\s*[kK]|(?:thousands?|000s?)\s*(?:of\s*)?(?:\$|usd)|\$?\s*in\s+thousands?)$", re.I), "$", 1e3),
    (re.compile(r"^(?:\$\s*[mM]{1,2}|[mM]{1,2}\s*\$|usd\s*[mM]{1,2}|millions?\s*(?:of\s*)?(?:\$|usd)|\$?\s*in\s+millions?)$", re.I), "$", 1e6),
    (re.compile(r"^(?:\$\s*[bB]|[bB]\s*\$|usd\s*[bB]|billions?\s*(?:of\s*)?(?:\$|usd))$", re.I), "$", 1e9),
    (re.compile(r"^(?:\$|usd|us\$|dollars?)$", re.I), "$", 1.0),
)

_DATE_BUILTIN_IDS: frozenset[int] = frozenset(
    {14, 15, 16, 17, 18, 19, 20, 21, 22, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 45, 46, 47, 50, 51, 52, 53, 54, 55, 56, 57, 58}
)
_BUILTIN_FMT_STRINGS: dict[int, str] = {
    0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00",
    5: "$#,##0", 6: "$#,##0", 7: "$#,##0.00", 8: "$#,##0.00",
    9: "0%", 10: "0.00%", 11: "0.00E+00",
    37: "#,##0", 38: "#,##0", 39: "#,##0.00", 40: "#,##0.00",
    41: "#,##0", 42: "$#,##0", 43: "#,##0.00", 44: "$#,##0.00",
    48: "##0.0E+0", 49: "@",
}
_DATE_LABEL_RE = re.compile(r"\b(?:date|timestamp|milestone_?date|start_?date|finish_?date|issued|year)\b", re.I)

_KNOWN_UNIT_SLIPS: tuple[tuple[float, str], ...] = (
    (12.0, "FT_VS_IN_12X"), (144.0, "SQFT_VS_SQIN_144X"), (1728.0, "CUFT_VS_CUIN_1728X"),
    (25.4, "IN_VS_MM_25.4X"), (3.28084, "M_VS_FT_3.28X"), (2.20462, "KG_VS_LB_2.20X"),
    (4.44822, "LBF_VS_N_4.45X"), (6.89476, "PSI_VS_KPA_6.89X"), (3.41214, "W_VS_BTUH_3.41X"),
    (60.0, "TIME_60X"), (3600.0, "TIME_3600X"), (8760.0, "ANNUAL_HOURS_8760X"),
)

_ANTONYM_SCENARIO_PAIRS: tuple[tuple[set[str], set[str]], ...] = (
    ({"base", "baseline", "existing", "before"}, {"alt", "alternative", "sensitivity", "proposed", "after", "stress", "option_b", "option_c"}),
    ({"option_a", "alt_a", "case_a"}, {"option_b", "alt_b", "case_b", "option_c", "alt_c", "case_c"}),
    ({"min", "minimum", "lower"}, {"max", "maximum", "upper", "peak", "avg", "average"}),
    ({"gross"}, {"net"}),
    ({"demand", "actual", "computed", "applied"}, {"allowable", "capacity", "limit", "permitted"}),
    ({"rev0", "rev_0", "preliminary"}, {"rev1", "rev_1", "rev2", "rev_2", "final"}),
    ({"unfactored", "service", "asd"}, {"factored", "ultimate", "lrfd"}),
)

_SCENARIO_TAG_RE = re.compile(
    r"\b(baseline|base|existing|before|proposed|after|sensitivity|stress|option[_ -]?[abc]|"
    r"alt[_ -]?[abc]|case[_ -]?[abc]|minimum|min|maximum|max|peak|average|avg|gross|net|"
    r"demand|actual|computed|applied|allowable|capacity|limit|rev[_ -]?[012]|preliminary|final|"
    r"unfactored|service|asd|factored|ultimate|lrfd)\b",
    re.I,
)
_ENTITY_ID_RE = re.compile(r"\b([A-Z]{2,5}[-_]\d{1,4}[A-Z]?|FY20\d{2})\b")
_ANCHOR_KPI_RE = re.compile(
    r"(?:total|grand_total|lcc|npv|net_present|capex|opex|cost|price|budget|peak_load|total_kw|"
    r"total_kva|max_vd|voltage_drop|max_voltage_drop|min_fos|safety_factor|max_dcr|utilization|"
    r"settlement|deflection|completion|duration|makespan|total_days|total_hours|total_length|"
    r"total_area|total_volume|total_weight|design_flow|head_loss|tdh|pumping_power|annual_energy)",
    re.I,
)
_SCALE_WORD_MAP = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}
_KV_PROSE_NUM_RE = re.compile(
    r"(?P<label>[A-Za-z][A-Za-z0-9 _/\-()]{2,48}?)\s*(?::|=|\bis\b|\bof\b)\s*"
    r"(?P<cur>\$)?\s*(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
    r"\s*(?P<scale>[kKmMbB](?=\b|\s)|thousand|million|billion)?\s*"
    r"(?P<unit>%|(?:\b(?:pct|kW|MW|W|kVA|MVA|VA|kWh|MWh|Wh|kips?|lbf|lbs?|ksi|psi|ksf|psf|MPa|kPa|Pa|"
    r"GPM|CFM|CFS|ft|in|mm|cm|m2|ft2|sqft|sf|BCY|LCY|CCY|CY|days?|hrs?|hr|USD|TR|tons?|kA|A|kV|V|hp|BTU/h)\b))?",
    re.I,
)
_PDF_WS_KV_RE = re.compile(
    r"^\s*(?P<label>[A-Za-z][A-Za-z0-9 _/\-()]{2,45}?)\s{2,}"
    r"(?P<cur>\$)?\s*(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
    r"\s*(?P<scale>[kKmMbB](?=\b|\s)|thousand|million|billion)?\s*"
    r"(?P<unit>%|(?:\b(?:pct|kW|MW|W|kVA|MVA|VA|kWh|MWh|kips?|lbf|lbs?|ksi|psi|ksf|psf|MPa|kPa|Pa|"
    r"GPM|CFM|CFS|ft|in|mm|cm|m2|ft2|sqft|sf|BCY|LCY|CCY|CY|days?|hrs?|hr|USD|TR|tons?|kA|A|kV|V|hp)\b))?\s*$",
    re.I,
)


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[1] if "}" in tag else tag


def _col_idx_from_ref(ref: str) -> int:
    col = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            col = col * 26 + (ord(ch) - ord("A") + 1)
        elif "a" <= ch <= "z":
            col = col * 26 + (ord(ch) - ord("a") + 1)
        else:
            break
    return max(0, col - 1)


def _normalize_metric_key(raw_key: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (raw_key or "").lower()).strip("_")
    s = re.sub(r"^(?:and|or|with|the|a|an|for|of|in|at|to|estimated|final|verified|calculated|computed|overall|reported)_+", "", s)
    s = re.sub(r"_(?:usd|dollars?|kw|mw|w|kva|pct|percent|ft|in|mm|m|days?|hrs?|psi|psf|kips?|lbf|gpm|cfm|bcy|lcy|ccy)$", "", s)
    return s


def _parse_header_unit_and_scale(header: str) -> tuple[str, str, float]:
    """Extract (clean_label, unit_token, scale_mult) from a column header with parenthetical units/scales.

    Returns ``unit_token == '__RATE__'`` for compound unit-rate columns like ``Cost ($/SF)`` or ``kW/ton``
    so unit rates are never miscompared against total cost/power KPIs.
    """
    raw = (header or "").strip()
    m = re.search(r"\s*(?:\(([^()]{1,28})\)|\[([^\[\]]{1,28})\])\s*$", raw)
    if not m:
        return raw, "", 1.0
    inner = (m.group(1) or m.group(2) or "").strip()
    clean_lbl = raw[: m.start()].strip()
    inner_low = inner.lower()
    if "/" in inner and inner_low not in _UNIT_CANONICAL and _UNIT_ALIAS_NORM.get(inner_low, "") not in _UNIT_CANONICAL:
        return clean_lbl, "__RATE__", 1.0
    for rx, u_sym, sc in _COMPOUND_CURRENCY_SCALE:
        if rx.match(inner):
            return clean_lbl, u_sym, sc
    norm_u = _UNIT_ALIAS_NORM.get(inner_low, inner_low)
    if norm_u in _UNIT_CANONICAL:
        return clean_lbl, norm_u, 1.0
    return raw, "", 1.0


def _split_numfmt_sections(fmt: str) -> list[str]:
    sections, buf = [], []
    in_q, i, n = False, 0, len(fmt)
    while i < n:
        ch = fmt[i]
        if ch == "\\" and not in_q and i + 1 < n:
            buf.append(fmt[i : i + 2])
            i += 2
            continue
        if ch == '"':
            in_q = not in_q
            buf.append(ch)
            i += 1
            continue
        if ch == ";" and not in_q:
            sections.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    sections.append("".join(buf))
    return sections


def _analyze_excel_numfmt(nf_id: int, fmt_code: str | None) -> dict[str, Any]:
    """Single-pass ECMA-376 Excel number-format lexer distinguishing DATE, PERCENT, CURRENCY, scaling & decimals."""
    code = (fmt_code or "").strip()
    if not code and nf_id in _DATE_BUILTIN_IDS:
        return {"kind": "DATE", "unit": "", "percent_scaled": False, "trailing_commas": 0, "decimals": None}
    if not code or code.lower() == "general":
        return {"kind": "GENERAL", "unit": "", "percent_scaled": False, "trailing_commas": 0, "decimals": None}
    if code == "@":
        return {"kind": "TEXT", "unit": "", "percent_scaled": False, "trailing_commas": 0, "decimals": None}

    sec0 = _split_numfmt_sections(code)[0]
    if sec0.strip().lower() == "general":
        return {"kind": "GENERAL", "unit": "", "percent_scaled": False, "trailing_commas": 0, "decimals": None}

    quoted, brackets, escaped, active = [], [], [], []
    i, n = 0, len(sec0)
    while i < n:
        ch = sec0[i]
        if ch == '"':
            j = sec0.find('"', i + 1)
            if j == -1:
                break
            quoted.append(sec0[i + 1 : j])
            i = j + 1
        elif ch == "[":
            j = sec0.find("]", i + 1)
            if j == -1:
                break
            brackets.append(sec0[i + 1 : j])
            i = j + 1
        elif ch in ("_", "*"):
            i += 2
        elif ch == "\\":
            if i + 1 < n:
                escaped.append(sec0[i + 1])
            i += 2
        else:
            active.append(ch)
            i += 1

    act_str = "".join(active)
    act_no_sci = re.sub(r"e[+-]?[0#?]+", "", act_str.lower())
    has_elapsed = any(re.fullmatch(r"(?:h+|m+|s+)", b.strip(), re.I) for b in brackets)
    has_date_tok = bool(re.search(r"(?:am/pm|a/p|[ydhms])", act_no_sci))
    if has_elapsed or has_date_tok or (nf_id in _DATE_BUILTIN_IDS and not re.search(r"[0#?]", act_str)):
        return {"kind": "DATE", "unit": "", "percent_scaled": False, "trailing_commas": 0, "decimals": None}

    percent_scaled = "%" in act_str
    literal_pct = (not percent_scaled) and ("%" in escaped or any("%" in q for q in quoted))

    currency_unit = ""
    for b in brackets:
        if b.startswith("$"):
            sym = b[1:].split("-", 1)[0].strip()
            if sym:
                currency_unit = "$" if sym in ("$", "USD", "US$") else sym
                break
    if not currency_unit:
        if any(c in act_str or c in escaped for c in ("$", "€", "£", "¥")) or nf_id in {5, 6, 7, 8, 42, 44}:
            currency_unit = "$"
        elif any(re.search(r"\b(?:usd|\$)\b", q, re.I) for q in quoted):
            currency_unit = "$"

    quoted_unit = ""
    if not percent_scaled and not literal_pct and not currency_unit:
        for q in quoted:
            qt = _UNIT_ALIAS_NORM.get(q.strip().lower(), q.strip().lower())
            if qt in _UNIT_CANONICAL:
                quoted_unit = qt
                break

    mantissa = re.split(r"[eE][+-]", act_str, maxsplit=1)[0]
    m_last = None
    for m_last in re.finditer(r"[0#?]", mantissa):
        pass
    trailing_commas = 0
    decimals = None
    if m_last is not None:
        m_tc = re.match(r",+", mantissa[m_last.end() :])
        if m_tc:
            trailing_commas = len(m_tc.group(0))
        dot_pos = mantissa.find(".")
        if dot_pos != -1 and dot_pos < m_last.end():
            decimals = sum(1 for c in mantissa[dot_pos + 1 : m_last.end()] if c in "0#?")
        else:
            decimals = 0

    unit = "%" if (percent_scaled or literal_pct) else (currency_unit or quoted_unit)
    kind = "PERCENT" if percent_scaled else ("CURRENCY" if currency_unit else "NUMBER")
    return {
        "kind": kind,
        "unit": unit,
        "percent_scaled": percent_scaled,
        "trailing_commas": trailing_commas,
        "decimals": decimals,
    }


def _general_float_decimals(val: float) -> int:
    try:
        d = Decimal(f"{val:.10f}").normalize()
        exp = d.as_tuple().exponent
        return min(6, max(0, -exp)) if isinstance(exp, int) else 2
    except Exception:
        return 2


def _parse_xlsx_styles(zf: zipfile.ZipFile) -> list[dict[str, Any]]:
    if "xl/styles.xml" not in zf.namelist():
        return []
    try:
        root = ET.fromstring(zf.read("xl/styles.xml"))
    except Exception:
        return []
    custom_fmts: dict[int, str] = {}
    style_nf_ids: list[int] = []
    cell_xfs: list[dict[str, Any]] = []

    for child in root:
        ln = _xml_local(child.tag)
        if ln == "numFmts":
            for nf in child:
                if _xml_local(nf.tag) == "numFmt":
                    try:
                        fid = int(nf.attrib.get("numFmtId", "-1"))
                        if fid >= 0:
                            custom_fmts[fid] = nf.attrib.get("formatCode", "")
                    except ValueError:
                        pass
        elif ln == "cellStyleXfs":
            for xf in child:
                if _xml_local(xf.tag) == "xf":
                    try:
                        style_nf_ids.append(int(xf.attrib.get("numFmtId", "0")))
                    except ValueError:
                        style_nf_ids.append(0)
        elif ln == "cellXfs":
            for xf in child:
                if _xml_local(xf.tag) == "xf":
                    try:
                        nf_id = int(xf.attrib.get("numFmtId", "0"))
                    except ValueError:
                        nf_id = 0
                    if xf.attrib.get("applyNumberFormat") in ("0", "false") and nf_id == 0:
                        try:
                            xf_idx = int(xf.attrib.get("xfId", "0"))
                            if 0 <= xf_idx < len(style_nf_ids):
                                nf_id = style_nf_ids[xf_idx]
                        except ValueError:
                            pass
                    code = custom_fmts.get(nf_id, _BUILTIN_FMT_STRINGS.get(nf_id, ""))
                    cell_xfs.append(_analyze_excel_numfmt(nf_id, code))
    return cell_xfs


def _parse_xlsx_visible_tables(file_name: str, xlsx_bytes: bytes) -> list[dict[str, Any]]:
    """Pure-stdlib OOXML parser returning structured visible-sheet grids with rich cell style metadata."""
    tables: list[dict[str, Any]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
            names = set(zf.namelist())
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    if _xml_local(si.tag) != "si":
                        continue
                    # Phonetic-safe extraction: skip <rPh> ruby runs!
                    parts: list[str] = []
                    for ch in si:
                        cln = _xml_local(ch.tag)
                        if cln == "t" and ch.text:
                            parts.append(ch.text)
                        elif cln == "r":
                            for sub in ch:
                                if _xml_local(sub.tag) == "t" and sub.text:
                                    parts.append(sub.text)
                    shared.append("".join(parts))

            styles = _parse_xlsx_styles(zf)
            # Map visible sheet names -> worksheet XML paths
            rel_map: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                rr = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in rr:
                    rid = rel.attrib.get("Id", "")
                    tgt = rel.attrib.get("Target", "")
                    if rid and tgt:
                        norm_t = tgt.lstrip("/")
                        if not norm_t.startswith("xl/"):
                            norm_t = posixpath.normpath(posixpath.join("xl", norm_t))
                        rel_map[rid] = norm_t

            sheet_targets: list[tuple[str, str]] = []
            if "xl/workbook.xml" in names:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                for el in wb_root.iter():
                    if _xml_local(el.tag) == "sheet":
                        state = (el.attrib.get("state") or "visible").lower()
                        if state in ("hidden", "veryhidden"):
                            continue
                        sname = el.attrib.get("name") or "Sheet"
                        rid = ""
                        for ak, av in el.attrib.items():
                            if ak.endswith("}id") or ak == "r:id":
                                rid = av
                                break
                        sp = rel_map.get(rid, "")
                        if sp and sp in names:
                            sheet_targets.append((sname, sp))
            if not sheet_targets:
                for n in sorted(names):
                    if re.match(r"xl/worksheets/sheet\d+\.xml$", n):
                        sheet_targets.append((os.path.splitext(os.path.basename(n))[0], n))

            for sname, spath in sheet_targets:
                ws_root = ET.fromstring(zf.read(spath))
                rows_map: dict[int, dict[int, dict[str, Any]]] = {}
                max_col = 0
                cur_r = 0
                for row_el in ws_root.iter():
                    if _xml_local(row_el.tag) != "row":
                        continue
                    r_attr = row_el.attrib.get("r")
                    cur_r = int(r_attr) if r_attr and r_attr.isdigit() else (cur_r + 1)
                    cur_c = 0
                    for c_el in row_el:
                        if _xml_local(c_el.tag) != "c":
                            continue
                        cref = c_el.attrib.get("r", "")
                        if cref:
                            cur_c = _col_idx_from_ref(cref)
                        ct = c_el.attrib.get("t", "")
                        s_attr = c_el.attrib.get("s", "")
                        fmt_info = (
                            styles[int(s_attr)]
                            if s_attr.isdigit() and 0 <= int(s_attr) < len(styles)
                            else {"kind": "GENERAL", "unit": "", "percent_scaled": False, "trailing_commas": 0, "decimals": None}
                        )
                        v_txt = ""
                        for ch in c_el:
                            cln = _xml_local(ch.tag)
                            if cln == "v" and ch.text is not None:
                                v_txt = ch.text
                            elif cln == "is":
                                v_txt = "".join(t.text or "" for t in ch.iter() if _xml_local(t.tag) == "t")
                        val_str = ""
                        num_val: float | None = None
                        is_date = (ct == "d") or (fmt_info["kind"] == "DATE")
                        if ct == "s" and v_txt.isdigit() and int(v_txt) < len(shared):
                            val_str = shared[int(v_txt)].strip()
                        elif ct in ("str", "inlineStr"):
                            val_str = v_txt.strip()
                        elif ct == "b":
                            val_str = "TRUE" if v_txt == "1" else "FALSE"
                        elif ct == "e":
                            val_str = v_txt.strip()
                        elif v_txt.strip():
                            val_str = v_txt.strip()
                            if not is_date:
                                try:
                                    fv = float(val_str)
                                    if math.isfinite(fv):
                                        num_val = fv
                                except ValueError:
                                    pass
                        if val_str or num_val is not None:
                            rows_map.setdefault(cur_r, {})[cur_c] = {
                                "text": val_str,
                                "num": num_val,
                                "is_date": is_date,
                                "fmt": fmt_info,
                                "ref": cref or f"R{cur_r}C{cur_c + 1}",
                            }
                            if cur_c > max_col:
                                max_col = cur_c
                        cur_c += 1

                if not rows_map:
                    continue
                ordered_rnums = sorted(rows_map.keys())
                grid_cells: list[tuple[int, list[dict[str, Any] | None]]] = []
                for rn in ordered_rnums:
                    rmap = rows_map[rn]
                    row_arr = [rmap.get(ci) for ci in range(max_col + 1)]
                    if any(c is not None for c in row_arr):
                        grid_cells.append((rn, row_arr))
                tables.append({"file": file_name, "sheet": sname, "rows": grid_cells})
    except Exception:
        pass
    return tables


def _extract_docx_structured(docx_bytes: bytes) -> dict[str, Any]:
    """Structural DOCX extractor preserving headings, multi-run numbers, and `<w:tbl>` 2D grids (skipping `<w:del>` & `<mc:Fallback>`)."""
    text_lines: list[str] = []
    tables: list[dict[str, Any]] = []
    headings: list[str] = []

    def _walk_para(p_el: ET.Element) -> str:
        buf: list[str] = []

        def _rec(node: ET.Element) -> None:
            ln = _xml_local(node.tag)
            if ln in ("del", "moveFrom", "instrText", "fldChar", "tbl", "Fallback"):
                return
            if ln == "t" and node.text:
                buf.append(node.text)
                return
            if ln == "tab":
                buf.append("\t")
                return
            if ln in ("br", "cr"):
                buf.append("\n")
                return
            if ln == "noBreakHyphen":
                buf.append("-")
                return
            for ch in node:
                _rec(ch)

        _rec(p_el)
        return "".join(buf).strip()

    def _para_heading_level(p_el: ET.Element) -> int:
        for ch in p_el:
            if _xml_local(ch.tag) == "pPr":
                for sub in ch:
                    if _xml_local(sub.tag) == "pStyle":
                        for av in sub.attrib.values():
                            m = re.match(r"^(?:Heading|Title)(\d)?$", av, re.I)
                            if m:
                                return int(m.group(1)) if m.group(1) else 1
        return 0

    def _parse_tbl(tbl_el: ET.Element, section_ctx: str) -> None:
        grid_rows: list[list[str]] = []
        active_vmerge: dict[int, str] = {}
        for tr in tbl_el:
            if _xml_local(tr.tag) != "tr":
                continue
            c_idx = 0
            for ch in tr:
                if _xml_local(ch.tag) == "trPr":
                    for sub in ch:
                        if _xml_local(sub.tag) == "gridBefore":
                            for av in sub.attrib.values():
                                if av.isdigit():
                                    c_idx = int(av)
            row_map: dict[int, str] = {}
            for tc in tr:
                if _xml_local(tc.tag) != "tc":
                    continue
                gspan = 1
                vmerge: str | None = None
                cell_paras: list[str] = []
                for ch in tc:
                    cln = _xml_local(ch.tag)
                    if cln == "tcPr":
                        for sub in ch:
                            sln = _xml_local(sub.tag)
                            if sln == "gridSpan":
                                for av in sub.attrib.values():
                                    if av.isdigit():
                                        gspan = max(1, int(av))
                            elif sln == "vMerge":
                                v_attr = ""
                                for av in sub.attrib.values():
                                    v_attr = av.lower()
                                vmerge = "restart" if v_attr == "restart" else "continue"
                    elif cln == "p":
                        pt = _walk_para(ch)
                        if pt:
                            cell_paras.append(pt)
                    elif cln == "tbl":
                        _parse_tbl(ch, section_ctx)
                cell_txt = " ".join(cell_paras).strip()
                if vmerge == "restart":
                    for off in range(gspan):
                        row_map[c_idx + off] = cell_txt
                        active_vmerge[c_idx + off] = cell_txt
                elif vmerge == "continue":
                    for off in range(gspan):
                        inherited = active_vmerge.get(c_idx + off, "")
                        # Do not duplicate purely numeric quantities across merged rows
                        if inherited and not re.fullmatch(r"[\$]?\s*-?\d[\d,]*(?:\.\d+)?\s*%?", inherited):
                            row_map[c_idx + off] = inherited
                        else:
                            row_map[c_idx + off] = ""
                else:
                    for off in range(gspan):
                        row_map[c_idx + off] = cell_txt
                        active_vmerge.pop(c_idx + off, None)
                c_idx += gspan
            if row_map:
                width = max(row_map.keys()) + 1
                row_vals = [row_map.get(i, "") for i in range(width)]
                if any(v for v in row_vals):
                    grid_rows.append(row_vals)
        if len(grid_rows) >= 2:
            w_max = max(len(r) for r in grid_rows)
            norm_rows = [r + [""] * (w_max - len(r)) for r in grid_rows]
            tables.append({"section": section_ctx, "headers": norm_rows[0], "rows": norm_rows[1:]})

    def _walk_body_children(parent: ET.Element, cur_sec: list[str]) -> None:
        for ch in parent:
            ln = _xml_local(ch.tag)
            if ln == "p":
                txt = _walk_para(ch)
                if txt:
                    hlvl = _para_heading_level(ch)
                    if hlvl > 0:
                        headings.append(txt)
                        cur_sec[0] = txt
                        text_lines.append(f"{'#' * min(hlvl, 4)} {txt}")
                    else:
                        text_lines.append(txt)
            elif ln == "tbl":
                _parse_tbl(ch, cur_sec[0])
            elif ln in ("sdt", "sdtContent"):
                _walk_body_children(ch, cur_sec)

    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            if "word/document.xml" in zf.namelist():
                root = ET.fromstring(zf.read("word/document.xml"))
                cur_sec = [""]
                for el in root:
                    if _xml_local(el.tag) == "body":
                        _walk_body_children(el, cur_sec)
            for m in sorted(zf.namelist()):
                if m.startswith(("word/header", "word/footer")) and m.endswith(".xml"):
                    hroot = ET.fromstring(zf.read(m))
                    for p in hroot.iter():
                        if _xml_local(p.tag) == "p":
                            ht = _walk_para(p)
                            if ht:
                                text_lines.append(ht)
    except Exception:
        pass
    return {"text": "\n".join(text_lines), "headings": headings, "tables": tables}


def _split_md_pipe_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    cells, buf, i, n = [], [], 0, len(s)
    while i < n:
        if s[i] == "\\" and i + 1 < n and s[i + 1] == "|":
            buf.append("|")
            i += 2
        elif s[i] == "|":
            cells.append("".join(buf).strip())
            buf = []
            i += 1
        else:
            buf.append(s[i])
            i += 1
    cells.append("".join(buf).strip())
    return cells


def _clean_md_cell(cell: str) -> str:
    s = (cell or "").strip()
    if re.fullmatch(r"~~.*~~", s):
        return ""  # Struck-through superseded value
    return re.sub(r"^(?:\*\*|__|`|[*_])+|(?:\*\*|__|`|[*_])+$", "", s).strip()


def _parse_markdown_tables(md_text: str) -> list[dict[str, Any]]:
    """GFM §4.10 Markdown pipe table parser with fenced-code exclusion and heading context tracking."""
    lines = (md_text or "").splitlines()
    tables: list[dict[str, Any]] = []
    in_fence = False
    cur_heading = ""
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if re.match(r"^\s*(?:`{3,}|~{3,})", ln):
            in_fence = not in_fence
            i += 1
            continue
        if in_fence:
            i += 1
            continue
        hm = re.match(r"^\s*#{1,4}\s+(.+?)\s*$", ln)
        if hm:
            cur_heading = hm.group(1).strip()
            i += 1
            continue
        if "|" in ln and i + 1 < n and "|" in lines[i + 1]:
            hdrs = [_clean_md_cell(c) for c in _split_md_pipe_row(ln)]
            delim_ln = lines[i + 1].replace("\u2212", "-").replace("\u2013", "-")
            delims = _split_md_pipe_row(delim_ln)
            if len(hdrs) >= 2 and len(delims) == len(hdrs) and all(re.fullmatch(r"\s*:?-{1,}:?\s*", d) for d in delims):
                rows: list[list[str]] = []
                j = i + 2
                while j < n and "|" in lines[j] and not re.match(r"^\s*(?:`{3,}|~{3,})", lines[j]):
                    rcells = [_clean_md_cell(c) for c in _split_md_pipe_row(lines[j])]
                    if len(rcells) < len(hdrs):
                        rcells.extend([""] * (len(hdrs) - len(rcells)))
                    rows.append(rcells[: len(hdrs)])
                    j += 1
                if rows:
                    tables.append({"section": cur_heading, "headers": hdrs, "rows": rows, "start_line": i + 1})
                i = j
                continue
        i += 1
    return tables


def _normalize_pdf_text(raw_text: str) -> str:
    txt = raw_text or ""
    for lig, rep in (("\ufb00", "ff"), ("\ufb01", "fi"), ("\ufb02", "fl"), ("\ufb03", "ffi"), ("\ufb04", "ffl"), ("\ufb05", "st"), ("\ufb06", "st")):
        txt = txt.replace(lig, rep)
    for dash in ("\u2212", "\u2010", "\u2011"):
        txt = txt.replace(dash, "-")
    for sp in ("\u00a0", "\u2007", "\u202f"):
        txt = txt.replace(sp, " ")
    for inv in ("\u200b", "\ufeff", "\u00ad"):
        txt = txt.replace(inv, "")
    txt = re.sub(r"([A-Za-z]{2,})-\n([a-z]{2,})", r"\1\2", txt)
    txt = re.sub(r"\$\s*\n\s*(\d)", r"$\1", txt)
    txt = txt.replace("m²", "m2").replace("ft²", "ft2").replace("m³", "m3").replace("ft³", "ft3")
    return txt


def _extract_pdf_text_optional(pdf_path_or_bytes: str | bytes) -> str:
    raw = ""
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(io.BytesIO(pdf_path_or_bytes) if isinstance(pdf_path_or_bytes, bytes) else pdf_path_or_bytes)
        raw = "\n".join((p.extract_text() or "") for p in reader.pages)
    except Exception:
        try:
            import fitz  # type: ignore

            doc = fitz.open(stream=pdf_path_or_bytes, filetype="pdf") if isinstance(pdf_path_or_bytes, bytes) else fitz.open(pdf_path_or_bytes)
            raw = "\n".join((doc[i].get_text("text") or "") for i in range(len(doc)))
            doc.close()
        except Exception:
            return ""
    return _normalize_pdf_text(raw)


# ---------------------------------------------------------------------------
# 6. Cross-Artifact Numeric Reconciliation (v2.4: JSON/CSV/XLSX/MD/DOCX/PDF)
# ---------------------------------------------------------------------------
def _parse_num_and_decimals(raw_s: str) -> tuple[float, int] | None:
    clean = (raw_s or "").strip().replace(",", "")
    try:
        val = float(clean)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    dec = len(clean.split(".", 1)[1]) if "." in clean else 0
    return val, dec


def _canonicalize_record(
    file_name: str,
    loc: str,
    metric_key: str,
    raw_val: float,
    decimals: int,
    unit_token: str,
    scale_mult: float = 1.0,
    context_text: str = "",
) -> dict[str, Any]:
    u_low = _UNIT_ALIAS_NORM.get((unit_token or "").strip().lower(), (unit_token or "").strip().lower())
    dim_family, u_mult = _UNIT_CANONICAL.get(u_low, ("SCALAR", 1.0))
    si_val = raw_val * scale_mult * u_mult
    ent_ids = frozenset(_ENTITY_ID_RE.findall(context_text or ""))
    stags = frozenset(
        re.sub(r"[\s\-]+", "_", t.lower())
        for t in _SCENARIO_TAG_RE.findall(f"{metric_key} {context_text}")
    )
    return {
        "file": file_name,
        "loc": loc,
        "metric_key": _normalize_metric_key(metric_key),
        "raw_value": raw_val,
        "display_decimals": decimals,
        "scale_mult": scale_mult,
        "unit_raw": u_low,
        "unit_mult": u_mult,
        "dim_family": dim_family,
        "si_value": si_val,
        "entity_ids": ent_ids,
        "scenario_tags": stags,
    }


def _scenarios_conflict(tags_a: frozenset[str], tags_b: frozenset[str]) -> bool:
    for left, right in _ANTONYM_SCENARIO_PAIRS:
        if (tags_a & left and tags_b & right) or (tags_a & right and tags_b & left):
            return True
    return False


def _parse_cell_value_with_header(cell_str: str, hdr_unit: str, hdr_scale: float) -> tuple[float, int, str, float] | None:
    s = (cell_str or "").strip()
    if not s or hdr_unit == "__RATE__":
        return None
    m = re.fullmatch(
        r"(?P<cur>\$)?\s*(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
        r"\s*(?P<scale>[kKmMbB]|thousand|million|billion)?\s*"
        r"(?P<unit>%|(?:\b(?:pct|kW|MW|W|kVA|MVA|VA|kWh|MWh|kips?|lbf|lbs?|ksi|psi|ksf|psf|MPa|kPa|Pa|"
        r"GPM|CFM|CFS|ft|in|mm|cm|m2|ft2|sqft|sf|BCY|LCY|CCY|CY|days?|hrs?|hr|USD|TR|tons?|kA|A|kV|V|hp)\b))?",
        s,
        re.I,
    )
    if not m:
        return None
    parsed = _parse_num_and_decimals(m.group("num"))
    if parsed is None:
        return None
    val, dec = parsed
    cur = m.group("cur") or ""
    sc_raw = (m.group("scale") or "").strip().lower()
    u_cell = (m.group("unit") or "").strip()
    cell_scale = 1.0
    if sc_raw == "m" and not cur and not u_cell and hdr_unit != "$":
        u_cell = "m"
    elif sc_raw in _SCALE_WORD_MAP:
        cell_scale = _SCALE_WORD_MAP[sc_raw]
    if cur and not u_cell:
        u_cell = "$"
    # Cell-explicit scale supersedes header scale (no double-scaling!)
    eff_scale = cell_scale if cell_scale != 1.0 else hdr_scale
    eff_unit = u_cell if u_cell else hdr_unit
    return val, dec, eff_unit, eff_scale


_GENERIC_KV_VAL_COLS: frozenset[str] = frozenset(
    {
        "value",
        "val",
        "amount",
        "result",
        "metric",
        "parameter",
        "summary",
        "data",
        "number",
        "qty",
        "quantity",
        "computed",
        "calculated",
        "verified",
        "output",
        "reading",
    }
)


def _extract_kpis_from_string_table(
    file_name: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    section_ctx: str = "",
    loc_prefix: str = "T",
) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    if not headers or not rows:
        return recs
    hdr_meta = [_parse_header_unit_and_scale(h) for h in headers]
    ncols = len(headers)

    # Check if table is a 2/3-col Metric | Value [| Unit] summary block
    h0_low = headers[0].strip().lower()
    is_kv_table = ncols <= 4 and any(
        k in h0_low for k in ("metric", "parameter", "kpi", "item", "quantity", "property", "criterion", "summary")
    )
    if ncols == 2 or is_kv_table:
        val_col = 1
        unit_col = next((i for i, h in enumerate(headers) if i > 1 and h.strip().lower() in ("unit", "units")), -1)
        for r_idx, r in enumerate(rows, start=2):
            if len(r) <= val_col:
                continue
            lbl_raw = r[0].strip()
            lbl_clean, l_unit, l_scale = _parse_header_unit_and_scale(lbl_raw)
            if l_unit == "__RATE__":
                continue
            nk = _normalize_metric_key(lbl_clean)
            if not nk or not _ANCHOR_KPI_RE.search(nk) or _DATE_LABEL_RE.search(lbl_raw):
                continue
            h_u = hdr_meta[val_col][1] or l_unit
            h_s = hdr_meta[val_col][2] if hdr_meta[val_col][2] != 1.0 else l_scale
            if unit_col >= 0 and unit_col < len(r) and r[unit_col].strip():
                u_tok = _UNIT_ALIAS_NORM.get(r[unit_col].strip().lower(), r[unit_col].strip().lower())
                if u_tok in _UNIT_CANONICAL:
                    h_u = u_tok
            parsed = _parse_cell_value_with_header(r[val_col], h_u, h_s)
            if parsed is None:
                continue
            recs.append(
                _canonicalize_record(
                    file_name,
                    f"{loc_prefix}R{r_idx}",
                    nk,
                    parsed[0],
                    parsed[1],
                    parsed[2],
                    parsed[3],
                    f"{section_ctx} {lbl_raw} {headers[val_col]}",
                )
            )

    # Multi-column Total / Grand Total / Max / Min footer rows (never run on 2-col or Metric|Value KV tables!)
    if not (ncols == 2 or is_kv_table):
        tot_re = re.compile(r"^\s*(?:grand\s+|overall\s+|project\s+|net\s+)?(?:total|summary)\s*(?:[:\-]|\(.*\))?$", re.I)
        sub_re = re.compile(r"^\s*sub[- ]?total\s*(?:[:\-]|\(.*\))?$", re.I)
        has_grand_total = any(r and tot_re.match(r[0] or "") for r in rows)
        for r_idx, r in enumerate(rows, start=2):
            if not r or not r[0].strip():
                continue
            r0 = r[0].strip()
            is_tot = bool(tot_re.match(r0))
            is_sub = bool(sub_re.match(r0))
            if is_sub and has_grand_total:
                continue
            if not (is_tot or is_sub):
                continue
            for c_idx in range(1, min(ncols, len(r))):
                h_clean, h_u, h_s = hdr_meta[c_idx]
                if h_u == "__RATE__":
                    continue
                nh = _normalize_metric_key(h_clean)
                if not nh or nh in _GENERIC_KV_VAL_COLS:
                    continue
                key_name = nh if nh.startswith("total_") else f"total_{nh}"
                if not _ANCHOR_KPI_RE.search(key_name):
                    continue
                eff_u = h_u or ("$" if any(k in nh for k in ("cost", "lcc", "npv", "price", "budget")) else "")
                parsed = _parse_cell_value_with_header(r[c_idx], eff_u, h_s)
                if parsed is None:
                    continue
                recs.append(
                    _canonicalize_record(
                        file_name,
                        f"{loc_prefix}R{r_idx}C{c_idx + 1}",
                        key_name,
                        parsed[0],
                        parsed[1],
                        parsed[2],
                        parsed[3],
                        f"{section_ctx} {r0} {headers[c_idx]}",
                    )
                )
    return recs


def _extract_kpis_from_xlsx_tables(xlsx_tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    for tbl in xlsx_tables:
        fname = tbl["file"]
        sname = tbl["sheet"]
        rows = tbl["rows"]
        if not rows:
            continue

        def _emit_excel_cell(cell: dict[str, Any], key_name: str, hdr_unit: str, hdr_scale: float, ctx: str) -> None:
            if cell["is_date"] or cell["num"] is None or hdr_unit == "__RATE__":
                return
            if _DATE_LABEL_RE.search(ctx):
                return
            fmt = cell["fmt"]
            v = float(cell["num"])
            if fmt["kind"] == "GENERAL" and abs(v - round(v)) < 1e-9 and 36526 <= round(v) <= 55000 and re.search(r"\b(?:date|rev|issued|start|end)\b", ctx, re.I):
                return
            if fmt["percent_scaled"]:
                raw_v = v * 100.0
                unit_t = "%"
                sc = 1.0
                dec = fmt["decimals"] if fmt["decimals"] is not None else 2
            elif fmt["trailing_commas"] > 0:
                sc = 1000.0 ** int(fmt["trailing_commas"])
                raw_v = v / sc
                unit_t = fmt["unit"] or hdr_unit
                dec = fmt["decimals"] if fmt["decimals"] is not None else 1
            else:
                raw_v = v
                unit_t = fmt["unit"] or hdr_unit
                sc = hdr_scale
                dec = fmt["decimals"] if fmt["decimals"] is not None else _general_float_decimals(v)
            recs.append(_canonicalize_record(fname, f"{sname}!{cell['ref']}", key_name, raw_v, dec, unit_t, sc, ctx))

        # Locate header row (skip single-cell title banners)
        hdr_pos = -1
        for idx, (_rn, r_arr) in enumerate(rows[:12]):
            txt_cells = [c for c in r_arr if c is not None and c["text"] and c["num"] is None]
            if len(txt_cells) >= 2:
                hdr_pos = idx
                break

        # Mode A: 2/3-col KPI summary rows (skip rows that have >= 2 numeric cols under a multi-col schedule unless header tags scenario)
        for idx, (_rn, r_arr) in enumerate(rows):
            num_cnt = sum(1 for c in r_arr if c is not None and c["num"] is not None and not c["is_date"])
            for ci in range(len(r_arr) - 1):
                c0, c1 = r_arr[ci], r_arr[ci + 1]
                if c0 is None or c1 is None or c0["num"] is not None or c1["num"] is None or c1["is_date"]:
                    continue
                lbl_clean, l_u, l_s = _parse_header_unit_and_scale(c0["text"])
                if l_u == "__RATE__":
                    continue
                nk = _normalize_metric_key(lbl_clean)
                if not nk or not _ANCHOR_KPI_RE.search(nk):
                    continue
                # If multi-column numeric row, include column header to preserve Option A / Option B tags
                col_hdr = ""
                if hdr_pos >= 0 and idx > hdr_pos and ci + 1 < len(rows[hdr_pos][1]) and rows[hdr_pos][1][ci + 1]:
                    col_hdr = rows[hdr_pos][1][ci + 1]["text"]
                if num_cnt >= 2 and not col_hdr:
                    continue
                h_clean, h_u, h_s = _parse_header_unit_and_scale(col_hdr)
                eff_u = h_u or l_u
                eff_s = h_s if h_s != 1.0 else l_s
                if ci + 2 < len(r_arr) and r_arr[ci + 2] is not None and r_arr[ci + 2]["num"] is None:
                    u_cand = _UNIT_ALIAS_NORM.get(r_arr[ci + 2]["text"].strip().lower(), r_arr[ci + 2]["text"].strip().lower())
                    if u_cand in _UNIT_CANONICAL:
                        eff_u = u_cand
                _emit_excel_cell(c1, nk, eff_u, eff_s, f"{sname} {c0['text']} {col_hdr}")
                break

        # Mode B: Multi-column Total / Grand Total rows (skip 2-col / Metric|Value KV sheets!)
        if hdr_pos >= 0 and hdr_pos + 1 < len(rows):
            hdr_arr = rows[hdr_pos][1]
            headers_str = [(c["text"] if c is not None else "") for c in hdr_arr]
            non_empty_hdrs = [h for h in headers_str if h.strip()]
            h0_low_x = headers_str[0].strip().lower() if headers_str else ""
            h1_norm_x = _normalize_metric_key(headers_str[1]) if len(headers_str) > 1 else ""
            is_kv_sheet = len(non_empty_hdrs) <= 2 or (
                len(non_empty_hdrs) <= 4
                and any(k in h0_low_x for k in ("metric", "parameter", "kpi", "item", "quantity", "property", "criterion", "summary"))
                and h1_norm_x in _GENERIC_KV_VAL_COLS
            )
            if is_kv_sheet:
                continue
            data_start = hdr_pos + 1
            # Optional dedicated unit sub-row
            if data_start < len(rows):
                sub_arr = rows[data_start][1]
                non_e = [c for c in sub_arr if c is not None and (c["text"] or c["num"] is not None)]
                if non_e and all(c["num"] is None for c in non_e):
                    u_like = sum(1 for c in non_e if re.fullmatch(r"[\(\[]?[A-Za-z$%€£/²³°·µ\-]{1,14}[\)\]]?", c["text"].strip()))
                    if u_like / len(non_e) >= 0.5:
                        for ci, c in enumerate(sub_arr):
                            if c is not None and c["text"].strip() and ci < len(headers_str):
                                headers_str[ci] = f"{headers_str[ci]} ({c['text'].strip('()[] ')})"
                        data_start += 1
            hdr_meta = [_parse_header_unit_and_scale(h) for h in headers_str]
            tot_re = re.compile(r"^\s*(?:grand\s+|overall\s+|project\s+|net\s+)?(?:total|summary)\s*(?:[:\-]|\(.*\))?$", re.I)
            sub_re = re.compile(r"^\s*sub[- ]?total\s*(?:[:\-]|\(.*\))?$", re.I)
            data_slice = rows[data_start:]
            has_grand = any(r_arr and r_arr[0] is not None and tot_re.match(r_arr[0]["text"]) for _, r_arr in data_slice)
            for _rn, r_arr in data_slice:
                if not r_arr or r_arr[0] is None:
                    continue
                r0 = r_arr[0]["text"].strip()
                if sub_re.match(r0) and has_grand:
                    continue
                if not (tot_re.match(r0) or sub_re.match(r0)):
                    continue
                for ci in range(1, min(len(hdr_meta), len(r_arr))):
                    cell = r_arr[ci]
                    if cell is None or cell["num"] is None or cell["is_date"]:
                        continue
                    h_clean, h_u, h_s = hdr_meta[ci]
                    if h_u == "__RATE__":
                        continue
                    nh = _normalize_metric_key(h_clean)
                    if not nh or nh in _GENERIC_KV_VAL_COLS:
                        continue
                    key_name = nh if nh.startswith("total_") else f"total_{nh}"
                    if not _ANCHOR_KPI_RE.search(key_name):
                        continue
                    eff_u = h_u or ("$" if any(k in nh for k in ("cost", "lcc", "npv", "price", "budget")) else "")
                    _emit_excel_cell(cell, key_name, eff_u, h_s, f"{sname} {r0} {headers_str[ci]}")
    return recs


def _extract_records_from_json_obj(file_name: str, obj: Any, prefix: str = "") -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            k_str = str(k)
            path = f"{prefix}.{k_str}" if prefix else k_str
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                if _ANCHOR_KPI_RE.search(k_str):
                    um = re.search(r"_(usd|kw|mw|w|kva|pct|ft|in|mm|m|days?|hrs?|psi|psf|kips?|lbf|gpm|cfm|bcy|lcy|ccy)$", k_str, re.I)
                    u_tok = um.group(1) if um else ("$" if any(w in k_str.lower() for w in ("cost", "lcc", "npv")) else "")
                    s_val = f"{v}"
                    dec = len(s_val.split(".", 1)[1]) if "." in s_val else 0
                    recs.append(_canonicalize_record(file_name, f"$.{path}", k_str, float(v), dec, u_tok, 1.0, path))
            elif isinstance(v, dict):
                recs.extend(_extract_records_from_json_obj(file_name, v, path))
    return recs


def _extract_records_from_text(file_name: str, text: str, *, include_ws_table: bool = False) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    # First parse any Markdown pipe tables cleanly
    for tbl in _parse_markdown_tables(text):
        recs.extend(
            _extract_kpis_from_string_table(
                file_name,
                tbl["headers"],
                tbl["rows"],
                section_ctx=tbl["section"],
                loc_prefix=f"MDT{tbl['start_line']}:",
            )
        )
    for ln_no, line in enumerate((text or "").splitlines(), start=1):
        if line.lstrip().startswith("|"):
            continue
        matched_line = False
        for m in _KV_PROSE_NUM_RE.finditer(line):
            lbl_clean, l_u, l_s = _parse_header_unit_and_scale(m.group("label").strip())
            if l_u == "__RATE__":
                continue
            norm_k = _normalize_metric_key(lbl_clean)
            if not norm_k or not _ANCHOR_KPI_RE.search(norm_k):
                continue
            parsed = _parse_num_and_decimals(m.group("num"))
            if parsed is None:
                continue
            val, dec = parsed
            cur = m.group("cur") or ""
            sc_raw = (m.group("scale") or "").strip().lower()
            unit_raw = (m.group("unit") or "").strip()
            scale_mult = 1.0
            if sc_raw == "m" and not cur and not unit_raw:
                unit_raw = "m"
            elif sc_raw in _SCALE_WORD_MAP:
                scale_mult = _SCALE_WORD_MAP[sc_raw]
            if cur and not unit_raw:
                unit_raw = "$"
            eff_scale = scale_mult if scale_mult != 1.0 else l_s
            eff_unit = unit_raw or l_u
            recs.append(_canonicalize_record(file_name, f"L{ln_no}", norm_k, val, dec, eff_unit, eff_scale, line))
            matched_line = True
        if include_ws_table and not matched_line:
            wm = _PDF_WS_KV_RE.match(line)
            if wm:
                lbl_clean, l_u, l_s = _parse_header_unit_and_scale(wm.group("label").strip())
                norm_k = _normalize_metric_key(lbl_clean)
                if l_u != "__RATE__" and norm_k and _ANCHOR_KPI_RE.search(norm_k):
                    parsed = _parse_num_and_decimals(wm.group("num"))
                    if parsed is not None:
                        val, dec = parsed
                        cur = wm.group("cur") or ""
                        sc_raw = (wm.group("scale") or "").strip().lower()
                        unit_raw = (wm.group("unit") or "").strip() or (cur if cur else l_u)
                        scale_mult = _SCALE_WORD_MAP.get(sc_raw, l_s) if not (sc_raw == "m" and not cur and not unit_raw) else l_s
                        recs.append(_canonicalize_record(file_name, f"L{ln_no}", norm_k, val, dec, unit_raw, scale_mult, line))
    return recs


def _extract_records_from_csv_text(file_name: str, csv_text: str) -> list[dict[str, Any]]:
    try:
        rows = [r for r in csv.reader(io.StringIO(csv_text)) if any(c.strip() for c in r)]
    except Exception:
        return []
    if len(rows) < 2:
        return []
    return _extract_kpis_from_string_table(file_name, [h.strip() for h in rows[0]], rows[1:], loc_prefix="CSV:")


def _classify_numeric_pair(a: dict[str, Any], b: dict[str, Any], rel_guard: float = 0.015) -> tuple[str, str | None]:
    va = float(a["si_value"])
    vb = float(b["si_value"])
    ulp_a = 0.5 * (10.0 ** (-int(a["display_decimals"]))) * abs(float(a["scale_mult"])) * float(a["unit_mult"])
    ulp_b = 0.5 * (10.0 ** (-int(b["display_decimals"]))) * abs(float(b["scale_mult"])) * float(b["unit_mult"])
    tol = max(ulp_a, ulp_b) + 1e-6 * max(abs(va), abs(vb))

    compatible_dim = a["dim_family"] == b["dim_family"] or "SCALAR" in (a["dim_family"], b["dim_family"])
    if compatible_dim:
        if abs(va - vb) <= tol:
            return ("CONSISTENT", None)
        if abs(va + vb) <= tol and abs(va) > 0:
            return ("DISCREPANCY", "SIGN_FLIP")

    if min(abs(va), abs(vb)) == 0.0:
        if max(abs(va), abs(vb)) <= tol:
            return ("CONSISTENT", None)
        return ("DISCREPANCY", "ZERO_VS_NONZERO")

    ratio_si = max(abs(va), abs(vb)) / min(abs(va), abs(vb))
    raw_a = abs(float(a["raw_value"]))
    raw_b = abs(float(b["raw_value"]))
    ratio_raw = (max(raw_a, raw_b) / min(raw_a, raw_b)) if min(raw_a, raw_b) > 0 else ratio_si

    log10_r = math.log10(ratio_si)
    for k in (1, 2, 3):
        if abs(log10_r - 3.0 * k) < 0.008:
            return ("DISCREPANCY", f"PREFIX_10E{3 * k}_SLIP")

    if abs(log10_r - 2.0) < 0.008 and ("RATIO" in (a["dim_family"], b["dim_family"]) or "%" in (a["unit_raw"], b["unit_raw"])):
        return ("DISCREPANCY", "PCT_FRACTION_100X_SLIP")

    for factor, label in _KNOWN_UNIT_SLIPS:
        for r in (ratio_si, ratio_raw):
            if abs(r - factor) / factor < 0.008:
                return ("DISCREPANCY", label)

    if not compatible_dim:
        return ("INCOMPATIBLE_UNITS", f"UNIT_FAMILY_MISMATCH({a['dim_family']} vs {b['dim_family']})")

    rel_diff = abs(va - vb) / max(abs(va), abs(vb))
    if rel_diff > rel_guard:
        return ("DISCREPANCY", f"STALE_NUMERIC_DRIFT({rel_diff * 100.0:.2f}%)")
    return ("CONSISTENT_WITHIN_GUARD", None)


def reconcile_cross_artifact_numbers(
    artifacts: Mapping[str, Any] | Sequence[str],
    *,
    rel_guard: float = 0.015,
) -> dict[str, Any]:
    """Reconcile anchor engineering KPIs across heterogeneous deliverables (JSON/CSV/XLSX/MD/DOCX/PDF/TXT).

    Supports `.xlsx` (pure-stdlib OOXML `xl/styles.xml` + visible sheets + `<rPh>`-safe strings),
    Markdown pipe tables, DOCX `<w:tbl>` tables, PDF text, CSV, and JSON with half-ULP tolerance,
    parenthetical header unit/scale parsing, `10^(3k)`/`100x`/unit-slip diagnostics, and zero-FP guards.
    """
    records: list[dict[str, Any]] = []
    items_iter: list[tuple[str, Any]] = []

    if isinstance(artifacts, Mapping):
        items_iter = [(str(k), v) for k, v in artifacts.items()]
    else:
        for p_raw in artifacts:
            p = Path(str(p_raw))
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            try:
                if ext == ".json":
                    items_iter.append((p.name, json.loads(p.read_text(encoding="utf-8-sig"))))
                elif ext in (".docx", ".xlsx", ".pdf"):
                    items_iter.append((p.name, p.read_bytes()))
                elif ext in (".md", ".txt", ".csv"):
                    items_iter.append((p.name, p.read_text(encoding="utf-8", errors="replace")))
            except Exception:
                continue

    for fname, content in items_iter:
        ext = os.path.splitext(fname)[1].lower()
        if isinstance(content, dict):
            records.extend(_extract_records_from_json_obj(fname, content))
        elif ext == ".xlsx" and isinstance(content, (bytes, bytearray)):
            xtables = _parse_xlsx_visible_tables(fname, bytes(content))
            records.extend(_extract_kpis_from_xlsx_tables(xtables))
        elif ext == ".docx" and isinstance(content, (bytes, bytearray)):
            dstruct = _extract_docx_structured(bytes(content))
            records.extend(_extract_records_from_text(fname, dstruct["text"]))
            for t_i, dtbl in enumerate(dstruct["tables"], start=1):
                records.extend(
                    _extract_kpis_from_string_table(
                        fname,
                        dtbl["headers"],
                        dtbl["rows"],
                        section_ctx=dtbl["section"],
                        loc_prefix=f"T{t_i}:",
                    )
                )
        elif ext == ".pdf" and isinstance(content, (bytes, bytearray)):
            ptxt = _extract_pdf_text_optional(bytes(content))
            if ptxt:
                records.extend(_extract_records_from_text(fname, ptxt, include_ws_table=True))
        elif ext == ".csv" and isinstance(content, str):
            records.extend(_extract_records_from_csv_text(fname, content))
        elif isinstance(content, str):
            if ext == ".json":
                try:
                    records.extend(_extract_records_from_json_obj(fname, json.loads(content)))
                except Exception:
                    pass
            else:
                records.extend(_extract_records_from_text(fname, content, include_ws_table=(ext == ".pdf")))

    by_key: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        by_key.setdefault(rec["metric_key"], []).append(rec)

    discrepancies: list[dict[str, Any]] = []
    consistent_pairs = 0
    seen_pairs: set[tuple[str, str, str]] = set()

    for mkey, group in by_key.items():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if a["file"] == b["file"]:
                    continue
                if a["entity_ids"] and b["entity_ids"] and a["entity_ids"] != b["entity_ids"]:
                    continue
                if _scenarios_conflict(a["scenario_tags"], b["scenario_tags"]):
                    continue
                pair_sig = (mkey, min(a["file"], b["file"]), max(a["file"], b["file"]))
                status, diag = _classify_numeric_pair(a, b, rel_guard=rel_guard)
                if status in ("CONSISTENT", "CONSISTENT_WITHIN_GUARD"):
                    consistent_pairs += 1
                elif status == "DISCREPANCY" and pair_sig not in seen_pairs:
                    seen_pairs.add(pair_sig)
                    discrepancies.append(
                        {
                            "metric_key": mkey,
                            "diagnosis": diag,
                            "source_a": f"{a['file']}:{a['loc']} ({a['raw_value']:g} {a['unit_raw'] or 'scalar'})",
                            "source_b": f"{b['file']}:{b['loc']} ({b['raw_value']:g} {b['unit_raw'] or 'scalar'})",
                            "si_a": a["si_value"],
                            "si_b": b["si_value"],
                        }
                    )

    return {
        "passed": len(discrepancies) == 0,
        "records_extracted": len(records),
        "consistent_pairs": consistent_pairs,
        "discrepancies": discrepancies,
    }


# ---------------------------------------------------------------------------
# 7. G-07: Table-Level Hidden-Failure & All-Pass Contradiction Auditor (Zero-FP)
# ---------------------------------------------------------------------------
_EXCLUDED_FAIL_COL_RE = re.compile(
    r"(?:failure[_ ]?mode|limit[_ ]?state|governing[_ ]?(?:mode|case|state)|fail[_ -]?safe|"
    r"failure[_ ]?(?:criteria|mechanism|type)|error[_ ]?type|fault|risk|comment|note|remark|"
    r"description|disposition|recommendation|action|reason|mitigation|"
    r"before|existing|as[-_ ]?(?:found|is)|baseline|initial|unmitigated|"
    r"pre[-_ ]?(?:fix|retrofit|mitigation|upgrade|remediation)|rev[_ -]?0|prior|original|without[_ ]|unreinforced|current[_ ]?condition)",
    re.I,
)
_POSTFIX_COL_RE = re.compile(r"\b(?:proposed|final|mitigated|after|redesigned|revised|post[-_ ]?(?:fix|retrofit|mitigation))\b", re.I)
_STATUS_COL_RE = re.compile(
    r"^(?:(?:proposed|final|mitigated|after|redesigned)[_ -]+)?(?:status|result|pass[_ /]?fail|compliance|compliant|verdict|check[_ -]+(?:result|status)|code[_ ]?check|outcome|g1[_ ]?status|design[_ ]?status|adequacy|ok[_ /]?ng)$"
    r"|_(?:status|result|compliance|verdict|check)$",
    re.I,
)
_DCR_COL_RE = re.compile(
    r"(?:\bdcr\b|demand[_ /-]*to[_ /-]*capacity|\bd/c\b|utilization|util(?:_?ratio|_?pct)?|stress[_ ]?ratio|interaction[_ ]?ratio|unity[_ ]?check|capacity[_ ]?ratio|load(?:ing)?[_ ]?ratio)",
    re.I,
)
_DCR_EXCLUDE_RE = re.compile(r"\b(?:limit|allowable|max_?allowable|target|threshold|fos|safety_?factor)\b", re.I)
_ENG_MARGIN_COL_RE = re.compile(
    r"^(?:(?:proposed|final|mitigated|after|safety|design|compliance|capacity|code|reserve|thermal|voltage|head|npsh|pressure|clearance|freeboard|setback|bearing|structural|strength|ampacity|stability|fos|dcr|allowable)[_ -]+)*margin(?:[_ -]*(?:pct|%|val|value|ratio|ft|in|mm|m|psi|kpa|kw|a|v|gpm|kips?|kn))?$",
    re.I,
)
_NON_ENG_MARGIN_RE = re.compile(
    r"\b(?:gross|net|profit|operating|ebitda|contribution|error|page|left|right|top|bottom|confidence|cash|flow|npv|irr|temp|elev|invert|moment|shear|axial|deflection|slope|grade|coord|vacuum|suction|delta|diff|variance|change)\b",
    re.I,
)
_FAIL_STATUS_GUARD_RE = re.compile(r"\b(?:no\s+fail|0\s+fail|zero\s+fail|without\s+fail|fail[- ]?safe|failsafe|non[- ]?concur|n/?a|pending)\b", re.I)
_FAIL_STATUS_VAL_RE = re.compile(
    r"^(?:fail(?:ed|s)?|ng|no[- ]?go|non[- ]?compliant|not\s+compliant|does\s+not\s+comply|exceeds(?:\s+limit)?|overstressed|overloaded|unsafe|unacceptable|deficient|violation|inadequate)(?:\b|[\s:\(\-].{0,40})$",
    re.I,
)
_ALT_TABLE_RE = re.compile(r"(?:alternative|option|trade[_ -]?study|comparison|screening|candidate|vendor[_ ]?eval|matrix)", re.I)
_SEL_COL_RE = re.compile(r"\b(?:selected|recommended|chosen|adopt(?:ed)?|disposition|preferred|rank|decision)\b", re.I)
_EXEMPT_ROW_RE = re.compile(
    r"\b(?:rejected|not\s+selected|eliminated|disqualified|excluded|superseded|do[-_ ]?nothing|no[-_ ]?build|"
    r"existing|before|baseline|as[-_ ]?found|unmitigated|pre[-_ ]?(?:fix|retrofit|upgrade)|rev[_ -]?0|"
    r"preliminary|initial\s+(?:trial|design|iteration)|trial\s*1|sensitivity|stress[-_ ]?test|alternate\s+rejected)\b",
    re.I,
)
_ACTIVE_SELECTED_RE = re.compile(r"^\s*(?:selected|recommended|proposed|adopted|final\s+design|yes|true|chosen|winner)\b", re.I)
_ALL_PASS_CLAIM_RE = re.compile(
    r"(?<!\bif\s)(?<!\btarget:\s)\b(?:all\s+(?:\d+\s+)?(?:items?|members?|circuits?|checks?|requirements?|elements?|components?|tests?|lifts?|lots?)\s+(?:pass(?:ed)?|comply|are\s+compliant|satisfied)|"
    r"100%\s+(?:compliant|pass|feasib)|zero\s+(?:failures?|violations?|exceedances?)|no\s+(?:failures?|violations?|exceedances?)|g\s*=\s*1\s+(?:achieved|verified|satisfied))\b",
    re.I,
)


def audit_table_pass_fail_consistency(
    tables: Sequence[Mapping[str, Any]],
    narrative_text: str = "",
) -> dict[str, Any]:
    """Scan engineering tables for hidden failing rows (FAIL / DCR>1 / margin<0) with 6 Zero-FP guards (G-07).

    Each table dict expects ``{"name": str, "headers": list[str], "rows": list[list[str]]}``
    (optional ``"section": str``).
    """
    hard_fails: list[dict[str, Any]] = []

    for tbl in tables:
        tname = str(tbl.get("name") or "table")
        section = str(tbl.get("section") or "")
        headers = [str(h or "").strip() for h in (tbl.get("headers") or [])]
        rows = [list(r) for r in (tbl.get("rows") or [])]
        if not headers or not rows:
            continue

        is_alt_table = bool(_ALT_TABLE_RE.search(f"{tname} {section}"))
        sel_cols = [i for i, h in enumerate(headers) if _SEL_COL_RE.search(h)]
        is_comment_table = any(re.search(r"(?:review(?:er)?[_ ]?comment|comment(?:_?text)?|finding|deficiency)", h, re.I) for h in headers)

        # Eligible status/DCR/margin columns + paired Before/After suppression
        status_cols = [i for i, h in enumerate(headers) if _STATUS_COL_RE.search(h) and not _EXCLUDED_FAIL_COL_RE.search(h)]
        dcr_cols = [i for i, h in enumerate(headers) if _DCR_COL_RE.search(h) and not _DCR_EXCLUDE_RE.search(h) and not _EXCLUDED_FAIL_COL_RE.search(h)]
        margin_cols = [i for i, h in enumerate(headers) if _ENG_MARGIN_COL_RE.search(h) and not _NON_ENG_MARGIN_RE.search(h) and not _EXCLUDED_FAIL_COL_RE.search(h)]

        for col_list in (status_cols, dcr_cols, margin_cols):
            post_only = [i for i in col_list if _POSTFIX_COL_RE.search(headers[i])]
            if post_only:
                col_list[:] = post_only

        # Infer % vs unity scale per DCR column
        dcr_pct_scale: dict[int, bool] = {}
        for ci in dcr_cols:
            h = headers[ci]
            vals: list[float] = []
            has_pct_cell = False
            for r in rows:
                if ci < len(r):
                    s = str(r[ci] or "").strip()
                    if s.endswith("%"):
                        has_pct_cell = True
                    m_n = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*%?", s.replace(",", ""))
                    if m_n:
                        vals.append(float(m_n.group(1)))
            med = sorted(vals)[len(vals) // 2] if vals else 0.0
            in_pct_band = sum(1 for v in vals if 10.0 < v <= 100.0)
            dcr_pct_scale[ci] = bool(re.search(r"(?:%|pct|percent)", h, re.I) or has_pct_cell or (in_pct_band >= 2 and med > 5.0))

        # Check inverted margin sign convention (Demand - Limit <= 0 on PASS rows)
        margin_inverted: dict[int, bool] = {}
        for ci in margin_cols:
            is_inv = False
            for sc in status_cols:
                pass_neg, pass_tot = 0, 0
                for r in rows:
                    if sc < len(r) and ci < len(r) and re.match(r"^\s*(?:pass|ok|compliant)\b", str(r[sc] or ""), re.I):
                        m_n = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*%?", str(r[ci] or "").strip().replace(",", ""))
                        if m_n:
                            pass_tot += 1
                            if float(m_n.group(1)) < -1e-6:
                                pass_neg += 1
                if pass_tot >= 2 and (pass_neg / pass_tot) >= 0.80:
                    is_inv = True
                    break
            margin_inverted[ci] = is_inv

        # Find optional sibling limit/demand columns for DCR/margin overrides
        lim_col = next((i for i, h in enumerate(headers) if re.search(r"\b(?:allowable_?dcr|dcr_?limit|max_?util)\b", h, re.I)), -1)

        for r_idx, r in enumerate(rows, start=2):
            row_id = str(r[0] if r else f"R{r_idx}").strip() or f"R{r_idx}"
            if len(row_id) > 60:
                row_id = row_id[:60]
            sel_txt = " ".join(str(r[c] or "") for c in sel_cols if c < len(r))
            label_blob = f"{row_id} {sel_txt}"
            is_selected = bool(sel_cols and _ACTIVE_SELECTED_RE.search(sel_txt))
            if not is_selected and _EXEMPT_ROW_RE.search(label_blob):
                continue

            # Signal 1: Explicit Status/Compliance FAIL
            for ci in status_cols:
                if ci >= len(r):
                    continue
                cell = str(r[ci] or "").strip()
                if not cell or len(cell) > 45 or _FAIL_STATUS_GUARD_RE.search(cell):
                    continue
                if re.search(r"\b(?:if|when|means|defined\s+as|criteria|threshold)\b", cell, re.I):
                    continue
                is_rej = bool(re.match(r"^reject(?:ed)?\b", cell, re.I)) and not is_alt_table and not is_comment_table
                if _FAIL_STATUS_VAL_RE.match(cell) or is_rej:
                    hard_fails.append(
                        {"table": tname, "row": r_idx, "item": row_id, "column": headers[ci], "value": cell, "signal": "STATUS_FAIL"}
                    )

            # Signal 2: DCR / Utilization > 1.0 (or > 100% if pct scale)
            for ci in dcr_cols:
                if ci >= len(r):
                    continue
                s = str(r[ci] or "").strip().replace(",", "")
                m_n = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*%?", s)
                if not m_n:
                    continue
                val = float(m_n.group(1))
                thresh = 100.01 if dcr_pct_scale[ci] else 1.0001
                if lim_col >= 0 and lim_col < len(r):
                    lm = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*%?", str(r[lim_col] or "").strip().replace(",", ""))
                    if lm:
                        thresh = float(lm.group(1)) + 1e-4
                if val > thresh and not (not re.search(r"(?:dcr|ratio)", headers[ci], re.I) and 1900 <= val <= 2100):
                    hard_fails.append(
                        {"table": tname, "row": r_idx, "item": row_id, "column": headers[ci], "value": s, "signal": "DCR_EXCEEDS_LIMIT"}
                    )

            # Signal 3: Engineering Margin < 0
            for ci in margin_cols:
                if ci >= len(r) or margin_inverted.get(ci):
                    continue
                s = str(r[ci] or "").strip().replace(",", "")
                m_n = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*%?", s)
                if not m_n:
                    continue
                val = float(m_n.group(1))
                if val < -1e-6:
                    hard_fails.append(
                        {"table": tname, "row": r_idx, "item": row_id, "column": headers[ci], "value": s, "signal": "NEGATIVE_MARGIN"}
                    )

    all_pass_claim = bool(_ALL_PASS_CLAIM_RE.search(narrative_text or ""))
    contradiction = bool(hard_fails and all_pass_claim)
    return {
        "passed": len(hard_fails) == 0,
        "hard_fail_count": len(hard_fails),
        "hard_fails": hard_fails[:20],
        "all_pass_contradiction": contradiction,
    }


# ---------------------------------------------------------------------------
# 8. G-08: Zero-FP PE Structural Linters (DrChecks / CSI 3-Part / MOP)
# ---------------------------------------------------------------------------
_DRCHECKS_COMMENT_COL_RE = re.compile(r"(?:review(?:er)?[_ ]?comment|comment(?:_?text)?|finding|deficiency|eor[_ ]?comment|bcoes|atr[_ ]?comment|review[_ ]?item|question)", re.I)
_DRCHECKS_DISP_COL_RE = re.compile(r"(?:disposition|response|action[_ ]?taken|resolution|designer[_ ]?response|pdt[_ ]?response|eor[_ ]?response|evaluation|corrective[_ ]?action|backcheck)", re.I)
_DRCHECKS_FIO_RE = re.compile(r"\b(?:for\s+information\s+only|\bfio\b|info\s+only|informational|withdrawn|duplicate|no\s+action\s+required)\b", re.I)
_DRCHECKS_BLANK_RE = re.compile(r"^[\[\(]?\s*(?:-|—|--|n/?a|tbd|tba|todo|pending|open|none|\?+)\s*[\]\)]?$", re.I)
_DRCHECKS_RUBBER_RE = re.compile(
    r"^(?:concur|agreed?|noted|acknowledged?|wilco|will\s+comply|ok|okay|done|fixed|updated|addressed|resolved|incorporated|received|understood|yes|no|non[- ]?concur|disagree|see\s+above|same\s+as\s+above|accepted)\.?$",
    re.I,
)
_DRCHECKS_DEFER_RE = re.compile(
    r"\b(?:will\s+(?:review|check|verify|address|consider|look\s+into|update|coordinate|evaluate)|"
    r"to\s+be\s+(?:reviewed|verified|determined|addressed|coordinated|confirmed|resolved)|under\s+review|pending\s+review|"
    r"contractor\s+to\s+(?:verify|confirm|coordinate|determine|field[- ]?verify|check|size|design)|by\s+contractor|field\s+verify|\bvif\b|\btbd\b|\btba\b)\b",
    re.I,
)
_DRCHECKS_SUBSTANTIVE_REF_RE = re.compile(
    r"\b(?:sheet|dwg|drawing|detail|section|spec|para|clause|table|calc|schedule|note|rev|addendum|rfi|nfpa|nec|ashrae|asce|aci|aisc|ibc|ufc)\s*[#A-Z0-9.\-]{1,14}\b",
    re.I,
)
_DRCHECKS_PLACEHOLDER_STUB_RE = re.compile(
    r"\b(?:pre[- ]?sweep|v[12]\s+(?:draft|stub|placeholder|temp|pre[- ]?sweep)|initial\s+draft|placeholder|to\s+be\s+populated|stub\s+response)\b",
    re.I,
)
_DRCHECKS_SHEET_REF_COL_RE = re.compile(
    r"(?:primary[_ ]?sheet|sheets?[_ ]?(?:changed|impacted|affected|updated|revised|ref)|drawing[_ ]?ref|affected[_ ]?dwg)",
    re.I,
)
_DRCHECKS_CONCUR_ACTION_RE = re.compile(
    r"\b(?:concur|incorporat|revis|modif|updat|add|correct|implement)\w*\b",
    re.I,
)

_CSI_NEG_EXCLUDE_RE = re.compile(r"(?:basis[_ -]?of[_ -]?design|\bbod\b|outline[_ -]?spec|narrative|summary|matrix|review|comparison|gap[_ -]?analysis|audit|report|memo|checklist|index|toc|mop|procedure)", re.I)
_CSI_SEC_HDR_RE = re.compile(r"(?mi)^\s*(?:#{1,3}\s*|\*{0,2})SECTION\s+(0[2-9]|[1-4]\d)\s+\d{2}\s+\d{2}(?:\.\d{2})?\b")
_CSI_SEC_XREF_LINE_RE = re.compile(
    r"\b(?:applies\s+to|in\s+accordance\s+with|as\s+specified\s+in|refer\s+to|see\s+section|per\s+section|comply\s+with|coordinate\s+with|conform(?:ing)?\s+to)\b",
    re.I,
)
_CSI_FNAME_6DIGIT_RE = re.compile(r"(?:^|[\s_\-/])(0[2-9]|[1-4]\d)[\s_\-](\d{2})[\s_\-](\d{2})(?:\.\d{2})?(?:\b|[\s_\-.])")
_CSI_FNAME_RE = re.compile(r"(?:^|[_\-/])(?:spec(?:ification)?s?|sec(?:tion)?|div(?:ision)?)[_\-\s]*(?:0[2-9]|[1-4]\d)(?:[_\-\s]*\d{2}[_\-\s]*\d{2})?", re.I)
_CSI_PART1_RE = re.compile(r"(?mi)^\s*(?:#{1,4}\s*|\*{0,2})PART\s+(?:1|I)\b(?:\s*[-–—:\.]\s*|\s+)(?:GENERAL\b)?")
_CSI_PART2_RE = re.compile(r"(?mi)^\s*(?:#{1,4}\s*|\*{0,2})PART\s+(?:2|II)\b(?:\s*[-–—:\.]\s*|\s+)(?:PRODUCTS?\b|MATERIALS?\b|EQUIPMENT\b)?")
_CSI_PART3_RE = re.compile(r"(?mi)^\s*(?:#{1,4}\s*|\*{0,2})PART\s+(?:3|III)\b(?:\s*[-–—:\.]\s*|\s+)(?:EXECUTION\b|INSTALLATION\b)?")
_SPEC_EDIT_TAG_RE = re.compile(
    r"\[\s*(?:NOTE\s*:|EDIT(?:OR)?\s*:|SELECT\s+|INSERT\s+|OPTIONAL\s*:|VERIFY\s+|SPECIFIER\s*:|DESIGNER\s*:|DELETE\s+|TBD|TBA|XX+)\b",
    re.I,
)
_SPEC_BLANK_FIELD_RE = re.compile(r"_{4,}")

_MOP_EXCLUDE_RE = re.compile(r"(?:_log|_register|_schedule|_matrix|punch[_ -]?list|issue[_ -]?log|equipment[_ -]?list|basis[_ -]?of[_ -]?design|\bbod\b)", re.I)
_MOP_FNAME_RE = re.compile(
    r"(?:^|[_\-/])(?:mop|method[_ -]?of[_ -]?procedure|sop|commissioning[_ -]?(?:plan|procedure|script|protocol)|"
    r"cx[_ -]?(?:plan|procedure|script|protocol)|energiz(?:ation|ing)[_ -]?(?:plan|procedure|mop)|"
    r"flush(?:ing)?[_ -]?(?:plan|procedure|mop)|cutover[_ -]?(?:plan|procedure|mop)|startup[_ -]?(?:procedure|plan|protocol)|"
    r"functional[_ -]?(?:test|performance[_ -]?test)|\bfpt\b|switching[_ -]?(?:order|procedure|plan)|hydrotest[_ -]?(?:procedure|plan))",
    re.I,
)
_MOP_TITLE_RE = re.compile(r"\b(?:method\s+of\s+procedure|commissioning\s+script|energization\s+procedure|flushing\s+procedure|cutover\s+procedure|switching\s+procedure|functional\s+performance\s+test)\b", re.I)
_MOP_SAFETY_RE = re.compile(
    r"\b(?:loto|lockout|tagout|lock[- ]?out|tag[- ]?out|nfpa\s*70e|arc[- ]?flash|\bppe\b|zero[- ]?energy|absence\s+of\s+voltage|"
    r"live[- ]dead[- ]live|de[- ]?energiz|eewp|energy\s+isolation|approach\s+boundar|safety\s+watch|29\s*cfr\s*1910\.147|"
    r"isolat(?:e|ion)\s+valve|double[- ]?block[- ]?and[- ]?bleed|depressuriz|vent\s+and\s+drain|pressure\s+relief|relief\s+valve|"
    r"\bsds\b|safety\s+data\s+sheet|chemical\s+hazard|confined\s+space|eye\s*wash|spill\s+containment|hazard\s+control|"
    r"job\s+hazard\s+analysis|\bjha\b|work\s+permit|hot\s+work|exclusion\s+zone)\b",
    re.I,
)
_MOP_ACCEPT_RE = re.compile(
    r"\b(?:acceptance\s+criteri(?:a|on)|pass\s*/\s*fail|go\s*/\s*no[- ]?go|hold[- ]?point|witness\s+(?:point|test)|"
    r"expected\s+(?:result|reading|value|response|telemetry)|verif(?:y|ication)\s+(?:that|criteria|threshold|reading|tolerance)|"
    r"sign[- ]?off|commissioning\s+authority|\bcx\s*a\b|target\s+(?:pressure|flow|temp|voltage|turbidity|conductivity|resistance|balance|velocity|iron|fe|tss))\b",
    re.I,
)
_MOP_ROLLBACK_RE = re.compile(
    r"\b(?:rollback|roll[- ]?back|back[- ]?out|backout|abort|contingency|fallback|fall[- ]?back|revert|"
    r"restore\s+(?:normal|baseline|prior|original|previous)|point\s+of\s+no\s+return|\bponr\b|"
    r"emergency\s+(?:stop|shutdown|operating\s+procedure|\beop\b|response|procedure)|e[- ]?stop|stop[- ]?work\s+authority|fail[- ]?safe\s+recovery)\b",
    re.I,
)


def audit_disposition_and_procedure_completeness(
    *,
    tables: Sequence[Mapping[str, Any]] | None = None,
    text: str = "",
    filename: str = "",
) -> dict[str, Any]:
    """Run Zero-FP 2-gate structural linters for DrChecks disposition tables, CSI 3-Part specs, and MOPs (G-08)."""
    warnings: list[str] = []
    bname = os.path.basename((filename or "").replace("\\", "/"))

    # 8A. DrChecks / EOR Comment Disposition Matrix Linter
    for tbl in tables or ():
        headers = [str(h or "").strip() for h in (tbl.get("headers") or [])]
        rows = [list(r) for r in (tbl.get("rows") or [])]
        if not headers or len(rows) < 2:
            continue
        comm_cols = [i for i, h in enumerate(headers) if _DRCHECKS_COMMENT_COL_RE.search(h)]
        disp_cols = [i for i, h in enumerate(headers) if _DRCHECKS_DISP_COL_RE.search(h) and i not in comm_cols]
        if not (comm_cols and disp_cols):
            continue
        c_col = comm_cols[0]
        sheet_ref_cols = [
            i for i, h in enumerate(headers)
            if _DRCHECKS_SHEET_REF_COL_RE.search(h) and i not in comm_cols
        ]
        # Prefer substantive response/action column alongside evaluation/disposition column
        non_empty_comments = sum(1 for r in rows if c_col < len(r) and len(str(r[c_col] or "").strip()) >= 2)
        if non_empty_comments < 2:
            continue
        bad_rows: list[str] = []
        stub_rows: list[str] = []
        norm_disp_counts: dict[str, int] = {}
        substantive_checked = 0
        concur_checked = 0
        concur_missing_sheet = 0
        for r_idx, r in enumerate(rows, start=2):
            comm_txt = str(r[c_col] or "").strip() if c_col < len(r) else ""
            if len(comm_txt) < 2 or re.match(r"^\s*(?:total|summary|general|discipline)\b", comm_txt, re.I):
                continue
            disp_parts = [str(r[dc] or "").strip() for dc in disp_cols if dc < len(r)]
            combined_disp = " ".join(p for p in disp_parts if p).strip()
            if _DRCHECKS_FIO_RE.search(f"{comm_txt} {combined_disp}"):
                continue
            rid = str(r[0] if r else f"R{r_idx}").strip()[:24]
            if not combined_disp or _DRCHECKS_BLANK_RE.match(combined_disp):
                bad_rows.append(f"{rid}(blank)")
            elif _DRCHECKS_RUBBER_RE.match(combined_disp):
                bad_rows.append(f"{rid}(rubber-stamp:{combined_disp!r})")
            elif _DRCHECKS_PLACEHOLDER_STUB_RE.search(combined_disp):
                stub_rows.append(f"{rid}(placeholder-stub)")
            elif _DRCHECKS_DEFER_RE.search(combined_disp):
                has_substantive = len(combined_disp) >= 75 and bool(
                    _DRCHECKS_SUBSTANTIVE_REF_RE.search(combined_disp) or _QUANT_WITH_UNIT_RE.search(combined_disp)
                )
                if not has_substantive:
                    bad_rows.append(f"{rid}(unanchored-deferral)")
            if combined_disp:
                substantive_checked += 1
                # Normalize comment IDs/numbers to detect mass copy-pasted boilerplate responses
                norm_d = re.sub(r"\b[A-Z]{2,6}-\d[\w-]*\b", "<ID>", combined_disp)
                norm_d = re.sub(r"\d+(?:\.\d+)?", "<N>", norm_d).strip().lower()
                if not _DRCHECKS_SUBSTANTIVE_REF_RE.search(combined_disp):
                    norm_disp_counts[norm_d] = norm_disp_counts.get(norm_d, 0) + 1
                if sheet_ref_cols and _DRCHECKS_CONCUR_ACTION_RE.search(combined_disp):
                    concur_checked += 1
                    has_sheet_val = any(
                        sc < len(r) and str(r[sc] or "").strip() not in ("", "-", "—", "N/A", "n/a", "None")
                        for sc in sheet_ref_cols
                    )
                    if not has_sheet_val:
                        concur_missing_sheet += 1
        tlabel = str(tbl.get("name") or bname or "table")
        if bad_rows:
            warnings.append(
                f"[DISPOSITION_BLANK_OR_DEFERRAL] Comment disposition table {tlabel} has {len(bad_rows)} "
                f"blank/rubber-stamp/deferred row(s): {', '.join(bad_rows[:6])}. Provide substantive "
                "Concur/Non-Concur engineering resolutions citing exact updated sheets, clauses, or calculations."
            )
        stub_reasons: list[str] = []
        if stub_rows:
            stub_reasons.append(f"{len(stub_rows)} placeholder/pre-sweep row(s) ({', '.join(stub_rows[:4])})")
        if substantive_checked >= 8 and norm_disp_counts:
            top_cnt = max(norm_disp_counts.values())
            if top_cnt / substantive_checked >= 0.70:
                stub_reasons.append(
                    f"{top_cnt}/{substantive_checked} rows use identical generic boilerplate without specific sheet/clause citations"
                )
        if concur_checked >= 6 and concur_missing_sheet / concur_checked >= 0.70:
            stub_reasons.append(
                f"{concur_missing_sheet}/{concur_checked} CONCUR/action rows have blank sheet-reference columns ({', '.join(headers[sc] for sc in sheet_ref_cols[:3])})"
            )
        if stub_reasons:
            warnings.append(
                f"[DISPOSITION_STUB_OR_MISSING_REFS] Comment disposition table {tlabel} appears incomplete/stubbed: "
                + "; ".join(stub_reasons)
                + ". Populate exact impacted sheet/view IDs and comment-specific technical resolutions!"
            )

    raw_txt = text or ""
    compact_len = len(re.sub(r"\s+", " ", raw_txt).strip())

    # 8B. CSI MasterFormat Div 02-49 3-Part Specification Linter (Zero-FP single-section & xref-safe)
    is_csi_spec = False
    fname_6d_match = _CSI_FNAME_6DIGIT_RE.search(bname)
    if compact_len >= 300:
        has_div02_49_sec = bool(_CSI_SEC_HDR_RE.search(raw_txt))
        is_uniformat = bool(re.search(r"\buniformat\b", raw_txt, re.I)) and not has_div02_49_sec
        is_div00_01 = bool(re.search(r"(?mi)^\s*SECTION\s+0[01]\s+\d{2}\s+\d{2}\b", raw_txt)) and not has_div02_49_sec
        if not is_uniformat and not is_div00_01:
            has_any_part = bool(_CSI_PART1_RE.search(raw_txt) or _CSI_PART2_RE.search(raw_txt) or _CSI_PART3_RE.search(raw_txt))
            if (fname_6d_match or has_div02_49_sec) and (has_any_part or not _CSI_NEG_EXCLUDE_RE.search(bname)):
                is_csi_spec = True
            elif not _CSI_NEG_EXCLUDE_RE.search(bname):
                signals = int(bool(_CSI_FNAME_RE.search(bname))) + int(has_any_part) + int(
                    bool(re.search(r"(?m)^\s*1\.01\b|\bEND\s+OF\s+SECTION\b", raw_txt))
                )
                if signals >= 2:
                    is_csi_spec = True
    if is_csi_spec:
        chunks: list[tuple[str, str]] = []
        if fname_6d_match:
            # Single-section specification file (e.g. `26 20 00 INTERIOR DISTRIBUTION SYSTEM.docx`):
            # NEVER split on body cross-references (`Section 25 05 11 applies to this section`).
            sec_num = f"SECTION {fname_6d_match.group(1)} {fname_6d_match.group(2)} {fname_6d_match.group(3)}"
            chunks.append((sec_num, raw_txt))
        else:
            # Multi-section master document: only treat true standalone heading lines (<= 85 chars,
            # no cross-reference verbs) as section boundaries.
            sec_matches: list[re.Match[str]] = []
            for sm in _CSI_SEC_HDR_RE.finditer(raw_txt):
                line_end = raw_txt.find("\n", sm.start())
                full_line = raw_txt[sm.start() : (line_end if line_end != -1 else len(raw_txt))].strip()
                if len(full_line) > 85 or _CSI_SEC_XREF_LINE_RE.search(full_line):
                    continue
                # Avoid splitting on plain sentence prose starting with lowercase-case 'Section XX XX XX <sentence>.'
                if re.match(r"^Section\s+\d", full_line) and full_line.endswith("."):
                    continue
                sec_matches.append(sm)
            if sec_matches:
                for si, sm in enumerate(sec_matches):
                    start = sm.start()
                    end = sec_matches[si + 1].start() if si + 1 < len(sec_matches) else len(raw_txt)
                    chunks.append((sm.group(0).strip(), raw_txt[start:end]))
            else:
                chunks.append((bname or "specification", raw_txt))
        for sec_lbl, body in chunks:
            m1, m2, m3 = _CSI_PART1_RE.search(body), _CSI_PART2_RE.search(body), _CSI_PART3_RE.search(body)
            missing = [lbl for lbl, m in (("PART 1 - GENERAL", m1), ("PART 2 - PRODUCTS", m2), ("PART 3 - EXECUTION", m3)) if m is None]
            if missing:
                warnings.append(
                    f"[CSI_SPEC_MISSING_PART] CSI specification {sec_lbl} is missing mandatory MasterFormat "
                    f"SectionFormat part(s): {', '.join(missing)} (include heading with 'NOT USED' if product-less)."
                )
            elif not (m1.start() < m2.start() < m3.start()):
                warnings.append(
                    f"[CSI_SPEC_MISSING_PART] CSI specification {sec_lbl} has out-of-order PART 1 / PART 2 / PART 3 headings."
                )

        # Unresolved UFGS / CSI editing bracket & blank fill-in detector (Zero-FP)
        tag_hits = _SPEC_EDIT_TAG_RE.findall(raw_txt)
        unbalanced_lines = 0
        for ln in raw_txt.splitlines():
            s_ln = ln.strip()
            if not s_ln or "[" not in s_ln:
                continue
            if s_ln.count("[") != s_ln.count("]") and len(s_ln) >= 25:
                # Ignore markdown link continuations
                if not re.search(r"\]\s*\(https?://", s_ln):
                    unbalanced_lines += 1
        blank_hits = _SPEC_BLANK_FIELD_RE.findall(raw_txt)
        if tag_hits or unbalanced_lines >= 2 or len(blank_hits) >= 2:
            spec_lbl = bname or (chunks[0][0] if chunks else "specification")
            reasons_b: list[str] = []
            if tag_hits:
                reasons_b.append(f"{len(tag_hits)} specifier edit tag(s) ({tag_hits[0][:30]!r})")
            if unbalanced_lines >= 2:
                reasons_b.append(f"{unbalanced_lines} paragraph(s) with unbalanced UFGS `[` / `]` brackets")
            if len(blank_hits) >= 2:
                reasons_b.append(f"{len(blank_hits)} unfilled `____` blank field(s)")
            warnings.append(
                f"[SPEC_UNRESOLVED_EDIT_BRACKET] CSI specification {spec_lbl} retains unresolved editing artifacts: "
                + "; ".join(reasons_b)
                + ". Clean all SpecsIntact/UFGS option brackets, editor notes, and fill-in blanks before export."
            )

    # 8C. MOP / Commissioning Procedure Linter (3 discipline-adaptive pillars)
    if compact_len >= 400 and not is_csi_spec and not _MOP_EXCLUDE_RE.search(bname):
        is_mop = bool(_MOP_FNAME_RE.search(bname))
        if not is_mop and _MOP_TITLE_RE.search(raw_txt[:700]):
            step_hits = re.findall(r"(?m)^\s*(?:Step\s+)?\d{1,2}[\.\):]\s+\S", raw_txt)
            if len(step_hits) >= 4:
                is_mop = True
        if is_mop:
            lbl = bname or "procedure"
            if not _MOP_SAFETY_RE.search(raw_txt):
                warnings.append(
                    f"[MOP_MISSING_SAFETY_ISOLATION] Procedure {lbl} lacks explicit energy/hazard isolation "
                    "(LOTO / NFPA 70E / zero-energy / isolation valve / depressurization / SDS / JHA)."
                )
            if not _MOP_ACCEPT_RE.search(raw_txt):
                warnings.append(
                    f"[MOP_MISSING_ACCEPTANCE_CRITERIA] Procedure {lbl} lacks explicit quantitative "
                    "acceptance criteria, hold-points, or pass/fail sign-off thresholds."
                )
            if not _MOP_ROLLBACK_RE.search(raw_txt):
                warnings.append(
                    f"[MOP_MISSING_ABORT_ROLLBACK] Procedure {lbl} lacks explicit abort, back-out/rollback, "
                    "or emergency stop/recovery steps."
                )

    return {
        "passed": len(warnings) == 0,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 9. Evidence-Grounded Rubric & Anti-Empty-Quote Linter (RULERS / HealthBench)
# ---------------------------------------------------------------------------
_RATIONALE_MARKER_RE = re.compile(
    r"\b(?:because|due\s+to|governed\s+by|controlled\s+by|binding|limited\s+by|therefore|driven\s+by|"
    r"per\s+[A-Z0-9]+|in\s+accordance\s+with|as\s+specified\s+in|excluded\s+because|superseded\s+by|"
    r"rather\s+than|section\s+\d+|clause\s+\d+|table\s+\d+|margin|safety\s+factor|\bdcr\b|utilization|"
    r"acceptance\s+criteri(?:a|on)|hold[- ]?point|loto|"
    r"asce|ashrae|nec|nfpa|aisc|aci|ieee|astm|nist|ufc|ibc|iso|osha|cfr|bsria|cibse|smacna|asme|"
    r"ansi|ul|awwa|sdi|aisi|fhwa|usbr|nrcs|aace|ada|nureg|femp|epa|usace|navfac|neta|neca)\b",
    re.I,
)
_EXCLUSION_MARKER_RE = re.compile(
    r"\b(?:supersed(?:ed|es|ing)|obsolete|replaced\s+by|excluded|ignored|overridden|prior\s+rev|"
    r"not\s+used|archived|distractor|non[- ]bod|rejected)\b",
    re.I,
)
_DECISIVE_VERDICT_RE = re.compile(
    r"\b(?:recommend(?:ed|s)?|select(?:ed)?|adopt(?:ed)?|pass(?:es)?|fail(?:s)?|compliant|"
    r"non[- ]compliant|approve[ds]?|reject(?:ed)?|governing|conclu(?:de|sion)|disposition|final\s+design|hold|no[- ]?go)\b",
    re.I,
)
_FATAL_HEDGE_RE = re.compile(
    r"\b(?:it\s+depends|cannot\s+be\s+determined\s+without|further\s+study\s+is\s+required\s+to\s+decide|"
    r"either\s+[^.\n]{2,45}\s+or\s+[^.\n]{2,45}\s+(?:could|may|might)\s+(?:work|be\s+used|suffice)|"
    r"might\s+possibly|could\s+potentially)\b",
    re.I,
)
_QUANT_WITH_UNIT_RE = re.compile(
    r"(?:\$\s*\d[\d,]*(?:\.\d+)?[kKmMbB]?|\b\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|°[CF]\b|(?:pct|kW|MW|W|kVA|MVA|VA|kWh|MWh|A|kA|kAIC|V|kV|kcmil|MCM|AWG|ft/s|m/s|fpm|fps|"
    r"ft|in|mm|cm|m|m2|ft2|sqft|sf|psi|psig|psia|psf|ksi|ksf|kPa|MPa|"
    r"lbf|lbs?|kips?|kN|GPM|CFM|CFS|BTU/h|BTUh|MBH|tons?|TR|USD|days?|hrs?|hr|min|sec|yr|years?|"
    r"dB|dBA|Hz|ohms?|kg|BCY|LCY|CCY|CY|NTU|mg/L|ppm|ppb|pH|deg[CF]|pcf|plf|klf|kip-ft)\b))",
    re.I,
)
_CAVEAT_HEADING_RE = re.compile(r"\b(?:assumption|limitation|risk|caveat|uncertainty|sensitivity|future\s+work)\b", re.I)
_VERDICT_HEADING_RE = re.compile(r"\b(?:executive\s+summary|summary|recommendation|verdict|conclusion|disposition)\b", re.I)
_STUB_PLACEHOLDER_RE = re.compile(r"\b(?:TBD|TBA|TODO|FIXME|placeholder|insert\s+here|lorem\s+ipsum)\b", re.I)


def verify_quote_in_text(
    quote: str,
    artifact_text: str,
    *,
    min_ratio: float = 0.92,
) -> dict[str, Any]:
    """Deterministically verify that a rubric evidence quote exists in the deliverable text (RULERS)."""
    norm_q = re.sub(r"\s+", " ", (quote or "").strip()).lower()
    norm_doc = re.sub(r"\s+", " ", (artifact_text or "").strip()).lower()
    if len(norm_q) < 12:
        return {"verified": False, "match_type": "too_short", "similarity": 0.0}
    if norm_q in norm_doc:
        return {"verified": True, "match_type": "exact", "similarity": 1.0}
    q_clean = norm_q.rstrip(".,;:!?")
    if len(q_clean) >= 12 and q_clean in norm_doc:
        return {"verified": True, "match_type": "exact", "similarity": 0.99}
    w = len(norm_q)
    pad = max(2, min(8, int(w * 0.08)))
    step = max(1, w // 6)
    best = 0.0
    for idx in range(0, max(1, len(norm_doc) - w + 1), step):
        cand = norm_doc[idx : idx + w + pad]
        ratio = SequenceMatcher(None, norm_q, cand[:w]).ratio()
        if ratio > best:
            best = ratio
            if best >= min_ratio:
                break
        if pad > 0 and len(cand) > w:
            ratio2 = SequenceMatcher(None, norm_q, cand).ratio()
            if ratio2 > best:
                best = ratio2
                if best >= min_ratio:
                    break
    return {
        "verified": best >= min_ratio,
        "match_type": "fuzzy" if best >= min_ratio else "unmatched",
        "similarity": round(best, 4),
    }


def _split_markdown_sections(text: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    cur_heading = "__top__"
    buf: list[str] = []
    for ln in (text or "").splitlines():
        hm = re.match(r"^\s*#{1,4}\s+(.+?)\s*$", ln)
        if hm:
            if buf:
                sections.append((cur_heading, "\n".join(buf)))
            cur_heading = hm.group(1).strip()
            buf = []
        else:
            buf.append(ln)
    if buf or cur_heading != "__top__":
        sections.append((cur_heading, "\n".join(buf)))
    return sections


def audit_rubric_evidence_coverage(
    report_text: str,
    *,
    required_topics: Sequence[str] | None = None,
    authoritative_files: Sequence[str] | None = None,
    superseded_files: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Audit narrative engineering report for Anti-Empty-Quote rubric readiness (RULERS / HealthBench)."""
    text = report_text or ""
    low = text.lower()
    issues: list[str] = []
    warnings: list[str] = []
    sections = _split_markdown_sections(text)

    pm = _STUB_PLACEHOLDER_RE.search(text)
    if pm:
        issues.append(f"[RUBRIC_PLACEHOLDER] Found unresolved placeholder token {pm.group(0)!r}.")

    missing_topics: list[str] = []
    for topic in required_topics or ():
        t_clean = str(topic).strip()
        if t_clean and t_clean.lower() not in low:
            missing_topics.append(t_clean)
    if missing_topics:
        warnings.append(f"[RUBRIC_MISSING_TOPIC] Required topic(s) not explicitly named: {', '.join(missing_topics[:8])}.")

    quant_hits = _QUANT_WITH_UNIT_RE.findall(text)
    if len(text.strip()) >= 600 and len(quant_hits) < 3:
        warnings.append(
            f"[RUBRIC_NO_QUANTITATIVE_EVIDENCE] Report has only {len(quant_hits)} explicit number+unit pair(s) (< 3)."
        )

    rat_hits = _RATIONALE_MARKER_RE.findall(text)
    if len(text.strip()) >= 400 and len(rat_hits) < 2:
        warnings.append(
            f"[RUBRIC_MISSING_RATIONALE] Report has only {len(rat_hits)} engineering rationale/clause citation marker(s) (< 2)."
        )

    verdict_chunks: list[str] = []
    for h, body in sections:
        if _CAVEAT_HEADING_RE.search(h):
            continue
        if h == "__top__" or _VERDICT_HEADING_RE.search(h):
            verdict_chunks.append(body)
    verdict_scope = "\n".join(verdict_chunks) if verdict_chunks else text[: max(400, int(len(text) * 0.30))]
    hedge_m = _FATAL_HEDGE_RE.search(verdict_scope)
    has_decisive = bool(_DECISIVE_VERDICT_RE.search(verdict_scope))
    if hedge_m:
        warnings.append(
            f"[RUBRIC_HEDGED_VERDICT] Ambiguous hedging in verdict/summary section ({hedge_m.group(0)!r}); "
            "commit to a single authoritative engineering disposition."
        )
    elif len(text.strip()) >= 500 and not has_decisive:
        warnings.append(
            "[RUBRIC_NO_FRONT_VERDICT] Opening/Executive Summary lacks an explicit decisive engineering verdict."
        )

    uncited_auth: list[str] = []
    for af in authoritative_files or ():
        bname = os.path.basename(str(af).replace("\\", "/")).lower()
        stem = os.path.splitext(bname)[0]
        if bname and bname not in low and (len(stem) < 4 or stem not in low):
            uncited_auth.append(os.path.basename(str(af)))
    if uncited_auth:
        warnings.append(
            f"[RUBRIC_UNCITED_AUTHORITY] Governing file(s) not explicitly cited in report: {', '.join(uncited_auth[:6])}."
        )

    sup_list = [os.path.basename(str(s).replace("\\", "/")).lower() for s in (superseded_files or ()) if str(s).strip()]
    if sup_list:
        any_explicit_excl = bool(_EXCLUSION_MARKER_RE.search(low))
        unqualified_hits: list[str] = []
        mentioned_any = False
        for sup_b in sup_list:
            stem = os.path.splitext(sup_b)[0]
            needle = sup_b if sup_b in low else (stem if len(stem) >= 5 and stem in low else "")
            if not needle:
                continue
            mentioned_any = True
            for m_hit in re.finditer(re.escape(needle), low):
                win = low[max(0, m_hit.start() - 140) : min(len(low), m_hit.end() + 140)]
                if not _EXCLUSION_MARKER_RE.search(win):
                    unqualified_hits.append(sup_b)
                    break
        if unqualified_hits:
            issues.append(
                f"[NARRATIVE_SUPERSEDED_UNQUALIFIED] Superseded/distractor file(s) cited without explicit "
                f"exclusion tag: {', '.join(sorted(set(unqualified_hits))[:6])}."
            )
        elif not mentioned_any and not any_explicit_excl:
            warnings.append(
                "[NARRATIVE_SILENT_EXCLUSION] Excluded superseded/distractor files exist in triage, but report "
                "contains zero explicit exclusion statement (causes LLM-judge `quote: ''` misses)."
            )

    return {
        "passed": len(issues) == 0 and len(warnings) == 0,
        "issues": issues,
        "warnings": warnings,
        "quantitative_unit_hits": len(quant_hits),
        "rationale_marker_hits": len(rat_hits),
        "section_count": len([h for h, _ in sections if h != "__top__"]),
    }


# ---------------------------------------------------------------------------
# 10. Metamorphic Sensitivity, Binding Margin (CATTS), & Commercial Rounding
# ---------------------------------------------------------------------------
def run_metamorphic_sensitivity_check(
    model_fn: Callable[[Mapping[str, float]], Mapping[str, float] | float],
    base_inputs: Mapping[str, float],
    expected_signs: Mapping[str, int] | Mapping[str, Mapping[str, int]],
    *,
    delta: float = 0.10,
) -> dict[str, Any]:
    """Perturb model inputs by +delta to verify physical monotonicity and detect dead/hardcoded outputs (LLMORPH)."""
    base_raw = model_fn(dict(base_inputs))
    base_out = {"__scalar__": float(base_raw)} if isinstance(base_raw, (int, float)) else {k: float(v) for k, v in base_raw.items()}

    anomalies: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    for inp_k, sign_spec in expected_signs.items():
        if inp_k not in base_inputs:
            anomalies.append({"input": inp_k, "error": "missing_base_input"})
            continue
        x0 = float(base_inputs[inp_k])
        step = x0 * float(delta) if abs(x0) > 1e-12 else float(delta)
        pert_inputs = dict(base_inputs)
        pert_inputs[inp_k] = x0 + step
        try:
            p_raw = model_fn(pert_inputs)
            p_out = {"__scalar__": float(p_raw)} if isinstance(p_raw, (int, float)) else {k: float(v) for k, v in p_raw.items()}
        except Exception as exc:
            anomalies.append({"input": inp_k, "error": f"perturbation_exception: {exc}"})
            continue

        targets = {"__scalar__": int(sign_spec)} if isinstance(sign_spec, int) else {k: int(v) for k, v in sign_spec.items()}
        for out_k, exp_sign in targets.items():
            if out_k not in base_out or out_k not in p_out:
                anomalies.append({"input": inp_k, "output": out_k, "error": "missing_output_key"})
                continue
            y0, y1 = base_out[out_k], p_out[out_k]
            dy = y1 - y0
            scale = max(1.0, abs(y0), abs(y1))
            if abs(dy) <= 1e-12 * scale:
                status = "ZERO_SENSITIVITY_DEAD_FORMULA"
                anomalies.append({"input": inp_k, "output": out_k, "y0": y0, "y1": y1, "expected_sign": exp_sign, "diagnosis": status})
            elif (exp_sign > 0 and dy < 0) or (exp_sign < 0 and dy > 0):
                status = "SIGN_INVERSION"
                anomalies.append({"input": inp_k, "output": out_k, "y0": y0, "y1": y1, "expected_sign": exp_sign, "diagnosis": status})
            else:
                status = "OK"
            checks.append({"input": inp_k, "output": out_k, "dy": dy, "status": status})

    return {
        "passed": len(anomalies) == 0,
        "checks_run": len(checks),
        "anomalies": anomalies,
        "details": checks,
    }


def audit_binding_margins(
    items: Sequence[Mapping[str, Any]],
    *,
    knife_edge_band: float = 0.05,
) -> dict[str, Any]:
    """Classify engineering constraints into G=1 failures vs CATTS knife-edge audit targets."""
    violations: list[dict[str, Any]] = []
    knife_edge: list[dict[str, Any]] = []
    comfortable: int = 0

    for idx, it in enumerate(items):
        cid = str(it.get("id") or it.get("name") or f"ITEM-{idx + 1}")
        dcr: float | None = None
        rel_margin: float | None = None

        if it.get("dcr") is not None:
            dcr = float(it["dcr"])
            rel_margin = 1.0 - dcr
        elif it.get("demand") is not None and it.get("capacity") is not None:
            cap = float(it["capacity"])
            dem = float(it["demand"])
            if cap <= 0:
                violations.append({"id": cid, "reason": f"non_positive_capacity({cap})"})
                continue
            dcr = dem / cap
            rel_margin = (cap - dem) / cap
        elif it.get("margin") is not None:
            m = float(it["margin"])
            lim = abs(float(it.get("limit") or it.get("limit_value") or 1.0)) or 1.0
            rel_margin = m / lim
            dcr = 1.0 - rel_margin

        if rel_margin is None or not math.isfinite(rel_margin):
            continue
        if rel_margin < -1e-9:
            violations.append({"id": cid, "dcr": round(dcr or 0.0, 5), "rel_margin": round(rel_margin, 5)})
        elif rel_margin <= float(knife_edge_band):
            knife_edge.append({"id": cid, "dcr": round(dcr or 0.0, 5), "rel_margin": round(rel_margin, 5)})
        else:
            comfortable += 1

    return {
        "g1_feasible": len(violations) == 0,
        "violation_count": len(violations),
        "knife_edge_count": len(knife_edge),
        "comfortable_count": comfortable,
        "violations": violations,
        "knife_edge_targets": knife_edge,
    }


def audit_commercial_rounding(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Verify safe commercial round-up, integer counts, and standard catalog increments (T7)."""
    violations: list[dict[str, Any]] = []
    for idx, it in enumerate(items):
        cid = str(it.get("id") or f"ITEM-{idx + 1}")
        req = float(it["required"])
        sel = float(it["selected"])
        if sel + 1e-9 < req:
            violations.append({"id": cid, "issue": "UNSAFE_ROUND_DOWN", "required": req, "selected": sel})
            continue
        if it.get("require_integer") and abs(sel - round(sel)) > 1e-9:
            violations.append({"id": cid, "issue": "NON_INTEGER_PROCUREMENT_COUNT", "required": req, "selected": sel})
            continue
        std_sizes = it.get("standard_sizes")
        if isinstance(std_sizes, (list, tuple)) and std_sizes:
            std_f = sorted(float(s) for s in std_sizes)
            if not any(abs(sel - s) <= 1e-6 * max(1.0, abs(s)) for s in std_f):
                violations.append({"id": cid, "issue": "NON_STANDARD_CATALOG_SIZE", "required": req, "selected": sel})
    return {
        "passed": len(violations) == 0,
        "checked": len(items),
        "violations": violations,
    }


VANGUARD_GRADER_LENS_SOURCE: str = Path(__file__).read_text(encoding="utf-8")
