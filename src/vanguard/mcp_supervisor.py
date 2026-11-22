# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Resilient Streamable-HTTP MCPClient and Archipelago Catalog MCPSupervisor.

Fixes every upstream `taskbridge.py` and `custom-openai` MCP vulnerability:
- Checks `reply["status"] >= 400` BEFORE `if notify: return None`!
- Checks `answer.get("error") is not None` (never tripping on `"error": null`).
- Tracks `seen_cursors` in `list_tools()` to prevent infinite pagination loops.
- Preserves exact MCP server URLs (including trailing `/`).
- Auto-reconnects on HTTP 400/404/410/502/503/504 by clearing stale
  `Mcp-Session-Id`, re-running `initialize()`, and retrying once.
- Supports Direct Mode (`<= 64` tools and `<= 32,000` JSON chars) and
  Archipelago Catalog Mode (264+ tools compressed into ~300-token app-prefix
  summary + word-boundary `mcp_search` + multimodal/`structuredContent`
  `mcp_call` + `mutation_log`).
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass
import itertools
import json
import re
import time
from typing import Any

from .model_client import sanitize_tool_schemas
from .protocol_bridge import Session, TaskError, positive_int, sanitize_utf8

DIRECT_MAX_TOOLS = 64
DIRECT_MAX_SCHEMA_CHARS = 32_000
SEARCH_MAX_CHARS = 25_000
CALL_MAX_TEXT_CHARS = 35_000
MAX_INLINE_IMAGE_B64 = 7_000_000

RECONNECT_HTTP_STATUSES = frozenset({400, 404, 410, 502, 503, 504})

READ_ONLY_VERBS = frozenset(
    {
        "get",
        "list",
        "read",
        "search",
        "find",
        "query",
        "fetch",
        "view",
        "show",
        "inspect",
        "describe",
        "count",
        "check",
        "status",
        "ping",
        "lookup",
        "whois",
        "browse",
        "head",
        "stat",
        "exists",
        "diff",
    }
)
MUTATING_VERBS = frozenset(
    {
        "create",
        "add",
        "insert",
        "update",
        "edit",
        "patch",
        "modify",
        "set",
        "write",
        "put",
        "post",
        "send",
        "reply",
        "forward",
        "delete",
        "remove",
        "drop",
        "close",
        "reopen",
        "assign",
        "move",
        "copy",
        "rename",
        "upload",
        "submit",
        "approve",
        "reject",
        "cancel",
        "archive",
        "mark",
        "schedule",
        "book",
        "invite",
        "publish",
        "commit",
        "push",
        "execute",
        "run",
    }
)


class MCPError(RuntimeError):
    """Raised when an MCP server returns an HTTP or JSON-RPC failure."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class MCPClient:
    """Streamable-HTTP JSON-RPC 2.0 MCP client with automatic session recovery."""

    PROTOCOL_VERSION = "2025-06-18"

    def __init__(
        self,
        session: Session,
        url: str,
        *,
        name: str = "mcp",
        client_name: str = "ple-vanguard",
        timeout_sec: int = 300,
    ) -> None:
        self.session = session
        self.url = url  # Exact URL preserved (never strip trailing '/')
        self.name = name
        self.client_name = client_name
        self.timeout_sec = timeout_sec
        self.headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self._ids = itertools.count(1)
        self._initialized = False

    def _clear_session_id(self) -> None:
        for key in [k for k in self.headers if k.lower() == "mcp-session-id"]:
            self.headers.pop(key, None)
        self._initialized = False

    async def rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        notify: bool = False,
    ) -> dict[str, Any] | None:
        """Sends a JSON-RPC request or notification and validates HTTP status first."""
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
            **({"params": params} if params is not None else {}),
        }
        if not notify:
            payload["id"] = next(self._ids)

        reply = await self.session.http(
            self.url,
            method="POST",
            headers=dict(self.headers),
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout_sec=self.timeout_sec,
        )
        if reply.get("truncated"):
            raise MCPError(
                f"{method}: MCP response exceeded 10 MB protocol limit"
            )

        for k, v in (reply.get("headers") or {}).items():
            if k.lower() == "mcp-session-id" and isinstance(v, str) and v:
                self.headers["Mcp-Session-Id"] = v

        status = int(reply.get("status", 0))
        body_text = (reply.get("body") or b"").decode("utf-8", "replace")
        # CRITICAL: Check HTTP >= 400 BEFORE `if notify: return None`!
        if status >= 400:
            raise MCPError(
                f"{method}: HTTP {status}: {body_text[:400]!r}",
                status_code=status,
            )
        if notify:
            return None

        for answer in self.parse_messages(body_text):
            if answer.get("id") == payload["id"]:
                # CRITICAL: Only fail when `error` is non-None (`"error": null` is valid!)
                if answer.get("error") is not None:
                    raise MCPError(f"{method}: {answer['error']}")
                res = answer.get("result")
                return res if isinstance(res, dict) else {}

        raise MCPError(f"{method}: no matching JSON-RPC response in {body_text[:300]!r}")

    @staticmethod
    def parse_messages(body: str) -> list[dict[str, Any]]:
        """Parses JSON-RPC objects from either raw JSON or SSE (`data:`) payloads."""
        text = body.strip()
        if not text:
            return []
        if text.startswith(("{", "[")):
            chunks = [text]
        else:
            chunks = [
                "\n".join(
                    line[5:].lstrip()
                    for line in block.splitlines()
                    if line.startswith("data:")
                )
                for block in re.split(r"\r?\n\r?\n", text)
            ]
        found: list[dict[str, Any]] = []
        for chunk in filter(None, chunks):
            try:
                parsed = json.loads(chunk)
            except ValueError:
                continue
            items = parsed if isinstance(parsed, list) else [parsed]
            found.extend(m for m in items if isinstance(m, dict))
        return found

    async def initialize(self) -> dict[str, Any]:
        """Executes the MCP `initialize` + `notifications/initialized` handshake."""
        result = await self.rpc(
            "initialize",
            {
                "protocolVersion": self.PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": self.client_name, "version": "1.0.0"},
            },
        )
        assert result is not None
        proto_ver = result.get("protocolVersion")
        self.headers["MCP-Protocol-Version"] = (
            proto_ver
            if isinstance(proto_ver, str) and proto_ver
            else self.PROTOCOL_VERSION
        )
        await self.rpc("notifications/initialized", notify=True)
        self._initialized = True
        return result

    async def list_tools(self, max_pages: int = 200) -> list[dict[str, Any]]:
        """Lists all server tools with duplicate-cursor detection and auto-reconnect."""
        for attempt in range(2):
            try:
                if not self._initialized:
                    await self.initialize()
                tools: list[dict[str, Any]] = []
                seen_cursors: set[str] = set()
                cursor: str | None = None
                for _ in range(max_pages):
                    page = await self.rpc(
                        "tools/list", {"cursor": cursor} if cursor else {}
                    )
                    assert page is not None
                    raw_list = page.get("tools")
                    if isinstance(raw_list, list):
                        for t in raw_list:
                            if (
                                isinstance(t, dict)
                                and isinstance(t.get("name"), str)
                                and t["name"]
                            ):
                                tools.append(
                                    {
                                        **t,
                                        "description": str(t.get("description") or ""),
                                        "inputSchema": (
                                            dict(t["inputSchema"])
                                            if isinstance(t.get("inputSchema"), dict)
                                            else {"type": "object", "properties": {}}
                                        ),
                                    }
                                )
                    next_cursor = page.get("nextCursor")
                    if not isinstance(next_cursor, str) or not next_cursor:
                        break
                    if next_cursor in seen_cursors:
                        break
                    seen_cursors.add(next_cursor)
                    cursor = next_cursor
                return tools
            except MCPError as exc:
                if attempt == 0 and exc.status_code in RECONNECT_HTTP_STATUSES:
                    self._clear_session_id()
                    await self.initialize()
                    continue
                raise
        return []

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Invokes `tools/call` with automatic stale-session re-initialization."""
        for attempt in range(2):
            try:
                if not self._initialized:
                    await self.initialize()
                res = await self.rpc(
                    "tools/call", {"name": name, "arguments": arguments}
                )
                return res if isinstance(res, dict) else {}
            except MCPError as exc:
                if attempt == 0 and exc.status_code in RECONNECT_HTTP_STATUSES:
                    self._clear_session_id()
                    await self.initialize()
                    continue
                raise
        return {}


def _extract_app_prefix(raw_tool_name: str) -> str:
    parts = [p for p in re.split(r"[_.\-/]+", raw_tool_name.lower()) if p]
    if len(parts) >= 2:
        return parts[0]
    return parts[0] if parts else "general"


def _is_read_only_tool(raw_name: str, tool_def: dict[str, Any]) -> bool:
    annotations = tool_def.get("annotations")
    if isinstance(annotations, dict):
        if annotations.get("destructiveHint") is True:
            return False
        if isinstance(annotations.get("readOnlyHint"), bool):
            return annotations["readOnlyHint"]
    tokens = {t for t in re.split(r"[^a-z0-9]+", raw_name.lower()) if t}
    if tokens & MUTATING_VERBS:
        return False
    if tokens & READ_ONLY_VERBS:
        return True
    return False


def _sanitize_input_schema(schema: Any) -> dict[str, Any]:
    if isinstance(schema, dict):
        cleaned = {
            k: copy.deepcopy(v) for k, v in schema.items() if k != "$schema"
        }
    else:
        cleaned = {}
    cleaned["type"] = "object"
    if not isinstance(cleaned.get("properties"), dict):
        cleaned["properties"] = {}
    if "required" in cleaned and not isinstance(cleaned["required"], list):
        cleaned.pop("required", None)
    return cleaned


def _compact_deep_schema(node: Any, *, depth: int = 0, max_desc: int = 120) -> Any:
    """Recursively shrinks verbose nested descriptions and giant enums inside a schema."""
    if depth > 6:
        if isinstance(node, dict) and "type" in node:
            return {"type": node["type"]}
        return {}
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "$schema":
                continue
            if k == "description" and isinstance(v, str):
                out[k] = v[:max_desc] + ("..." if len(v) > max_desc else "")
            elif k == "enum" and isinstance(v, list) and len(v) > 20:
                out[k] = v[:20]
                out["x_enum_truncated_total"] = len(v)
            elif k in ("examples", "default") and len(json.dumps(v, ensure_ascii=False)) > 200:
                continue
            else:
                out[k] = _compact_deep_schema(v, depth=depth + 1, max_desc=max_desc)
        return out
    if isinstance(node, list):
        return [
            _compact_deep_schema(item, depth=depth + 1, max_desc=max_desc)
            for item in node[:25]
        ]
    return node


def _format_single_tool_entry(
    qual_name: str,
    entry: "_ToolRecord",
    *,
    max_chars: int = 20_000,
) -> str:
    """Formats one tool's sanitized schema safely within `max_chars` (even for 80k schemas)."""
    desc = (entry.description or entry.raw_name).strip()
    short_desc = desc[:500] + ("..." if len(desc) > 500 else "")
    schema = _sanitize_input_schema(entry.input_schema)
    schema_json = json.dumps(schema, ensure_ascii=False)

    header = f"### {qual_name} (server={entry.server_name}, raw={entry.raw_name})\n{short_desc}\nparameters: "
    budget = max(500, max_chars - len(header) - 80)

    if len(schema_json) > budget:
        compacted = _compact_deep_schema(schema, max_desc=80)
        schema_json = json.dumps(compacted, ensure_ascii=False)

    if len(schema_json) > budget:
        # Keep required properties first, then fit remaining property names
        props = schema.get("properties") or {}
        req_list = [r for r in (schema.get("required") or []) if isinstance(r, str)]
        req_set = set(req_list)
        slim_props: dict[str, Any] = {}
        ordered_keys = req_list + [k for k in props if k not in req_set]
        for pk in ordered_keys:
            if pk not in props:
                continue
            p_val = props[pk]
            slim_p = (
                {"type": p_val.get("type", "any")}
                if isinstance(p_val, dict)
                else {}
            )
            candidate = {
                "type": "object",
                "properties": {**slim_props, pk: slim_p},
                "required": req_list,
                "x_total_properties": len(props),
            }
            cand_json = json.dumps(candidate, ensure_ascii=False)
            if len(cand_json) > budget and slim_props:
                break
            slim_props[pk] = slim_p
        slim_schema = {
            "type": "object",
            "properties": slim_props,
            "required": req_list,
            "x_schema_clipped": True,
            "x_total_properties": len(props),
        }
        schema_json = json.dumps(slim_schema, ensure_ascii=False)

    if len(schema_json) > budget:
        schema_json = schema_json[: budget - 32] + "...[schema clipped]"

    return header + schema_json


@dataclass
class _ToolRecord:
    qual_name: str
    server_name: str
    raw_name: str
    app_prefix: str
    description: str
    input_schema: dict[str, Any]
    read_only: bool
    client: MCPClient


class MCPSupervisor:
    """Supervises task MCP servers in Direct Mode or Archipelago Catalog Mode."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.clients: dict[str, MCPClient] = {}
        self.tools: dict[str, _ToolRecord] = {}
        self._unprefixed_index: dict[str, list[str]] = {}
        self.catalog_mode: bool = False
        self.mutation_log: list[dict[str, Any]] = []
        self._direct_openai_tools: list[dict[str, Any]] = []

    @property
    def has_tools(self) -> bool:
        return bool(self.tools)

    async def start_all(
        self, retries: int = 3, base_backoff: float = 0.25
    ) -> None:
        """Connects to all configured MCP servers with retries and determines mode."""
        self.clients.clear()
        self.tools.clear()
        self._unprefixed_index.clear()
        self._direct_openai_tools = []
        self.catalog_mode = False

        max_attempts = max(1, int(retries))
        for spec in self.session.mcp_servers:
            srv_name = str(spec.get("name") or "mcp")
            srv_url = str(spec.get("url") or "")
            if not srv_url:
                continue
            client = MCPClient(self.session, srv_url, name=srv_name)
            self.clients[srv_name] = client

            discovered: list[dict[str, Any]] | None = None
            last_exc: Exception | None = None
            for attempt in range(max_attempts):
                try:
                    await client.initialize()
                    discovered = await client.list_tools()
                    break
                except (MCPError, TaskError, ValueError, OSError) as exc:
                    last_exc = exc
                    client._clear_session_id()  # noqa: SLF001
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(base_backoff * (2**attempt))

            if discovered is None:
                await self.session.log(
                    f"MCP server {srv_name!r} failed startup after {max_attempts} tries: {last_exc}"
                )
                continue

            for t in discovered:
                raw_name = t["name"]
                safe_qual = re.sub(
                    r"[^A-Za-z0-9_-]", "_", f"{srv_name}__{raw_name}"
                )[:64]
                if safe_qual.lower() == "web_search":
                    safe_qual = "mcp_web_search"
                base = safe_qual
                n = 2
                while safe_qual in self.tools:
                    suffix = f"_{n}"
                    safe_qual = f"{base[: 64 - len(suffix)]}{suffix}"
                    n += 1

                rec = _ToolRecord(
                    qual_name=safe_qual,
                    server_name=srv_name,
                    raw_name=raw_name,
                    app_prefix=_extract_app_prefix(raw_name),
                    description=str(t.get("description") or ""),
                    input_schema=_sanitize_input_schema(t.get("inputSchema")),
                    read_only=_is_read_only_tool(raw_name, t),
                    client=client,
                )
                self.tools[safe_qual] = rec
                self._unprefixed_index.setdefault(raw_name.lower(), []).append(
                    safe_qual
                )

            await self.session.log(
                f"MCP server {srv_name!r}: connected ({len(discovered)} tools)"
            )

        if not self.tools:
            return

        candidate_direct = sanitize_tool_schemas(
            [
                {
                    "type": "function",
                    "function": {
                        "name": qname,
                        "description": (rec.description or rec.raw_name)[:1024],
                        "parameters": rec.input_schema,
                    },
                }
                for qname, rec in sorted(self.tools.items())
            ]
        )
        direct_chars = len(json.dumps(candidate_direct, ensure_ascii=False))
        if (
            len(candidate_direct) <= DIRECT_MAX_TOOLS
            and direct_chars <= DIRECT_MAX_SCHEMA_CHARS
        ):
            self.catalog_mode = False
            self._direct_openai_tools = candidate_direct
        else:
            self.catalog_mode = True
            self._direct_openai_tools = []

    def get_openai_tools(self) -> list[dict[str, Any]]:
        """Returns either Direct Mode function tools or Catalog Mode `mcp_search`/`mcp_call`."""
        if not self.tools:
            return []
        if not self.catalog_mode:
            return copy.deepcopy(self._direct_openai_tools)
        return [
            {
                "type": "function",
                "function": {
                    "name": "mcp_search",
                    "description": (
                        "Search task MCP tools by app namespace, tool name, or "
                        "keywords and inspect their JSON parameter schemas."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "App prefix (e.g. 'mail', 'tracker'), tool name, or keywords.",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Max tools to display (default 15).",
                            },
                            "offset": {
                                "type": "integer",
                                "description": "0-based result offset for pagination (default 0).",
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "mcp_call",
                    "description": (
                        "Invoke a task MCP tool by '<server>__<tool>' (or "
                        "unambiguous '<tool>') with a JSON object of arguments."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "tool": {
                                "type": "string",
                                "description": "Tool identifier (<server>__<tool> or unambiguous <tool>).",
                            },
                            "arguments": {
                                "type": "object",
                                "description": "JSON object of tool input arguments.",
                            },
                        },
                        "required": ["tool", "arguments"],
                    },
                },
            },
        ]

    def distinct_app_prefixes(self) -> list[str]:
        """Returns sorted distinct `<app_prefix>` categories across all connected MCP tools."""
        return sorted({rec.app_prefix for rec in self.tools.values() if rec.app_prefix})

    def resolve_tool_prefix(
        self, name: str, args: dict[str, Any] | None = None
    ) -> str | None:
        """Resolves the `<app_prefix>` of an invoked MCP tool (`mcp_call` or Direct Mode)."""
        if name in ("mcp_search", "mcp_find"):
            return None
        target = (
            str((args or {}).get("tool") or "")
            if name == "mcp_call"
            else name
        )
        rec, _ = self._resolve_tool(target)
        return rec.app_prefix if rec is not None else None

    def directory_summary(self) -> str:
        """Builds a compact ~300-token summary grouped by `<server>` and `<app_prefix>`."""
        if not self.tools:
            return ""
        by_server: dict[str, dict[str, list[_ToolRecord]]] = {}
        for rec in self.tools.values():
            by_server.setdefault(rec.server_name, {}).setdefault(
                rec.app_prefix, []
            ).append(rec)

        lines: list[str] = [
            f"[Task MCP Tool Directory: {len(self.tools)} tools across {len(by_server)} server(s)]"
        ]
        for srv in sorted(by_server):
            groups = by_server[srv]
            srv_total = sum(len(v) for v in groups.values())
            lines.append(f"Server `{srv}` ({srv_total} tools):")
            sorted_prefixes = sorted(
                groups.items(), key=lambda kv: (-len(kv[1]), kv[0])
            )
            for prefix, recs in sorted_prefixes[:24]:
                samples = [r.raw_name for r in sorted(recs, key=lambda r: r.raw_name)[:3]]
                more = f", +{len(recs) - len(samples)} more" if len(recs) > len(samples) else ""
                lines.append(
                    f"  - {prefix} ({len(recs)}): {', '.join(samples)}{more}"
                )
            if len(sorted_prefixes) > 24:
                rem_groups = len(sorted_prefixes) - 24
                lines.append(f"  - ... (+{rem_groups} additional prefixes)")

        if self.catalog_mode:
            lines.append(
                "Call `mcp_search(query='<prefix or keyword>', limit=15, offset=0)` "
                "to inspect full parameter schemas, then `mcp_call(tool='<server>__<tool>', arguments={...})`."
            )
        return "\n".join(lines)

    def mcp_search(self, query: str, limit: int = 15, offset: int = 0) -> str:
        """Searches MCP tools with word-boundary + exact unprefixed scoring under 25k chars."""
        if not self.tools:
            return "Showing 0-0 of 0 matching tools (no MCP servers active)."

        q_raw = (query or "").strip()
        q_low = q_raw.lower()
        tokens = [t for t in re.split(r"[^a-z0-9]+", q_low) if t]

        scored: list[tuple[int, str, _ToolRecord]] = []
        if q_raw in ("", "*"):
            for qname, rec in sorted(self.tools.items()):
                scored.append((1, qname, rec))
        else:
            wb_patterns = [
                (tok, re.compile(rf"\b{re.escape(tok)}\b")) for tok in tokens
            ]
            prefix_patterns = [
                (tok, re.compile(rf"\b{re.escape(tok)}"))
                for tok in tokens
                if len(tok) >= 3
            ]
            for qname, rec in self.tools.items():
                score = 0
                ql_qual = qname.lower()
                ql_raw = rec.raw_name.lower()

                if q_low == ql_qual:
                    score += 1000
                elif q_low == ql_raw:
                    score += 900
                if q_low == rec.app_prefix:
                    score += 250

                name_words = {
                    w
                    for w in re.split(
                        r"[^a-z0-9]+", f"{rec.server_name} {ql_raw}"
                    )
                    if w
                }
                prop_names = " ".join((rec.input_schema.get("properties") or {}).keys()).lower()
                searchable_body = f"{rec.description.lower()} {prop_names}"

                for tok, pat in wb_patterns:
                    if tok in name_words:
                        score += 55
                    if pat.search(searchable_body):
                        score += 15

                for tok, ppat in prefix_patterns:
                    if any(w.startswith(tok) and w != tok for w in name_words):
                        score += 22
                    elif ppat.search(searchable_body):
                        score += 6

                if score > 0:
                    scored.append((score, qname, rec))

            scored.sort(key=lambda item: (-item[0], item[1]))

        total = len(scored)
        if total == 0:
            summary = self.directory_summary()
            msg = (
                f"Showing 0-0 of 0 matching tools for query {q_raw!r}.\n"
                f"{summary}"
            )
            return msg[: SEARCH_MAX_CHARS - 100]

        safe_offset = max(0, int(offset) if isinstance(offset, (int, float)) and not isinstance(offset, bool) else 0)
        safe_limit = positive_int(limit, 15, 50)
        if safe_offset >= total:
            return (
                f"Showing 0-0 of {total} matching tools "
                f"(offset {safe_offset} is past total {total})."
            )

        page_slice = scored[safe_offset : safe_offset + safe_limit]
        max_body_budget = SEARCH_MAX_CHARS - 450

        blocks: list[str] = []
        used = 0
        for idx, (_sc, qname, rec) in enumerate(page_slice):
            per_tool_cap = max_body_budget if idx == 0 else min(18_000, max_body_budget - used)
            if per_tool_cap < 300 and blocks:
                break
            formatted = _format_single_tool_entry(
                qname, rec, max_chars=max(600, per_tool_cap)
            )
            sep_len = 2 if blocks else 0
            if blocks and used + sep_len + len(formatted) > max_body_budget:
                break
            blocks.append(formatted)
            used += sep_len + len(formatted)

        start_num = safe_offset + 1
        end_num = safe_offset + len(blocks)
        header = f"Showing {start_num}-{end_num} of {total} matching tools for {q_raw or '*'!r}:\n\n"
        footer = (
            f"\n\n[More tools match: call mcp_search(query={q_raw!r}, limit={safe_limit}, offset={end_num})]"
            if end_num < total
            else ""
        )
        combined = header + "\n\n".join(blocks) + footer
        if len(combined) >= SEARCH_MAX_CHARS:
            combined = combined[: SEARCH_MAX_CHARS - 40] + "\n...[search output clipped]"
        return combined

    def _resolve_tool(self, tool_identifier: str) -> tuple[_ToolRecord | None, str | None]:
        clean = (tool_identifier or "").strip()
        if not clean:
            return None, "error: tool name must be a non-empty string"
        if clean in self.tools:
            return self.tools[clean], None

        norm_qual = re.sub(r"[^A-Za-z0-9_-]", "_", clean)[:64]
        if norm_qual in self.tools:
            return self.tools[norm_qual], None

        # Support `<server>/<tool>` or `<server>.<tool>`
        for sep in ("/", ".", ":"):
            if sep in clean:
                srv_part, _, rest = clean.partition(sep)
                alt = re.sub(r"[^A-Za-z0-9_-]", "_", f"{srv_part}__{rest}")[:64]
                if alt in self.tools:
                    return self.tools[alt], None

        matches = self._unprefixed_index.get(clean.lower(), [])
        if len(matches) == 1:
            return self.tools[matches[0]], None
        if len(matches) > 1:
            return (
                None,
                f"error: tool {clean!r} is ambiguous across servers: "
                f"{', '.join(sorted(matches))}. Specify <server>__<tool>.",
            )
        return (
            None,
            f"error: unknown MCP tool {clean!r}. Use mcp_search to discover valid tool names.",
        )

    async def mcp_call(
        self, tool: str, arguments: Any = None
    ) -> str | list[dict[str, Any]]:
        """Calls an MCP tool, preserving text + `structuredContent` + images, and logs mutations."""
        rec, err = self._resolve_tool(tool)
        if err or rec is None:
            return err or f"error: unknown MCP tool {tool!r}"

        if arguments is None:
            args_dict: dict[str, Any] = {}
        elif isinstance(arguments, dict):
            args_dict = arguments
        else:
            return (
                "error: arguments must be a JSON object (dict), got "
                f"{type(arguments).__name__}"
            )

        try:
            result = await rec.client.call_tool(rec.raw_name, args_dict)
        except (MCPError, TaskError) as exc:
            return f"error: {exc}"

        is_error = bool(result.get("isError"))
        if not is_error and not rec.read_only:
            self.mutation_log.append(
                {
                    "tool": rec.qual_name,
                    "server": rec.server_name,
                    "raw_tool": rec.raw_name,
                    "arguments": copy.deepcopy(args_dict),
                    "timestamp": time.monotonic(),
                }
            )

        text_parts: list[str] = []
        image_blocks: list[dict[str, Any]] = []

        raw_content = result.get("content")
        if isinstance(raw_content, list):
            for item in raw_content:
                if not isinstance(item, dict):
                    continue
                kind = item.get("type")
                if kind == "text":
                    txt = str(item.get("text") or "")
                    if txt:
                        text_parts.append(sanitize_utf8(txt))
                elif kind == "image":
                    b64 = item.get("data")
                    mime = str(
                        item.get("mimeType") or item.get("mime_type") or "image/png"
                    )
                    if (
                        isinstance(b64, str)
                        and b64
                        and mime.startswith("image/")
                        and len(b64) <= MAX_INLINE_IMAGE_B64
                    ):
                        image_blocks.append(
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime};base64,{b64}"},
                            }
                        )
                    else:
                        text_parts.append(
                            f"[image block ({mime}) omitted: invalid or exceeds inline cap]"
                        )
                elif kind in ("resource", "resource_link"):
                    payload = item.get("resource") if kind == "resource" else item
                    text_parts.append(
                        json.dumps(payload, ensure_ascii=False)[:CALL_MAX_TEXT_CHARS]
                    )
                else:
                    text_parts.append(
                        f"[{kind or 'unknown'} content: {json.dumps(item, ensure_ascii=False)[:1000]}]"
                    )

        # Preserve `structuredContent` EVEN ALONGSIDE text!
        structured = result.get("structuredContent")
        if structured is not None:
            sc_text = json.dumps(structured, ensure_ascii=False)
            joined_so_far = "\n".join(text_parts).strip()
            if sc_text.strip() != joined_so_far:
                text_parts.append(f"[structuredContent]\n{sc_text}")

        body = "\n".join(text_parts) if text_parts else "(no text content)"
        if len(body) > CALL_MAX_TEXT_CHARS:
            head_n = CALL_MAX_TEXT_CHARS * 2 // 3
            tail_n = CALL_MAX_TEXT_CHARS - head_n
            body = (
                f"{body[:head_n]}\n"
                f"[... {len(body) - CALL_MAX_TEXT_CHARS} chars clipped ...]\n"
                f"{body[-tail_n:]}"
            )
        if is_error:
            body = f"error: {body}"

        if image_blocks:
            return [{"type": "text", "text": body}, *image_blocks]
        return body

    def owns_tool(self, name: str) -> bool:
        """Returns True if `name` is handled by `MCPSupervisor`."""
        return name in ("mcp_search", "mcp_find", "mcp_call") or name in self.tools

    async def execute_tool(
        self, name: str, args: dict[str, Any]
    ) -> str | list[dict[str, Any]]:
        """Executes `mcp_search`, `mcp_call`, or a Direct Mode `<server>__<tool>`."""
        if name in ("mcp_search", "mcp_find"):
            return self.mcp_search(
                query=str(args.get("query") or ""),
                limit=args.get("limit", 15),
                offset=args.get("offset", 0),
            )
        if name == "mcp_call":
            return await self.mcp_call(
                tool=str(args.get("tool") or ""),
                arguments=args.get("arguments"),
            )
        if name in self.tools:
            return await self.mcp_call(tool=name, arguments=args)
        return f"error: unknown MCP tool {name!r}"
