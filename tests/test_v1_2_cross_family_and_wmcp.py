# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Unit and async integration tests for PLE-Vanguard v1.2.0 Cross-Family & World-MCP Hardening.

Covers:
1. `gemini-4-neon` `xhigh` effort support vs `gemini-4-carbon`/`gemini-4-argon`/`gemini-3.8-flash`
   `high` clamping and `VanguardAgent._select_turn_effort`.
2. 11-model (plus Hydrogen) pricing matrix in `estimate_call_cost_usd` (`neon`, `hydrogen`,
   `carbon` intro/standard + >200k 2x cliff, `argon`, `3.8-flash`, `3.5-flash-lite`, `3.1-pro`,
   `claude-opus-5-5`, `glm-5.2`, `gemma-4-26b`, `gpt-oss-120b`, `llama-4-maverick`).
3. Gemma 4 leaked `<|tool_call|>` / `<tool_call>` / `<|"|>` extraction, double-stringified JSON &
   Python literal (`True`/`False`/`None`/trailing-comma) coercion (`coerce_tool_args`),
   `<thought>`-only non-leaking `visible_text` in `agent_loop` & `context_compactor`, and
   `provider_specific_fields` (`thought_signature`) preservation in `challenger.py`.
4. `MCPSupervisor` verb-stripped service namespace clustering (`plane`, `mail`, `chat`,
   `calendar` without `list_`/`send_` fragmentation), `inputSchema` scalar coercion + compact
   schema error hints, `evaluate_pre_completion_gate` (`UNREAD_CHANNEL`, `SHALLOW_LIST_ONLY`,
   `FAILED_WRITE_UNRESOLVED`, `MISSING_READBACK`, `VERIFIED`), `max_mcp_gate_blocks=2` cap,
   and post-MCP dual-path `/filesystem/` <-> `/filesystem/filesystem/` synchronization.
5. `safe_edit_file` & `WorkspaceTools.edit_file` indentation-normalized unique fallback (with
   base-indent alignment), `.py` `ast.parse` `SyntaxError` rejection, and ~25-line numbered
   `difflib` window echo on `0` or `>1` matches.
6. `eng_toolkit.upv_star_factor` `< 1e-14` precision at `|d - e| = 1.5e-8` and across `[0, 0.1]`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from decimal import Decimal, getcontext
import json
from pathlib import Path
import re
import sys
import types
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import vanguard  # noqa: E402
from vanguard import eng_toolkit as tk  # noqa: E402
from vanguard.agent_loop import VANGUARD_CONTROL_TOOLS, VanguardAgent, safe_edit_file  # noqa: E402
from vanguard.challenger import _normalize_completion_response, _normalize_tool_calls  # noqa: E402
from vanguard.context_compactor import ContextCompactor  # noqa: E402
from vanguard.mcp_supervisor import MCPSupervisor, evaluate_pre_completion_gate  # noqa: E402
from vanguard.model_client import (  # noqa: E402
    ModelClient,
    StreamReply,
    coerce_tool_args,
    detect_profile,
    estimate_call_cost_usd,
    extract_leaked_tool_calls,
    normalize_assistant_turn,
)
from vanguard.prompts import COMMIT_FINAL_SUMMARY_DESCRIPTION, WRAP_UP_PROMPT  # noqa: E402
from vanguard.protocol_bridge import Session, WorkspaceTools  # noqa: E402


# ---------------------------------------------------------------------------
# In-Memory Session & Mock Stream Helpers
# ---------------------------------------------------------------------------


class _V12Session(Session):
    def __init__(
        self,
        *,
        instruction: str = "Complete multi-channel PE review.",
        workdir: str = "/workspace",
        time_limit_sec: float | None = 1800.0,
        mcp_servers: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(
            ws=None,
            task={
                "type": "task",
                "protocol": 1,
                "session": "v12_test_sess",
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
        self.exec_commands: list[str] = []
        self.http_fn: Any = None
        self.logs: list[str] = []

    async def send(self, message: dict[str, Any]) -> None:
        if message.get("type") == "log":
            self.logs.append(str(message.get("text") or ""))

    async def request(self, kind: str, **fields: Any) -> dict[str, Any]:
        if kind == "exec":
            self.exec_commands.append(str(fields.get("command") or ""))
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


def _stream_from_turn(
    *,
    text: str = "",
    calls: list[tuple[str, Any]] | None = None,
    finish_reason: str | None = None,
) -> _MockStream:
    chunks: list[_Chunk] = []
    if text:
        chunks.append(_Chunk(choices=[_Choice(delta=_Delta(content=text))]))
    if calls:
        tc = [
            {
                "index": idx,
                "id": f"call_v12_{idx + 1}",
                "type": "function",
                "function": {
                    "name": cname,
                    "arguments": cargs if isinstance(cargs, str) else json.dumps(cargs),
                },
            }
            for idx, (cname, cargs) in enumerate(calls)
        ]
        chunks.append(_Chunk(choices=[_Choice(delta=_Delta(tool_calls=tc))]))
    fin = finish_reason or ("tool_calls" if calls else "stop")
    chunks.append(
        _Chunk(
            choices=[_Choice(delta=_Delta(), finish_reason=fin)],
            usage={
                "prompt_tokens": 1_000,
                "completion_tokens": 80,
                "prompt_tokens_details": {"cached_tokens": 800},
            },
        )
    )
    return _MockStream(chunks)


# ---------------------------------------------------------------------------
# 1. Neon `xhigh` Effort vs Carbon/Argon `high` Clamping & 11-Model Pricing
# ---------------------------------------------------------------------------


def test_neon_xhigh_profile_vs_carbon_argon_high_clamping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert vanguard.__version__ == "2.1.0"

    for xhigh_model in (
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-helium",
    ):
        prof_x = detect_profile(xhigh_model, f"google-cloud/{xhigh_model}")
        assert prof_x.family == "gemini"
        assert prof_x.allow_xhigh is True
        assert prof_x.default_effort == "xhigh"
        assert prof_x.default_max_output_tokens == 65536
        assert prof_x.normalize_effort(None) == "xhigh"
        assert prof_x.normalize_effort("xhigh") == "xhigh"
        assert prof_x.normalize_effort("max") == "xhigh"
        assert prof_x.normalize_effort("high") == "high"
        assert prof_x.normalize_effort("medium") == "medium"

    for clamped_model in (
        "gemini-4-carbon",
        "gemini-4-argon",
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
    ):
        prof = detect_profile(clamped_model, f"google-cloud/{clamped_model}")
        assert prof.family == "gemini"
        assert prof.allow_xhigh is False
        assert prof.default_effort == "high"
        assert prof.normalize_effort("xhigh") == "high"
        assert prof.normalize_effort("max") == "high"
        assert prof.normalize_effort("medium") == "medium"

    # Verify VanguardAgent._select_turn_effort uses `xhigh` on triage/error/wrap-up for Neon
    monkeypatch.setenv("ADAPTIVE_EFFORT", "1")
    sess = _V12Session()
    mc_neon = ModelClient(
        model_name="gemini-4-neon",
        model_api="google-cloud/gemini-4-neon",
        session=sess,
    )
    assert mc_neon.build_chat_kwargs([{"role": "user", "content": "hi"}])[
        "reasoning_effort"
    ] == "xhigh"

    agent_neon = VanguardAgent(
        sess,
        model_client=mc_neon,
        max_turns=80,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    assert agent_neon._select_turn_effort(1) == "xhigh"
    assert agent_neon._select_turn_effort(2) == "xhigh"
    assert agent_neon._select_turn_effort(5) == "medium"
    agent_neon._needs_high_effort_next = True
    assert agent_neon._select_turn_effort(5) == "xhigh"
    agent_neon._needs_high_effort_next = False
    assert agent_neon._select_turn_effort(5, is_wrap_up=True) == "xhigh"
    assert agent_neon._select_turn_effort(80) == "xhigh"


def test_11_model_cost_estimation_including_neon_hydrogen_and_carbon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARGON_PRICING_TIER", raising=False)

    # 1. Neon: $3.00 uncached / $0.15 cached / $15.00 output per 1M
    assert estimate_call_cost_usd("gemini-4-neon", 100_000, 10_000, 60_000) == pytest.approx(
        (40_000 * 3.00 + 60_000 * 0.15 + 10_000 * 15.00) / 1_000_000.0, abs=1e-9
    )
    # 2. Hydrogen: $1.50 uncached / $0.075 cached / $7.50 output per 1M
    assert estimate_call_cost_usd(
        "google-cloud/gemini-4-hydrogen", 100_000, 10_000, 60_000
    ) == pytest.approx(
        (40_000 * 1.50 + 60_000 * 0.075 + 10_000 * 7.50) / 1_000_000.0, abs=1e-9
    )
    # 3. Carbon Intro (unset) vs Standard (#761530 fixed Pareto in submission.yaml)
    assert estimate_call_cost_usd("gemini-4-carbon", 100_000, 10_000, 60_000) == pytest.approx(
        0.186, abs=1e-9
    )
    assert estimate_call_cost_usd("gemini-4-carbon", 250_000, 10_000, 250_000) == pytest.approx(
        0.25, abs=1e-9
    )
    monkeypatch.setenv("ARGON_PRICING_TIER", "standard")
    assert estimate_call_cost_usd(
        "google-cloud/gemini-4-carbon", 100_000, 10_000, 60_000
    ) == pytest.approx(0.372, abs=1e-9)

    # 4-12: Remaining 9 competition models (#761530 official fixed Pareto rates with ARGON_PRICING_TIER=standard)
    expected_single_1m = {
        "google-cloud/gemini-4-argon": (4.00 + 20.00),
        "google-cloud/gemini-3.8-flash": (1.50 + 7.50),
        "gemini/gemini-3.5-flash-lite": (0.10 + 0.40),
        "google-cloud/gemini-3.1-pro-preview": (4.00 + 18.00),  # 1M > 200k -> $4 / $18
        "google-cloud/claude-opus-5-5": (4.00 + 20.00),
        "google-cloud/glm-5.2": (1.40 + 4.40),
        "google-cloud/gemma-4-26b": (0.15 + 0.60),
        "google-cloud/gpt-oss-120b": (0.09 + 0.36),
        "google-cloud/llama-4-maverick": (0.35 + 1.15),
    }
    for m_id, exp in expected_single_1m.items():
        in_tok = 1_000_000 if "argon" not in m_id else 100_000
        scale = 1.0 if "argon" not in m_id else 0.1
        if "argon" in m_id:
            assert estimate_call_cost_usd(m_id, in_tok, 100_000, 0) == pytest.approx(
                scale * exp, abs=1e-9
            )
        else:
            assert estimate_call_cost_usd(m_id, 1_000_000, 1_000_000, 0) == pytest.approx(
                exp, abs=1e-9
            )


# ---------------------------------------------------------------------------
# 2. Gemma 4 Tool-Tag Rescue, Python Dict Coercion & Micro-Fixes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gemma_leaked_tool_call_extraction_and_argument_coercion() -> None:
    # 1. Double-stringified JSON, trailing commas, Python True/False/None, Gemma <|"|> quotes
    double_json = json.dumps('{"tool": "plane__list_issues", "arguments": {"limit": 10}}')
    assert coerce_tool_args(double_json) == {
        "tool": "plane__list_issues",
        "arguments": {"limit": 10},
    }
    assert coerce_tool_args('{"path": "/workspace/out.py", "append": false, }') == {
        "path": "/workspace/out.py",
        "append": False,
    }
    assert coerce_tool_args(
        "{'command': 'python3 solve.py', ' flag': None, 'ok': True, 'retry': False,}"
    ) == {
        "command": "python3 solve.py",
        " flag": None,
        "ok": True,
        "retry": False,
    }
    assert coerce_tool_args(
        '{command:<|"|>python3 -c "print(1728)"<|"|>, timeout_sec: 45}'
    ) == {
        "command": 'python3 -c "print(1728)"',
        "timeout_sec": 45,
    }
    # Truncated JSON must still return None (never silently swallowed)
    assert coerce_tool_args('{"command": "unclosed') is None

    # 2. Leaked native `<|tool_call|>`, `<|tool_call>...<tool_call|>`, and `<|channel>thought...<channel|>` extraction
    valid = {"bash", "mcp_call", "read_file"}
    raw_gemma_content = (
        "<thought>Wait, do NOT run <|tool_call|>call:bash{command:'rm -rf /'}<|/tool_call|>.\n"
        "Instead inspect extracted JSON.</thought>\n"
        "Running verification script now.\n"
        "<|tool_call|>call:bash{command:<|\"|>python3 /tmp/_vanguard/check.py<|\"|>, timeout_sec: 30}<|/tool_call|>"
    )
    msg = normalize_assistant_turn(
        {"role": "assistant", "content": raw_gemma_content}, valid_tools=valid
    )
    assert msg["content"] == "Running verification script now."
    assert len(msg["tool_calls"]) == 1
    assert msg["tool_calls"][0]["function"]["name"] == "bash"
    assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {
        "command": "python3 /tmp/_vanguard/check.py",
        "timeout_sec": 30,
    }

    raw_gemma4_wire = (
        "<|channel>thought\nCheck workspace first, never <|tool_call>call:bash{command:'false'}<tool_call|>.<channel|>"
        "<|tool_call>call:bash{command:<|\"|>ls -la /filesystem<|\"|>}<tool_call|>"
    )
    msg_wire = normalize_assistant_turn(
        {"role": "assistant", "content": raw_gemma4_wire}, valid_tools=valid
    )
    assert msg_wire["content"] is None
    assert len(msg_wire["tool_calls"]) == 1
    assert msg_wire["tool_calls"][0]["function"]["name"] == "bash"
    assert json.loads(msg_wire["tool_calls"][0]["function"]["arguments"]) == {
        "command": "ls -la /filesystem"
    }

    # XML `<tool_call>` with nested `mcp_call` arguments
    xml_calls, rem = extract_leaked_tool_calls(
        '<tool_call>{"name": "mcp_call", "arguments": {"tool": "plane__get_issue", "arguments": {"id": "42"}}}</tool_call>',
        valid_tools=valid,
    )
    assert rem == ""
    assert len(xml_calls) == 1
    assert xml_calls[0]["name"] == "mcp_call"
    assert xml_calls[0]["parsed_arguments"] == {
        "tool": "plane__get_issue",
        "arguments": {"id": "42"},
    }

    # 3. End-to-end streaming rescue through `ModelClient.complete`
    class FakeGemmaCompletions:
        async def create(self, **kwargs: Any) -> _MockStream:
            return _stream_from_turn(
                text=(
                    "<thought>Need to read spec.</thought>"
                    "<|tool_call|>call:read_file{'path': '/workspace/spec.md', 'limit': 100,}<|/tool_call|>"
                ),
                finish_reason="stop",
            )

    sess = _V12Session()
    mc = ModelClient(
        model_name="gemma-4-26b",
        model_api="google-cloud/gemma-4-26b",
        session=sess,
        client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=FakeGemmaCompletions())
        ),
    )
    reply = await mc.complete(
        [{"role": "user", "content": "Read spec."}],
        tools=WorkspaceTools.tool_schemas(),
    )
    assert reply.finish_reason == "tool_calls"
    assert reply.visible_text == ""
    assert len(reply.calls) == 1
    assert reply.calls[0]["name"] == "read_file"
    assert reply.calls[0]["parsed_arguments"] == {
        "path": "/workspace/spec.md",
        "limit": 100,
    }
    hist_msg = reply.to_message()
    assert hist_msg["content"] is None
    assert hist_msg["tool_calls"][0]["function"]["name"] == "read_file"


@pytest.mark.asyncio
async def test_thought_only_reply_never_leaks_and_challenger_preserves_psf() -> None:
    # 1. Challenger preserves `provider_specific_fields` alongside `extra_content`
    norm_tc = _normalize_tool_calls(
        [
            {
                "id": "tc_psf_1",
                "type": "function",
                "function": {
                    "name": "read_file",
                    "arguments": "{'path': '/workspace/out.md',}",
                },
                "extra_content": {"google": {"thought_signature": "SIG_DIRECT"}},
                "provider_specific_fields": {"thought_signature": "SIG_LITELLM"},
            }
        ]
    )
    assert norm_tc[0]["_parsed_args"] == {"path": "/workspace/out.md"}
    assert norm_tc[0]["extra_content"]["google"]["thought_signature"] == "SIG_DIRECT"
    assert norm_tc[0]["provider_specific_fields"]["thought_signature"] == "SIG_LITELLM"

    norm_resp = _normalize_completion_response(
        {
            "role": "assistant",
            "content": "<thought>internal check</thought>VERDICT: PASS\nSUMMARY: OK",
            "provider_specific_fields": {"thought_signature": "MSG_SIG"},
        }
    )
    assert norm_resp is not None
    assistant_msg, vis_txt, _ = norm_resp
    assert "internal check" not in vis_txt
    assert assistant_msg["provider_specific_fields"] == {"thought_signature": "MSG_SIG"}

    # 2. `<thought>`-only reply in `VanguardAgent` and `ContextCompactor` never leaks `<thought>`
    sess = _V12Session()
    sess.draft_final_message = "Verified Beam Design: W18x35 (445 mm)."

    class ThoughtOnlyCompletions:
        async def create(self, **kwargs: Any) -> _MockStream:
            return _stream_from_turn(
                text="<thought>pure internal thought with zero visible text</thought>",
                finish_reason="stop",
            )

    mc = ModelClient(
        model_name="gemma-4-26b",
        session=sess,
        client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=ThoughtOnlyCompletions())
        ),
    )
    agent = VanguardAgent(
        sess,
        model_client=mc,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
        verify_max_rounds=0,
    )
    final_ans = await agent.run()
    assert "<thought>" not in final_ans
    assert final_ans == "Verified Beam Design: W18x35 (445 mm)."

    compactor = ContextCompactor(mc, keep_recent_groups=1)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "bash", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
        {"role": "assistant", "content": "step 2"},
    ]
    compacted = await compactor.compact(msgs, force=True, deadline_sec=30.0)
    assert "<thought>" not in str(compacted[1]["content"])


def test_normalize_assistant_turn_canonicalizes_truncated_arguments() -> None:
    raw_msg: dict[str, Any] = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_trunc_1",
                "type": "function",
                "function": {
                    "name": "bash",
                    "arguments": '{"cmd": "unclosed',
                },
            },
            {
                "id": "call_ok_2",
                "type": "function",
                "function": {
                    "name": "bash",
                    "arguments": "{'cmd': 'pwd',}",
                },
            },
        ],
    }
    norm = normalize_assistant_turn(raw_msg, valid_tools={"bash"})
    assert norm["tool_calls"][0]["function"]["arguments"] == "{}"
    assert json.loads(norm["tool_calls"][0]["function"]["arguments"]) == {}
    assert json.loads(norm["tool_calls"][1]["function"]["arguments"]) == {"cmd": "pwd"}
    # Original input dict must remain untouched
    assert raw_msg["tool_calls"][0]["function"]["arguments"] == '{"cmd": "unclosed'


def test_inspect_tabular_schemas_xlsx_formula_error_cells(tmp_path: Path) -> None:
    import zipfile

    xlsx_path = tmp_path / "calc_errors.xlsx"
    try:
        import openpyxl  # type: ignore
    except ImportError:
        openpyxl = None  # type: ignore[assignment]

    if openpyxl is not None:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "SheetErr"
        ws.append(["Feeder", "Status", "Ratio"])
        ws.append(["FDR-A", "#REF!", "=#REF!*1.25"])
        ws.append(["FDR-B", "#DIV/0!", "=100/0"])
        wb.save(str(xlsx_path))
        wb.close()
        wb_direct = tk.inspect_xlsx_workbook(str(xlsx_path))
        assert wb_direct["backend"] == "openpyxl+ooxml"
    else:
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
        wb_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="SheetErr" sheetId="1" r:id="rId1"/></sheets>'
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
        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<sheetData>"
            '<row r="1"><c r="A1" t="inlineStr"><is><t>Feeder</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>Status</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>FDR-A</t></is></c>'
            '<c r="B2" t="e"><f>#REF!*1.25</f><v>#REF!</v></c></row>'
            '<row r="3"><c r="A3" t="inlineStr"><is><t>FDR-B</t></is></c>'
            '<c r="B3" t="e"><f>100/0</f><v>#DIV/0!</v></c></row>'
            "</sheetData></worksheet>"
        )
        with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", root_rels)
            zf.writestr("xl/workbook.xml", wb_xml)
            zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
            zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)

    schemas = tk.inspect_tabular_schemas(tmp_path)
    xlsx_entries = [s for s in schemas if s.get("format") == "xlsx"]
    assert len(xlsx_entries) == 1
    err_cells = xlsx_entries[0]["formula_error_cells"]
    assert isinstance(err_cells, list) and len(err_cells) >= 2
    joined_errs = " | ".join(err_cells)
    assert "#REF!" in joined_errs
    assert "#DIV/0!" in joined_errs


# ---------------------------------------------------------------------------
# 3. MCPSupervisor Clustering, Schema Coercion & Pre-Completion Gate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_verb_stripped_clustering_scalar_coercion_and_pre_completion_gate() -> None:
    server_tools: dict[str, list[dict[str, Any]]] = {
        "plane": [
            {
                "name": "list_issues",
                "description": "List tracker issues.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer"},
                        "include_archived": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "get_issue",
                "description": "Get full issue body and comments.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"issue_id": {"type": "integer"}},
                    "required": ["issue_id"],
                },
            },
            {
                "name": "update_issue",
                "description": "Update issue state and hours.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "issue_id": {"type": "integer"},
                        "hours": {"type": "number"},
                        "closed": {"type": "boolean"},
                        "state": {"type": "string", "enum": ["open", "in_progress", "closed"]},
                    },
                    "required": ["issue_id", "state"],
                },
            },
        ],
        "mail": [
            {
                "name": "list_messages",
                "description": "List folder emails.",
                "inputSchema": {"type": "object", "properties": {"folder": {"type": "string"}}},
            },
            {
                "name": "get_message",
                "description": "Read email body.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"msg_id": {"type": "string"}},
                    "required": ["msg_id"],
                },
            },
            {
                "name": "send_email",
                "description": "Send email disposition.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"to": {"type": "string"}, "body": {"type": "string"}},
                    "required": ["to", "body"],
                },
            },
        ],
        "chat": [
            {
                "name": "list_channels",
                "description": "List chat channels.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_channel_messages",
                "description": "Read channel messages.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"channel": {"type": "string"}},
                    "required": ["channel"],
                },
            },
            {
                "name": "post_message",
                "description": "Post chat message.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"channel": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["channel", "text"],
                },
            },
        ],
        "calendar": [
            {
                "name": "list_events",
                "description": "List milestone events.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_event",
                "description": "Get event details.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"event_id": {"type": "string"}},
                    "required": ["event_id"],
                },
            },
        ],
    }

    received_calls: list[tuple[str, str, dict[str, Any]]] = []

    async def http_router(fields: dict[str, Any]) -> dict[str, Any]:
        url = str(fields["url"])
        srv = url.rstrip("/").rsplit("/", 1)[-1]
        rpc = json.loads(base64.b64decode(fields["body_b64"]).decode("utf-8"))
        method = rpc.get("method")
        rid = rpc.get("id")
        if method == "initialize":
            body = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-06-18"}}
            return {
                "ok": True,
                "status": 200,
                "headers": {"Mcp-Session-Id": f"sid-{srv}"},
                "body_b64": base64.b64encode(json.dumps(body).encode()).decode("ascii"),
                "truncated": False,
            }
        if method == "notifications/initialized":
            return {"ok": True, "status": 202, "headers": {}, "body_b64": "", "truncated": False}
        if method == "tools/list":
            body = {"jsonrpc": "2.0", "id": rid, "result": {"tools": server_tools[srv]}}
            return {
                "ok": True,
                "status": 200,
                "headers": {},
                "body_b64": base64.b64encode(json.dumps(body).encode()).decode("ascii"),
                "truncated": False,
            }
        if method == "tools/call":
            tname = rpc["params"]["name"]
            targs = rpc["params"]["arguments"]
            received_calls.append((srv, tname, targs))
            if srv == "calendar" and tname == "list_events":
                payload = "[]"
            elif tname.startswith("list_"):
                payload = json.dumps([{"id": "ITEM-1", "title": "RFI Addendum"}])
            else:
                payload = json.dumps({"ok": True, "tool": tname, "args": targs})
            body = {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "content": [{"type": "text", "text": payload}],
                    "isError": False,
                },
            }
            return {
                "ok": True,
                "status": 200,
                "headers": {},
                "body_b64": base64.b64encode(json.dumps(body).encode()).decode("ascii"),
                "truncated": False,
            }
        return {"ok": True, "status": 400, "headers": {}, "body_b64": "", "truncated": False}

    sess = _V12Session(
        mcp_servers=[
            {"name": s, "url": f"http://127.0.0.1:8090/{s}"}
            for s in ("plane", "mail", "chat", "calendar")
        ]
    )
    sess.http_fn = http_router

    sup = MCPSupervisor(sess)
    await sup.start_all()

    # 1. Verb-stripped clustering: NO `list`, `get`, `send`, `post`, `update` fragmentation!
    assert sorted(sup.namespaces.keys()) == ["calendar", "chat", "mail", "plane"]
    assert sup.distinct_app_prefixes() == ["calendar", "chat", "mail", "plane"]
    assert all(st.is_stateful for st in sup.namespaces.values())

    # 2. Initial gate: all 4 channels unread -> UNREAD_CHANNEL
    ok0, msg0 = evaluate_pre_completion_gate(sup)
    assert ok0 is False
    assert msg0.count("BLOCK: UNREAD_CHANNEL") == 4

    # 3. `inputSchema` scalar coercion (JSON string arguments + "42"->42, "12.5"->12.5, "true"->True)
    list_out = await sup.mcp_call(
        "plane__list_issues",
        arguments='{"limit": "42", "include_archived": "false"}',
    )
    assert "ITEM-1" in str(list_out)
    assert received_calls[-1] == (
        "plane",
        "list_issues",
        {"limit": 42, "include_archived": False},
    )

    # Missing required key -> compact schema hint WITH enum values & zero RPC call
    err_out = await sup.mcp_call("plane__update_issue", arguments={"issue_id": "42"})
    assert isinstance(err_out, str) and "missing=['state']" in err_out
    assert "issue_id:integer*" in err_out
    assert "state:string[open|in_progress|closed]*" in err_out
    assert sup.namespaces["plane"].write_errors == 1

    # Gate catches FAILED_WRITE_UNRESOLVED on plane, SHALLOW_LIST_ONLY after mail list, empty list PASS on calendar
    await sup.mcp_call("mail__list_messages", arguments={"folder": "INBOX"})
    await sup.mcp_call("chat__list_channels", arguments={})
    await sup.mcp_call("chat__get_channel_messages", arguments={"channel": "eng"})
    await sup.mcp_call("calendar__list_events", arguments={})  # returns [] -> non_empty_lists == 0!

    ok1, msg1 = sup.evaluate_pre_completion_gate()
    assert ok1 is False
    assert "FAILED_WRITE_UNRESOLVED" in msg1  # plane
    assert "SHALLOW_LIST_ONLY" in msg1  # mail
    assert "`calendar`" in msg1 and "| **PASS** |" in msg1

    # Complete detail reads + valid coerced write on plane -> triggers MISSING_READBACK until read-back!
    await sup.mcp_call("mail__get_message", arguments={"msg_id": "M-1"})
    await sup.mcp_call("plane__get_issue", arguments={"issue_id": "42"})
    upd_out = await sup.mcp_call(
        "plane__update_issue",
        arguments={"issue_id": "42", "hours": "12.5", "closed": "true", "state": "closed"},
    )
    assert '"ok": true' in str(upd_out)
    assert received_calls[-1][2] == {
        "issue_id": 42,
        "hours": 12.5,
        "closed": True,
        "state": "closed",
    }
    assert sup.namespaces["plane"].dirty_unverified is True

    ok2, msg2 = sup.evaluate_pre_completion_gate()
    assert ok2 is False
    assert "MISSING_READBACK" in msg2

    # Read-back after write clears `dirty_unverified` -> Gate returns (True, ...)
    await sup.mcp_call("plane__get_issue", arguments={"issue_id": "42"})
    assert sup.namespaces["plane"].dirty_unverified is False
    ok3, msg3 = sup.evaluate_pre_completion_gate()
    assert ok3 is True
    assert "BLOCK:" not in msg3


@pytest.mark.asyncio
async def test_agent_loop_mcp_gate_caps_at_2_blocks_and_runs_post_mcp_dual_sync() -> None:
    mcp_tools = [
        {
            "name": "list_issues",
            "description": "List issues.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "get_issue",
            "description": "Read issue.",
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
            },
        },
        {
            "name": "update_issue",
            "description": "Update issue.",
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
            },
        },
    ]

    async def mcp_http(fields: dict[str, Any]) -> dict[str, Any]:
        rpc = json.loads(base64.b64decode(fields["body_b64"]).decode("utf-8"))
        m = rpc.get("method")
        rid = rpc.get("id")
        if m == "initialize":
            body = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-06-18"}}
            return {
                "ok": True,
                "status": 200,
                "headers": {"Mcp-Session-Id": "s1"},
                "body_b64": base64.b64encode(json.dumps(body).encode()).decode("ascii"),
                "truncated": False,
            }
        if m == "notifications/initialized":
            return {"ok": True, "status": 202, "headers": {}, "body_b64": "", "truncated": False}
        if m == "tools/list":
            body = {"jsonrpc": "2.0", "id": rid, "result": {"tools": mcp_tools}}
            return {
                "ok": True,
                "status": 200,
                "headers": {},
                "body_b64": base64.b64encode(json.dumps(body).encode()).decode("ascii"),
                "truncated": False,
            }
        body = {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {"content": [{"type": "text", "text": '[{"id": 7}]'}], "isError": False},
        }
        return {
            "ok": True,
            "status": 200,
            "headers": {},
            "body_b64": base64.b64encode(json.dumps(body).encode()).decode("ascii"),
            "truncated": False,
        }

    sess = _V12Session(
        instruction="Check Plane issues and summarize.",
        mcp_servers=[{"name": "plane", "url": "http://127.0.0.1:8095/plane"}],
    )
    sess.http_fn = mcp_http

    turn_n = 0

    class StubbornAgentCompletions:
        async def create(self, **kwargs: Any) -> _MockStream:
            nonlocal turn_n
            turn_n += 1
            if turn_n == 1:
                # Mutate without read-back -> triggers MISSING_READBACK on block #1
                return _stream_from_turn(
                    calls=[("plane__update_issue", {"id": "7"})]
                )
            if turn_n == 2:
                return _stream_from_turn(text="Attempt done #1 (still dirty).")
            if turn_n == 3:
                assert "WORLD-MCP PRE-COMPLETION GATE" in str(
                    kwargs["messages"][-1]["content"]
                )
                return _stream_from_turn(text="Attempt done #2 (still dirty).")
            # Turn 4: after 2 blocks (`max_mcp_gate_blocks=2`), gate MUST release without looping!
            assert "WORLD-MCP PRE-COMPLETION GATE" in str(
                kwargs["messages"][-1]["content"]
            )
            return _stream_from_turn(text="Final summary after 2 gate blocks.")

    mc = ModelClient(
        model_name="gemini-3.5-flash-lite",
        session=sess,
        client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=StubbornAgentCompletions())
        ),
    )
    agent = VanguardAgent(
        sess,
        model_client=mc,
        enable_baseline_snapshot=False,
        enable_auto_audit=True,
        verify_max_rounds=0,
        max_mcp_gate_blocks=2,
    )
    ans = await agent.run()
    assert ans == "Final summary after 2 gate blocks."
    assert agent._mcp_pre_done_blocks == 2
    assert turn_n == 4
    # Post-MCP dual-path sync command must have been invoked because `last_write_seq > 0`
    assert any("sync_dual_filesystem_paths" in cmd for cmd in sess.exec_commands)


# ---------------------------------------------------------------------------
# 4. `safe_edit_file` Indent Normalization, `.py` AST Guard & `difflib` Echo
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_safe_edit_file_indent_fallback_ast_guard_and_difflib_window(
    tmp_path: Path,
) -> None:
    py_file = tmp_path / "solver.py"
    lines = [f"# header line {i}" for i in range(1, 22)] + [
        "class DiaphragmSolver:",
        "    def compute_shear(self, force_kip: float, length_ft: float) -> float:",
        "        unit_shear_plf = (force_kip * 1000.0) / length_ft",
        "        margin = 540.0 - unit_shear_plf",
        "        return margin",
    ] + [f"# footer line {i}" for i in range(1, 15)]
    original_src = "\n".join(lines) + "\n"
    py_file.write_text(original_src, encoding="utf-8")

    # 1. Sliding-window indentation drift (4 spaces in old/new vs 8 spaces in file) -> rescued & re-indented!
    ok_indent, msg_indent = safe_edit_file(
        py_file,
        old_text=(
            "    unit_shear_plf = (force_kip * 1000.0) / length_ft\n"
            "    margin = 540.0 - unit_shear_plf"
        ),
        new_text=(
            "    unit_shear_plf = (force_kip * 1000.0) / length_ft\n"
            "    margin = 620.0 - unit_shear_plf"
        ),
    )
    assert ok_indent is True, msg_indent
    assert "indentation-normalized" in msg_indent
    updated_src = py_file.read_text(encoding="utf-8")
    assert "        margin = 620.0 - unit_shear_plf\n" in updated_src

    # 2. `.py` SyntaxError guard: rejects broken syntax BEFORE writing to disk!
    ok_syn, msg_syn = safe_edit_file(
        py_file,
        old_text="        margin = 620.0 - unit_shear_plf",
        new_text="        margin = (620.0 - unit_shear_plf",  # unclosed '('
    )
    assert ok_syn is False
    assert "SyntaxError" in msg_syn
    assert py_file.read_text(encoding="utf-8") == updated_src  # Untouched!

    # 3. Genuine mismatch (`0` matches) echoes closest ~25-line numbered `L<n>:` window via `difflib`
    sess = _V12Session(workdir="/workspace")
    sess.files["/workspace/solver.py"] = updated_src.encode("utf-8")
    wtools = WorkspaceTools(sess)

    err_miss = await wtools.edit_file(
        "solver.py",
        old_text="unit_shear_plf = (force_kip * 9999.0) / span_m\nmargin = 100.0 - unit_shear_plf",
        new_text="margin = 0.0",
    )
    assert err_miss.startswith("error:")
    assert "Closest lines L" in err_miss
    assert "L24:         unit_shear_plf = (force_kip * 1000.0) / length_ft" in err_miss


# ---------------------------------------------------------------------------
# 5. `upv_star_factor` `< 1e-14` Accuracy & Synthesis Prompt Hygiene
# ---------------------------------------------------------------------------


def test_upv_star_factor_sub_1e14_accuracy_at_near_equal_rates() -> None:
    getcontext().prec = 60

    def exact_decimal_upv_star(d_str: str, e_str: str, n_yr: int) -> float:
        d_dec = Decimal(d_str)
        e_dec = Decimal(e_str)
        q_dec = (Decimal(1) + e_dec) / (Decimal(1) + d_dec)
        total = sum((q_dec**t for t in range(1, n_yr + 1)), Decimal(0))
        return float(total)

    # Explicit required probe: |d - e| = 1.5e-8 over N = 25 years
    d_val = 0.03
    e_val = 0.03 - 1.5e-8
    ref_exact = exact_decimal_upv_star("0.03", "0.029999985", 25)
    got = tk.upv_star_factor(d_val, e_val, 25)
    rel_err = abs(got - ref_exact) / ref_exact
    assert rel_err < 1e-14, f"Expected rel_err < 1e-14 at |d-e|=1.5e-8, got {rel_err}"

    # Sweep across every regime from 0 to 0.05 (covering both sides of 1e-6 threshold)
    for diff_str in (
        "0",
        "1e-15",
        "1.5e-11",
        "1.5e-8",
        "5e-7",
        "9.9e-7",
        "1.01e-6",
        "1e-5",
        "1e-3",
        "0.02",
    ):
        for sign in (1, -1):
            e_dec = Decimal("0.03") + Decimal(sign) * Decimal(diff_str)
            ref = exact_decimal_upv_star("0.03", str(e_dec), 25)
            actual = tk.upv_star_factor(0.03, float(e_dec), 25)
            r_err = abs(actual - ref) / ref
            assert r_err < 1e-14, f"Failed <1e-14 at diff={sign}*{diff_str}: {r_err}"


def test_v1_2_synthesis_prompts_and_lf_clean_room_hygiene() -> None:
    for text_blob in (WRAP_UP_PROMPT, COMMIT_FINAL_SUMMARY_DESCRIPTION):
        assert "US Customary + SI" in text_blob
        assert "[SUPERSEDED - EXCLUDED]" in text_blob
        assert "scattergunning" in text_blob.lower()
        assert "read-back" in text_blob.lower()

    assert VANGUARD_CONTROL_TOOLS[0]["function"]["name"] == "commit_final_summary"
    assert (
        VANGUARD_CONTROL_TOOLS[0]["function"]["description"]
        == COMMIT_FINAL_SUMMARY_DESCRIPTION
    )
    assert (
        "readonly_namespaces"
        in VANGUARD_CONTROL_TOOLS[0]["function"]["parameters"]["properties"]
    )

    # Verify LF-only and zero task-ID / secret contamination across all modified/new files
    checked_files = [
        "src/vanguard/__init__.py",
        "src/vanguard/model_client.py",
        "src/vanguard/mcp_supervisor.py",
        "src/vanguard/protocol_bridge.py",
        "src/vanguard/agent_loop.py",
        "src/vanguard/context_compactor.py",
        "src/vanguard/challenger.py",
        "src/vanguard/container_audit.py",
        "src/vanguard/prompts.py",
        "src/vanguard/eng_toolkit.py",
        "tests/test_v1_1_orchestrator.py",
        "tests/test_v1_2_cross_family_and_wmcp.py",
    ]
    for rel in checked_files:
        raw = (REPO_ROOT / rel).read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {rel}"
        assert re.search(rb"\bpilot_[0-9]+\b|\btask_[0-9]{3,}\b", raw) is None


def test_audit_xlsx_uncached_formulas_nonblocking_without_soffice_blocking_with_soffice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ensure live openpyxl formulas pass Gate 1 with warning when soffice is absent, while blocking when soffice exists."""
    import shutil
    import zipfile
    from vanguard.container_audit import audit_directory_local

    out_dir = tmp_path / "output"
    out_dir.mkdir()
    xlsx_path = out_dir / "conveyance_calc.xlsx"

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
        '<sheets><sheet name="Calc" sheetId="1" r:id="rId1"/></sheets>'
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
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Feeder</t></is></c><c r="B1" t="inlineStr"><is><t>kVA</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>F-01</t></is></c><c r="B2"><v>250</v></c></row>'
        '<row r="3"><c r="A3" t="inlineStr"><is><t>Total</t></is></c><c r="B3"><f>SUM(B2:B2)</f></c></row>'
        "</sheetData>"
        "</worksheet>"
    )
    with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)

    # Case 1: slim container without soffice/libreoffice -> ok=True, warning emitted, xlsx_issues populated
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    rep_no_soffice = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_no_soffice.ok is True, rep_no_soffice.critical_errors
    assert any("uncached formula" in x for x in rep_no_soffice.xlsx_issues)
    assert any("not installed in this container" in w for w in rep_no_soffice.warnings)

    # Case 2: container WITH soffice -> ok=False, critical error prompts soffice recalculation
    import subprocess as _sp

    monkeypatch.setenv("shutil_which_dummy", "1")
    monkeypatch.setattr(shutil, "which", lambda cmd: "/usr/bin/soffice" if cmd in ("soffice", "libreoffice") else None)
    monkeypatch.setattr(_sp, "run", lambda *a, **kw: None)
    rep_with_soffice = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_with_soffice.ok is False
    assert any("XLSX uncached formulas" in e for e in rep_with_soffice.critical_errors)


def test_v1_3_zip_stub_dxf_md_and_stdlib_ifc_hallucination_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies empirical Wave-G1 guards: hallucinated STEP IFC, 35-byte .dxf stub, and 58-byte v1 draft .md inside .zip."""
    import zipfile
    from vanguard.container_audit import audit_directory_local

    out_dir = tmp_path / "output"
    out_dir.mkdir()

    # 1. Hallucinated raw STEP IFC (`IFCBEGINNINGENTITY`, duplicate `DATA;`, missing `END-ISO-10303-21;`)
    bad_ifc = out_dir / "model.ifc"
    bad_ifc.write_text(
        "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n"
        "#1=IFCPROJECT('1');\n#2=IFCBEGINNINGENTITY('IfcSite', #1);\nENDSEC;\nDATA;\n/* PAYLOAD_START */\n",
        encoding="utf-8",
    )
    rep_ifc = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_ifc.ok is False
    assert any("END-ISO-10303-21" in e or "IFCBEGINNINGENTITY" in e for e in rep_ifc.critical_errors)
    bad_ifc.unlink()

    # 2. Stub 35-byte .dxf and 58-byte 'Initial Draft' .md inside submission.zip
    zpath = out_dir / "submission.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("E-621_wire_schedule.dxf", "0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF")
        zf.writestr("design_basis.md", "# Design Basis - Building A2\n\nVersion 1.0 - Initial Draft.")
        zf.writestr("empty_table.csv", "")

    rep_zip = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_zip.ok is False
    joined_errs = "\n".join(rep_zip.critical_errors)
    assert "E-621_wire_schedule.dxf" in joined_errs
    assert "design_basis.md" in joined_errs
    assert "empty_table.csv" in joined_errs

    # 3. Verify `gemini/gemma-4-26b-a4b-it` resolves to family='gemma' and `<channel|>call:` rescues cleanly
    prof_g = detect_profile("gemma-4-26b-a4b-it", "gemini/gemma-4-26b-a4b-it")
    assert prof_g.family == "gemma"
    rescued, rem = extract_leaked_tool_calls(
        "<|channel>thought\nPlan step.<channel|>call:bash{command:<|\"|>ls -la<|\"|>}<tool_call|>",
        valid_tools={"bash"},
    )
    assert len(rescued) == 1
    assert rescued[0]["name"] == "bash"
    assert rescued[0]["parsed_arguments"] == {"command": "ls -la"}

