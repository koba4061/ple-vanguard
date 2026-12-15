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
- Lossless external working memory (F-22 / F-24): before any compaction drops
  or folds turns, archives the verbatim pre-compaction transcript to
  `/tmp/_vanguard/memory/archive_XX.md`, appends the deterministic ledger to
  `/tmp/_vanguard/memory/working_memory.md`, offloads collapsible long tool
  outputs to `/tmp/_vanguard/logs/tool_XXXX_*.log` (reusing existing log paths),
  and re-injects a live `[External Scratch Memory Index]` summarizing active
  files in `/tmp/_vanguard/` (including `requirements_register.json` progress).
- Transparent 2-stage compaction (F-22): Stage 1 folds only oversized older
  `"tool"` outputs & older inline images inside `messages[2:cut]` while keeping
  every `assistant` reasoning/plan prose message and `tool_calls` pair verbatim.
  When hysteresis `low_watermark` (`0.65 * threshold_tokens`) is reached, LLM
  summarization is skipped entirely at $0 API cost.
- Prefix-Replay summarization (F-23): when Stage 2 LLM summarization is needed
  and `tools` are supplied, replays the *unmodified* `messages[:cut]` prefix
  with `tools=tools, tool_choice="none", enable_cache=True` to preserve KV
  prefix cache hits, automatically falling back to `tools=None, tool_choice=None,
  enable_cache=False` on provider HTTP 400 (`BadRequestError`) or empty reply.
- Tight-deadline safe: falls back to zero-latency deterministic ledger
  compaction when deadline is tight or negative (preventing the `finish()`
  negative-timeout crash!).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import re
import shlex
from typing import Any

import openai

from .model_client import ContextOverflowError, OutOfTimeError, strip_think_tags

DEFAULT_COMPACT_AT_TOKENS = 165_000
DEFAULT_LOW_WATERMARK_RATIO = 0.65
TRANSPARENT_COLLAPSE_MIN_CHARS = 1_200
TRANSPARENT_HEAD_CHARS = 280
TRANSPARENT_TAIL_CHARS = 180
TRANSPARENT_MARKER = "[TRANSPARENT_COMPACT]"
TRANSPARENT_INDEX_HEADER = "[Transparent Compaction — External Scratch Memory Index]"
DEFAULT_MEMORY_DIR = "/tmp/_vanguard/memory"
DEFAULT_DEAD_LIST_PATH = "/tmp/_vanguard/memory/dead_list.md"
DEFAULT_TOOL_LOG_DIR = "/tmp/_vanguard/logs"
MAX_ARCHIVE_WRITE_CHARS = 3_000_000
IMAGE_TOKENS_ESTIMATE = 1_600
DEFAULT_KEEP_RECENT_IMAGES = 2
DEFAULT_IMAGE_EVICT_TRIGGER = 14
MIN_LLM_COMPACT_SEC = 8.0
MIN_DISK_ARCHIVE_SEC = 1.5
MIN_INDEX_PROBE_SEC = 10.0
UNREAD_MIN_KEEP_CHARS = 800

EXISTING_OFFLOAD_PATH_RE = re.compile(
    r"(/tmp/_vanguard/logs/(?:bash|mcp|tool)_[A-Za-z0-9_.\-]+\.log)"
)
_WORKSPACE_INDEX_PROBE_PY = (
    "import json,os\n"
    "root='/tmp/_vanguard'\n"
    "out={'exists':os.path.isdir(root),'files':[],'dirs':{},'req':None,'dead_list':None}\n"
    "if out['exists']:\n"
    " for fn in ('corpus_triage.json','design_state.json','solve_state.py','render_deliverables.py','generate_deliverables.py','build_deliverables.py','requirements_register.json'):\n"
    "  p=os.path.join(root,fn)\n"
    "  if os.path.isfile(p):\n"
    "   out['files'].append([fn,os.path.getsize(p)])\n"
    " for dn in ('extracted','logs','memory','renders','input_tiles'):\n"
    "  dp=os.path.join(root,dn)\n"
    "  if os.path.isdir(dp):\n"
    "   try: out['dirs'][dn]=len(os.listdir(dp))\n"
    "   except OSError: pass\n"
    " rp=os.path.join(root,'requirements_register.json')\n"
    " if os.path.isfile(rp) and os.path.getsize(rp)<=2_000_000:\n"
    "  try:\n"
    "   d=json.load(open(rp,'r',encoding='utf-8'))\n"
    "   rows=d if isinstance(d,list) else (d.get('requirements') or d.get('items') or d.get('entries') or []) if isinstance(d,dict) else []\n"
    "   rows=[r for r in rows if isinstance(r,dict)]\n"
    "   if rows:\n"
    "    passed=sum(1 for r in rows if r.get('passed') is True)\n"
    "    open_ids=[str(r.get('id') or r.get('req_id') or r.get('name') or f'#{i}')[:32] for i,r in enumerate(rows,1) if r.get('passed') is not True][:8]\n"
    "    out['req']={'passed':passed,'total':len(rows),'open_ids':open_ids}\n"
    "  except Exception: pass\n"
    " dlp=os.path.join(root,'memory','dead_list.md')\n"
    " if os.path.isfile(dlp) and os.path.getsize(dlp)<=200_000:\n"
    "  try:\n"
    "   entries=[ln.strip() for ln in open(dlp,'r',encoding='utf-8',errors='replace') if ln.strip().startswith(('- ','* '))]\n"
    "   if entries:\n"
    "    out['dead_list']={'count':len(entries),'latest':[e[:120] for e in entries[-3:]]}\n"
    "  except Exception: pass\n"
    "print(json.dumps(out,ensure_ascii=False))\n"
)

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


def _safe_filename_slug(text: str, *, max_len: int = 40) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", (text or "tool").strip()).strip("._")
    return (slug or "tool")[:max_len]


def build_tool_call_meta_map(
    messages: list[dict[str, Any]],
) -> dict[str, tuple[str, dict[str, Any]]]:
    """Maps `tool_call_id -> (tool_name, parsed_args_dict)` across `messages`."""
    mapping: dict[str, tuple[str, dict[str, Any]]] = {}
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            cid = str(tc.get("id") or "").strip()
            if not cid:
                continue
            fn = tc.get("function") or {}
            fname = str(fn.get("name") or "tool")
            raw_args = fn.get("arguments")
            if isinstance(raw_args, dict):
                args_obj = raw_args
            elif isinstance(raw_args, str) and raw_args.strip():
                try:
                    parsed = json.loads(raw_args)
                    args_obj = parsed if isinstance(parsed, dict) else {}
                except ValueError:
                    args_obj = {}
            else:
                args_obj = {}
            mapping[cid] = (fname, args_obj)
    return mapping


def _describe_tool_signature(tool_name: str, args_obj: dict[str, Any]) -> str:
    if tool_name in ("read_file", "write_file", "edit_file"):
        p = str(args_obj.get("path") or "").strip()
        if p:
            off = args_obj.get("offset")
            lim = args_obj.get("limit")
            if off is not None or lim is not None:
                return f"{tool_name}(path={p!r}, offset={off}, limit={lim})"
            return f"{tool_name}(path={p!r})"
    elif tool_name == "bash":
        cmd = " ".join(str(args_obj.get("command") or "").split())
        if cmd:
            return f"bash({cmd[:96]!r})"
    elif tool_name == "mcp_call":
        target = str(args_obj.get("tool") or "").strip()
        if target:
            return f"mcp_call(tool={target!r})"
    elif tool_name in ("mcp_search", "mcp_find"):
        q = str(args_obj.get("query") or "").strip()
        if q:
            return f"{tool_name}(query={q[:60]!r})"
    return tool_name


def _infer_existing_source_path(
    text: str, tool_name: str, args_obj: dict[str, Any]
) -> str | None:
    m = EXISTING_OFFLOAD_PATH_RE.search(text or "")
    if m:
        return m.group(1)
    if tool_name == "read_file":
        p = str(args_obj.get("path") or "").strip()
        if p.startswith("/"):
            return p
    return None


def _format_collapsed_tool_text(
    raw_text: str,
    *,
    signature: str,
    recovery_path: str | None,
    head_chars: int = TRANSPARENT_HEAD_CHARS,
    tail_chars: int = TRANSPARENT_TAIL_CHARS,
) -> str:
    n_chars = len(raw_text)
    n_lines = raw_text.count("\n") + 1
    qty_samples: list[str] = []
    seen_q: set[str] = set()
    for qm in ENG_QUANTITY_RE.finditer(raw_text):
        q = " ".join(qm.group(0).split())
        if q not in seen_q:
            seen_q.add(q)
            qty_samples.append(q)
            if len(qty_samples) >= 4:
                break
    head = raw_text[: max(0, int(head_chars))].rstrip()
    tail = raw_text[-max(0, int(tail_chars)) :].lstrip() if tail_chars > 0 else ""
    header = (
        f"{TRANSPARENT_MARKER} {signature} — {n_chars:,} chars ({n_lines:,} lines) folded "
        "to preserve prompt cache & context budget."
    )
    meta_lines = [header]
    if recovery_path:
        meta_lines.append(
            f"Full verbatim output available at: {recovery_path} "
            "(inspect with read_file/grep if exact lines or figures are needed)."
        )
    else:
        meta_lines.append(
            "Check /tmp/_vanguard/memory/ archive files via read_file/grep for verbatim history."
        )
    if qty_samples:
        meta_lines.append("Sample quantities: " + "; ".join(qty_samples))
    meta_lines.append(f"--- head ---\n{head}")
    if tail and n_chars > (head_chars + tail_chars + 32):
        meta_lines.append(f"--- tail ---\n{tail}")
    return "\n".join(meta_lines)


def _find_collapsible_tool_slots(
    messages: list[dict[str, Any]],
    *,
    cut: int,
    min_chars: int = TRANSPARENT_COLLAPSE_MIN_CHARS,
) -> list[tuple[int, int | None, str, str, dict[str, Any]]]:
    """Lists `(msg_idx, block_idx_or_None, raw_text, tool_name, args_obj)` eligible to fold."""
    meta_map = build_tool_call_meta_map(messages)
    slots: list[tuple[int, int | None, str, str, dict[str, Any]]] = []
    upper = max(2, min(int(cut), len(messages)))
    cap = max(200, int(min_chars))
    for m_idx in range(2, upper):
        msg = messages[m_idx]
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            continue
        cid = str(msg.get("tool_call_id") or "").strip()
        tool_name, args_obj = meta_map.get(cid, (str(msg.get("name") or "tool"), {}))
        content = msg.get("content")
        if isinstance(content, str):
            if len(content) > cap and TRANSPARENT_MARKER not in content:
                slots.append((m_idx, None, content, tool_name, args_obj))
        elif isinstance(content, list):
            for b_idx, block in enumerate(content):
                if (
                    isinstance(block, dict)
                    and block.get("type") == "text"
                    and isinstance(block.get("text"), str)
                ):
                    txt = block["text"]
                    if len(txt) > cap and TRANSPARENT_MARKER not in txt:
                        slots.append((m_idx, b_idx, txt, tool_name, args_obj))
    return slots


def collapse_old_tool_outputs(
    messages: list[dict[str, Any]],
    *,
    cut: int,
    min_chars: int = TRANSPARENT_COLLAPSE_MIN_CHARS,
    head_chars: int = TRANSPARENT_HEAD_CHARS,
    tail_chars: int = TRANSPARENT_TAIL_CHARS,
    offloaded_paths: dict[tuple[int, int | None], str] | None = None,
) -> tuple[list[dict[str, Any]], int, int]:
    """Non-destructively folds oversized older `'tool'` outputs & images inside `messages[2:cut]`.

    Every `assistant` visible prose message, `tool_calls` array, `messages[:2]`,
    and `messages[cut:]` stays 100% verbatim to avoid post-compaction plan loss.
    Returns `(new_messages, collapsed_count, saved_chars_equiv)`.
    """
    out = [copy.deepcopy(m) for m in messages]
    upper = max(2, min(int(cut), len(out)))
    meta_map = build_tool_call_meta_map(out)
    cap = max(200, int(min_chars))
    path_lookup = offloaded_paths or {}
    collapsed = 0
    saved_chars = 0

    for m_idx in range(2, upper):
        msg = out[m_idx]
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            continue
        cid = str(msg.get("tool_call_id") or "").strip()
        tool_name, args_obj = meta_map.get(cid, (str(msg.get("name") or "tool"), {}))
        sig = _describe_tool_signature(tool_name, args_obj)
        content = msg.get("content")
        if isinstance(content, str):
            if len(content) > cap and TRANSPARENT_MARKER not in content:
                rec_path = path_lookup.get((m_idx, None)) or _infer_existing_source_path(
                    content, tool_name, args_obj
                )
                folded = _format_collapsed_tool_text(
                    content,
                    signature=sig,
                    recovery_path=rec_path,
                    head_chars=head_chars,
                    tail_chars=tail_chars,
                )
                if len(folded) < len(content):
                    saved_chars += len(content) - len(folded)
                    msg["content"] = folded
                    collapsed += 1
        elif isinstance(content, list):
            for b_idx, block in enumerate(content):
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text" and isinstance(block.get("text"), str):
                    txt = block["text"]
                    if len(txt) > cap and TRANSPARENT_MARKER not in txt:
                        rec_path = path_lookup.get((m_idx, b_idx)) or _infer_existing_source_path(
                            txt, tool_name, args_obj
                        )
                        folded = _format_collapsed_tool_text(
                            txt,
                            signature=sig,
                            recovery_path=rec_path,
                            head_chars=head_chars,
                            tail_chars=tail_chars,
                        )
                        if len(folded) < len(txt):
                            saved_chars += len(txt) - len(folded)
                            block["text"] = folded
                            collapsed += 1
                elif btype in ("image_url", "image"):
                    src_hint = str(args_obj.get("path") or "").strip()
                    hint_part = f" (source: {src_hint})" if src_hint else ""
                    content[b_idx] = {
                        "type": "text",
                        "text": (
                            f"{TRANSPARENT_MARKER} Earlier image from {sig}{hint_part} folded "
                            "to preserve context budget; re-read from disk via read_file if needed."
                        ),
                    }
                    saved_chars += IMAGE_TOKENS_ESTIMATE * 4
                    collapsed += 1

    return out, collapsed, saved_chars


def _format_content_for_archive(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                parts.append(str(block.get("text") or ""))
            elif btype in ("image_url", "image"):
                url = ""
                if isinstance(block.get("image_url"), dict):
                    url = str(block["image_url"].get("url") or "")
                elif isinstance(block.get("image_url"), str):
                    url = block["image_url"]
                digest = hashlib.sha256(url.encode("utf-8", "replace")).hexdigest()[:12]
                parts.append(
                    f"[inline image omitted from markdown archive; len={len(url):,} chars, sha256[:12]={digest}]"
                )
            else:
                parts.append(json.dumps(block, ensure_ascii=False))
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


def format_transcript_archive(
    messages: list[dict[str, Any]],
    *,
    compaction_seq: int,
    cut: int,
    mode: str,
    ledger_block: str,
    max_chars: int = MAX_ARCHIVE_WRITE_CHARS,
) -> str:
    """Formats `messages[:cut]` into a verbatim, grep-friendly Markdown archive."""
    meta_map = build_tool_call_meta_map(messages)
    lines: list[str] = [
        f"# PLE-Vanguard Compaction Archive #{compaction_seq:02d}",
        f"- mode: `{mode}`",
        f"- archived_message_span: `messages[0:{cut}]` (total messages at compaction: `{len(messages)}`)",
        "",
        ledger_block,
        "",
        "---",
        "",
    ]
    upper = max(0, min(int(cut), len(messages)))
    for idx in range(upper):
        msg = messages[idx]
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "unknown")
        if idx == 0 and role == "system":
            sys_len = len(_format_content_for_archive(msg.get("content")))
            lines.append(f"## Msg {idx:03d} | role=system (static prompt omitted, {sys_len:,} chars)")
            lines.append("")
            continue
        extra = ""
        if role == "tool":
            cid = str(msg.get("tool_call_id") or "").strip()
            tname, targs = meta_map.get(cid, (str(msg.get("name") or "tool"), {}))
            extra = f" | call_id={cid} | sig={_describe_tool_signature(tname, targs)}"
        lines.append(f"## Msg {idx:03d} | role={role}{extra}")
        body = _format_content_for_archive(msg.get("content"))
        if body:
            lines.append(body)
        tcs = msg.get("tool_calls") or []
        if tcs:
            lines.append("### tool_calls")
            for tc in tcs:
                if isinstance(tc, dict):
                    fn = tc.get("function") or {}
                    lines.append(
                        f"- `{tc.get('id', '')}` `{fn.get('name', '')}`: `{fn.get('arguments', '')}`"
                    )
        lines.append("")
    full = "\n".join(lines)
    if len(full) > max_chars:
        keep_head = max_chars * 2 // 3
        keep_tail = max_chars - keep_head
        omitted = len(full) - max_chars
        full = (
            f"{full[:keep_head]}\n\n"
            f"[... {omitted:,} chars clipped to respect {max_chars:,}-char archive cap ...]\n\n"
            f"{full[-keep_tail:]}"
        )
    return full


def _strip_prior_transparent_index(
    messages: list[dict[str, Any]], *, upper: int
) -> tuple[list[dict[str, Any]], int]:
    """Removes superseded transparent-index notes inside `messages[:upper]` to avoid bloat."""
    kept: list[dict[str, Any]] = []
    removed_before_upper = 0
    for idx, msg in enumerate(messages):
        if (
            idx < upper
            and idx >= 2
            and isinstance(msg, dict)
            and msg.get("role") == "user"
            and isinstance(msg.get("content"), str)
            and msg["content"].lstrip().startswith(TRANSPARENT_INDEX_HEADER)
        ):
            removed_before_upper += 1
            continue
        kept.append(msg)
    return kept, max(2, upper - removed_before_upper)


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


_PREINSTALLED_SCRATCH_BASENAMES: frozenset[str] = frozenset(
    {
        "eng_toolkit.py",
        "eng_standards_50.py",
        "ooxml_verifier.py",
        "drawing_tiler.py",
        "vanguard_invariants.py",
        "vanguard_mech.py",
        "vanguard_elec.py",
        "vanguard_civil_struct.py",
        "vanguard_grader_lens.py",
        "toolkit_registry.py",
        "_vanguard_audit_runner.py",
    }
)
_AUDIT_TAG_RE = re.compile(r"\[([A-Z][A-Z0-9_]{3,})\]")
_PLATEAU_PRIORITY_AUDIT_TAGS: frozenset[str] = frozenset(
    {
        "TABLE_ALL_PASS_CONTRADICTION",
        "TABLE_HARD_FAIL_PRESENT",
        "KNIFE_EDGE_MARGIN",
        "XARTIFACT_SCALE_SLIP",
        "XARTIFACT_NUMERIC_DRIFT",
        "DISPOSITION_BLANK_OR_DEFERRAL",
        "DISPOSITION_STUB_OR_MISSING_REFS",
        "CSI_SPEC_MISSING_PART",
        "SPEC_UNRESOLVED_EDIT_BRACKET",
        "MOP_MISSING_SAFETY_ISOLATION",
        "MOP_MISSING_ACCEPTANCE_CRITERIA",
        "MOP_MISSING_ABORT_ROLLBACK",
        "NARRATIVE_SUPERSEDED_UNQUALIFIED",
        "NARRATIVE_SILENT_EXCLUSION",
        "RUBRIC_HEDGED_VERDICT",
        "REPORT_DRAFT_PLACEHOLDER",
        "RUBRIC_MISSING_RATIONALE",
        "RUBRIC_NO_QUANTITATIVE_EVIDENCE",
        "DXF_DIM_OVERRIDE_MISMATCH",
        "XLSX_HARDCODE_IN_FORMULA_COL",
        "REGISTER_MISSING",
        "JSON_EMPTY_FIELD",
        "XLSX_NO_FORMULAS",
        "STAGED_UNPROMOTED",
    }
)


class SemanticPlateauDetector:
    """Detects 1-story local-optimum grooves even when tool calls return `exit_code=0`.

    Triggers a bounded Runtime Gate 0.5 (2-Story Structural Escalation) interrupt when:
    1. The same agent-authored `.py` script is mutated `>= script_churn_threshold` times
       (monolithic patch churn without escaping the current structure), OR
    2. `>= audit_stall_threshold` consecutive Gate-1 audit snapshots retain unresolved
       critical errors or identical priority Grader-Lens warning tags with non-decreasing
       issue count, OR
    3. `requirements_register.json` `unmet_req_count > 0` fails to decrease across
       `>= unmet_req_stall_threshold` consecutive verification checkpoints.
    """

    def __init__(
        self,
        *,
        script_churn_threshold: int = 3,
        audit_stall_threshold: int = 2,
        unmet_req_stall_threshold: int = 2,
        cooldown_turns: int = 4,
        max_escalations: int = 2,
        dead_list_path: str = DEFAULT_DEAD_LIST_PATH,
    ) -> None:
        self.script_churn_threshold: int = max(2, int(script_churn_threshold))
        self.audit_stall_threshold: int = max(2, int(audit_stall_threshold))
        self.unmet_req_stall_threshold: int = max(2, int(unmet_req_stall_threshold))
        self.cooldown_turns: int = max(1, int(cooldown_turns))
        self.max_escalations: int = max(1, int(max_escalations))
        self.dead_list_path: str = dead_list_path

        self.turn_index: int = 0
        self._script_mutations: dict[str, int] = {}
        self._last_audit_sig: tuple[int, tuple[str, ...]] | None = None
        self._audit_stall_streak: int = 0
        self._last_unmet_req: int | None = None
        self._unmet_req_stall_streak: int = 0
        self._escalation_count: int = 0
        self._last_escalation_turn: int = -10_000
        self._last_escalation_reason: str | None = None
        self.last_warning: str | None = None

    @property
    def escalation_count(self) -> int:
        return self._escalation_count

    @property
    def has_escalated(self) -> bool:
        return self._escalation_count > 0

    @property
    def last_escalation_reason(self) -> str | None:
        return self._last_escalation_reason

    def advance_turn(self, turn: int | None = None) -> int:
        if turn is None:
            self.turn_index += 1
        else:
            self.turn_index = int(turn)
        return self.turn_index

    def _can_escalate(self) -> bool:
        if self._escalation_count >= self.max_escalations:
            return False
        if (self.turn_index - self._last_escalation_turn) < self.cooldown_turns:
            return False
        return True

    def _emit_escalation(self, reason: str, target_hint: str = "") -> str:
        self._escalation_count += 1
        self._last_escalation_turn = self.turn_index
        self._last_escalation_reason = reason
        target_clause = f" Target: `{target_hint}`." if target_hint else ""
        msg = (
            f"[RUNTIME GATE 0.5 — 2-STORY STRUCTURAL ESCALATION (#{self._escalation_count}): "
            f"{reason}]{target_clause}\n"
            "You appear locked inside a 1-story local-optimum patching loop (`exit_code=0` "
            "micro-edits within the same script/premise). STOP editing the deliverable monolith "
            "on this turn and perform a 3-point 2-Story X-Ray Audit before touching deliverables again:\n"
            "1. **Entropy / Solver-Renderer Decoupling**: Do NOT keep patching a 30-50 KB "
            "`generate_deliverables.py` monolith. Keep physics/constraint/MILP solving in a compact "
            "`/tmp/_vanguard/solve_state.py` -> `/tmp/_vanguard/design_state.json`, and let "
            "`render_deliverables.py` (or `generate_deliverables.py`) ONLY read `design_state.json`.\n"
            "2. **Overdetermination & Order Inversion (10-Line Falsification)**: Run a concise "
            "Python check to test whether an upstream fixed assumption (governing revision, load "
            "philosophy, sequential sizing order, Z-band/routing assignment, or unit conversion) "
            "makes $G=1$ mathematically overdetermined (`OVERDET`). Invert the solve order or "
            "co-solve jointly (`scipy.optimize.milp` / joint equilibrium) instead of 1-parameter tweaks.\n"
            f"3. **Conditional Dead List**: Append the stalled approach to `{self.dead_list_path}` "
            "using `- <approach>: <observed failure/margin> | Premise: <fixed assumption> | "
            "Unlock condition: <change required to revive>` so it is never reinvented after compaction."
        )
        self.last_warning = msg
        return msg

    @staticmethod
    def _normalize_script_path(path: str) -> str:
        return str(path or "").replace("\\", "/").strip()

    def record_script_mutation(
        self,
        path: str,
        *,
        tool_name: str = "write_file",
        is_error: bool = False,
    ) -> str | None:
        """Records a successful mutation to an agent-authored `.py` script."""
        if is_error:
            return None
        norm = self._normalize_script_path(path)
        if not norm.endswith(".py"):
            return None
        base = norm.rsplit("/", 1)[-1]
        if base in _PREINSTALLED_SCRATCH_BASENAMES or base.startswith("_vanguard_audit_"):
            return None

        count = self._script_mutations.get(norm, 0) + 1
        self._script_mutations[norm] = count
        if count >= self.script_churn_threshold and self._can_escalate():
            # Reset counter for this path so a subsequent escalation requires fresh churn.
            self._script_mutations[norm] = 0
            return self._emit_escalation(
                f"script `{base}` was mutated {count}x via `{tool_name}` without escaping the current design cycle",
                target_hint=norm,
            )
        return None

    def record_audit_snapshot(
        self,
        *,
        critical_errors: list[str] | tuple[str, ...],
        warnings: list[str] | tuple[str, ...],
        unmet_req_count: int | None = None,
    ) -> str | None:
        """Tracks consecutive Gate-1 audits and unmet requirement counts for plateau stalls."""
        crit_count = len(critical_errors)
        priority_tags: set[str] = set()
        for item in (*critical_errors, *warnings):
            for tag in _AUDIT_TAG_RE.findall(str(item)):
                if tag in _PLATEAU_PRIORITY_AUDIT_TAGS:
                    priority_tags.add(tag)

        sig = (crit_count, tuple(sorted(priority_tags)))
        has_active_defect = crit_count > 0 or bool(priority_tags)
        if has_active_defect:
            if (
                self._last_audit_sig is not None
                and sig[0] >= self._last_audit_sig[0]
                and (sig == self._last_audit_sig or (crit_count > 0 and self._last_audit_sig[0] > 0))
            ):
                self._audit_stall_streak += 1
            else:
                self._audit_stall_streak = 1
            self._last_audit_sig = sig
        else:
            self._last_audit_sig = None
            self._audit_stall_streak = 0

        if unmet_req_count is not None:
            u = int(unmet_req_count)
            if u > 0:
                if self._last_unmet_req is not None and u >= self._last_unmet_req:
                    self._unmet_req_stall_streak += 1
                else:
                    self._unmet_req_stall_streak = 1
                self._last_unmet_req = u
            else:
                self._last_unmet_req = 0
                self._unmet_req_stall_streak = 0

        if self._audit_stall_streak >= self.audit_stall_threshold and self._can_escalate():
            streak = self._audit_stall_streak
            self._audit_stall_streak = 0
            tags_str = ", ".join(f"[{t}]" for t in sig[1][:4]) or "critical_errors"
            return self._emit_escalation(
                f"Gate-1 defects stalled across {streak} consecutive audits (crit={crit_count}, tags={tags_str})"
            )

        if (
            self._unmet_req_stall_streak >= self.unmet_req_stall_threshold
            and self._can_escalate()
        ):
            streak = self._unmet_req_stall_streak
            u_now = self._last_unmet_req
            self._unmet_req_stall_streak = 0
            return self._emit_escalation(
                f"requirements_register.json stayed at {u_now} unmet item(s) across {streak} consecutive checks"
            )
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
        low_watermark_ratio: float = DEFAULT_LOW_WATERMARK_RATIO,
        memory_dir: str = DEFAULT_MEMORY_DIR,
        tool_log_dir: str = DEFAULT_TOOL_LOG_DIR,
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
        self.low_watermark_ratio: float = min(
            0.90, max(0.30, float(low_watermark_ratio))
        )
        self.memory_dir: str = (memory_dir or DEFAULT_MEMORY_DIR).rstrip("/")
        self.tool_log_dir: str = (tool_log_dir or DEFAULT_TOOL_LOG_DIR).rstrip("/")
        self.compaction_count: int = 0
        self.last_compacted: bool = False
        self.last_warning: str | None = None
        self.last_compaction_mode: str = "none"
        self.last_collapsed_tools: int = 0
        self.last_before_tokens: int = 0
        self.last_after_tokens: int = 0
        self.last_archive_path: str | None = None
        self.last_working_memory_path: str | None = None
        self._tool_log_counter: int = 0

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
        memory_index_block: str = "",
    ) -> list[dict[str, Any]]:
        prefix_msgs = [copy.deepcopy(m) for m in messages[: min(2, len(messages))]]
        tail_msgs = [copy.deepcopy(m) for m in messages[cut:]]

        note_parts = [
            "[Compacted Work Progress — Earlier Turns Summarized]",
            summary_body.strip(),
            ledger_block,
        ]
        if memory_index_block.strip():
            note_parts.append(memory_index_block.strip())
        if warning:
            note_parts.append(warning)

        note_msg: dict[str, Any] = {
            "role": "user",
            "content": "\n\n".join(p for p in note_parts if p),
        }
        rebuilt = [*prefix_msgs, note_msg, *tail_msgs]
        rebuilt, _ = evict_old_images(rebuilt, keep_recent_images=DEFAULT_KEEP_RECENT_IMAGES)
        return merge_adjacent_users(rebuilt)

    async def _persist_lossless_memory(
        self,
        messages: list[dict[str, Any]],
        *,
        cut: int,
        compaction_seq: int,
        mode: str,
        ledger_block: str,
        eff_deadline: float | None,
    ) -> tuple[str | None, str | None]:
        """Archives `messages[:cut]` verbatim & appends cumulative `working_memory.md`."""
        if self.session is None or not hasattr(self.session, "write_file"):
            return None, None
        if eff_deadline is not None and eff_deadline < MIN_DISK_ARCHIVE_SEC:
            return None, None

        archive_path: str | None = None
        wm_path: str | None = None
        cand_archive = f"{self.memory_dir}/archive_{compaction_seq:02d}.md"
        try:
            archive_text = format_transcript_archive(
                messages,
                compaction_seq=compaction_seq,
                cut=cut,
                mode=mode,
                ledger_block=ledger_block,
            )
            await self.session.write_file(cand_archive, archive_text, append=False)
            archive_path = cand_archive
        except Exception:  # noqa: BLE001
            archive_path = None

        cand_wm = f"{self.memory_dir}/working_memory.md"
        try:
            entry_lines = [
                f"\n## Checkpoint #{compaction_seq:02d} (mode={mode}, span=0:{cut})",
            ]
            if archive_path:
                entry_lines.append(f"- Verbatim archive: `{archive_path}`")
            entry_lines.append(ledger_block)
            entry_lines.append("")
            await self.session.write_file(
                cand_wm, "\n".join(entry_lines), append=True
            )
            wm_path = cand_wm
        except Exception:  # noqa: BLE001
            wm_path = None

        return archive_path, wm_path

    async def _offload_collapsible_tool_outputs(
        self,
        messages: list[dict[str, Any]],
        *,
        cut: int,
        min_chars: int,
        eff_deadline: float | None,
    ) -> dict[tuple[int, int | None], str]:
        """Writes raw collapsible tool outputs without an existing disk path to `logs/`."""
        saved: dict[tuple[int, int | None], str] = {}
        if self.session is None or not hasattr(self.session, "write_file"):
            return saved
        if eff_deadline is not None and eff_deadline < MIN_DISK_ARCHIVE_SEC:
            return saved
        slots = _find_collapsible_tool_slots(messages, cut=cut, min_chars=min_chars)
        for m_idx, b_idx, raw_text, tool_name, args_obj in slots:
            if _infer_existing_source_path(raw_text, tool_name, args_obj):
                continue
            self._tool_log_counter += 1
            slug = _safe_filename_slug(
                str(args_obj.get("tool") or tool_name)
                if tool_name == "mcp_call"
                else tool_name
            )
            path = f"{self.tool_log_dir}/tool_{self._tool_log_counter:04d}_{slug}.log"
            try:
                await self.session.write_file(path, raw_text, append=False)
                saved[(m_idx, b_idx)] = path
            except Exception:  # noqa: BLE001
                continue
        return saved

    async def _collect_workspace_memory_index(
        self,
        *,
        archive_path: str | None,
        working_memory_path: str | None,
        offloaded_tool_count: int = 0,
        eff_deadline: float | None = None,
    ) -> str:
        """Builds a compact pointer block linking live `/tmp/_vanguard/` scratch files."""
        lines: list[str] = []
        if archive_path:
            lines.append(f"- Verbatim Pre-Compaction Archive: `{archive_path}`")
        if working_memory_path:
            lines.append(f"- Cumulative Facts Memory: `{working_memory_path}`")
        if offloaded_tool_count > 0:
            lines.append(
                f"- Offloaded Full Tool Logs (this step): {offloaded_tool_count} file(s) in `{self.tool_log_dir}/`"
            )

        if (
            self.session is not None
            and hasattr(self.session, "exec")
            and (eff_deadline is None or eff_deadline >= MIN_INDEX_PROBE_SEC)
        ):
            try:
                res = await self.session.exec(
                    f"python3 -c {shlex.quote(_WORKSPACE_INDEX_PROBE_PY)}",
                    timeout_sec=5,
                )
                if isinstance(res, dict) and int(res.get("exit_code", 1)) == 0:
                    raw_out = str(res.get("output") or "").strip().splitlines()
                    if raw_out:
                        info = json.loads(raw_out[-1])
                        if isinstance(info, dict) and info.get("exists"):
                            req = info.get("req")
                            if isinstance(req, dict) and req.get("total"):
                                open_ids = req.get("open_ids") or []
                                open_s = (
                                    "; open IDs: " + ", ".join(str(x) for x in open_ids)
                                    if open_ids
                                    else " (all passed)"
                                )
                                lines.append(
                                    f"- `/tmp/_vanguard/requirements_register.json`: "
                                    f"{req.get('passed', 0)}/{req.get('total', 0)} passed{open_s}"
                                )
                            dead_list = info.get("dead_list")
                            if isinstance(dead_list, dict) and int(dead_list.get("count") or 0) > 0:
                                dl_latest = dead_list.get("latest") or []
                                dl_preview = " | ".join(str(x) for x in dl_latest[:3])
                                lines.append(
                                    f"- Conditional Dead List (`{DEFAULT_DEAD_LIST_PATH}`): "
                                    f"{int(dead_list['count'])} rejected approach(es) — DO NOT RETRY "
                                    f"unless unlock condition holds: {dl_preview}"
                                )
                            files = info.get("files") or []
                            if files:
                                fmt_files = [
                                    f"{fn} ({max(1, int(sz) // 1024)} KB)"
                                    for fn, sz in files
                                    if fn != "requirements_register.json"
                                ]
                                if fmt_files:
                                    lines.append(
                                        "- Active Scratch Files (`/tmp/_vanguard/`): "
                                        + ", ".join(fmt_files)
                                    )
                            dirs = info.get("dirs") or {}
                            dir_items = [
                                f"{dn}/ ({cnt})"
                                for dn, cnt in sorted(dirs.items())
                                if int(cnt or 0) > 0
                            ]
                            if dir_items:
                                lines.append(
                                    "- Scratch Directories (`/tmp/_vanguard/`): "
                                    + ", ".join(dir_items)
                                )
            except Exception:  # noqa: BLE001
                pass

        if not lines:
            return ""
        lines.append(
            "- Lossless Recovery: No raw evidence was discarded; use `read_file(path, offset, limit)` "
            "or `bash` `grep` on `/tmp/_vanguard/memory/` and `/tmp/_vanguard/logs/` to retrieve exact text/numbers."
        )
        return "[External Scratch Memory Index — Lossless Recovery]\n" + "\n".join(lines)

    async def compact(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        force: bool = False,
        deadline_sec: float | None = None,
        reserve_sec: float = 0.0,
        reported_prompt_tokens: int = 0,
        enable_transparent_stage1: bool = True,
        prefer_stage1_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Non-destructively compacts `messages` via lossless memory + 2-stage APEC + Prefix-Replay."""
        self.last_compacted = False
        self.last_warning = None
        self.last_compaction_mode = "none"
        self.last_collapsed_tools = 0
        self.last_archive_path = None
        self.last_working_memory_path = None
        before_est = estimate_tokens(messages, tools)
        self.last_before_tokens = before_est
        self.last_after_tokens = before_est

        if len(messages) <= 2:
            if force:
                shrunk = shrink_unread_tool_outputs(messages)
                self.last_compacted = shrunk != messages
                if self.last_compacted:
                    self.last_compaction_mode = "shrink_unread"
                    self.last_after_tokens = estimate_tokens(shrunk, tools)
                return shrunk
            return copy.deepcopy(messages)

        groups = atomic_turn_groups(messages, start_idx=2)
        if len(groups) <= 1:
            # Only 1 indivisible turn group exists after `[system, user]`!
            if force:
                shrunk = shrink_unread_tool_outputs(messages)
                self.last_compacted = shrunk != messages
                if self.last_compacted:
                    self.last_compaction_mode = "shrink_unread"
                    self.last_after_tokens = estimate_tokens(shrunk, tools)
                return shrunk
            return copy.deepcopy(messages)

        cut = self._choose_atomic_cut(messages, groups)
        if cut <= 2:
            if force:
                shrunk = shrink_unread_tool_outputs(messages)
                self.last_compacted = shrunk != messages
                if self.last_compacted:
                    self.last_compaction_mode = "shrink_unread"
                    self.last_after_tokens = estimate_tokens(shrunk, tools)
                return shrunk
            return copy.deepcopy(messages)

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
        threshold = self.threshold_tokens()
        low_watermark = max(512, int(threshold * self.low_watermark_ratio))
        next_seq = self.compaction_count + 1

        # ------------------------------------------------------------------
        # Stage 1 (F-22): Transparent tool-output folding ($0 API cost).
        # Keeps every assistant prose message & tool_calls pair verbatim!
        # Only commits when hysteresis `low_watermark` is genuinely met.
        # ------------------------------------------------------------------
        if enable_transparent_stage1:
            preview_msgs, collapsed_cnt, saved_chars = collapse_old_tool_outputs(
                messages, cut=cut, min_chars=TRANSPARENT_COLLAPSE_MIN_CHARS
            )
            if collapsed_cnt > 0 and saved_chars >= 2_400:
                after_preview_est = estimate_tokens(preview_msgs, tools)
                saved_tokens = max(0, before_est - after_preview_est)
                eff_before = max(before_est, int(reported_prompt_tokens or 0))
                # F-25: scale char-estimated savings by real/estimated prompt ratio (clamped 1.0..2.5)
                # so Gemini/provider tokenizer inflation does not falsely skip zero-cost Stage 1.
                tok_scale = (
                    max(1.0, min(2.5, eff_before / float(before_est)))
                    if before_est > 0 and eff_before > before_est
                    else 1.0
                )
                scaled_saved = int(round(saved_tokens * tok_scale))
                eff_after = max(after_preview_est, eff_before - scaled_saved)
                min_gain = (
                    max(1_000, int(before_est * 0.15)) if force else 600
                )
                stage1_ok = saved_tokens >= min_gain and (
                    eff_after <= low_watermark
                    or (prefer_stage1_only and not force and scaled_saved >= 1_500)
                )
                if stage1_ok:
                    offloaded_map = await self._offload_collapsible_tool_outputs(
                        messages,
                        cut=cut,
                        min_chars=TRANSPARENT_COLLAPSE_MIN_CHARS,
                        eff_deadline=eff_deadline,
                    )
                    if offloaded_map:
                        stage1_msgs, collapsed_cnt, _ = collapse_old_tool_outputs(
                            messages,
                            cut=cut,
                            min_chars=TRANSPARENT_COLLAPSE_MIN_CHARS,
                            offloaded_paths=offloaded_map,
                        )
                    else:
                        stage1_msgs = preview_msgs

                    arch_p, wm_p = await self._persist_lossless_memory(
                        messages,
                        cut=cut,
                        compaction_seq=next_seq,
                        mode="stage1_transparent",
                        ledger_block=ledger_block,
                        eff_deadline=eff_deadline,
                    )
                    mem_idx = await self._collect_workspace_memory_index(
                        archive_path=arch_p,
                        working_memory_path=wm_p,
                        offloaded_tool_count=len(offloaded_map),
                        eff_deadline=eff_deadline,
                    )
                    self.compaction_count = next_seq
                    if self.doom_detector is not None:
                        self.last_warning = self.doom_detector.record_compaction()
                    self.last_compacted = True
                    self.last_compaction_mode = "stage1_transparent"
                    self.last_collapsed_tools = collapsed_cnt
                    self.last_archive_path = arch_p
                    self.last_working_memory_path = wm_p

                    cleaned, clean_cut = _strip_prior_transparent_index(
                        stage1_msgs, upper=cut
                    )
                    if mem_idx or self.last_warning:
                        idx_parts = [TRANSPARENT_INDEX_HEADER]
                        if mem_idx:
                            idx_parts.append(mem_idx)
                        if self.last_warning:
                            idx_parts.append(self.last_warning)
                        idx_msg: dict[str, Any] = {
                            "role": "user",
                            "content": "\n\n".join(idx_parts),
                        }
                        rebuilt_s1 = merge_adjacent_users(
                            [*cleaned[:clean_cut], idx_msg, *cleaned[clean_cut:]]
                        )
                    else:
                        rebuilt_s1 = merge_adjacent_users(cleaned)
                    self.last_after_tokens = estimate_tokens(rebuilt_s1, tools)
                    return rebuilt_s1

        # Tight / negative deadline guard (prevents `finish()` negative timeout crash!)
        if eff_deadline is not None and eff_deadline < MIN_LLM_COMPACT_SEC:
            if not force:
                return copy.deepcopy(messages)
            arch_p, wm_p = await self._persist_lossless_memory(
                messages,
                cut=cut,
                compaction_seq=next_seq,
                mode="deterministic_tight_deadline",
                ledger_block=ledger_block,
                eff_deadline=eff_deadline,
            )
            mem_idx = await self._collect_workspace_memory_index(
                archive_path=arch_p,
                working_memory_path=wm_p,
                eff_deadline=eff_deadline,
            )
            self.compaction_count = next_seq
            if self.doom_detector is not None:
                self.last_warning = self.doom_detector.record_compaction()
            self.last_compacted = True
            self.last_compaction_mode = "deterministic_tight_deadline"
            self.last_archive_path = arch_p
            self.last_working_memory_path = wm_p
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
                memory_index_block=mem_idx,
            )
            self.last_after_tokens = estimate_tokens(rebuilt, tools)
            return rebuilt

        # ------------------------------------------------------------------
        # Stage 2 (F-23): Prefix-Replay LLM summarization on UNMODIFIED
        # `messages[:cut]` so existing KV prefix cache hits stay intact!
        # ------------------------------------------------------------------
        summary_request = merge_adjacent_users(
            [
                *[copy.deepcopy(m) for m in messages[:cut]],
                {
                    "role": "user",
                    "content": f"{COMPACTION_SUMMARY_PROMPT}\n\n{ledger_block}",
                },
            ]
        )

        def _extract_summary(reply_obj: Any) -> str:
            vis_attr = getattr(reply_obj, "visible_text", None)
            txt = (
                vis_attr.strip()
                if isinstance(vis_attr, str)
                else strip_think_tags(str(getattr(reply_obj, "text", "") or "")).strip()
            )
            if getattr(reply_obj, "finish_reason", None) == "length" and txt:
                txt += "\n[summary truncated at output token limit]"
            return txt

        use_prefix_replay = bool(tools)
        chosen_mode = "stage2_prefix_replay" if use_prefix_replay else "stage2_legacy"
        summary_text = ""
        try:
            if use_prefix_replay:
                need_legacy_fallback = False
                try:
                    reply = await self.model_client.complete(
                        summary_request,
                        tools=tools,
                        tool_choice="none",
                        enable_cache=True,
                        deadline_sec=eff_deadline,
                    )
                    summary_text = _extract_summary(reply)
                    if not summary_text:
                        need_legacy_fallback = True
                except ContextOverflowError:
                    raise
                except openai.BadRequestError as bre:
                    if self.session is not None and hasattr(self.session, "log"):
                        await self.session.log(
                            "context_compactor: Prefix-Replay summary rejected with HTTP 400; "
                            f"retrying legacy tools=None ({str(bre)[:140]})"
                        )
                    need_legacy_fallback = True

                if need_legacy_fallback:
                    fb_deadline = self._compute_safe_deadline(
                        deadline_sec=deadline_sec, reserve_sec=reserve_sec
                    )
                    if fb_deadline is None or fb_deadline >= MIN_LLM_COMPACT_SEC:
                        chosen_mode = "stage2_legacy_fallback"
                        reply = await self.model_client.complete(
                            summary_request,
                            tools=None,
                            tool_choice=None,
                            enable_cache=False,
                            deadline_sec=fb_deadline,
                        )
                        summary_text = _extract_summary(reply)
            else:
                reply = await self.model_client.complete(
                    summary_request,
                    tools=None,
                    tool_choice=None,
                    enable_cache=False,
                    deadline_sec=eff_deadline,
                )
                summary_text = _extract_summary(reply)
        except (
            OutOfTimeError,
            ContextOverflowError,
            asyncio.TimeoutError,
            openai.OpenAIError,
        ) as exc:
            if self.session is not None and hasattr(self.session, "log"):
                await self.session.log(
                    f"context_compactor: LLM summary fallback ({type(exc).__name__}: {str(exc)[:180]})"
                )
            if not force:
                return copy.deepcopy(messages)
            chosen_mode = "deterministic_fallback"
            summary_text = (
                "Earlier turns compacted via deterministic fallback after summary "
                "call error/timeout."
            )

        if not summary_text:
            if not force:
                return copy.deepcopy(messages)
            chosen_mode = "deterministic_fallback"
            summary_text = "Earlier turns compacted via deterministic state ledger."

        post_deadline = self._compute_safe_deadline(
            deadline_sec=deadline_sec, reserve_sec=reserve_sec
        )
        arch_p, wm_p = await self._persist_lossless_memory(
            messages,
            cut=cut,
            compaction_seq=next_seq,
            mode=chosen_mode,
            ledger_block=ledger_block,
            eff_deadline=post_deadline,
        )
        mem_idx = await self._collect_workspace_memory_index(
            archive_path=arch_p,
            working_memory_path=wm_p,
            eff_deadline=post_deadline,
        )

        self.compaction_count = next_seq
        if self.doom_detector is not None:
            self.last_warning = self.doom_detector.record_compaction()
        self.last_compacted = True
        self.last_compaction_mode = chosen_mode
        self.last_archive_path = arch_p
        self.last_working_memory_path = wm_p

        compacted = self._assemble_compacted(
            messages,
            cut,
            summary_body=summary_text,
            ledger_block=ledger_block,
            warning=self.last_warning,
            memory_index_block=mem_idx,
        )
        if force and estimate_tokens(compacted, tools) > threshold:
            compacted = shrink_unread_tool_outputs(compacted)
        self.last_after_tokens = estimate_tokens(compacted, tools)
        return compacted
