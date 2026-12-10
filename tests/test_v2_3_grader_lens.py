"""Tests for v2.3 Benchmark-Designer ("Grader-Lens") toolkit, Type C gates (G-01..G-06),
CATTS Challenger routing, and zero-cost emergency executive-summary synthesis."""

from __future__ import annotations

import asyncio
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from vanguard import (
    challenger,
    container_audit,
    drawing_tiler,
    eng_standards_50,
    eng_toolkit,
    ooxml_verifier,
    toolkit_registry,
    vanguard_civil_struct,
    vanguard_elec,
    vanguard_grader_lens as gl,
    vanguard_invariants,
    vanguard_mech,
)
from vanguard.agent_loop import VanguardAgent
from vanguard.container_audit import AuditReport, audit_directory_local


def test_precedence_and_revision_cluster_classification() -> None:
    files = [
        "90_archive/Addendum_01_Superseded.pdf",
        "00_admin/Addendum_02_Issued.pdf",
        "01_specs/Div26_Electrical_Spec_Rev0.pdf",
        "01_specs/Div26_Electrical_Spec_Rev2.pdf",
        "02_drawings/E-101_Power_Plan.dxf",
        "03_memos/Preliminary_BOD_Memo.docx",
    ]
    res = gl.classify_document_precedence(files)
    assert res["total_files"] == 6
    # Active Addendum_02 ranks #1; archived addendum is forced to rank 9 (superseded)
    assert res["ranked_files"][0]["basename"] == "Addendum_02_Issued.pdf"
    assert res["ranked_files"][0]["precedence_rank"] == 1
    assert "90_archive/Addendum_01_Superseded.pdf" in res["superseded_or_draft_candidates"]
    assert "01_specs/Div26_Electrical_Spec_Rev0.pdf" in res["superseded_or_draft_candidates"]
    assert "03_memos/Preliminary_BOD_Memo.docx" in res["superseded_or_draft_candidates"]
    assert any(
        c["governing_candidate"].endswith("Div26_Electrical_Spec_Rev2.pdf")
        and any(o.endswith("Div26_Electrical_Spec_Rev0.pdf") for o in c["older_or_conflicting"])
        for c in res["revision_clusters"]
    )


def test_4domain_trap_triggers_across_all_disciplines() -> None:
    corpus = (
        "Addendum 2 supersedes Rev 0 BOD memo. Site is in Denver at elevation 5280 ft using "
        "35% propylene glycol in a closed-loop chilled water system with ASHRAE 62.1 ventilation. "
        "Electrical continuous load 125% voltage drop with 75 C lug rating and NEC 705.12 120% backfed PV. "
        "Civil excavation mixes BCY and LCY with overconsolidated clay OCR=2.5, double drainage, and emergency spillway freeboard. "
        "Structural ASCE 7 LRFD vs ASD 0.7E diaphragm, unshored wet concrete composite deck, cracked concrete anchors, "
        "commercial round up with 10% waste factor, and MOP LOTO rollback procedure."
    )
    res = gl.check_4domain_trap_triggers(corpus)
    trap_ids = {t["trap_id"] for t in res["traps"]}
    assert "T1_PRECEDENCE" in trap_ids
    assert "T2_NON_BOD_DISTRACTOR" in trap_ids
    assert "T3_MECH_ALTITUDE_GLYCOL_NPSH" in trap_ids
    assert "T5_MECH_ASHRAE621_LCC" in trap_ids
    assert "T4_ELEC_CONTINUOUS_VD_LUG" in trap_ids
    assert "T5_ELEC_DER_120_COORDINATION" in trap_ids
    assert "T6_CIVIL_EARTHWORK_GEOTECH" in trap_ids
    assert "T5_CIVIL_SPILLWAY_SETBACK" in trap_ids
    assert "T4_STRUCT_LRFD_ASD_WIND_SEISMIC" in trap_ids
    assert "T5_STRUCT_UNSHORED_CRACKED_PONDING" in trap_ids
    assert "T7_COMMERCIAL_ROUNDING_WASTE" in trap_ids
    assert "T8_MOP_CSI_DRCHECKS_CLOSURE" in trap_ids

    clean = gl.check_4domain_trap_triggers("Compute the area of a simple triangle with base 4 and height 5.")
    assert clean["triggered_count"] == 0


def test_extract_prompt_contract_generates_default_fail_skeleton() -> None:
    prompt = (
        "Produce `output/submission.zip` containing `calc_model.xlsx`, `constraint_register.csv`, and `basis_of_design.md`. "
        "Cumulative voltage drop must not exceed 5.0% across feeder and branch circuits. "
        "Do not cite superseded Rev 0 drawings from 90_archive/."
    )
    contract = gl.extract_prompt_contract(
        prompt,
        workspace_files=["specs/Spec_Rev2.pdf", "90_archive/Drawing_Rev0.pdf"],
    )
    assert contract["contract_version"].startswith("1.") and contract["contract_version"].endswith("-locked")
    assert "output/submission.zip" in contract["expected_deliverables"]
    assert "calc_model.xlsx" in contract["expected_deliverables"]
    assert len(contract["negative_constraint_clauses"]) >= 1
    assert len(contract["track_b_rubric_probes"]) == 5
    reqs = contract["requirements_register_skeleton"]["requirements"]
    assert len(reqs) >= 4
    assert all(r["passed"] is False for r in reqs)
    assert contract["workspace_precedence"] is not None


def test_cross_artifact_numeric_reconciliation_and_fp_guards() -> None:
    # 1. Clean consistent set (including rounding half-ULP $4.2M vs 4,241,000 + opposite scenario tags + distinct entities)
    clean_artifacts = {
        "summary.json": {
            "total_cost_usd": 4241000.0,
            "peak_load_kw": 450.25,
            "baseline_total_cost": 5000000.0,
        },
        "report.md": (
            "Total Cost: $4.2M\n"
            "Peak Load: 450.3 kW\n"
            "Option B Total Cost: $3,800,000\n"
            "AHU-01 Design Flow: 12000 CFM\n"
            "AHU-02 Design Flow: 18500 CFM\n"
        ),
    }
    clean_res = gl.reconcile_cross_artifact_numbers(clean_artifacts)
    assert clean_res["passed"] is True, clean_res["discrepancies"]

    # 2. Catch 10^3 prefix slip, 100x percent slip, 12x ft-vs-in slip, and stale numeric drift
    bad_artifacts = {
        "summary.json": {
            "peak_load_kw": 450.0,
            "max_voltage_drop_pct": 4.0,
            "total_cost_usd": 142600.0,
            "total_length_ft": 100.0,
        },
        "report.md": (
            "Peak Load: 450000 kW\n"
            "Max Voltage Drop: 0.04 %\n"
            "Total Cost: $168,500\n"
            "Total Length: 1200 ft\n"
        ),
    }
    bad_res = gl.reconcile_cross_artifact_numbers(bad_artifacts)
    assert bad_res["passed"] is False
    diags = {d["metric_key"]: d["diagnosis"] for d in bad_res["discrepancies"]}
    assert diags.get("peak_load") == "PREFIX_10E3_SLIP"
    assert diags.get("max_voltage_drop") == "PCT_FRACTION_100X_SLIP"
    assert diags.get("total_length") == "FT_VS_IN_12X"
    assert str(diags.get("total_cost", "")).startswith("STALE_NUMERIC_DRIFT")


def test_rubric_evidence_coverage_and_verify_quote() -> None:
    strong_report = (
        "# Basis of Design Report\n\n"
        "## Executive Summary\n"
        "We recommend and select the 500 kW closed-loop cooling plant per ASHRAE 90.1 Section 6.5 and "
        "Addendum_02.pdf. Final verified 25-year LCC is $1,420,500 with peak demand 485 kW and max pressure drop 18.4 psi "
        "(DCR = 0.86, safety margin = 14%). Prior Spec_Rev0.pdf is [SUPERSEDED - EXCLUDED] because Addendum_02.pdf "
        "tightened wet-bulb design criteria.\n\n"
        "## Assumptions and Limitations\n"
        "Sensitivity to utility rate escalation is bounded; it depends on future tariff changes outside the 25-year NIST 135 window.\n"
    )
    ok_res = gl.audit_rubric_evidence_coverage(
        strong_report,
        required_topics=["ASHRAE 90.1", "LCC"],
        authoritative_files=["specs/Addendum_02.pdf"],
        superseded_files=["archive/Spec_Rev0.pdf"],
    )
    assert ok_res["passed"] is True, (ok_res["issues"], ok_res["warnings"])

    # Verify quote helper: exact, whitespace-normalized fuzzy, and fabricated rejection
    assert gl.verify_quote_in_text("Final verified 25-year LCC is $1,420,500", strong_report)["verified"] is True
    assert gl.verify_quote_in_text("Final verified  25-year\nLCC is $1,420,500!", strong_report)["verified"] is True
    assert gl.verify_quote_in_text("Chiller capacity is 9999 TR per imaginary clause", strong_report)["verified"] is False

    # Weak report with verdict hedging, silent superseded exclusion, and unqualified superseded citation
    weak_report = (
        "# Summary\n"
        "Either Option A or Option B could work depending on vendor preference; it depends on contractor review. "
        "Values were taken from Spec_Rev0.pdf for general guidance across the project without further checks. "
        + ("Additional generic commentary without code clauses or numeric engineering units. " * 12)
    )
    bad_res = gl.audit_rubric_evidence_coverage(
        weak_report,
        superseded_files=["Spec_Rev0.pdf"],
    )
    assert bad_res["passed"] is False
    combined = " ".join(bad_res["issues"] + bad_res["warnings"])
    assert "[RUBRIC_HEDGED_VERDICT]" in combined
    assert "[NARRATIVE_SUPERSEDED_UNQUALIFIED]" in combined
    assert "[RUBRIC_NO_QUANTITATIVE_EVIDENCE]" in combined


def test_metamorphic_sensitivity_binding_margins_and_commercial_rounding() -> None:
    def good_model(inp: dict[str, float]) -> dict[str, float]:
        return {"stress": inp["load"] / inp["area"], "fos": (inp["yield_s"] * inp["area"]) / inp["load"]}

    ok_meta = gl.run_metamorphic_sensitivity_check(
        good_model,
        {"load": 100.0, "area": 10.0, "yield_s": 36.0},
        {"load": {"stress": +1, "fos": -1}, "area": {"stress": -1, "fos": +1}},
    )
    assert ok_meta["passed"] is True

    def broken_model(inp: dict[str, float]) -> dict[str, float]:
        return {"stress": 42.0, "fos": inp["load"] * 0.01}  # dead formula + inverted sign

    bad_meta = gl.run_metamorphic_sensitivity_check(
        broken_model,
        {"load": 100.0},
        {"load": {"stress": +1, "fos": -1}},
    )
    assert bad_meta["passed"] is False
    diag_set = {a["diagnosis"] for a in bad_meta["anomalies"]}
    assert "ZERO_SENSITIVITY_DEAD_FORMULA" in diag_set
    assert "SIGN_INVERSION" in diag_set

    margins = gl.audit_binding_margins(
        [
            {"id": "CKT-1", "demand": 4.90, "capacity": 5.00},  # rel_margin = 2% -> knife edge
            {"id": "CKT-2", "demand": 5.10, "capacity": 5.00},  # violation
            {"id": "CKT-3", "demand": 3.00, "capacity": 5.00},  # comfortable
        ]
    )
    assert margins["g1_feasible"] is False
    assert margins["violation_count"] == 1
    assert margins["knife_edge_count"] == 1
    assert margins["knife_edge_targets"][0]["id"] == "CKT-1"

    rnd = gl.audit_commercial_rounding(
        [
            {"id": "BKR-1", "required": 118.4, "selected": 125.0, "standard_sizes": [100, 125, 150, 200]},
            {"id": "BKR-2", "required": 118.4, "selected": 110.0, "standard_sizes": [100, 110, 125]},
            {"id": "FIX-1", "required": 14.2, "selected": 14.5, "require_integer": True},
        ]
    )
    assert rnd["passed"] is False
    issue_codes = {v["issue"] for v in rnd["violations"]}
    assert "UNSAFE_ROUND_DOWN" in issue_codes
    assert "NON_INTEGER_PROCUREMENT_COUNT" in issue_codes


def test_container_audit_grader_lens_gates_g01_to_g05(tmp_path: Path) -> None:
    scratch = tmp_path / "_vanguard"
    out_dir = tmp_path / "output"
    scratch.mkdir()
    out_dir.mkdir()

    # Triage marks Spec_Rev0.pdf as superseded
    (scratch / "corpus_triage.json").write_text(
        json.dumps({"superseded_or_distractor_files": ["90_archive/Spec_Rev0.pdf"]}),
        encoding="utf-8",
    )
    # Requirements register with 1 passed knife-edge constraint (margin = 2% <= 5%)
    reg_path = scratch / "requirements_register.json"
    reg_path.write_text(
        json.dumps(
            {
                "requirements": [
                    {
                        "id": "REQ-VD",
                        "description": "Cumulative voltage drop <= 5.0%",
                        "computed_value": 4.92,
                        "op": "<=",
                        "limit_value": 5.0,
                        "margin": 0.08,
                        "passed": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    # Create submission.zip with cross-artifact 10^3 slip + hedged narrative citing Spec_Rev0.pdf unqualified
    zip_path = out_dir / "submission.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(
            "metrics_summary.json",
            json.dumps({"peak_load_kw": 250.0, "total_cost_usd": 120000.0}),
        )
        zf.writestr(
            "basis_of_design_report.md",
            "# Executive Summary\n\n"
            "## Conclusion\n"
            "Either Option A or Option B could work; it depends on procurement. "
            "Peak Load: 250000 kW and Total Cost: $145,000 per Spec_Rev0.pdf. "
            + ("Generic prose narrative padding without extra engineering clauses. " * 22),
        )

    # Create XLSX with formula-dominated column B having 1 isolated hardcoded cell B4
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Item", "Calc"])
    ws.append(["A", "=10*2"])
    ws.append(["B", "=20*2"])
    ws.append(["C", 60])  # isolated hardcode!
    ws.append(["D", "=40*2"])
    ws.append(["E", "=50*2"])
    ws.append(["Total", "=SUM(B2:B6)"])
    xlsx_path = out_dir / "calc_schedule.xlsx"
    wb.save(xlsx_path)

    # Optionally create DXF with mismatched DIMENSION text override if ezdxf installed
    has_ezdxf = False
    try:
        import ezdxf  # type: ignore

        doc = ezdxf.new("R2010")
        doc.header["$INSUNITS"] = 1
        doc.header["$MEASUREMENT"] = 0
        msp = doc.modelspace()
        msp.add_line((0, 0), (10, 0))
        dim = msp.add_linear_dim(base=(0, 3), p1=(0, 0), p2=(10, 0), override={"dimtxt": 0.25})
        dim.dimension.dxf.text = "25.0"  # lies vs actual 10.0!
        dim.render()
        doc.saveas(out_dir / "plan.dxf")
        has_ezdxf = True
    except ImportError:
        pass

    report = audit_directory_local(
        [str(out_dir)],
        render_dir=str(scratch),
        render_visuals=False,
        requirements_register_path=str(reg_path),
    )
    # All new Grader-Lens gates are soft warnings -> zero false critical blocking
    assert report.ok is True, report.critical_errors
    joined_w = "\n".join(report.warnings)
    assert "[NARRATIVE_SUPERSEDED_UNQUALIFIED]" in joined_w
    assert "[RUBRIC_HEDGED_VERDICT]" in joined_w
    assert "[XARTIFACT_SCALE_SLIP]" in joined_w
    assert "[XARTIFACT_NUMERIC_DRIFT]" in joined_w
    assert "[XLSX_HARDCODE_IN_FORMULA_COL]" in joined_w
    assert "[KNIFE_EDGE_MARGIN]" in joined_w
    if has_ezdxf:
        assert "[DXF_DIM_OVERRIDE_MISMATCH]" in joined_w


def test_challenger_catts_priority_target_routing() -> None:
    rep_with_targets = AuditReport(
        ok=True,
        warnings=[
            "[KNIFE_EDGE_MARGIN] 1 passed requirement(s) are within <=5% of hard feasibility limits: REQ-VD (rel_margin=1.60%)",
            "[XARTIFACT_SCALE_SLIP] Cross-artifact KPI mismatch for `peak_load` (PREFIX_10E3_SLIP)",
            "Minor benign notice",
        ],
    )
    prompt_hit = challenger._build_challenger_initial_prompt(
        instruction="Verify feeder sizing.",
        candidate_summary="Done.",
        audit_report=rep_with_targets,
        workdir="/workspace",
    )
    assert "<high_priority_grader_lens_targets>" in prompt_hit
    assert "[KNIFE_EDGE_MARGIN]" in prompt_hit
    assert "[XARTIFACT_SCALE_SLIP]" in prompt_hit
    assert "Minor benign notice" not in prompt_hit.split("<high_priority_grader_lens_targets>", 1)[1]

    rep_clean = AuditReport(ok=True, warnings=["Minor benign notice"])
    prompt_clean = challenger._build_challenger_initial_prompt(
        instruction="Verify feeder sizing.",
        candidate_summary="Done.",
        audit_report=rep_clean,
        workdir="/workspace",
    )
    assert "<high_priority_grader_lens_targets>" not in prompt_clean


def test_toolkit_registry_includes_grader_lens_and_compact_index_under_14k() -> None:
    bundle = (
        ("vanguard_grader_lens.py", gl.VANGUARD_GRADER_LENS_SOURCE),
        ("vanguard_invariants.py", vanguard_invariants.VANGUARD_INVARIANTS_SOURCE),
        ("vanguard_mech.py", vanguard_mech.VANGUARD_MECH_SOURCE),
        ("vanguard_elec.py", vanguard_elec.VANGUARD_ELEC_SOURCE),
        ("vanguard_civil_struct.py", vanguard_civil_struct.VANGUARD_CIVIL_STRUCT_SOURCE),
        ("eng_toolkit.py", eng_toolkit.ENG_TOOLKIT_SOURCE),
        ("eng_standards_50.py", eng_standards_50.ENG_STANDARDS_50_SOURCE),
        ("ooxml_verifier.py", ooxml_verifier.OOXML_VERIFIER_SOURCE),
        ("drawing_tiler.py", drawing_tiler.DRAWING_TILER_SOURCE),
    )
    entries = toolkit_registry.load_registry_from_bundle(bundle)
    gl_names = {e["name"] for e in entries if e["module"] == "vanguard_grader_lens"}
    assert {
        "classify_document_precedence",
        "check_4domain_trap_triggers",
        "extract_prompt_contract",
        "reconcile_cross_artifact_numbers",
        "verify_quote_in_text",
        "audit_rubric_evidence_coverage",
        "run_metamorphic_sensitivity_check",
        "audit_binding_margins",
        "audit_commercial_rounding",
    }.issubset(gl_names)
    hits = toolkit_registry.search_toolkit("metamorphic knife_edge", entries=entries)
    assert any(h["module"] == "vanguard_grader_lens" for h in hits)
    idx_md = toolkit_registry.build_compact_index_markdown(bundle)
    assert "vanguard_grader_lens.py" in idx_md
    assert len(idx_md) < 10_000


def test_agent_loop_zero_cost_emergency_final_summary_synthesis(tmp_path: Path) -> None:
    scratch = tmp_path / "_vanguard"
    out_dir = tmp_path / "output"
    scratch.mkdir()
    out_dir.mkdir()
    (scratch / "corpus_triage.json").write_text(
        json.dumps(
            {
                "governing_documents": ["specs/Addendum_02.pdf"],
                "superseded_or_distractor_files": ["archive/Spec_Rev0.pdf"],
            }
        ),
        encoding="utf-8",
    )
    (scratch / "requirements_register.json").write_text(
        json.dumps(
            {
                "requirements": [
                    {
                        "id": "REQ-01",
                        "description": "Cumulative VD <= 5%",
                        "computed_value": 4.1,
                        "limit_value": 5.0,
                        "margin": 0.9,
                        "passed": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    sub_zip = out_dir / "submission.zip"
    with zipfile.ZipFile(sub_zip, "w") as zf:
        zf.writestr(
            "basis_of_design.md",
            "# Basis of Design\n\n## Final Recommendation\n"
            "Selected 350 kcmil Cu feeders per NEC 310.15; verified max cumulative VD = 4.1% (margin 0.9%) and total cost $142,600.",
        )

    logs: list[str] = []

    async def _fake_log(msg: str) -> None:
        logs.append(msg)

    async def _fake_exec(cmd: str, timeout_sec: float = 60.0) -> dict[str, object]:
        # Execute the real python3 -c synthesis payload locally with sys.executable
        import shlex
        import subprocess

        parts = shlex.split(cmd)
        proc = subprocess.run(
            [sys.executable, *parts[1:]],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return {"exit_code": proc.returncode, "output": (proc.stdout or "") + (proc.stderr or "")}

    fake_session = SimpleNamespace(
        workdir=str(tmp_path),
        instruction="Design LV cable sizing.",
        time_limit_sec=600.0,
        mcp_servers=[],
        estimated_cost_usd=1.25,
        draft_final_message="",
        verified_final_message="",
        effective_final_message="",
        time_left=lambda: 300.0,
        _max_exec_timeout=lambda: 120,
        log=_fake_log,
        exec=_fake_exec,
    )
    agent = VanguardAgent(
        fake_session,  # type: ignore[arg-type]
        model_client=SimpleNamespace(session=None, profile=SimpleNamespace(family="gemini", default_effort="high")),  # type: ignore[arg-type]
        scratch_root=str(scratch),
        verify_max_rounds=0,
        enable_baseline_snapshot=False,
    )
    agent.verified_deliverable_paths = [str(sub_zip)]
    audit_rep = AuditReport(ok=True, files=[{"path": str(sub_zip), "size_bytes": sub_zip.stat().st_size}])

    final_txt = asyncio.run(agent._finalize_post_wrapup([], "Task completed.", tools=[]))
    # Also test direct synthesis with populated audit_rep
    direct = asyncio.run(agent._synthesize_zero_cost_final_summary(audit_rep))
    assert "Authoritative PE Engineering Disposition" in final_txt
    assert "Addendum_02.pdf" in final_txt
    assert "[SUPERSEDED - EXCLUDED]" in final_txt
    assert "1/1 passed" in final_txt
    assert "350 kcmil Cu feeders" in final_txt
    assert "ZERO-COST FINAL SUMMARY SYNTHESIS" in "\n".join(logs)
    assert "350 kcmil Cu feeders" in direct
