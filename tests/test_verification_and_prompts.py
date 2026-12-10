"""Comprehensive unit tests for PLE-Vanguard prompts, container_audit, and challenger."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
import subprocess
import sys
import types
from typing import Any
import zipfile

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from vanguard.challenger import (  # noqa: E402
    CHALLENGER_VERIFICATION_TOOLS,
    ChallengerVerdict,
    VeriHarnessChallenger,
    parse_challenger_verdict,
)
from vanguard.container_audit import (  # noqa: E402
    CONTAINER_AUDIT_SCRIPT,
    AuditReport,
    audit_directory_local,
    run_container_audit,
)
from vanguard.prompts import (  # noqa: E402
    CHALLENGER_SYSTEM_PROMPT,
    STATIC_SYSTEM_PROMPT,
    THINKING_EXHAUSTED_NUDGE,
    WRAP_UP_PROMPT,
    build_challenger_feedback_message,
    build_initial_user_message,
    get_static_system_prompt,
)

# Mirrors upstream `kit/check.py` secret scanner regex without containing any secret-like literals.
SECRET_SCANNER_RE = re.compile(
    r"(?:sk-(?:ant-|proj-)?|AIza|gh[pousr]_|hf_|xox[baprs]-)[A-Za-z0-9_-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)


def _write_minimal_xlsx(
    xlsx_path: Path,
    cells: list[tuple[str, str, str | None, str | None]],
) -> None:
    """Create a genuine OOXML .xlsx workbook using pure Python stdlib.

    ``cells`` entries are ``(coord, cell_type, formula_or_none, value_or_none)``.
    """
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="CalcSheet" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )

    cell_xml_parts: list[str] = []
    for idx, (coord, c_type, formula, val) in enumerate(cells, start=1):
        t_attr = f' t="{c_type}"' if c_type else ""
        inner = ""
        if formula is not None:
            inner += f"<f>{formula}</f>"
        if val is not None:
            inner += f"<v>{val}</v>"
        cell_xml_parts.append(f'<row r="{idx}"><c r="{coord}"{t_attr}>{inner}</c></row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(cell_xml_parts)}</sheetData>"
        "</worksheet>"
    )

    with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


# ==============================================================================
# 1. Prompts Tests
# ==============================================================================


def test_static_system_prompt_invariance_and_safety() -> None:
    first = get_static_system_prompt()
    second = get_static_system_prompt()
    assert first is STATIC_SYSTEM_PROMPT
    assert first.encode("utf-8") == second.encode("utf-8")
    assert len(STATIC_SYSTEM_PROMPT) > 2000

    # Verify all 4 workflow stages and core physics/optimization guardrails are present
    assert "STAGE 1" in STATIC_SYSTEM_PROMPT
    assert "/tmp/_vanguard/corpus_triage.json" in STATIC_SYSTEM_PROMPT
    assert "superseded" in STATIC_SYSTEM_PROMPT.lower()
    assert "distractor" in STATIC_SYSTEM_PROMPT.lower()

    assert "STAGE 2" in STATIC_SYSTEM_PROMPT
    assert "/tmp/_vanguard/requirements_register.json" in STATIC_SYSTEM_PROMPT
    assert '"passed": false' in STATIC_SYSTEM_PROMPT
    assert "/filesystem/filesystem/" in STATIC_SYSTEM_PROMPT

    assert "STAGE 3" in STATIC_SYSTEM_PROMPT
    assert "Phase 3A" in STATIC_SYSTEM_PROMPT
    assert "Phase 3B" in STATIC_SYSTEM_PROMPT
    assert "1728" in STATIC_SYSTEM_PROMPT
    assert "144" in STATIC_SYSTEM_PROMPT
    assert "Neher-McGrath" in STATIC_SYSTEM_PROMPT
    assert "Terzaghi-Peck" in STATIC_SYSTEM_PROMPT
    assert "scipy.optimize" in STATIC_SYSTEM_PROMPT
    assert "UPV*" in STATIC_SYSTEM_PROMPT

    assert "STAGE 4" in STATIC_SYSTEM_PROMPT
    assert "95 MiB" in STATIC_SYSTEM_PROMPT
    assert "256 MiB" in STATIC_SYSTEM_PROMPT
    assert ".odt" in STATIC_SYSTEM_PROMPT
    assert "/app/tools/.apps_data/" in STATIC_SYSTEM_PROMPT

    # Zero secret-scanner hits across all prompt constants and owned source files
    for blob in (
        STATIC_SYSTEM_PROMPT,
        THINKING_EXHAUSTED_NUDGE,
        WRAP_UP_PROMPT,
        CHALLENGER_SYSTEM_PROMPT,
    ):
        assert SECRET_SCANNER_RE.search(blob) is None
        assert "\r\n" not in blob

    for src_file in (
        REPO_ROOT / "src" / "vanguard" / "prompts.py",
        REPO_ROOT / "src" / "vanguard" / "container_audit.py",
        REPO_ROOT / "src" / "vanguard" / "challenger.py",
        Path(__file__),
    ):
        raw_bytes = src_file.read_bytes()
        assert b"\r\n" not in raw_bytes, f"CRLF found in {src_file}"
        assert SECRET_SCANNER_RE.search(raw_bytes.decode("utf-8")) is None


def test_build_initial_user_message_preserves_static_prompt() -> None:
    before = STATIC_SYSTEM_PROMPT
    msg_with_mcp = build_initial_user_message(
        instruction="Design the low-voltage feeder schedule and close the review ticket.",
        workdir="/filesystem/project_alpha",
        time_limit_sec=7200.0,
        mcp_directory_summary="email (6 tools), tracker (11 tools)",
    )
    assert STATIC_SYSTEM_PROMPT == before
    assert "/filesystem/project_alpha" in msg_with_mcp
    assert "7200 seconds" in msg_with_mcp
    assert "<mcp_world_directory>" in msg_with_mcp
    assert "email (6 tools), tracker (11 tools)" in msg_with_mcp
    assert "Design the low-voltage feeder schedule" in msg_with_mcp

    msg_no_mcp = build_initial_user_message(
        instruction="Verify spillway freeboard.",
        workdir="/workspace",
        time_limit_sec=None,
        mcp_directory_summary="",
    )
    assert "<mcp_world_directory>" not in msg_no_mcp
    assert "unspecified" in msg_no_mcp
    assert "Verify spillway freeboard." in msg_no_mcp

    feedback = build_challenger_feedback_message(
        ["CalcSheet!B4 has #REF!", "Missing mirror file in /filesystem/filesystem/"],
        summary="2 defects found",
    )
    assert "FIX_REQUIRED" in feedback
    assert "CalcSheet!B4" in feedback


# ==============================================================================
# 2. Container & Local Audit Tests
# ==============================================================================


def test_audit_clean_directory_passes(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "summary.md").write_text("# Engineering Report\nAll checks pass.\n", encoding="utf-8")
    _write_minimal_xlsx(
        out_dir / "schedule.xlsx",
        [("A1", "", None, "10"), ("A2", "", "A1*2", "20")],
    )
    with zipfile.ZipFile(out_dir / "package.zip", "w") as zf:
        zf.writestr("readme.txt", "verified contents\n")

    vanguard_dir = tmp_path / "_vanguard"
    vanguard_dir.mkdir()
    (vanguard_dir / "requirements_register.json").write_text(
        '{"requirements": [{"id": "R1", "description": "Voltage drop <= 5%", "passed": true}]}',
        encoding="utf-8",
    )

    report = audit_directory_local([str(out_dir)], render_dir=str(vanguard_dir))
    assert report.ok is True
    assert report.critical_errors == []
    assert report.xlsx_issues == []
    assert report.dual_path_alerts == []
    assert report.requirements_summary["passed"] == 1
    assert report.requirements_summary["failed"] == 0


def test_audit_detects_over_95_mib_cap_and_zero_byte_file(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    oversized = out_dir / "huge_artifact.bin"
    with open(oversized, "wb") as f:
        f.seek(96 * 1024 * 1024)
        f.write(b"\x01")

    empty_doc = out_dir / "empty_memo.md"
    empty_doc.write_bytes(b"")

    report = audit_directory_local([str(out_dir)], render_visuals=False)
    assert report.ok is False
    assert any("95 MiB" in err and "huge_artifact.bin" in err for err in report.critical_errors)
    assert any("0 B" in err and "empty_memo.md" in err for err in report.critical_errors)


def test_audit_rejects_symlinks_in_deliverables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    real_file = tmp_path / "external_source.txt"
    real_file.write_text("source content", encoding="utf-8")
    link_path = out_dir / "linked_deliverable.txt"

    symlink_created = False
    try:
        os.symlink(real_file, link_path)
        symlink_created = True
    except OSError:
        # Fallback for Windows accounts without SeCreateSymbolicLinkPrivilege
        link_path.write_text("simulated symlink", encoding="utf-8")
        orig_islink = os.path.islink
        monkeypatch.setattr(
            os.path,
            "islink",
            lambda p: os.path.abspath(str(p)) == os.path.abspath(str(link_path)) or orig_islink(p),
        )

    report = audit_directory_local([str(out_dir)], render_visuals=False)
    assert report.ok is False
    assert any("Symlink" in err and "linked_deliverable.txt" in err for err in report.critical_errors)
    if symlink_created:
        assert link_path.is_symlink()


def test_audit_detects_case_insensitive_path_collisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "Report.md").write_text("upper", encoding="utf-8")
    (out_dir / "report.md").write_text("lower", encoding="utf-8")

    # On case-insensitive Windows NTFS, Report.md and report.md alias to 1 entry in os.walk;
    # simulate POSIX directory listing on out_dir while delegating other paths normally.
    if len(os.listdir(out_dir)) == 1:
        orig_walk = os.walk
        monkeypatch.setattr(
            os,
            "walk",
            lambda top, *a, **kw: [
                (str(out_dir), [], ["Report.md", "report.md"])
            ]
            if os.path.abspath(str(top)) == os.path.abspath(str(out_dir))
            else orig_walk(top, *a, **kw),
        )
        orig_stat = os.stat
        real_entry = out_dir / os.listdir(out_dir)[0]
        monkeypatch.setattr(
            os,
            "stat",
            lambda p, *a, **kw: orig_stat(real_entry)
            if str(p).lower().endswith("report.md")
            else orig_stat(p, *a, **kw),
        )

    report = audit_directory_local([str(out_dir)], render_visuals=False)
    assert report.ok is False
    assert any("Case-insensitive" in err and "Report.md" in err for err in report.critical_errors)


def test_audit_warns_on_odt_and_detects_corrupt_zip(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "memo.odt").write_bytes(b"PK\x03\x04dummy-libreoffice-writer-content")
    (out_dir / "submission.zip").write_bytes(b"NOT_A_VALID_ZIP_HEADER_CORRUPT_DATA")

    report = audit_directory_local([str(out_dir)], render_visuals=False)
    assert report.ok is False
    assert any(".odt" in w for w in report.warnings)
    assert any("Corrupt or invalid .zip" in err and "submission.zip" in err for err in report.critical_errors)


def test_audit_detects_dual_path_filesystem_desync(tmp_path: Path) -> None:
    single_out = tmp_path / "filesystem" / "sample_eng_proj" / "output"
    double_out = tmp_path / "filesystem" / "filesystem" / "sample_eng_proj" / "output"
    single_out.mkdir(parents=True)
    double_out.mkdir(parents=True)

    with zipfile.ZipFile(single_out / "submission.zip", "w") as zf:
        zf.writestr("calc_summary.json", '{"ok": true}')

    report = audit_directory_local([str(single_out)], render_visuals=False)
    assert report.ok is False
    assert len(report.dual_path_alerts) == 1
    assert "/filesystem/filesystem/sample_eng_proj/output/submission.zip" in report.dual_path_alerts[0]
    assert "cp -f" in report.dual_path_alerts[0]

    # Once synced cleanly, dual-path alert disappears and report passes!
    (double_out / "submission.zip").write_bytes((single_out / "submission.zip").read_bytes())
    synced_report = audit_directory_local([str(single_out), str(double_out)], render_visuals=False)
    assert synced_report.dual_path_alerts == []
    assert synced_report.ok is True

    # Also detect (<workdir>, <workdir>/filesystem) layout (e.g., /app/files/output vs /app/files/filesystem/output)
    w_root = tmp_path / "app" / "files"
    w_out = w_root / "output"
    w_fs_out = w_root / "filesystem" / "output"
    w_out.mkdir(parents=True)
    w_fs_out.mkdir(parents=True)
    (w_fs_out / ".keep").write_bytes(b"")
    with zipfile.ZipFile(w_out / "submission.zip", "w") as zf:
        zf.writestr("calc_summary.json", '{"ok": true}')
    w_report = audit_directory_local([str(w_out)], render_visuals=False)
    assert w_report.ok is False
    assert len(w_report.dual_path_alerts) == 1
    assert "/app/files/filesystem/output/submission.zip" in w_report.dual_path_alerts[0]
    (w_fs_out / "submission.zip").write_bytes((w_out / "submission.zip").read_bytes())
    w_synced = audit_directory_local([str(w_out), str(w_fs_out)], render_visuals=False)
    assert w_synced.dual_path_alerts == []
    assert w_synced.ok is True


def test_audit_detects_template_json_xlsx_csv_schema_drift_and_nested_zip_wrapper(
    tmp_path: Path,
) -> None:
    proj = tmp_path / "proj_seismic"
    tpl_dir = proj / "templates"
    out_dir = proj / "output"
    tpl_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)

    (tpl_dir / "design_record.json").write_text(
        '{"system_id": "", "base_shear_x_kips": 0.0, "base_shear_y_kips": 0.0}',
        encoding="utf-8",
    )
    (tpl_dir / "disposition_register.schema.json").write_text(
        '{"type": "array", "items": {"type": "object", "required": ["comment_id", "package", "resolution"]}}',
        encoding="utf-8",
    )

    # 1. Nested 'submission/' wrapper + missing JSON keys + Pandas 'Unnamed: 0' + missing CSV schema column
    bad_zip = out_dir / "submission.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("submission/design_record.json", '{"project": "custom_only"}')
        zf.writestr("submission/disposition_register.csv", "Unnamed: 0,comment_id,package\n0,C1,BP-2\n")

    bad_rep = audit_directory_local([str(out_dir)], render_visuals=False)
    assert bad_rep.ok is False
    joined_errs = "\n".join(bad_rep.critical_errors)
    assert "Nested wrapper folder 'submission/'" in joined_errs
    assert "Template JSON key mismatch" in joined_errs
    assert "base_shear_x_kips" in joined_errs
    assert "Unnamed: 0" in joined_errs
    assert "CSV header mismatch" in joined_errs
    assert "resolution" in joined_errs

    # 2. Clean root-level archive matching template keys & CSV schema passes cleanly
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr(
            "design_record.json",
            '{"system_id": "SW-1", "base_shear_x_kips": 1111.8, "base_shear_y_kips": 1313.4}',
        )
        zf.writestr(
            "disposition_register.csv",
            "comment_id,package,resolution\nC1,BP-2,Concur and revised\n",
        )
    good_rep = audit_directory_local([str(out_dir)], render_visuals=False)
    assert good_rep.ok is True
    assert good_rep.critical_errors == []


def test_audit_detects_xlsx_ref_errors_and_uncached_formulas_stdlib_and_openpyxl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()

    bad_xlsx = out_dir / "schedule_broken.xlsx"
    _write_minimal_xlsx(
        bad_xlsx,
        [
            ("B2", "e", "A2+#REF!", "#REF!"),
            ("C3", "", "SUM(A1:A10)", None),  # Uncached formula -> None
        ],
    )

    # 1) Pure-stdlib OOXML fallback path
    report_stdlib = audit_directory_local([str(out_dir)], render_visuals=False)
    assert report_stdlib.ok is False
    assert any("#REF!" in issue for issue in report_stdlib.xlsx_issues)
    assert any("uncached formula" in issue for issue in report_stdlib.xlsx_issues)

    # 2) Mocked `openpyxl` path verifying data_only=False & data_only=True scanning
    class FakeCell:
        def __init__(self, coordinate: str, value: Any, data_type: str = "n") -> None:
            self.coordinate = coordinate
            self.value = value
            self.data_type = data_type

    class FakeSheet:
        def __init__(self, cells: dict[str, FakeCell]) -> None:
            self._cells = cells

        def iter_rows(self) -> list[list[FakeCell]]:
            return [list(self._cells.values())]

        def __getitem__(self, coord: str) -> FakeCell:
            return self._cells[coord]

    class FakeWorkbook:
        def __init__(self, data_only: bool) -> None:
            if not data_only:
                self._sh = FakeSheet(
                    {
                        "D5": FakeCell("D5", "=1/0", "f"),
                        "E6": FakeCell("E6", "=SUM(A1:A5)", "f"),
                    }
                )
            else:
                self._sh = FakeSheet(
                    {
                        "D5": FakeCell("D5", "#DIV/0!", "e"),
                        "E6": FakeCell("E6", None, "n"),
                    }
                )
            self.sheetnames = ["LoadTable"]

        def __getitem__(self, name: str) -> FakeSheet:
            return self._sh

        def close(self) -> None:
            pass

    fake_openpyxl = types.ModuleType("openpyxl")
    fake_openpyxl.load_workbook = lambda path, data_only=False: FakeWorkbook(data_only=data_only)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openpyxl", fake_openpyxl)

    report_openpyxl = audit_directory_local([str(out_dir)], render_visuals=False)
    assert report_openpyxl.ok is False
    assert any("#DIV/0!" in issue for issue in report_openpyxl.xlsx_issues)
    assert any("E6" in issue and "uncached formula" in issue for issue in report_openpyxl.xlsx_issues)


def test_audit_requirements_register_passed_false_gate_and_run_container_audit(
    tmp_path: Path,
) -> None:
    workdir = tmp_path / "workspace"
    out_dir = workdir / "output"
    out_dir.mkdir(parents=True)
    (out_dir / "deliverable.md").write_text("# Valid Report\n", encoding="utf-8")

    scratch_dir = tmp_path / "_vanguard"
    scratch_dir.mkdir()
    reg_file = scratch_dir / "requirements_register.json"
    reg_file.write_text(
        '{"requirements": ['
        '{"id": "REQ-1", "description": "Feeder drop <= 3%", "passed": true}, '
        '{"id": "REQ-2", "description": "Close MCP case ticket", "passed": false}'
        "]}",
        encoding="utf-8",
    )

    # Local check
    local_report = audit_directory_local([str(workdir)], render_dir=str(scratch_dir))
    assert local_report.ok is False
    assert local_report.requirements_summary["failed"] == 1
    assert any("REQ-2" in err for err in local_report.critical_errors)

    # End-to-end execution of standalone `CONTAINER_AUDIT_SCRIPT` through `run_container_audit`!
    assert "_run_audit_engine" in CONTAINER_AUDIT_SCRIPT

    async def local_python_exec_fn(cmd: str, timeout_sec: float = 60.0) -> dict[str, Any]:
        # Execute the exact generated runner script using current venv Python
        runner_py = scratch_dir / "_vanguard_audit_runner.py"
        cfg_json = scratch_dir / "_vanguard_audit_cfg.json"
        # Extract the inline base64 decode snippet and run it via sys.executable
        m_parts = cmd.split("&&")
        inline_code = m_parts[1].strip()
        assert inline_code.startswith('python3 -c "')
        py_snippet = inline_code[len('python3 -c "') : -1]
        subprocess.run(
            [sys.executable, "-"],
            input=py_snippet,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=timeout_sec,
        )
        proc = subprocess.run(
            [sys.executable, str(runner_py), str(cfg_json)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_sec,
            check=False,
        )
        return {
            "exit_code": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }

    container_report = asyncio.run(
        run_container_audit(
            local_python_exec_fn,
            workdir=str(workdir),
            baseline_Snapshot=None,
            render_visuals=False,
            scratch_root=str(scratch_dir),
            requirements_register_path=str(reg_file),
        )
    )
    assert isinstance(container_report, AuditReport)
    assert container_report.ok is False
    assert container_report.requirements_summary["failed"] == 1
    assert any("REQ-2" in err for err in container_report.critical_errors)


# ==============================================================================
# 3. VeriHarnessChallenger Tests
# ==============================================================================


def test_challenger_skips_gracefully_on_low_time_budget() -> None:
    called = False

    async def should_not_be_called(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called = True
        return "VERDICT: PASS"

    challenger = VeriHarnessChallenger(
        complete_fn=should_not_be_called,
        min_time_left_sec=420.0,
    )
    verdict = asyncio.run(
        challenger.verify(
            instruction="Check structural deck calculations.",
            candidate_summary="Deck selected: 20 ga.",
            time_left_sec=180.0,
        )
    )
    assert called is False
    assert verdict == ChallengerVerdict(
        passed=False,
        skipped=True,
        issues=[],
        summary=verdict.summary,
    )
    assert "180.0s" in verdict.summary


def test_challenger_never_treats_empty_timeout_or_unparsed_as_pass() -> None:
    # 1. Empty string response
    empty_challenger = VeriHarnessChallenger(
        complete_fn=lambda messages, tools, tool_choice, enable_cache, deadline_sec: {"role": "assistant", "content": "   "}
    )
    v_empty = asyncio.run(
        empty_challenger.verify("Check calc", "Done", time_left_sec=900.0)
    )
    assert v_empty.passed is False
    assert v_empty.skipped is True

    # 2. TimeoutError during completion
    async def timeout_complete(*args: Any, **kwargs: Any) -> Any:
        raise asyncio.TimeoutError("gateway stream read timeout")

    timeout_challenger = VeriHarnessChallenger(complete_fn=timeout_complete)
    v_timeout = asyncio.run(
        timeout_challenger.verify("Check calc", "Done", time_left_sec=900.0)
    )
    assert v_timeout.passed is False
    assert v_timeout.skipped is True
    assert "timed out" in v_timeout.summary.lower()

    # 3. Unparsed prose response without VERDICT marker
    v_unparsed = parse_challenger_verdict("I looked at some files and everything seems interesting.")
    assert v_unparsed.passed is False
    assert v_unparsed.skipped is True

    # 4. Explicit VERDICT: PASS overridden to False if AuditReport still has critical errors!
    failing_audit = AuditReport(ok=False, critical_errors=["XLSX error #REF! in Sheet1!B2"])
    v_override = parse_challenger_verdict("VERDICT: PASS\nSUMMARY: Looks good.", failing_audit)
    assert v_override.passed is False
    assert v_override.skipped is False
    assert "XLSX error #REF! in Sheet1!B2" in v_override.issues


def test_challenger_fresh_context_multi_turn_recompute_to_fix_required() -> None:
    captured_calls: list[dict[str, Any]] = []
    executed_tools: list[tuple[str, dict[str, Any]]] = []

    async def fake_complete(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | None,
        enable_cache: bool,
        deadline_sec: float | None,
    ) -> dict[str, Any]:
        captured_calls.append(
            {
                "messages": list(messages),
                "tools": tools,
                "tool_choice": tool_choice,
                "enable_cache": enable_cache,
            }
        )
        if len(captured_calls) == 1:
            return {
                "role": "assistant",
                "content": "Let me recompute beam deflection with 1728 unit conversion.",
                "tool_calls": [
                    {
                        "id": "tc_1",
                        "type": "function",
                        "function": {
                            "name": "bash_readonly_check",
                            "arguments": '{"command": "python3 -c \'print(12**3)\'"}',
                        },
                    },
                    {
                        "id": "tc_bad",
                        "type": "function",
                        "function": {
                            "name": "bash_readonly_check",
                            "arguments": '{"command": "cat /app/tools/.apps_data/db.sqlite"}',
                        },
                    },
                ],
            }
        return {
            "role": "assistant",
            "content": (
                "Independent recomputation reveals missing 1728 in^3/ft^3 conversion.\n"
                "VERDICT: FIX_REQUIRED\n"
                "SUMMARY: Deflection underestimated by factor of 1728 and MCP ticket left open.\n"
                "ISSUE: beam_calc.xlsx!C12 — Missed 1728 in^3/ft^3 conversion; actual delta=1.42 in > L/240 (1.00 in).\n"
                "ISSUE: MCP tracker — Case #402 was never closed via MCP tool."
            ),
        }

    async def fake_tool_runner(name: str, args: dict[str, Any]) -> str:
        executed_tools.append((name, args))
        return "1728\n"

    challenger = VeriHarnessChallenger(
        complete_fn=fake_complete,
        tool_runner_fn=fake_tool_runner,
        min_time_left_sec=420.0,
        max_turns=4,
    )

    verdict = asyncio.run(
        challenger.verify(
            instruction="Verify W-shape deflection <= L/240 and close tracker case.",
            candidate_summary="Deflection is 0.00082 in, compliant.",
            audit_report=AuditReport(ok=True),
            time_left_sec=1200.0,
        )
    )

    # Fresh-context isolation & cache-pollution prevention
    assert len(captured_calls) == 2
    assert all(c["enable_cache"] is False for c in captured_calls)
    assert captured_calls[0]["messages"][0]["role"] == "system"
    assert captured_calls[0]["messages"][0]["content"] == CHALLENGER_SYSTEM_PROMPT
    assert len(captured_calls[0]["messages"]) == 2
    assert [t["function"]["name"] for t in captured_calls[0]["tools"]] == [
        "bash_readonly_check",
        "mcp_call",
        "mcp_search",
        "read_file",
    ]
    assert all("strict" not in t["function"] for t in CHALLENGER_VERIFICATION_TOOLS)

    # Forbidden `/app/tools/.apps_data` bash call blocked BEFORE reaching tool_runner_fn!
    assert len(executed_tools) == 1
    assert executed_tools[0][0] == "bash_readonly_check"
    tool_msgs = [m for m in captured_calls[1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 2
    assert "strictly forbidden" in str(tool_msgs[1]["content"])

    # Structured FIX_REQUIRED parsing
    assert verdict.passed is False
    assert verdict.skipped is False
    assert len(verdict.issues) == 2
    assert "1728" in verdict.issues[0]
    assert "Case #402" in verdict.issues[1]


def test_challenger_explicit_verdict_pass() -> None:
    async def pass_complete(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | None,
        enable_cache: bool,
        deadline_sec: float | None,
    ) -> dict[str, Any]:
        assert enable_cache is False
        return {
            "role": "assistant",
            "content": (
                "Recomputed voltage drop (2.41% <= 3.0%) and MILP cable cost optimum.\n"
                "VERDICT: PASS\n"
                "SUMMARY: All hard constraints, MILP cost optimum, deliverables, and MCP actions verified."
            ),
        }

    challenger = VeriHarnessChallenger(complete_fn=pass_complete)
    verdict = asyncio.run(
        challenger.verify(
            instruction="Optimize feeder cables.",
            candidate_summary="Total cost $142,800, max drop 2.41%.",
            audit_report=AuditReport(ok=True),
            time_left_sec=800.0,
        )
    )
    assert verdict.passed is True
    assert verdict.skipped is False
    assert verdict.issues == []
    assert "MILP cost optimum" in verdict.summary


def test_audit_detects_headless_xlsx_row1_overwrite_and_allows_year_headers(
    tmp_path: Path,
) -> None:
    """Verifies `v0.9.0` detection of overwritten `.xlsx` Row 1 headers + loose zip sibling warning."""
    out_dir = tmp_path / "output"
    out_dir.mkdir()

    # 1. Headless table (`['Z01', 'D22-36/4-2', 17.8, 417]` in Row 1 matching Row 2) -> MUST fail!
    def _write_multi_col_xlsx(xlsx_path: Path, rows: list[list[tuple[str, str]]]) -> None:
        content_types = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/>'
            "</Relationships>"
        )
        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="DeckZones" sheetId="1" r:id="rId1"/></sheets>'
            "</workbook>"
        )
        wb_rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        )
        row_xmls: list[str] = []
        for r_idx, row in enumerate(rows, start=1):
            cells_xml = []
            for c_idx, (c_type, val) in enumerate(row, start=1):
                col_chr = chr(ord("A") + c_idx - 1)
                if c_type == "inlineStr":
                    cells_xml.append(
                        f'<c r="{col_chr}{r_idx}" t="inlineStr"><is><t>{val}</t></is></c>'
                    )
                else:
                    cells_xml.append(f'<c r="{col_chr}{r_idx}"><v>{val}</v></c>')
            row_xmls.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')
        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{''.join(row_xmls)}</sheetData>"
            "</worksheet>"
        )
        with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", root_rels)
            zf.writestr("xl/workbook.xml", workbook_xml)
            zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
            zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)

    headless_xlsx = out_dir / "lateral_schedule.xlsx"
    _write_multi_col_xlsx(
        headless_xlsx,
        [
            [("inlineStr", "Z01"), ("inlineStr", "D22-36/4-2"), ("n", "17.8"), ("n", "417")],
            [("inlineStr", "Z02"), ("inlineStr", "D22-36/4-4"), ("n", "22.9"), ("n", "527.7")],
        ],
    )
    rep_bad = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_bad.ok is False
    assert any("missing column header row" in e for e in rep_bad.critical_errors)
    headless_xlsx.unlink()

    # 2. Sequential year-header cashflow table (`['Category', 2026, 2027, 2028]`) -> MUST pass!
    year_xlsx = out_dir / "lcc_cashflow.xlsx"
    _write_multi_col_xlsx(
        year_xlsx,
        [
            [("inlineStr", "Category"), ("n", "2026"), ("n", "2027"), ("n", "2028")],
            [("inlineStr", "Energy"), ("n", "14520.5"), ("n", "14956.1"), ("n", "15404.8")],
        ],
    )
    with zipfile.ZipFile(out_dir / "submission.zip", "w") as zf:
        zf.writestr("lcc_cashflow.xlsx", year_xlsx.read_bytes())

    rep_good = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_good.ok is True
    assert any("Duplicate loose files" in w for w in rep_good.warnings)


def test_challenger_synthesis_recovery_after_tool_turn_empty_reply() -> None:
    """Verifies `v0.9.0` Challenger recovers via `tools=None` synthesis when post-tool reply is empty."""
    calls_seen: list[dict[str, Any]] = []

    async def flaky_post_tool_complete(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | None,
        enable_cache: bool,
        deadline_sec: float | None,
    ) -> dict[str, Any]:
        calls_seen.append({"tools": tools, "n_msgs": len(messages)})
        if len(calls_seen) == 1:
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "bash_readonly_check",
                            "arguments": '{"command": "echo ok"}',
                        },
                    }
                ],
            }
        if len(calls_seen) == 2:
            # Simulates thinking_exhausted / empty text right after tool call!
            return {"role": "assistant", "content": "<thought>checking...</thought>   "}
        # 3rd call MUST be forced `tools=None` synthesis and recovers clean verdict!
        assert tools is None
        return {
            "role": "assistant",
            "content": (
                "<thought>done</thought>\n"
                "VERDICT: FIX_REQUIRED\n"
                "SUMMARY: Found 7 conductor sizes > #1 AWG violating <= 5 limit.\n"
                "ISSUE: wire_schedule.csv uses 7 sizes > #1 AWG; consolidate to <= 5 via MILP."
            ),
        }

    challenger = VeriHarnessChallenger(
        complete_fn=flaky_post_tool_complete,
        tool_runner_fn=lambda _n, _a: "ok\n",
        max_turns=6,
    )
    verdict = asyncio.run(
        challenger.verify(
            instruction="Enforce <= 5 conductor sizes.",
            candidate_summary="Used 5 sizes.",
            audit_report=AuditReport(ok=True),
            time_left_sec=900.0,
        )
    )
    assert len(calls_seen) == 3
    assert verdict.passed is False
    assert verdict.skipped is False
    assert "7 sizes" in verdict.issues[0]
