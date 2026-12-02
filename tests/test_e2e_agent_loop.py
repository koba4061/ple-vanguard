# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""End-to-end integration tests for `VanguardAgent`, `solve`, and `serve.py`.

Exercises the full PLE-Vanguard stack over live local WebSockets:
1. Full E2E trajectory: WebSocket `task` -> Archipelago MCP startup -> baseline
   snapshot -> `write_file`/`bash`/`read_file` (PNG vision) + `mcp_search`/`mcp_call`
   -> Gate 1 `run_container_audit` catching a 0-byte deliverable -> agent repair
   -> Gate 2 `VeriHarnessChallenger` (`FIX_REQUIRED` with read-only MCP guard)
   -> agent repair -> `VERDICT: PASS` -> `done` with `verified_final_message` and
   `usage` frames.
2. Mid-trajectory evaluator `cancel` frame after `verified_final_message` is set:
   unwinds cleanly in `< 3s` (`<< 10s CANCEL_GRACE_SEC`) and preserves
   `verified_final_message` rather than transient narration.
3. Exact `kit/check.py` `SMOKE` (`/app/hello.txt`) and `MCP_STUB` (`apps` MCP
   server with trailing slash) compatibility via `serve.py` / `solve`.
4. Context overflow recovery (`ContextOverflowError` -> automatic atomic
   compaction -> successful continuation) and `/app/tools/.apps_data` guard.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time
from typing import Any

import httpx2 as httpx
import openai
import pytest
from websockets.asyncio.client import connect as ws_connect

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC_DIR = str(REPO_ROOT / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from vanguard.agent_loop import VanguardAgent, solve  # noqa: E402
from vanguard.model_client import ModelClient  # noqa: E402
from vanguard.protocol_bridge import serve_forever  # noqa: E402

# Minimal valid 1x1 PNG
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@dataclass
class _FakeDelta:
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    reasoning_content: str | None = None


@dataclass
class _FakeChoice:
    delta: _FakeDelta | None = None
    finish_reason: str | None = None


@dataclass
class _FakeChunk:
    choices: list[_FakeChoice]
    usage: dict[str, Any] | None = None


class _FakeAsyncStream:
    def __init__(self, chunks: list[_FakeChunk]) -> None:
        self._chunks = list(chunks)
        self.closed = False

    async def __aenter__(self) -> "_FakeAsyncStream":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.closed = True

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for c in self._chunks:
            await asyncio.sleep(0)
            yield c


def _make_stream_turn(
    *,
    text: str = "",
    calls: list[tuple[str, dict[str, Any]]] | None = None,
    finish_reason: str | None = None,
    input_tokens: int = 1200,
    output_tokens: int = 180,
    cache_read_tokens: int = 900,
) -> _FakeAsyncStream:
    chunks: list[_FakeChunk] = []
    if text:
        chunks.append(_FakeChunk(choices=[_FakeChoice(delta=_FakeDelta(content=text))]))
    if calls:
        tc_list = [
            {
                "index": idx,
                "id": f"call_e2e_{idx + 1}",
                "type": "function",
                "function": {
                    "name": cname,
                    "arguments": json.dumps(cargs, ensure_ascii=False),
                },
            }
            for idx, (cname, cargs) in enumerate(calls)
        ]
        chunks.append(
            _FakeChunk(choices=[_FakeChoice(delta=_FakeDelta(tool_calls=tc_list))])
        )
    fin = finish_reason or ("tool_calls" if calls else "stop")
    chunks.append(
        _FakeChunk(
            choices=[_FakeChoice(delta=_FakeDelta(), finish_reason=fin)],
            usage={
                "prompt_tokens": input_tokens,
                "completion_tokens": output_tokens,
                "prompt_tokens_details": {"cached_tokens": cache_read_tokens},
            },
        )
    )
    return _FakeAsyncStream(chunks)


class _ScriptedOpenAIClient:
    """Scripted `AsyncOpenAI` replacement recording every request."""

    def __init__(self, handler_fn) -> None:
        self._handler_fn = handler_fn
        self.recorded_kwargs: list[dict[str, Any]] = []
        self.chat = self
        self.completions = self

    async def create(self, **kwargs: Any) -> Any:
        self.recorded_kwargs.append(kwargs)
        return await self._handler_fn(kwargs, len(self.recorded_kwargs))


class _LocalEvaluatorHarness:
    """Simulates the PLEBench evaluator container + MCP HTTP server over WebSocket."""

    def __init__(
        self,
        root_dir: pathlib.Path,
        *,
        mcp_tools: list[dict[str, Any]] | None = None,
    ) -> None:
        self.root_dir = root_dir
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.mcp_tools = list(mcp_tools or [])
        self.mcp_calls: list[tuple[str, dict[str, Any]]] = []
        self.http_urls_seen: list[str] = []
        self.usage_frames: list[dict[str, Any]] = []
        self.log_frames: list[str] = []
        self._mcp_session_id = "sess-archipelago-01"

    def _map_container_path(self, posix_path: str) -> pathlib.Path:
        p = pathlib.Path(posix_path)
        root_posix = self.root_dir.as_posix().rstrip("/")
        raw_posix = posix_path.replace("\\", "/")
        if p.is_absolute() and (
            p.drive
            or raw_posix == root_posix
            or raw_posix.startswith(root_posix + "/")
        ):
            return p
        rel = posix_path.lstrip("/").replace("/", os.sep)
        return self.root_dir / rel

    def _translate_arg_paths(self, text: str) -> str:
        ws_real = (self.root_dir / "workspace").as_posix()
        app_real = (self.root_dir / "app").as_posix()
        tmp_real = (self.root_dir / "tmp" / "_vanguard").as_posix()
        out = re.sub(
            r"(?<![A-Za-z0-9_:/\\.-])/tmp/_vanguard(?=/|$|'|\"|\s)",
            lambda _m: tmp_real,
            text,
        )
        out = re.sub(
            r"(?<![A-Za-z0-9_:/\\.-])/workspace(?=/|$|'|\"|\s)",
            lambda _m: ws_real,
            out,
        )
        out = re.sub(
            r"(?<![A-Za-z0-9_:/\\.-])/app(?=/|$|'|\"|\s)",
            lambda _m: app_real,
            out,
        )
        return out

    def _run_posix_command_chain_sync(self, command: str, timeout_sec: int) -> tuple[int, str]:
        """Executes POSIX `&&`-chained `mkdir -p` / `python3` commands portably across Windows & Linux."""
        ws_dir = self.root_dir / "workspace"
        ws_dir.mkdir(parents=True, exist_ok=True)
        scratch_dir = self.root_dir / "tmp" / "_vanguard"
        scratch_dir.mkdir(parents=True, exist_ok=True)

        outputs: list[str] = []
        for subcmd in [part.strip() for part in command.split("&&") if part.strip()]:
            argv = shlex.split(subcmd, posix=True)
            if not argv:
                continue
            if argv[0] == "mkdir":
                for arg in argv[1:]:
                    if not arg.startswith("-"):
                        pathlib.Path(self._translate_arg_paths(arg)).mkdir(
                            parents=True, exist_ok=True
                        )
                continue
            if argv[0] in ("python3", "python"):
                translated_argv = [sys.executable] + [
                    self._translate_arg_paths(a) for a in argv[1:]
                ]
                # If running `_vanguard_audit_runner.py <cfg.json>`, patch container paths in cfg.json!
                for a in translated_argv[1:]:
                    if a.endswith("_vanguard_audit_cfg.json") and os.path.isfile(a):
                        cfg = json.loads(pathlib.Path(a).read_text(encoding="utf-8"))
                        cfg["workdir"] = self._translate_arg_paths(str(cfg.get("workdir") or "/workspace"))
                        cfg["paths"] = [
                            self._translate_arg_paths(str(p))
                            for p in (cfg.get("paths") or [])
                        ]
                        cfg["scratch_root"] = self._translate_arg_paths(
                            str(cfg.get("scratch_root") or "/tmp/_vanguard")
                        )
                        pathlib.Path(a).write_text(
                            json.dumps(cfg, ensure_ascii=False), encoding="utf-8"
                        )
                proc = subprocess.run(
                    translated_argv,
                    cwd=str(ws_dir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=max(5, timeout_sec),
                )
                outputs.append((proc.stdout or "") + (proc.stderr or ""))
                if proc.returncode != 0:
                    return proc.returncode, "".join(outputs)
                continue

            proc = subprocess.run(
                self._translate_arg_paths(subcmd),
                shell=True,
                cwd=str(ws_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(5, timeout_sec),
            )
            outputs.append((proc.stdout or "") + (proc.stderr or ""))
            if proc.returncode != 0:
                return proc.returncode, "".join(outputs)

        return 0, "".join(outputs)

    async def _exec_local(self, command: str, timeout_sec: int) -> dict[str, Any]:
        rc, combined = await asyncio.to_thread(
            self._run_posix_command_chain_sync, command, timeout_sec
        )
        return {
            "ok": True,
            "exit_code": rc,
            "output": combined,
            "timed_out": False,
            "truncated": False,
        }

    def _handle_mcp_http(self, req: dict[str, Any]) -> dict[str, Any]:
        url = str(req.get("url") or "")
        self.http_urls_seen.append(url)
        raw_body = base64.b64decode(req.get("body_b64") or "").decode("utf-8")
        rpc = json.loads(raw_body) if raw_body else {}
        method = rpc.get("method")
        rid = rpc.get("id")

        if method == "initialize":
            resp_obj = {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "apps", "version": "1.0.0"},
                },
            }
            return {
                "ok": True,
                "status": 200,
                "headers": {"Mcp-Session-Id": self._mcp_session_id},
                "body_b64": base64.b64encode(
                    json.dumps(resp_obj).encode("utf-8")
                ).decode("ascii"),
            }

        if method == "notifications/initialized":
            return {"ok": True, "status": 202, "headers": {}, "body_b64": ""}

        if method == "tools/list":
            resp_obj = {
                "jsonrpc": "2.0",
                "id": rid,
                "error": None,  # Verify `"error": null` compatibility!
                "result": {"tools": self.mcp_tools},
            }
            return {
                "ok": True,
                "status": 200,
                "headers": {},
                "body_b64": base64.b64encode(
                    json.dumps(resp_obj).encode("utf-8")
                ).decode("ascii"),
            }

        if method == "tools/call":
            params = rpc.get("params") or {}
            tname = str(params.get("name") or "")
            targs = dict(params.get("arguments") or {})
            self.mcp_calls.append((tname, targs))
            resp_obj = {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": f"executed {tname} with {json.dumps(targs, sort_keys=True)}",
                        }
                    ],
                    "structuredContent": {"tool": tname, "status": "verified_ok"},
                    "isError": False,
                },
            }
            return {
                "ok": True,
                "status": 200,
                "headers": {},
                "body_b64": base64.b64encode(
                    json.dumps(resp_obj).encode("utf-8")
                ).decode("ascii"),
            }

        return {"ok": True, "status": 400, "headers": {}, "body_b64": ""}

    async def drive_session(
        self, ws: Any, task_msg: dict[str, Any]
    ) -> dict[str, Any]:
        await ws.send(json.dumps(task_msg, ensure_ascii=False))
        while True:
            raw = await ws.recv()
            msg = json.loads(raw)
            mtype = msg.get("type")
            if mtype in ("done", "error"):
                return msg
            if mtype == "usage":
                self.usage_frames.append(msg)
                continue
            if mtype == "log":
                self.log_frames.append(str(msg.get("text") or ""))
                continue

            rid = msg["id"]
            if mtype == "read_file":
                target = self._map_container_path(msg["path"])
                if not target.is_file():
                    res = {
                        "type": "result",
                        "id": rid,
                        "ok": False,
                        "error": "file not found",
                    }
                else:
                    data = target.read_bytes()
                    res = {
                        "type": "result",
                        "id": rid,
                        "ok": True,
                        "content_b64": base64.b64encode(data).decode("ascii"),
                        "size": len(data),
                        "truncated": False,
                    }
                await ws.send(json.dumps(res))
            elif mtype == "write_file":
                target = self._map_container_path(msg["path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                chunk = base64.b64decode(msg.get("content_b64") or "")
                mode = "ab" if msg.get("append") else "wb"
                with open(target, mode) as f:
                    f.write(chunk)
                sz = target.stat().st_size
                await ws.send(
                    json.dumps(
                        {"type": "result", "id": rid, "ok": True, "size": sz}
                    )
                )
            elif mtype == "exec":
                exec_res = await self._exec_local(
                    msg["command"], int(msg.get("timeout_sec", 60))
                )
                await ws.send(json.dumps({"type": "result", "id": rid, **exec_res}))
            elif mtype == "http":
                http_res = self._handle_mcp_http(msg)
                await ws.send(json.dumps({"type": "result", "id": rid, **http_res}))


async def _start_ephemeral_server(handler):
    """Starts `serve_forever` on a free localhost TCP port and returns `(port, stop_event, server_task)`."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    stop_event = asyncio.Event()
    server_task = asyncio.create_task(
        serve_forever(handler, host="127.0.0.1", port=port, stop_event=stop_event)
    )
    await asyncio.sleep(0.05)
    return port, stop_event, server_task


@pytest.mark.asyncio
async def test_full_e2e_two_gate_verification_and_mcp_guard(
    tmp_path: pathlib.Path,
):
    """Verifies full solve -> Gate 1 audit repair -> Gate 2 Challenger repair -> PASS."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    scratch_posix = (tmp_path / "tmp" / "_vanguard").as_posix()
    (ws_dir / "floorplan.png").write_bytes(TINY_PNG)
    (ws_dir / "spec_input.txt").write_text(
        "Feeder limit: 3.0% branch, 5.0% total.\n", encoding="utf-8"
    )

    # Create 70 MCP tools so Archipelago Catalog Mode (`mcp_search` + `mcp_call`) activates!
    mcp_tools = [
        {
            "name": (
                f"tracker_get_case_{i:02d}"
                if i % 2 == 0
                else f"tracker_update_case_{i:02d}"
            ),
            "description": f"Case management tool #{i} for engineering submittals.",
            "inputSchema": {
                "type": "object",
                "properties": {"case_id": {"type": "string"}},
                "required": ["case_id"],
            },
        }
        for i in range(70)
    ]
    evaluator = _LocalEvaluatorHarness(tmp_path, mcp_tools=mcp_tools)

    challenger_call_count = 0
    worker_call_count = 0

    async def scripted_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal challenger_call_count, worker_call_count
        msgs = kwargs["messages"]
        sys_block = msgs[0]["content"]
        sys_text = (
            sys_block[0]["text"]
            if isinstance(sys_block, list)
            else str(sys_block)
        )

        # Distinguish Fresh-Context Challenger calls vs Primary Worker calls!
        if "Fresh-Context Engineering Challenger" in sys_text:
            challenger_call_count += 1
            # Verify Challenger runs with `enable_cache=False` (no cache_control in messages)
            assert isinstance(msgs[0]["content"], str)
            if challenger_call_count == 1:
                # Challenger attempts BOTH a read-only MCP call AND a forbidden mutating MCP call!
                return _make_stream_turn(
                    calls=[
                        (
                            "mcp_call",
                            {
                                "server": "apps",
                                "tool": "tracker_get_case_00",
                                "arguments": {"case_id": "ENG-101"},
                            },
                        ),
                        (
                            "mcp_call",
                            {
                                "server": "apps",
                                "tool": "tracker_update_case_01",
                                "arguments": {"case_id": "ENG-101"},
                            },
                        ),
                    ]
                )
            if challenger_call_count == 2:
                # Check that the mutating call was blocked while the read-only call succeeded!
                tool_outputs = [
                    m["content"] for m in msgs if m.get("role") == "tool"
                ]
                assert any("verified_ok" in str(o) for o in tool_outputs)
                assert any("mutating" in str(o) for o in tool_outputs)
                return _make_stream_turn(
                    text=(
                        "VERDICT: FIX_REQUIRED\n"
                        "SUMMARY: Calculation report omitted cumulative 5.0% feeder+branch check.\n"
                        "ISSUE: Update /workspace/output/report.md to include cumulative voltage drop = 4.12% <= 5.0%."
                    )
                )
            return _make_stream_turn(
                text=(
                    "VERDICT: PASS\n"
                    "SUMMARY: Verified 4.12% <= 5.0% NEC cumulative drop, non-empty report.md, and MCP case ENG-101."
                )
            )

        # Primary Worker turns (verify token-0 static system prompt is cache-marked on Claude)
        assert isinstance(msgs[0]["content"], list)
        assert msgs[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
        worker_call_count += 1

        if worker_call_count == 1:
            # Parallel read of text + PNG vision + MCP search + forbidden .apps_data test
            return _make_stream_turn(
                calls=[
                    ("read_file", {"path": "spec_input.txt"}),
                    ("read_file", {"path": "floorplan.png"}),
                    ("mcp_search", {"query": "tracker update case", "limit": 5}),
                    ("bash", {"command": "cat /app/tools/.apps_data/secret.db"}),
                ]
            )
        if worker_call_count == 2:
            # Verify `role == "tool"` messages are pure spec-compliant text/cached-text (no image_url in tool!),
            # while the PNG `image_url` block was cleanly hoisted into a trailing `role == "user"` message!
            tool_contents = [
                m["content"] for m in msgs if m.get("role") == "tool"
            ]
            assert all(
                not (
                    isinstance(c, list)
                    and any(isinstance(b, dict) and b.get("type") == "image_url" for b in c)
                )
                for c in tool_contents
            ), "role='tool' must NEVER contain image_url blocks"
            user_contents = [
                m["content"] for m in msgs if m.get("role") == "user"
            ]
            assert any(
                isinstance(c, list)
                and any(isinstance(b, dict) and b.get("type") == "image_url" for b in c)
                for c in user_contents
            ), "Expected hoisted multimodal PNG image_url in user content"
            assert any("forbidden" in str(c).lower() for c in tool_contents)
            return _make_stream_turn(
                calls=[
                    (
                        "mcp_call",
                        {
                            "tool": "apps__tracker_update_case_01",
                            "arguments": {"case_id": "ENG-101"},
                        },
                    ),
                    (
                        "write_file",
                        {"path": "/workspace/output/report.md", "content": ""},
                    ),
                ]
            )
        if worker_call_count == 3:
            # Attempt early completion -> Gate 1 (`run_container_audit`) will catch the 0-byte `report.md`!
            return _make_stream_turn(
                text="Initial summary: feeder check complete."
            )
        if worker_call_count == 4:
            # Gate 1 reported 0-byte file! Fix `report.md`, then conclude -> Gate 1 passes, Gate 2 Challenger runs!
            last_user = str(msgs[-1]["content"])
            assert "Zero-byte" in last_user or "0 B" in last_user
            return _make_stream_turn(
                calls=[
                    (
                        "write_file",
                        {
                            "path": "/workspace/output/report.md",
                            "content": "# Feeder Report\nBranch drop = 2.40% <= 3.0%.\n",
                        },
                    ),
                ]
            )
        if worker_call_count == 5:
            return _make_stream_turn(
                text="Updated summary with non-empty report.md (branch drop = 2.40%)."
            )
        if worker_call_count == 6:
            # Gate 2 Challenger requested cumulative 4.12% <= 5.0% check! Repair `report.md`.
            last_user = str(msgs[-1]["content"])
            assert "FIX_REQUIRED" in last_user
            assert "4.12%" in last_user
            return _make_stream_turn(
                calls=[
                    (
                        "write_file",
                        {
                            "path": "/workspace/output/report.md",
                            "content": (
                                "# Feeder Report\n"
                                "Branch drop = 2.40% <= 3.0%.\n"
                                "Cumulative service-to-load drop = 4.12% <= 5.0% (NEC 215.2).\n"
                            ),
                        },
                    ),
                    (
                        "commit_final_summary",
                        {
                            "summary": (
                                "Definitive Engineering Conclusion: Feeder & branch sizing complies "
                                "with NEC 215.2 (branch = 2.40% <= 3.0%, cumulative = 4.12% <= 5.0%). "
                                "Deliverable written to /workspace/output/report.md and case ENG-101 updated."
                            )
                        },
                    ),
                ]
            )
        return _make_stream_turn(text="Fallback completion.")

    fake_openai = _ScriptedOpenAIClient(scripted_llm)

    async def custom_handler(session):
        mc = ModelClient(
            model_name="claude-opus-5-5",
            model_api="google-cloud/claude-opus-5-5",
            session=session,
            client=fake_openai,
        )
        return await solve(
            session,
            model_client=mc,
            enable_baseline_snapshot=True,
            enable_auto_audit=True,
            verify_max_rounds=1,
            challenger_min_time_sec=60.0,
            scratch_root=scratch_posix,
        )

    port, stop_event, server_task = await _start_ephemeral_server(custom_handler)
    try:
        async with ws_connect(
            f"ws://127.0.0.1:{port}", max_size=16 * 1024 * 1024
        ) as ws:
            done_msg = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "e2e-full-01",
                    "instruction": "Verify feeder voltage drop, write /workspace/output/report.md, and update case ENG-101.",
                    "workdir": "/workspace",
                    "limits": {"agent_timeout_sec": 3600, "exec_timeout_sec": 120},
                    "mcp_servers": [
                        {"name": "apps", "url": "http://127.0.0.1:8080/mcp/"}
                    ],
                },
            )

        assert done_msg["type"] == "done"
        assert "4.12% <= 5.0%" in done_msg["final_message"]
        assert "Definitive Engineering Conclusion" in done_msg["final_message"]
        report_file = ws_dir / "output" / "report.md"
        assert report_file.is_file()
        assert "4.12% <= 5.0%" in report_file.read_text(encoding="utf-8")
        assert all(
            u == "http://127.0.0.1:8080/mcp/" for u in evaluator.http_urls_seen
        )
        assert ("tracker_update_case_01", {"case_id": "ENG-101"}) in evaluator.mcp_calls
        assert ("tracker_get_case_00", {"case_id": "ENG-101"}) in evaluator.mcp_calls
        # Confirm mutating tool was only called ONCE (by worker, blocked in Challenger!)
        assert (
            sum(
                1
                for name, _ in evaluator.mcp_calls
                if name == "tracker_update_case_01"
            )
            == 1
        )
        assert len(evaluator.usage_frames) >= 7
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_cancel_preserves_verified_final_message_under_grace(
    tmp_path: pathlib.Path,
):
    """Verifies `<8s` cancel unwinding and protection of `verified_final_message`."""
    _ = tmp_path
    hang_started = asyncio.Event()

    async def slow_handler(session):
        session.verified_final_message = (
            "VERIFIED PE SUMMARY: Settlement = 0.68 in <= 1.00 in."
        )
        session.draft_final_message = (
            "Transient narration that must NOT overwrite verified summary."
        )
        hang_started.set()
        await asyncio.sleep(60.0)
        return "Unreachable"

    port, stop_event, server_task = await _start_ephemeral_server(slow_handler)
    try:
        async with ws_connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(
                json.dumps(
                    {
                        "type": "task",
                        "protocol": 1,
                        "session": "cancel-01",
                        "instruction": "Compute settlement.",
                        "workdir": "/workspace",
                        "limits": {"agent_timeout_sec": 60},
                        "mcp_servers": [],
                    }
                )
            )
            await asyncio.wait_for(hang_started.wait(), timeout=2.0)
            t0 = time.monotonic()
            await ws.send(json.dumps({"type": "cancel", "reason": "agent_timeout"}))
            done = json.loads(await asyncio.wait_for(ws.recv(), timeout=8.5))
            elapsed = time.monotonic() - t0

        assert done["type"] == "done"
        assert (
            done["final_message"]
            == "VERIFIED PE SUMMARY: Settlement = 0.68 in <= 1.00 in."
        )
        assert elapsed < 8.0
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_kit_check_smoke_and_mcp_stub_short_timeout_compatibility(
    tmp_path: pathlib.Path,
):
    """Mirrors `kit/check.py` SMOKE (30s timeout) + MCP_STUB via `VanguardAgent`."""
    scratch_posix = (tmp_path / "tmp" / "_vanguard").as_posix()
    evaluator = _LocalEvaluatorHarness(
        tmp_path,
        mcp_tools=[
            {
                "name": "ping",
                "description": "Return pong from apps MCP stub.",
                "inputSchema": {"type": "object", "properties": {}},
            }
        ],
    )
    turn_no = 0

    async def smoke_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal turn_no
        turn_no += 1
        # Confirm Direct Mode exposed `apps__ping` directly since <= 64 tools!
        tool_names = [
            t["function"]["name"] for t in (kwargs.get("tools") or [])
        ]
        assert "apps__ping" in tool_names
        assert tool_names == sorted(
            tool_names
        ), "Tools must be deterministically sorted"

        if turn_no == 1:
            return _make_stream_turn(
                calls=[
                    ("write_file", {"path": "/app/hello.txt", "content": "hello"}),
                    ("apps__ping", {}),
                ]
            )
        return _make_stream_turn(
            text="Wrote /app/hello.txt and verified apps__ping."
        )

    fake_openai = _ScriptedOpenAIClient(smoke_llm)

    async def short_handler(session):
        mc = ModelClient(
            model_name="gemini-4-argon",
            model_api="google-cloud/gemini-4-argon",
            session=session,
            client=fake_openai,
        )
        return await solve(session, model_client=mc, scratch_root=scratch_posix)

    port, stop_event, server_task = await _start_ephemeral_server(short_handler)
    try:
        async with ws_connect(f"ws://127.0.0.1:{port}") as ws:
            done = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "kit-smoke-01",
                    "instruction": "Write hello to /app/hello.txt and call ping.",
                    "workdir": "/app",
                    "limits": {"agent_timeout_sec": 30, "exec_timeout_sec": 15},
                    "mcp_servers": [
                        {"name": "apps", "url": "http://127.0.0.1:9999/mcp/"}
                    ],
                },
            )
        assert done["type"] == "done"
        assert (tmp_path / "app" / "hello.txt").read_text(encoding="utf-8") == "hello"
        assert ("ping", {}) in evaluator.mcp_calls
        # Verify Gemini profile normalized reasoning_effort to 'high' (never 'max')
        assert fake_openai.recorded_kwargs[0].get("reasoning_effort") == "high"
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_context_overflow_recovery_in_agent_loop(tmp_path: pathlib.Path):
    """Simulates a 400 ContextOverflowError mid-run and verifies automatic compaction + recovery."""
    evaluator = _LocalEvaluatorHarness(tmp_path)
    call_idx = 0

    async def overflow_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return _make_stream_turn(
                calls=[
                    (
                        "write_file",
                        {"path": "/workspace/step1.txt", "content": "125.0 kVA"},
                    )
                ]
            )
        if call_idx == 2:
            return _make_stream_turn(
                calls=[
                    (
                        "write_file",
                        {"path": "/workspace/step2.txt", "content": "480 V"},
                    )
                ]
            )
        if call_idx == 3:
            # Trigger HTTP 400 context overflow -> agent_loop should compact and retry!
            req = httpx.Request("POST", "http://localhost/v1/chat/completions")
            resp = httpx.Response(
                400,
                request=req,
                json={
                    "error": {
                        "message": "prompt is too long: 210000 > 200000 maximum"
                    }
                },
            )
            raise openai.BadRequestError(
                "prompt is too long: 210000 > 200000 maximum",
                response=resp,
                body={
                    "error": {
                        "message": "prompt is too long: 210000 > 200000 maximum"
                    }
                },
            )
        if call_idx == 4:
            # Compaction summary call (`tools` is absent)
            assert "tools" not in kwargs
            return _make_stream_turn(
                text="Compacted summary: wrote /workspace/step1.txt (125.0 kVA)."
            )
        # Retried main turn after compaction!
        compacted_user_text = str(kwargs["messages"][1]["content"])
        assert "Compacted Work Progress" in compacted_user_text
        assert "/workspace/step1.txt" in compacted_user_text
        return _make_stream_turn(
            text="Completed after context compaction: 125.0 kVA at 480 V."
        )

    fake_openai = _ScriptedOpenAIClient(overflow_llm)

    async def handler(session):
        mc = ModelClient(
            model_name="claude-opus-5-5",
            session=session,
            client=fake_openai,
        )
        agent = VanguardAgent(
            session,
            model_client=mc,
            enable_baseline_snapshot=False,
            enable_auto_audit=False,
            verify_max_rounds=0,
        )
        return await agent.run()

    port, stop_event, server_task = await _start_ephemeral_server(handler)
    try:
        async with ws_connect(f"ws://127.0.0.1:{port}") as ws:
            done = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "overflow-01",
                    "instruction": "Compute transformer rating.",
                    "workdir": "/workspace",
                    "limits": {"agent_timeout_sec": 600, "exec_timeout_sec": 60},
                    "mcp_servers": [],
                },
            )
        assert done["type"] == "done"
        assert "125.0 kVA at 480 V" in done["final_message"]
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_cost_governor_blocks_overrun_and_prices_200k_cliff(tmp_path: pathlib.Path):
    """Verifies Vertex AI <200k vs >200k cost math and MAX_TASK_COST_USD clean wrap-up."""
    from vanguard.protocol_bridge import estimate_call_cost_usd

    # <= 200k on gemini-4-argon: 100k cached ($0.10/1M = $0.01) + 10k out ($10/1M = $0.10) = $0.11
    c_low = estimate_call_cost_usd("gemini-4-argon", 100_000, 10_000, 100_000)
    assert abs(c_low - 0.11) < 1e-6
    # > 200k on gemini-4-argon doubles rates -> 2x
    c_high = estimate_call_cost_usd("gemini-4-argon", 250_000, 10_000, 250_000)
    assert abs(c_high - (0.25 * 0.20 + 0.01 * 20.0)) < 1e-6

    evaluator = _LocalEvaluatorHarness(tmp_path)
    turn_idx = 0

    async def expensive_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal turn_idx
        turn_idx += 1
        if turn_idx == 1:
            # Costs $0.30 (30k output tokens @ $10/1M), crossing max_task_cost_usd=$0.20!
            return _make_stream_turn(
                calls=[("write_file", {"path": "/workspace/calc.txt", "content": "ok"})],
                input_tokens=50_000,
                output_tokens=30_000,
                cache_read_tokens=50_000,
            )
        # Turn 2 MUST be the wrap-up call (no tools passed!) rather than another tool turn!
        assert "tools" not in kwargs
        return _make_stream_turn(
            text="Wrapped up cleanly at cost cap: /workspace/calc.txt verified.",
            input_tokens=5_000,
            output_tokens=200,
            cache_read_tokens=4_000,
        )

    fake_openai = _ScriptedOpenAIClient(expensive_llm)

    async def handler(session):
        mc = ModelClient(
            model_name="gemini-4-argon",
            model_api="google-cloud/gemini-4-argon",
            session=session,
            client=fake_openai,
        )
        return await solve(
            session,
            model_client=mc,
            max_task_cost_usd=0.20,
            enable_baseline_snapshot=False,
            enable_auto_audit=False,
        )

    port, stop_event, server_task = await _start_ephemeral_server(handler)
    try:
        async with ws_connect(f"ws://127.0.0.1:{port}") as ws:
            done = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "cost-cap-01",
                    "instruction": "Run bounded cost test.",
                    "workdir": "/workspace",
                    "limits": {"agent_timeout_sec": 600, "exec_timeout_sec": 60},
                    "mcp_servers": [],
                },
            )
        assert done["type"] == "done"
        assert "Wrapped up cleanly at cost cap" in done["final_message"]
        assert turn_idx == 2
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_baseline_snapshot_and_emergency_packaging_writes_deliverables(
    tmp_path: pathlib.Path,
):
    """Verifies `_capture_baseline_snapshot` syntax & emergency tool packaging at cost/turn cap."""
    import zipfile

    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    (ws_dir / "input_schedule.csv").write_text("circuit,amps\nC1,100\n", encoding="utf-8")

    evaluator = _LocalEvaluatorHarness(tmp_path)
    turn_idx = 0

    async def emergency_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal turn_idx
        turn_idx += 1
        msgs = kwargs["messages"]

        if turn_idx == 1:
            # Spend >45% of $0.20 budget ($0.10) writing ONLY to /tmp/_vanguard scratch!
            return _make_stream_turn(
                calls=[
                    (
                        "write_file",
                        {"path": "/tmp/_vanguard/draft.py", "content": "x = 42\n"},
                    )
                ],
                input_tokens=40_000,
                output_tokens=10_000,
                cache_read_tokens=40_000,
            )
        if turn_idx == 2:
            # Hard deliverable gate MUST have activated at >42% cost with 0 deliverables!
            last_user = str(msgs[-1]["content"])
            assert "HARD DELIVERABLE GATE NOW ACTIVE" in last_user
            # Verify `read_file` is physically blocked while 0 deliverables exist, AND cross $0.20 cap!
            return _make_stream_turn(
                calls=[
                    ("read_file", {"path": "input_schedule.csv"}),
                    (
                        "write_file",
                        {"path": "/tmp/_vanguard/draft2.py", "content": "y = 84\n"},
                    ),
                ],
                input_tokens=40_000,
                output_tokens=20_000,
                cache_read_tokens=40_000,
            )
        if turn_idx == 3:
            # Verify `read_file` was blocked by Hard Deliverable Gate on Turn 2!
            tool_outs = [str(m["content"]) for m in msgs if m.get("role") == "tool"]
            assert any("HARD DELIVERABLE GATE BLOCKED `read_file`" in o for o in tool_outs)
            # Cost cap hit -> Emergency Packaging Window MUST pass `tools`!
            assert "tools" in kwargs and kwargs["tools"]
            assert "EMERGENCY DELIVERABLE PACKAGING WINDOW" in str(msgs[-1]["content"])
            return _make_stream_turn(
                calls=[
                    (
                        "bash",
                        {
                            "command": (
                                "python3 -c \"import os, zipfile; "
                                "os.makedirs('/workspace/output', exist_ok=True); "
                                "zf = zipfile.ZipFile('/workspace/output/submission.zip', 'w'); "
                                "zf.writestr('wire_schedule.csv', 'circuit,size\\nC1,3 AWG\\n'); "
                                "zf.close()\""
                            )
                        },
                    )
                ]
            )
        # Turn 4: commit final summary during emergency window -> exits immediately!
        return _make_stream_turn(
            calls=[
                (
                    "commit_final_summary",
                    {
                        "summary": "Emergency packaged /workspace/output/submission.zip with wire_schedule.csv."
                    },
                )
            ]
        )

    fake_openai = _ScriptedOpenAIClient(emergency_llm)

    async def handler(session):
        mc = ModelClient(
            model_name="gemini-4-argon",
            model_api="google-cloud/gemini-4-argon",
            session=session,
            client=fake_openai,
        )
        agent = VanguardAgent(
            session,
            model_client=mc,
            max_task_cost_usd=0.20,
            wrap_up_tool_turns=3,
            enable_baseline_snapshot=True,
            enable_auto_audit=True,
            verify_max_rounds=0,
            scratch_root="/tmp/_vanguard",
        )
        # Guarantee snapshot script compiles without SyntaxError on any Python version
        compile(agent._build_baseline_snapshot_script(), "<snapshot>", "exec")
        res = await agent.run()
        assert agent.baseline_snapshot is not None
        assert any("input_schedule.csv|" in item for item in agent.baseline_snapshot)
        assert (tmp_path / "tmp" / "_vanguard" / "extracted").is_dir()
        return res

    port, stop_event, server_task = await _start_ephemeral_server(handler)
    try:
        async with ws_connect(f"ws://127.0.0.1:{port}") as ws:
            done = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "em-pkg-01",
                    "instruction": "Write /workspace/output/submission.zip.",
                    "workdir": "/workspace",
                    "limits": {"agent_timeout_sec": 1800, "exec_timeout_sec": 60},
                    "mcp_servers": [],
                },
            )
        assert done["type"] == "done"
        assert "Emergency packaged /workspace/output/submission.zip" in done["final_message"]
        zpath = ws_dir / "output" / "submission.zip"
        assert zpath.is_file()
        with zipfile.ZipFile(zpath, "r") as zf:
            assert zf.testzip() is None
            assert "wire_schedule.csv" in zf.namelist()
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_hard_gate_unlocks_upon_v1_deliverable_and_mcp_breadth_nudge(
    tmp_path: pathlib.Path,
):
    """Verifies exploratory bash block -> v1 creation -> automatic unlock, plus MCP breadth helper."""
    from vanguard.prompts import build_world_mcp_breadth_nudge

    nudge = build_world_mcp_breadth_nudge(["mail"], ["calendar", "chat", "plane"])
    assert "`mail`" in nudge and "`chat`" in nudge and "`plane`" in nudge

    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    (ws_dir / "output").mkdir(parents=True)
    (ws_dir / "output" / ".keep").write_bytes(b"")  # 0-byte .keep must NOT count as deliverable!
    (ws_dir / "spec.txt").write_text("Max deflection = L/240\n", encoding="utf-8")

    evaluator = _LocalEvaluatorHarness(tmp_path)
    turn_idx = 0

    async def gate_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal turn_idx
        turn_idx += 1
        msgs = kwargs["messages"]

        if turn_idx == 1:
            # Spend 45% of $0.20 ($0.09) -> triggers Hard Deliverable Gate before Turn 2!
            return _make_stream_turn(
                calls=[("write_file", {"path": "/tmp/_vanguard/s1.py", "content": "a=1\n"})],
                input_tokens=40_000,
                output_tokens=8_600,
                cache_read_tokens=40_000,
            )
        if turn_idx == 2:
            assert "HARD DELIVERABLE GATE NOW ACTIVE" in str(msgs[-1]["content"]), f"t2: {msgs[-1]}"
            # Streak 0 -> 1, then streak 1 -> 2 via blocked read_file!
            return _make_stream_turn(
                calls=[
                    ("read_file", {"path": "spec.txt"}),
                    ("read_file", {"path": "other.txt"}),
                ],
                input_tokens=1_000,
                output_tokens=100,
                cache_read_tokens=1_000,
            )
        if turn_idx == 3:
            # Streak >= 2 -> pure exploratory `cat /workspace/spec.txt` MUST be blocked!
            return _make_stream_turn(
                calls=[("bash", {"command": "cat /workspace/spec.txt"})],
                input_tokens=1_000,
                output_tokens=100,
                cache_read_tokens=1_000,
            )
        if turn_idx == 4:
            tool_outs = [str(m["content"]) for m in msgs if m.get("role") == "tool"]
            assert any("HARD DELIVERABLE GATE BLOCKED EXPLORATORY BASH" in o for o in tool_outs), f"t4: {tool_outs[-3:]}"
            # Now write a non-empty v1 deliverable -> Gate MUST unlock automatically!
            return _make_stream_turn(
                calls=[
                    (
                        "write_file",
                        {"path": "/workspace/output/report.md", "content": "# v1 OK"},
                    )
                ],
                input_tokens=1_000,
                output_tokens=100,
                cache_read_tokens=1_000,
            )
        if turn_idx == 5:
            tool_outs = [str(m["content"]) for m in msgs if m.get("role") == "tool"]
            assert any("HARNESS GATE UNLOCKED" in o for o in tool_outs), f"t5: {tool_outs[-3:]}"
            # Confirm `read_file` works again now that v1 exists on disk!
            return _make_stream_turn(
                calls=[("read_file", {"path": "spec.txt"})],
                input_tokens=1_000,
                output_tokens=100,
                cache_read_tokens=1_000,
            )
        tool_outs = [str(m["content"]) for m in msgs if m.get("role") == "tool"]
        assert any("Max deflection = L/240" in o for o in tool_outs), f"t6: {tool_outs[-3:]}"
        return _make_stream_turn(text="Completed v2 after gate unlock.")

    fake_openai = _ScriptedOpenAIClient(gate_llm)

    async def handler(session):
        mc = ModelClient(
            model_name="gemini-4-argon",
            model_api="google-cloud/gemini-4-argon",
            session=session,
            client=fake_openai,
        )
        return await solve(
            session,
            model_client=mc,
            max_task_cost_usd=0.20,
            enable_baseline_snapshot=True,
            enable_auto_audit=True,
            verify_max_rounds=0,
            scratch_root=(tmp_path / "tmp" / "_vanguard").as_posix(),
        )

    port, stop_event, server_task = await _start_ephemeral_server(handler)
    try:
        async with ws_connect(f"ws://127.0.0.1:{port}") as ws:
            done = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "gate-unlock-01",
                    "instruction": "Write /workspace/output/report.md.",
                    "workdir": "/workspace",
                    "limits": {"agent_timeout_sec": 1800, "exec_timeout_sec": 60},
                    "mcp_servers": [],
                },
            )
        assert done["type"] == "done", done
        assert "Completed v2 after gate unlock" in done["final_message"]
        assert (ws_dir / "output" / "report.md").read_text(encoding="utf-8") == "# v1 OK"
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_stale_v1_sync_gate_and_visual_render_cap(tmp_path: pathlib.Path):
    """Verifies `v0.6.0` Periodic v2 Deliverable Sync Gate + `MAX_VISUAL_RENDER_READS=3`."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    (ws_dir / "spec.txt").write_text("Allowable drift = h/400\n", encoding="utf-8")
    (ws_dir / "input_plan.png").write_bytes(TINY_PNG)
    renders_dir = tmp_path / "tmp" / "_vanguard" / "renders"
    renders_dir.mkdir(parents=True)
    for i in range(1, 5):
        (renders_dir / f"p{i}.png").write_bytes(TINY_PNG)

    evaluator = _LocalEvaluatorHarness(tmp_path)
    turn_idx = 0

    async def sync_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal turn_idx
        turn_idx += 1
        msgs = kwargs["messages"]

        if turn_idx == 1:
            # Write initial v1 deliverable on Turn 1 + run audit so revision v1 is registered
            return _make_stream_turn(
                calls=[
                    ("write_file", {"path": "/workspace/output/report.md", "content": "# v1 stub\n"}),
                    ("run_deliverable_audit", {"render_visuals": False}),
                ],
                input_tokens=2_000,
                output_tokens=100,
                cache_read_tokens=2_000,
            )
        if 2 <= turn_idx <= 5:
            #Turns 2..5: read 4 preview PNGs in /tmp/_vanguard/renders/ + workspace input_plan.png
            p_idx = turn_idx - 1
            calls_list = [("read_file", {"path": f"/tmp/_vanguard/renders/p{p_idx}.png"})]
            if turn_idx == 5:
                calls_list.append(("read_file", {"path": "/workspace/input_plan.png"}))
            return _make_stream_turn(
                calls=calls_list,
                input_tokens=2_000,
                output_tokens=100,
                cache_read_tokens=2_000,
            )
        if turn_idx == 6:
            # Verify 4th scratch render read (`p4.png`) hit MAX_VISUAL_RENDER_READS=3, while workspace `input_plan.png` succeeded (hoisted into trailing user msg)!
            recent_contents = [m["content"] for m in msgs[-4:] if m.get("role") in ("tool", "user")]
            assert any("VISUAL RENDER INSPECTION CAP REACHED (3/3" in str(c) for c in recent_contents)
            assert any(
                isinstance(c, list)
                and any(isinstance(b, dict) and b.get("type") == "image_url" for b in c)
                for c in recent_contents
            ), "Workspace input PNG must NOT be capped!"
            # Cross 62% of $0.20 budget ($0.14) while only writing to /tmp/_vanguard/ (unsynced_turns >= 6 at Turn 7!)
            return _make_stream_turn(
                calls=[("write_file", {"path": "/tmp/_vanguard/solve_v2.py", "content": "opt = 192.4\n"})],
                input_tokens=20_000,
                output_tokens=14_000,
                cache_read_tokens=20_000,
            )
        if turn_idx == 7:
            # Turn 7 (`unsynced_turns = 7 - 1 = 6`, `cost >= 0.62 * 0.20`, `rev == 1`) -> Sync Gate MUST be active!
            assert "MANDATORY DELIVERABLE SYNC GATE NOW ACTIVE" in str(msgs[-1]["content"]), f"t7: {msgs[-1]}"
            # Try blocked `read_file` first (advances `_stale_lock_turns` to 1)
            return _make_stream_turn(
                calls=[("read_file", {"path": "spec.txt"})],
                input_tokens=1_000,
                output_tokens=50,
                cache_read_tokens=1_000,
            )
        if turn_idx == 8:
            tool_outs = [str(m["content"]) for m in msgs[-2:] if m.get("role") == "tool"]
            assert any("MANDATORY DELIVERABLE SYNC GATE BLOCKED `read_file`" in o for o in tool_outs)
            # Exploratory `cat` MUST also be blocked now that `_stale_lock_turns >= 1`!
            return _make_stream_turn(
                calls=[("bash", {"command": "cat /workspace/spec.txt"})],
                input_tokens=1_000,
                output_tokens=50,
                cache_read_tokens=1_000,
            )
        if turn_idx == 9:
            tool_outs = [str(m["content"]) for m in msgs[-2:] if m.get("role") == "tool"]
            assert any("MANDATORY DELIVERABLE SYNC GATE BLOCKED EXPLORATORY BASH" in o for o in tool_outs)
            # Overwrite `output/report.md` with solved v2 -> Sync Gate MUST unlock (`revision v2`)!
            return _make_stream_turn(
                calls=[
                    (
                        "write_file",
                        {"path": "/workspace/output/report.md", "content": "# v2 OPTIMAL: 192.4 plf <= 417.0 plf\n"},
                    )
                ],
                input_tokens=1_000,
                output_tokens=50,
                cache_read_tokens=1_000,
            )
        tool_outs = [str(m["content"]) for m in msgs[-2:] if m.get("role") == "tool"]
        assert any("HARNESS SYNC GATE UNLOCKED: Verified updated deliverable revision v2" in o for o in tool_outs), f"t10: {tool_outs}"
        return _make_stream_turn(text="Synced v2 optimal deliverable (192.4 plf).")

    fake_openai = _ScriptedOpenAIClient(sync_llm)

    async def handler(session):
        mc = ModelClient(
            model_name="gemini-4-argon",
            model_api="google-cloud/gemini-4-argon",
            session=session,
            client=fake_openai,
        )
        return await solve(
            session,
            model_client=mc,
            max_task_cost_usd=0.20,
            enable_baseline_snapshot=True,
            enable_auto_audit=True,
            verify_max_rounds=0,
            scratch_root=(tmp_path / "tmp" / "_vanguard").as_posix(),
        )

    port, stop_event, server_task = await _start_ephemeral_server(handler)
    try:
        async with ws_connect(
            f"ws://127.0.0.1:{port}", max_size=16 * 1024 * 1024
        ) as ws:
            done = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "sync-gate-v2-01",
                    "instruction": "Optimize diaphragm and update /workspace/output/report.md.",
                    "workdir": "/workspace",
                    "limits": {"agent_timeout_sec": 1800, "exec_timeout_sec": 60},
                    "mcp_servers": [],
                },
            )
        assert done["type"] == "done", done
        assert "Synced v2 optimal deliverable" in done["final_message"]
        assert "v2 OPTIMAL: 192.4 plf" in (ws_dir / "output" / "report.md").read_text(encoding="utf-8")
    finally:
        stop_event.set()
        await server_task


@pytest.mark.asyncio
async def test_rate_limit_exhaustion_preserves_deliverables_without_crash(
    tmp_path: pathlib.Path,
):
    """Verifies `v1.0.0` graceful `done` exit (no NonZeroAgentExitCodeError) when 429 retries exhaust."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    evaluator = _LocalEvaluatorHarness(tmp_path)
    call_no = 0

    async def rate_limited_llm(kwargs: dict[str, Any], _idx: int) -> _FakeAsyncStream:
        nonlocal call_no
        call_no += 1
        if call_no == 1:
            return _make_stream_turn(
                text="Initial verified engineering draft: 3/0 AWG Cu.",
                calls=[
                    (
                        "write_file",
                        {
                            "path": "/workspace/output/wire_schedule.csv",
                            "content": "circuit,size\nF-1,3/0 AWG\n",
                        },
                    )
                ],
            )
        req = httpx.Request("POST", "http://localhost/v1/chat/completions")
        resp = httpx.Response(
            429,
            request=req,
            json={"error": {"message": "RESOURCE_EXHAUSTED: rate limit"}},
        )
        raise openai.RateLimitError(
            "RESOURCE_EXHAUSTED: rate limit",
            response=resp,
            body={"error": {"message": "RESOURCE_EXHAUSTED: rate limit"}},
        )

    fake_openai = _ScriptedOpenAIClient(rate_limited_llm)

    async def handler(session):
        mc = ModelClient(
            model_name="gemini-4-argon",
            model_api="google-cloud/gemini-4-argon",
            session=session,
            client=fake_openai,
            retry_waits=(0.01, 0.01),
        )
        return await solve(
            session,
            model_client=mc,
            enable_baseline_snapshot=False,
            enable_auto_audit=False,
            verify_max_rounds=0,
        )

    port, stop_event, server_task = await _start_ephemeral_server(handler)
    try:
        async with ws_connect(f"ws://127.0.0.1:{port}") as ws:
            done = await evaluator.drive_session(
                ws,
                {
                    "type": "task",
                    "protocol": 1,
                    "session": "ratelimit-graceful-01",
                    "instruction": "Size feeder F-1.",
                    "workdir": "/workspace",
                    "limits": {"agent_timeout_sec": 600, "exec_timeout_sec": 60},
                    "mcp_servers": [],
                },
            )
        assert done["type"] == "done"
        assert "3/0 AWG Cu" in done["final_message"]
        assert (ws_dir / "output" / "wire_schedule.csv").is_file()
    finally:
        stop_event.set()
        await server_task
