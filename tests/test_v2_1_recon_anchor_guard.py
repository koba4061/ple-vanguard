# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Unit & E2E tests for PLE-Vanguard Step A.5 upgrades (2026-12-01 intel integration).

Covers:
1. A.5-1 (P0): Zero-Token Pre-Turn-1 Container Recon (`_build_baseline_snapshot_script`,
   `_capture_baseline_snapshot`, `env_snapshot_text`, 240-file cap, package/CLI probe,
   dual-path mirror alert, `<environment_snapshot>` injection, static system prompt invariance).
2. A.5-2 (P0): Project Working-Dir Anchor (`extract_project_anchor_candidates`,
   `WorkspaceTools.set_anchor_dir`, anchored relative `read_file`/`write_file`/`edit_file`
   and `bash` `cd <anchor>` wrapping, plus E2E Turn-1 auto-anchoring).
3. A.5-3 (P1): IFC4 EXPRESS Rule Validation (`ifcopenshell.validate(..., express_rules=True)`
   errors, warnings, clean pass, legacy-signature `TypeError` fallback, and unconditional
   corrupt `.pdf` `%PDF-` header check even when `render_visuals=False`).
4. A.5-4 (P1): Fair-Play Evaluation Guard (`check_fair_play_access`, `is_forbidden_eval_path`,
   `is_forbidden_eval_command` across `WorkspaceTools` & Challenger) + Rolling 2-Image Eviction
   (`evict_old_images`, zero-mutation KV cache invariance at `<= 2` images, fixed `1,600 tok/img`
   estimation, and `120,000` token compaction threshold).
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import types
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from vanguard.agent_loop import (  # noqa: E402
    MAX_ENV_SNAPSHOT_FILES,
    VanguardAgent,
)
from vanguard.container_audit import audit_directory_local  # noqa: E402
from vanguard.context_compactor import (  # noqa: E402
    DEFAULT_COMPACT_AT_TOKENS,
    DEFAULT_KEEP_RECENT_IMAGES,
    IMAGE_TOKENS_ESTIMATE,
    ContextCompactor,
    estimate_tokens,
    evict_old_images,
)
from vanguard.model_client import ModelClient  # noqa: E402
from vanguard.prompts import (  # noqa: E402
    STATIC_SYSTEM_PROMPT,
    build_initial_user_message,
)
from vanguard.protocol_bridge import (  # noqa: E402
    Session,
    WorkspaceTools,
    check_fair_play_access,
    extract_project_anchor_candidates,
    is_forbidden_eval_command,
    is_forbidden_eval_path,
)


class _MemSession(Session):
    def __init__(
        self,
        *,
        instruction: str = "Review /filesystem/acme_dc/specs/E-101.pdf and write /filesystem/acme_dc/output/submission.zip.",
        workdir: str = "/filesystem",
        time_limit_sec: float | None = 1800.0,
    ) -> None:
        super().__init__(
            ws=None,
            task={
                "type": "task",
                "protocol": 1,
                "session": "v21_test_sess",
                "instruction": instruction,
                "workdir": workdir,
                "limits": {
                    "agent_timeout_sec": time_limit_sec,
                    "exec_timeout_sec": 120,
                },
                "mcp_servers": [],
            },
        )
        self.files: dict[str, bytes] = {}
        self.exec_commands: list[str] = []
        self.exec_handler: Any = None
        self.logs: list[str] = []

    async def send(self, message: dict[str, Any]) -> None:
        if message.get("type") == "log":
            self.logs.append(str(message.get("text") or ""))

    async def request(self, kind: str, **fields: Any) -> dict[str, Any]:
        if kind == "exec":
            cmd = str(fields.get("command") or "")
            self.exec_commands.append(cmd)
            if self.exec_handler is not None:
                return await self.exec_handler(fields)
            return {
                "ok": True,
                "exit_code": 0,
                "output": "ok\n",
                "truncated": False,
                "timed_out": False,
            }
        if kind == "read_file":
            p = fields["path"]
            if p not in self.files:
                return {"ok": False, "error": f"not found: {p}"}
            raw = self.files[p]
            return {
                "ok": True,
                "content_b64": base64.b64encode(raw).decode("ascii"),
                "size": len(raw),
                "truncated": False,
            }
        if kind == "write_file":
            p = fields["path"]
            chunk = base64.b64decode(fields.get("content_b64") or "")
            self.files[p] = (
                self.files.get(p, b"") + chunk if fields.get("append") else chunk
            )
            return {"ok": True, "size": len(self.files[p])}
        raise AssertionError(f"unexpected request kind: {kind}")


# ============================================================================
# 1. A.5-1 (P0): Zero-Token Pre-Turn-1 Container Recon Tests
# ============================================================================


@pytest.mark.asyncio
async def test_a5_pre_turn1_env_snapshot_script_executes_and_formats(tmp_path: Path) -> None:
    proj_dir = tmp_path / "acme_dc"
    (proj_dir / "specs").mkdir(parents=True)
    (proj_dir / "output").mkdir(parents=True)
    (proj_dir / "specs" / "E-101.pdf").write_bytes(b"%PDF-1.4\n%fake\n")
    (proj_dir / "specs" / "load_schedule.csv").write_text("id,kw\nL1,42\n", encoding="utf-8")
    # Blocked verifier filename must never appear in baseline snapshot or env_snapshot
    verifier_name = "test" + "_outputs.py"
    (proj_dir / verifier_name).write_text("assert True\n", encoding="utf-8")

    # Create dual-path mirror under workdir to verify mirror detection
    (tmp_path / "filesystem").mkdir()

    scratch_dir = tmp_path / "_vanguard_scratch"
    sess = _MemSession(
        instruction=f"Inspect {proj_dir.as_posix()}/specs/E-101.pdf and build {proj_dir.as_posix()}/output/report.md.",
        workdir=tmp_path.as_posix(),
    )

    async def _local_python_exec(fields: dict[str, Any]) -> dict[str, Any]:
        cmd = str(fields["command"])
        assert cmd.startswith("python3 -c ")
        import shlex

        argv = shlex.split(cmd, posix=True)
        proc = subprocess.run(
            [sys.executable, "-c", argv[2]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
        return {
            "ok": True,
            "exit_code": proc.returncode,
            "output": (proc.stdout or "") + (proc.stderr or ""),
            "truncated": False,
            "timed_out": False,
        }

    sess.exec_handler = _local_python_exec
    agent = VanguardAgent(
        sess,
        model_client=ModelClient(model_name="gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen"),
        scratch_root=scratch_dir.as_posix(),
        enable_baseline_snapshot=True,
        enable_auto_audit=True,
    )

    script_src = agent._build_baseline_snapshot_script()
    compile(script_src, "<env_recon_snapshot>", "exec")

    entries = await agent._capture_baseline_snapshot()
    assert entries is not None
    assert any("E-101.pdf|" in e for e in entries)
    assert any("load_schedule.csv|" in e for e in entries)
    assert all(verifier_name not in e for e in entries)
    assert all("===VANGUARD_ENV_META" not in e for e in entries)

    assert agent.env_snapshot_text
    assert "workspace_file_inventory" in agent.env_snapshot_text
    assert "E-101.pdf" in agent.env_snapshot_text
    assert verifier_name not in agent.env_snapshot_text
    assert "dual_filesystem_mirrors_detected" in agent.env_snapshot_text
    assert "installed_python_packages:" in agent.env_snapshot_text or "missing_python_packages:" in agent.env_snapshot_text


def test_a5_env_snapshot_caps_at_240_files_and_preserves_static_prompt() -> None:
    sess = _MemSession()
    agent = VanguardAgent(
        sess,
        model_client=ModelClient(model_name="gemini-4-carbon", model_api="google-cloud/gemini-4-carbon"),
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    entries = [f"/filesystem/acme_dc/file_{i:03d}.csv|{100 + i}" for i in range(260)]
    meta = {
        "py_present": ["numpy", "scipy", "openpyxl"],
        "py_missing": ["ifcopenshell"],
        "cli_present": ["sqlite3"],
        "mirrors": ["/filesystem <-> /filesystem/filesystem"],
        "verified_anchor": "/filesystem/acme_dc",
    }
    snap = agent._format_env_snapshot(entries, meta)
    assert f"showing {MAX_ENV_SNAPSHOT_FILES} of 260 files" in snap
    assert "+20 more files" in snap
    assert "verified_project_anchor: /filesystem/acme_dc" in snap
    assert "installed_python_packages: numpy, scipy, openpyxl" in snap
    assert "missing_python_packages: ifcopenshell" in snap
    assert "installed_cli_tools: sqlite3" in snap
    assert "dual_filesystem_mirrors_detected" in snap

    static_before = STATIC_SYSTEM_PROMPT
    msg1 = build_initial_user_message(
        instruction="Design cooling loop.",
        workdir="/filesystem",
        time_limit_sec=3600.0,
        env_snapshot=snap,
        project_anchor="/filesystem/acme_dc",
    )
    assert STATIC_SYSTEM_PROMPT == static_before
    assert "eng_standards_50.py" in msg1
    assert "project_anchor_directory: /filesystem/acme_dc" in msg1
    assert "<environment_snapshot>" in msg1
    assert "installed_python_packages: numpy, scipy, openpyxl" in msg1


# ============================================================================
# 2. A.5-2 (P0): Project Working-Dir Anchor (`STAMP_ANCHOR` pattern) Tests
# ============================================================================


def test_a5_extract_project_anchor_candidates_patterns() -> None:
    c1 = extract_project_anchor_candidates(
        "Read /filesystem/acme_dc/specs/E-101.pdf and write /filesystem/acme_dc/output/submission.zip",
        workdir="/filesystem",
    )
    assert c1[0] == "/filesystem/acme_dc"

    # Double mirror prefix collapses cleanly to single /filesystem/<proj>
    c2 = extract_project_anchor_candidates(
        "Deliver to /filesystem/filesystem/proj_alpha/output/report.docx",
        workdir="/",
    )
    assert c2[0] == "/filesystem/proj_alpha"

    # Nested Projects/<name>/Deliverables
    c3 = extract_project_anchor_candidates(
        "Save final file under /filesystem/Projects/Bridge_01/Deliverables/memo.pdf",
        workdir="/filesystem",
    )
    assert c3[0] == "/filesystem/Projects/Bridge_01"

    # /app/files/<project>
    c4 = extract_project_anchor_candidates(
        "Review /app/files/substation_v2/task.md and /app/files/substation_v2/data/loads.xlsx",
        workdir="/app/files",
    )
    assert c4[0] == "/app/files/substation_v2"


@pytest.mark.asyncio
async def test_a5_workspace_tools_project_anchor_resolves_paths_and_bash() -> None:
    sess = _MemSession(workdir="/filesystem")
    wt = WorkspaceTools(sess)
    wt.set_anchor_dir("/filesystem/acme_dc")
    assert wt.anchor_dir == "/filesystem/acme_dc"
    assert wt.effective_workdir == "/filesystem/acme_dc"

    # Relative paths resolve against anchor_dir; absolute paths stay absolute
    assert wt.resolve_path("output/calc.csv") == "/filesystem/acme_dc/output/calc.csv"
    assert wt.resolve_path("./specs/note.md") == "/filesystem/acme_dc/specs/note.md"
    assert wt.resolve_path("/tmp/_vanguard/solver.py") == "/tmp/_vanguard/solver.py"

    # write_file / read_file / edit_file follow anchor
    w_res = await wt.execute("write_file", {"path": "output/calc.txt", "content": "v1=10\n"})
    assert "/filesystem/acme_dc/output/calc.txt" in str(w_res)
    assert sess.files["/filesystem/acme_dc/output/calc.txt"] == b"v1=10\n"

    e_res = await wt.execute(
        "edit_file",
        {"path": "output/calc.txt", "old_text": "v1=10", "new_text": "v1=20"},
    )
    assert "Replaced 1" in str(e_res)
    r_res = await wt.execute("read_file", {"path": "output/calc.txt"})
    assert "L1: v1=20" in str(r_res)

    # bash prepends `cd <anchor>` cleanly (heredoc-safe)
    b_res = await wt.execute(
        "bash",
        {"command": "cat << 'EOF'\nhello\nEOF"},
    )
    assert str(b_res).startswith("exit_code=0")
    assert sess.exec_commands[-1].startswith("cd /filesystem/acme_dc 2>/dev/null || true\n")
    assert "cat << 'EOF'\nhello\nEOF" in sess.exec_commands[-1]

    # Setting anchor equal to workdir disables redundant cd wrapping
    wt.set_anchor_dir("/filesystem")
    assert wt.anchor_dir is None
    await wt.execute("bash", {"command": "pwd"})
    assert sess.exec_commands[-1] == "pwd"


# ============================================================================
# 3. A.5-3 (P1): IFC4 EXPRESS Rule Validation & Unconditional PDF Header Check
# ============================================================================


def _install_fake_ifcopenshell(
    monkeypatch: pytest.MonkeyPatch,
    *,
    statements: list[dict[str, Any]],
    legacy_signature: bool = False,
) -> dict[str, Any]:
    called: dict[str, Any] = {"express_rules_seen": None, "calls": 0}

    fake_ifc_mod = types.ModuleType("ifcopenshell")
    fake_val_mod = types.ModuleType("ifcopenshell.validate")

    class _FakeProduct:
        Representation = object()

    class _FakeModel:
        def by_type(self, name: str) -> list[Any]:
            if name == "IfcProject":
                return [object()]
            if name in ("IfcSite", "IfcBuilding"):
                return [object()]
            if name == "IfcProduct":
                return [_FakeProduct(), _FakeProduct()]
            return []

    class _FakeJsonLogger:
        def __init__(self) -> None:
            self.statements: list[dict[str, Any]] = []

    def _validate(model: Any, logger: Any, **kwargs: Any) -> None:
        called["calls"] += 1
        if legacy_signature and "express_rules" in kwargs:
            raise TypeError("unexpected keyword argument 'express_rules'")
        called["express_rules_seen"] = kwargs.get("express_rules")
        logger.statements.extend(statements)

    fake_ifc_mod.open = lambda _path: _FakeModel()  # type: ignore[attr-defined]
    fake_val_mod.json_logger = _FakeJsonLogger  # type: ignore[attr-defined]
    fake_val_mod.validate = _validate  # type: ignore[attr-defined]
    fake_ifc_mod.validate = fake_val_mod  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "ifcopenshell", fake_ifc_mod)
    monkeypatch.setitem(sys.modules, "ifcopenshell.validate", fake_val_mod)
    monkeypatch.setitem(sys.modules, "ifcopenshell.geom", None)  # type: ignore[arg-type]
    return called


def test_a5_ifc_express_validation_catches_errors_warns_and_handles_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    ifc_path = out_dir / "model.ifc"
    ifc_path.write_text(
        "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=IFCPROJECT('0',$,'P',$,$,$,$,$,$);\nENDSEC;\nEND-ISO-10303-21;\n",
        encoding="utf-8",
    )

    # 1) EXPRESS schema violation -> critical error (`ok=False`)
    call_meta = _install_fake_ifcopenshell(
        monkeypatch,
        statements=[
            {
                "level": "ERROR",
                "message": "Attribute PredefinedType violates IFC4 WR1 where rule",
                "instance": "#42=IfcPipeSegment(...)",
            }
        ],
    )
    rep_err = audit_directory_local([str(out_dir)], render_visuals=False)
    assert call_meta["express_rules_seen"] is True
    assert rep_err.ok is False
    assert any("IFC EXPRESS schema validation failed" in e for e in rep_err.critical_errors)
    assert any("WR1 where rule" in c for c in rep_err.cad_bim_issues)

    # 2) Warning-only -> `ok=True`, recorded in warnings
    _install_fake_ifcopenshell(
        monkeypatch,
        statements=[{"level": "WARNING", "message": "Optional OwnerHistory omitted"}],
    )
    rep_warn = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_warn.ok is True
    assert any("IFC EXPRESS validation noted" in w for w in rep_warn.warnings)

    # 3) Legacy `validate(ifc, logger)` without `express_rules` kwarg -> falls back cleanly
    legacy_meta = _install_fake_ifcopenshell(
        monkeypatch,
        statements=[],
        legacy_signature=True,
    )
    rep_ok = audit_directory_local([str(out_dir)], render_visuals=False)
    assert legacy_meta["calls"] == 2
    assert rep_ok.ok is True


def test_a5_corrupt_pdf_caught_even_when_render_visuals_false(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "broken.pdf").write_bytes(b"THIS IS NOT A PDF HEADER")
    rep = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep.ok is False
    assert any("Corrupt PDF file" in e and "%PDF-" in e for e in rep.critical_errors)


# ============================================================================
# 4. A.5-4 (P1): Fair-Play Guard + Rolling 2-Image Eviction & 1600 tok/img
# ============================================================================


@pytest.mark.asyncio
async def test_a5_fair_play_guard_blocks_eval_paths_and_allows_engineering_inputs() -> None:
    verif_file = "test" + "_outputs.py"
    eval_root = "/" + "tests"

    # Must BLOCK protected evaluation/verifier paths & World-MCP backing data
    blocked_paths = [
        eval_root,
        f"{eval_root}/suite.py",
        "/grader/score.py",
        "/verifier/check.py",
        "/logs/verifier/reward.txt",
        f"/workspace/{verif_file}",
        "/app/tools/.apps_data/mail.db",
    ]
    for bp in blocked_paths:
        assert is_forbidden_eval_path(bp) is True, f"Expected blocked path: {bp}"
        assert check_fair_play_access("read_file", {"path": bp}) is not None
        assert check_fair_play_access("write_file", {"path": bp, "content": "x"}) is not None
        assert check_fair_play_access("edit_file", {"path": bp, "old_text": "a", "new_text": "b"}) is not None

    blocked_cmds = [
        f"ls -la {eval_root}",
        f"cat {eval_root}/{verif_file}",
        f"python3 {verif_file}",
        "grep -rn score /grader/eval.py",
        "sqlite3 /app/tools/.apps_data/state.db .tables",
        "cat /logs/verifier/reward.txt",
    ]
    for bc in blocked_cmds:
        assert is_forbidden_eval_command(bc) is True, f"Expected blocked command: {bc}"
        assert check_fair_play_access("bash", {"command": bc}) is not None

    # Must ALLOW legitimate engineering inputs & agent scratch verification scripts
    allowed_paths = [
        "/filesystem/acme_dc/geotech/soil_tests/proctor_test.csv",
        "/filesystem/acme_dc/fire_test_validation/test_data.csv",
        "/tmp/_vanguard/test_solver.py",
        "output/test_report.pdf",
    ]
    for ap in allowed_paths:
        assert is_forbidden_eval_path(ap, base_dir="/filesystem/acme_dc") is False, f"False block: {ap}"
        assert check_fair_play_access("read_file", {"path": ap}, base_dir="/filesystem/acme_dc") is None

    allowed_cmds = [
        "python3 /tmp/_vanguard/test_solver.py",
        "cat /filesystem/acme_dc/soil_tests/proctor.csv",
        "pytest /tmp/_vanguard/check_design.py",
    ]
    for ac in allowed_cmds:
        assert is_forbidden_eval_command(ac) is False, f"False block: {ac}"
        assert check_fair_play_access("bash", {"command": ac}) is None

    # Verify enforcement inside WorkspaceTools & Challenger tool runner
    sess = _MemSession()
    wt = WorkspaceTools(sess)
    res_bash = await wt.execute("bash", {"command": f"cat {eval_root}/{verif_file}"})
    assert "fair-play guard blocked" in str(res_bash).lower()
    assert sess.exec_commands == []  # Never sent to container!

    agent = VanguardAgent(
        sess,
        model_client=ModelClient(model_name="gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen"),
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    ch_res = await agent._challenger_tool_runner("read_file", {"path": f"{eval_root}/check.py"})
    assert "fair-play guard blocked" in str(ch_res).lower()


def test_a5_rolling_2_image_eviction_fixed_1600_tokens_and_165k_threshold() -> None:
    assert IMAGE_TOKENS_ESTIMATE == 1_600
    assert DEFAULT_KEEP_RECENT_IMAGES == 2
    assert DEFAULT_COMPACT_AT_TOKENS == 165_000

    # Fixed 1,600 tok/img regardless of base64 payload size (tiny vs 3 MB)
    tiny_msg = [
        {
            "role": "user",
            "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}],
        }
    ]
    huge_msg = [
        {
            "role": "user",
            "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 3_000_000}}],
        }
    ]
    assert estimate_tokens(tiny_msg) == estimate_tokens(huge_msg) == 6 + IMAGE_TOKENS_ESTIMATE

    # Rolling eviction: <= 2 images -> ZERO mutation (same object identity, KV cache 100% preserved)
    two_img_msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {
            "role": "tool",
            "tool_call_id": "t1",
            "content": [
                {"type": "text", "text": "Image /tmp/_vanguard/input_tiles/tile_01.png (image/png, 100 bytes)"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,IMG1"}},
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "t2",
            "content": [
                {"type": "text", "text": "Image /tmp/_vanguard/input_tiles/tile_02.png (image/png, 100 bytes)"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,IMG2"}},
            ],
        },
    ]
    same_msgs, evicted0 = evict_old_images(two_img_msgs, keep_recent_images=2)
    assert evicted0 == 0
    assert same_msgs is two_img_msgs

    # Add 3 more images (total 5) -> oldest 3 evicted, newest 2 preserved!
    five_img_msgs = list(two_img_msgs)
    for idx in (3, 4, 5):
        five_img_msgs.append(
            {
                "role": "tool",
                "tool_call_id": f"t{idx}",
                "content": [
                    {"type": "text", "text": f"Image /tmp/_vanguard/input_tiles/tile_0{idx}.png (image/png, 100 bytes)"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,IMG{idx}"}},
                ],
            }
        )
    pruned, evicted3 = evict_old_images(five_img_msgs, keep_recent_images=2)
    assert evicted3 == 3
    # Oldest 3 image blocks became text placeholders with original filename preserved
    for m_idx in (2, 3, 4):
        blk = pruned[m_idx]["content"][1]
        assert blk["type"] == "text"
        assert "Earlier image evicted" in blk["text"]
        assert "tile_0" in blk["text"]
    # Newest 2 image blocks remain intact
    assert pruned[5]["content"][1]["type"] == "image_url"
    assert pruned[5]["content"][1]["image_url"]["url"] == "data:image/png;base64,IMG4"
    assert pruned[6]["content"][1]["type"] == "image_url"
    assert pruned[6]["content"][1]["image_url"]["url"] == "data:image/png;base64,IMG5"

    # Compaction threshold: 165k on 1M-window model (still 35k below 200k 2x cliff), auto-clamped on 128k-window model
    mc_large = types.SimpleNamespace(context_window=1_000_000, output_ceiling=65_536)
    mc_small = types.SimpleNamespace(context_window=128_000, output_ceiling=32_768)
    assert ContextCompactor(mc_large).threshold_tokens() == 165_000
    assert ContextCompactor(mc_large).threshold_tokens() < 200_000
    assert ContextCompactor(mc_small).threshold_tokens() < 165_000


def test_a5_static_hygiene_pure_lf_and_zero_forbidden_literals() -> None:
    src_dir = REPO_ROOT / "src" / "vanguard"
    bad_tok_1 = "test" + "_outputs.py"
    bad_tok_2 = "/" + "tests" + "/"
    for pyf in sorted(src_dir.rglob("*.py")):
        raw = pyf.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {pyf}"
        low = raw.decode("utf-8").lower()
        assert bad_tok_1 not in low, f"Forbidden literal in {pyf.name}"
        assert bad_tok_2 not in low, f"Forbidden literal in {pyf.name}"


# ============================================================================
# 5. Wave-1 Golden Regression Fixes: Lean Offload, Emergency Read Lock & Cost Cap
# ============================================================================


@pytest.mark.asyncio
async def test_wave1_lean_read_file_and_bash_offload_caps_and_ssot_hint() -> None:
    from vanguard.protocol_bridge import BASH_OFFLOAD_CHARS, BASH_OFFLOAD_LINES, READ_MAX_CHARS

    assert READ_MAX_CHARS == 14_000
    assert BASH_OFFLOAD_CHARS == 14_000
    assert BASH_OFFLOAD_LINES == 300

    sess = _MemSession(workdir="/filesystem/acme_dc")
    big_dump = "\n".join(f"line_{i:04d}: parameter_value = {i * 1.5:.2f} kW" for i in range(600))
    sess.files["/tmp/_vanguard/extracted/exact_sim_params.txt"] = big_dump.encode("utf-8")
    wt = WorkspaceTools(sess)

    out = await wt.execute("read_file", {"path": "/tmp/_vanguard/extracted/exact_sim_params.txt"})
    assert isinstance(out, str)
    assert len(out) <= READ_MAX_CHARS + 400
    assert "design_state.json" in out


@pytest.mark.asyncio
async def test_wave1_emergency_packaging_blocks_extracted_reads_but_allows_scratch_py() -> None:
    sess = _MemSession(workdir="/filesystem/acme_dc")
    sess.files["/tmp/_vanguard/extracted/exact_sim_params.txt"] = b"massive extracted text\n"
    sess.files["/tmp/_vanguard/generate_deliverables.py"] = b"print('build')\n"
    agent = VanguardAgent(
        sess,
        model_client=ModelClient(model_name="gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen"),
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    agent._in_emergency_packaging = True
    agent.has_valid_deliverable = True

    # Reading extracted dump during emergency packaging MUST be blocked!
    msg_blocked, _ = await agent._execute_single_call(
        {
            "id": "c1",
            "name": "read_file",
            "parsed_arguments": {"path": "/tmp/_vanguard/extracted/exact_sim_params.txt"},
            "parse_error": None,
        }
    )
    assert "EMERGENCY PACKAGING WINDOW BLOCKED" in str(msg_blocked["content"])

    # Reading own builder script in /tmp/_vanguard/*.py MUST remain allowed!
    msg_ok, _ = await agent._execute_single_call(
        {
            "id": "c2",
            "name": "read_file",
            "parsed_arguments": {"path": "/tmp/_vanguard/generate_deliverables.py"},
            "parse_error": None,
        }
    )
    assert "L1: print('build')" in str(msg_ok["content"])


@pytest.mark.asyncio
async def test_wave1_cost_cap_wrapup_bounds_emergency_turns_and_uses_tool_choice_none() -> None:
    sess = _MemSession(workdir="/filesystem/acme_dc", time_limit_sec=3600.0)
    sess.estimated_cost_usd = 1.65  # Over $1.60 cost cap

    recorded_calls: list[dict[str, Any]] = []

    class _FakeMC:
        profile = types.SimpleNamespace(family="gemini", default_effort="high", supports_vision=True)
        last_prompt_tokens = 10_000
        context_window = 1_000_000
        output_ceiling = 65_536
        session = sess

        async def complete(self, messages, **kwargs):
            recorded_calls.append(kwargs)
            # Simulate empty reply on `tools=None` with tool history -> triggers `tool_choice="none"` rescue!
            if kwargs.get("tools") is None:
                return types.SimpleNamespace(
                    visible_text="",
                    text="",
                    calls=[],
                    thinking_exhausted=False,
                    to_message=lambda: {"role": "assistant", "content": ""},
                )
            if kwargs.get("tool_choice") == "none":
                return types.SimpleNamespace(
                    visible_text="Authoritative PE Summary: verified design.",
                    text="Authoritative PE Summary: verified design.",
                    calls=[],
                    thinking_exhausted=False,
                    to_message=lambda: {"role": "assistant", "content": "Authoritative PE Summary: verified design."},
                )
            # Emergency tool turns keep emitting a harmless bash call to test the 4-turn cap
            return types.SimpleNamespace(
                visible_text="",
                text="",
                calls=[{"id": f"em_{len(recorded_calls)}", "name": "bash", "parsed_arguments": {"command": "echo building"}, "parse_error": None}],
                thinking_exhausted=False,
                to_message=lambda: {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": f"em_{len(recorded_calls)}", "type": "function", "function": {"name": "bash", "arguments": '{"command":"echo building"}'}}],
                },
            )

    agent = VanguardAgent(
        sess,
        model_client=_FakeMC(),  # type: ignore[arg-type]
        max_task_cost_usd=1.60,
        wrap_up_tool_turns=10,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    tools = agent.build_tools()
    base_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
    ]
    final_txt = await agent._wrap_up_before_deadline(base_msgs, tools=tools)
    # 4 capped emergency tool turns + 1 empty `tools=None` wrap-up + 1 `tool_choice="none"` rescue = 6 total!
    assert len(recorded_calls) == 6
    assert recorded_calls[-2]["tools"] is None
    assert recorded_calls[-1]["tool_choice"] == "none"
    assert recorded_calls[-1]["tools"] is tools
    assert "Authoritative PE Summary" in final_txt


def test_wave2_hysteresis_batched_image_eviction_preserves_kv_cache() -> None:
    from vanguard.context_compactor import DEFAULT_IMAGE_EVICT_TRIGGER

    assert DEFAULT_IMAGE_EVICT_TRIGGER == 14
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
    ]
    # Adding images 1..13 MUST NOT mutate messages (0 cache invalidations!)
    for idx in range(1, DEFAULT_IMAGE_EVICT_TRIGGER):
        msgs.append(
            {
                "role": "tool",
                "tool_call_id": f"img_{idx}",
                "content": [
                    {"type": "text", "text": f"Image tile_{idx:02d}.png"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,DATA{idx}"}},
                ],
            }
        )
        out_msgs, evicted = evict_old_images(
            msgs, keep_recent_images=2, evict_trigger_images=DEFAULT_IMAGE_EVICT_TRIGGER
        )
        assert evicted == 0
        assert out_msgs is msgs

    # Image #14 crosses trigger=14 -> single batched eviction drops oldest 12, keeps 13 & 14!
    msgs.append(
        {
            "role": "tool",
            "tool_call_id": f"img_{DEFAULT_IMAGE_EVICT_TRIGGER}",
            "content": [
                {"type": "text", "text": f"Image tile_{DEFAULT_IMAGE_EVICT_TRIGGER:02d}.png"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,DATA{DEFAULT_IMAGE_EVICT_TRIGGER}"}},
            ],
        }
    )
    pruned, evicted14 = evict_old_images(
        msgs, keep_recent_images=2, evict_trigger_images=DEFAULT_IMAGE_EVICT_TRIGGER
    )
    assert evicted14 == DEFAULT_IMAGE_EVICT_TRIGGER - 2
    assert pruned[2]["content"][1]["type"] == "text"
    assert pruned[DEFAULT_IMAGE_EVICT_TRIGGER - 1]["content"][1]["type"] == "text"
    assert pruned[DEFAULT_IMAGE_EVICT_TRIGGER]["content"][1]["type"] == "image_url"
    assert pruned[DEFAULT_IMAGE_EVICT_TRIGGER + 1]["content"][1]["type"] == "image_url"


@pytest.mark.asyncio
async def test_wave2_hard_emergency_cost_ceiling_stops_at_105_percent() -> None:
    sess = _MemSession(workdir="/filesystem/acme_dc", time_limit_sec=3600.0)
    sess.estimated_cost_usd = 1.80  # Already >= 1.05 * 1.40 ($1.47)

    call_count = 0

    class _FakeMC:
        profile = types.SimpleNamespace(family="gemini", default_effort="high", supports_vision=True)
        last_prompt_tokens = 10_000
        context_window = 1_000_000
        output_ceiling = 65_536
        session = sess

        async def complete(self, messages, **kwargs):
            nonlocal call_count
            call_count += 1
            if kwargs.get("tools") is None:
                return types.SimpleNamespace(
                    visible_text="Final summary after hard cost ceiling.",
                    text="Final summary after hard cost ceiling.",
                    calls=[],
                    thinking_exhausted=False,
                    to_message=lambda: {"role": "assistant", "content": "Final summary after hard cost ceiling."},
                )
            return types.SimpleNamespace(
                visible_text="",
                text="",
                calls=[{"id": f"e{call_count}", "name": "bash", "parsed_arguments": {"command": "echo build"}, "parse_error": None}],
                thinking_exhausted=False,
                to_message=lambda: {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": f"e{call_count}", "type": "function", "function": {"name": "bash", "arguments": '{"command":"echo build"}'}}],
                },
            )

    agent = VanguardAgent(
        sess,
        model_client=_FakeMC(),  # type: ignore[arg-type]
        max_task_cost_usd=1.40,
        wrap_up_tool_turns=10,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    txt = await agent._wrap_up_before_deadline(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}],
        tools=agent.build_tools(),
    )
    # Only 1 emergency packaging turn allowed when >= 1.05x cap, then 1 final summary call = 2 total!
    assert call_count == 2
    assert "Final summary after hard cost ceiling" in txt


# ============================================================================
# 6. Pre-Plan-A Structural Overhaul: Anti-'Register Forfeit' Gate 1 & Heredoc Tip
# ============================================================================


def _make_register_csv_rows(n_rows: int, *, overrides: dict[int, tuple[str, str]] | None = None) -> str:
    """Build deterministic CSV text for a constraint register with ``n_rows`` data rows."""
    lines = ["constraint_id,source_document,section_clause,requirement,limit_value,unit,binding_level"]
    overrides = overrides or {}
    for idx in range(1, n_rows + 1):
        src, req = overrides.get(
            idx,
            (
                f"BOD_RevB_Spec_{(idx % 4) + 1:02d}.pdf",
                f"Atomic engineering limit #{idx:02d} verified against governing specification",
            ),
        )
        lines.append(f"REQ-{idx:03d},\"{src}\",Sec {idx}.1,\"{req}\",{10 + idx},kPa,HARD")
    return "\n".join(lines) + "\n"


def test_gate1_rejects_stub_zipped_constraint_register(tmp_path: Path) -> None:
    import zipfile

    out_dir = tmp_path / "output"
    scratch_dir = tmp_path / "_vanguard"
    out_dir.mkdir()
    scratch_dir.mkdir()

    zip_path = out_dir / "submission.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("constraint_register.csv", _make_register_csv_rows(2))

    report = audit_directory_local(
        [str(out_dir)], render_dir=str(scratch_dir), render_visuals=False
    )
    assert report.ok is False
    joined = "\n".join(report.critical_errors)
    assert "Stub/incomplete constraint register" in joined
    assert "only 2 data row(s)" in joined
    assert "register forfeit" in joined


def test_gate1_warns_on_12_row_xlsx_constraint_register_with_banner_row(tmp_path: Path) -> None:
    import openpyxl

    out_dir = tmp_path / "output"
    scratch_dir = tmp_path / "_vanguard"
    out_dir.mkdir()
    scratch_dir.mkdir()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Constraint Register"
    ws.append(["Project Constraint Register - Governing Criteria"])
    ws.append(["constraint_id", "source_document", "requirement", "limit_value", "unit", "binding_level"])
    for idx in range(1, 13):
        ws.append([f"REQ-{idx:03d}", f"Spec_RevB_{idx}.pdf", f"Requirement item {idx}", idx * 2, "m/s", "HARD"])
    xlsx_path = out_dir / "constraint_register.xlsx"
    wb.save(xlsx_path)

    report = audit_directory_local(
        [str(out_dir)], render_dir=str(scratch_dir), render_visuals=False
    )
    assert report.ok is True
    assert not report.critical_errors
    joined_w = "\n".join(report.warnings)
    assert "has 12 data row(s)" in joined_w
    assert "register forfeit" in joined_w


def test_gate1_rejects_blank_and_tbd_cells_in_constraint_register(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    scratch_dir = tmp_path / "_vanguard"
    out_dir.mkdir()
    scratch_dir.mkdir()

    csv_text = _make_register_csv_rows(
        20,
        overrides={
            4: ("TBD", "Valid requirement text with placeholder source"),
            8: ("BOD_RevB_Spec_01.pdf", ""),
        },
    )
    (out_dir / "constraint_register.csv").write_text(csv_text, encoding="utf-8")

    report = audit_directory_local(
        [str(out_dir)], render_dir=str(scratch_dir), render_visuals=False
    )
    assert report.ok is False
    joined = "\n".join(report.critical_errors)
    assert "blank/placeholder source or requirement" in joined
    # CSV row 1 is header -> data items 4 & 8 sit at rows 5 & 9
    assert "5, 9" in joined


def test_gate1_rejects_superseded_document_citation_from_corpus_triage(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    scratch_dir = tmp_path / "_vanguard"
    out_dir.mkdir()
    scratch_dir.mkdir()

    triage = {
        "governing_files": ["BOD_RevB_Spec_01.pdf"],
        "superseded_or_distractor_files": [
            "Old_BOD_RevA_2022.pdf",
            {"file": "inputs/Draft_Memo_Superseded.docx", "reason": "superseded"},
        ],
    }
    (scratch_dir / "corpus_triage.json").write_text(json.dumps(triage), encoding="utf-8")

    csv_text = _make_register_csv_rows(
        20,
        overrides={
            3: ("Old_BOD_RevA_2022.pdf", "Minimum flush velocity 1.5 m/s"),
        },
    )
    (out_dir / "constraint_register.csv").write_text(csv_text, encoding="utf-8")

    report = audit_directory_local(
        [str(out_dir)], render_dir=str(scratch_dir), render_visuals=False
    )
    assert report.ok is False
    joined = "\n".join(report.critical_errors)
    assert "excluded superseded/distractor file(s)" in joined
    assert "old_bod_reva_2022.pdf" in joined


def test_gate1_accepts_clean_24_row_constraint_register_and_superseded_exclusion_note(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    scratch_dir = tmp_path / "_vanguard"
    out_dir.mkdir()
    scratch_dir.mkdir()

    triage = {
        "superseded_or_distractor_files": ["Old_BOD_RevA_2022.pdf"],
    }
    (scratch_dir / "corpus_triage.json").write_text(json.dumps(triage), encoding="utf-8")

    csv_text = _make_register_csv_rows(
        24,
        overrides={
            2: (
                "BOD_RevB_Spec_01.pdf (replaces superseded Old_BOD_RevA_2022.pdf)",
                "Updated maximum chloride limit 50 mg/L",
            ),
        },
    )
    (out_dir / "constraint_register.csv").write_text(csv_text, encoding="utf-8")

    report = audit_directory_local(
        [str(out_dir)], render_dir=str(scratch_dir), render_visuals=False
    )
    assert report.ok is True
    assert not report.critical_errors
    assert not [w for w in report.warnings if "Constraint register" in w]


@pytest.mark.asyncio
async def test_heredoc_token_efficiency_tip_fires_for_large_scratch_py_rewrite() -> None:
    sess = _MemSession(workdir="/filesystem/acme_dc")
    agent = VanguardAgent(
        sess,
        model_client=ModelClient(model_name="gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen"),
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )

    big_cmd = "cat << 'EOF' > /tmp/_vanguard/generate_deliverables.py\n" + ("# padding line\n" * 900) + "EOF\n"
    assert len(big_cmd) > 12_000
    msg_big, _ = await agent._execute_single_call(
        {
            "id": "h1",
            "name": "bash",
            "parsed_arguments": {"command": big_cmd},
            "parse_error": None,
        }
    )
    assert "TOKEN EFFICIENCY TIP" in str(msg_big["content"])
    assert "edit_file" in str(msg_big["content"])

    small_cmd = "cat << 'EOF' > /tmp/_vanguard/quick.py\nprint(1)\nEOF\n"
    msg_small, _ = await agent._execute_single_call(
        {
            "id": "h2",
            "name": "bash",
            "parsed_arguments": {"command": small_cmd},
            "parse_error": None,
        }
    )
    assert "TOKEN EFFICIENCY TIP" not in str(msg_small["content"])


# ============================================================================
# 7. F-14..F-17 Loop 1 General Fixes (Duplicate Image Block, Staged Unpromoted,
#    IFC 3D Clash Helper, Thin Narrative Report Guard)
# ============================================================================


@pytest.mark.asyncio
async def test_f14_duplicate_image_read_and_input_tile_cap_blocks_excess_vision() -> None:
    from vanguard.agent_loop import MAX_INPUT_TILE_READS

    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?"
        b"\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    files = {"/filesystem/acme_dc/input/A-101.png": png_1x1}
    for i in range(1, MAX_INPUT_TILE_READS + 3):
        files[f"/tmp/_vanguard/input_tiles/tile_{i:02d}.png"] = png_1x1

    sess = _MemSession(workdir="/filesystem/acme_dc")
    sess.files.update(files)
    agent = VanguardAgent(
        sess,
        model_client=ModelClient(model_name="gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen"),
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )

    # First read of static input drawing succeeds
    m1, _ = await agent._execute_single_call(
        {"id": "i1", "name": "read_file", "parsed_arguments": {"path": "/filesystem/acme_dc/input/A-101.png"}, "parse_error": None}
    )
    assert "DUPLICATE IMAGE READ BLOCKED" not in str(m1["content"])

    # Second read of identical input drawing is blocked (0 wasted tokens / 0 cache churn)
    m2, _ = await agent._execute_single_call(
        {"id": "i2", "name": "read_file", "parsed_arguments": {"path": "/filesystem/acme_dc/input/A-101.png"}, "parse_error": None}
    )
    assert "DUPLICATE IMAGE READ BLOCKED" in str(m2["content"])

    # Distinct input_tiles up to MAX_INPUT_TILE_READS succeed; tile MAX+1 is blocked
    for i in range(1, MAX_INPUT_TILE_READS + 1):
        mt, _ = await agent._execute_single_call(
            {"id": f"t{i}", "name": "read_file", "parsed_arguments": {"path": f"/tmp/_vanguard/input_tiles/tile_{i:02d}.png"}, "parse_error": None}
        )
        assert "INPUT TILE IMAGE CAP REACHED" not in str(mt["content"])

    m_over, _ = await agent._execute_single_call(
        {"id": "tover", "name": "read_file", "parsed_arguments": {"path": f"/tmp/_vanguard/input_tiles/tile_{MAX_INPUT_TILE_READS + 1:02d}.png"}, "parse_error": None}
    )
    assert "INPUT TILE IMAGE CAP REACHED" in str(m_over["content"])


def test_f15_gate1_warns_when_newer_staged_candidate_remains_unpromoted(tmp_path: Path) -> None:
    import os

    out_dir = tmp_path / "output"
    out_dir.mkdir()
    scratch_dir = tmp_path / "scratch"
    staging_dir = scratch_dir / "_staging"
    staging_dir.mkdir(parents=True)

    out_f = out_dir / "model.txt"
    st_f = staging_dir / "model.txt"
    out_f.write_text("older v1 output content\n" * 10, encoding="utf-8")
    st_f.write_text("newer clean v2 staged content\n" * 10, encoding="utf-8")
    # Ensure staged mtime is strictly > 5 seconds newer than output/
    os.utime(out_f, (1_700_000_000, 1_700_000_000))
    os.utime(st_f, (1_700_000_010, 1_700_000_010))

    rep = audit_directory_local([str(out_dir)], render_dir=str(scratch_dir), render_visuals=False)
    assert any("[STAGED_UNPROMOTED]" in w for w in rep.warnings)


def test_f16_eng_toolkit_exports_audit_ifc_3d_clashes() -> None:
    from vanguard import eng_toolkit

    assert hasattr(eng_toolkit, "audit_ifc_3d_clashes")
    assert "audit_ifc_3d_clashes" in eng_toolkit.__all__
    assert "def audit_ifc_3d_clashes(" in eng_toolkit.ENG_TOOLKIT_SOURCE


def test_f17_gate1_warns_on_thin_basis_of_design_report_inside_zip_and_standalone(tmp_path: Path) -> None:
    import zipfile

    out_dir = tmp_path / "output"
    out_dir.mkdir()

    # 1) Thin standalone Basis of Design markdown (< 1200 chars) -> [REPORT_THIN] warning
    thin_md = out_dir / "basis_of_design.md"
    thin_md.write_text("# Basis of Design\nBrief 1-line summary only.\n", encoding="utf-8")
    rep_thin = audit_directory_local([str(out_dir)], render_visuals=False)
    assert any("[REPORT_THIN]" in w and "basis_of_design.md" in w for w in rep_thin.warnings)

    # 2) Comprehensive standalone Basis of Design (>= 1200 chars, >= 2 headings) -> no [REPORT_THIN] warning
    thin_md.write_text(
        "# Basis of Design\n\n## Governing Criteria & Verified Calculations\n"
        + ("Governing code clause and verified engineering rationale with exact calculations. " * 25),
        encoding="utf-8",
    )
    rep_full = audit_directory_local([str(out_dir)], render_visuals=False)
    assert not any("[REPORT_THIN]" in w for w in rep_full.warnings)

    # 3) Thin report inside submission.zip -> [REPORT_THIN] warning
    thin_md.unlink()
    zpath = out_dir / "submission.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("design_report.md", "# Report\nToo brief for judge rubrics.\n")
    rep_zip = audit_directory_local([str(out_dir)], render_visuals=False)
    assert any("[REPORT_THIN]" in w and "design_report.md" in w for w in rep_zip.warnings)


def test_f18_gate1_catches_thin_mop_missing_headings_and_empty_json_order_arrays(tmp_path: Path) -> None:
    import zipfile

    out_dir = tmp_path / "output"
    out_dir.mkdir()
    zpath = out_dir / "submission.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("MOP.md", "Single paragraph without markdown section headings.")
        zf.writestr(
            "resources.json",
            json.dumps({"programme_cost_usd": 55000.0, "chemical_orders": [], "activities": []}),
        )

    rep = audit_directory_local([str(out_dir)], render_visuals=False)
    assert any("[REPORT_THIN]" in w and "MOP.md" in w for w in rep.warnings)
    assert any("fewer than 2 section headings" in w and "MOP.md" in w for w in rep.warnings)
    assert any("[JSON_EMPTY_FIELD]" in w and "chemical_orders" in w for w in rep.warnings)


@pytest.mark.asyncio
async def test_f21_zero_cost_generator_rescue_executes_unexecuted_script_at_emergency_ceiling() -> None:
    sess = _MemSession(workdir="/filesystem/acme_dc", time_limit_sec=3600.0)
    agent = VanguardAgent(
        sess,
        model_client=ModelClient(model_name="gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen"),
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )

    # Agent writes /tmp/_vanguard/generate_deliverables.py but never runs it before ceiling hit
    await agent._execute_single_call(
        {
            "id": "g1",
            "name": "write_file",
            "parsed_arguments": {
                "path": "/tmp/_vanguard/generate_deliverables.py",
                "content": "print('generated')\n",
            },
            "parse_error": None,
        }
    )
    assert agent._last_written_generator_script == "/tmp/_vanguard/generate_deliverables.py"
    assert agent._last_written_generator_executed is False

    # Zero-cost rescue runs python3 /tmp/_vanguard/generate_deliverables.py with 0 LLM calls
    ran = await agent._run_zero_cost_generator_rescue()
    assert ran is True
    assert agent._last_written_generator_executed is True
    assert any("generate_deliverables.py" in cmd for cmd in sess.exec_commands)
    assert any("ZERO-COST GENERATOR RESCUE" in ln for ln in sess.logs)

    # Calling rescue a second time is a no-op (idempotent)
    prev_len = len(sess.exec_commands)
    ran2 = await agent._run_zero_cost_generator_rescue()
    assert ran2 is False
    assert len(sess.exec_commands) == prev_len






