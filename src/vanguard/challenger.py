"""Fresh-Context Consensus Challenger & Targeted Recompute Verifier (`VeriHarness`).

Adapts `google-research/veriharness` (`arXiv:2610.00972`) for Pareto-optimal
single-model verification in PLE:
- Runs in a brand-new `messages` list (`enable_cache=False`) so main-loop context
  biases and sunk-cost assumptions cannot leak into verification, and main-loop
  prompt caches are never polluted.
- Exposes ONLY safe read/recompute verification tools (`read_file`,
  `bash_readonly_check`, `mcp_search`, `mcp_call`).
- Fixes upstream `plan-verify` critical bug: NEVER treats an empty, timed-out,
  or unparsed response as `passed=True`! Requires an explicit `VERDICT: PASS`
  AND zero unresolved `AuditReport.critical_errors`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import inspect
import json
import re
import time
from typing import Any, Callable

from .container_audit import AuditReport
from .model_client import coerce_tool_args
from .prompts import CHALLENGER_SYSTEM_PROMPT, MIDRUN_XRAY_CHALLENGER_SYSTEM_PROMPT


@dataclass
class ChallengerVerdict:
    """Outcome of a Fresh-Context VeriHarnessChallenger verification pass."""

    passed: bool
    skipped: bool
    issues: list[str] = field(default_factory=list)
    summary: str = ""


# Deterministically sorted by function.name; zero `strict` flags for Opus 5.5 compatibility.
CHALLENGER_VERIFICATION_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "bash_readonly_check",
            "description": (
                "Run a read-only shell inspection or independent Python recomputation "
                "script strictly inside `/tmp/_vanguard/`. Must NEVER modify deliverable "
                "directories or access `/app/tools/.apps_data/`."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Read-only verification command or `/tmp/_vanguard/` Python check.",
                    },
                    "timeout_sec": {
                        "type": "integer",
                        "description": "Timeout in seconds (default 60, max 180).",
                    },
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mcp_call",
            "description": (
                "Invoke a read-only MCP query/get/list tool to verify World MCP application "
                "state (e.g., checking sent emails, closed tickets/cases, created work packages). "
                "Do NOT invoke destructive or duplicate-creating mutations during verification."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {
                        "type": "string",
                        "description": "Optional MCP server name if multiple servers exist.",
                    },
                    "tool": {
                        "type": "string",
                        "description": "Exact MCP tool name to call.",
                    },
                    "arguments": {
                        "type": "object",
                        "description": "JSON object arguments for the MCP tool.",
                    },
                },
                "required": ["tool"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mcp_search",
            "description": "Search available World MCP tools by keyword or namespace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Keywords matching tool names or descriptions.",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Pagination offset (default 0).",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read a workspace file, `/tmp/_vanguard/` register JSON, or inspect a "
                "rendered PNG image in `/tmp/_vanguard/renders/*.png`."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute path to text file or rendered PNG/JPEG/WEBP image.",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "1-based starting line number for text files.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of lines to read.",
                    },
                },
                "required": ["path"],
            },
        },
    },
]

_ALLOWED_TOOL_NAMES = frozenset(
    t["function"]["name"] for t in CHALLENGER_VERIFICATION_TOOLS
)

_VERDICT_RE = re.compile(
    r"(?im)^\s*(?:[-*•]\s*)?(?:\*\*|#+\s*)?VERDICT(?:\*\*)?\s*:\s*(?:\*\*)?(PASS|FIX_REQUIRED|FAIL)\b"
)
_ISSUE_LINE_RE = re.compile(
    r"(?im)^\s*(?:[-*•]|\d+[.)])?\s*(?:\*\*)?ISSUE(?:\s*#?\d+)?(?:\*\*)?\s*:\s*(.+)$"
)
_SUMMARY_LINE_RE = re.compile(
    r"(?im)^\s*(?:\*\*|#+\s*)?SUMMARY(?:\*\*)?\s*:\s*(.+)$"
)
_FORBIDDEN_APPS_DATA_RE = re.compile(r"/app/tools/\.apps_data\b")
_THINK_TAG_RE = re.compile(
    r"<(?:think|thought)>.*?(?:</(?:think|thought)>|$)", flags=re.S
)


def _extract_visible_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return _THINK_TAG_RE.sub("", content).strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                btype = block.get("type", "")
                if btype in ("text", "output_text", "") and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            else:
                btype = getattr(block, "type", "")
                btext = getattr(block, "text", None)
                if btype in ("text", "output_text", "") and isinstance(btext, str):
                    parts.append(btext)
        return _THINK_TAG_RE.sub("", "\n".join(parts)).strip()
    return _THINK_TAG_RE.sub("", str(content)).strip()


def _sanitize_json_arguments(raw_args: Any) -> tuple[str, dict[str, Any]]:
    """Ensure tool_call arguments stored in history are valid JSON and parsed as dict."""
    if isinstance(raw_args, dict):
        return json.dumps(raw_args, ensure_ascii=False), dict(raw_args)
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped:
            return "{}", {}
        coerced = coerce_tool_args(stripped)
        if isinstance(coerced, dict):
            return json.dumps(coerced, ensure_ascii=False), coerced
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return json.dumps(parsed, ensure_ascii=False), parsed
            return json.dumps({"value": parsed}, ensure_ascii=False), {"value": parsed}
        except json.JSONDecodeError:
            return json.dumps({"_raw_invalid_json": stripped[:500]}, ensure_ascii=False), {}
    return "{}", {}


def _normalize_tool_calls(raw_calls: Any) -> list[dict[str, Any]]:
    if not raw_calls:
        return []
    normalized: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_calls):
        if isinstance(tc, dict):
            call_id = str(tc.get("id") or f"challenger_call_{idx + 1}")
            fn = tc.get("function") or {}
            if isinstance(fn, dict):
                name = str(fn.get("name") or tc.get("name") or "")
                raw_args = fn.get("arguments", tc.get("arguments", "{}"))
            else:
                name = str(getattr(fn, "name", "") or tc.get("name") or "")
                raw_args = getattr(fn, "arguments", tc.get("arguments", "{}"))
            extra_content = tc.get("extra_content")
            psf = tc.get("provider_specific_fields")
        else:
            call_id = str(getattr(tc, "id", None) or f"challenger_call_{idx + 1}")
            fn = getattr(tc, "function", None)
            if fn is not None:
                name = str(getattr(fn, "name", "") or "")
                raw_args = getattr(fn, "arguments", "{}")
            else:
                name = str(getattr(tc, "name", "") or "")
                raw_args = getattr(tc, "arguments", "{}")
            extra_content = getattr(tc, "extra_content", None)
            psf = getattr(tc, "provider_specific_fields", None)

        args_json, args_dict = _sanitize_json_arguments(raw_args)
        entry: dict[str, Any] = {
            "id": call_id,
            "type": "function",
            "function": {
                "name": name,
                "arguments": args_json,
            },
            "_parsed_args": args_dict,
        }
        if extra_content is not None:
            entry["extra_content"] = extra_content
        if psf is not None:
            entry["provider_specific_fields"] = psf
        normalized.append(entry)
    return normalized


def _normalize_completion_response(raw: Any) -> tuple[dict[str, Any], str, list[dict[str, Any]]] | None:
    """Duck-type response from ModelClient or test mocks into (assistant_msg, text, tool_calls)."""
    if raw is None:
        return None
    if isinstance(raw, str):
        return {"role": "assistant", "content": raw}, raw, []

    # Unwrap StreamReply (`to_message()`), OpenAI ChatCompletion (`choices[0].message`), or wrapper `.message`
    target = raw
    if hasattr(target, "to_message") and callable(getattr(target, "to_message")):
        target = target.to_message()
    elif isinstance(target, dict) and "choices" in target and target["choices"]:
        first = target["choices"][0]
        target = first.get("message", first) if isinstance(first, dict) else getattr(first, "message", first)
    elif hasattr(target, "choices") and getattr(target, "choices"):
        first = target.choices[0]
        target = getattr(first, "message", first)
    elif hasattr(target, "message") and getattr(target, "message") is not None:
        msg_attr = getattr(target, "message")
        target = msg_attr() if callable(msg_attr) else msg_attr
    elif isinstance(target, dict) and "message" in target and isinstance(target["message"], dict):
        target = target["message"]

    if isinstance(target, dict):
        raw_content = target.get("content", target.get("text"))
        raw_calls = target.get("tool_calls")
        thinking_blocks = target.get("thinking_blocks")
        reasoning_content = target.get("reasoning_content")
        extra_content = target.get("extra_content")
        psf = target.get("provider_specific_fields")
    else:
        raw_content = getattr(target, "content", None)
        if raw_content is None:
            raw_content = getattr(target, "text", None)
        raw_calls = getattr(target, "tool_calls", None)
        thinking_blocks = getattr(target, "thinking_blocks", None)
        reasoning_content = getattr(target, "reasoning_content", None)
        extra_content = getattr(target, "extra_content", None)
        psf = getattr(target, "provider_specific_fields", None)

    visible_text = _extract_visible_text(raw_content)
    norm_calls = _normalize_tool_calls(raw_calls)

    history_calls = [
        {k: v for k, v in tc.items() if k != "_parsed_args"}
        for tc in norm_calls
    ]

    assistant_msg: dict[str, Any] = {
        "role": "assistant",
        "content": raw_content if raw_content is not None else ("" if not history_calls else None),
    }
    if history_calls:
        assistant_msg["tool_calls"] = history_calls
    if thinking_blocks is not None:
        assistant_msg["thinking_blocks"] = thinking_blocks
    if reasoning_content is not None:
        assistant_msg["reasoning_content"] = reasoning_content
    if extra_content is not None:
        assistant_msg["extra_content"] = extra_content
    if psf is not None:
        assistant_msg["provider_specific_fields"] = psf

    return assistant_msg, visible_text, norm_calls


def _coerce_audit_report(audit_report: AuditReport | dict[str, Any] | None) -> AuditReport | None:
    if audit_report is None:
        return None
    if isinstance(audit_report, AuditReport):
        return audit_report
    if isinstance(audit_report, dict):
        return AuditReport.from_dict(audit_report)
    return None


def parse_challenger_verdict(
    response_text: str | None,
    audit_report: AuditReport | dict[str, Any] | None = None,
) -> ChallengerVerdict:
    """Parse Challenger response with strict anti-false-PASS guarantees.

    CRITICAL INVARIANT:
    - Empty, None, or unparsed responses NEVER return ``passed=True`` (returns
      ``passed=False, skipped=True`` unless concrete issues/audit errors exist).
    - ``VERDICT: PASS`` still returns ``passed=False`` if ``AuditReport.critical_errors``
      is non-empty.
    """
    report = _coerce_audit_report(audit_report)
    audit_crit = list(report.critical_errors) if report is not None else []

    if response_text is None or not response_text.strip():
        return ChallengerVerdict(
            passed=False,
            skipped=True,
            issues=audit_crit,
            summary="Challenger returned an empty response; refusing to treat empty output as PASS.",
        )

    text = response_text.strip()
    verdict_matches = list(_VERDICT_RE.finditer(text))
    issue_matches = [
        m.group(1).strip()
        for m in _ISSUE_LINE_RE.finditer(text)
        if m.group(1).strip() and m.group(1).strip().lower() not in {"none", "none.", "n/a"}
    ]
    summary_matches = [m.group(1).strip() for m in _SUMMARY_LINE_RE.finditer(text) if m.group(1).strip()]
    extracted_summary = summary_matches[-1] if summary_matches else text.splitlines()[0][:300]

    if not verdict_matches:
        if issue_matches or audit_crit:
            combined = list(dict.fromkeys([*audit_crit, *issue_matches]))
            return ChallengerVerdict(
                passed=False,
                skipped=False,
                issues=combined,
                summary=f"Challenger reported issues without explicit PASS marker: {extracted_summary}",
            )
        return ChallengerVerdict(
            passed=False,
            skipped=True,
            issues=[],
            summary="Challenger response lacked an explicit VERDICT marker; refusing to treat as PASS.",
        )

    final_token = verdict_matches[-1].group(1).upper()

    if final_token in ("FIX_REQUIRED", "FAIL"):
        combined_issues = list(dict.fromkeys([*audit_crit, *issue_matches]))
        if not combined_issues:
            # Extract bullet lines following the final VERDICT line as fallback
            tail = text[verdict_matches[-1].end() :]
            bullets = [
                re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln).strip()
                for ln in tail.splitlines()
                if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+\S+", ln)
                and not _SUMMARY_LINE_RE.match(ln)
            ]
            combined_issues = [b for b in bullets if b] or [extracted_summary]
        return ChallengerVerdict(
            passed=False,
            skipped=False,
            issues=combined_issues,
            summary=extracted_summary,
        )

    # final_token == "PASS"
    if audit_crit:
        return ChallengerVerdict(
            passed=False,
            skipped=False,
            issues=audit_crit,
            summary=(
                "Challenger emitted VERDICT: PASS, but deterministic AuditReport still has "
                f"{len(audit_crit)} unresolved critical error(s)."
            ),
        )

    if issue_matches:
        return ChallengerVerdict(
            passed=False,
            skipped=False,
            issues=issue_matches,
            summary="Challenger emitted VERDICT: PASS alongside explicit ISSUE items; treating as FIX_REQUIRED.",
        )

    return ChallengerVerdict(
        passed=True,
        skipped=False,
        issues=[],
        summary=extracted_summary,
    )


_GRADER_LENS_PRIORITY_TAGS: tuple[str, ...] = (
    "[TABLE_ALL_PASS_CONTRADICTION]",
    "[TABLE_HARD_FAIL_PRESENT]",
    "[KNIFE_EDGE_MARGIN]",
    "[XARTIFACT_SCALE_SLIP]",
    "[XARTIFACT_NUMERIC_DRIFT]",
    "[DISPOSITION_BLANK_OR_DEFERRAL]",
    "[DISPOSITION_STUB_OR_MISSING_REFS]",
    "[CSI_SPEC_MISSING_PART]",
    "[SPEC_UNRESOLVED_EDIT_BRACKET]",
    "[MOP_MISSING_SAFETY_ISOLATION]",
    "[MOP_MISSING_ACCEPTANCE_CRITERIA]",
    "[MOP_MISSING_ABORT_ROLLBACK]",
    "[NARRATIVE_SUPERSEDED_UNQUALIFIED]",
    "[NARRATIVE_SILENT_EXCLUSION]",
    "[RUBRIC_HEDGED_VERDICT]",
    "[REPORT_DRAFT_PLACEHOLDER]",
    "[RUBRIC_MISSING_RATIONALE]",
    "[RUBRIC_NO_QUANTITATIVE_EVIDENCE]",
    "[DXF_DIM_OVERRIDE_MISMATCH]",
    "[XLSX_HARDCODE_IN_FORMULA_COL]",
    "[REGISTER_MISSING]",
)


def extract_grader_lens_priority_targets(audit_report: AuditReport | None) -> list[str]:
    """Extract CATTS knife-edge and Grader-Lens audit flags for prioritized Challenger interrogation."""
    if audit_report is None:
        return []
    targets: list[str] = []
    for entry in (*audit_report.critical_errors, *audit_report.warnings):
        if any(tag in entry for tag in _GRADER_LENS_PRIORITY_TAGS):
            targets.append(entry)
    return targets[:10]


def _build_challenger_initial_prompt(
    instruction: str,
    candidate_summary: str,
    audit_report: AuditReport | None,
    workdir: str,
    mcp_directory_summary: str = "",
    *,
    blind_mode: bool = False,
    mode: str = "final",
) -> str:
    sections: list[str] = [
        "<audit_context>\n"
        f"audit_mode: {mode}\n"
        f"working_directory: {workdir}\n"
        "scratch_directory: /tmp/_vanguard\n"
        "tracking_files_to_check:\n"
        "  - /tmp/_vanguard/requirements_register.json\n"
        "  - /tmp/_vanguard/corpus_triage.json\n"
        "  - /tmp/_vanguard/design_state.json\n"
        "  - /tmp/_vanguard/memory/dead_list.md\n"
        "</audit_context>"
    ]

    if mcp_directory_summary.strip():
        sections.append(
            "<mcp_world_directory>\n"
            f"{mcp_directory_summary.strip()}\n"
            "</mcp_world_directory>"
        )

    if audit_report is not None:
        sections.append(
            "<deterministic_audit_report>\n"
            f"{audit_report.format_for_prompt()}\n"
            "</deterministic_audit_report>"
        )
        priority_targets = extract_grader_lens_priority_targets(audit_report)
        if priority_targets:
            bullets = "\n".join(f"- {t}" for t in priority_targets)
            sections.append(
                "<high_priority_grader_lens_targets>\n"
                "CATTS / Benchmark-Designer Priority Audit Targets (interrogate and independently verify these FIRST):\n"
                f"{bullets}\n"
                "</high_priority_grader_lens_targets>"
            )

    sections.append(
        "<original_task_instruction>\n"
        f"{(instruction or '').strip()}\n"
        "</original_task_instruction>"
    )

    if blind_mode:
        sections.append(
            "<primary_agent_candidate_summary>\n"
            "[WITHHELD IN STEP 1 BLIND RECOMPUTATION MODE — To prevent anchoring bias, "
            "the primary solver's prose summary is withheld until you run your first "
            "independent verification tool call (`bash_readonly_check` on primary input "
            "files + `output/` deliverables, or read-only `mcp_call`). Execute Step 1 "
            "independent recomputation NOW; the candidate summary will be revealed in Step 2!]\n"
            "</primary_agent_candidate_summary>"
        )
    else:
        sections.append(
            "<primary_agent_candidate_summary>\n"
            f"{(candidate_summary or '').strip() or '(empty candidate summary)'}\n"
            "</primary_agent_candidate_summary>"
        )

    if mode == "midrun":
        sections.append(
            "Execute the Mid-Run 3-Point 2-Story X-Ray Audit NOW (1-2 fast tool turns max): "
            "run ONE concise `bash_readonly_check` Python falsification script checking `/tmp/_vanguard/design_state.json`, "
            "`/tmp/_vanguard/requirements_register.json`, `/tmp/_vanguard/corpus_triage.json`, and current `output/` "
            "deliverables for ANY $G=0$ hard-constraint cliff, overdetermined assumption/order trap, T1-T9 benchmark trap, "
            "or unoptimized baseline ($O'=0$), then emit `VERDICT: PASS` or `VERDICT: FIX_REQUIRED` with at most 4 "
            "highest-leverage structural issues."
        )
    else:
        sections.append(
            "Execute the 6-Pillar Interrogation Protocol now using your verification tools "
            "(read `/tmp/_vanguard/requirements_register.json`, perform targeted independent "
            "Python recomputation of core engineering quantities & unit conversions via "
            "`bash_readonly_check`, verify governing clauses vs superseded revisions, check "
            "World MCP read-back if applicable, inspect `/tmp/_vanguard/renders/*.png` if present, "
            "and confirm single unambiguous conclusion), then conclude with `VERDICT: PASS` or `VERDICT: FIX_REQUIRED`."
        )
    return "\n\n".join(sections)


def _format_tool_output_for_message(raw_out: Any) -> str | list[dict[str, Any]]:
    if isinstance(raw_out, str):
        return raw_out
    if isinstance(raw_out, list):
        # Preserve multimodal content block lists (e.g. PNG image + text from read_file / mcp_call)
        return raw_out
    if isinstance(raw_out, dict):
        if "content" in raw_out and isinstance(raw_out["content"], list):
            return raw_out["content"]
        return json.dumps(raw_out, ensure_ascii=False)
    return str(raw_out)


DEFAULT_CHALLENGER_MAX_TURNS: int = 4


class VeriHarnessChallenger:
    """Fresh-Context Consensus Challenger & 2-Step Blind Micro-Resolver."""

    def __init__(
        self,
        complete_fn: Callable[..., Any] | None = None,
        tool_runner_fn: Callable[[str, dict[str, Any]], Any] | None = None,
        *,
        min_time_left_sec: float = 420.0,
        max_turns: int = DEFAULT_CHALLENGER_MAX_TURNS,
        include_mcp_tools: bool = True,
        blind_first_step: bool = False,
        require_tool_verification: bool = False,
        strict_require_bash_check: bool = False,
    ) -> None:
        self.complete_fn = complete_fn
        self.tool_runner_fn = tool_runner_fn
        self.min_time_left_sec = float(min_time_left_sec)
        self.max_turns = max(1, int(max_turns))
        self.include_mcp_tools = bool(include_mcp_tools)
        self.blind_first_step = bool(blind_first_step)
        self.require_tool_verification = bool(require_tool_verification)
        self.strict_require_bash_check = bool(strict_require_bash_check)

    def get_tools(self, has_mcp: bool | None = None) -> list[dict[str, Any]]:
        use_mcp = self.include_mcp_tools if has_mcp is None else bool(has_mcp)
        if use_mcp:
            return list(CHALLENGER_VERIFICATION_TOOLS)
        return [
            t
            for t in CHALLENGER_VERIFICATION_TOOLS
            if t["function"]["name"] not in ("mcp_call", "mcp_search")
        ]

    async def _invoke_complete(
        self,
        complete_fn: Callable[..., Any],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | None,
        deadline_sec: float | None,
        reasoning_effort: str | None = None,
    ) -> Any:
        # Pass a shallow list copy so callers/mocks inspecting captured turn snapshots see immutable turns,
        # and ALWAYS set enable_cache=False to keep Challenger ephemeral and isolated.
        msg_snapshot = list(messages)
        base_kwargs: dict[str, Any] = {
            "messages": msg_snapshot,
            "tools": tools,
            "tool_choice": tool_choice,
            "enable_cache": False,
            "deadline_sec": deadline_sec,
        }
        try:
            sig = inspect.signature(complete_fn)
            params = list(sig.parameters.values())
            param_names = {
                p.name
                for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            }
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
            if has_varkw or "reasoning_effort" in param_names:
                call_kwargs = (
                    dict(base_kwargs)
                    if has_varkw
                    else {k: v for k, v in base_kwargs.items() if k in param_names}
                )
                if reasoning_effort is not None:
                    call_kwargs["reasoning_effort"] = reasoning_effort
                try:
                    res = complete_fn(**call_kwargs)
                except TypeError:
                    if "reasoning_effort" in call_kwargs:
                        call_kwargs.pop("reasoning_effort", None)
                        res = complete_fn(**call_kwargs)
                    else:
                        raise
            elif "extra_kwargs" in param_names:
                call_kwargs = {k: v for k, v in base_kwargs.items() if k in param_names}
                if reasoning_effort is not None:
                    call_kwargs["extra_kwargs"] = {"reasoning_effort": reasoning_effort}
                res = complete_fn(**call_kwargs)
            elif has_varargs or len(params) == 5:
                res = complete_fn(msg_snapshot, tools, tool_choice, False, deadline_sec)
            else:
                call_kwargs = {k: v for k, v in base_kwargs.items() if k in param_names}
                res = complete_fn(**call_kwargs)
        except (TypeError, ValueError):
            res = complete_fn(msg_snapshot, tools, tool_choice, False, deadline_sec)

        if inspect.isawaitable(res):
            res = await res
        return res

    async def _execute_verification_tool(
        self,
        tool_runner_fn: Callable[[str, dict[str, Any]], Any] | None,
        name: str,
        args: dict[str, Any],
    ) -> str | list[dict[str, Any]]:
        if name not in _ALLOWED_TOOL_NAMES:
            return f"ERROR: Tool {name!r} is prohibited in VeriHarnessChallenger. Allowed: {sorted(_ALLOWED_TOOL_NAMES)}"

        if name == "bash_readonly_check":
            cmd = str(args.get("command", ""))
            if _FORBIDDEN_APPS_DATA_RE.search(cmd):
                return (
                    "ERROR: Direct bash access to `/app/tools/.apps_data` is strictly forbidden. "
                    "Use `mcp_search` and read-only `mcp_call` to inspect World MCP state."
                )

        if tool_runner_fn is None:
            return f"ERROR: No tool_runner_fn configured to execute {name!r}."

        try:
            res = tool_runner_fn(name, args)
            if inspect.isawaitable(res):
                res = await res
            return _format_tool_output_for_message(res)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            return f"ERROR: Verification tool {name!r} timed out: {exc}"
        except Exception as exc:
            return f"ERROR: Verification tool {name!r} failed: {exc}"

    async def verify(
        self,
        instruction: str,
        candidate_summary: str,
        audit_report: AuditReport | dict[str, Any] | None = None,
        *,
        workdir: str = "/workspace",
        time_left_sec: float | None = None,
        deadline_sec: float | None = None,
        mcp_directory_summary: str = "",
        has_mcp: bool | None = None,
        complete_fn: Callable[..., Any] | None = None,
        tool_runner_fn: Callable[[str, dict[str, Any]], Any] | None = None,
        mode: str = "final",
        max_turns_override: int | None = None,
    ) -> ChallengerVerdict:
        """Run a completely fresh-context verification & targeted recomputation pass."""
        active_complete = complete_fn or self.complete_fn
        active_runner = tool_runner_fn or self.tool_runner_fn
        report = _coerce_audit_report(audit_report)
        audit_crit = list(report.critical_errors) if report is not None else []
        audit_mode = "midrun" if str(mode or "").strip().lower() == "midrun" else "final"
        effective_max_turns = (
            max(1, min(self.max_turns, int(max_turns_override)))
            if max_turns_override is not None
            else self.max_turns
        )

        now = time.monotonic()
        if time_left_sec is not None:
            remaining = float(time_left_sec)
            effective_deadline = deadline_sec if deadline_sec is not None else (now + remaining)
        elif deadline_sec is not None:
            remaining = float(deadline_sec) - now
            effective_deadline = float(deadline_sec)
        else:
            remaining = float("inf")
            effective_deadline = None

        if remaining < self.min_time_left_sec:
            return ChallengerVerdict(
                passed=False,
                skipped=True,
                issues=audit_crit,
                summary=(
                    f"Challenger skipped gracefully: remaining budget {remaining:.1f}s "
                    f"< min_time_left_sec {self.min_time_left_sec:.1f}s."
                ),
            )

        if active_complete is None:
            return ChallengerVerdict(
                passed=False,
                skipped=True,
                issues=audit_crit,
                summary="Challenger skipped: no complete_fn provided.",
            )

        use_blind = bool(
            self.blind_first_step and active_runner is not None and audit_mode != "midrun"
        )
        use_req_tool = bool(
            (self.require_tool_verification or self.strict_require_bash_check)
            and active_runner is not None
        )
        candidate_revealed = not use_blind
        independent_checks_run = 0
        bash_checks_run = 0
        premature_pass_rejected_once = False

        # Completely fresh isolated conversation history (never inherits worker history!)
        sys_prompt = (
            MIDRUN_XRAY_CHALLENGER_SYSTEM_PROMPT
            if audit_mode == "midrun"
            else CHALLENGER_SYSTEM_PROMPT
        )
        fresh_messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": _build_challenger_initial_prompt(
                    instruction=instruction,
                    candidate_summary=candidate_summary,
                    audit_report=report,
                    workdir=workdir,
                    mcp_directory_summary=mcp_directory_summary,
                    blind_mode=use_blind,
                    mode=audit_mode,
                ),
            },
        ]

        tools_schema = self.get_tools(has_mcp=has_mcp)
        synthesis_retried = False
        force_synthesis_now = False

        for turn in range(effective_max_turns + 3):
            if effective_deadline is not None and time.monotonic() >= effective_deadline:
                return ChallengerVerdict(
                    passed=False,
                    skipped=True,
                    issues=audit_crit,
                    summary="Challenger deadline reached during verification; refusing to treat timeout as PASS.",
                )

            is_final_synthesis_turn = force_synthesis_now or (
                turn >= effective_max_turns + (1 if premature_pass_rejected_once else 0)
            )
            if is_final_synthesis_turn:
                reveal_extra = ""
                if not candidate_revealed:
                    candidate_revealed = True
                    reveal_extra = (
                        "\n\n<step2_revealed_primary_candidate_summary>\n"
                        f"{(candidate_summary or '').strip() or '(empty candidate summary)'}\n"
                        "</step2_revealed_primary_candidate_summary>\n\n"
                    )
                fresh_messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"{reveal_extra}"
                            "Keep internal reasoning brief and emit your final structured verdict "
                            "block NOW based strictly on the evidence and recomputations gathered above: "
                            "`VERDICT: PASS` or `VERDICT: FIX_REQUIRED` (with `SUMMARY:` and `ISSUE:` lines)."
                        ),
                    }
                )
                turn_tools = None
                turn_tool_choice = None
                turn_reasoning_effort = "high"
            else:
                turn_tools = tools_schema
                turn_tool_choice = "auto"
                turn_reasoning_effort = None

            try:
                raw_resp = await self._invoke_complete(
                    complete_fn=active_complete,
                    messages=fresh_messages,
                    tools=turn_tools,
                    tool_choice=turn_tool_choice,
                    deadline_sec=effective_deadline,
                    reasoning_effort=turn_reasoning_effort,
                )
            except (TimeoutError, asyncio.TimeoutError) as exc:
                return ChallengerVerdict(
                    passed=False,
                    skipped=True,
                    issues=audit_crit,
                    summary=f"Challenger model call timed out ({exc}); refusing to treat timeout as PASS.",
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                return ChallengerVerdict(
                    passed=False,
                    skipped=True,
                    issues=audit_crit,
                    summary=f"Challenger model call failed ({exc}); refusing to treat error as PASS.",
                )

            normalized = _normalize_completion_response(raw_resp)
            if normalized is None:
                return ChallengerVerdict(
                    passed=False,
                    skipped=True,
                    issues=audit_crit,
                    summary="Challenger received None response; refusing to treat empty output as PASS.",
                )

            assistant_msg, visible_text, tool_calls = normalized

            if tool_calls and not is_final_synthesis_turn:
                fresh_messages.append(assistant_msg)
                for tc in tool_calls:
                    tool_name = tc["function"]["name"]
                    tool_args = tc.get("_parsed_args", {})
                    if tool_name == "bash_readonly_check":
                        bash_checks_run += 1
                        independent_checks_run += 1
                    elif tool_name in ("mcp_call", "read_file"):
                        independent_checks_run += 1
                    tool_out = await self._execute_verification_tool(
                        active_runner, tool_name, tool_args
                    )
                    fresh_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": tool_out,
                        }
                    )
                if not candidate_revealed and independent_checks_run > 0:
                    candidate_revealed = True
                    fresh_messages.append(
                        {
                            "role": "user",
                            "content": (
                                "[STEP 2 — DISAGREEMENT RESOLUTION: Compare your Step 1 blind "
                                "recomputation results above against the primary solver's candidate "
                                "summary below. Flag `VERDICT: FIX_REQUIRED` on any hard-constraint "
                                "violation ($G=0$), uncached/corrupt deliverable, missed optimization, "
                                "superseded input, or numerical contradiction!]\n\n"
                                "<primary_agent_candidate_summary>\n"
                                f"{(candidate_summary or '').strip() or '(empty candidate summary)'}\n"
                                "</primary_agent_candidate_summary>"
                            ),
                        }
                    )
                continue

            parsed_verdict = parse_challenger_verdict(visible_text, report)

            # Mechanical Gate: block Turn-0 rubber-stamp `PASS` when 0 verification tools ran!
            need_check_failed = (
                (bash_checks_run == 0)
                if self.strict_require_bash_check
                else (independent_checks_run == 0)
            )
            if parsed_verdict.passed and use_req_tool and need_check_failed:
                if not premature_pass_rejected_once and not is_final_synthesis_turn:
                    premature_pass_rejected_once = True
                    candidate_revealed = True
                    fresh_messages.append(assistant_msg)
                    fresh_messages.append(
                        {
                            "role": "user",
                            "content": (
                                "MECHANICAL GATE REJECTED PREMATURE `VERDICT: PASS`: You emitted `PASS` "
                                "with ZERO independent verification tool executions (`bash_readonly_check == 0`). "
                                "You MUST call `bash_readonly_check` (or read-only `mcp_call`) to independently "
                                "verify primary input files and `output/` deliverables before emitting a verdict!\n\n"
                                "<primary_agent_candidate_summary>\n"
                                f"{(candidate_summary or '').strip() or '(empty candidate summary)'}\n"
                                "</primary_agent_candidate_summary>"
                            ),
                        }
                    )
                    continue
                if self.strict_require_bash_check:
                    return ChallengerVerdict(
                        passed=False,
                        skipped=True,
                        issues=audit_crit,
                        summary=(
                            "Challenger emitted PASS without executing mandatory bash_readonly_check; "
                            "refusing to certify unverified PASS."
                        ),
                    )

            thinking_exhausted = bool(getattr(raw_resp, "thinking_exhausted", False))
            if (
                parsed_verdict.skipped
                and not is_final_synthesis_turn
                and not synthesis_retried
                and (turn > 0 or thinking_exhausted)
            ):
                synthesis_retried = True
                force_synthesis_now = True
                if visible_text.strip():
                    fresh_messages.append({"role": "assistant", "content": visible_text})
                continue

            return parsed_verdict

        return ChallengerVerdict(
            passed=False,
            skipped=True,
            issues=audit_crit,
            summary="Challenger exhausted turns without emitting a verdict; refusing to treat as PASS.",
        )

    # Alias for callers expecting `.run(...)`
    run = verify
