"""Regression tests for PLE-Vanguard v2.5 (Dual-Loop Round 1 fixes F-33 through F-38)."""

from __future__ import annotations

import io
import os
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from vanguard import agent_loop, challenger, prompts, vanguard_grader_lens as gl
from vanguard.container_audit import AuditReport


def _dummy_mc() -> Any:
    return SimpleNamespace(
        session=None,
        profile=SimpleNamespace(
            family="gemini",
            default_effort="high",
            supports_vision=True,
        ),
    )


def _make_minimal_docx_bytes(paragraphs: list[str]) -> bytes:
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{w_ns}"><w:body>{body}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def _make_minimal_xlsx_bytes(sheet_names: list[str]) -> bytes:
    sheets_xml = "".join(
        f'<sheet name="{sn}" sheetId="{i}" r:id="rId{i}"/>'
        for i, sn in enumerate(sheet_names, 1)
    )
    wb = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{sheets_xml}</sheets></workbook>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", wb)
    return buf.getvalue()


def test_f37_csi_single_section_ignores_body_cross_references_and_catches_edit_brackets() -> None:
    """F-37: Single-section CSI spec with internal Section XX XX XX cross-references must NOT
    false-fire [CSI_SPEC_MISSING_PART], while unresolved UFGS edit brackets must fire cleanly."""
    clean_csi_text = "\n".join(
        [
            "SECTION 26 20 00",
            "INTERIOR DISTRIBUTION SYSTEM",
            "PART 1   GENERAL",
            "1.01 REFERENCES",
            "Section 25 05 11 CYBERSECURITY FOR FACILITY-RELATED CONTROL SYSTEMS applies to this section.",
            "Submit O&M data in accordance with Section 01 78 23 OPERATION AND MAINTENANCE DATA.",
            "Coordinate studies with Section 26 05 73 POWER SYSTEM STUDIES.",
            "PART 2   PRODUCTS",
            "2.01 CONDUCTORS AND CONDUITS",
            "Provide firestopping around penetrations in accordance with Section 07 84 00 FIRESTOPPING.",
            "Provide UL 891 copper-bus switchboards rated 480Y/277V, 65 kAIC.",
            "PART 3   EXECUTION",
            "3.01 FIELD QUALITY CONTROL",
            "Perform insulation resistance and NETA acceptance testing per Section 26 08 00.",
            "-- End of Section --",
        ]
    )
    res_clean = gl.audit_disposition_and_procedure_completeness(
        text=clean_csi_text,
        filename="specs/26 20 00 INTERIOR DISTRIBUTION SYSTEM.docx",
    )
    assert res_clean["passed"] is True, f"Unexpected FP warnings: {res_clean['warnings']}"

    # Multi-section document without 6-digit filename must also ignore inline prose cross-references
    res_multi_clean = gl.audit_disposition_and_procedure_completeness(
        text=clean_csi_text,
        filename="electrical_spec_manual.md",
    )
    assert res_multi_clean["passed"] is True, f"Unexpected multi-doc FP: {res_multi_clean['warnings']}"

    # Unresolved UFGS editing brackets & specifier tags MUST fire [SPEC_UNRESOLVED_EDIT_BRACKET]
    dirty_csi_text = (
        clean_csi_text
        + "\nProvide seismic work[ conforming to Section 13 48 73 SEISMIC CONTROL.\n"
        + "[Provide void-free fire-rated plywood, 3/4 inch thick, 4 by 8 feet.\n"
        + "[NOTE: Specifier to select copper or aluminum bus.]\n"
    )
    res_dirty = gl.audit_disposition_and_procedure_completeness(
        text=dirty_csi_text,
        filename="specs/26 20 00 INTERIOR DISTRIBUTION SYSTEM.docx",
    )
    assert any("[SPEC_UNRESOLVED_EDIT_BRACKET]" in w for w in res_dirty["warnings"])
    assert not any("[CSI_SPEC_MISSING_PART]" in w for w in res_dirty["warnings"])

    # Real missing PART 2 in a single-section CSI file MUST still be caught
    missing_part2 = "\n".join(
        [
            "SECTION 26 24 13",
            "SWITCHBOARDS",
            "PART 1 - GENERAL",
            "1.01 SCOPE: Furnish 480V main distribution switchboards per NFPA 70 and UL 891 with 65 kAIC bracing.",
            "1.02 SUBMITTALS: Submit shop drawings, coordination study references, and factory test certificates.",
            "PART 3 - EXECUTION",
            "3.01 INSTALLATION: Anchor switchboard per seismic anchorage drawings and perform NETA ATS checks.",
        ]
    )
    res_miss = gl.audit_disposition_and_procedure_completeness(
        text=missing_part2,
        filename="26 24 13 SWITCHBOARDS.docx",
    )
    assert any("[CSI_SPEC_MISSING_PART]" in w and "PART 2" in w for w in res_miss["warnings"])


def test_f38_drchecks_stub_boilerplate_and_blank_sheet_refs_zero_fp() -> None:
    """F-38: Catch pre-sweep stubs, mass copy-paste boilerplate, and blank PRIMARY_SHEET cols while passing real registers."""
    headers = [
        "PACKAGE",
        "COMMENT_ID",
        "RESPONSE",
        "RESOLUTION",
        "PRIMARY_SHEET",
        "SHEETS_CHANGED",
    ]
    stub_rows = [
        [
            "BP-2",
            f"EOR-2-{i:03d}",
            "CONCUR",
            f"Concur: incorporate EOR-2-{i:03d} per governing design criteria and update affected views (v2 pre-sweep).",
            "",
            "",
        ]
        for i in range(1, 11)
    ]
    res_stub = gl.audit_disposition_and_procedure_completeness(
        tables=[{"name": "disposition_register.csv", "headers": headers, "rows": stub_rows}]
    )
    assert any("[DISPOSITION_STUB_OR_MISSING_REFS]" in w for w in res_stub["warnings"])
    msg = " ".join(res_stub["warnings"])
    assert "placeholder/pre-sweep" in msg
    assert "blank sheet-reference" in msg

    # Substantive PE disposition matrix must pass with 0 warnings
    clean_rows = [
        [
            "BP-2",
            f"EOR-2-{i:03d}",
            "CONCUR",
            f"Concur: revised weld leg size to {6 + i} mm on Sheet S-{100 + i} Detail {i}/S-501 per AISC 360-22 J2.",
            f"S-{100 + i}",
            f"S-{100 + i};S-501",
        ]
        for i in range(1, 11)
    ]
    res_clean = gl.audit_disposition_and_procedure_completeness(
        tables=[{"name": "disposition_register.csv", "headers": headers, "rows": clean_rows}]
    )
    assert res_clean["passed"] is True, f"Unexpected FP on clean DrChecks: {res_clean['warnings']}"


def test_f35_pre_turn1_blueprint_auto_injection_and_challenger_tags() -> None:
    """F-35: Pre-Turn-1 blueprint auto-generates cleanly for prompts and challenger routes new v2.5 tags."""
    class _DummySession:
        instruction = "Revise Division 26 electrical specifications and close all EOR review comments in disposition_register.csv."
        workdir = "/filesystem/project"
        time_limit_sec = 3600.0
        mcp_servers: dict[str, Any] = {}
        estimated_cost_usd = 0.0
        draft_final_message = ""
        verified_final_message = ""
        effective_final_message = ""

        async def log(self, _m: str) -> None:
            pass

    ag = agent_loop.VanguardAgent(_DummySession(), model_client=_dummy_mc())
    ag.baseline_snapshot = [
        "/filesystem/project/specs/26 20 00.docx|4096",
        "/filesystem/project/disposition_register.csv|2048",
    ]
    bp_txt = ag._build_pre_turn1_grader_blueprint()
    assert "predicted_archetypes:" in bp_txt
    assert "elec_takeoff_div26_spec" in bp_txt
    assert "active_benchmark_traps:" in bp_txt

    msg1 = prompts.build_initial_user_message(
        instruction=_DummySession.instruction,
        workdir="/filesystem/project",
        time_limit_sec=3600.0,
        grader_blueprint=bp_txt,
    )
    assert "<grader_lens_blueprint>" in msg1
    assert "</grader_lens_blueprint>" in msg1

    rep = AuditReport(
        ok=True,
        warnings=[
            "[DISPOSITION_STUB_OR_MISSING_REFS] table stubbed",
            "[SPEC_UNRESOLVED_EDIT_BRACKET] unresolved bracket",
        ],
    )
    targets = challenger.extract_grader_lens_priority_targets(rep)
    assert len(targets) == 2


@pytest.mark.asyncio
async def test_f33_f34_inline_audit_feedback_and_emergency_exploratory_script_block(tmp_path: Path) -> None:
    """F-33 & F-34: Format inline audit findings on gate unlock/emergency and block exploratory scripts late in emergency wrap-up."""
    rep = AuditReport(
        ok=False,
        critical_errors=["Placeholder v1 draft stub inside .zip::continuation_sheet.md"],
        warnings=["[DISPOSITION_STUB_OR_MISSING_REFS] blank PRIMARY_SHEET"],
    )
    fb = agent_loop.VanguardAgent._format_inline_audit_feedback(rep)
    assert "CRITICAL ERRORS (1" in fb
    assert "Placeholder v1 draft stub" in fb
    assert "[DISPOSITION_STUB_OR_MISSING_REFS]" in fb

    class _DummySession:
        instruction = "Test"
        workdir = str(tmp_path)
        time_limit_sec = 3600.0
        mcp_servers: dict[str, Any] = {}
        estimated_cost_usd = 0.0
        draft_final_message = ""
        verified_final_message = ""
        effective_final_message = ""

        def time_left(self) -> float:
            return 3000.0

        def _max_exec_timeout(self) -> int:
            return 120

        async def log(self, _m: str) -> None:
            pass

        async def write_file(self, path: str, content: str, append: bool = False) -> dict[str, Any]:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return {"ok": True, "size": len(content)}

    ag = agent_loop.VanguardAgent(_DummySession(), model_client=_dummy_mc())
    ag.scratch_root = str(tmp_path / "_vanguard")
    ag._in_emergency_packaging = True
    ag._emergency_turns_remaining = 2
    ag._last_quick_audit_report = rep

    # Exploratory script MUST be blocked during late emergency wrap-up
    msg_blk, _ = await ag._execute_single_call(
        {
            "id": "c1",
            "name": "write_file",
            "parsed_arguments": {
                "path": f"{ag.scratch_root}/parse_callouts_and_rates.py",
                "content": "print('explore')",
            },
        }
    )
    assert "EMERGENCY PACKAGING WINDOW BLOCKED EXPLORATORY SCRIPT" in str(msg_blk["content"])

    # Generator script MUST remain allowed during emergency wrap-up
    msg_ok, _ = await ag._execute_single_call(
        {
            "id": "c2",
            "name": "write_file",
            "parsed_arguments": {
                "path": f"{ag.scratch_root}/generate_deliverables.py",
                "content": "print('generate')",
            },
        }
    )
    assert "BLOCKED" not in str(msg_ok["content"])


@pytest.mark.asyncio
async def test_f36_zero_cost_summary_synthesizes_from_docx_and_xlsx_only_zip(tmp_path: Path) -> None:
    """F-36: Zero-cost final summary synthesizer extracts PE summary even when zip contains only DOCX/XLSX (no .md/.txt)."""
    zip_path = tmp_path / "submission.zip"
    docx_bytes = _make_minimal_docx_bytes(
        [
            "SECTION 26 20 00 INTERIOR DISTRIBUTION SYSTEM",
            "PART 1 GENERAL",
            "1.01 SUMMARY: Furnish 480Y/277V copper-bus panelboards, 65 kAIC SCCR, and THHN/THWN-2 copper feeders per NFPA 70.",
            "PART 2 PRODUCTS",
            "2.01 PANELBOARDS: Copper bus, bolt-on thermal-magnetic circuit breakers, UL 67 listed.",
            "PART 3 EXECUTION",
            "3.01 TESTING: Conduct NETA ATS insulation resistance and thermographic inspection.",
        ]
    )
    xlsx_bytes = _make_minimal_xlsx_bytes(["Design_Basis", "Feeder_Schedule", "Fault_Current"])
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("specs/26 20 00 INTERIOR DISTRIBUTION SYSTEM.docx", docx_bytes)
        zf.writestr("design_basis.xlsx", xlsx_bytes)

    class _ExecSession:
        instruction = "Prepare Div 26 specs"
        workdir = str(tmp_path)
        time_limit_sec = 3600.0
        mcp_servers: dict[str, Any] = {}
        estimated_cost_usd = 0.0
        draft_final_message = ""
        verified_final_message = ""
        effective_final_message = ""

        def time_left(self) -> float:
            return 3000.0

        def _max_exec_timeout(self) -> int:
            return 120

        async def log(self, _m: str) -> None:
            pass

        async def exec(self, command: str, timeout_sec: int = 60) -> dict[str, Any]:
            import subprocess
            import shlex

            # On Windows execute python3 snippet with current sys.executable
            if command.startswith("python3 -c "):
                code = shlex.split(command)[2]
                r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
                return {"exit_code": r.returncode, "output": r.stdout + r.stderr}
            return {"exit_code": 1, "output": "unsupported"}

    ag = agent_loop.VanguardAgent(_ExecSession(), model_client=_dummy_mc())
    ag.scratch_root = str(tmp_path / "_vanguard")
    rep = AuditReport(ok=True, files=[{"path": str(zip_path), "size_bytes": zip_path.stat().st_size}])
    synth = await ag._synthesize_zero_cost_final_summary(rep)
    assert "Authoritative PE Engineering Disposition" in synth
    assert "26 20 00 INTERIOR DISTRIBUTION SYSTEM.docx" in synth
    assert "design_basis.xlsx" in synth
    assert "Feeder_Schedule" in synth


def test_r2_outer_loop_geotech_and_roof_deck_formulas() -> None:
    """Round 2 outer-loop DeepSearch additions: foundation downdrag/buoyancy/distortion & roof-deck ponding/uplift."""
    from vanguard import vanguard_civil_struct as vcs

    geo = vcs.foundation_downdrag_uplift_and_distortion(
        dead_load_total=500_000.0,
        submerged_volume=4_000.0,
        gamma_water=62.4,
        pile_axial_demand=180.0,
        downdrag_force=40.0,
        positive_shaft_resistance=140.0,
        tip_resistance=150.0,
        resistance_factor=0.65,
        delta_settlement=0.5,
        span_length=240.0,
        max_angular_distortion=1.0 / 300.0,
    )
    assert geo["uplift_passed"] is True
    assert geo["pile_total_demand_with_downdrag"] == pytest.approx(220.0)
    assert geo["pile_passed"] is False  # 220 > 0.65 * 290 = 188.5 -> caught downdrag failure!
    assert geo["angular_distortion_passed"] is True

    deck = vcs.roof_deck_ponding_and_uplift_check(
        primary_span_ft=30.0,
        secondary_span_ft=25.0,
        secondary_spacing_ft=6.0,
        i_primary_in4=800.0,
        i_secondary_in4=120.0,
        m_demand=18.0,
        m_capacity=25.0,
        p_reaction=1.2,
        p_web_crippling_cap=2.0,
        uplift_demand_psf=45.0,
        fastener_pullout_lb=240.0,
        fastener_pullover_lb=210.0,
        fastener_trib_area_ft2=4.0,
        delivered_thickness_in=0.0345,
        design_thickness_in=0.0358,
    )
    assert deck["ponding_passed"] is True
    assert deck["combined_bw_passed"] is True
    assert deck["uplift_passed"] is True
    assert deck["sdi_95pct_thickness_passed"] is True

