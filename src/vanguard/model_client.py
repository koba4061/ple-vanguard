# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Multi-provider streaming ModelClient, strict ModelProfile, and cache control.

Key guarantees:
- Zero HTTP 400 parameter leaks on `claude-opus-5-5` (`drop_params: false`),
  `gemini-4-argon` (`MAX` -> `high`, no `thinkingBudget`), `gpt-6` (Responses
  API), `glm`, `gpt-oss`, `gemma`, and `llama`.
- Pure, non-mutating 3-point `apply_cache_control` that never places
  `cache_control` at message root or on `None`/`""`.
- Deep-merged `extra_content` (`thought_signature`) and orphan-proof
  `thinking_blocks` signature-delta accumulation.
- Canonicalized malformed tool-call JSON (`"{}"` stored in history + actionable
  `parse_error` surfaced to tool runner) and `uuid4` call IDs.
- Explicit `async with` stream close on timeout/cancel and adaptive 400/429/5xx
  recovery.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import copy
from dataclasses import dataclass, field
import json
import os
import re
import time
from typing import Any
import uuid

import openai

from . import protocol_bridge as _protocol_bridge
from .protocol_bridge import nonneg_token_int

MIN_OUTPUT_TOKENS = 1024
CONTEXT_MARGIN_TOKENS = 1024


def estimate_call_cost_usd(
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
) -> float:
    """Estimates Google AI Studio / Vertex AI / PLE USD spend for one LLM call."""
    in_tok = nonneg_token_int(input_tokens)
    out_tok = nonneg_token_int(output_tokens)
    cached = min(in_tok, nonneg_token_int(cache_read_tokens))
    uncached = max(0, in_tok - cached)
    ident = (model or "").lower()

    if "claude" in ident:
        in_rate, cache_rate, out_rate = 4.00, 0.20, 20.00
    elif "gemma" in ident:
        in_rate, cache_rate, out_rate = 0.15, 0.015, 0.60
    elif "flash-lite" in ident or "lite" in ident:
        in_rate, cache_rate, out_rate = 0.10, 0.01, 0.40
    elif "gemini-3.8-flash" in ident or "flash" in ident:
        # Official Stage 2 fixed Pareto pricing (#761530): $1.50 / $0.15 / $7.50 per 1M
        in_rate, cache_rate, out_rate = 1.50, 0.15, 7.50
    elif "3.1-pro" in ident or "gemini-3.1" in ident:
        if in_tok > 200_000:
            in_rate, cache_rate, out_rate = 4.00, 0.40, 18.00
        else:
            in_rate, cache_rate, out_rate = 2.00, 0.20, 12.00
    elif "neon" in ident:
        in_rate, cache_rate, out_rate = 3.00, 0.15, 15.00
    elif "hydrogen" in ident or "helium" in ident:
        in_rate, cache_rate, out_rate = 1.50, 0.075, 7.50
    elif "carbon" in ident or "argon" in ident or "gemini" in ident:
        # Gemini 4 Carbon / Argon: >200k context doubles input & output pricing.
        # Production submission.yaml sets ARGON_PRICING_TIER="standard" (#761530: $4.00/$0.20/$20.00).
        tier_mult = 2.0 if in_tok > 200_000 else 1.0
        is_standard = (
            os.environ.get("ARGON_PRICING_TIER", "").strip().lower() == "standard"
        )
        if is_standard:
            in_rate = 4.00 * tier_mult
            cache_rate = 0.20 * tier_mult
            out_rate = 20.00 * tier_mult
        else:
            in_rate = 2.00 * tier_mult
            cache_rate = 0.10 * tier_mult
            out_rate = 10.00 * tier_mult
    elif "glm" in ident:
        in_rate, cache_rate, out_rate = 1.40, 0.14, 4.40
    elif "gpt-oss" in ident:
        # #761530: Cached Input = N/A (same rate as uncached input)
        in_rate, cache_rate, out_rate = 0.09, 0.09, 0.36
    elif "llama" in ident:
        # #761530: Cached Input = N/A (same rate as uncached input)
        in_rate, cache_rate, out_rate = 0.35, 0.35, 1.15
    else:
        in_rate, cache_rate, out_rate = 2.00, 0.20, 10.00

    return (
        uncached * in_rate + cached * cache_rate + out_tok * out_rate
    ) / 1_000_000.0


# Synchronize Session.usage() cost tracking in protocol_bridge with updated v1.2 rates.
_protocol_bridge.estimate_call_cost_usd = estimate_call_cost_usd

RESPONSES_ONLY_RE = re.compile(
    r"/v1/responses|not supported.{0,80} in /v1/chat/completions", re.I
)
CONTEXT_FULL_RE = re.compile(
    r"context.?(length|window|size|limit)|maximum context|too many tokens"
    r"|prompt is too long|maximum prompt length"
    r"|(input|prompt|request|messages?)\b[^.]{0,40}(too long|exceed)"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
WINDOW_RE = re.compile(
    r"maximum context length (?:is |of )?(\d+)"
    r"|context (?:window|length|size)(?: limit)?(?: is| of)? (\d+)"
    r"|tokens? > (\d+) maximum|maximum number of tokens allowed \((\d+)\)"
    r"|maximum prompt length is (\d+)",
    re.I,
)
PROMPT_RE = re.compile(
    r"(\d+) input tokens|(\d+) in the messages|prompt is too long: (\d+)"
    r"|input token count \((\d+)\)|request contains (\d+) tokens",
    re.I,
)
UNSUPPORTED_RE = re.compile(
    r"unsupported|unrecogni[sz]ed|unknown|not supported|does not support"
    r"|not (allowed|permitted)|extra (inputs|fields)|unexpected",
    re.I,
)

CALL_FIELDS = frozenset({"index", "id", "type", "function"})
FUNCTION_FIELDS = frozenset({"name", "arguments"})
DELTA_FIELDS = frozenset(
    {
        "role",
        "content",
        "tool_calls",
        "function_call",
        "refusal",
        "audio",
        "annotations",
        "reasoning_content",
        "reasoning",
    }
)
BAD_STREAM_ERROR_CODES = frozenset(
    {
        "invalid_request_error",
        "context_length_exceeded",
        "invalid_value",
        "invalid_prompt",
    }
)
SERVER_HOSTED_TOOL_TYPES = (
    "web_search",
    "web_fetch",
    "code_execution",
    "code_interpreter",
    "file_search",
    "computer_use",
    "google_search",
    "url_context",
    "enterprise_web_search",
    "mcp",
)


class OutOfTimeError(asyncio.TimeoutError):
    """Raised when remaining time is insufficient to complete or retry a call."""


class StreamCutError(openai.OpenAIError):
    """Raised when an SSE stream terminates without reporting a finish_reason."""


class StreamBadRequestError(openai.OpenAIError):
    """Raised when an SSE stream emits an in-band invalid-request / overflow error."""


class ContextOverflowError(openai.OpenAIError):
    """Raised when the prompt exceeds the endpoint's context window."""

    def __init__(
        self,
        message: str,
        *,
        context_window: int | None = None,
        prompt_tokens: int | None = None,
    ) -> None:
        super().__init__(message)
        self.context_window = context_window
        self.prompt_tokens = prompt_tokens


def strip_think_tags(text: str) -> str:
    """Strips inline `<think>...</think>`, `<thought>...</thought>`, and Gemma 4 `<|channel>thought...<channel|>` blocks."""
    cleaned = re.sub(
        r"<\|channel\|?>thought\b.*?(?:<\|?/channel\|?>|<channel\|>|$)",
        "",
        text or "",
        flags=re.S,
    )
    return re.sub(
        r"<(?:think|thought)>.*?(?:</(?:think|thought)>|$)", "", cleaned, flags=re.S
    ).strip()


@dataclass(frozen=True)
class ModelProfile:
    """Provider-specific capabilities and strict parameter hygiene rules."""

    family: str
    default_effort: str | None = "high"
    default_max_output_tokens: int = 32768
    allow_xhigh: bool = False
    strict_drop_params: bool = False
    supports_cache_control: bool = False
    supports_vision: bool = True
    use_responses_api: bool = False
    forbidden_params: frozenset[str] = field(default_factory=frozenset)

    def normalize_effort(self, effort: str | None) -> str | None:
        """Normalizes requested `reasoning_effort` safely for this model family."""
        if self.default_effort is None:
            return None
        if effort is None:
            return self.default_effort
        cleaned = str(effort).strip().lower()
        if not cleaned or cleaned in ("none", "off", "disabled"):
            return None
        if self.family == "gemini":
            if self.allow_xhigh:
                return "xhigh" if cleaned == "max" else cleaned
            if cleaned in ("max", "xhigh"):
                return "high"
        if self.family == "gpt-oss" and cleaned in ("max", "xhigh"):
            return "high"
        return cleaned

    def normalize_tool_choice(
        self, tool_choice: Any, *, has_tools: bool = True
    ) -> Any:
        """Coerces unsupported forced `tool_choice` values safely."""
        if not has_tools:
            return None
        if self.strict_drop_params or self.family == "claude":
            if tool_choice not in (None, "auto", "none"):
                return "auto"
        return tool_choice

    def sanitize_params(self, params: dict[str, Any]) -> dict[str, Any]:
        """Strips forbidden request parameters and normalizes effort & tool_choice."""
        out = dict(params)
        for bad in ("web_search_options", "mcp_servers", *self.forbidden_params):
            out.pop(bad, None)

        if self.strict_drop_params or self.family == "claude":
            for k in (
                "temperature",
                "top_p",
                "top_k",
                "budget_tokens",
                "thinkingBudget",
                "thinking_budget",
            ):
                out.pop(k, None)
            thinking = out.get("thinking")
            if thinking == "disabled" or (
                isinstance(thinking, dict)
                and (
                    thinking.get("type") == "disabled"
                    or "budget_tokens" in thinking
                )
            ):
                out.pop("thinking", None)

        if self.family == "gemini":
            for k in ("thinkingBudget", "thinking_budget", "budget_tokens"):
                out.pop(k, None)
            if isinstance(out.get("thinking"), dict):
                tc = dict(out["thinking"])
                tc.pop("thinkingBudget", None)
                tc.pop("thinking_budget", None)
                tc.pop("budget_tokens", None)
                out["thinking"] = tc

        if "reasoning_effort" in out:
            norm = self.normalize_effort(out.get("reasoning_effort"))
            if norm is None:
                out.pop("reasoning_effort", None)
            else:
                out["reasoning_effort"] = norm

        has_tools = bool(out.get("tools"))
        if not has_tools:
            out.pop("tools", None)
            out.pop("tool_choice", None)
        elif "tool_choice" in out:
            norm_tc = self.normalize_tool_choice(
                out["tool_choice"], has_tools=True
            )
            if norm_tc is None:
                out.pop("tool_choice", None)
            else:
                out["tool_choice"] = norm_tc

        return out


def detect_profile(model_name: str, model_api: str = "") -> ModelProfile:
    """Detects `ModelProfile` from `model_name` and optional `model_api`."""
    ident = f"{model_api or ''} {model_name or ''}".lower()
    if "claude" in ident:
        return ModelProfile(
            family="claude",
            default_effort="max",
            default_max_output_tokens=32768,
            strict_drop_params=True,
            supports_cache_control=True,
            supports_vision=True,
            use_responses_api=False,
            forbidden_params=frozenset(
                {
                    "temperature",
                    "top_p",
                    "top_k",
                    "budget_tokens",
                    "thinkingBudget",
                    "thinking_budget",
                }
            ),
        )
    if "gemma" in ident:
        return ModelProfile(
            family="gemma",
            default_effort=None,
            default_max_output_tokens=8192,
            strict_drop_params=False,
            supports_cache_control=False,
            supports_vision=True,
            use_responses_api=False,
        )
    if any(tok in ident for tok in ("gemini", "neon", "carbon", "argon", "hydrogen", "helium")):
        is_xhigh = any(tok in ident for tok in ("neon", "hydrogen", "helium"))
        is_65k_out = any(tok in ident for tok in ("neon", "hydrogen", "helium", "flash"))
        return ModelProfile(
            family="gemini",
            default_effort="xhigh" if is_xhigh else "high",
            default_max_output_tokens=65536 if is_65k_out else 32768,
            allow_xhigh=is_xhigh,
            strict_drop_params=False,
            supports_cache_control=False,
            supports_vision=True,
            use_responses_api=False,
            forbidden_params=frozenset(
                {"thinkingBudget", "thinking_budget", "budget_tokens"}
            ),
        )
    if "gpt-6" in ident:
        return ModelProfile(
            family="gpt-6",
            default_effort="max",
            strict_drop_params=False,
            supports_cache_control=False,
            supports_vision=True,
            use_responses_api=True,
        )
    if "glm" in ident:
        return ModelProfile(
            family="glm",
            default_effort="max",
            strict_drop_params=False,
            supports_cache_control=False,
            supports_vision=False,
            use_responses_api=False,
        )
    if "gpt-oss" in ident:
        return ModelProfile(
            family="gpt-oss",
            default_effort="high",
            strict_drop_params=False,
            supports_cache_control=False,
            supports_vision=False,
            use_responses_api=False,
        )
    if "llama" in ident:
        return ModelProfile(
            family="llama",
            default_effort=None,
            strict_drop_params=False,
            supports_cache_control=False,
            supports_vision=True,
            use_responses_api=False,
        )
    if "deepseek" in ident:
        return ModelProfile(
            family="deepseek",
            default_effort="max",
            strict_drop_params=False,
            supports_cache_control=False,
            supports_vision=False,
            use_responses_api=False,
        )
    return ModelProfile(
        family="generic",
        default_effort="high",
        strict_drop_params=False,
        supports_cache_control=False,
        supports_vision=True,
        use_responses_api=False,
    )


def _is_nonempty_content_block(block: Any) -> bool:
    """Returns True if `block` is a valid non-empty content dict suitable for cache_control."""
    if not isinstance(block, dict) or not block:
        return False
    btype = block.get("type")
    if btype == "text":
        text = block.get("text")
        return isinstance(text, str) and len(text) > 0
    if btype == "image_url":
        img = block.get("image_url")
        return isinstance(img, dict) and bool(img.get("url"))
    if btype == "image":
        return bool(block.get("data") or block.get("source"))
    return True


def _clone_message_clean(msg: dict[str, Any]) -> dict[str, Any]:
    """Deep-copies a message dict while stripping any root or nested `cache_control`."""
    copied = copy.deepcopy(msg)
    copied.pop("cache_control", None)
    content = copied.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                item.pop("cache_control", None)
    return copied


def apply_cache_control(
    messages: list[dict[str, Any]], *, enabled: bool = True
) -> list[dict[str, Any]]:
    """Pure function marking up to 3 ephemeral cache breakpoints safely.

    Breakpoints: `0`, `len(messages) - 3` (when `len >= 4`), and `len(messages) - 1`.
    Never mutates `messages`, never writes `cache_control` at the message root,
    and never attaches `cache_control` to `None` or `""`.
    """
    out = [_clone_message_clean(m) for m in messages]
    if not enabled or not out:
        return out

    breakpoints: set[int] = {0, len(out) - 1}
    if len(out) >= 4:
        breakpoints.add(len(out) - 3)

    for idx in sorted(breakpoints):
        msg = out[idx]
        content = msg.get("content")
        if isinstance(content, str):
            if len(content) > 0:
                msg["content"] = [
                    {
                        "type": "text",
                        "text": content,
                        "cache_control": {"type": "ephemeral"},
                    }
                ]
        elif isinstance(content, list) and len(content) > 0:
            new_blocks = [
                dict(b) if isinstance(b, dict) else copy.deepcopy(b)
                for b in content
            ]
            last = new_blocks[-1]
            if _is_nonempty_content_block(last):
                new_blocks[-1] = {
                    **last,
                    "cache_control": {"type": "ephemeral"},
                }
                msg["content"] = new_blocks
    return out


def sanitize_tool_schemas(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sanitizes function tool schemas (renaming `web_search` and normalizing parameters)."""
    sanitized: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    for raw_tool in tools or []:
        if not isinstance(raw_tool, dict):
            continue
        kind = raw_tool.get("type")
        if (
            isinstance(kind, str)
            and kind != "function"
            and kind.startswith(SERVER_HOSTED_TOOL_TYPES)
        ):
            continue

        fn = (
            raw_tool.get("function")
            if isinstance(raw_tool.get("function"), dict)
            else raw_tool
        )
        raw_name = str(fn.get("name") or "").strip()
        if not raw_name:
            continue

        if raw_name.lower() == "web_search":
            clean_name = "mcp_web_search"
        else:
            clean_name = re.sub(r"[^A-Za-z0-9_-]", "_", raw_name)[:64]

        base = clean_name
        suffix = 2
        while clean_name in seen_names:
            tag = f"_{suffix}"
            clean_name = f"{base[: 64 - len(tag)]}{tag}"
            suffix += 1
        seen_names.add(clean_name)

        raw_params = fn.get("parameters") or fn.get("inputSchema")
        if isinstance(raw_params, dict):
            params = {
                k: copy.deepcopy(v)
                for k, v in raw_params.items()
                if k != "$schema"
            }
        else:
            params = {}
        params["type"] = "object"
        if not isinstance(params.get("properties"), dict):
            params["properties"] = {}
        if "required" in params and not isinstance(params["required"], list):
            params.pop("required", None)

        sanitized.append(
            {
                "type": "function",
                "function": {
                    "name": clean_name,
                    "description": str(fn.get("description") or clean_name)[:2048],
                    "parameters": params,
                },
            }
        )
    return sanitized


def signed(block: Any) -> bool:
    """Returns True if `block` is a valid signed thinking block or redacted block."""
    if not isinstance(block, dict):
        return False
    if block.get("data"):
        return True
    return (
        block.get("type") == "thinking"
        and isinstance(block.get("thinking"), str)
        and bool(block.get("signature"))
    )


def merge_thinking_blocks(
    blocks: list[dict[str, Any]], new_deltas: list[Any]
) -> list[dict[str, Any]]:
    """Accumulates streamed Claude `thinking_blocks` without orphaning signature deltas."""
    out = [dict(b) for b in blocks if isinstance(b, dict)]
    for delta in new_deltas:
        if not isinstance(delta, dict):
            continue
        if delta.get("data") or delta.get("type") == "redacted_thinking":
            entry = dict(delta)
            entry.setdefault("type", "redacted_thinking")
            out.append(entry)
            continue

        dtype = delta.get("type")
        has_sig = bool(delta.get("signature"))
        has_text = "thinking" in delta and delta.get("thinking") is not None
        last = out[-1] if out else None

        # Signature-only delta (`{"signature": "..."}` or `{"type": "signature_delta", "signature": "..."}`)
        if has_sig and not has_text and dtype in (None, "signature_delta", "thinking"):
            if (
                last is not None
                and last.get("type") == "thinking"
                and not last.get("data")
            ):
                last["signature"] = (last.get("signature") or "") + str(
                    delta["signature"]
                )
            continue

        # Active open thinking block: merge thinking text and optional closing signature
        if (
            last is not None
            and last.get("type") == "thinking"
            and not last.get("signature")
            and not last.get("data")
            and dtype in (None, "thinking", "thinking_delta")
        ):
            last["thinking"] = (last.get("thinking") or "") + str(
                delta.get("thinking") or ""
            )
            if has_sig:
                last["signature"] = str(delta["signature"])
            continue

        # Start a new thinking block
        entry = dict(delta)
        if entry.get("type") in (None, "thinking_delta") and (
            has_text or has_sig
        ):
            entry["type"] = "thinking"
        if entry.get("type") == "thinking":
            entry.setdefault("thinking", "")
        out.append(entry)
    return out


def deep_merge_extra(old: Any, new: Any, key: str = "") -> Any:
    """Deep-merges provider extra fields across stream chunks, preserving signatures."""
    if key == "thinking_blocks" and isinstance(new, list):
        return merge_thinking_blocks(old if isinstance(old, list) else [], new)
    if isinstance(old, dict) and isinstance(new, dict):
        merged_dict = dict(old)
        for k, v in new.items():
            if k in merged_dict:
                merged_dict[k] = deep_merge_extra(merged_dict[k], v, k)
            elif v is not None:
                merged_dict[k] = copy.deepcopy(v)
        return merged_dict
    if isinstance(old, list) and isinstance(new, list):
        return list(old) + copy.deepcopy(new)
    if new is None or (new == "" and isinstance(old, str) and old != ""):
        return old
    return copy.deepcopy(new)


def extract_extra_fields(part: Any, known: frozenset[str]) -> dict[str, Any]:
    """Extracts undeclared provider fields from an OpenAI SDK model or dict."""
    if isinstance(part, dict):
        raw = part
    else:
        raw = getattr(part, "model_extra", None) or {}
    return {k: v for k, v in raw.items() if k not in known and v is not None}


def filter_signed_thinking(message: dict[str, Any]) -> dict[str, Any]:
    """Filters `thinking_blocks` on an assistant message via `signed()`."""
    out = dict(message)
    if isinstance(out.get("thinking_blocks"), list):
        kept = [b for b in out["thinking_blocks"] if signed(b)]
        if kept:
            out["thinking_blocks"] = kept
        else:
            out.pop("thinking_blocks", None)
    psf = out.get("provider_specific_fields")
    if isinstance(psf, dict) and isinstance(psf.get("thinking_blocks"), list):
        kept_psf = [b for b in psf["thinking_blocks"] if signed(b)]
        new_psf = dict(psf)
        if kept_psf:
            new_psf["thinking_blocks"] = kept_psf
        else:
            new_psf.pop("thinking_blocks", None)
        out["provider_specific_fields"] = new_psf
    return out


_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_GEMMA_QUOTE_TOK_RE = re.compile(r'<\|"\|>(.*?)<\|"\|>', flags=re.S)
_UNQUOTED_KEY_RE = re.compile(r"([{,])\s*([A-Za-z_]\w*)\s*:")
_LEAKED_CALL_RE = re.compile(
    r"(?:(?:<\|tool_call\|?>|(?<=<channel\|>))\s*call:(?P<g_name>[A-Za-z0-9_.\-:]+)\s*(?P<g_args>\{(?:(?!<\|tool_call\|?>).)*?\})\s*(?:<\|/tool_call\|>|<tool_call\|>)?)"
    r"|(?:<(?:tool_call|function_call)>\s*(?:call:(?P<xc_name>[A-Za-z0-9_.\-:]+)\s*(?P<xc_args>\{(?:(?!</(?:tool_call|function_call)>).)*?\})|(?P<x_body>\{(?:(?!</(?:tool_call|function_call)>).)*?\}))\s*</(?:tool_call|function_call)>)"
    r"|(?:```(?:tool_call|function_call|json)\s*(?P<f_body>\{\s*[\"']?(?:name|tool)[\"']?\s*:(?:(?!```).)*?\})\s*```)",
    flags=re.S,
)


def _reject_json_constants(val: str) -> Any:
    raise ValueError(f"{val} is not valid JSON")


def coerce_tool_args(raw: Any) -> dict[str, Any] | None:
    """Repairs double-encoded JSON, trailing commas, Gemma `<|\"|>` quotes, and Python literal dicts."""
    if isinstance(raw, dict):
        try:
            json.dumps(raw, ensure_ascii=False, allow_nan=False)
            return dict(raw)
        except (TypeError, ValueError):
            return None
    if not isinstance(raw, str):
        return None
    text = _GEMMA_QUOTE_TOK_RE.sub(
        lambda m: json.dumps(m.group(1), ensure_ascii=False), raw.strip()
    )
    if not text:
        return None

    for candidate in (text, _TRAILING_COMMA_RE.sub(r"\1", text)):
        try:
            parsed = json.loads(candidate, parse_constant=_reject_json_constants)
            for _ in range(2):
                if isinstance(parsed, str):
                    inner = parsed.strip()
                    try:
                        parsed = json.loads(
                            inner, parse_constant=_reject_json_constants
                        )
                    except ValueError:
                        parsed = json.loads(
                            _TRAILING_COMMA_RE.sub(r"\1", inner),
                            parse_constant=_reject_json_constants,
                        )
                else:
                    break
            if isinstance(parsed, dict):
                json.dumps(parsed, ensure_ascii=False, allow_nan=False)
                return parsed
        except (TypeError, ValueError):
            pass

    trimmed_comma = _TRAILING_COMMA_RE.sub(r"\1", text)
    gemma_quoted = _UNQUOTED_KEY_RE.sub(r'\1 "\2":', text)
    gemma_quoted_trimmed = _TRAILING_COMMA_RE.sub(r"\1", gemma_quoted)
    for candidate in (text, trimmed_comma, gemma_quoted, gemma_quoted_trimmed):
        try:
            val = ast.literal_eval(candidate)
            if isinstance(val, str):
                val = coerce_tool_args(val)
            if isinstance(val, dict):
                json.dumps(val, ensure_ascii=False, allow_nan=False)
                return val
        except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
            continue
    return None


def _resolve_leaked_tool_name(
    raw_name: str, valid_tools: set[str] | None
) -> str | None:
    clean = (raw_name or "").split("<|")[0].strip()
    if not clean:
        return None
    if valid_tools is None:
        return clean
    if clean in valid_tools:
        return clean
    for sep in (".", "/", ":"):
        if sep in clean:
            alt = re.sub(r"[^A-Za-z0-9_-]", "_", clean.replace(sep, "__", 1))[:64]
            if alt in valid_tools:
                return alt
    norm = re.sub(r"[^A-Za-z0-9_-]", "_", clean)[:64]
    if norm in valid_tools:
        return norm
    return None


def extract_leaked_tool_calls(
    text: str, valid_tools: set[str] | None = None
) -> tuple[list[dict[str, Any]], str]:
    """Extracts leaked Gemma/XML/fenced tool calls matching `valid_tools` and strips matched spans."""
    if not text:
        return [], ""
    extracted: list[dict[str, Any]] = []
    spans_to_strip: list[tuple[int, int]] = []

    for m in _LEAKED_CALL_RE.finditer(text):
        g_name = m.group("g_name") or m.group("xc_name")
        if g_name:
            cand_name = g_name
            raw_args: Any = m.group("g_args") or m.group("xc_args") or "{}"
        else:
            blob = coerce_tool_args(m.group("x_body") or m.group("f_body"))
            if not isinstance(blob, dict):
                continue
            cand_name = str(blob.get("name") or blob.get("tool") or "")
            if "arguments" in blob:
                raw_args = blob["arguments"]
            elif "parameters" in blob:
                raw_args = blob["parameters"]
            else:
                raw_args = {
                    k: v for k, v in blob.items() if k not in ("name", "tool")
                }

        resolved_name = _resolve_leaked_tool_name(cand_name, valid_tools)
        if not resolved_name:
            continue
        coerced_args = (
            {}
            if (isinstance(raw_args, str) and not raw_args.strip())
            else coerce_tool_args(raw_args)
        )
        if coerced_args is None:
            continue
        canonical = (
            json.dumps(coerced_args, ensure_ascii=False)
            .encode("utf-8", "replace")
            .decode("utf-8")
        )
        extracted.append(
            {
                "id": f"call_{uuid.uuid4().hex[:12]}",
                "name": resolved_name,
                "raw_arguments": canonical,
                "arguments": canonical,
                "parsed_arguments": coerced_args,
                "parse_error": None,
                "extra": {},
                "function_extra": {},
            }
        )
        spans_to_strip.append((m.start(), m.end()))

    if not spans_to_strip:
        return [], text

    parts: list[str] = []
    cursor = 0
    for s_idx, e_idx in spans_to_strip:
        parts.append(text[cursor:s_idx])
        cursor = e_idx
    parts.append(text[cursor:])
    cleaned_text = "".join(parts).strip()
    return extracted, cleaned_text


def normalize_assistant_turn(
    msg: dict[str, Any], valid_tools: set[str] | None = None
) -> dict[str, Any]:
    """Canonicalizes assistant `tool_calls` and rescues leaked tool tags prior to history append."""
    out = copy.deepcopy(msg)
    calls = list(out.get("tool_calls") or [])
    raw_content = out.get("content")
    content_str = raw_content if isinstance(raw_content, str) else ""

    if not calls and content_str:
        vis_body = strip_think_tags(content_str)
        rescued, stripped_vis = extract_leaked_tool_calls(vis_body, valid_tools)
        if rescued:
            calls = [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {
                        "name": c["name"],
                        "arguments": c["arguments"],
                    },
                }
                for c in rescued
            ]
            out["content"] = stripped_vis if stripped_vis else None

    for tc in calls:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function")
        if isinstance(fn, dict):
            raw_a = fn.get("arguments", "{}")
            repaired = (
                {}
                if (isinstance(raw_a, str) and not raw_a.strip())
                else coerce_tool_args(raw_a)
            )
            fn["arguments"] = json.dumps(
                repaired if repaired is not None else {}, ensure_ascii=False
            )

    if calls:
        out["tool_calls"] = calls
    return out


def canonicalize_tool_call(call: dict[str, Any]) -> dict[str, Any]:
    """Canonicalizes tool arguments JSON (repairing Python literals/trailing commas), replacing unrecoverable JSON with `'{}'`."""
    raw_args = call.get("raw_arguments")
    if raw_args is None:
        raw_args = call.get("arguments") or ""

    try:
        parsed = json.loads(raw_args or "{}", parse_constant=_reject_json_constants)
        if isinstance(parsed, str):
            coerced_str = coerce_tool_args(parsed)
            if coerced_str is not None:
                parsed = coerced_str
        if not isinstance(parsed, dict):
            raise ValueError("tool arguments must be a JSON object")
        canonical = (
            json.dumps(parsed, ensure_ascii=False, allow_nan=False)
            .encode("utf-8", "replace")
            .decode("utf-8")
        )
        call["arguments"] = canonical
        call["parsed_arguments"] = parsed
        call["parse_error"] = None
        return call
    except ValueError as exc:
        repaired = (
            coerce_tool_args(raw_args)
            if (isinstance(raw_args, str) and raw_args.strip()) or isinstance(raw_args, dict)
            else None
        )
        if isinstance(repaired, dict):
            canonical = (
                json.dumps(repaired, ensure_ascii=False, allow_nan=False)
                .encode("utf-8", "replace")
                .decode("utf-8")
            )
            call["arguments"] = canonical
            call["parsed_arguments"] = repaired
            call["parse_error"] = None
            return call
        call["arguments"] = "{}"
        call["parsed_arguments"] = None
        call["parse_error"] = str(exc)
    return call


@dataclass
class StreamReply:
    """Completed model response with canonicalized tool calls and usage stats."""

    text: str = ""
    visible_text: str = ""
    reasoning: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str | None = None
    thinking_exhausted: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    extra: dict[str, Any] = field(default_factory=dict)
    model: str = ""

    @property
    def finish(self) -> str | None:
        return self.finish_reason

    def to_message(self) -> dict[str, Any]:
        """Builds the sanitized assistant history message dictionary."""
        msg: dict[str, Any] = {
            **copy.deepcopy(self.extra),
            "role": "assistant",
            "content": self.text if self.text else None,
        }
        if self.calls:
            msg["tool_calls"] = [
                {
                    **copy.deepcopy(c.get("extra") or {}),
                    "id": c["id"],
                    "type": "function",
                    "function": {
                        **copy.deepcopy(c.get("function_extra") or {}),
                        "name": c["name"],
                        "arguments": c["arguments"],  # Always valid JSON ("{}" on parse_error)
                    },
                }
                for c in self.calls
            ]
        if self.reasoning:
            msg["reasoning_content"] = self.reasoning
        return filter_signed_thinking(msg)

    def message(self) -> dict[str, Any]:
        """Alias for `to_message()`."""
        return self.to_message()


class _StreamAccumulator:
    """Internal per-attempt accumulator for streamed tool calls and deltas."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.text = ""
        self.reasoning = ""
        self.finish_reason: str | None = None
        self.extra: dict[str, Any] = {}
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0
        self._calls: dict[int, dict[str, Any]] = {}
        self._by_index: dict[int, int] = {}
        self._by_id: dict[str, int] = {}
        self._last_key: int | None = None

    def add_usage(self, usage: Any) -> None:
        if usage is None:
            return
        get = usage.get if isinstance(usage, dict) else lambda k, d=None: getattr(usage, k, d)
        prompt_tok = get("prompt_tokens") or get("input_tokens") or 0
        comp_tok = get("completion_tokens") or get("output_tokens") or 0
        comp_details = get("completion_tokens_details") or get("output_tokens_details")
        if not comp_tok and comp_details is not None:
            cdget = (
                comp_details.get
                if isinstance(comp_details, dict)
                else lambda k, d=None: getattr(comp_details, k, d)
            )
            comp_tok = cdget("reasoning_tokens") or 0
        details = get("prompt_tokens_details") or get("input_tokens_details")
        cached = 0
        if details is not None:
            dget = (
                details.get
                if isinstance(details, dict)
                else lambda k, d=None: getattr(details, k, d)
            )
            cached = dget("cached_tokens") or 0
        if not cached:
            cached = get("cache_read_input_tokens") or 0
        self.input_tokens = int(prompt_tok or 0)
        self.output_tokens = int(comp_tok or 0)
        self.cache_read_tokens = int(cached or 0)

    def add_call_delta(self, part: Any) -> None:
        get = part.get if isinstance(part, dict) else lambda k, d=None: getattr(part, k, d)
        index = get("index")
        call_id = str(get("id") or "")
        fn = get("function")
        fget = (
            fn.get
            if isinstance(fn, dict)
            else (lambda k, d=None: getattr(fn, k, d) if fn is not None else d)
        )
        name = str(fget("name") or "")
        arg_delta = str(fget("arguments") or "")

        key = self._by_index.get(index) if index is not None else None
        if key is not None:
            existing = self._calls[key]
            if call_id and existing["id"] and call_id != existing["id"]:
                key = None
            elif name and existing["name"] and name != existing["name"]:
                key = None
            elif (
                index is None
                and not call_id
                and name
                and arg_delta
                and self._is_complete_json_obj(existing["raw_arguments"])
            ):
                key = None

        if key is None and call_id:
            key = self._by_id.get(call_id)

        if (
            key is None
            and index is None
            and not call_id
            and self._last_key is not None
        ):
            last_call = self._calls[self._last_key]
            if not (name and last_call["name"] and name != last_call["name"]):
                key = self._last_key

        if key is None:
            key = len(self._calls)
            self._calls[key] = {
                "id": "",
                "name": "",
                "raw_arguments": "",
                "arguments": "{}",
                "parsed_arguments": {},
                "parse_error": None,
                "extra": {},
                "function_extra": {},
            }

        if index is not None:
            self._by_index[index] = key
        if call_id:
            self._by_id[call_id] = key

        target = self._calls[key]
        target["id"] = target["id"] or call_id
        target["name"] = target["name"] or name
        target["raw_arguments"] += arg_delta
        target["extra"] = deep_merge_extra(
            target["extra"], extract_extra_fields(part, CALL_FIELDS)
        )
        if fn is not None:
            target["function_extra"] = deep_merge_extra(
                target["function_extra"],
                extract_extra_fields(fn, FUNCTION_FIELDS),
            )
        self._last_key = key

    @staticmethod
    def _is_complete_json_obj(raw: str) -> bool:
        if not raw:
            return False
        try:
            return isinstance(json.loads(raw), dict)
        except ValueError:
            return False

    def build_reply(self, valid_tools: set[str] | None = None) -> StreamReply:
        finalized_calls: list[dict[str, Any]] = []
        for raw_call in self._calls.values():
            call = dict(raw_call)
            call["id"] = call["id"] or f"call_{uuid.uuid4().hex[:12]}"
            call["name"] = call["name"].split("<|")[0].strip()
            canonicalize_tool_call(call)
            finalized_calls.append(call)

        raw_text = self.text
        vis = strip_think_tags(raw_text)
        finish = self.finish_reason
        if not finalized_calls and vis and valid_tools:
            rescued, stripped_vis = extract_leaked_tool_calls(vis, valid_tools)
            if rescued:
                finalized_calls = rescued
                vis = stripped_vis
                raw_text = stripped_vis
                if finish in ("stop", None):
                    finish = "tool_calls"

        thinking_exhausted = bool(
            finish == "length"
            and not vis.strip()
            and not finalized_calls
        )
        return StreamReply(
            text=raw_text,
            visible_text=vis,
            reasoning=self.reasoning,
            calls=finalized_calls,
            finish_reason=finish,
            thinking_exhausted=thinking_exhausted,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cache_read_tokens=self.cache_read_tokens,
            extra=filter_signed_thinking(self.extra),
            model=self.model,
        )


def _classify_stream_error(error: Any) -> openai.OpenAIError:
    def _get(field_name: str) -> Any:
        if isinstance(error, dict):
            return error.get(field_name)
        return getattr(error, field_name, None)

    msg = str(_get("message") or error or "")
    if ({_get("type"), _get("code")} & BAD_STREAM_ERROR_CODES) or CONTEXT_FULL_RE.search(msg):
        return StreamBadRequestError(msg)
    return StreamCutError(f"stream interrupted: {msg}")


@contextlib.asynccontextmanager
async def _managed_async_stream(stream: Any):
    """Ensures `async with stream:` or explicit `.close()`/`.aclose()` on exit/cancel."""
    if hasattr(stream, "__aenter__") and hasattr(stream, "__aexit__"):
        async with stream as entered:
            yield entered
        return
    try:
        yield stream
    finally:
        close_fn = getattr(stream, "close", None) or getattr(stream, "aclose", None)
        if callable(close_fn):
            res = close_fn()
            if asyncio.iscoroutine(res) or isinstance(res, asyncio.Future):
                with contextlib.suppress(Exception):
                    await res


def _messages_to_responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Converts Chat Completions conversation dicts to Responses API `input` items."""
    items: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            content = m.get("content")
            out_val = (
                content
                if isinstance(content, str)
                else json.dumps(content, ensure_ascii=False)
            )
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": m.get("tool_call_id") or "",
                    "output": out_val,
                }
            )
        elif role != "assistant":
            items.append({"role": role, "content": m.get("content") or ""})
        elif isinstance(m.get("output_items"), list):
            stored_calls = iter(m.get("tool_calls") or [])
            for item in m["output_items"]:
                if isinstance(item, dict) and item.get("type") == "function_call":
                    c = next(stored_calls, None)
                    if c:
                        item = {
                            **item,
                            "call_id": c["id"],
                            "name": c["function"]["name"],
                            "arguments": c["function"]["arguments"],
                        }
                items.append(item)
        else:
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
            for c in m.get("tool_calls") or []:
                items.append(
                    {
                        "type": "function_call",
                        "call_id": c["id"],
                        "name": c["function"]["name"],
                        "arguments": c["function"]["arguments"],
                    }
                )
    return items


class ModelClient:
    """Resilient streaming LLM client with provider profiles and 400 adaptation."""

    def __init__(
        self,
        *,
        model_name: str | None = None,
        model_api: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        session: Any | None = None,
        client: Any | None = None,
        max_output_tokens: int | None = None,
        reasoning_effort: str | None = None,
        timeout: float = 1800.0,
        retry_waits: tuple[float, ...] = (2.0, 6.0, 15.0, 35.0, 75.0),
    ) -> None:
        self.model_name: str = (
            model_name
            if model_name is not None
            else os.environ.get("MODEL_NAME", "claude-opus-5-5")
        )
        self.model_api: str = (
            model_api
            if model_api is not None
            else os.environ.get("MODEL_API", "")
        )
        self.profile: ModelProfile = detect_profile(self.model_name, self.model_api)
        self.session = session
        self.timeout = float(timeout)
        self.retry_waits = tuple(retry_waits)

        self.client = client or openai.AsyncOpenAI(
            base_url=base_url or os.environ.get("MODEL_BASE_URL"),
            api_key=api_key or os.environ.get("MODEL_API_KEY") or "placeholder_token",
            timeout=self.timeout,
            max_retries=0,
        )

        if max_output_tokens is not None:
            raw_max = int(max_output_tokens)
        else:
            env_max_raw = os.environ.get("MAX_OUTPUT_TOKENS", "auto").strip().lower()
            if not env_max_raw or env_max_raw == "auto":
                raw_max = int(self.profile.default_max_output_tokens)
            else:
                try:
                    raw_max = int(env_max_raw)
                except ValueError:
                    raw_max = int(self.profile.default_max_output_tokens)
        self.output_ceiling: int = max(MIN_OUTPUT_TOKENS, int(raw_max))
        if self.profile.family == "gemma":
            self.output_ceiling = min(self.output_ceiling, 8192)
        self.last_requested_output: int = self.output_ceiling
        self.context_window: int | None = (
            int(os.environ.get("VLLM_MAX_MODEL_LEN", "65536"))
            if self.profile.family == "gemma"
            else None
        )
        self.last_prompt_tokens: int = 0

        env_effort = (
            reasoning_effort
            if reasoning_effort is not None
            else (os.environ.get("REASONING_EFFORT") or None)
        )
        self.effort: str | None = self.profile.normalize_effort(env_effort)
        self._effort_unsupported: bool = False
        self._xhigh_unsupported: bool = False
        self.token_limit_param: str = "max_completion_tokens"
        self.use_responses_api: bool = self.profile.use_responses_api
        self.include_stream_options: bool = True
        self.allow_images: bool = bool(self.profile.supports_vision)

    @staticmethod
    def hoist_tool_images_to_user(
        messages: list[dict[str, Any]], *, allow_images: bool = True
    ) -> list[dict[str, Any]]:
        """Hoists `image_url` parts out of `role='tool'` into a trailing `role='user'` message.

        Strict OpenAI-compatible endpoints (including Google AI Studio `/v1beta/openai`
        and OpenAI `/v1/chat/completions`) reject `image_url` blocks inside `role='tool'`
        with HTTP 400 (`Invalid content part type: image_url`). Hoisting images right
        after each contiguous `tool` batch preserves `[assistant(tool_calls), tool_1..tool_k]`
        adjacency while keeping multimodal vision 100% spec-compliant.
        """
        out: list[dict[str, Any]] = []
        pending_imgs: list[dict[str, Any]] = []

        def _flush_into_user(next_user_msg: dict[str, Any] | None = None) -> dict[str, Any] | None:
            nonlocal pending_imgs
            if not pending_imgs:
                return next_user_msg
            imgs = list(pending_imgs)
            pending_imgs.clear()
            header = {
                "type": "text",
                "text": f"[Visual preview attachment(s) from preceding tool output ({len(imgs)} image(s))]",
            }
            if next_user_msg is None:
                out.append({"role": "user", "content": [header, *imgs]})
                return None
            existing_c = next_user_msg.get("content")
            if isinstance(existing_c, list):
                merged_c = [header, *imgs, *existing_c]
            elif isinstance(existing_c, str) and existing_c:
                merged_c = [header, *imgs, {"type": "text", "text": existing_c}]
            else:
                merged_c = [header, *imgs]
            return {**next_user_msg, "content": merged_c}

        for msg in messages:
            role = msg.get("role")
            content = msg.get("content")
            if role == "tool":
                if isinstance(content, list):
                    texts: list[str] = []
                    imgs_here: list[dict[str, Any]] = []
                    for part in content:
                        if isinstance(part, dict):
                            ptype = part.get("type")
                            if ptype == "text" and part.get("text"):
                                texts.append(str(part["text"]))
                            elif ptype in ("image_url", "image"):
                                imgs_here.append(part)
                    if imgs_here:
                        if allow_images:
                            pending_imgs.extend(imgs_here)
                            texts.append(
                                f"[{len(imgs_here)} visual preview image(s) attached in following user block.]"
                            )
                        else:
                            texts.append(
                                f"[{len(imgs_here)} image preview(s) omitted because endpoint rejected image_url blocks.]"
                            )
                    out.append({**msg, "content": "\n".join(texts) or "(tool output)"})
                else:
                    out.append(msg)
                continue

            if pending_imgs:
                if role == "user":
                    msg = _flush_into_user(msg) or msg
                else:
                    _flush_into_user(None)

            if not allow_images and role == "user" and isinstance(content, list):
                kept_texts = [
                    str(p.get("text"))
                    for p in content
                    if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
                ]
                out.append({**msg, "content": "\n".join(kept_texts) or "(image omitted)"})
            else:
                out.append(msg)

        if pending_imgs:
            _flush_into_user(None)
        return out

    def _compute_output_limit(self, override: int | None = None) -> int:
        desired = (
            max(MIN_OUTPUT_TOKENS, min(int(override), self.output_ceiling))
            if override is not None
            else self.output_ceiling
        )
        if self.context_window and self.last_prompt_tokens:
            room = (
                self.context_window
                - self.last_prompt_tokens
                - CONTEXT_MARGIN_TOKENS
            )
            return max(MIN_OUTPUT_TOKENS, min(desired, room))
        return desired

    def build_chat_kwargs(
        self,
        messages: list[dict[str, Any]],
        *,
        enable_cache: bool = True,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = "auto",
        max_output_tokens: int | None = None,
        reasoning_effort: str | None = None,
        extra_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Builds fully sanitized `chat.completions.create` keyword arguments."""
        safe_msgs = self.hoist_tool_images_to_user(
            messages, allow_images=self.allow_images
        )
        use_cache = bool(enable_cache and self.profile.supports_cache_control)
        prepared_msgs = apply_cache_control(safe_msgs, enabled=use_cache)
        clean_tools = sanitize_tool_schemas(tools) if tools else None
        self.last_requested_output = self._compute_output_limit(max_output_tokens)

        raw_params: dict[str, Any] = {
            **(extra_kwargs or {}),
            "model": self.model_name,
            "messages": prepared_msgs,
            "stream": True,
            self.token_limit_param: self.last_requested_output,
        }
        if self.include_stream_options:
            raw_params["stream_options"] = {"include_usage": True}
        effective_effort = (
            self.profile.normalize_effort(reasoning_effort)
            if reasoning_effort is not None
            else self.effort
        )
        if self._xhigh_unsupported and effective_effort == "xhigh":
            effective_effort = "high"
        if self._effort_unsupported:
            raw_params.pop("reasoning_effort", None)
        elif effective_effort is not None and "reasoning_effort" not in raw_params:
            raw_params["reasoning_effort"] = effective_effort
        if clean_tools:
            raw_params["tools"] = clean_tools
            if tool_choice is not None:
                raw_params["tool_choice"] = tool_choice

        return self.profile.sanitize_params(raw_params)

    async def _stream_chat_once(
        self,
        kwargs: dict[str, Any],
    ) -> StreamReply:
        acc = _StreamAccumulator(self.model_name)
        stream = await self.client.chat.completions.create(**kwargs)
        async with _managed_async_stream(stream) as active_stream:
            async for chunk in active_stream:
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    acc.add_usage(usage)
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                choice0 = choices[0]
                if getattr(choice0, "finish_reason", None):
                    acc.finish_reason = choice0.finish_reason
                delta = getattr(choice0, "delta", None)
                if delta is None:
                    continue
                acc.text += getattr(delta, "content", None) or ""
                acc.reasoning += (
                    getattr(delta, "reasoning_content", None)
                    or getattr(delta, "reasoning", None)
                    or ""
                )
                acc.extra = deep_merge_extra(
                    acc.extra, extract_extra_fields(delta, DELTA_FIELDS)
                )
                for tc_part in getattr(delta, "tool_calls", None) or []:
                    acc.add_call_delta(tc_part)
        valid_tools = {
            str(t["function"]["name"])
            for t in (kwargs.get("tools") or [])
            if isinstance(t, dict)
            and isinstance(t.get("function"), dict)
            and t["function"].get("name")
        }
        return acc.build_reply(valid_tools=valid_tools or None)

    async def _stream_responses_once(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        tool_choice: Any,
        max_output_tokens: int | None,
        reasoning_effort: str | None = None,
    ) -> StreamReply:
        clean_tools = sanitize_tool_schemas(tools) if tools else None
        self.last_requested_output = self._compute_output_limit(max_output_tokens)
        req: dict[str, Any] = {
            "model": self.model_name,
            "input": _messages_to_responses_input(messages),
            "stream": True,
            "store": False,
            "include": ["reasoning.encrypted_content"],
            "max_output_tokens": self.last_requested_output,
        }
        effective_effort = (
            self.profile.normalize_effort(reasoning_effort)
            if reasoning_effort is not None
            else self.effort
        )
        if effective_effort and not self._effort_unsupported:
            req["reasoning"] = {"effort": effective_effort}
        if clean_tools:
            req["tools"] = [
                {"type": "function", **t["function"], "strict": False}
                for t in clean_tools
            ]
            norm_tc = self.profile.normalize_tool_choice(
                tool_choice, has_tools=True
            )
            if norm_tc is not None:
                req["tool_choice"] = norm_tc

        acc = _StreamAccumulator(self.model_name)
        stream = await self.client.responses.create(**req)
        async with _managed_async_stream(stream) as active_stream:
            async for event in active_stream:
                kind = getattr(event, "type", "")
                if kind == "response.output_text.delta":
                    acc.text += getattr(event, "delta", None) or ""
                elif kind in ("error", "response.failed"):
                    err_obj = (
                        getattr(getattr(event, "response", None), "error", None)
                        or event
                    )
                    raise _classify_stream_error(err_obj)
                elif kind in ("response.completed", "response.incomplete"):
                    done = event.response
                    items = [
                        i.model_dump(exclude_none=True)
                        if hasattr(i, "model_dump")
                        else dict(i)
                        for i in (getattr(done, "output", None) or [])
                    ]
                    acc.extra = {"output_items": items}
                    acc.text = "".join(
                        part.get("text", "")
                        for item in items
                        if item.get("type") == "message"
                        for part in (item.get("content") or [])
                        if isinstance(part, dict) and part.get("type") == "output_text"
                    )
                    for idx, item in enumerate(items):
                        if item.get("type") == "function_call":
                            acc.add_call_delta(
                                {
                                    "index": idx,
                                    "id": item.get("call_id") or "",
                                    "function": {
                                        "name": item.get("name") or "",
                                        "arguments": item.get("arguments") or "",
                                    },
                                }
                            )
                    acc.add_usage(getattr(done, "usage", None))
                    inc_reason = getattr(
                        getattr(done, "incomplete_details", None), "reason", None
                    )
                    if kind == "response.completed":
                        acc.finish_reason = (
                            "tool_calls" if acc._calls else "stop"  # noqa: SLF001
                        )
                    else:
                        acc.finish_reason = (
                            inc_reason if inc_reason == "content_filter" else "length"
                        )
        valid_tools = {
            str(t["function"]["name"])
            for t in (clean_tools or [])
            if isinstance(t, dict)
            and isinstance(t.get("function"), dict)
            and t["function"].get("name")
        }
        return acc.build_reply(valid_tools=valid_tools or None)

    def _learn_context(self, error_text: str) -> bool:
        w_match = WINDOW_RE.search(error_text)
        p_match = PROMPT_RE.search(error_text)
        if w_match:
            self.context_window = int(next(g for g in w_match.groups() if g))
        if p_match:
            self.last_prompt_tokens = int(next(g for g in p_match.groups() if g))
        return bool(w_match and p_match)

    def _adapt_on_400(self, error_text: str) -> bool:
        """Adapts client state on HTTP 400 errors and returns True if retryable."""
        if CONTEXT_FULL_RE.search(error_text):
            prev_out = self.last_requested_output
            measured = self._learn_context(error_text)
            if measured and self.context_window:
                room = (
                    self.context_window
                    - self.last_prompt_tokens
                    - CONTEXT_MARGIN_TOKENS
                )
                if room >= MIN_OUTPUT_TOKENS and self._compute_output_limit() < prev_out:
                    return True
            raise ContextOverflowError(
                error_text,
                context_window=self.context_window,
                prompt_tokens=self.last_prompt_tokens or None,
            )

        if not self.use_responses_api and RESPONSES_ONLY_RE.search(error_text):
            self.use_responses_api = True
            return True

        if (
            self.token_limit_param == "max_completion_tokens"
            and "max_completion_tokens" in error_text
            and UNSUPPORTED_RE.search(error_text)
        ):
            self.token_limit_param = "max_tokens"
            return True

        if (self.effort is not None or not self._effort_unsupported) and re.search(
            r"reasoning[._]effort|thinking[._]?level", error_text, re.I
        ):
            if not self._xhigh_unsupported and (
                self.effort == "xhigh" or self.profile.allow_xhigh
            ):
                self._xhigh_unsupported = True
                if self.effort == "xhigh":
                    self.effort = "high"
                return True
            self.effort = None
            self._effort_unsupported = True
            return True

        if self.include_stream_options and re.search(
            r"stream_options|include_usage", error_text, re.I
        ):
            self.include_stream_options = False
            return True

        if self.allow_images and re.search(
            r"image_url|multimodal|does not support image|invalid content part type",
            error_text,
            re.I,
        ):
            self.allow_images = False
            return True

        if not UNSUPPORTED_RE.search(error_text):
            excl = re.search(r"(\d+)\s*\(exclusive\)", error_text)
            stated = re.search(
                r"at most (\d+)|(\d+), which is the maximum"
                r"|maximum (?:allowed )?(?:number of )?(?:output|completion) tokens (?:is |of )?(\d+)",
                error_text,
                re.I,
            )
            new_cap: int | None = None
            if excl:
                new_cap = int(excl.group(1)) - 1
            elif stated:
                new_cap = int(next(g for g in stated.groups() if g))
            elif re.search(
                r"max_?(?:completion_)?tokens|maxOutputTokens|output tokens",
                error_text,
                re.I,
            ):
                new_cap = self.last_requested_output // 2

            if (
                new_cap is not None
                and MIN_OUTPUT_TOKENS <= new_cap < self.last_requested_output
            ):
                self.output_ceiling = new_cap
                return True

        return False

    def _adapt_on_402(self, error_text: str) -> bool:
        """Shrinks output token ceiling on HTTP 402 pre-hold / credit-limit errors."""
        current = max(
            int(self.last_requested_output or 0),
            int(self.output_ceiling or 0),
        )
        if current <= MIN_OUTPUT_TOKENS:
            return False

        afford_match = re.search(
            r"(?:only afford|up to|at most|reduce[^0-9]{0,24}(?:to|below)|limit(?:ed)? to)\s+(\d{3,6})",
            error_text or "",
            re.I,
        )
        new_cap: int | None = None
        if afford_match:
            stated_val = int(afford_match.group(1))
            if stated_val < current:
                new_cap = max(MIN_OUTPUT_TOKENS, int(stated_val * 0.90))
        if new_cap is None:
            new_cap = max(MIN_OUTPUT_TOKENS, current // 2)

        if new_cap < current:
            self.output_ceiling = new_cap
            return True
        return False

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        enable_cache: bool = True,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = "auto",
        deadline_sec: float | None = None,
        max_output_tokens: int | None = None,
        reasoning_effort: str | None = None,
        extra_kwargs: dict[str, Any] | None = None,
    ) -> StreamReply:
        """Streams a completion with strict profile hygiene, 400 adaptation, and retries."""
        deadline_mono: float | None = None
        if deadline_sec is not None:
            if deadline_sec <= 0:
                raise OutOfTimeError(
                    f"ModelClient.complete called with non-positive deadline_sec={deadline_sec:.2f}"
                )
            deadline_mono = time.monotonic() + float(deadline_sec)

        waits = iter(self.retry_waits)
        while True:
            if (
                self.session is not None
                and getattr(self.session, "cancelled", None) is not None
                and self.session.cancelled.is_set()
            ):
                raise asyncio.CancelledError("session cancelled")

            rem_timeout: float | None = None
            if deadline_mono is not None:
                rem_timeout = deadline_mono - time.monotonic()
                if rem_timeout <= 0.02:
                    raise OutOfTimeError("deadline expired before model call")

            try:
                if self.use_responses_api:
                    coro = self._stream_responses_once(
                        messages,
                        tools=tools,
                        tool_choice=tool_choice,
                        max_output_tokens=max_output_tokens,
                        reasoning_effort=reasoning_effort,
                    )
                else:
                    kwargs = self.build_chat_kwargs(
                        messages,
                        enable_cache=enable_cache,
                        tools=tools,
                        tool_choice=tool_choice,
                        max_output_tokens=max_output_tokens,
                        reasoning_effort=reasoning_effort,
                        extra_kwargs=extra_kwargs,
                    )
                    coro = self._stream_chat_once(kwargs)

                reply = (
                    await asyncio.wait_for(coro, timeout=rem_timeout)
                    if rem_timeout is not None
                    else await coro
                )
                if reply.finish_reason is None:
                    raise StreamCutError("SSE stream ended without finish_reason")

                if reply.input_tokens > 0:
                    self.last_prompt_tokens = reply.input_tokens
                if self.session is not None and (
                    reply.input_tokens or reply.output_tokens or reply.cache_read_tokens
                ):
                    await self.session.usage(
                        self.model_name,
                        reply.input_tokens,
                        reply.output_tokens,
                        reply.cache_read_tokens,
                    )
                return reply

            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError as exc:
                raise OutOfTimeError("model stream timed out at deadline") from exc
            except ContextOverflowError:
                raise
            except openai.APIStatusError as exc:
                if exc.status_code == 400:
                    if self._adapt_on_400(str(exc)):
                        continue
                    raise
                if exc.status_code == 402:
                    if self._adapt_on_402(str(exc)):
                        continue
                    raise
                if not (
                    exc.status_code in (408, 409, 429) or exc.status_code >= 500
                ):
                    raise
                failure: Exception = exc
            except StreamBadRequestError as exc:
                if self._adapt_on_400(str(exc)):
                    continue
                raise
            except (openai.APIError, StreamCutError) as exc:
                msg_dict = {
                    "message": getattr(exc, "message", None) or str(exc),
                    "type": getattr(exc, "type", None),
                    "code": getattr(exc, "code", None),
                }
                if not isinstance(exc, StreamCutError) and isinstance(
                    _classify_stream_error(msg_dict), StreamBadRequestError
                ):
                    if self._adapt_on_400(str(msg_dict["message"])):
                        continue
                    raise StreamBadRequestError(str(msg_dict["message"])) from exc
                failure = exc

            wait_sec = next(waits, None)
            if wait_sec is None:
                raise failure

            if deadline_mono is not None and (
                time.monotonic() + wait_sec >= deadline_mono - 0.1
            ):
                raise OutOfTimeError(
                    f"no time left to retry after {type(failure).__name__}: {failure}"
                ) from failure

            if self.session is not None and hasattr(self.session, "log"):
                await self.session.log(
                    f"model retry in {wait_sec}s after {type(failure).__name__}: "
                    f"{str(failure)[:240]}"
                )
            await asyncio.sleep(wait_sec)
