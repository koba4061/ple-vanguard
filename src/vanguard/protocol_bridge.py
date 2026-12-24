# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""PLEBench v1 WebSocket serve protocol bridge, Session, and WorkspaceTools.

Implements:
- Concurrency-bounded WebSocket v1 `Session` (`MAX_IN_FLIGHT = 6`, safely below
  the evaluator's 8-request hard limit).
- Non-ASCII UTF-8 JSON framing (`ensure_ascii=False`) with strict 16 MiB UTF-8
  byte-length enforcement.
- Protected final deliverable summary (`verified_final_message` vs
  `draft_final_message`) so transient tool narration never overwrites a verified
  engineering conclusion.
- Fast `< 7.5s` cancel unwinding (well inside the evaluator's 10s
  `CANCEL_GRACE_SEC`) and cross-platform `SIGTERM`/`SIGINT` handling.
- Multimodal, paged, CRLF-tolerant, and log-offloading `WorkspaceTools`.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import contextlib
import difflib
import itertools
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shlex
import signal
import sys
import time
import urllib.parse
from typing import Any, Awaitable, Callable

from websockets.asyncio.server import serve as _ws_serve
from websockets.exceptions import ConnectionClosed

MAX_FRAME_BYTES = 16 * 1024 * 1024  # 16 MiB protocol frame cap
MAX_HTTP_BYTES = 10_000_000
MAX_WRITE_BYTES = 10_000_000
WRITE_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MiB chunked writes
MAX_TIMEOUT_SEC = 600
MAX_FINAL_BYTES = 950_000  # Safely under 1 MiB artifacts.py MAX_MESSAGE_BYTES
MAX_IN_FLIGHT = 6  # Safely below evaluator's 8 concurrent request limit
CANCEL_UNWIND_SEC = 7.5  # Safely below evaluator's 10.0s CANCEL_GRACE_SEC
MAX_TOKEN_COUNT = (1 << 53) - 1

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MiB multimodal image cap
BASH_OFFLOAD_CHARS = 14_000
BASH_OFFLOAD_LINES = 300
READ_MAX_CHARS = 14_000

HTTP_METHODS = ("GET", "POST", "DELETE", "PUT", "PATCH", "HEAD", "OPTIONS")


class Cancelled(Exception):
    """Raised when the evaluator cancels the task or closes the connection."""


class TaskError(Exception):
    """Raised when a container request is invalid or fails (`ok: false`)."""


class _CallableStr(str):
    """String subclass that can also be called as a zero-arg method if needed."""

    def __call__(self) -> str:
        return str(self)


def sanitize_utf8(text: str) -> str:
    """Replaces any unpaired UTF-16 surrogates so UTF-8 encoding never fails."""
    if not isinstance(text, str):
        text = str(text)
    return text.encode("utf-8", "replace").decode("utf-8")


def positive_int(value: Any, default: int, cap: int | None = None) -> int:
    """Parses a positive integer from a tool argument, falling back to `default`."""
    number: int | float = 0.0
    if isinstance(value, int) and not isinstance(value, bool):
        number = value
    elif not isinstance(value, bool):
        with contextlib.suppress(TypeError, ValueError, OverflowError):
            number = float(value)
    limit = math.ceil(number) if 0 < number < math.inf else default
    return limit if cap is None else min(limit, cap)


def nonneg_token_int(value: Any) -> int:
    """Clamps token counts to valid protocol integers `0 .. 2^53 - 1`."""
    if isinstance(value, bool) or value is None:
        return 0
    try:
        iv = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return min(max(0, iv), MAX_TOKEN_COUNT)


def estimate_call_cost_usd(
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
) -> float:
    """Estimates Vertex AI / AI Studio USD spend for one LLM call."""
    in_tok = nonneg_token_int(input_tokens)
    out_tok = nonneg_token_int(output_tokens)
    cached = min(in_tok, nonneg_token_int(cache_read_tokens))
    uncached = max(0, in_tok - cached)
    ident = (model or "").lower()

    if "claude" in ident:
        in_rate, cache_rate, out_rate = 4.00, 0.20, 20.00
    elif "flash-lite" in ident or "lite" in ident:
        in_rate, cache_rate, out_rate = 0.10, 0.01, 0.40
    elif "gemini-3.8-flash" in ident or "flash" in ident:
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
    elif "gemma" in ident:
        in_rate, cache_rate, out_rate = 0.15, 0.015, 0.60
    elif "gpt-oss" in ident:
        in_rate, cache_rate, out_rate = 0.09, 0.09, 0.36
    elif "llama" in ident:
        in_rate, cache_rate, out_rate = 0.35, 0.35, 1.15
    else:
        in_rate, cache_rate, out_rate = 2.00, 0.20, 10.00

    return (
        uncached * in_rate + cached * cache_rate + out_tok * out_rate
    ) / 1_000_000.0


def time_share(
    left: float | None, reserve: float, fraction: float = 0.25
) -> float | None:
    """Computes spendable seconds while keeping at most `fraction` as reserve."""
    if left is None:
        return None
    left = max(left, 0.0)
    return left - min(max(reserve, 0.0), left * fraction)


def _validate_text(what: str, value: Any) -> str:
    """Validates non-empty UTF-8 text without NUL bytes or unpaired surrogates."""
    if not isinstance(value, str) or not value:
        raise TaskError(f"{what} is empty or not text")
    if "\x00" in value:
        raise TaskError(f"{what} holds a NUL byte")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise TaskError(f"{what} is not valid UTF-8 (unpaired surrogate)") from None
    return value


def _clamp_seconds(value: Any, cap: int = MAX_TIMEOUT_SEC) -> int:
    """Clamps a timeout value into `1..cap` seconds (defaulting None to 120)."""
    effective_cap = min(max(1, int(cap)), MAX_TIMEOUT_SEC)
    if value is None:
        return min(120, effective_cap)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        raise TaskError("timeout_sec must be a finite number of seconds")
    return min(max(1, int(value)), effective_cap)


def encode_frame(message: dict[str, Any]) -> str:
    """Serializes `message` with `ensure_ascii=False` and enforces <= 16 MiB."""
    min_utf8_len = sum(len(v) for v in message.values() if isinstance(v, str))
    if min_utf8_len > MAX_FRAME_BYTES:
        hint = (
            "write a script via write_file and execute it"
            if message.get("type") == "exec"
            else "reduce payload size"
        )
        raise TaskError(
            f"{message.get('type')}: frame exceeds 16 MiB ({MAX_FRAME_BYTES} bytes, >= {min_utf8_len} UTF-8 bytes); {hint}"
        )
    try:
        frame = json.dumps(message, ensure_ascii=False)
    except MemoryError as exc:
        raise TaskError(
            f"{message.get('type')}: frame allocation exceeded memory ({MAX_FRAME_BYTES} bytes limit)"
        ) from exc
    try:
        raw = frame.encode("utf-8")
    except UnicodeEncodeError:
        frame = sanitize_utf8(frame)
        raw = frame.encode("utf-8")
    if len(raw) > MAX_FRAME_BYTES:
        hint = (
            "write a script via write_file and execute it"
            if message.get("type") == "exec"
            else "reduce payload size"
        )
        raise TaskError(
            f"{message.get('type')}: frame is {len(raw)} UTF-8 bytes, exceeding "
            f"16 MiB ({MAX_FRAME_BYTES} bytes); {hint}"
        )
    return frame


def truncate_final_message(text: str) -> str:
    """Truncates `final_message` cleanly on a UTF-8 character boundary < 1 MiB."""
    clean = sanitize_utf8(text or "")
    encoded = clean.encode("utf-8")
    if len(encoded) <= MAX_FINAL_BYTES:
        return clean
    suffix = "\n[... final message truncated to fit protocol limit ...]"
    budget = MAX_FINAL_BYTES - len(suffix.encode("utf-8"))
    trimmed = encoded[: max(0, budget)].decode("utf-8", errors="ignore")
    return trimmed + suffix


def mcp_allows(url: str, servers: list[dict[str, Any]]) -> bool:
    """Checks whether `url` is permitted by the evaluator's MCP URL rules."""
    try:
        path = urllib.parse.urlsplit(url).path
    except ValueError:
        return False
    decoded = urllib.parse.unquote(path)
    if (
        "%2f" in path.lower()
        or "%5c" in path.lower()
        or "\\" in path
        or ";" in decoded
        or {".", ".."} & set(decoded.split("/"))
    ):
        return False
    for server in servers:
        base = str(server.get("url") or "")
        if base and (
            url == base
            or ("?" not in base and url.startswith(base + "?"))
            or url.startswith(base.rstrip("/") + "/")
        ):
            return True
    return False


def detect_image_mime(data: bytes) -> str | None:
    """Detects PNG, JPEG, GIF, or WEBP magic bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def is_binary_bytes(data: bytes) -> bool:
    """Detects binary payloads via magic headers, NUL bytes, control ratio, and UTF-8 check."""
    if not data:
        return False
    if b"\x00" in data:
        return True
    binary_magics = (
        b"PK\x03\x04",
        b"PK\x05\x06",
        b"%PDF-",
        b"\x1f\x8b\x08",
        b"\x7fELF",
        b"\xd0\xcf\x11\xe0",
        b"SQLite format 3",
        b"7z\xbc\xaf\x27\x1c",
        b"Rar!\x1a\x07",
        b"\x28\xb5\x2f\xfd",
    )
    if data.startswith(binary_magics):
        return True
    sample = data[:65536]
    ctrl_count = sum(
        1 for b in sample if (b < 32 and b not in (9, 10, 12, 13)) or b == 127
    )
    if ctrl_count / len(sample) > 0.02:
        return True
    try:
        data.decode("utf-8")
        return False
    except UnicodeDecodeError:
        high_or_ctrl = sum(
            1
            for b in sample
            if b >= 0x80 or (b < 32 and b not in (9, 10, 12, 13)) or b == 127
        )
        return (high_or_ctrl / len(sample)) > 0.15


class Session:
    """One PLEBench task session over WebSocket v1 with bounded concurrency."""

    MAX_IN_FLIGHT = MAX_IN_FLIGHT

    def __init__(self, ws: Any, task: dict[str, Any]) -> None:
        self.ws = ws
        self.task = task
        self.session_id: str = str(task.get("session") or "")
        self.instruction: str = str(task["instruction"])
        self.workdir: str = str(task.get("workdir") or "/")
        raw_limits = task.get("limits")
        self.limits: dict[str, Any] = (
            dict(raw_limits) if isinstance(raw_limits, dict) else {}
        )
        raw_servers = task.get("mcp_servers")
        self.mcp_servers: list[dict[str, Any]] = (
            [dict(s) for s in raw_servers if isinstance(s, dict)]
            if isinstance(raw_servers, list)
            else []
        )
        budget = self.limits.get("agent_timeout_sec")
        if (
            isinstance(budget, (int, float))
            and not isinstance(budget, bool)
            and math.isfinite(budget)
            and budget > 0
        ):
            self.time_limit_sec: float | None = float(budget)
            self.deadline: float | None = time.monotonic() + float(budget)
        else:
            self.time_limit_sec = None
            self.deadline = None

        self.verified_final_message: str = ""
        self.draft_final_message: str = ""
        self.cancelled: asyncio.Event = asyncio.Event()
        self.cancel_reason: str = ""

        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        self.total_cache_read_tokens: int = 0
        self.estimated_cost_usd: float = 0.0
        self.model_calls: int = 0

        self._ids = itertools.count(1)
        self._waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._send_lock = asyncio.Lock()
        self._in_flight = asyncio.Semaphore(MAX_IN_FLIGHT)

    @property
    def effective_final_message(self) -> _CallableStr:
        """Returns `verified_final_message` if set, otherwise `draft_final_message`."""
        return _CallableStr(self.verified_final_message or self.draft_final_message)

    @property
    def final_message(self) -> str:
        """Compatibility alias returning `effective_final_message`."""
        return str(self.effective_final_message)

    @final_message.setter
    def final_message(self, value: str) -> None:
        self.draft_final_message = value or ""

    def time_left(self) -> float | None:
        """Returns remaining seconds before deadline using `time.monotonic()`."""
        return None if self.deadline is None else self.deadline - time.monotonic()

    def _max_exec_timeout(self) -> int:
        raw = self.limits.get("exec_timeout_sec")
        return positive_int(raw, MAX_TIMEOUT_SEC, MAX_TIMEOUT_SEC)

    async def send(self, message: dict[str, Any]) -> None:
        """Serializes `message` as UTF-8 JSON and sends it over the WebSocket."""
        frame = encode_frame(message)
        await self._send_raw(frame)

    async def _send_raw(self, frame: str) -> None:
        async with self._send_lock:
            await self.ws.send(frame)

    async def _read_loop(self) -> None:
        """Reads evaluator frames and resolves pending request futures."""
        try:
            async for frame in self.ws:
                try:
                    msg = json.loads(frame)
                except ValueError:
                    msg = None
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")
                rid = msg.get("id")
                if mtype == "result" and isinstance(rid, str) and rid in self._waiting:
                    fut = self._waiting.pop(rid)
                    if not fut.done():
                        fut.set_result(msg)
                elif mtype == "cancel":
                    self.cancel_reason = str(msg.get("reason") or "cancelled")
                    break
        except ConnectionClosed:
            pass
        except Exception as exc:  # noqa: BLE001
            print(
                f"vanguard.protocol_bridge: reader error: {type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
        finally:
            self.cancelled.set()
            for fut in self._waiting.values():
                if not fut.done():
                    fut.set_exception(Cancelled(self.cancel_reason or "cancelled"))
            self._waiting.clear()

    async def request(self, kind: str, **fields: Any) -> dict[str, Any]:
        """Sends a request guarded by `MAX_IN_FLIGHT=6` and awaits its result."""
        if self.cancelled.is_set():
            raise Cancelled(self.cancel_reason or "cancelled")

        rid = str(next(self._ids))
        message = {
            "type": kind,
            "id": rid,
            **{k: v for k, v in fields.items() if v is not None},
        }
        frame = encode_frame(message)

        async with self._in_flight:
            if self.cancelled.is_set():
                raise Cancelled(self.cancel_reason or "cancelled")
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._waiting[rid] = fut
            try:
                try:
                    await self._send_raw(frame)
                except ConnectionClosed:
                    self.cancelled.set()
                    if fut.done() and not fut.cancelled():
                        fut.exception()
                    raise Cancelled("connection closed") from None
                return await fut
            finally:
                self._waiting.pop(rid, None)

    async def exec(self, command: str, timeout_sec: int = 120) -> dict[str, Any]:
        """Runs `bash -c command` inside the task container."""
        result = await self.request(
            "exec",
            command=_validate_text("exec: command", command),
            timeout_sec=_clamp_seconds(timeout_sec, self._max_exec_timeout()),
        )
        if not result.get("ok", True):
            raise TaskError(str(result.get("error") or "exec failed"))
        return result

    async def read_result(self, path: str) -> dict[str, Any]:
        """Sends a `read_file` request and returns the raw evaluator dictionary."""
        return await self.request(
            "read_file",
            path=_validate_text("read_file: path", path),
        )

    async def read_file(self, path: str) -> bytes:
        """Reads the complete raw bytes of `path` from the task container."""
        result = await self.read_result(path)
        if not result.get("ok"):
            raise TaskError(str(result.get("error") or f"could not read {path}"))
        if result.get("truncated"):
            raise TaskError(
                f"{path} is {result.get('size')} bytes, exceeding the 10 MB "
                "single-read protocol limit; read or inspect it via bash"
            )
        return base64.b64decode(result.get("content_b64") or "")

    async def write_file(
        self, path: str, data: bytes | bytearray | str, append: bool = False
    ) -> int:
        """Writes `data` to `path` in 4 MiB chunks under `MAX_WRITE_BYTES`."""
        valid_path = _validate_text("write_file: path", path)
        if isinstance(data, str):
            raw = sanitize_utf8(data).encode("utf-8")
        elif isinstance(data, (bytes, bytearray)):
            raw = bytes(data)
        else:
            raise TaskError("write_file: data must be bytes or str")

        size = 0
        for start in range(0, max(len(raw), 1), WRITE_CHUNK_BYTES):
            chunk = raw[start : start + WRITE_CHUNK_BYTES]
            result = await self.request(
                "write_file",
                path=valid_path,
                append=bool(append) or start > 0,
                content_b64=base64.b64encode(chunk).decode("ascii"),
            )
            if not result.get("ok"):
                raise TaskError(str(result.get("error") or f"could not write {path}"))
            size = int(result.get("size", size))
        return size

    async def http(
        self,
        url: str,
        method: str = "POST",
        headers: dict[str, str] | None = None,
        body: bytes | bytearray | str = b"",
        timeout_sec: int = 300,
    ) -> dict[str, Any]:
        """Sends an HTTP request to an allowed task MCP URL (preserving exact URL)."""
        valid_url = _validate_text("http: url", url)
        if not mcp_allows(valid_url, self.mcp_servers):
            raise TaskError(
                f"http: {valid_url!r} is not permitted by session mcp_servers"
            )
        upper_method = str(method or "POST").upper()
        if upper_method not in HTTP_METHODS:
            raise TaskError(f"http: invalid method {upper_method!r}")
        clean_headers = dict(headers or {})
        if not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in clean_headers.items()
        ):
            raise TaskError("http: header keys and values must be strings")
        for k, v in clean_headers.items():
            _validate_text("http: header", f"{k}:{v}")

        if isinstance(body, str):
            raw_body = sanitize_utf8(body).encode("utf-8")
        elif isinstance(body, (bytes, bytearray)):
            raw_body = bytes(body)
        else:
            raise TaskError("http: body must be bytes or str")

        if len(raw_body) > MAX_HTTP_BYTES:
            raise TaskError(
                f"http: body is {len(raw_body)} bytes, over {MAX_HTTP_BYTES}"
            )

        result = await self.request(
            "http",
            url=valid_url,  # Exact URL preserved (including trailing '/')
            method=upper_method,
            headers=clean_headers,
            timeout_sec=_clamp_seconds(timeout_sec, self._max_exec_timeout()),
            body_b64=base64.b64encode(raw_body).decode("ascii"),
        )
        if not result.get("ok", True):
            raise TaskError(str(result.get("error") or "http failed"))
        return {
            "status": int(result["status"]),
            "headers": dict(result.get("headers") or {}),
            "body": base64.b64decode(result.get("body_b64") or ""),
            "truncated": bool(result.get("truncated")),
        }

    async def log(self, text: str) -> None:
        """Sends a progress log message (up to 20,000 chars) to the evaluator."""
        with contextlib.suppress(ConnectionClosed):
            await self.send({"type": "log", "text": sanitize_utf8(text)[:20000]})

    async def usage(
        self,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
    ) -> None:
        """Reports token usage for one model call to the evaluator."""
        in_tok = nonneg_token_int(input_tokens)
        out_tok = nonneg_token_int(output_tokens)
        cache_tok = nonneg_token_int(cache_read_tokens)
        self.total_input_tokens += in_tok
        self.total_output_tokens += out_tok
        self.total_cache_read_tokens += cache_tok
        self.estimated_cost_usd += estimate_call_cost_usd(
            str(model or ""), in_tok, out_tok, cache_tok
        )
        self.model_calls += 1
        with contextlib.suppress(ConnectionClosed):
            await self.send(
                {
                    "type": "usage",
                    "model": str(model) if model is not None else "unknown",
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "cache_read_tokens": cache_tok,
                }
            )


def _closest_numbered_window(
    src_lines: list[str],
    old_text: str,
    *,
    window_lines: int = 25,
) -> tuple[int, int, str]:
    """Finds the closest ~25-line window in `src_lines` to `old_text` via `difflib`."""
    if not src_lines:
        return 0, 0, "(empty file)"
    old_lines = old_text.splitlines() or [old_text]
    win = max(1, min(len(src_lines), len(old_lines)))
    norm_old = "\n".join(ln.strip() for ln in old_lines)

    best_i = 0
    best_r = -1.0
    max_start = max(1, len(src_lines) - win + 1)
    step = 1 if len(src_lines) <= 400 else max(1, win // 2)
    for i in range(0, max_start, step):
        cand = "\n".join(ln.strip() for ln in src_lines[i : i + win])
        r = difflib.SequenceMatcher(None, norm_old, cand).ratio()
        if r > best_r:
            best_r = r
            best_i = i

    if step > 1:
        lo_ref = max(0, best_i - step)
        hi_ref = min(max_start, best_i + step + 1)
        for i in range(lo_ref, hi_ref):
            cand = "\n".join(ln.strip() for ln in src_lines[i : i + win])
            r = difflib.SequenceMatcher(None, norm_old, cand).ratio()
            if r > best_r:
                best_r = r
                best_i = i

    pad_before = max(4, (window_lines - win) // 2)
    lo = max(0, best_i - pad_before)
    hi = min(len(src_lines), max(lo + window_lines, best_i + win + 6))
    if hi - lo > window_lines + 8:
        hi = min(len(src_lines), lo + window_lines + 8)
    snippet = "\n".join(
        f"L{idx + 1}: {src_lines[idx].rstrip(chr(13) + chr(10))}"
        for idx in range(lo, hi)
    )
    return lo + 1, hi, snippet


def _reindent_replacement_block(
    new_text: str,
    delta_spaces: int,
) -> str | None:
    """Shifts non-empty lines in `new_text` by `delta_spaces` when cleanly aligned."""
    if delta_spaces == 0:
        return new_text
    lines = new_text.splitlines(keepends=True)
    if not lines:
        return new_text
    if delta_spaces < 0:
        need = -delta_spaces
        for ln in lines:
            if ln.strip() and not ln.startswith(" " * need):
                return None
        return "".join(
            (ln[need:] if ln.strip() else ln) for ln in lines
        )
    pad = " " * delta_spaces
    return "".join((pad + ln if ln.strip() else ln) for ln in lines)


def _check_python_syntax_if_py(
    path_label: str, updated_text: str
) -> str | None:
    """Returns an actionable error message if `path_label` is `.py` and fails `ast.parse`."""
    if not path_label.lower().endswith(".py"):
        return None
    try:
        ast.parse(updated_text.replace("\r\n", "\n"))
        return None
    except SyntaxError as exc:
        return (
            f"error: rejected edit_file on {path_label}: introduced Python "
            f"SyntaxError at line {exc.lineno}: {exc.msg}"
        )


def _apply_safe_edit_text(
    current: str,
    safe_old: str,
    safe_new: str,
    *,
    path_label: str,
    replace_all: bool = False,
) -> tuple[bool, str, str | None]:
    """Pure edit engine: exact -> CRLF -> indent-normalized fallback + `.py` AST check + difflib echo."""
    plain_lines = current.replace("\r\n", "\n").splitlines()

    exact_count = current.count(safe_old)
    if exact_count > 1 and not replace_all:
        lo_n, hi_n, snippet = _closest_numbered_window(plain_lines, safe_old)
        return (
            False,
            f"error: old_text occurs {exact_count} times in {path_label}; "
            f"add surrounding lines for uniqueness or set replace_all=True.\n"
            f"Closest lines L{lo_n}-L{hi_n}:\n{snippet}",
            None,
        )
    if exact_count >= 1:
        updated = (
            current.replace(safe_old, safe_new)
            if replace_all
            else current.replace(safe_old, safe_new, 1)
        )
        syn_err = _check_python_syntax_if_py(path_label, updated)
        if syn_err is not None:
            return False, syn_err, None
        replaced = exact_count if replace_all else 1
        return True, f"Replaced {replaced} occurrence(s) in {path_label}", updated

    # CRLF-normalized fallback when mismatch is strictly `\r\n` vs `\n`
    norm_current = current.replace("\r\n", "\n")
    norm_old = safe_old.replace("\r\n", "\n")
    norm_new = safe_new.replace("\r\n", "\n")
    norm_count = norm_current.count(norm_old)
    if norm_count > 1 and not replace_all:
        lo_n, hi_n, snippet = _closest_numbered_window(plain_lines, norm_old)
        return (
            False,
            f"error: old_text occurs {norm_count} times in {path_label} "
            f"(after CRLF normalization); add context or set replace_all=True.\n"
            f"Closest lines L{lo_n}-L{hi_n}:\n{snippet}",
            None,
        )
    if norm_count >= 1:
        crlf_old = norm_old.replace("\n", "\r\n")
        if current.count(crlf_old) == norm_count:
            crlf_new = norm_new.replace("\n", "\r\n")
            updated = (
                current.replace(crlf_old, crlf_new)
                if replace_all
                else current.replace(crlf_old, crlf_new, 1)
            )
        else:
            predominantly_crlf = current.count("\r\n") > (
                norm_current.count("\n") / 2
            )
            updated_norm = (
                norm_current.replace(norm_old, norm_new)
                if replace_all
                else norm_current.replace(norm_old, norm_new, 1)
            )
            updated = (
                updated_norm.replace("\n", "\r\n")
                if predominantly_crlf
                else updated_norm
            )
        syn_err = _check_python_syntax_if_py(path_label, updated)
        if syn_err is not None:
            return False, syn_err, None
        replaced = norm_count if replace_all else 1
        return (
            True,
            f"Replaced {replaced} occurrence(s) in {path_label} (CRLF-normalized)",
            updated,
        )

    # Unique line-trimmed non-empty sequence fallback (rescues sliding-window indent drift)
    src_lines = norm_current.splitlines(keepends=True)
    pat_lines = [ln.strip() for ln in norm_old.splitlines() if ln.strip()]
    matches: list[tuple[int, int]] = []
    if pat_lines and not replace_all:
        for i in range(len(src_lines)):
            if src_lines[i].strip() != pat_lines[0]:
                continue
            j = i
            k = 0
            while j < len(src_lines) and k < len(pat_lines):
                stripped_j = src_lines[j].strip()
                if stripped_j:
                    if stripped_j != pat_lines[k]:
                        break
                    k += 1
                j += 1
            if k == len(pat_lines):
                matches.append((i, j))

    if len(matches) != 1:
        lo_n, hi_n, snippet = _closest_numbered_window(plain_lines, norm_old)
        reason = f"found 0 exact / {len(matches)} whitespace-normalized matches"
        return (
            False,
            f"error: old_text was not found in {path_label} ({reason}). "
            f"Closest lines L{lo_n}-L{hi_n}:\n{snippet}",
            None,
        )

    s_idx, e_idx = matches[0]
    first_src = next((ln for ln in src_lines[s_idx:e_idx] if ln.strip()), "")
    first_old = next((ln for ln in norm_old.splitlines() if ln.strip()), "")
    src_indent = len(first_src) - len(first_src.lstrip(" "))
    old_indent = len(first_old) - len(first_old.lstrip(" "))
    delta_indent = (
        src_indent - old_indent
        if ("\t" not in first_src[:src_indent] and "\t" not in first_old[:old_indent])
        else 0
    )

    needs_trailing_nl = bool(
        e_idx > s_idx and src_lines[e_idx - 1].endswith("\n")
    )

    def _join_replacement(rep_body: str) -> str:
        piece = (
            rep_body + "\n"
            if needs_trailing_nl and not rep_body.endswith("\n")
            else rep_body
        )
        joined = "".join(src_lines[:s_idx]) + piece + "".join(src_lines[e_idx:])
        predominantly_crlf = current.count("\r\n") > (norm_current.count("\n") / 2)
        return joined.replace("\n", "\r\n") if predominantly_crlf else joined

    reindented_body = _reindent_replacement_block(norm_new, delta_indent)
    candidates: list[str] = []
    if reindented_body is not None and reindented_body != norm_new:
        candidates.append(_join_replacement(reindented_body))
    candidates.append(_join_replacement(norm_new))

    last_syn_err: str | None = None
    for cand in candidates:
        syn_err = _check_python_syntax_py_candidate(path_label, cand)
        if syn_err is None:
            return (
                True,
                f"Replaced 1 occurrence(s) in {path_label} (indentation-normalized)",
                cand,
            )
        last_syn_err = syn_err

    return False, last_syn_err or f"error: rejected edit_file on {path_label}", None


def _check_python_syntax_py_candidate(
    path_label: str, updated_text: str
) -> str | None:
    return _check_python_syntax_if_py(path_label, updated_text)


def safe_edit_file(
    path: str | os.PathLike[str],
    old_text: str,
    new_text: str,
    *,
    replace_all: bool = False,
) -> tuple[bool, str]:
    """Local Path-based safe edit helper with indent-normalized fallback, `.py` AST guard, and difflib echo."""
    target = Path(path)
    if not isinstance(old_text, str) or not old_text:
        return False, f"error: old_text must be a non-empty string for {target}"
    current = target.read_text(encoding="utf-8")
    ok, msg, updated = _apply_safe_edit_text(
        current,
        sanitize_utf8(old_text),
        sanitize_utf8(new_text),
        path_label=str(target),
        replace_all=replace_all,
    )
    if ok and updated is not None:
        target.write_bytes(updated.encode("utf-8"))
    return ok, msg


_FORBIDDEN_APPS_DATA_RE = re.compile(r"/app/tools/\.apps_data\b")
_FORBIDDEN_EVAL_ROOT_DIRS = frozenset({"tests", "grader", "verifier", "evaluation"})
_FORBIDDEN_EVAL_CMD_RE = re.compile(
    r"(?:^|[\s'\"=:(;|&])/(?:tests|grader|verifier|evaluation|logs/verifier)(?:/|$|[\s'\";|&):])"
    r"|\btest[_-]outputs\.py\b"
    r"|\bgrade[_-]task\.py\b"
    r"|\bverify[_-]submission\.py\b",
    re.IGNORECASE,
)
_FORBIDDEN_EVAL_BASENAME_RE = re.compile(
    r"^(?:test[_-]outputs\.py|grade[_-]task\.py|verify[_-]submission\.py)$",
    re.IGNORECASE,
)
_PROJECT_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(/(?:filesystem|workspace|app/files)(?:/[A-Za-z0-9_.\-+@%]+)+)"
)
_ANCHOR_STOP_SEGMENTS = frozenset(
    {
        "output",
        "outputs",
        "deliverables",
        "deliverable",
        "submission",
        "submissions",
        "templates",
        "template",
        "inputs",
        "input",
        "docs",
        "drawings",
        "specs",
        "data",
        "reports",
    }
)
_LIKELY_FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def is_forbidden_eval_path(path: str, *, base_dir: str = "/") -> bool:
    """Returns True if `path` targets forbidden World-MCP backing data or hidden evaluation/verifier files."""
    raw = (path or "").strip().replace("\\", "/")
    if not raw:
        return False
    if raw.startswith("/"):
        norm = posixpath.normpath(raw)
    else:
        norm = posixpath.normpath(posixpath.join(base_dir or "/", raw))
    if norm.startswith("//"):
        norm = "/" + norm.lstrip("/")
    if _FORBIDDEN_APPS_DATA_RE.search(norm):
        return True
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return False
    if parts[0].lower() in _FORBIDDEN_EVAL_ROOT_DIRS:
        return True
    if len(parts) >= 2 and parts[0].lower() == "logs" and parts[1].lower() == "verifier":
        return True
    if _FORBIDDEN_EVAL_BASENAME_RE.match(parts[-1]):
        return True
    return False


def is_forbidden_eval_command(command: str) -> bool:
    """Returns True if a bash command references forbidden `.apps_data` or hidden evaluation/verifier paths."""
    cmd = str(command or "")
    if not cmd:
        return False
    if _FORBIDDEN_APPS_DATA_RE.search(cmd):
        return True
    if _FORBIDDEN_EVAL_CMD_RE.search(cmd):
        return True
    return False


def check_fair_play_access(
    tool_name: str,
    args: dict[str, Any],
    *,
    base_dir: str = "/",
) -> str | None:
    """Enforces Fair-Play Guard across workspace tools; returns an error message if blocked else None."""
    if tool_name in ("bash", "bash_readonly_check"):
        cmd = str(args.get("command") or "")
        if _FORBIDDEN_APPS_DATA_RE.search(cmd):
            return (
                "error: direct bash access to `/app/tools/.apps_data` is strictly "
                "forbidden. Interact with World MCP state exclusively through MCP tools."
            )
        if _FORBIDDEN_EVAL_CMD_RE.search(cmd):
            return (
                "error: fair-play guard blocked bash access to protected evaluation/verifier "
                "directories or grading scripts. Solve exclusively from task workspace inputs."
            )
        return None
    if tool_name in ("read_file", "write_file", "edit_file"):
        p = str(args.get("path") or "")
        if is_forbidden_eval_path(p, base_dir=base_dir):
            if _FORBIDDEN_APPS_DATA_RE.search(p.replace("\\", "/")):
                return (
                    "error: direct file access to `/app/tools/.apps_data` is strictly "
                    "forbidden. Interact with World MCP state exclusively through MCP tools."
                )
            return (
                f"error: fair-play guard blocked {tool_name} access to protected "
                f"evaluation/verifier path {p!r}. Solve exclusively from task workspace inputs."
            )
    return None


def extract_project_anchor_candidates(
    instruction: str,
    workdir: str = "/",
) -> list[str]:
    """Extracts ordered candidate project root directories referenced in `instruction`."""
    text = str(instruction or "")
    if not text:
        return []
    counts: dict[str, int] = {}
    order: list[str] = []

    for m in _PROJECT_PATH_RE.finditer(text):
        raw = m.group(1).rstrip(".,;:)'\"`]>")
        norm = posixpath.normpath(raw)
        if norm.startswith("//"):
            norm = "/" + norm.lstrip("/")
        if norm.startswith("/filesystem/filesystem/"):
            norm = "/filesystem/" + norm[len("/filesystem/filesystem/") :]
        elif norm == "/filesystem/filesystem":
            norm = "/filesystem"
        if is_forbidden_eval_path(norm):
            continue

        for root in ("/filesystem", "/workspace", "/app/files"):
            if norm == root or norm.startswith(root + "/"):
                rest = [seg for seg in norm[len(root) :].split("/") if seg]
                kept: list[str] = []
                for seg in rest:
                    if seg.lower() in _ANCHOR_STOP_SEGMENTS:
                        break
                    if _LIKELY_FILE_EXT_RE.search(seg):
                        break
                    kept.append(seg)
                    if len(kept) >= 2 and kept[0].lower() not in {"projects", "project", "sites", "clients"}:
                        break
                cand = posixpath.join(root, *kept) if kept else root
                if cand not in counts:
                    counts[cand] = 0
                    order.append(cand)
                counts[cand] += 1
                break

    clean_wd = posixpath.normpath((workdir or "/").strip() or "/")
    ranked = sorted(
        order,
        key=lambda c: (
            -counts[c],
            0 if c != clean_wd else 1,
            order.index(c),
        ),
    )
    return ranked[:8]


class WorkspaceTools:
    """Safe, multimodal, log-offloading container workspace tools over `Session`."""

    def __init__(
        self,
        session: Session,
        *,
        log_dir: str = "/tmp/_vanguard/logs",
        anchor_dir: str | None = None,
    ) -> None:
        self.session = session
        self.log_dir = log_dir.rstrip("/") or "/tmp/_vanguard/logs"
        self.anchor_dir: str | None = None
        self._bash_counter = 0
        self._edit_lock = asyncio.Lock()
        if anchor_dir:
            self.set_anchor_dir(anchor_dir)

    def set_anchor_dir(self, path: str | None) -> None:
        """Sets a verified project working-directory anchor for relative paths & bash commands."""
        if not path or not isinstance(path, str):
            self.anchor_dir = None
            return
        clean = posixpath.normpath(path.strip().replace("\\", "/"))
        if not clean.startswith("/") or clean == "/" or is_forbidden_eval_path(clean):
            self.anchor_dir = None
            return
        wd_norm = posixpath.normpath((self.session.workdir or "/").strip().replace("\\", "/") or "/")
        if clean == wd_norm:
            self.anchor_dir = None
            return
        self.anchor_dir = clean

    @property
    def effective_workdir(self) -> str:
        """Returns active `anchor_dir` when set, else `session.workdir`."""
        return self.anchor_dir or self.session.workdir or "/"

    def resolve_path(self, path: str) -> str:
        """Resolves `path` relative to `effective_workdir` using POSIX semantics."""
        clean = (path or "").strip()
        if not clean:
            raise TaskError("path must be a non-empty string")
        if clean.startswith("/"):
            normed = posixpath.normpath(clean)
            return "/" + normed.lstrip("/") if normed.startswith("//") else normed
        base = self.effective_workdir
        joined = posixpath.join(base, clean)
        normed = posixpath.normpath(joined)
        return "/" + normed.lstrip("/") if normed.startswith("//") else normed

    async def bash(
        self,
        command: str,
        timeout_sec: int = 120,
        finish_margin: float = 240.0,
    ) -> str:
        """Executes `command` with deadline clamping, anchor cd, explicit flags, and log offload."""
        guard_err = check_fair_play_access(
            "bash", {"command": command}, base_dir=self.effective_workdir
        )
        if guard_err is not None:
            return guard_err
        cap = self.session._max_exec_timeout()  # noqa: SLF001
        left = self.session.time_left()
        if left is not None:
            cap = min(cap, max(1, int(left - max(0.0, float(finish_margin)))))
        effective_timeout = positive_int(timeout_sec, min(120, cap), cap)

        exec_cmd = command
        if self.anchor_dir:
            exec_cmd = f"cd {shlex.quote(self.anchor_dir)} 2>/dev/null || true\n{command}"

        result = await self.session.exec(exec_cmd, timeout_sec=effective_timeout)
        exit_code = result.get("exit_code", 0)
        raw_output = sanitize_utf8(str(result.get("output") or ""))
        timed_out = bool(result.get("timed_out"))
        truncated = bool(result.get("truncated"))

        lines = raw_output.splitlines()
        if len(raw_output) > BASH_OFFLOAD_CHARS or len(lines) > BASH_OFFLOAD_LINES:
            self._bash_counter += 1
            log_path = f"{self.log_dir}/bash_{self._bash_counter:04d}.log"
            saved = False
            try:
                await self.session.write_file(log_path, raw_output, append=False)
                saved = True
            except Exception:  # noqa: BLE001
                saved = False
            body = self._format_offloaded_output(
                raw_output,
                lines,
                log_path=log_path if saved else None,
            )
        else:
            body = raw_output if raw_output else "(no output)"

        flags: list[str] = []
        if timed_out:
            flags.append("[TIMED OUT]")
        if truncated:
            flags.append("[OUTPUT TRUNCATED BY EVALUATOR AT 100KB]")
        suffix = ("\n" + "\n".join(flags)) if flags else ""
        return f"exit_code={exit_code}\n{body}{suffix}"

    @staticmethod
    def _format_offloaded_output(
        raw_output: str,
        lines: list[str],
        *,
        log_path: str | None,
    ) -> str:
        if len(lines) > BASH_OFFLOAD_LINES:
            head_text = "\n".join(lines[:120])[:6_000]
            tail_text = "\n".join(lines[-80:])[-5_000:]
        else:
            head_text = raw_output[:6_500]
            tail_text = raw_output[-5_000:]
        loc_note = (
            f"Full output saved to {log_path} "
            f"({len(raw_output)} chars, {len(lines)} lines). "
            f"Query exact fields with python3 rather than paging raw logs."
            if log_path
            else f"Output exceeded inline threshold ({len(raw_output)} chars, {len(lines)} lines)."
        )
        return (
            f"{head_text}\n"
            f"\n[... middle omitted; {loc_note} ...]\n\n"
            f"{tail_text}"
        )

    async def read_file(
        self,
        path: str,
        offset: int = 1,
        limit: int = 250,
    ) -> str | list[dict[str, Any]]:
        """Reads text (paged with `L1:` numbers) or PNG/JPEG/GIF/WEBP images."""
        resolved = self.resolve_path(path)
        data = await self.session.read_file(resolved)

        mime = detect_image_mime(data)
        if mime is not None:
            if len(data) <= MAX_IMAGE_BYTES:
                b64 = base64.b64encode(data).decode("ascii")
                return [
                    {
                        "type": "text",
                        "text": f"Image {resolved} ({mime}, {len(data)} bytes)",
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}"},
                    },
                ]
            return (
                f"{resolved} is a {mime} image of {len(data)} bytes "
                f"(exceeds {MAX_IMAGE_BYTES} byte inline vision limit); "
                "downscale it with Python/Pillow in bash before viewing."
            )

        if not data:
            return f"{resolved} (empty file, 0 bytes)"

        if is_binary_bytes(data):
            return (
                f"{resolved} is a binary file ({len(data)} bytes); "
                "inspect or parse it using python3 or CLI utilities via bash."
            )

        text = data.decode("utf-8", "replace")
        lines = text.splitlines()
        total = len(lines)
        if total == 0:
            return f"{resolved} (empty file)"

        start = positive_int(offset, 1)
        max_lines = positive_int(limit, 250, 2000)
        if start > total:
            return (
                f"{resolved}: offset {start} is past end of file "
                f"(Showing lines 0-0 of {total})."
            )

        selected: list[str] = []
        used_chars = 0
        line_clipped = False
        for line_no in range(start, min(total, start + max_lines - 1) + 1):
            raw_line = lines[line_no - 1]
            if len(raw_line) > READ_MAX_CHARS - 256:
                raw_line = (
                    raw_line[: READ_MAX_CHARS - 512]
                    + f" ... [line clipped from {len(lines[line_no - 1])} chars]"
                )
                line_clipped = True
            formatted = f"L{line_no}: {raw_line}"
            if selected and used_chars + len(formatted) + 1 > READ_MAX_CHARS:
                line_clipped = True
                break
            selected.append(formatted)
            used_chars += len(formatted) + 1

        end = start + len(selected) - 1
        body = "\n".join(selected)
        is_partial = start > 1 or end < total or line_clipped
        if is_partial:
            next_hint = (
                f" Use offset={end + 1} to continue."
                if end < total
                else ""
            )
            extract_hint = (
                " Large extracted dump: do NOT page repeatedly via read_file; "
                "parse target parameters concisely with python3 into /tmp/_vanguard/design_state.json."
                if ("/extracted/" in resolved or len(text) > READ_MAX_CHARS)
                else ""
            )
            return f"{body}\n[Showing lines {start}-{end} of {total}.{next_hint}{extract_hint}]"
        return body

    async def write_file(
        self,
        path: str,
        content: str,
        append: bool = False,
    ) -> str:
        """Writes surrogate-safe UTF-8 text to `path`."""
        resolved = self.resolve_path(path)
        clean_bytes = sanitize_utf8(content).encode("utf-8")
        async with self._edit_lock:
            size = await self.session.write_file(
                resolved, clean_bytes, append=bool(append)
            )
        return f"Wrote {len(clean_bytes)} bytes to {resolved} (file size: {size} bytes)"

    async def edit_file(
        self,
        path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> str:
        """Replaces `old_text` with `new_text` under an async lock with indent/CRLF fallback, `.py` AST guard, and difflib echo."""
        resolved = self.resolve_path(path)
        if not isinstance(old_text, str) or not old_text:
            return f"error: old_text must be a non-empty string for {resolved}"
        safe_old = sanitize_utf8(old_text)
        safe_new = sanitize_utf8(new_text)

        async with self._edit_lock:
            raw = await self.session.read_file(resolved)
            current = raw.decode("utf-8", "replace")
            ok, msg, updated = _apply_safe_edit_text(
                current,
                safe_old,
                safe_new,
                path_label=resolved,
                replace_all=bool(replace_all),
            )
            if not ok or updated is None:
                return msg
            await self.session.write_file(
                resolved, updated.encode("utf-8"), append=False
            )
            return msg

    @staticmethod
    def tool_schemas() -> list[dict[str, Any]]:
        """Returns deterministic OpenAI function schemas for the 4 workspace tools."""
        return [
            {
                "type": "function",
                "function": {
                    "name": "bash",
                    "description": (
                        "Run a bash command in the Linux task container and return "
                        "its exit code and output. Each call starts in workdir."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "timeout_sec": {
                                "type": "integer",
                                "description": "Command timeout in seconds (default 120, max 600).",
                            },
                        },
                        "required": ["command"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": (
                        "Read a UTF-8 text file (with 1-based L<n>: line numbers and "
                        "offset/limit paging) or inspect a PNG/JPEG/GIF/WEBP image."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "offset": {
                                "type": "integer",
                                "description": "1-based starting line number (default 1).",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Maximum lines to return (default 400).",
                            },
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": (
                        "Create, overwrite, or append to a UTF-8 text file in the "
                        "task container (parent directories are created automatically)."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                            "append": {
                                "type": "boolean",
                                "description": "Append instead of overwriting (default false).",
                            },
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "edit_file",
                    "description": (
                        "Replace exact text in an existing file. old_text must "
                        "appear once unless replace_all is true."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "old_text": {"type": "string"},
                            "new_text": {"type": "string"},
                            "replace_all": {"type": "boolean"},
                        },
                        "required": ["path", "old_text", "new_text"],
                    },
                },
            },
        ]

    async def execute(
        self,
        name: str,
        args: dict[str, Any],
        *,
        finish_margin: float = 240.0,
    ) -> str | list[dict[str, Any]]:
        """Dispatches one of the 4 workspace tools safely."""
        guard_err = check_fair_play_access(name, args, base_dir=self.effective_workdir)
        if guard_err is not None:
            return guard_err
        try:
            if name == "bash":
                return await self.bash(
                    command=str(args.get("command") or ""),
                    timeout_sec=args.get("timeout_sec", 120),
                    finish_margin=finish_margin,
                )
            if name == "read_file":
                return await self.read_file(
                    path=str(args.get("path") or ""),
                    offset=args.get("offset", 1),
                    limit=args.get("limit", 250),
                )
            if name == "write_file":
                if "content" not in args or args.get("content") is None:
                    return "error: write_file requires 'content'"
                return await self.write_file(
                    path=str(args.get("path") or ""),
                    content=str(args.get("content")),
                    append=bool(args.get("append", False)),
                )
            if name == "edit_file":
                if args.get("old_text") is None or args.get("new_text") is None:
                    return "error: edit_file requires 'old_text' and 'new_text'"
                return await self.edit_file(
                    path=str(args.get("path") or ""),
                    old_text=str(args.get("old_text")),
                    new_text=str(args.get("new_text")),
                    replace_all=bool(args.get("replace_all", False)),
                )
            return f"error: unknown workspace tool {name!r}"
        except TaskError as exc:
            return f"error: {exc}"
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            return f"error: {type(exc).__name__}: {exc}"


async def handle_ws_session(
    ws: Any,
    handler: Callable[[Session], Awaitable[str | None]],
    *,
    active_sessions: set[Session] | None = None,
) -> None:
    """Runs one evaluator WebSocket connection from `task` through `done`."""
    try:
        raw_first = await ws.recv()
        task = json.loads(raw_first)
    except ConnectionClosed:
        return
    except ValueError:
        task = None

    if (
        not isinstance(task, dict)
        or task.get("type") != "task"
        or not isinstance(task.get("instruction"), str)
    ):
        with contextlib.suppress(ConnectionClosed):
            await ws.send(
                encode_frame(
                    {"type": "error", "message": "expected a task message first"}
                )
            )
        return

    session = Session(ws, task)
    if active_sessions is not None:
        active_sessions.add(session)

    reader = asyncio.create_task(session._read_loop())  # noqa: SLF001
    work = asyncio.create_task(handler(session))
    stop = asyncio.create_task(session.cancelled.wait())

    try:
        done, _ = await asyncio.wait(
            {work, stop}, return_when=asyncio.FIRST_COMPLETED
        )
        if work in done and not work.cancelled():
            exc = work.exception()
            if exc is None:
                answer = work.result()
                chosen = (
                    session.verified_final_message
                    or (answer if isinstance(answer, str) and answer.strip() else "")
                    or session.draft_final_message
                    or "Task completed."
                )
                await session.send(
                    {
                        "type": "done",
                        "final_message": truncate_final_message(chosen),
                    }
                )
                return
            if not isinstance(exc, (Cancelled, asyncio.CancelledError)):
                print(
                    f"vanguard.protocol_bridge: handler error: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                best = str(session.effective_final_message)
                if best:
                    await session.log(
                        f"handler error after summary: {type(exc).__name__}: {exc}"[
                            :2000
                        ]
                    )
                    await session.send(
                        {
                            "type": "done",
                            "final_message": truncate_final_message(best),
                        }
                    )
                else:
                    await session.send(
                        {
                            "type": "error",
                            "message": f"{type(exc).__name__}: {exc}"[:2000],
                        }
                    )
                return

        # Cancel / unwind path: strictly bounded within CANCEL_UNWIND_SEC (7.5s < 10s)
        unwind_deadline = time.monotonic() + CANCEL_UNWIND_SEC
        if not work.done():
            grace = max(0.05, min(1.5, unwind_deadline - time.monotonic()))
            await asyncio.wait({work}, timeout=grace)
        if not work.done():
            work.cancel()
            rem = max(0.05, unwind_deadline - time.monotonic())
            await asyncio.wait({work}, timeout=rem)

        answer = (
            work.result()
            if work.done() and not work.cancelled() and work.exception() is None
            else None
        )
        final_text = (
            session.verified_final_message
            or (answer if isinstance(answer, str) and answer.strip() else "")
            or session.draft_final_message
            or "(stopped: task cancelled before completion)"
        )
        await session.send(
            {
                "type": "done",
                "final_message": truncate_final_message(final_text),
            }
        )
    except ConnectionClosed:
        pass
    finally:
        if active_sessions is not None:
            active_sessions.discard(session)
        for task_obj in (work, stop, reader):
            if not task_obj.done():
                task_obj.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.gather(work, stop, reader, return_exceptions=True)


async def serve_forever(
    handler: Callable[[Session], Awaitable[str | None]],
    *,
    host: str = "0.0.0.0",
    port: int | None = None,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Runs the PLEBench WebSocket server until `stop_event` or SIGTERM/SIGINT."""
    listen_port = int(
        port if port is not None else os.environ.get("PORT", "8765")
    )
    shutdown = stop_event or asyncio.Event()
    active_sessions: set[Session] = set()
    active_conn_tasks: set[asyncio.Task[None]] = set()
    loop = asyncio.get_running_loop()
    restores: list[tuple[int, Any]] = []

    def _trigger_shutdown() -> None:
        shutdown.set()
        for sess in list(active_sessions):
            sess.cancel_reason = "server_shutdown"
            sess.cancelled.set()

    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        installed = False
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, _trigger_shutdown)
            installed = True
        if not installed:
            with contextlib.suppress(ValueError, OSError):
                prev = signal.getsignal(sig)
                signal.signal(
                    sig,
                    lambda _s, _f: loop.call_soon_threadsafe(_trigger_shutdown),
                )
                restores.append((sig, prev))

    async def _on_connect(ws: Any) -> None:
        t = asyncio.current_task()
        if t is not None:
            active_conn_tasks.add(t)
        try:
            await handle_ws_session(
                ws, handler, active_sessions=active_sessions
            )
        finally:
            if t is not None:
                active_conn_tasks.discard(t)

    try:
        async with _ws_serve(
            _on_connect,
            host,
            listen_port,
            max_size=MAX_FRAME_BYTES,
            ping_interval=None,
        ):
            print(f"listening on {host}:{listen_port}", flush=True)
            await shutdown.wait()
            if active_conn_tasks:
                await asyncio.wait(
                    active_conn_tasks, timeout=CANCEL_UNWIND_SEC + 0.5
                )
    finally:
        for sig_name in ("SIGTERM", "SIGINT"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                    loop.remove_signal_handler(sig)
        for sig, prev in restores:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, prev)


def run_server(
    handler: Callable[[Session], Awaitable[str | None]],
    *,
    host: str = "0.0.0.0",
    port: int | None = None,
) -> None:
    """Entrypoint starting the async WebSocket server with graceful shutdown."""
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve_forever(handler, host=host, port=port))
