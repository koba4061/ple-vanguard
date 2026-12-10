# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Regression tests for F-22, F-23, and F-24 (2026-12-06 $0 upgrades).

Covers:
- F-22: Transparent 2-stage compaction (`collapse_old_tool_outputs`, assistant prose
  verbatim preservation, atomic tool_calls pairing, hysteresis `low_watermark`,
  idempotency, duplicate index stripping).
- F-23: Prefix-Replay LLM summarization on *unmodified* `messages[:cut]` with
  `tools=tools, tool_choice="none", enable_cache=True`, automatic HTTP 400
  (`BadRequestError`) and empty-reply fallback to legacy `tools=None`, no wasted
  fallback on `ContextOverflowError`, and `last_prompt_tokens` stale-value reset
  inside `AgentLoop._run_compaction_with_telemetry()`.
- F-24: Lossless external working memory (`/tmp/_vanguard/memory/archive_XX.md`,
  `working_memory.md`, `/tmp/_vanguard/logs/tool_XXXX_*.log` reusing existing log
  paths and `read_file` paths), live `/tmp/_vanguard/` index injection
  (including `requirements_register.json` progress via `shlex.quote` probe),
  tight-deadline I/O skip, and `MCPSupervisor.mcp_call()` lossless offload for
  `> CALL_MAX_TEXT_CHARS` text and `resource` responses.
"""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
import subprocess
import sys
import types
from typing import Any

import openai
import pytest

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from vanguard.agent_loop import VanguardAgent  # noqa: E402
from vanguard.context_compactor import (  # noqa: E402
    TRANSPARENT_INDEX_HEADER,
    TRANSPARENT_MARKER,
    ContextCompactor,
    DoomLoopDetector,
    _WORKSPACE_INDEX_PROBE_PY,
    collapse_old_tool_outputs,
    estimate_tokens,
)
from vanguard.mcp_supervisor import (  # noqa: E402
    CALL_MAX_TEXT_CHARS,
    MCPSupervisor,
    _ToolRecord,
)
from vanguard.model_client import ContextOverflowError  # noqa: E402


def _assert_valid_tool_pairing(messages: list[dict[str, Any]]) -> None:
    i = 0
    while i < len(messages):
        msg = messages[i]
        role = msg.get("role")
        assert role != "tool", f"Orphaned tool message at index {i}"
        tcs = msg.get("tool_calls") or []
        if role == "assistant" and tcs:
            expected_ids = [tc["id"] for tc in tcs]
            seen_ids: list[str] = []
            j = i + 1
            while j < len(messages) and messages[j].get("role") == "tool":
                seen_ids.append(messages[j]["tool_call_id"])
                j += 1
            assert seen_ids == expected_ids, (
                f"Mismatched tool_call pairing at {i}: expected {expected_ids}, got {seen_ids}"
            )
            i = j
        else:
            i += 1


class _MemoryFakeSession:
    """In-memory POSIX fake `Session` supporting `write_file`, `exec`, and `log`."""

    def __init__(
        self,
        *,
        time_left_sec: float | None = 3600.0,
        probe_payload: dict[str, Any] | None = None,
        fail_writes: bool = False,
    ) -> None:
        self.workdir = "/app"
        self.mcp_servers: list[dict[str, Any]] = []
        self.files: dict[str, str] = {}
        self.logs: list[str] = []
        self.exec_calls: list[str] = []
        self._time_left = time_left_sec
        self._probe_payload = probe_payload
        self._fail_writes = fail_writes
        self.estimated_cost_usd = 0.0

    def time_left(self) -> float | None:
        return self._time_left

    async def write_file(
        self, path: str, data: bytes | bytearray | str, append: bool = False
    ) -> int:
        if self._fail_writes:
            raise OSError("simulated disk write failure")
        txt = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else str(data)
        if append and path in self.files:
            self.files[path] += txt
        else:
            self.files[path] = txt
        return len(self.files[path].encode("utf-8"))

    async def exec(self, command: str, timeout_sec: int = 30) -> dict[str, Any]:
        self.exec_calls.append(command)
        if self._probe_payload is not None:
            return {"exit_code": 0, "output": json.dumps(self._probe_payload)}
        return {"exit_code": 0, "output": json.dumps({"exists": False})}

    async def log(self, message: str) -> None:
        self.logs.append(message)


def _sample_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "bash",
                "description": "Run shell command",
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
            },
        }
    ]


@pytest.mark.asyncio
async def test_f22_stage1_transparent_folding_preserves_assistant_prose_and_skips_llm() -> None:
    bash_raw = "exit_code=0\n" + "\n".join(
        f"row_{i:03d}: pressure = {120.5 + i * 0.1:.1f} kPa, flow = 450 GPM, detail=ABCDEFGH"
        for i in range(260)
    )
    read_raw = "SPEC SECTION 23 64 00\n" + ("Chiller COP >= 6.20 kW/kW at 44 degF.\n" * 240)
    already_offloaded = (
        "exit_code=0\n"
        + ("line summary = 15.0 kW\n" * 220)
        + "\n[Full output saved to /tmp/_vanguard/logs/bash_0007.log]\n"
    )
    plan_prose_1 = (
        "PLAN STEP 1 (DO NOT FORGET): Verify N+1 redundancy for chillers CH-1..CH-4 "
        "and keep branch pressure drop <= 18.0 psi per Rev C addendum."
    )
    plan_prose_2 = (
        "PLAN STEP 2: Run discrete MILP optimizer after checking pump curve NPSHr."
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Immutable system prompt"},
        {"role": "user", "content": "Solve central cooling plant sizing."},
        {
            "role": "assistant",
            "content": plan_prose_1,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "python3 scan.py"}'}},
                {"id": "c2", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "/app/specs/chiller_spec.txt", "offset": 1, "limit": 250}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": bash_raw},
        {"role": "tool", "tool_call_id": "c2", "content": read_raw},
        {
            "role": "assistant",
            "content": plan_prose_2,
            "tool_calls": [
                {"id": "c3", "type": "function", "function": {"name": "bash", "arguments": '{"command": "python3 big_dump.py"}'}},
                {"id": "c4", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "/tmp/_vanguard/input_tiles/tile_01.png"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c3", "content": already_offloaded},
        {
            "role": "tool",
            "tool_call_id": "c4",
            "content": [
                {"type": "text", "text": "tile_01 preview"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 8000}},
            ],
        },
        {
            "role": "assistant",
            "content": "Recent active turn writing output.",
            "tool_calls": [
                {"id": "c5", "type": "function", "function": {"name": "bash", "arguments": '{"command": "python3 gen.py"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c5", "content": "exit_code=0\nWrote /app/output/report.md"},
    ]
    original_snapshot = copy.deepcopy(messages)

    llm_calls: list[dict[str, Any]] = []

    class _NoCallClient:
        context_window = 1_000_000
        output_ceiling = 65_536

        async def complete(self, msgs: list[dict[str, Any]], **kwargs: Any) -> Any:
            llm_calls.append({"messages": msgs, **kwargs})
            raise AssertionError("Stage 1 should have satisfied low_watermark without LLM call!")

    session = _MemoryFakeSession(
        probe_payload={
            "exists": True,
            "files": [
                ["corpus_triage.json", 4096],
                ["design_state.json", 8192],
                ["generate_deliverables.py", 16384],
                ["requirements_register.json", 6144],
            ],
            "dirs": {"extracted": 12, "logs": 3, "memory": 2},
            "req": {"passed": 2, "total": 3, "open_ids": ["REQ-03"]},
        }
    )

    compactor = ContextCompactor(
        _NoCallClient(),
        session=session,
        compact_at_tokens=10_000,
        keep_recent_groups=1,
        low_watermark_ratio=0.65,
    )
    tools = _sample_tools()
    assert estimate_tokens(messages, tools) > 8_000

    rebuilt = await compactor.compact(messages, tools=tools, force=False)

    assert messages == original_snapshot, "Caller messages were mutated in place!"
    assert llm_calls == [], "LLM summarization must NOT run when Stage 1 meets low_watermark"
    assert compactor.last_compacted is True
    assert compactor.last_compaction_mode == "stage1_transparent"
    assert compactor.last_collapsed_tools == 4
    assert compactor.last_after_tokens < compactor.last_before_tokens
    assert rebuilt[0] == messages[0]
    _assert_valid_tool_pairing(rebuilt)

    # Every assistant reasoning/plan prose message stayed 100% verbatim!
    assistant_texts = [m["content"] for m in rebuilt if m.get("role") == "assistant"]
    assert plan_prose_1 in assistant_texts
    assert plan_prose_2 in assistant_texts

    # Lossless disk files: bash_raw offloaded, read_file & bash_0007.log reused (NOT duplicated)
    tool_logs = sorted(p for p in session.files if p.startswith("/tmp/_vanguard/logs/tool_"))
    assert tool_logs == ["/tmp/_vanguard/logs/tool_0001_bash.log"]
    assert session.files["/tmp/_vanguard/logs/tool_0001_bash.log"] == bash_raw

    by_cid = {m["tool_call_id"]: m["content"] for m in rebuilt if m.get("role") == "tool"}
    assert TRANSPARENT_MARKER in by_cid["c1"]
    assert "/tmp/_vanguard/logs/tool_0001_bash.log" in by_cid["c1"]
    assert "/app/specs/chiller_spec.txt" in by_cid["c2"]
    assert "/tmp/_vanguard/logs/bash_0007.log" in by_cid["c3"]
    assert all(b.get("type") == "text" for b in by_cid["c4"])
    assert "tile_01.png" in by_cid["c4"][1]["text"]
    # Recent tail turn stays completely untouched
    assert by_cid["c5"] == "exit_code=0\nWrote /app/output/report.md"

    # Full pre-compaction archive + cumulative working memory written
    arch_path = "/tmp/_vanguard/memory/archive_01.md"
    wm_path = "/tmp/_vanguard/memory/working_memory.md"
    assert compactor.last_archive_path == arch_path
    assert compactor.last_working_memory_path == wm_path
    assert "row_150:" in session.files[arch_path]
    assert "A" * 500 not in session.files[arch_path]  # base64 omitted cleanly
    assert "inline image omitted" in session.files[arch_path]
    assert "## Checkpoint #01" in session.files[wm_path]

    # Live scratch memory index injected at atomic boundary
    index_msgs = [
        m for m in rebuilt
        if m.get("role") == "user" and TRANSPARENT_INDEX_HEADER in str(m.get("content") or "")
    ]
    assert len(index_msgs) == 1
    idx_txt = index_msgs[0]["content"]
    assert "2/3 passed; open IDs: REQ-03" in idx_txt
    assert "design_state.json (8 KB)" in idx_txt
    assert "extracted/ (12)" in idx_txt
    assert arch_path in idx_txt

    # Idempotency check: folding the already-folded history folds 0 items
    _, folded_again, saved_again = collapse_old_tool_outputs(rebuilt, cut=len(rebuilt) - 2)
    assert folded_again == 0
    assert saved_again == 0


@pytest.mark.asyncio
async def test_f22_fallthrough_and_f23_prefix_replay_uses_unmodified_messages() -> None:
    huge_assistant_prose = "Detailed derivation step: stress = 24.5 ksi. " * 450
    big_tool_out = "exit_code=0\n" + ("log line 42.0 kN\n" * 200)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Static sys"},
        {"role": "user", "content": "Run structural frame audit."},
        {
            "role": "assistant",
            "content": huge_assistant_prose,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "echo hi"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": big_tool_out},
        {
            "role": "assistant",
            "content": "Recent turn.",
            "tool_calls": [
                {"id": "c2", "type": "function", "function": {"name": "bash", "arguments": '{"command": "ls"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c2", "content": "ok"},
    ]

    captured: list[dict[str, Any]] = []

    class _ReplayClient:
        context_window = 1_000_000
        output_ceiling = 32_000

        async def complete(self, msgs: list[dict[str, Any]], **kwargs: Any) -> Any:
            captured.append({"messages": copy.deepcopy(msgs), **kwargs})
            return types.SimpleNamespace(
                visible_text="Summarized derivation at 24.5 ksi.",
                finish_reason="stop",
            )

    session = _MemoryFakeSession()
    tools = _sample_tools()
    compactor = ContextCompactor(
        _ReplayClient(),
        session=session,
        compact_at_tokens=4_000,  # low_watermark = 2600; huge_assistant_prose alone exceeds it!
        keep_recent_groups=1,
        low_watermark_ratio=0.65,
    )

    out = await compactor.compact(messages, tools=tools, force=False)

    assert compactor.last_compacted is True
    assert compactor.last_compaction_mode == "stage2_prefix_replay"
    assert len(captured) == 1
    assert captured[0]["tools"] == tools
    assert captured[0]["tool_choice"] == "none"
    assert captured[0]["enable_cache"] is True

    # Crucial KV-cache invariant: Stage 2 received UNMODIFIED messages[:cut]!
    sent_tool = next(m for m in captured[0]["messages"] if m.get("role") == "tool")
    assert sent_tool["content"] == big_tool_out
    assert TRANSPARENT_MARKER not in sent_tool["content"]

    # No wasted per-tool offload files on Stage 2 path; full archive exists!
    assert not any(p.startswith("/tmp/_vanguard/logs/tool_") for p in session.files)
    assert "/tmp/_vanguard/memory/archive_01.md" in session.files
    assert "/tmp/_vanguard/memory/archive_01.md" in out[1]["content"]
    assert "[External Scratch Memory Index — Lossless Recovery]" in out[1]["content"]
    _assert_valid_tool_pairing(out)


@pytest.mark.asyncio
async def test_f23_prefix_replay_fallback_on_400_empty_and_no_fallback_on_overflow() -> None:
    base_msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "Static sys"},
        {"role": "user", "content": "Check beam."},
        {
            "role": "assistant",
            "content": "Checking.",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "echo 1"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "M = 120 kip"},
        {"role": "assistant", "content": "Next step."},
    ]
    tools = _sample_tools()

    class _FakeBadRequest(openai.BadRequestError):
        def __init__(self, message: str) -> None:
            Exception.__init__(self, message)

    # (a) HTTP 400 BadRequestError -> retries with legacy tools=None
    calls_400: list[dict[str, Any]] = []

    class _Client400:
        context_window = 100_000
        output_ceiling = 16_000

        async def complete(self, msgs: list[dict[str, Any]], **kwargs: Any) -> Any:
            calls_400.append(kwargs)
            if len(calls_400) == 1:
                raise _FakeBadRequest("tool_choice none unsupported")
            return types.SimpleNamespace(visible_text="Legacy fallback ok.", finish_reason="stop")

    c1 = ContextCompactor(_Client400(), session=_MemoryFakeSession(), keep_recent_groups=1)
    r1 = await c1.compact(base_msgs, tools=tools, force=False)
    assert c1.last_compaction_mode == "stage2_legacy_fallback"
    assert len(calls_400) == 2
    assert calls_400[0]["tool_choice"] == "none" and calls_400[0]["enable_cache"] is True
    assert calls_400[1]["tools"] is None and calls_400[1]["tool_choice"] is None and calls_400[1]["enable_cache"] is False
    assert "Legacy fallback ok." in r1[1]["content"]

    # (b) Empty visible_text -> retries with legacy tools=None
    calls_empty: list[dict[str, Any]] = []

    class _ClientEmpty:
        context_window = 100_000
        output_ceiling = 16_000

        async def complete(self, msgs: list[dict[str, Any]], **kwargs: Any) -> Any:
            calls_empty.append(kwargs)
            if len(calls_empty) == 1:
                return types.SimpleNamespace(visible_text="   ", finish_reason="stop")
            return types.SimpleNamespace(visible_text="Recovered summary.", finish_reason="stop")

    c2 = ContextCompactor(_ClientEmpty(), session=_MemoryFakeSession(), keep_recent_groups=1)
    r2 = await c2.compact(base_msgs, tools=tools, force=False)
    assert c2.last_compaction_mode == "stage2_legacy_fallback"
    assert len(calls_empty) == 2
    assert "Recovered summary." in r2[1]["content"]

    # (c) ContextOverflowError -> must NOT waste a second 400 retry!
    calls_ovf: list[dict[str, Any]] = []

    class _ClientOvf:
        context_window = 100_000
        output_ceiling = 16_000

        async def complete(self, msgs: list[dict[str, Any]], **kwargs: Any) -> Any:
            calls_ovf.append(kwargs)
            raise ContextOverflowError("prompt exceeds context limit")

    c3 = ContextCompactor(_ClientOvf(), session=_MemoryFakeSession(), keep_recent_groups=1)
    r3 = await c3.compact(base_msgs, tools=tools, force=True)
    assert len(calls_ovf) == 1
    assert c3.last_compacted is True
    assert c3.last_compaction_mode == "deterministic_fallback"
    assert "[Deterministic State Ledger]" in r3[1]["content"]


def test_f24_workspace_index_probe_script_is_valid_python_and_returns_json() -> None:
    ast.parse(_WORKSPACE_INDEX_PROBE_PY)
    proc = subprocess.run(
        [sys.executable, "-c", _WORKSPACE_INDEX_PROBE_PY],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    parsed = json.loads(proc.stdout.strip().splitlines()[-1])
    assert isinstance(parsed, dict)
    assert "exists" in parsed and "files" in parsed and "dirs" in parsed and "req" in parsed


@pytest.mark.asyncio
async def test_f24_negative_deadline_skips_disk_io_and_exec() -> None:
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "step 1"},
        {"role": "assistant", "content": "step 2"},
    ]

    class _NeverClient:
        context_window = 100_000
        output_ceiling = 16_000

        async def complete(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("Must not call LLM on negative deadline")

    session = _MemoryFakeSession()
    compactor = ContextCompactor(_NeverClient(), session=session, keep_recent_groups=1)
    out = await compactor.compact(msgs, tools=_sample_tools(), force=True, deadline_sec=-5.0)
    assert compactor.last_compacted is True
    assert compactor.last_compaction_mode == "deterministic_tight_deadline"
    assert session.files == {}
    assert session.exec_calls == []
    assert "[Deterministic State Ledger]" in out[1]["content"]


@pytest.mark.asyncio
async def test_f24_mcp_supervisor_offloads_oversized_text_and_resource_losslessly() -> None:
    big_text = "ROW_START\n" + ("cell=123.45 kW | " * 2600) + "\nROW_END_UNIQUE_TOKEN"
    assert len(big_text) > CALL_MAX_TEXT_CHARS

    class _FakeMCPClient:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        async def call_tool(self, raw_name: str, args_dict: dict[str, Any]) -> dict[str, Any]:
            return self._payload

    fake_client_text = _FakeMCPClient(
        {"content": [{"type": "text", "text": big_text}], "isError": False}
    )
    session = _MemoryFakeSession()
    sup = MCPSupervisor(session)
    rec = _ToolRecord(
        qual_name="world__excel_read_sheet",
        server_name="world",
        raw_name="excel_read_sheet",
        app_prefix="excel",
        namespace="excel",
        op_kind="detail",
        description="Read excel sheet",
        input_schema={"type": "object", "properties": {}},
        read_only=True,
        client=fake_client_text,  # type: ignore[arg-type]
    )
    sup.tools[rec.qual_name] = rec
    sup.clients["world"] = fake_client_text  # type: ignore[assignment]

    out = await sup.mcp_call("world__excel_read_sheet", {})
    assert isinstance(out, str)
    expected_log = "/tmp/_vanguard/logs/mcp_0001_world__excel_read_sheet.log"
    assert expected_log in session.files
    assert session.files[expected_log] == big_text
    assert "chars clipped" in out
    assert f"saved losslessly to {expected_log}" in out
    assert "ROW_END_UNIQUE_TOKEN" in out

    # Oversized resource payload is also preserved beyond CALL_MAX_TEXT_CHARS on disk
    big_res = {"sheet": "A1", "blob": "Z" * (CALL_MAX_TEXT_CHARS + 5000)}
    fake_client_res = _FakeMCPClient(
        {"content": [{"type": "resource", "resource": big_res}], "isError": False}
    )
    rec.client = fake_client_res  # type: ignore[assignment]
    sup.clients["world"] = fake_client_res  # type: ignore[assignment]
    out_res = await sup.mcp_call("world__excel_read_sheet", {})
    assert isinstance(out_res, str)
    expected_log2 = "/tmp/_vanguard/logs/mcp_0002_world__excel_read_sheet.log"
    assert expected_log2 in session.files
    assert len(session.files[expected_log2]) > CALL_MAX_TEXT_CHARS + 5000
    assert f"saved losslessly to {expected_log2}" in out_res

    # Disk write failure gracefully degrades to standard clipped note without raising
    sup_fail = MCPSupervisor(_MemoryFakeSession(fail_writes=True))
    rec_fail = _ToolRecord(
        qual_name="world__excel_read_sheet",
        server_name="world",
        raw_name="excel_read_sheet",
        app_prefix="excel",
        namespace="excel",
        op_kind="detail",
        description="Read excel sheet",
        input_schema={"type": "object", "properties": {}},
        read_only=True,
        client=fake_client_text,  # type: ignore[arg-type]
    )
    sup_fail.tools[rec_fail.qual_name] = rec_fail
    sup_fail.clients["world"] = fake_client_text  # type: ignore[assignment]
    out_fail = await sup_fail.mcp_call("world__excel_read_sheet", {})
    assert isinstance(out_fail, str)
    assert "chars clipped ...]" in out_fail
    assert "saved losslessly" not in out_fail


@pytest.mark.asyncio
async def test_f23_agent_loop_compaction_resets_stale_last_prompt_tokens_and_logs() -> None:
    session = _MemoryFakeSession()
    fake_client = types.SimpleNamespace(
        context_window=1_000_000,
        output_ceiling=65_536,
        last_prompt_tokens=180_000,
    )
    compactor = ContextCompactor(
        fake_client,
        session=session,
        doom_detector=DoomLoopDetector(),
        compact_at_tokens=10_000,
        keep_recent_groups=1,
        low_watermark_ratio=0.65,
    )

    loop_stub = object.__new__(VanguardAgent)
    loop_stub.session = session
    loop_stub.model_client = fake_client
    loop_stub.compactor = compactor

    big_out = "exit_code=0\n" + ("beam M = 250 kN\n" * 1600)
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "design"},
        {
            "role": "assistant",
            "content": "Checking beam moments carefully.",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "python3 m.py"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": big_out},
        {"role": "assistant", "content": "Latest step."},
    ]
    tools = _sample_tools()
    # Set reported prompt tokens just slightly above estimate so Stage 1 clears low_watermark
    before_est = estimate_tokens(msgs, tools)
    fake_client.last_prompt_tokens = before_est + 500

    compacted = await loop_stub._run_compaction_with_telemetry(
        msgs, tools=tools, force=False, reserve_sec=60.0, reason="threshold"
    )
    assert compactor.last_compacted is True
    assert compactor.last_compaction_mode == "stage1_transparent"
    assert fake_client.last_prompt_tokens == compactor.last_after_tokens
    assert fake_client.last_prompt_tokens < compactor.threshold_tokens()
    assert not compactor.should_compact(
        compacted, tools=tools, reported_prompt_tokens=fake_client.last_prompt_tokens
    )
    assert any(
        "mode=stage1_transparent" in line and "archive=/tmp/_vanguard/memory/archive_01.md" in line
        for line in session.logs
    )


@pytest.mark.asyncio
async def test_inf01_run_container_audit_uses_short_write_file_command() -> None:
    from vanguard.container_audit import CONTAINER_AUDIT_SCRIPT, run_container_audit

    written: dict[str, str] = {}
    commands: list[str] = []

    async def fake_write(path: str, data: str, append: bool = False) -> int:
        written[path] = data
        return len(data.encode("utf-8"))

    async def fake_exec(cmd: str, timeout_sec: float = 90.0) -> dict[str, Any]:
        commands.append(cmd)
        return {"exit_code": 0, "output": json.dumps({"ok": True, "files": []})}

    rep = await run_container_audit(
        fake_exec,
        "/workspace",
        render_visuals=False,
        write_file_fn=fake_write,
    )
    assert rep.ok is True
    assert written["/tmp/_vanguard/_vanguard_audit_runner.py"] == CONTAINER_AUDIT_SCRIPT
    assert "/tmp/_vanguard/_vanguard_audit_cfg.json" in written
    assert len(commands) == 1
    assert len(commands[0]) < 200, f"Expected tiny command via write_file RPC, got {len(commands[0])} chars"


def test_inf02_toolkit_index_markdown_lists_all_four_modules_and_version_210() -> None:
    import vanguard
    from vanguard.agent_loop import _build_toolkit_index_markdown

    assert vanguard.__version__ == "2.1.0"
    md = _build_toolkit_index_markdown()
    for fname in ("eng_toolkit.py", "eng_standards_50.py", "ooxml_verifier.py", "drawing_tiler.py"):
        assert f"## `{fname}`" in md
    assert "`audit_ifc_3d_clashes`" in md
    assert "`verify_pump_npsh_and_bep`" in md
    assert "`evaluate_and_inject_xlsx_file`" in md
    assert "`render_pdf_page_tiles_streaming`" in md
    assert "toolkit_registry.py search" in md
    assert len(md) < 14_000, f"TOOLKIT_INDEX.md should fit in one 14k read_file, got {len(md)}"


@pytest.mark.asyncio
async def test_f25_stage1_scales_savings_by_reported_ratio_and_prefers_stage1_near_cap() -> None:
    # Simulate Loop 1 (seismic-diaphragm-shear): char estimate ~9k while API reported ~17k
    # (1.8x tokenizer inflation). Scaled Stage 1 savings should avoid paid Stage 2!
    big_out = "exit_code=0\n" + ("wall shear V = 48.2 kip, chord = 12.5 kip\n" * 650)
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "check diaphragm"},
        {
            "role": "assistant",
            "content": "Checking diaphragm shear capacity across zones.",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "python3 s.py"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": big_out},
        {"role": "assistant", "content": "Latest step."},
    ]

    class _NoCall:
        context_window = 1_000_000
        output_ceiling = 65_536

        async def complete(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("Paid Stage 2 must not trigger when scaled Stage 1 suffices!")

    tools = _sample_tools()
    before_est = estimate_tokens(msgs, tools)
    comp = ContextCompactor(
        _NoCall(),
        session=_MemoryFakeSession(),
        compact_at_tokens=int(before_est * 1.65),
        keep_recent_groups=1,
        low_watermark_ratio=0.65,
    )
    out = await comp.compact(
        msgs, tools=tools, force=False, reported_prompt_tokens=int(before_est * 1.80)
    )
    assert comp.last_compacted is True
    assert comp.last_compaction_mode == "stage1_transparent"
    _assert_valid_tool_pairing(out)

    # Also test `prefer_stage1_only=True` when assistant prose prevents hitting low_watermark
    msgs_prose = copy.deepcopy(msgs)
    msgs_prose[2]["content"] = "Long derivation " * 700
    comp2 = ContextCompactor(
        _NoCall(),
        session=_MemoryFakeSession(),
        compact_at_tokens=4_000,
        keep_recent_groups=1,
        low_watermark_ratio=0.65,
    )
    out2 = await comp2.compact(
        msgs_prose, tools=tools, force=False, prefer_stage1_only=True
    )
    assert comp2.last_compacted is True
    assert comp2.last_compaction_mode == "stage1_transparent"
    _assert_valid_tool_pairing(out2)


@pytest.mark.asyncio
async def test_f26_runner_already_deployed_skips_113kb_rewrite() -> None:
    from vanguard.container_audit import run_container_audit

    writes: list[str] = []

    async def fake_write(path: str, data: str, append: bool = False) -> int:
        writes.append(path)
        return len(data)

    async def fake_exec(cmd: str, timeout_sec: float = 90.0) -> dict[str, Any]:
        return {"exit_code": 0, "output": json.dumps({"ok": True, "files": []})}

    rep = await run_container_audit(
        fake_exec,
        "/workspace",
        render_visuals=False,
        write_file_fn=fake_write,
        runner_already_deployed=True,
    )
    assert rep.ok is True
    assert writes == ["/tmp/_vanguard/_vanguard_audit_cfg.json"]


def test_f27_gate1_flags_json_nan_dup_keys_and_xlsx_external_links(tmp_path: Path) -> None:
    import zipfile
    from vanguard.container_audit import audit_directory_local

    out_dir = tmp_path / "output"
    out_dir.mkdir()
    # Non-RFC NaN and duplicate key in JSON deliverable
    (out_dir / "design_record.json").write_text(
        '{"load_kw": 120.0, "load_kw": 125.0, "margin": NaN, "chemical_orders": []}',
        encoding="utf-8",
    )
    # Valid openpyxl XLSX + offline-breaking xl/externalLinks/externalLink1.xml
    import openpyxl

    xlsx_p = out_dir / "calc.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Item"
    ws["B1"] = "Value"
    ws["A2"] = "Load"
    ws["B2"] = 120.0
    wb.save(xlsx_p)
    with zipfile.ZipFile(xlsx_p, "a") as zf:
        zf.writestr("xl/externalLinks/externalLink1.xml", '<?xml version="1.0"?><externalLink/>')

    rep = audit_directory_local([str(out_dir)], render_visuals=False)
    warns = "\n".join(rep.warnings)
    crits = "\n".join(rep.critical_errors)
    assert "[JSON_NONSTANDARD_CONSTANT]" in warns
    assert "[JSON_DUPLICATE_KEY]" in warns
    assert "[JSON_EMPTY_FIELD]" in warns
    assert "[XLSX_EXTERNAL_LINK]" in crits


def test_f28_gate1_soft_warns_when_calc_xlsx_has_zero_formulas(tmp_path: Path) -> None:
    import openpyxl
    from vanguard.container_audit import audit_directory_local

    out_dir = tmp_path / "output"
    out_dir.mkdir()
    # Hardcoded calculation workbook (>= 8 rows, 0 formulas) -> soft warning, NOT hard error
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Item", "Value"])
    for i in range(1, 10):
        ws.append([f"Row{i}", i * 10.0])
    wb.save(out_dir / "CT_CALC_ANNEX.xlsx")

    # Register workbook with 0 formulas -> MUST NOT trigger [XLSX_NO_FORMULAS]
    wb_reg = openpyxl.Workbook()
    ws_r = wb_reg.active
    ws_r.append(["id", "requirement"])
    for i in range(1, 25):
        ws_r.append([f"R{i:02d}", f"Meet code limit {i} kPa"])
    wb_reg.save(out_dir / "constraint_register.xlsx")

    rep = audit_directory_local([str(out_dir)], render_visuals=False)
    warns = "\n".join(rep.warnings)
    crits = "\n".join(rep.critical_errors)
    assert "[XLSX_NO_FORMULAS]" in warns
    assert "CT_CALC_ANNEX.xlsx" in warns
    assert "constraint_register.xlsx" not in warns
    assert "[XLSX_NO_FORMULAS]" not in crits

    # Workbook with a live formula -> no [XLSX_NO_FORMULAS] warning
    ws["B11"] = "=SUM(B2:B10)"
    wb.save(out_dir / "CT_CALC_ANNEX.xlsx")
    rep2 = audit_directory_local([str(out_dir)], render_visuals=False)
    assert "[XLSX_NO_FORMULAS]" not in "\n".join(rep2.warnings)


def test_f29_total_input_image_cap_constant_and_prompt_sync() -> None:
    from vanguard.agent_loop import MAX_INPUT_TILE_READS, MAX_TOTAL_INPUT_IMAGE_READS
    from vanguard.prompts import STATIC_SYSTEM_PROMPT

    assert MAX_TOTAL_INPUT_IMAGE_READS == 24
    assert MAX_TOTAL_INPUT_IMAGE_READS > MAX_INPUT_TILE_READS
    assert "UNLIMITED `read_file` vision reads" not in STATIC_SYSTEM_PROMPT
    assert "MAX_TOTAL_INPUT_IMAGE_READS = 24" in STATIC_SYSTEM_PROMPT



