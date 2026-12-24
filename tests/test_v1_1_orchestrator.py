# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Unit and async integration tests for PLE-Vanguard v1.1.0 orchestrator upgrades.

Covers:
1. Package version (`1.1.0`), `submission.yaml` Pareto env configuration, LF-only
   line-ending hygiene, and static token-0 prompt rules (LRFD `1.0W` vs ASD `0.6W`
   lock, universal `G=1` `min_margin >= 0` gate, World MCP action completeness).
2. `estimate_call_cost_usd` (`intro` vs `standard` `ARGON_PRICING_TIER`, >200k
   context cliff, `gemini-3.8-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-pro`,
   `claude-opus-5-5`, `glm-5.2`, `gpt-oss-120b`, `gemma-4-26b`, `llama-4-maverick`,
   and `Session.usage` integration).
3. Phase-adaptive `reasoning_effort` (`_select_turn_effort` and live `ModelClient`
   invocation across initial planning, routine exploration, non-zero bash recovery,
   wrap-up synthesis, `ADAPTIVE_EFFORT=0`, and non-Gemini model families).
4. World MCP Action-Completion Gate (one-time `WORLD_MCP_ACTION_AUDIT_NUDGE` when
   `_mutating_mcp_calls == 0` on operational prompts, read-only noun disambiguation,
   recovery via mutating `mcp_call`, and non-blocking pass-through on file-only tasks).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
from typing import Any
import yaml

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import vanguard  # noqa: E402
from vanguard.agent_loop import VanguardAgent, _is_mutating_mcp_tool_name  # noqa: E402
from vanguard.model_client import ModelClient, estimate_call_cost_usd  # noqa: E402
from vanguard.prompts import (  # noqa: E402
    STATIC_SYSTEM_PROMPT,
    WORLD_MCP_ACTION_AUDIT_NUDGE,
    get_static_system_prompt,
)
from vanguard.protocol_bridge import Session  # noqa: E402


# ---------------------------------------------------------------------------
# Minimal In-Memory Session & Stream Test Doubles
# ---------------------------------------------------------------------------


class _MemorySession(Session):
    def __init__(
        self,
        *,
        instruction: str = "Compute beam check.",
        workdir: str = "/workspace",
        time_limit_sec: float | None = 1800.0,
        mcp_servers: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(
            ws=None,
            task={
                "type": "task",
                "protocol": 1,
                "session": "v11_test_sess",
                "instruction": instruction,
                "workdir": workdir,
                "limits": {
                    "agent_timeout_sec": time_limit_sec,
                    "exec_timeout_sec": 120,
                },
                "mcp_servers": mcp_servers or [],
            },
        )
        self.files: dict[str, bytes] = {}
        self.exec_fn: Any = None
        self.http_fn: Any = None
        self.logs: list[str] = []
        self.usage_frames: list[dict[str, Any]] = []

    async def send(self, message: dict[str, Any]) -> None:
        if message.get("type") == "log":
            self.logs.append(str(message.get("text") or ""))
        elif message.get("type") == "usage":
            self.usage_frames.append(message)

    async def request(self, kind: str, **fields: Any) -> dict[str, Any]:
        if kind == "exec":
            if self.exec_fn is not None:
                return await self.exec_fn(fields)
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
                return {"ok": False, "error": f"missing {p}"}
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
        if kind == "http":
            assert self.http_fn is not None
            return await self.http_fn(fields)
        raise AssertionError(f"unexpected request kind: {kind}")


@dataclass
class _Delta:
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    reasoning_content: str | None = None


@dataclass
class _Choice:
    delta: _Delta | None = None
    finish_reason: str | None = None


@dataclass
class _Chunk:
    choices: list[_Choice]
    usage: dict[str, Any] | None = None


class _MockStream:
    def __init__(self, chunks: list[_Chunk]) -> None:
        self._chunks = chunks

    async def __aenter__(self) -> "_MockStream":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for c in self._chunks:
            yield c


def _turn_stream(
    *,
    text: str = "",
    calls: list[tuple[str, dict[str, Any]]] | None = None,
    input_tokens: int = 2_000,
    output_tokens: int = 120,
    cache_read_tokens: int = 1_500,
) -> _MockStream:
    chunks: list[_Chunk] = []
    if text:
        chunks.append(_Chunk(choices=[_Choice(delta=_Delta(content=text))]))
    if calls:
        tc = [
            {
                "index": i,
                "id": f"call_v11_{i + 1}",
                "type": "function",
                "function": {
                    "name": n,
                    "arguments": json.dumps(a, ensure_ascii=False),
                },
            }
            for i, (n, a) in enumerate(calls)
        ]
        chunks.append(_Chunk(choices=[_Choice(delta=_Delta(tool_calls=tc))]))
    fin = "tool_calls" if calls else "stop"
    chunks.append(
        _Chunk(
            choices=[_Choice(delta=_Delta(), finish_reason=fin)],
            usage={
                "prompt_tokens": input_tokens,
                "completion_tokens": output_tokens,
                "prompt_tokens_details": {"cached_tokens": cache_read_tokens},
            },
        )
    )
    return _MockStream(chunks)


class _RecordingOpenAI:
    def __init__(self, responder) -> None:
        self._responder = responder
        self.recorded_kwargs: list[dict[str, Any]] = []
        self.chat = self
        self.completions = self

    async def create(self, **kwargs: Any) -> _MockStream:
        self.recorded_kwargs.append(kwargs)
        return await self._responder(kwargs, len(self.recorded_kwargs))


def _make_mcp_http_handler(
    tools: list[dict[str, Any]],
    executed_calls: list[tuple[str, dict[str, Any]]],
):
    async def _handler(fields: dict[str, Any]) -> dict[str, Any]:
        rpc = json.loads(base64.b64decode(fields["body_b64"]).decode("utf-8"))
        method = rpc.get("method")
        rid = rpc.get("id")
        if method == "initialize":
            body = {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {"protocolVersion": "2025-06-18"},
            }
            return {
                "ok": True,
                "status": 200,
                "headers": {"Mcp-Session-Id": "mcp-v11-1"},
                "body_b64": base64.b64encode(json.dumps(body).encode("utf-8")).decode("ascii"),
                "truncated": False,
            }
        if method == "notifications/initialized":
            return {
                "ok": True,
                "status": 202,
                "headers": {},
                "body_b64": "",
                "truncated": False,
            }
        if method == "tools/list":
            body = {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}
            return {
                "ok": True,
                "status": 200,
                "headers": {},
                "body_b64": base64.b64encode(json.dumps(body).encode("utf-8")).decode("ascii"),
                "truncated": False,
            }
        if method == "tools/call":
            params = rpc.get("params") or {}
            tname = str(params.get("name") or "")
            targs = dict(params.get("arguments") or {})
            executed_calls.append((tname, targs))
            body = {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "content": [{"type": "text", "text": f"ok:{tname}"}],
                    "isError": False,
                },
            }
            return {
                "ok": True,
                "status": 200,
                "headers": {},
                "body_b64": base64.b64encode(json.dumps(body).encode("utf-8")).decode("ascii"),
                "truncated": False,
            }
        return {"ok": True, "status": 400, "headers": {}, "body_b64": "", "truncated": False}

    return _handler


# ---------------------------------------------------------------------------
# 1. Version, Submission Config, Static Prompt & Hygiene Tests
# ---------------------------------------------------------------------------


def test_v1_1_version_submission_yaml_and_static_prompt_invariants() -> None:
    assert vanguard.__version__ == "2.1.0"
    assert vanguard.estimate_call_cost_usd is estimate_call_cost_usd

    sub = yaml.safe_load((REPO_ROOT / "submission.yaml").read_text(encoding="utf-8"))
    assert sub["name"] == "ple-vanguard"
    assert sub["model_api"] in {
        "google-cloud/gemini-4-argon",
        "google-cloud/gemini-4-neon",
        "google-cloud/gemini-4-carbon",
    }
    assert sub["env"] == {
        "MAX_OUTPUT_TOKENS": "auto",
        "COMPACT_AT_TOKENS": "165000",
        "VERIFY_MAX_ROUNDS": "2",
        "MAX_AGENT_TURNS": "140",
        "WRAP_UP_TOOL_TURNS": "10",
        "MAX_TASK_COST_USD": "20.00",
        "MAX_TASK_TOTAL_TOKENS": "88000000",
        "ARGON_PRICING_TIER": "standard",
        "FINISH_MARGIN_SEC": "240",
        "ADAPTIVE_EFFORT": "0",
    }

    # Verify token-0 static prompt byte invariance and new v1.1 universal PE rules
    assert get_static_system_prompt() is STATIC_SYSTEM_PROMPT
    assert "1.2D + 1.0W + L + 0.5Lr" in STATIC_SYSTEM_PROMPT
    assert "0.6W" in STATIC_SYSTEM_PROMPT
    assert "sum(F) = 0" in STATIC_SYSTEM_PROMPT and "sum(M) = 0" in STATIC_SYSTEM_PROMPT
    assert "assert min_margin >= 0" in STATIC_SYSTEM_PROMPT
    assert "/tmp/_vanguard/eng_toolkit.py" in STATIC_SYSTEM_PROMPT
    assert "close a case, open a work package" in STATIC_SYSTEM_PROMPT
    assert "WORLD MCP ACTION-COMPLETION VERIFICATION CHECK" in WORLD_MCP_ACTION_AUDIT_NUDGE

    # Ensure zero CRLF across all owned orchestrator files
    for rel in (
        "src/vanguard/__init__.py",
        "src/vanguard/model_client.py",
        "src/vanguard/agent_loop.py",
        "src/vanguard/prompts.py",
        "submission.yaml",
        "tests/test_v1_1_orchestrator.py",
    ):
        raw = (REPO_ROOT / rel).read_bytes()
        assert b"\r\n" not in raw, f"CRLF contamination found in {rel}"
        assert re.search(rb"\bpilot_[0-9]+\b|\btask_[0-9]{3,}\b", raw) is None


# ---------------------------------------------------------------------------
# 2. Cost Accounting (`intro` vs `standard` Argon + Full Model Matrix)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_estimate_call_cost_usd_argon_tiers_and_all_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Default Nov-30 introductory pricing ($2.00 uncached / $0.10 cached / $10.00 out)
    monkeypatch.delenv("ARGON_PRICING_TIER", raising=False)
    # 100k input (60k cached, 40k uncached) + 10k output:
    # 40k * $2/1M ($0.08) + 60k * $0.10/1M ($0.006) + 10k * $10/1M ($0.10) = $0.186
    c_intro = estimate_call_cost_usd("gemini-4-argon", 100_000, 10_000, 60_000)
    assert c_intro == pytest.approx(0.186, abs=1e-9)

    # >200k context cliff (2x) in intro tier: 250k cached ($0.20/1M) + 10k out ($20/1M) = $0.25
    c_intro_250k = estimate_call_cost_usd("gemini-4-argon", 250_000, 10_000, 250_000)
    assert c_intro_250k == pytest.approx(0.25, abs=1e-9)

    # 2. Standard pricing tier ($4.00 uncached / $0.20 cached / $20.00 out)
    monkeypatch.setenv("ARGON_PRICING_TIER", "standard")
    c_std = estimate_call_cost_usd("google-cloud/gemini-4-argon", 100_000, 10_000, 60_000)
    assert c_std == pytest.approx(0.372, abs=1e-9)

    # Session.usage() must reflect live ARGON_PRICING_TIER automatically
    sess = _MemorySession()
    await sess.usage("gemini-4-argon", 100_000, 10_000, 60_000)
    assert sess.estimated_cost_usd == pytest.approx(0.372, abs=1e-9)

    monkeypatch.setenv("ARGON_PRICING_TIER", "intro")
    await sess.usage("gemini-4-argon", 100_000, 10_000, 60_000)
    assert sess.estimated_cost_usd == pytest.approx(0.372 + 0.186, abs=1e-9)

    # 3. Other Google AI Studio / PLE models (#761530 fixed Pareto rates)
    # gemini-3.8-flash: $1.50 / $0.15 / $7.50 per 1M
    assert estimate_call_cost_usd("gemini-3.8-flash", 100_000, 20_000, 40_000) == pytest.approx(
        (60_000 * 1.50 + 40_000 * 0.15 + 20_000 * 7.50) / 1_000_000.0,
        abs=1e-9,
    )
    # gemini-3.5-flash-lite: $0.10 / $0.01 / $0.40 per 1M
    assert estimate_call_cost_usd("gemini-3.5-flash-lite", 100_000, 50_000, 50_000) == pytest.approx(
        (50_000 * 0.10 + 50_000 * 0.01 + 50_000 * 0.40) / 1_000_000.0,
        abs=1e-9,
    )
    # gemini-3.1-pro: $2.00 / $0.20 / $12.00 per 1M (<=200k)
    assert estimate_call_cost_usd("gemini-3.1-pro", 100_000, 10_000, 80_000) == pytest.approx(
        (20_000 * 2.00 + 80_000 * 0.20 + 10_000 * 12.00) / 1_000_000.0,
        abs=1e-9,
    )
    # claude-opus-5-5 (#761530: $4.00 / $0.20 / $20.00), glm-5.2, gpt-oss-120b, gemma-4-26b, llama-4-maverick
    assert estimate_call_cost_usd("claude-opus-5-5", 100_000, 10_000, 50_000) == pytest.approx(
        (50_000 * 4.00 + 50_000 * 0.20 + 10_000 * 20.00) / 1_000_000.0,
        abs=1e-9,
    )
    assert estimate_call_cost_usd("glm-5.2", 100_000, 10_000, 0) == pytest.approx(
        (100_000 * 1.40 + 10_000 * 4.40) / 1_000_000.0, abs=1e-9
    )
    assert estimate_call_cost_usd("gpt-oss-120b", 100_000, 10_000, 0) == pytest.approx(
        (100_000 * 0.09 + 10_000 * 0.36) / 1_000_000.0, abs=1e-9
    )
    assert estimate_call_cost_usd("gemma-4-26b", 100_000, 10_000, 0) == pytest.approx(
        (100_000 * 0.15 + 10_000 * 0.60) / 1_000_000.0, abs=1e-9
    )
    assert estimate_call_cost_usd("llama-4-maverick", 100_000, 10_000, 0) == pytest.approx(
        (100_000 * 0.35 + 10_000 * 1.15) / 1_000_000.0, abs=1e-9
    )


# ---------------------------------------------------------------------------
# 3. Phase-Adaptive `reasoning_effort` (`_select_turn_effort` & E2E Loop)
# ---------------------------------------------------------------------------


def test_select_turn_effort_gemini_claude_and_env_toggle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sess = _MemorySession()

    # 1. Gemini with ADAPTIVE_EFFORT="1" (default)
    monkeypatch.setenv("ADAPTIVE_EFFORT", "1")
    mc_gemini = ModelClient(
        model_name="gemini-4-argon",
        model_api="google-cloud/gemini-4-argon",
        session=sess,
    )
    agent = VanguardAgent(
        sess,
        model_client=mc_gemini,
        max_turns=64,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    assert agent.adaptive_effort is True
    assert agent._select_turn_effort(1) == "high"
    assert agent._select_turn_effort(2) == "high"
    assert agent._select_turn_effort(3) == "medium"
    assert agent._select_turn_effort(15) == "medium"

    # Escalation triggers: _needs_high_effort_next, wrap-up, final turn, committed summary
    agent._needs_high_effort_next = True
    assert agent._select_turn_effort(4) == "high"
    agent._needs_high_effort_next = False
    assert agent._select_turn_effort(4) == "medium"
    assert agent._select_turn_effort(4, is_wrap_up=True) == "high"
    assert agent._select_turn_effort(64) == "high"
    agent._pending_committed_summary = "Candidate summary ready."
    assert agent._select_turn_effort(5) == "high"

    # 2. ADAPTIVE_EFFORT="0" / "false" disables adaptation -> returns None
    monkeypatch.setenv("ADAPTIVE_EFFORT", "false")
    agent_disabled = VanguardAgent(
        sess,
        model_client=mc_gemini,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    assert agent_disabled.adaptive_effort is False
    assert agent_disabled._select_turn_effort(1) is None
    assert agent_disabled._select_turn_effort(5) is None

    # 3. Non-Gemini families (Claude, Gemma) always return None so defaults stay intact
    monkeypatch.setenv("ADAPTIVE_EFFORT", "1")
    mc_claude = ModelClient(model_name="claude-opus-5-5", session=sess)
    agent_claude = VanguardAgent(
        sess,
        model_client=mc_claude,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    assert agent_claude._select_turn_effort(1) is None
    assert agent_claude._select_turn_effort(4) is None
    assert mc_claude.build_chat_kwargs([{"role": "user", "content": "hi"}])[
        "reasoning_effort"
    ] == "max"

    mc_gemma = ModelClient(model_name="gemma-4-26b", session=sess)
    agent_gemma = VanguardAgent(
        sess,
        model_client=mc_gemma,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    assert agent_gemma._select_turn_effort(1) is None
    assert (
        "reasoning_effort"
        not in mc_gemma.build_chat_kwargs([{"role": "user", "content": "hi"}])
    )


@pytest.mark.asyncio
async def test_phase_adaptive_effort_across_turns_and_nonzero_bash_recovery() -> None:
    sess = _MemorySession(instruction="Solve truss reactions and write output.")
    sess.files["/workspace/input.txt"] = b"Span = 36 ft\n"

    async def exec_handler(fields: dict[str, Any]) -> dict[str, Any]:
        cmd = fields["command"]
        if "fail_step" in cmd:
            return {
                "ok": True,
                "exit_code": 1,
                "output": "Traceback: AssertionError min_margin < 0\n",
                "truncated": False,
                "timed_out": False,
            }
        return {
            "ok": True,
            "exit_code": 0,
            "output": "[G=1 VERIFIED: min_margin >= 0.0]\n",
            "truncated": False,
            "timed_out": False,
        }

    sess.exec_fn = exec_handler

    async def responder(_kwargs: dict[str, Any], call_no: int) -> _MockStream:
        if call_no == 1:
            # Turn 1 (<=2): high
            return _turn_stream(calls=[("read_file", {"path": "input.txt"})])
        if call_no == 2:
            # Turn 2 (<=2): high
            return _turn_stream(calls=[("bash", {"command": "python3 ok_step.py"})])
        if call_no == 3:
            # Turn 3 (>2, clean): medium -> triggers non-zero bash exit!
            return _turn_stream(calls=[("bash", {"command": "python3 fail_step.py"})])
        if call_no == 4:
            # Turn 4 (after non-zero bash): escalates to high -> clean recovery!
            return _turn_stream(calls=[("bash", {"command": "python3 fix_step.py"})])
        # Turn 5 (>2, after clean Turn 4): back to medium -> concludes
        return _turn_stream(text="Verified truss reaction R = 18.0 kips.")

    fake_openai = _RecordingOpenAI(responder)
    mc = ModelClient(
        model_name="gemini-4-argon",
        model_api="google-cloud/gemini-4-argon",
        session=sess,
        client=fake_openai,
    )
    agent = VanguardAgent(
        sess,
        model_client=mc,
        adaptive_effort=True,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
        verify_max_rounds=0,
    )
    ans = await agent.run()
    assert "18.0 kips" in ans

    efforts = [kw.get("reasoning_effort") for kw in fake_openai.recorded_kwargs]
    assert efforts == ["high", "high", "medium", "high", "medium"]


# ---------------------------------------------------------------------------
# 4. World MCP Action-Completion Gate Tests
# ---------------------------------------------------------------------------


def test_mutating_mcp_verb_detection_handles_read_only_nouns() -> None:
    # True mutating MCP action tools
    for mut_name in (
        "send_email",
        "mail_reply_thread",
        "chat_post_message",
        "tracker_create_ticket",
        "plane_open_work_package",
        "cases_close_item",
        "tracker_update_status",
        "submittal_submit_form",
        "docs_write_memo",
        "sheets_edit_row",
        "review_approve_drawing",
        "review_reject_submittal",
        "tracker_assign_owner",
        "workflow_transition_state",
        "api_patch_record",
        "storage_put_blob",
        "tracker_delete_draft",
        "db_insert_row",
        "calendar_add_event",
        "field_record_inspection",
        "scada_log_event",
        "permits_issue_notice",
        "calendar_schedule_meeting",
    ):
        assert _is_mutating_mcp_tool_name(mut_name) is True, f"Expected mutating: {mut_name}"

    # Read-only tools (even when containing noun tokens like `issue`, `log`, `record`)
    for ro_name in (
        "mail_list_messages",
        "mail_get_thread",
        "tracker_get_issue",
        "tracker_list_issues",
        "audit_read_log",
        "db_get_record",
        "plane_search_work_packages",
    ):
        assert _is_mutating_mcp_tool_name(ro_name) is False, f"Expected read-only: {ro_name}"


@pytest.mark.asyncio
async def test_world_mcp_action_completion_gate_nudges_once_and_escalates_effort() -> None:
    mcp_tools = [
        {
            "name": "tracker_get_issue",
            "description": "Read tracker issue details.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
        },
        {
            "name": "tracker_close_case",
            "description": "Close an engineering review case.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
        },
        {
            "name": "mail_reply_email",
            "description": "Reply to an engineering review email.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "body": {"type": "string"}}},
        },
    ]
    executed_mcp: list[tuple[str, dict[str, Any]]] = []
    sess = _MemorySession(
        instruction=(
            "Review feeder memo, reply to the reviewer email, open a work package "
            "if needed, and close the case."
        ),
        time_limit_sec=1800.0,
        mcp_servers=[{"name": "world", "url": "http://127.0.0.1:8080/mcp/"}],
    )
    sess.http_fn = _make_mcp_http_handler(mcp_tools, executed_mcp)

    async def responder(kwargs: dict[str, Any], call_no: int) -> _MockStream:
        msgs = kwargs["messages"]
        if call_no == 1:
            # Turn 1: read-only MCP call (`tracker_get_issue` must NOT count as mutating!)
            return _turn_stream(
                calls=[("world__tracker_get_issue", {"id": "CASE-77"})]
            )
        if call_no == 2:
            return _turn_stream(
                calls=[
                    ("write_file", {"path": "/workspace/output/memo.md", "content": "# OK\n"})
                ]
            )
        if call_no == 3:
            # Turn 3 (effort == "medium"): agent tries to finish prematurely with 0 mutating MCP calls!
            return _turn_stream(
                calls=[
                    (
                        "commit_final_summary",
                        {"summary": "Memo written; ready to finish."},
                    )
                ]
            )
        if call_no == 4:
            # Gate MUST have injected WORLD_MCP_ACTION_AUDIT_NUDGE and escalated effort to "high"!
            assert "WORLD MCP ACTION-COMPLETION VERIFICATION CHECK" in str(
                msgs[-1]["content"]
            )
            return _turn_stream(
                calls=[
                    (
                        "world__mail_reply_email",
                        {"id": "MSG-9", "body": "Feeder verified compliant."},
                    ),
                    ("world__tracker_close_case", {"id": "CASE-77"}),
                ]
            )
        if call_no == 5:
            return _turn_stream(
                calls=[
                    (
                        "commit_final_summary",
                        {
                            "summary": "Wrote /workspace/output/memo.md, replied to MSG-9, and closed CASE-77."
                        },
                    )
                ]
            )
        raise AssertionError("Should have completed cleanly on call 5")

    fake_openai = _RecordingOpenAI(responder)
    mc = ModelClient(
        model_name="gemini-4-argon",
        model_api="google-cloud/gemini-4-argon",
        session=sess,
        client=fake_openai,
    )
    agent = VanguardAgent(
        sess,
        model_client=mc,
        adaptive_effort=True,
        enable_baseline_snapshot=False,
        enable_auto_audit=True,
        verify_max_rounds=0,
    )
    final_msg = await agent.run()

    assert "closed CASE-77" in final_msg
    assert agent._mcp_action_gate_checked is True
    assert agent._mutating_mcp_calls == 2
    assert [name for name, _ in executed_mcp] == [
        "tracker_get_issue",
        "mail_reply_email",
        "tracker_close_case",
    ]
    # Turn 1: high, Turn 2: high, Turn 3: medium, Turn 4 (after MCP action gate nudge): high, Turn 5: medium
    assert [kw.get("reasoning_effort") for kw in fake_openai.recorded_kwargs] == [
        "high",
        "high",
        "medium",
        "high",
        "medium",
    ]


@pytest.mark.asyncio
async def test_world_mcp_action_gate_allows_second_pass_when_file_only() -> None:
    """Confirms the MCP action gate is strictly 1-time and never traps file-only tasks."""
    mcp_tools = [
        {
            "name": "tracker_get_issue",
            "description": "Read ticket details.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
        }
    ]
    executed_mcp: list[tuple[str, dict[str, Any]]] = []
    sess = _MemorySession(
        instruction="Read ticket ENG-12 for background context and write /workspace/output/calc.md.",
        time_limit_sec=1800.0,
        mcp_servers=[{"name": "world", "url": "http://127.0.0.1:8080/mcp/"}],
    )
    sess.http_fn = _make_mcp_http_handler(mcp_tools, executed_mcp)

    async def responder(kwargs: dict[str, Any], call_no: int) -> _MockStream:
        if call_no == 1:
            return _turn_stream(text="Initial draft without MCP mutation.")
        # Call 2: receives 1-time nudge, confirms file-only completion -> exits immediately!
        assert "WORLD MCP ACTION-COMPLETION VERIFICATION CHECK" in str(
            kwargs["messages"][-1]["content"]
        )
        return _turn_stream(text="Confirmed ticket ENG-12 was read-only context; calc complete.")

    fake_openai = _RecordingOpenAI(responder)
    mc = ModelClient(
        model_name="gemini-4-argon",
        model_api="google-cloud/gemini-4-argon",
        session=sess,
        client=fake_openai,
    )
    agent = VanguardAgent(
        sess,
        model_client=mc,
        enable_baseline_snapshot=False,
        enable_auto_audit=True,
        verify_max_rounds=0,
    )
    out = await agent.run()
    assert "read-only context; calc complete" in out
    assert len(fake_openai.recorded_kwargs) == 2


def test_gemma_profile_preseeds_65k_context_window_and_proactive_compaction() -> None:
    """Verifies Gemma 4 pre-seeds 65,536 context window so ContextCompactor triggers at 56,320 (<65,536), while Gemini 4 Carbon stays untouched."""
    sess_gemma = _MemorySession(instruction="Solve task.", time_limit_sec=1800.0)
    mc_gemma = ModelClient(
        model_name="gemma-4-26b",
        model_api="google-cloud/gemma-4-26b",
        max_output_tokens=65536,
        session=sess_gemma,
        client=_RecordingOpenAI(lambda kw, n: _turn_stream(text="ok")),
    )
    agent_gemma = VanguardAgent(sess_gemma, model_client=mc_gemma)
    assert mc_gemma.output_ceiling == 8192
    assert mc_gemma.context_window == 65536
    assert agent_gemma.compactor.threshold_tokens() == 56320

    sess_carbon = _MemorySession(instruction="Solve task.", time_limit_sec=1800.0)
    mc_carbon = ModelClient(
        model_name="gemini-4-carbon",
        model_api="google-cloud/gemini-4-carbon",
        max_output_tokens=65536,
        session=sess_carbon,
        client=_RecordingOpenAI(lambda kw, n: _turn_stream(text="ok")),
    )
    agent_carbon = VanguardAgent(sess_carbon, model_client=mc_carbon)
    assert mc_carbon.output_ceiling == 65536
    assert mc_carbon.context_window is None
    assert agent_carbon.adaptive_effort is False
    assert agent_carbon._select_turn_effort(1) is None
    assert agent_carbon._select_turn_effort(3) is None
    assert mc_carbon.effort == "high"
    agent_carbon_adaptive = VanguardAgent(
        sess_carbon, model_client=mc_carbon, adaptive_effort=True
    )
    assert agent_carbon_adaptive._select_turn_effort(1) == "high"
    assert agent_carbon_adaptive._select_turn_effort(3) == "medium"
