# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Comprehensive unit tests for PLE-Vanguard core transport, model, MCP, and context."""

from __future__ import annotations

import asyncio
import base64
import copy
import json
from pathlib import Path
import sys
import time
import types
from typing import Any

import httpx2 as httpx
import openai
import pytest
from websockets.asyncio.client import connect as ws_connect

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from vanguard.context_compactor import (  # noqa: E402
    ContextCompactor,
    DoomLoopDetector,
    atomic_turn_groups,
    estimate_tokens,
    extract_deterministic_facts,
    merge_adjacent_users,
    shrink_unread_tool_outputs,
    snap_atomic_cut,
)
from vanguard.mcp_supervisor import (  # noqa: E402
    MCPClient,
    MCPError,
    MCPSupervisor,
)
from vanguard.model_client import (  # noqa: E402
    ModelClient,
    OutOfTimeError,
    StreamCutError,
    apply_cache_control,
    detect_profile,
    merge_thinking_blocks,
    sanitize_tool_schemas,
    signed,
)
from vanguard.protocol_bridge import (  # noqa: E402
    MAX_IN_FLIGHT,
    Cancelled,
    Session,
    TaskError,
    WorkspaceTools,
    encode_frame,
    serve_forever,
)


# ---------------------------------------------------------------------------
# Helpers & Mock Fixtures
# ---------------------------------------------------------------------------


class FakeInMemorySession(Session):
    """In-memory `Session` test double for fast `WorkspaceTools` & `MCPClient` tests."""

    def __init__(
        self,
        *,
        workdir: str = "/app",
        time_limit_sec: float | None = 600.0,
        mcp_servers: list[dict[str, Any]] | None = None,
    ) -> None:
        task = {
            "type": "task",
            "protocol": 1,
            "session": "test_sess_001",
            "instruction": "Compute beam deflection and verify deliverables.",
            "workdir": workdir,
            "limits": {
                "agent_timeout_sec": time_limit_sec,
                "exec_timeout_sec": 600,
                "max_output_bytes": 100_000,
                "max_write_bytes": 10_000_000,
            },
            "mcp_servers": mcp_servers or [],
        }
        super().__init__(ws=None, task=task)
        self.files: dict[str, bytes] = {}
        self.exec_handler: Any = None
        self.http_handler: Any = None
        self.last_exec_timeout: int | None = None
        self.http_calls: list[dict[str, Any]] = []
        self.logs: list[str] = []
        self.usage_records: list[dict[str, Any]] = []

    async def send(self, message: dict[str, Any]) -> None:
        mtype = message.get("type")
        if mtype == "log":
            self.logs.append(message["text"])
        elif mtype == "usage":
            self.usage_records.append(message)

    async def request(self, kind: str, **fields: Any) -> dict[str, Any]:
        # Validate framing identically to production
        encode_frame(
            {
                "type": kind,
                "id": "1",
                **{k: v for k, v in fields.items() if v is not None},
            }
        )
        async with self._in_flight:
            if self.cancelled.is_set():
                raise Cancelled("cancelled")
            if kind == "exec":
                self.last_exec_timeout = fields["timeout_sec"]
                if self.exec_handler:
                    return await self.exec_handler(fields)
                return {
                    "type": "result",
                    "id": "1",
                    "ok": True,
                    "exit_code": 0,
                    "output": "ok\n",
                    "truncated": False,
                    "timed_out": False,
                }
            if kind == "read_file":
                p = fields["path"]
                if p not in self.files:
                    return {"ok": False, "error": f"file not found: {p}"}
                raw = self.files[p]
                return {
                    "ok": True,
                    "content_b64": base64.b64encode(raw).decode("ascii"),
                    "size": len(raw),
                    "truncated": False,
                }
            if kind == "write_file":
                p = fields["path"]
                chunk = base64.b64decode(fields["content_b64"])
                if fields.get("append") and p in self.files:
                    self.files[p] = self.files[p] + chunk
                else:
                    self.files[p] = chunk
                return {"ok": True, "size": len(self.files[p])}
            if kind == "http":
                self.http_calls.append(fields)
                if self.http_handler is None:
                    return {"ok": False, "error": "no http_handler configured"}
                resp = await self.http_handler(fields)
                return {
                    "ok": True,
                    "status": resp.get("status", 200),
                    "headers": resp.get("headers", {}),
                    "body_b64": base64.b64encode(
                        resp.get("body", b"")
                    ).decode("ascii"),
                    "truncated": resp.get("truncated", False),
                }
            raise AssertionError(f"unexpected request kind {kind}")


class MockAsyncStream:
    """Async stream mock tracking `entered` and `closed` lifecycle states."""

    def __init__(
        self,
        chunks: list[Any],
        *,
        hang_after: int | None = None,
    ) -> None:
        self._chunks = list(chunks)
        self._hang_after = hang_after
        self.entered = False
        self.closed = False

    async def __aenter__(self) -> "MockAsyncStream":
        self.entered = True
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for idx, ch in enumerate(self._chunks):
            if self._hang_after is not None and idx >= self._hang_after:
                await asyncio.sleep(30.0)
            yield ch
        if self._hang_after is not None and len(self._chunks) <= self._hang_after:
            await asyncio.sleep(30.0)


def _make_chunk(
    *,
    content: str | None = None,
    finish_reason: str | None = None,
    tool_calls: list[Any] | None = None,
    delta_extra: dict[str, Any] | None = None,
    usage: Any = None,
) -> Any:
    delta = types.SimpleNamespace(
        content=content,
        reasoning_content=None,
        reasoning=None,
        tool_calls=tool_calls,
        model_extra=delta_extra or {},
    )
    choices = (
        [types.SimpleNamespace(delta=delta, finish_reason=finish_reason)]
        if (content is not None or finish_reason is not None or tool_calls is not None or delta_extra)
        else []
    )
    return types.SimpleNamespace(choices=choices, usage=usage)


def _make_tc_delta(
    *,
    index: int | None = 0,
    call_id: str | None = None,
    name: str | None = None,
    arguments: str | None = None,
    call_extra: dict[str, Any] | None = None,
    fn_extra: dict[str, Any] | None = None,
) -> Any:
    fn = types.SimpleNamespace(
        name=name,
        arguments=arguments,
        model_extra=fn_extra or {},
    )
    return types.SimpleNamespace(
        index=index,
        id=call_id,
        type="function",
        function=fn,
        model_extra=call_extra or {},
    )


def _api_status_error(status: int, message: str) -> openai.APIStatusError:
    req = httpx.Request("POST", "http://127.0.0.1:4000/v1/chat/completions")
    resp = httpx.Response(
        status,
        request=req,
        json={"error": {"message": message}},
    )
    return openai.APIStatusError(message, response=resp, body={"error": {"message": message}})


def _assert_valid_tool_pairing(messages: list[dict[str, Any]]) -> None:
    """Asserts zero orphaned `'tool'` messages and zero unclosed `tool_calls`."""
    idx = 0
    n = len(messages)
    while idx < n:
        msg = messages[idx]
        role = msg["role"]
        assert role != "tool", f"Orphaned 'tool' message at index {idx}: {msg}"
        if role == "assistant" and msg.get("tool_calls"):
            expected_ids = [c["id"] for c in msg["tool_calls"]]
            idx += 1
            actual_ids: list[str] = []
            while idx < n and messages[idx]["role"] == "tool":
                actual_ids.append(messages[idx]["tool_call_id"])
                idx += 1
            assert actual_ids == expected_ids, (
                f"Mismatched tool responses: expected {expected_ids}, got {actual_ids}"
            )
        else:
            idx += 1


# ---------------------------------------------------------------------------
# 1. protocol_bridge.py Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_websocket_lifecycle_max_in_flight_and_utf8_framing() -> None:
    stop_event = asyncio.Event()
    port_holder: dict[str, int] = {}

    # Find an ephemeral port first
    probe = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = probe.sockets[0].getsockname()[1]
    probe.close()
    await probe.wait_closed()
    port_holder["port"] = port

    async def handler(session: Session) -> str:
        assert session.MAX_IN_FLIGHT == 6
        assert session.workdir == "/app"
        assert session.time_limit_sec == 120.0
        assert session.time_left() is not None and session.time_left() <= 120.0

        # Fire 12 concurrent exec calls; evaluator side asserts <= 6 in flight!
        results = await asyncio.gather(
            *[
                session.exec(f"echo 構造計算_{i}_ΔV=480V", timeout_sec=30)
                for i in range(12)
            ]
        )
        assert len(results) == 12
        await session.usage("claude-opus-5-5", 1000, 250, 800)
        await session.log("日本語ログ出力完了")
        session.verified_final_message = "検証済み最終レポート: /app/report.pdf"
        session.draft_final_message = "一時的なツール作業メモ"
        assert session.effective_final_message == "検証済み最終レポート: /app/report.pdf"
        assert session.effective_final_message() == "検証済み最終レポート: /app/report.pdf"
        return "transient narration that should not override verified_final_message"

    server_task = asyncio.create_task(
        serve_forever(handler, host="127.0.0.1", port=port, stop_event=stop_event)
    )
    await asyncio.sleep(0.1)

    in_flight_now = 0
    peak_in_flight = 0
    raw_frames_seen: list[str] = []

    try:
        async with ws_connect(
            f"ws://127.0.0.1:{port}", max_size=16 * 1024 * 1024, ping_interval=None
        ) as client_ws:
            await client_ws.send(
                json.dumps(
                    {
                        "type": "task",
                        "protocol": 1,
                        "session": "ws_test_1",
                        "instruction": "日本語タスク指示書",
                        "workdir": "/app",
                        "limits": {"agent_timeout_sec": 120, "exec_timeout_sec": 300},
                        "mcp_servers": [],
                    },
                    ensure_ascii=False,
                )
            )

            done_msg: dict[str, Any] | None = None
            pending_replies: set[asyncio.Task[None]] = set()

            async def _reply_exec(msg_obj: dict[str, Any]) -> None:
                nonlocal in_flight_now, peak_in_flight
                in_flight_now += 1
                peak_in_flight = max(peak_in_flight, in_flight_now)
                await asyncio.sleep(0.04)
                in_flight_now -= 1
                await client_ws.send(
                    json.dumps(
                        {
                            "type": "result",
                            "id": msg_obj["id"],
                            "ok": True,
                            "exit_code": 0,
                            "output": msg_obj["command"],
                            "truncated": False,
                            "timed_out": False,
                        },
                        ensure_ascii=False,
                    )
                )

            while True:
                raw = await asyncio.wait_for(client_ws.recv(), timeout=5.0)
                assert isinstance(raw, str)
                raw_frames_seen.append(raw)
                msg = json.loads(raw)
                if msg["type"] == "exec":
                    # Non-ASCII UTF-8 characters must NOT be \uXXXX-escaped!
                    assert "構造計算_" in raw
                    t = asyncio.create_task(_reply_exec(msg))
                    pending_replies.add(t)
                    t.add_done_callback(pending_replies.discard)
                elif msg["type"] == "done":
                    done_msg = msg
                    break

            if pending_replies:
                await asyncio.gather(*pending_replies)

            assert peak_in_flight <= MAX_IN_FLIGHT == 6
            assert peak_in_flight >= 2
            assert done_msg is not None
            assert done_msg["final_message"] == "検証済み最終レポート: /app/report.pdf"
    finally:
        stop_event.set()
        await asyncio.wait_for(server_task, timeout=3.0)


@pytest.mark.asyncio
async def test_websocket_cancel_unwinds_under_8s_and_preserves_verified() -> None:
    stop_event = asyncio.Event()
    probe = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = probe.sockets[0].getsockname()[1]
    probe.close()
    await probe.wait_closed()

    entered_hang = asyncio.Event()

    async def stubborn_handler(session: Session) -> str:
        session.verified_final_message = "VERIFIED DELIVERABLE AT /app/out/design.xlsx"
        session.draft_final_message = "running slow post-check..."
        entered_hang.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            # Even if handler delays slightly on cancel, server unwinds < 7.5s
            await asyncio.sleep(0.2)
            raise
        return "never reached"

    server_task = asyncio.create_task(
        serve_forever(
            stubborn_handler, host="127.0.0.1", port=port, stop_event=stop_event
        )
    )
    await asyncio.sleep(0.1)

    try:
        async with ws_connect(
            f"ws://127.0.0.1:{port}", max_size=16 * 1024 * 1024, ping_interval=None
        ) as client_ws:
            await client_ws.send(
                json.dumps(
                    {
                        "type": "task",
                        "protocol": 1,
                        "instruction": "Long calculation",
                        "workdir": "/app",
                        "limits": {"agent_timeout_sec": 60},
                    }
                )
            )
            await asyncio.wait_for(entered_hang.wait(), timeout=2.0)

            t0 = time.monotonic()
            await client_ws.send(
                json.dumps({"type": "cancel", "reason": "timeout"})
            )
            reply_raw = await asyncio.wait_for(client_ws.recv(), timeout=8.0)
            elapsed = time.monotonic() - t0

            reply = json.loads(reply_raw)
            assert reply["type"] == "done"
            assert (
                reply["final_message"]
                == "VERIFIED DELIVERABLE AT /app/out/design.xlsx"
            )
            assert elapsed < 7.8, f"Cancel unwind took {elapsed:.2f}s (>= 8s!)"
    finally:
        stop_event.set()
        await asyncio.wait_for(server_task, timeout=3.0)


def test_encode_frame_utf8_byte_limit() -> None:
    # Large Japanese text: 3M chars = 9 MB in UTF-8 (fits in 16 MiB with ensure_ascii=False,
    # whereas ensure_ascii=True would inflate to 18 MB and fail!)
    jp_msg = {"type": "log", "text": "あ" * 3_000_000}
    encoded = encode_frame(jp_msg)
    assert "あ" in encoded
    assert len(encoded.encode("utf-8")) <= 16 * 1024 * 1024

    # Over 16 MiB UTF-8 must raise TaskError
    too_big = {"type": "exec", "id": "9", "command": "x" * (16 * 1024 * 1024 + 100)}
    with pytest.raises(TaskError):
        encode_frame(too_big)


@pytest.mark.asyncio
async def test_workspace_tools_paging_images_binary_crlf_and_bash_offload() -> None:
    sess = FakeInMemorySession(workdir="/app/project", time_limit_sec=300.0)
    tools = WorkspaceTools(sess)

    # 1. Path resolution
    assert tools.resolve_path("sub/spec.md") == "/app/project/sub/spec.md"
    assert tools.resolve_path("/filesystem/out.json") == "/filesystem/out.json"

    # 2. Text write + 1-based line paging
    many_lines = "\n".join(f"row_{i} = {i * 10} kN" for i in range(1, 121))
    await tools.write_file("calcs.txt", many_lines)
    page1 = await tools.read_file("calcs.txt", offset=1, limit=25)
    assert isinstance(page1, str)
    assert "L1: row_1 = 10 kN" in page1
    assert "L25: row_25 = 250 kN" in page1
    assert "L26:" not in page1
    assert "Showing lines 1-25 of 120" in page1

    page2 = await tools.read_file("calcs.txt", offset=26, limit=25)
    assert isinstance(page2, str)
    assert "L26: row_26 = 260 kN" in page2
    assert "Showing lines 26-50 of 120" in page2

    # 3. Multimodal PNG image read (<= 5 MiB)
    fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 32
    sess.files["/app/project/plot.png"] = fake_png
    img_res = await tools.read_file("plot.png")
    assert isinstance(img_res, list) and len(img_res) == 2
    assert img_res[0]["type"] == "text"
    assert img_res[1]["type"] == "image_url"
    assert img_res[1]["image_url"]["url"].startswith("data:image/png;base64,")

    # JPEG / WEBP detection
    sess.files["/app/project/photo.jpg"] = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    jpg_res = await tools.read_file("photo.jpg")
    assert isinstance(jpg_res, list)
    assert jpg_res[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")

    sess.files["/app/project/diagram.webp"] = b"RIFF\x24\x00\x00\x00WEBPVP8 "
    webp_res = await tools.read_file("diagram.webp")
    assert isinstance(webp_res, list)
    assert webp_res[1]["image_url"]["url"].startswith("data:image/webp;base64,")

    # 4. Binary file detection (both late NUL byte past 8KB and non-UTF8 control stream)
    sess.files["/app/project/late_nul.bin"] = b"A" * 12_000 + b"\x00\x01\x02"
    bin_res1 = await tools.read_file("late_nul.bin")
    assert isinstance(bin_res1, str) and "binary file" in bin_res1.lower()

    sess.files["/app/project/compressed.bin"] = bytes(
        (i % 250) + 1 for i in range(4096)
    )
    bin_res2 = await tools.read_file("compressed.bin")
    assert isinstance(bin_res2, str) and "binary file" in bin_res2.lower()

    # 5. CRLF-normalized edit_file fallback + non-UTF8 safety
    sess.files["/app/project/win_script.py"] = (
        b"def load():\r\n    factor = 1.25\r\n    return factor\r\n"
    )
    edit_res = await tools.edit_file(
        "win_script.py",
        old_text="def load():\n    factor = 1.25",
        new_text="def load():\n    factor = 1.50",
    )
    assert "Replaced 1 occurrence" in edit_res
    assert (
        sess.files["/app/project/win_script.py"]
        == b"def load():\r\n    factor = 1.50\r\n    return factor\r\n"
    )

    # 6. Bash timeout clamping before finish_margin + flags + >35k offload
    huge_stdout = "\n".join(f"step_{i:04d}: residual=1.23e-4" for i in range(2000))

    async def fake_exec(fields: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "exit_code": 124,
            "output": huge_stdout,
            "timed_out": True,
            "truncated": True,
        }

    sess.exec_handler = fake_exec
    bash_out = await tools.bash("python3 sim.py", timeout_sec=500, finish_margin=240.0)
    # 300s limit - 240s finish_margin = <= 60s clamped timeout
    assert sess.last_exec_timeout is not None and sess.last_exec_timeout <= 60
    assert "[TIMED OUT]" in bash_out
    assert "[OUTPUT TRUNCATED BY EVALUATOR AT 100KB]" in bash_out
    assert "/tmp/_vanguard/logs/bash_0001.log" in bash_out
    assert "/tmp/_vanguard/logs/bash_0001.log" in sess.files
    assert sess.files["/tmp/_vanguard/logs/bash_0001.log"].decode("utf-8") == huge_stdout


# ---------------------------------------------------------------------------
# 2. model_client.py Tests
# ---------------------------------------------------------------------------


def test_model_profiles_claude_gemini_and_others() -> None:
    # Claude Opus 5.5: strict drop_params, max effort, forced tool_choice coerced to auto
    claude = detect_profile("claude-opus-5-5", "google-cloud/claude-opus-5-5")
    assert claude.family == "claude"
    assert claude.strict_drop_params is True
    assert claude.default_effort == "max"
    assert claude.supports_cache_control is True
    assert claude.supports_vision is True

    cleaned_claude = claude.sanitize_params(
        {
            "model": "claude-opus-5-5",
            "temperature": 0.2,
            "top_p": 0.95,
            "top_k": 40,
            "budget_tokens": 16000,
            "thinking": {"type": "disabled"},
            "reasoning_effort": "max",
            "tools": [{"type": "function", "function": {"name": "bash"}}],
            "tool_choice": {"type": "function", "function": {"name": "bash"}},
        }
    )
    for forbidden in ("temperature", "top_p", "top_k", "budget_tokens", "thinking"):
        assert forbidden not in cleaned_claude
    assert cleaned_claude["tool_choice"] == "auto"
    assert cleaned_claude["reasoning_effort"] == "max"

    # Gemini 4 Argon: MAX -> high coercion, no thinkingBudget
    gemini = detect_profile("gemini-4-argon", "google-cloud/gemini-4-argon")
    assert gemini.family == "gemini"
    assert gemini.default_effort == "high"
    assert gemini.normalize_effort("MAX") == "high"
    assert gemini.normalize_effort("max") == "high"
    cleaned_gemini = gemini.sanitize_params(
        {
            "model": "gemini-4-argon",
            "reasoning_effort": "MAX",
            "thinkingBudget": 8192,
            "thinking_budget": 8192,
        }
    )
    assert cleaned_gemini["reasoning_effort"] == "high"
    assert "thinkingBudget" not in cleaned_gemini
    assert "thinking_budget" not in cleaned_gemini

    # GPT-6, GLM, GPT-OSS, Gemma, Llama
    gpt6 = detect_profile("gpt-6-preview")
    assert gpt6.use_responses_api is True and gpt6.default_effort == "max"
    assert detect_profile("glm-5.2").default_effort == "max"
    assert detect_profile("gpt-oss-120b").default_effort == "high"
    assert detect_profile("gemma-4-26b").default_effort is None
    assert detect_profile("llama-4-maverick").default_effort is None


def test_apply_cache_control_immutability_and_empty_none_list_safety() -> None:
    original = [
        {"role": "system", "content": "Static engineering system prompt"},
        {"role": "user", "content": "Solve task"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "bash", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": ""},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Inspect plot"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        },
    ]
    snapshot = copy.deepcopy(original)

    marked = apply_cache_control(original, enabled=True)
    # 1. Input must NEVER be mutated
    assert original == snapshot

    # 2. Breakpoints for len=5 are indices {0, 2, 4}:
    # Index 0 (non-empty str -> list with cache_control)
    assert isinstance(marked[0]["content"], list)
    assert marked[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in marked[0]

    # Index 2 has content=None -> NEVER write cache_control at root or on None!
    assert marked[2]["content"] is None
    assert "cache_control" not in marked[2]

    # Index 3 has content="" -> NEVER write cache_control at root or on ""!
    assert marked[3]["content"] == ""
    assert "cache_control" not in marked[3]

    # Index 4 (non-empty list -> attached to last dict block)
    assert "cache_control" not in marked[4]
    assert "cache_control" not in marked[4]["content"][0]
    assert marked[4]["content"][1]["cache_control"] == {"type": "ephemeral"}


def test_sanitize_tool_schemas_renames_web_search_and_fixes_parameters() -> None:
    raw_tools = [
        {"type": "web_search"},  # Provider-hosted tool -> dropped
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Local corpus search",
                "parameters": {"$schema": "http://json-schema.org/draft-07/schema#"},
            },
        },
    ]
    cleaned = sanitize_tool_schemas(raw_tools)
    assert len(cleaned) == 1
    assert cleaned[0]["function"]["name"] == "mcp_web_search"
    params = cleaned[0]["function"]["parameters"]
    assert params["type"] == "object"
    assert params["properties"] == {}
    assert "$schema" not in params


def test_thinking_blocks_signature_delta_merging() -> None:
    # Case 1: signature arrives as {"signature": "..."} without "type"
    blocks = merge_thinking_blocks(
        [],
        [
            {"type": "thinking", "thinking": "Checking Moment = "},
            {"type": "thinking", "thinking": "120 kNm."},
            {"signature": "sig_final_001"},
        ],
    )
    assert len(blocks) == 1
    assert blocks[0] == {
        "type": "thinking",
        "thinking": "Checking Moment = 120 kNm.",
        "signature": "sig_final_001",
    }
    assert signed(blocks[0]) is True

    # Case 2: signature arrives as {"type": "signature_delta", "signature": "..."}
    # plus an unsigned trailing block that signed() must filter out
    blocks2 = merge_thinking_blocks(
        [],
        [
            {"type": "thinking", "thinking": "Step 1"},
            {"type": "signature_delta", "signature": "sig_partA"},
            {"type": "thinking", "thinking": "Unfinished orphan"},
        ],
    )
    assert len(blocks2) == 2
    kept = [b for b in blocks2 if signed(b)]
    assert kept == [
        {"type": "thinking", "thinking": "Step 1", "signature": "sig_partA"}
    ]


@pytest.mark.asyncio
async def test_model_client_streaming_extra_content_bad_json_and_400_adaptation() -> None:
    calls_made: list[dict[str, Any]] = []
    streams_created: list[MockAsyncStream] = []

    class FakeCompletions:
        async def create(self, **kwargs: Any) -> MockAsyncStream:
            calls_made.append(kwargs)
            call_no = len(calls_made)
            if call_no == 1:
                raise _api_status_error(
                    400, "Unsupported parameter: 'max_completion_tokens' is not supported"
                )
            if call_no == 2:
                # Transient 429 retry
                raise _api_status_error(429, "Rate limit exceeded")

            stream = MockAsyncStream(
                [
                    _make_chunk(
                        delta_extra={
                            "thinking_blocks": [
                                {"type": "thinking", "thinking": "Analyzing load..."}
                            ]
                        },
                        tool_calls=[
                            _make_tc_delta(
                                index=0,
                                call_id="",  # Missing call_id -> must become uuid, not len(messages)
                                name="bash",
                                arguments='{"command": "ls"',  # Malformed truncated JSON!
                                call_extra={
                                    "extra_content": {
                                        "google": {"thought_signature": "TSIG_999"}
                                    }
                                },
                            )
                        ],
                    ),
                    _make_chunk(
                        delta_extra={
                            "thinking_blocks": [
                                {"type": "signature_delta", "signature": "CLAUDE_SIG_1"}
                            ]
                        },
                        tool_calls=[
                            _make_tc_delta(
                                index=0,
                                call_id="",
                                name="bash",
                                arguments="",
                                call_extra={"extra_content": {"google": {}}},
                            )
                        ],
                        finish_reason="tool_calls",
                        usage=types.SimpleNamespace(
                            prompt_tokens=2000,
                            completion_tokens=150,
                            prompt_tokens_details=types.SimpleNamespace(cached_tokens=1500),
                        ),
                    ),
                ]
            )
            streams_created.append(stream)
            return stream

    fake_openai = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=FakeCompletions())
    )
    sess = FakeInMemorySession()
    mc = ModelClient(
        model_name="claude-opus-5-5",
        session=sess,
        client=fake_openai,
        retry_waits=(0.01, 0.02),
    )

    reply = await mc.complete(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "go"}],
        tools=WorkspaceTools.tool_schemas(),
        tool_choice={"type": "function", "function": {"name": "bash"}},
        extra_kwargs={"temperature": 0.7, "top_p": 0.9},
    )

    # Verify parameter adaptation & strict claude stripping
    assert calls_made[0]["tool_choice"] == "auto"
    assert "temperature" not in calls_made[0]
    assert "max_completion_tokens" in calls_made[0]
    assert "max_tokens" in calls_made[1]
    assert streams_created[0].entered is True and streams_created[0].closed is True

    # Verify single merged tool call, preserved thought_signature, uuid call_id, and canonicalized "{}"
    assert len(reply.calls) == 1
    c0 = reply.calls[0]
    assert c0["id"].startswith("call_") and len(c0["id"]) == 17
    assert c0["parse_error"] is not None
    assert c0["arguments"] == "{}"
    assert c0["extra"]["extra_content"]["google"]["thought_signature"] == "TSIG_999"

    msg = reply.to_message()
    assert msg["tool_calls"][0]["function"]["arguments"] == "{}"
    assert msg["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "TSIG_999"
    assert msg["thinking_blocks"] == [
        {"type": "thinking", "thinking": "Analyzing load...", "signature": "CLAUDE_SIG_1"}
    ]
    assert len(sess.usage_records) == 1
    assert sess.usage_records[0]["cache_read_tokens"] == 1500


@pytest.mark.asyncio
async def test_model_client_thinking_exhausted_and_stream_close_on_timeout() -> None:
    hanging_stream = MockAsyncStream(
        [_make_chunk(content="<think>long hidden thought")],
        hang_after=1,
    )

    class HangCompletions:
        async def create(self, **kwargs: Any) -> MockAsyncStream:
            return hanging_stream

    mc_timeout = ModelClient(
        model_name="gemini-4-argon",
        client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=HangCompletions())
        ),
        retry_waits=(),
    )
    with pytest.raises(OutOfTimeError):
        await mc_timeout.complete(
            [{"role": "user", "content": "hi"}], deadline_sec=0.08
        )
    # Stream MUST be closed explicitly on timeout!
    assert hanging_stream.closed is True

    # Verify thinking_exhausted flag when finish_reason == "length" and visible_text is empty
    exhausted_stream = MockAsyncStream(
        [_make_chunk(content="<think>unclosed reasoning...", finish_reason="length")]
    )

    class ExhaustedCompletions:
        async def create(self, **kwargs: Any) -> MockAsyncStream:
            return exhausted_stream

    mc_exh = ModelClient(
        model_name="gemini-4-argon",
        client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=ExhaustedCompletions())
        ),
    )
    rep = await mc_exh.complete([{"role": "user", "content": "solve"}])
    assert rep.thinking_exhausted is True
    assert rep.visible_text == ""
    assert StreamCutError is not None


# ---------------------------------------------------------------------------
# 3. mcp_supervisor.py Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_notify_500_error_null_404_reinit_and_264_tool_catalog() -> None:
    mcp_url = "http://127.0.0.1:8000/mcp/"  # Trailing slash MUST be preserved!
    sess = FakeInMemorySession(
        mcp_servers=[{"name": "world", "url": mcp_url, "transport": "streamable-http"}]
    )

    # Build 264 tools across realistic Archipelago app prefixes + 1 giant 80k-char schema tool
    prefixes = [
        "mail",
        "calendar",
        "tracker",
        "docs",
        "sheets",
        "filesystem",
        "chat",
        "cad",
        "erp",
        "bim",
        "scada",
        "plm",
    ]
    all_264_tools: list[dict[str, Any]] = []
    for i in range(263):
        pfx = prefixes[i % len(prefixes)]
        verb = "send" if i % 3 == 0 else "list"
        all_264_tools.append(
            {
                "name": f"{pfx}_{verb}_item_{i}",
                "description": f"Perform {verb} operation #{i} in {pfx} service.",
                "inputSchema": {
                    "$schema": "http://json-schema.org/draft-07/schema#",
                    "type": "object",
                    "properties": {"item_id": {"type": "string"}},
                    "required": ["item_id"],
                },
            }
        )
    # 264th tool: 85,000-character monster schema!
    huge_props = {
        f"field_{k:03d}": {
            "type": "string",
            "description": "Very verbose engineering parameter specification " * 18,
        }
        for k in range(110)
    }
    all_264_tools.append(
        {
            "name": "cad_export_giant_schema",
            "description": "Export complex CAD assembly with extensive options.",
            "inputSchema": {
                "type": "object",
                "properties": huge_props,
                "required": ["field_000"],
            },
        }
    )
    assert len(all_264_tools) == 264
    assert len(json.dumps(all_264_tools[-1]["inputSchema"])) > 80_000

    state = {
        "fail_first_notify": True,
        "session_gen": 0,
        "expired_once": False,
    }

    async def mcp_router(fields: dict[str, Any]) -> dict[str, Any]:
        # Trailing slash MUST never be stripped!
        assert fields["url"] == mcp_url
        req_headers = {k.lower(): v for k, v in (fields.get("headers") or {}).items()}
        body = json.loads(base64.b64decode(fields["body_b64"]).decode("utf-8"))
        method = body.get("method")
        rid = body.get("id")

        if method == "initialize":
            state["session_gen"] += 1
            sid = f"mcp_sid_{state['session_gen']}"
            return {
                "status": 200,
                "headers": {"Mcp-Session-Id": sid},
                "body": json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "error": None,  # `"error": null` MUST NOT raise!
                        "result": {"protocolVersion": "2025-06-18"},
                    }
                ).encode("utf-8"),
            }

        if method == "notifications/initialized":
            if state["fail_first_notify"]:
                state["fail_first_notify"] = False
                return {"status": 500, "body": b"Internal Server Error on notify"}
            return {"status": 202, "body": b""}

        active_sid = f"mcp_sid_{state['session_gen']}"
        if req_headers.get("mcp-session-id") != active_sid:
            return {"status": 404, "body": b"Session not found"}

        if method == "tools/list":
            cursor = (body.get("params") or {}).get("cursor")
            if cursor is None:
                return {
                    "status": 200,
                    "body": json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": rid,
                            "error": None,
                            "result": {
                                "tools": all_264_tools[:150],
                                "nextCursor": "page_2",
                            },
                        }
                    ).encode("utf-8"),
                }
            # Return duplicate cursor `"page_2"` on page 2 to verify `seen_cursors` breaks loop!
            return {
                "status": 200,
                "body": json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "tools": all_264_tools[150:],
                            "nextCursor": "page_2",
                        },
                    }
                ).encode("utf-8"),
            }

        if method == "tools/call":
            if not state["expired_once"]:
                state["expired_once"] = True
                return {"status": 404, "body": b"Session expired"}

            tname = body["params"]["name"]
            if tname == "mail_send_item_0":
                tiny_png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nstub").decode("ascii")
                return {
                    "status": 200,
                    "body": json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": rid,
                            "error": None,
                            "result": {
                                "content": [
                                    {"type": "text", "text": "Dispatched message."},
                                    {
                                        "type": "image",
                                        "data": tiny_png_b64,
                                        "mimeType": "image/png",
                                    },
                                ],
                                "structuredContent": {"message_id": "MSG-42", "sent": True},
                                "isError": False,
                            },
                        }
                    ).encode("utf-8"),
                }
            return {
                "status": 200,
                "body": json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "content": [{"type": "text", "text": "Listed 3 items"}],
                            "isError": False,
                        },
                    }
                ).encode("utf-8"),
            }

        return {"status": 400, "body": b"unknown method"}

    sess.http_handler = mcp_router

    # Direct MCPClient test: first notify returns HTTP 500 -> MUST raise MCPError!
    direct_client = MCPClient(sess, mcp_url, name="world")
    with pytest.raises(MCPError) as exc_info:
        await direct_client.initialize()
    assert exc_info.value.status_code == 500

    # Reset flag so MCPSupervisor tests startup retry recovery cleanly too
    state["fail_first_notify"] = True
    sup = MCPSupervisor(sess)
    await sup.start_all(retries=3, base_backoff=0.01)

    assert sup.catalog_mode is True
    assert len(sup.tools) == 264
    openai_tools = sup.get_openai_tools()
    assert [t["function"]["name"] for t in openai_tools] == ["mcp_search", "mcp_call"]

    # Directory summary ~300 tokens (< 2000 chars) grouped by server & app_prefix
    dir_summary = sup.directory_summary()
    assert "Server `world` (264 tools):" in dir_summary
    assert "mail (" in dir_summary and "tracker (" in dir_summary
    assert len(dir_summary) < 2000

    # Search word-boundary & exact unprefixed match
    search_mail = sup.mcp_search("mail_send_item_0", limit=5, offset=0)
    assert "Showing 1-" in search_mail and "matching tools" in search_mail
    assert "world__mail_send_item_0" in search_mail
    assert len(search_mail) < 25_000

    # Giant 80k single-tool schema MUST rank #1 and be clipped safely under 25,000 chars!
    search_giant = sup.mcp_search("cad_export_giant_schema", limit=5, offset=0)
    assert "Showing 1-5 of 23 matching tools" in search_giant
    assert search_giant.index("world__cad_export_giant_schema") < search_giant.index("world__cad_list_item_")
    assert len(search_giant) < 25_000

    # Validate non-dict arguments rejection
    bad_args_res = await sup.mcp_call("world__mail_send_item_0", arguments=["bad"])
    assert isinstance(bad_args_res, str) and "error:" in bad_args_res

    # Call with 404 session expiry -> auto re-init + retry succeeds, preserving
    # text + structuredContent + PNG image block, and logging mutation!
    call_res = await sup.mcp_call("mail_send_item_0", arguments={"item_id": "101"})
    assert isinstance(call_res, list) and len(call_res) == 2
    assert "Dispatched message." in call_res[0]["text"]
    assert "[structuredContent]" in call_res[0]["text"]
    assert '"message_id": "MSG-42"' in call_res[0]["text"]
    assert call_res[1]["type"] == "image_url"
    assert len(sup.mutation_log) == 1
    assert sup.mutation_log[0]["raw_tool"] == "mail_send_item_0"

    # Read-only call (`list`) should NOT append to mutation_log
    ro_res = await sup.mcp_call("world__calendar_list_item_1", arguments={"item_id": "1"})
    assert isinstance(ro_res, str) and "Listed 3 items" in ro_res
    assert len(sup.mutation_log) == 1


# ---------------------------------------------------------------------------
# 4. context_compactor.py Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_compactor_parallel_tool_atomic_slicing_and_tight_deadline() -> None:
    # Build conversation where messages[2] has 3 parallel tool_calls (indices 2..5)
    # and messages[6] has 2 parallel tool_calls (indices 6..8)!
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Immutable system prompt"},
        {"role": "user", "content": "Design 480 V feeder to /app/output/feeder.xlsx"},
        {
            "role": "assistant",
            "content": "Checking inputs in parallel.",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "/app/spec.md"}'}},
                {"id": "c2", "type": "function", "function": {"name": "bash", "arguments": '{"command": "ls /app"}'}},
                {"id": "c3", "type": "function", "function": {"name": "mcp_call", "arguments": '{"tool": "world__tracker_update_issue", "arguments": {"id": "7"}}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "Load = 125.5 kW at 480 V"},
        {"role": "tool", "tool_call_id": "c2", "content": "spec.md\ncalcs.py"},
        {"role": "tool", "tool_call_id": "c3", "content": "Updated issue 7"},
        {
            "role": "assistant",
            "content": "Writing deliverable and verifying.",
            "tool_calls": [
                {"id": "c4", "type": "function", "function": {"name": "write_file", "arguments": '{"path": "/app/output/feeder.xlsx", "content": "ok"}'}},
                {"id": "c5", "type": "function", "function": {"name": "bash", "arguments": '{"command": "python3 check.py"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c4", "content": "Wrote /app/output/feeder.xlsx"},
        {"role": "tool", "tool_call_id": "c5", "content": "Voltage drop = 2.1 % PASS"},
    ]

    groups = atomic_turn_groups(messages, start_idx=2)
    assert groups == [(2, 6), (6, 9)]

    # Test snapping at every raw cut = 2, 3, 4, 5: NEVER orphans a "tool" message!
    for raw_cut in (2, 3, 4, 5):
        snapped = snap_atomic_cut(messages, raw_cut, start_idx=2)
        assert snapped in (2, 6)
        _assert_valid_tool_pairing(messages[:snapped])
        _assert_valid_tool_pairing(messages[snapped:])

    # Verify deterministic fact extraction
    facts = extract_deterministic_facts(messages[:6])
    assert "/app/spec.md" in facts["referenced_paths"]
    assert any("125.5 kW" in q for q in facts["quantities"])
    assert any("world__tracker_update_issue" in m for m in facts["mcp_actions"])

    # Verify non-destructive LLM compaction (never mutates original messages!)
    original_copy = copy.deepcopy(messages)
    captured_complete_kwargs: list[dict[str, Any]] = []

    class FakeModelClient:
        context_window = 100_000
        output_ceiling = 16_000

        async def complete(self, msgs: list[dict[str, Any]], **kwargs: Any) -> Any:
            captured_complete_kwargs.append({"messages": msgs, **kwargs})
            return types.SimpleNamespace(
                text="Summary: 125.5 kW at 480 V verified.",
                visible_text="Summary: 125.5 kW at 480 V verified.",
                finish_reason="stop",
            )

    detector = DoomLoopDetector()
    compactor = ContextCompactor(
        FakeModelClient(),
        doom_detector=detector,
        keep_recent_groups=1,
    )

    compacted = await compactor.compact(messages, deadline_sec=45.0)
    assert messages == original_copy, "Compactor mutated caller's messages in place!"
    assert captured_complete_kwargs[0]["tools"] is None
    assert captured_complete_kwargs[0]["tool_choice"] is None
    assert captured_complete_kwargs[0]["enable_cache"] is False
    assert captured_complete_kwargs[0]["deadline_sec"] == 45.0

    # messages[0] stays 100% static; adjacent user messages merged; zero orphaned tools!
    assert compacted[0] == messages[0]
    for i in range(len(compacted) - 1):
        assert not (
            compacted[i]["role"] == "user" and compacted[i + 1]["role"] == "user"
        )
    _assert_valid_tool_pairing(compacted)
    assert "Summary: 125.5 kW at 480 V verified." in compacted[1]["content"]
    assert "[Deterministic State Ledger]" in compacted[1]["content"]

    # Tight / negative deadline test (`finish()` negative timeout bug fix!)
    detector.advance_turn()
    tight_compacted = await compactor.compact(
        messages, force=True, deadline_sec=-12.5
    )
    assert len(captured_complete_kwargs) == 1  # No network call attempted on negative deadline!
    _assert_valid_tool_pairing(tight_compacted)
    assert "[Deterministic State Ledger]" in tight_compacted[1]["content"]
    # 2nd compaction within 3 turns triggers DoomLoopDetector warning!
    assert "[DOOM LOOP RECOVERY WARNING]" in tight_compacted[1]["content"]


def test_estimate_tokens_shrink_unread_and_doom_loop_detector() -> None:
    msgs = [
        {"role": "system", "content": "sys"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "hello"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 10000}},
            ],
        },
        {
            "role": "assistant",
            "content": None,
            "reasoning_content": "thinking step " * 100,
            "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "bash", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "t1", "content": "X" * 20_000},
    ]
    toks = estimate_tokens(msgs, tools=WorkspaceTools.tool_schemas())
    assert toks > 6_000

    shrunk = shrink_unread_tool_outputs(msgs, max_chars_per_tool=2_000)
    assert len(msgs[3]["content"]) == 20_000  # Original untouched
    assert len(shrunk[3]["content"]) < 2_200

    # DoomLoopDetector: >= 3 identical error calls
    det = DoomLoopDetector()
    assert det.record_tool_call("bash", {"command": "bad_cmd"}, is_error=True) is None
    assert det.record_tool_call("bash", {"command": "bad_cmd"}, is_error=True) is None
    warn = det.record_tool_call("bash", {"command": "bad_cmd"}, is_error=True)
    assert warn is not None and "DOOM LOOP" in warn

    # Success resets the streak
    assert det.record_tool_call("bash", {"command": "bad_cmd"}, is_error=False) is None
    assert det.record_tool_call("bash", {"command": "bad_cmd"}, is_error=True) is None
    assert len(merge_adjacent_users([{"role": "user", "content": "a"}, {"role": "user", "content": "b"}])) == 1


@pytest.mark.asyncio
async def test_chunked_write_4mib_direct_mcp_and_extra_400_remedies() -> None:
    # 1. 4 MiB chunked write_file (> 4 MiB split into 2 chunks: append=False, then append=True)
    sess = FakeInMemorySession(
        mcp_servers=[{"name": "mini", "url": "http://127.0.0.1:9000/mcp/"}]
    )
    five_mib = b"Z" * (5 * 1024 * 1024)
    total_written = await sess.write_file("/app/large.bin", five_mib)
    assert total_written == len(five_mib)
    assert sess.files["/app/large.bin"] == five_mib

    # 2. Direct Mode MCP when <= 64 tools and <= 32,000 chars
    async def mini_mcp(fields: dict[str, Any]) -> dict[str, Any]:
        body = json.loads(base64.b64decode(fields["body_b64"]).decode("utf-8"))
        m = body.get("method")
        if m == "initialize":
            return {
                "status": 200,
                "headers": {"Mcp-Session-Id": "mini_1"},
                "body": json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": {"protocolVersion": "2025-06-18"}}).encode(),
            }
        if m == "notifications/initialized":
            return {"status": 202, "body": b""}
        if m == "tools/list":
            return {
                "status": 200,
                "body": json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "tools": [
                                {
                                    "name": "calc_voltage_drop",
                                    "description": "Compute feeder drop.",
                                    "inputSchema": {"type": "object", "properties": {"amps": {"type": "number"}}},
                                }
                            ]
                        },
                    }
                ).encode(),
            }
        return {"status": 200, "body": b"{}"}

    sess.http_handler = mini_mcp
    sup = MCPSupervisor(sess)
    await sup.start_all()
    assert sup.catalog_mode is False
    direct_tools = sup.get_openai_tools()
    assert len(direct_tools) == 1
    assert direct_tools[0]["function"]["name"] == "mini__calc_voltage_drop"

    # 3. ModelClient 400 adaptations: reasoning_effort drop, stream_options drop, output ceiling shrink
    seen_reqs: list[dict[str, Any]] = []

    class AdaptiveCompletions:
        async def create(self, **kwargs: Any) -> MockAsyncStream:
            seen_reqs.append(kwargs)
            n = len(seen_reqs)
            if n == 1:
                raise _api_status_error(400, "Unknown parameter: reasoning_effort")
            if n == 2:
                raise _api_status_error(400, "stream_options is not supported by this server")
            if n == 3:
                raise _api_status_error(400, "max_completion_tokens must be at most 8192")
            return MockAsyncStream([_make_chunk(content="Done!", finish_reason="stop")])

    mc = ModelClient(
        model_name="glm-5.2",
        client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=AdaptiveCompletions())
        ),
        max_output_tokens=32000,
    )
    rep = await mc.complete([{"role": "user", "content": "test"}])
    assert rep.visible_text == "Done!"
    assert "reasoning_effort" not in seen_reqs[1]
    assert "stream_options" not in seen_reqs[2]
    assert seen_reqs[3]["max_completion_tokens"] == 8192

