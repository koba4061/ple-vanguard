# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Non-destructive APEC-style ContextCompactor, atomic turn slicing, and DoomLoopDetector.

Fixes every context-management flaw identified in upstream reference harnesses:
- `atomic_turn_groups` treats `[assistant(tool_calls), tool_1, ..., tool_k]` as
  an indivisible unit so compaction NEVER leaves orphaned `"tool"` messages or
  dangling `tool_calls` (even on parallel tool turns at `cut=2..4`).
- `merge_adjacent_users` eliminates consecutive `"user"` messages after notes
  injection while keeping `messages[0]` (`system`) 100% static.
- Non-destructive rebuild: NEVER mutates old messages in place before or during
  summarization (preserving prompt cache prefixes and numerical evidence).
- Extracts a deterministic state ledger (container filepaths, engineering
  quantities/numbers, and MCP mutations) before summarizing.
- Tight-deadline safe: calls `model_client.complete(..., tools=None,
  tool_choice=None, enable_cache=False, deadline_sec=...)` when sufficient time
  remains, and falls back to zero-latency deterministic ledger compaction when
  deadline is tight or negative (preventing the `finish()` negative-timeout crash!).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import re
from typing import Any

import openai

from .model_client import OutOfTimeError, strip_think_tags

DEFAULT_COMPACT_AT_TOKENS = 165_000
IMAGE_TOKENS_ESTIMATE = 1_600
DEFAULT_KEEP_RECENT_IMAGES = 2
DEFAULT_IMAGE_EVICT_TRIGGER = 14
MIN_LLM_COMPACT_SEC = 8.0
UNREAD_MIN_KEEP_CHARS = 800

CONTAINER_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(/(?:app|filesystem|workspace|tmp|home|var|opt|etc)"
    r"(?:/[A-Za-z0-9_.\-+@%]+)+)"
)
ENG_QUANTITY_RE = re.compile(
    r"\b(?:[A-Za-z_][A-Za-z0-9_]{0,24}\s*=\s*)?"
    r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?"
    r"\s*(?:kN|MN|N|kPa|MPa|GPa|Pa|psi|psf|ksi|kip|kips|lbf|lb|kg|g|mg"
    r"|mW|W|kW|MW|VA|kVA|MVA|V|kV|mA|A|Hz|kHz|MHz|Ohm|ohm|Ω"
    r"|mm|cm|m|km|in|ft|yd|m2|m3|mm2|ft2|ft3|in2|in3|L|mL|gal|GPM|CFM|ACH"
    r"|degC|°C|°F|K|s|ms|min|hr|rpm|dB|dBA|%)\b"
)

COMPACTION_SUMMARY_PROMPT = """The conversation history above is being compacted to free context window capacity.
Produce a dense, exact engineering continuation summary covering:
1. Task objective, hard/soft constraints, and required deliverable file paths.
2. Key findings from input documents/drawings (distinguishing active revisions from superseded/distractor files).
3. Exact computed values, formulas, units, and verification check statuses so far.
4. Every file created or modified (exact paths and verification status) and every MCP action already executed.
5. Remaining steps required before final submission.

Preserve exact numbers, units, identifiers, and file paths verbatim."""


def _message_text_for_scan(msg: dict[str, Any]) -> str:
    parts: list[str] = []
    content = msg.get("content")
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
    for tc in msg.get("tool_calls") or []:
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            parts.append(f"{fn.get('name', '')}({fn.get('arguments', '')})")
    return "\n".join(parts)


def estimate_tokens(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
) -> int:
    """Estimates prompt token usage across messages, tools, images, and reasoning."""
    total = 0

    if tools:
        total += len(json.dumps(tools, ensure_ascii=False)) // 4 + len(tools) * 8

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        total += 6  # Per-message framing overhead
        content = msg.get("content")
        if isinstance(content, str):
            total += len(content) // 4
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    total += len(str(block.get("text") or "")) // 4
                elif btype in ("image_url", "image"):
                    # Fixed vision tile token budget (independent of base64 byte length)
                    # prevents premature compaction and preserves KV prefix cache stability.
                    total += IMAGE_TOKENS_ESTIMATE
                else:
                    total += len(json.dumps(block, ensure_ascii=False)) // 4

        for tc in msg.get("tool_calls") or []:
            if isinstance(tc, dict):
                fn = tc.get("function") or {}
                total += 12
                total += len(str(fn.get("name") or "")) // 4
                total += len(str(fn.get("arguments") or "")) // 4

        for rkey in ("reasoning_content", "reasoning"):
            rval = msg.get(rkey)
            if isinstance(rval, str) and rval:
                total += len(rval) // 4

        tblocks = msg.get("thinking_blocks")
        if not isinstance(tblocks, list):
            psf = msg.get("provider_specific_fields")
            if isinstance(psf, dict):
                tblocks = psf.get("thinking_blocks")
        if isinstance(tblocks, list):
            for tb in tblocks:
                if isinstance(tb, dict):
                    if isinstance(tb.get("thinking"), str):
                        total += len(tb["thinking"]) // 4 + 8
                    elif tb.get("data"):
                        total += 256

        out_items = msg.get("output_items")
        if isinstance(out_items, list):
            for item in out_items:
                if isinstance(item, dict) and item.get("type") == "reasoning":
                    total += 320

    return total


def atomic_turn_groups(
    messages: list[dict[str, Any]], start_idx: int = 2
) -> list[tuple[int, int]]:
    """Groups `[assistant(tool_calls), tool_1, ..., tool_k]` into indivisible `(start, end)` spans.

    Any slice boundary picked from the start/end of these groups is guaranteed
    never to orphan a `"tool"` message or leave unclosed `tool_calls`.
    """
    n = len(messages)
    idx = max(0, min(int(start_idx), n))
    groups: list[tuple[int, int]] = []

    while idx < n:
        msg = messages[idx]
        role = msg.get("role") if isinstance(msg, dict) else None
        has_tool_calls = bool(
            role == "assistant"
            and isinstance(msg.get("tool_calls"), list)
            and len(msg["tool_calls"]) > 0
        )
        if has_tool_calls:
            end = idx + 1
            while end < n and isinstance(messages[end], dict) and messages[end].get("role") == "tool":
                end += 1
            groups.append((idx, end))
            idx = end
        elif role == "tool":
            # Defensive grouping if start_idx was ever pointed directly at tool messages
            end = idx + 1
            while end < n and isinstance(messages[end], dict) and messages[end].get("role") == "tool":
                end += 1
            if groups:
                prev_start, _ = groups[-1]
                groups[-1] = (prev_start, end)
            else:
                groups.append((idx, end))
            idx = end
        else:
            groups.append((idx, idx + 1))
            idx += 1

    return groups


def snap_atomic_cut(
    messages: list[dict[str, Any]],
    desired_cut: int,
    *,
    start_idx: int = 2,
) -> int:
    """Snaps any raw `desired_cut` index (e.g. `cut=2..4`) to a valid atomic group boundary."""
    groups = atomic_turn_groups(messages, start_idx=start_idx)
    if not groups:
        return max(0, min(desired_cut, len(messages)))

    boundaries = [groups[0][0], *[g[1] for g in groups]]
    if desired_cut <= boundaries[0]:
        return boundaries[0]
    if desired_cut >= boundaries[-1]:
        return boundaries[-1]

    for g_start, g_end in groups:
        if desired_cut == g_start:
            return g_start
        if g_start < desired_cut < g_end:
            # Never split inside `[assistant(tool_calls), tool_1..tool_k]`:
            # advance to `g_end` if there is a subsequent group to keep, else `g_start`.
            return g_end if g_end < len(messages) else g_start
    return boundaries[-1]


def _content_to_blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, list):
        return [copy.deepcopy(b) for b in content if isinstance(b, dict)]
    if isinstance(content, str) and content:
        return [{"type": "text", "text": content}]
    return []


def merge_adjacent_users(
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Pure function merging consecutive `role == 'user'` messages cleanly."""
    merged: list[dict[str, Any]] = []
    for raw in messages or []:
        msg = copy.deepcopy(raw)
        if (
            merged
            and merged[-1].get("role") == "user"
            and msg.get("role") == "user"
        ):
            prev = merged[-1]
            c1 = prev.get("content")
            c2 = msg.get("content")
            if isinstance(c1, str) and isinstance(c2, str):
                if c1 and c2:
                    prev["content"] = f"{c1}\n\n{c2}"
                else:
                    prev["content"] = c1 or c2 or ""
            else:
                prev["content"] = _content_to_blocks(c1) + _content_to_blocks(c2)
        else:
            merged.append(msg)
    return merged


def extract_deterministic_facts(
    messages: list[dict[str, Any]],
    *,
    mcp_mutations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extracts container filepaths, modified files, engineering quantities, and MCP calls."""
    all_paths: list[str] = []
    seen_paths: set[str] = set()
    written_paths: list[str] = []
    seen_written: set[str] = set()
    quantities: list[str] = []
    seen_quantities: set[str] = set()
    mcp_actions: list[str] = []
    seen_mcp: set[str] = set()

    for msg in messages:
        if not isinstance(msg, dict):
            continue
        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            fname = str(fn.get("name") or "")
            raw_args = str(fn.get("arguments") or "")
            try:
                args_obj = json.loads(raw_args) if raw_args else {}
            except ValueError:
                args_obj = {}
            if isinstance(args_obj, dict):
                if fname in ("write_file", "edit_file"):
                    p = str(args_obj.get("path") or "").strip()
                    if p and p not in seen_written:
                        seen_written.add(p)
                        written_paths.append(p)
                elif fname == "mcp_call" or "__" in fname:
                    target_tool = (
                        str(args_obj.get("tool") or fname)
                        if fname == "mcp_call"
                        else fname
                    )
                    summary_sig = f"{target_tool}({json.dumps(args_obj.get('arguments', args_obj), ensure_ascii=False)[:140]})"
                    if summary_sig not in seen_mcp:
                        seen_mcp.add(summary_sig)
                        mcp_actions.append(summary_sig)

        scan_text = _message_text_for_scan(msg)
        for m in CONTAINER_PATH_RE.finditer(scan_text):
            p = m.group(1).rstrip(".,;:)'\"")
            if p and p not in seen_paths:
                seen_paths.add(p)
                all_paths.append(p)

        for qm in ENG_QUANTITY_RE.finditer(scan_text):
            q = " ".join(qm.group(0).split())
            if q not in seen_quantities:
                seen_quantities.add(q)
                quantities.append(q)

    if mcp_mutations:
        for mut in mcp_mutations:
            entry = (
                f"{mut.get('tool')}({json.dumps(mut.get('arguments', {}), ensure_ascii=False)[:160]})"
            )
            if entry not in seen_mcp:
                seen_mcp.add(entry)
                mcp_actions.append(entry)

    return {
        "written_paths": written_paths[:40],
        "referenced_paths": all_paths[:60],
        "quantities": quantities[:50],
        "mcp_actions": mcp_actions[:40],
    }


def format_facts_ledger(facts: dict[str, Any]) -> str:
    """Formats extracted deterministic facts into a compact structured ledger block."""
    sections: list[str] = ["[Deterministic State Ledger]"]
    if facts.get("written_paths"):
        sections.append(
            "- Created/Edited Files: " + ", ".join(facts["written_paths"])
        )
    if facts.get("referenced_paths"):
        sections.append(
            "- Referenced Container Paths: " + ", ".join(facts["referenced_paths"][:30])
        )
    if facts.get("quantities"):
        sections.append(
            "- Key Engineering Values: " + "; ".join(facts["quantities"][:30])
        )
    if facts.get("mcp_actions"):
        sections.append(
            "- Recorded MCP Calls/Mutations: " + "; ".join(facts["mcp_actions"][:25])
        )
    if len(sections) == 1:
        sections.append("- (No file edits or MCP mutations recorded yet)")
    return "\n".join(sections)


def evict_old_images(
    messages: list[dict[str, Any]],
    *,
    keep_recent_images: int = DEFAULT_KEEP_RECENT_IMAGES,
    evict_trigger_images: int | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Hysteresis rolling image eviction preserving KV prefix cache stability.

    When `evict_trigger_images` is set (e.g. `8`), eviction does NOT fire until
    total image count reaches `>= evict_trigger_images`, preventing per-turn
    prefix cache invalidations during multi-tile drawing sweeps; once triggered,
    it evicts oldest images down to `keep_recent_images` in one batch.
    When `evict_trigger_images` is None, evicts whenever total `> keep_recent_images`.
    """
    keep_cap = max(0, int(keep_recent_images))
    positions: list[tuple[int, int]] = []
    for m_idx, msg in enumerate(messages or []):
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, list):
            for b_idx, block in enumerate(content):
                if isinstance(block, dict) and block.get("type") in ("image_url", "image"):
                    positions.append((m_idx, b_idx))

    if evict_trigger_images is not None:
        trigger = max(keep_cap + 1, int(evict_trigger_images))
        if len(positions) < trigger:
            return messages, 0

    excess = len(positions) - keep_cap
    if excess <= 0:
        return messages, 0

    to_evict = set(positions[:excess])
    out = [copy.deepcopy(m) for m in messages]
    evicted = 0
    for m_idx, b_idx in sorted(to_evict):
        content = out[m_idx].get("content")
        if not isinstance(content, list) or b_idx >= len(content):
            continue
        label_hint = ""
        if b_idx > 0 and isinstance(content[b_idx - 1], dict) and content[b_idx - 1].get("type") == "text":
            prev_txt = str(content[b_idx - 1].get("text") or "").strip().splitlines()
            if prev_txt:
                label_hint = f" ({prev_txt[0][:120]})"
        content[b_idx] = {
            "type": "text",
            "text": (
                f"[Earlier image evicted to preserve context window{label_hint}; "
                "re-read from disk via read_file if visual re-inspection is needed.]"
            ),
        }
        evicted += 1
    return out, evicted


def shrink_unread_tool_outputs(
    messages: list[dict[str, Any]],
    *,
    max_chars_per_tool: int = 4_000,
    min_keep_chars: int = UNREAD_MIN_KEEP_CHARS,
) -> list[dict[str, Any]]:
    """Non-destructively shrinks oversized unread `'tool'` outputs after the last assistant turn."""
    out = [copy.deepcopy(m) for m in messages]
    last_assistant_idx = max(
        (i for i, m in enumerate(out) if m.get("role") == "assistant"),
        default=-1,
    )
    if last_assistant_idx < 0:
        return out

    keep_limit = max(int(min_keep_chars), int(max_chars_per_tool))
    for idx in range(last_assistant_idx + 1, len(out)):
        msg = out[idx]
        if msg.get("role") != "tool":
            continue
        content = msg.get("content")
        if isinstance(content, str) and len(content) > keep_limit:
            head = keep_limit * 2 // 3
            tail = keep_limit - head
            omitted = len(content) - keep_limit
            msg["content"] = (
                f"{content[:head]}\n"
                f"[... {omitted} chars shrunk in unread tool output to fit context window ...]\n"
                f"{content[-tail:]}"
            )
        elif isinstance(content, list):
            new_blocks: list[dict[str, Any]] = []
            for b in content:
                if (
                    isinstance(b, dict)
                    and b.get("type") == "text"
                    and len(str(b.get("text") or "")) > keep_limit
                ):
                    txt = str(b["text"])
                    head = keep_limit * 2 // 3
                    tail = keep_limit - head
                    new_blocks.append(
                        {
                            **b,
                            "text": (
                                f"{txt[:head]}\n"
                                f"[... {len(txt) - keep_limit} chars shrunk ...]\n"
                                f"{txt[-tail:]}"
                            ),
                        }
                    )
                elif isinstance(b, dict):
                    new_blocks.append(dict(b))
            msg["content"] = new_blocks
    return out


class DoomLoopDetector:
    """Detects `>= 3` identical failing tool calls or `>= 2` compactions within 3 turns."""

    def __init__(self) -> None:
        self.turn_index: int = 0
        self._error_counts: dict[tuple[str, str], int] = {}
        self._compaction_turns: list[int] = []
        self.last_warning: str | None = None

    @staticmethod
    def args_digest(arguments: Any) -> str:
        if isinstance(arguments, dict):
            canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
        else:
            canonical = str(arguments or "")
        return hashlib.sha256(canonical.encode("utf-8", "replace")).hexdigest()[:16]

    @staticmethod
    def _infer_is_error(output: Any) -> bool:
        if isinstance(output, str):
            stripped = output.lstrip()
            if stripped.lower().startswith("error:"):
                return True
            if stripped.startswith("exit_code=") and not stripped.startswith(
                "exit_code=0"
            ):
                return True
            if stripped.startswith("exit code ") and not stripped.startswith(
                "exit code 0"
            ):
                return True
        return False

    def advance_turn(self) -> int:
        self.turn_index += 1
        return self.turn_index

    def record_tool_call(
        self,
        tool_name: str,
        arguments: Any,
        *,
        is_error: bool | None = None,
        output: Any = None,
    ) -> str | None:
        """Records a tool call result; returns recovery warning if `>= 3` identical errors."""
        failed = (
            bool(is_error)
            if is_error is not None
            else self._infer_is_error(output)
        )
        sig = (str(tool_name), self.args_digest(arguments))
        if not failed:
            self._error_counts.pop(sig, None)
            return None

        count = self._error_counts.get(sig, 0) + 1
        self._error_counts[sig] = count
        if count >= 3:
            warning = (
                f"[DOOM LOOP RECOVERY WARNING] Tool `{tool_name}` has failed "
                f"{count} times with identical arguments (digest={sig[1]}). "
                "Do NOT repeat the exact same call. Re-read input files/logs, "
                "verify exact paths/schemas, or switch to a clean Python script."
            )
            self.last_warning = warning
            return warning
        return None

    def record_compaction(self, turn: int | None = None) -> str | None:
        """Records a compaction at `turn`; returns warning if `>= 2` within 3 turns."""
        t = self.turn_index if turn is None else int(turn)
        self._compaction_turns.append(t)
        recent = [c for c in self._compaction_turns if 0 <= (t - c) <= 3]
        if len(recent) >= 2:
            warning = (
                "[DOOM LOOP RECOVERY WARNING] Context compacted "
                f"{len(recent)} times within 3 turns (turns {recent}). "
                "Stop printing massive data to stdout; write intermediate outputs "
                "to files under `/tmp/_vanguard/` and query concise summaries."
            )
            self.last_warning = warning
            return warning
        return None


class ContextCompactor:
    """Non-destructive APEC conversation compactor with atomic turn-group slicing."""

    def __init__(
        self,
        model_client: Any,
        session: Any | None = None,
        *,
        mcp_supervisor: Any | None = None,
        doom_detector: DoomLoopDetector | None = None,
        compact_at_tokens: int | None = None,
        keep_recent_groups: int = 2,
    ) -> None:
        self.model_client = model_client
        self.session = session
        self.mcp_supervisor = mcp_supervisor
        self.doom_detector = doom_detector
        self.compact_at_tokens: int = (
            int(compact_at_tokens)
            if compact_at_tokens is not None
            else int(
                os.environ.get(
                    "COMPACT_AT_TOKENS", str(DEFAULT_COMPACT_AT_TOKENS)
                )
            )
        )
        self.keep_recent_groups: int = max(1, int(keep_recent_groups))
        self.compaction_count: int = 0
        self.last_compacted: bool = False
        self.last_warning: str | None = None

    def threshold_tokens(self) -> int:
        window = getattr(self.model_client, "context_window", None)
        ceiling = getattr(self.model_client, "output_ceiling", 32_000)
        if not window:
            return self.compact_at_tokens
        room = min(ceiling, window // 2)
        window_safe_cap = max(window // 4, window - room - 1024)
        return min(self.compact_at_tokens, window_safe_cap)

    def should_compact(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        reported_prompt_tokens: int = 0,
    ) -> bool:
        est = max(int(reported_prompt_tokens or 0), estimate_tokens(messages, tools))
        return est >= self.threshold_tokens()

    def _compute_safe_deadline(
        self,
        *,
        deadline_sec: float | None,
        reserve_sec: float,
    ) -> float | None:
        session_left: float | None = None
        if self.session is not None and hasattr(self.session, "time_left"):
            session_left = self.session.time_left()

        if deadline_sec is not None:
            avail = float(deadline_sec)
            if session_left is not None:
                avail = min(avail, session_left - 1.5)
            return avail

        if session_left is not None:
            return session_left - max(0.0, float(reserve_sec))

        return None

    def _choose_atomic_cut(
        self,
        messages: list[dict[str, Any]],
        groups: list[tuple[int, int]],
    ) -> int:
        keep = min(self.keep_recent_groups, len(groups) - 1)
        while keep > 1:
            candidate_cut = groups[-keep][0]
            tail_tokens = estimate_tokens(messages[candidate_cut:])
            if tail_tokens <= int(self.threshold_tokens() * 0.55):
                break
            keep -= 1
        return groups[-keep][0]

    def _assemble_compacted(
        self,
        messages: list[dict[str, Any]],
        cut: int,
        summary_body: str,
        ledger_block: str,
        warning: str | None,
    ) -> list[dict[str, Any]]:
        prefix_msgs = [copy.deepcopy(m) for m in messages[: min(2, len(messages))]]
        tail_msgs = [copy.deepcopy(m) for m in messages[cut:]]

        note_parts = [
            "[Compacted Work Progress — Earlier Turns Summarized]",
            summary_body.strip(),
            ledger_block,
        ]
        if warning:
            note_parts.append(warning)

        note_msg: dict[str, Any] = {
            "role": "user",
            "content": "\n\n".join(p for p in note_parts if p),
        }
        rebuilt = [*prefix_msgs, note_msg, *tail_msgs]
        rebuilt, _ = evict_old_images(rebuilt, keep_recent_images=DEFAULT_KEEP_RECENT_IMAGES)
        return merge_adjacent_users(rebuilt)

    async def compact(
        self,
        messages: list[dict[str, Any]],
        *,
        force: bool = False,
        deadline_sec: float | None = None,
        reserve_sec: float = 0.0,
    ) -> list[dict[str, Any]]:
        """Non-destructively compacts `messages`, preserving atomic `tool_calls` pairing."""
        self.last_compacted = False
        self.last_warning = None

        if len(messages) <= 2:
            return shrink_unread_tool_outputs(messages) if force else copy.deepcopy(messages)

        groups = atomic_turn_groups(messages, start_idx=2)
        if len(groups) <= 1:
            # Only 1 indivisible turn group exists after `[system, user]`!
            if force:
                shrunk = shrink_unread_tool_outputs(messages)
                self.last_compacted = shrunk != messages
                return shrunk
            return copy.deepcopy(messages)

        cut = self._choose_atomic_cut(messages, groups)
        if cut <= 2:
            return shrink_unread_tool_outputs(messages) if force else copy.deepcopy(messages)

        mcp_muts = (
            getattr(self.mcp_supervisor, "mutation_log", None)
            if self.mcp_supervisor is not None
            else None
        )
        facts = extract_deterministic_facts(
            messages[:cut], mcp_mutations=mcp_muts
        )
        ledger_block = format_facts_ledger(facts)
        if self.mcp_supervisor is not None and hasattr(
            self.mcp_supervisor, "compact_namespace_summary"
        ):
            ns_line = str(self.mcp_supervisor.compact_namespace_summary() or "").strip()
            if ns_line:
                ledger_block = f"{ledger_block}\n- {ns_line}"

        eff_deadline = self._compute_safe_deadline(
            deadline_sec=deadline_sec, reserve_sec=reserve_sec
        )

        # Tight / negative deadline guard (prevents `finish()` negative timeout crash!)
        if eff_deadline is not None and eff_deadline < MIN_LLM_COMPACT_SEC:
            if not force:
                return copy.deepcopy(messages)
            self.compaction_count += 1
            if self.doom_detector is not None:
                self.last_warning = self.doom_detector.record_compaction()
            self.last_compacted = True
            rebuilt = self._assemble_compacted(
                messages,
                cut,
                summary_body=(
                    "Earlier turns were compacted deterministically due to tight "
                    "remaining time budget. Refer to the Deterministic State Ledger "
                    "below and recent turns."
                ),
                ledger_block=ledger_block,
                warning=self.last_warning,
            )
            return rebuilt

        summary_request = merge_adjacent_users(
            [
                *[copy.deepcopy(m) for m in messages[:cut]],
                {
                    "role": "user",
                    "content": f"{COMPACTION_SUMMARY_PROMPT}\n\n{ledger_block}",
                },
            ]
        )

        try:
            reply = await self.model_client.complete(
                summary_request,
                tools=None,
                tool_choice=None,
                enable_cache=False,
                deadline_sec=eff_deadline,
            )
            vis_attr = getattr(reply, "visible_text", None)
            summary_text = (
                vis_attr.strip()
                if isinstance(vis_attr, str)
                else strip_think_tags(str(getattr(reply, "text", "") or "")).strip()
            )
            if reply.finish_reason == "length" and summary_text:
                summary_text += "\n[summary truncated at output token limit]"
        except (OutOfTimeError, asyncio.TimeoutError, openai.OpenAIError) as exc:
            if self.session is not None and hasattr(self.session, "log"):
                await self.session.log(
                    f"context_compactor: LLM summary fallback ({type(exc).__name__}: {str(exc)[:180]})"
                )
            if not force:
                return copy.deepcopy(messages)
            summary_text = (
                "Earlier turns compacted via deterministic fallback after summary "
                "call error/timeout."
            )

        if not summary_text:
            if not force:
                return copy.deepcopy(messages)
            summary_text = "Earlier turns compacted via deterministic state ledger."

        self.compaction_count += 1
        if self.doom_detector is not None:
            self.last_warning = self.doom_detector.record_compaction()
        self.last_compacted = True

        compacted = self._assemble_compacted(
            messages,
            cut,
            summary_body=summary_text,
            ledger_block=ledger_block,
            warning=self.last_warning,
        )
        if force and estimate_tokens(compacted) > self.threshold_tokens():
            compacted = shrink_unread_tool_outputs(compacted)
        return compacted
