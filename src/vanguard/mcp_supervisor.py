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
from dataclasses import dataclass, field
import itertools
import json
import math
import os
import re
import time
from typing import Any

from .mcp_router import (
    DEFAULT_STATIC_ROUTER_MAX_DIRECT_TOOLS,
    DEFAULT_STATIC_ROUTER_MAX_SCHEMA_CHARS,
    MCPStateSnapshotDiffer,
    execute_mcp_batch_calls,
)
from .model_client import coerce_tool_args, sanitize_tool_schemas
from .protocol_bridge import Session, TaskError, positive_int, sanitize_utf8

DIRECT_MAX_TOOLS = DEFAULT_STATIC_ROUTER_MAX_DIRECT_TOOLS
DIRECT_MAX_SCHEMA_CHARS = DEFAULT_STATIC_ROUTER_MAX_SCHEMA_CHARS
SEARCH_MAX_CHARS = 25_000
CALL_MAX_TEXT_CHARS = 35_000
RESOURCE_RAW_MAX_CHARS = 2_000_000
MAX_INLINE_IMAGE_B64 = 7_000_000
DEFAULT_MCP_LOG_DIR = "/tmp/_vanguard/logs"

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
        "whoami",
        "health",
        "browse",
        "filter",
        "download",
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
        "open",
        "close",
        "reopen",
        "assign",
        "transition",
        "upsert",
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
ALL_CRUD_VERBS = READ_ONLY_VERBS | MUTATING_VERBS
SHALLOW_META_VERBS = frozenset({"ping", "health", "status", "whoami", "whois"})
LIST_QUERY_VERBS = frozenset({"list", "search", "find", "query", "browse", "filter"})
DETAIL_READ_VERBS = frozenset(
    {
        "get",
        "read",
        "fetch",
        "view",
        "show",
        "inspect",
        "describe",
        "count",
        "check",
        "lookup",
        "download",
        "head",
        "stat",
        "exists",
        "diff",
    }
)
GENERIC_GATEWAY_SERVERS = frozenset(
    {"world", "apps", "mcp", "server", "default", "gateway", "hub"}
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


def _tokenize_tool_name(raw_tool_name: str) -> list[str]:
    camel = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw_tool_name or "").lower()
    return [p for p in re.split(r"[^a-z0-9]+", camel) if p]


def _singularize_stem(word: str) -> str:
    w = (word or "").strip().lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("sses", "shes", "ches", "xes", "zes")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is", "status")):
        return w[:-1]
    return w


def _extract_app_prefix(raw_tool_name: str, server_name: str = "") -> str:
    """Extracts verb-stripped domain prefix so `list_issues`/`send_email` never fragment into verbs."""
    toks = _tokenize_tool_name(raw_tool_name)
    srv_clean = re.sub(r"[^a-z0-9_-]", "", (server_name or "").lower())
    if not toks:
        return srv_clean or "general"
    if len(toks) >= 2 and toks[0] not in ALL_CRUD_VERBS:
        return toks[0]
    if srv_clean and srv_clean not in GENERIC_GATEWAY_SERVERS:
        return srv_clean
    rem = list(toks)
    while rem and rem[0] in ALL_CRUD_VERBS:
        rem.pop(0)
    if rem:
        return _singularize_stem(rem[0])
    return srv_clean or toks[0]


def _cluster_server_domains(
    srv_name: str,
    raw_names: list[str],
    *,
    multi_server_topology: bool,
) -> dict[str, str]:
    """Assigns topology-aware domain labels to all tools on `srv_name` without hardcoding app names."""
    srv_clean = re.sub(r"[^a-z0-9_-]", "", (srv_name or "mcp").lower()) or "mcp"
    non_verb_First: dict[str, str] = {}
    prefix_counts: dict[str, int] = {}
    for rname in raw_names:
        toks = _tokenize_tool_name(rname)
        if len(toks) >= 2 and toks[0] not in ALL_CRUD_VERBS:
            non_verb_First[rname] = toks[0]
            prefix_counts[toks[0]] = prefix_counts.get(toks[0], 0) + 1

    is_generic_gateway = srv_clean in GENERIC_GATEWAY_SERVERS
    has_multi_app_prefixes = (
        len([p for p, c in prefix_counts.items() if c >= 2]) >= 2
        or (is_generic_gateway and len(prefix_counts) >= 1)
    )

    if (multi_server_topology or not is_generic_gateway) and not has_multi_app_prefixes:
        return {rname: srv_clean for rname in raw_names}

    assigned: dict[str, str] = {}
    known_prefixes = set(prefix_counts)
    for rname in raw_names:
        if rname in non_verb_First:
            assigned[rname] = non_verb_First[rname]
            continue
        toks = _tokenize_tool_name(rname)
        rem = [t for t in toks if t not in ALL_CRUD_VERBS]
        matched_existing = next(
            (
                p
                for t in rem
                for p in sorted(known_prefixes)
                if _singularize_stem(t) == _singularize_stem(p)
                or (len(p) >= 4 and p in _singularize_stem(t))
            ),
            None,
        )
        if matched_existing:
            assigned[rname] = matched_existing
        elif not is_generic_gateway:
            assigned[rname] = srv_clean
        elif rem:
            assigned[rname] = _singularize_stem(rem[0])
        else:
            assigned[rname] = srv_clean
    return assigned


def _is_read_only_tool(raw_name: str, tool_def: dict[str, Any]) -> bool:
    annotations = tool_def.get("annotations")
    if isinstance(annotations, dict):
        if annotations.get("destructiveHint") is True:
            return False
        if isinstance(annotations.get("readOnlyHint"), bool):
            return annotations["readOnlyHint"]
    toks = _tokenize_tool_name(raw_name)
    for tok in toks:
        if tok in READ_ONLY_VERBS:
            return True
        if tok in MUTATING_VERBS:
            return False
    return False


def _classify_tool_op_kind(
    raw_name: str, input_schema: dict[str, Any], read_only: bool
) -> str:
    """Classifies an MCP tool into `'meta'`, `'list'`, `'detail'`, or `'write'`."""
    if not read_only:
        return "write"
    toks = _tokenize_tool_name(raw_name)
    req = input_schema.get("required") or []
    verb = next((t for t in toks if t in ALL_CRUD_VERBS), toks[0] if toks else "")
    if verb in SHALLOW_META_VERBS or (
        raw_name.lower() in {"get_me", "get_profile", "whoami"} and not req
    ):
        return "meta"
    if verb in LIST_QUERY_VERBS:
        return "list"
    if verb in DETAIL_READ_VERBS:
        if (
            verb in {"get", "read", "fetch"}
            and not req
            and toks
            and toks[-1].endswith("s")
            and not toks[-1].endswith(("status", "details", "stats"))
        ):
            return "list"
        return "detail"
    return "detail" if req else "list"


def _expected_prop_types(prop_schema: Any) -> set[str]:
    if not isinstance(prop_schema, dict):
        return set()
    found: set[str] = set()
    raw_t = prop_schema.get("type")
    if isinstance(raw_t, str):
        found.add(raw_t)
    elif isinstance(raw_t, list):
        found.update(t for t in raw_t if isinstance(t, str))
    for key in ("anyOf", "oneOf"):
        variants = prop_schema.get(key)
        if isinstance(variants, list):
            for v in variants:
                if isinstance(v, dict) and isinstance(v.get("type"), str):
                    found.add(v["type"])
    return found


def _format_compact_schema_hint(schema: dict[str, Any]) -> str:
    props = schema.get("properties") or {}
    if not isinstance(props, dict) or not props:
        return "(no parameters)"
    req_set = {r for r in (schema.get("required") or []) if isinstance(r, str)}
    ordered = [k for k in props if k in req_set] + [
        k for k in props if k not in req_set
    ]
    parts: list[str] = []
    for k in ordered[:20]:
        ps = props.get(k) if isinstance(props.get(k), dict) else {}
        types_set = sorted(t for t in _expected_prop_types(ps) if t != "null")
        t_label = "|".join(types_set) if types_set else str(ps.get("type") or "any")
        enum_vals = ps.get("enum")
        if isinstance(enum_vals, list) and 0 < len(enum_vals) <= 6:
            t_label += "[" + "|".join(str(v) for v in enum_vals) + "]"
        star = "*" if k in req_set else ""
        parts.append(f"{k}:{t_label}{star}")
    if len(ordered) > 20:
        parts.append(f"...+{len(ordered) - 20} more")
    return ", ".join(parts)


def _is_non_empty_list_payload(
    result: dict[str, Any], text_parts: list[str]
) -> bool:
    """Deterministically detects whether a `LIST_QUERY` MCP result returned `>= 1` item."""
    structured = result.get("structuredContent")
    if isinstance(structured, list):
        return len(structured) > 0
    if isinstance(structured, dict):
        list_vals = [v for v in structured.values() if isinstance(v, list)]
        if list_vals:
            return any(len(v) > 0 for v in list_vals)
        for count_key in ("total", "count", "totalCount", "total_count"):
            if isinstance(structured.get(count_key), int):
                return int(structured[count_key]) > 0

    joined = "\n".join(text_parts).strip()
    if not joined or joined == "(no text content)":
        return False
    try:
        parsed = json.loads(joined)
        if isinstance(parsed, list):
            return len(parsed) > 0
        if isinstance(parsed, dict):
            list_vals = [v for v in parsed.values() if isinstance(v, list)]
            if list_vals:
                return any(len(v) > 0 for v in list_vals)
            for count_key in ("total", "count", "totalCount", "total_count"):
                if isinstance(parsed.get(count_key), int):
                    return int(parsed[count_key]) > 0
    except (ValueError, TypeError):
        pass

    low = joined.lower()
    if low in {"[]", "{}", "none", "null"}:
        return False
    if re.search(
        r"\b(?:0\s+(?:items?|results?|messages?|emails?|issues?|tickets?|events?|records?|channels?|rows?)"
        r"|no\s+(?:items?|results?|messages?|emails?|issues?|tickets?|events?|records?|matching))\b",
        low,
    ):
        return False
    return True


def _summarize_mutated_entity(raw_name: str, args_dict: dict[str, Any]) -> str:
    priority_keys = (
        "id",
        "issue_id",
        "case_id",
        "ticket_id",
        "message_id",
        "thread_id",
        "event_id",
        "channel_id",
        "channel",
        "project_id",
        "key",
        "number",
        "slug",
        "path",
        "to",
        "subject",
        "title",
        "name",
    )
    for k in priority_keys:
        if k in args_dict and args_dict[k] not in (None, ""):
            val_s = str(args_dict[k]).strip()
            if val_s:
                return f"{raw_name}({k}={val_s[:40]})"
    for k, v in args_dict.items():
        if isinstance(v, (str, int)) and str(v).strip():
            return f"{raw_name}({k}={str(v).strip()[:32]})"
    return raw_name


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
class NamespaceState:
    """Topological per-namespace read/write state & read-back verification ledger."""

    namespace: str
    read_tools: list[str] = field(default_factory=list)
    list_tools: list[str] = field(default_factory=list)
    detail_tools: list[str] = field(default_factory=list)
    write_tools: list[str] = field(default_factory=list)
    schema_searches: int = 0
    list_calls_ok: int = 0
    non_empty_lists: int = 0
    detail_reads_ok: int = 0
    write_calls_ok: int = 0
    write_errors: int = 0
    last_read_seq: int = 0
    last_write_seq: int = 0
    mutated_entities: list[str] = field(default_factory=list)

    @property
    def is_stateful(self) -> bool:
        return bool(self.write_tools) or (
            bool(self.list_tools) and bool(self.detail_tools)
        )

    @property
    def dirty_unverified(self) -> bool:
        return (
            self.write_calls_ok > 0
            and bool(self.read_tools)
            and self.last_read_seq < self.last_write_seq
        )


def evaluate_pre_completion_gate(
    namespaces_or_supervisor: dict[str, NamespaceState] | "MCPSupervisor",
    register_mcp_items: list[dict[str, Any]] | None = None,
    acknowledged_readonly: set[str] | None = None,
    *,
    include_zero_write_hold: bool = False,
) -> tuple[bool, str]:
    """Deterministic World-MCP pre-completion checklist returning `(ok, markdown_message)`."""
    if isinstance(namespaces_or_supervisor, MCPSupervisor):
        namespaces = namespaces_or_supervisor.namespaces
        ack_ro = (
            acknowledged_readonly
            if acknowledged_readonly is not None
            else namespaces_or_supervisor.acknowledged_readonly
        )
    else:
        namespaces = namespaces_or_supervisor
        ack_ro = acknowledged_readonly or set()

    hard_blocks: list[str] = []
    soft_confirm: list[str] = []
    rows: list[str] = [
        "| Namespace | Tools (R/W) | List/Detail Reads | Writes OK (Err) | Read-Back | Gate Status |",
        "|---|---:|---:|---:|---|---|",
    ]

    for ns_key, st in sorted(namespaces.items()):
        if not st.is_stateful:
            continue
        reads_total = st.list_calls_ok + st.detail_reads_ok
        raw_state = (
            "VERIFIED"
            if (st.write_calls_ok > 0 and not st.dirty_unverified)
            else ("DIRTY_UNREAD" if st.dirty_unverified else "N/A")
        )
        status = "PASS"
        if st.write_errors > 0 and st.write_calls_ok == 0:
            status = "BLOCK: FAILED_WRITE_UNRESOLVED"
            hard_blocks.append(
                f"- [{ns_key}] {st.write_errors} mutating call(s) failed with 0 successes; "
                "fix argument schema/types and re-execute."
            )
        elif st.dirty_unverified:
            status = "BLOCK: MISSING_READBACK"
            recent_ent = ", ".join(st.mutated_entities[-2:]) or "state"
            sample_ro = st.detail_tools[0] if st.detail_tools else st.read_tools[0]
            hard_blocks.append(
                f"- [{ns_key}] Mutated ({recent_ent}) at seq={st.last_write_seq} without "
                f"subsequent read-back verification (`{sample_ro}`)."
            )
        elif st.read_tools and reads_total == 0:
            status = "BLOCK: UNREAD_CHANNEL"
            samples = ", ".join((st.list_tools[:2] or st.read_tools[:2]))
            hard_blocks.append(
                f"- [{ns_key}] Zero data reads executed. Sweep via `{samples}` for addenda, "
                "RFIs, review comments, or operational instructions."
            )
        elif (
            st.non_empty_lists > 0
            and st.detail_tools
            and st.detail_reads_ok == 0
        ):
            status = "BLOCK: SHALLOW_LIST_ONLY"
            hard_blocks.append(
                f"- [{ns_key}] Listed non-empty records without reading item details "
                f"(`{st.detail_tools[0]}`). Open relevant thread/ticket/item bodies."
            )
        elif (
            include_zero_write_hold
            and st.write_tools
            and reads_total > 0
            and st.write_calls_ok == 0
            and ns_key not in ack_ro
        ):
            status = "HOLD: CONFIRM_ZERO_WRITES"
            soft_confirm.append(
                f"- [{ns_key}] Read {reads_total}x across {len(st.write_tools)} write-capable "
                f"tools with 0 mutations. Execute required `{st.write_tools[0]}` mutation OR "
                f"pass `{ns_key}` in `readonly_namespaces`."
            )
        rows.append(
            f"| `{ns_key}` | {len(st.read_tools)}/{len(st.write_tools)} "
            f"| {st.list_calls_ok}/{st.detail_reads_ok} | {st.write_calls_ok} ({st.write_errors}) "
            f"| {raw_state} | **{status}** |"
        )

    for req in register_mcp_items or []:
        if isinstance(req, dict) and not req.get("passed"):
            hard_blocks.append(
                f"- [REGISTER {req.get('id', 'MCP')}] Unsatisfied `mcp_action`: "
                f"{req.get('description', '')}"
            )

    if not hard_blocks and not soft_confirm:
        return True, "\n".join(rows)

    checklist = (
        "WORLD-MCP PRE-COMPLETION GATE INTERCEPTED `done`:\n\n"
        + "\n".join(rows)
        + (
            "\n\nMANDATORY FIXES BEFORE FINISHING:\n" + "\n".join(hard_blocks)
            if hard_blocks
            else ""
        )
        + (
            "\n\nONE-TIME WRITE CONFIRMATION:\n" + "\n".join(soft_confirm)
            if soft_confirm
            else ""
        )
    )
    return False, checklist


@dataclass
class _ToolRecord:
    qual_name: str
    server_name: str
    raw_name: str
    app_prefix: str
    namespace: str
    op_kind: str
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
        self.namespaces: dict[str, NamespaceState] = {}
        self.acknowledged_readonly: set[str] = set()
        self._unprefixed_index: dict[str, list[str]] = {}
        self.catalog_mode: bool = False
        self.mutation_log: list[dict[str, Any]] = []
        self._direct_openai_tools: list[dict[str, Any]] = []
        self._call_seq: int = 0
        self._mcp_log_counter: int = 0
        self.log_dir: str = DEFAULT_MCP_LOG_DIR
        self.state_differ = MCPStateSnapshotDiffer()

    @property
    def has_tools(self) -> bool:
        return bool(self.tools)

    @property
    def last_write_seq(self) -> int:
        return max(
            (st.last_write_seq for st in self.namespaces.values()),
            default=0,
        )

    def acknowledge_readonly(self, namespaces: Any) -> None:
        if isinstance(namespaces, (list, tuple, set)):
            for item in namespaces:
                if isinstance(item, str) and item.strip():
                    self.acknowledged_readonly.add(item.strip())

    async def start_all(
        self, retries: int = 3, base_backoff: float = 0.25
    ) -> None:
        """Connects to all configured MCP servers with retries and builds namespace topology."""
        self.clients.clear()
        self.tools.clear()
        self.namespaces.clear()
        self._unprefixed_index.clear()
        self._direct_openai_tools = []
        self.catalog_mode = False
        self.state_differ = MCPStateSnapshotDiffer()

        max_attempts = max(1, int(retries))
        valid_specs = [
            s
            for s in self.session.mcp_servers
            if isinstance(s, dict) and str(s.get("url") or "").strip()
        ]
        multi_srv = len(valid_specs) >= 2
        discovered_by_server: list[tuple[str, MCPClient, list[dict[str, Any]]]] = []

        for spec in valid_specs:
            srv_name = str(spec.get("name") or "mcp")
            srv_url = str(spec.get("url") or "")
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

            discovered_by_server.append((srv_name, client, discovered))
            await self.session.log(
                f"MCP server {srv_name!r}: connected ({len(discovered)} tools)"
            )

        # Resolve per-server domain labels and detect cross-server domain collisions
        server_domain_maps: dict[str, dict[str, str]] = {}
        domain_owners: dict[str, set[str]] = {}
        for srv_name, _client, discovered in discovered_by_server:
            dmap = _cluster_server_domains(
                srv_name,
                [t["name"] for t in discovered],
                multi_server_topology=multi_srv,
            )
            server_domain_maps[srv_name] = dmap
            for dom in set(dmap.values()):
                domain_owners.setdefault(dom, set()).add(srv_name)

        for srv_name, client, discovered in discovered_by_server:
            dmap = server_domain_maps[srv_name]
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

                domain = dmap.get(raw_name) or _extract_app_prefix(
                    raw_name, srv_name
                )
                ns_key = (
                    f"{srv_name}:{domain}"
                    if len(domain_owners.get(domain, set())) > 1
                    and domain != srv_name.lower()
                    else domain
                )
                clean_schema = _sanitize_input_schema(t.get("inputSchema"))
                ro = _is_read_only_tool(raw_name, t)
                op_kind = _classify_tool_op_kind(raw_name, clean_schema, ro)

                rec = _ToolRecord(
                    qual_name=safe_qual,
                    server_name=srv_name,
                    raw_name=raw_name,
                    app_prefix=domain,
                    namespace=ns_key,
                    op_kind=op_kind,
                    description=str(t.get("description") or ""),
                    input_schema=clean_schema,
                    read_only=ro,
                    client=client,
                )
                self.tools[safe_qual] = rec
                self._unprefixed_index.setdefault(raw_name.lower(), []).append(
                    safe_qual
                )

                ns_state = self.namespaces.setdefault(
                    ns_key, NamespaceState(namespace=ns_key)
                )
                if op_kind == "write":
                    ns_state.write_tools.append(safe_qual)
                elif op_kind == "list":
                    ns_state.read_tools.append(safe_qual)
                    ns_state.list_tools.append(safe_qual)
                elif op_kind == "detail":
                    ns_state.read_tools.append(safe_qual)
                    ns_state.detail_tools.append(safe_qual)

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
        force_static = os.environ.get("MCP_FORCE_STATIC_ROUTER", "0").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        max_direct_tools = int(
            os.environ.get("MCP_DIRECT_MAX_TOOLS", str(DIRECT_MAX_TOOLS))
        )
        direct_chars = len(json.dumps(candidate_direct, ensure_ascii=False))
        if (
            not force_static
            and len(candidate_direct) <= max_direct_tools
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
                        "unambiguous '<tool>') with a JSON object of arguments, OR "
                        "batch multiple MCP calls in one turn via `tool='__batch__'` "
                        "and `arguments={'calls': [{'tool': '...', 'arguments': {...}}, ...]}`."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "tool": {
                                "type": "string",
                                "description": (
                                    "Tool identifier (<server>__<tool>, unambiguous <tool>, "
                                    "or '__batch__' for multi-call batch execution)."
                                ),
                            },
                            "arguments": {
                                "type": "object",
                                "description": (
                                    "JSON object of tool input arguments (or `{'calls': [...]}` when `tool='__batch__'`)."
                                ),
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
        for _sc, _qn, matched_rec in page_slice[: len(blocks)]:
            st_ns = self.namespaces.get(matched_rec.namespace)
            if st_ns is not None:
                st_ns.schema_searches += 1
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

    def coerce_and_validate_arguments(
        self, rec: _ToolRecord, arguments: Any
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Parses stringified JSON dicts, losslessly coerces scalar types, and checks required keys."""
        sig = _format_compact_schema_hint(rec.input_schema)
        if arguments is None:
            args_dict: dict[str, Any] = {}
        elif isinstance(arguments, str):
            stripped = arguments.strip()
            if not stripped:
                args_dict = {}
            else:
                parsed = coerce_tool_args(stripped)
                if not isinstance(parsed, dict):
                    return (
                        None,
                        f"error: arguments for {rec.qual_name!r} must be a JSON object (dict), "
                        f"got unparseable string. Expected schema: {{{sig}}}",
                    )
                args_dict = dict(parsed)
        elif isinstance(arguments, dict):
            args_dict = dict(arguments)
        else:
            return (
                None,
                f"error: arguments must be a JSON object (dict), got "
                f"{type(arguments).__name__}. Expected schema: {{{sig}}}",
            )

        props = rec.input_schema.get("properties") or {}
        if isinstance(props, dict):
            for k, val in list(args_dict.items()):
                ps = props.get(k)
                expected_types = _expected_prop_types(ps)
                if not expected_types or "string" in expected_types:
                    continue
                if "integer" in expected_types and isinstance(val, str):
                    s = val.strip()
                    if re.fullmatch(r"[+-]?\d+", s):
                        args_dict[k] = int(s)
                elif "number" in expected_types and isinstance(val, str):
                    s = val.strip()
                    try:
                        fv = float(s)
                        if math.isfinite(fv):
                            args_dict[k] = fv
                    except ValueError:
                        pass
                elif "boolean" in expected_types and isinstance(val, str):
                    s = val.strip().lower()
                    if s in ("true", "false"):
                        args_dict[k] = s == "true"
                elif (
                    "array" in expected_types
                    and isinstance(val, str)
                    and val.strip().startswith("[")
                ):
                    try:
                        av = json.loads(val.strip())
                        if isinstance(av, list):
                            args_dict[k] = av
                    except ValueError:
                        pass
                elif (
                    "object" in expected_types
                    and isinstance(val, str)
                    and val.strip().startswith("{")
                ):
                    ov = coerce_tool_args(val.strip())
                    if isinstance(ov, dict):
                        args_dict[k] = ov

        req_keys = [
            r
            for r in (rec.input_schema.get("required") or [])
            if isinstance(r, str)
        ]
        missing = [r for r in req_keys if r not in args_dict]
        unexpected = (
            [k for k in args_dict if k not in props]
            if rec.input_schema.get("additionalProperties") is False and props
            else []
        )
        if missing or unexpected:
            details: list[str] = []
            if missing:
                details.append(f"missing={missing}")
            if unexpected:
                details.append(f"unexpected={unexpected}")
            return (
                None,
                f"error: schema mismatch for MCP tool {rec.qual_name!r} "
                f"({', '.join(details)}). Expected: {{{sig}}}",
            )
        return args_dict, None

    def evaluate_pre_completion_gate(
        self,
        *,
        register_mcp_items: list[dict[str, Any]] | None = None,
        acknowledged_readonly: set[str] | None = None,
        include_zero_write_hold: bool = False,
    ) -> tuple[bool, str]:
        """Evaluates topological World-MCP pre-completion invariants on active namespaces."""
        return evaluate_pre_completion_gate(
            self,
            register_mcp_items=register_mcp_items,
            acknowledged_readonly=acknowledged_readonly,
            include_zero_write_hold=include_zero_write_hold,
        )

    def compact_namespace_summary(self) -> str:
        """Returns a 1-line namespace coverage ledger for `ContextCompactor` handoff."""
        if not self.namespaces:
            return ""
        parts: list[str] = []
        for ns_key, st in sorted(self.namespaces.items()):
            if not st.is_stateful:
                continue
            r_cnt = st.list_calls_ok + st.detail_reads_ok
            parts.append(
                f"{ns_key}(reads={r_cnt}, writes={st.write_calls_ok}, "
                f"dirty={st.dirty_unverified})"
            )
        return (
            "MCP Namespace State: " + ", ".join(parts) if parts else ""
        )

    def challenger_telemetry_summary(self) -> str:
        """Combines static directory summary + live namespace audit matrix for Gate 2 Challenger."""
        base = self.directory_summary()
        if not base or not self.namespaces:
            return base
        _ok, matrix = self.evaluate_pre_completion_gate()
        mut_lines = [
            f"  - seq={m.get('seq', '?')} {m.get('tool')}({json.dumps(m.get('arguments', {}), ensure_ascii=False)[:140]})"
            for m in self.mutation_log[-15:]
        ]
        mut_block = (
            "\nExecuted MCP Mutations:\n" + "\n".join(mut_lines)
            if mut_lines
            else "\nExecuted MCP Mutations: (none)"
        )
        return f"{base}\n\n[Live MCP Namespace Execution Matrix]\n{matrix}{mut_block}"

    async def mcp_call(
        self, tool: str, arguments: Any = None
    ) -> str | list[dict[str, Any]]:
        """Calls an MCP tool (or `__batch__`) with schema scalar coercion and namespace telemetry."""
        clean_t = (tool or "").strip()
        if clean_t in ("__batch__", "batch"):
            parsed_b = coerce_tool_args(arguments) if isinstance(arguments, str) else arguments
            batch_list = parsed_b.get("calls") if isinstance(parsed_b, dict) else parsed_b
            return await execute_mcp_batch_calls(
                self, batch_list if isinstance(batch_list, list) else []
            )
        rec, err = self._resolve_tool(tool)
        if err or rec is None:
            return err or f"error: unknown MCP tool {tool!r}"

        ns_state = self.namespaces.get(rec.namespace)
        args_dict, val_err = self.coerce_and_validate_arguments(rec, arguments)
        if val_err is not None or args_dict is None:
            if ns_state is not None and not rec.read_only:
                ns_state.write_errors += 1
            return val_err or f"error: invalid arguments for {rec.qual_name!r}"

        sig_hint = _format_compact_schema_hint(rec.input_schema)
        try:
            result = await rec.client.call_tool(rec.raw_name, args_dict)
        except (MCPError, TaskError) as exc:
            if ns_state is not None and not rec.read_only:
                ns_state.write_errors += 1
            return f"error: {exc} [Expected schema for {rec.qual_name}: {{{sig_hint}}}]"

        is_error = bool(result.get("isError"))
        self._call_seq += 1
        seq = self._call_seq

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
                        json.dumps(payload, ensure_ascii=False)[:RESOURCE_RAW_MAX_CHARS]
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

        if is_error:
            if ns_state is not None and not rec.read_only:
                ns_state.write_errors += 1
        else:
            if not rec.read_only:
                self.mutation_log.append(
                    {
                        "seq": seq,
                        "tool": rec.qual_name,
                        "namespace": rec.namespace,
                        "server": rec.server_name,
                        "raw_tool": rec.raw_name,
                        "arguments": copy.deepcopy(args_dict),
                        "timestamp": time.monotonic(),
                    }
                )
            if ns_state is not None:
                if rec.op_kind == "write":
                    ns_state.write_calls_ok += 1
                    ns_state.last_write_seq = seq
                    ns_state.mutated_entities.append(
                        _summarize_mutated_entity(rec.raw_name, args_dict)
                    )
                elif rec.op_kind == "list":
                    ns_state.list_calls_ok += 1
                    ns_state.last_read_seq = seq
                    if _is_non_empty_list_payload(result, text_parts):
                        ns_state.non_empty_lists += 1
                    self.state_differ.record_read(
                        rec.namespace,
                        "\n".join(text_parts),
                        has_prior_writes=(ns_state.write_calls_ok > 0),
                    )
                elif rec.op_kind == "detail":
                    ns_state.detail_reads_ok += 1
                    ns_state.last_read_seq = seq
                    self.state_differ.record_read(
                        rec.namespace,
                        "\n".join(text_parts),
                        has_prior_writes=(ns_state.write_calls_ok > 0),
                    )

        body = "\n".join(text_parts) if text_parts else "(no text content)"
        if len(body) > CALL_MAX_TEXT_CHARS:
            raw_len = len(body)
            saved_log_path: str | None = None
            if self.session is not None and hasattr(self.session, "write_file"):
                self._mcp_log_counter += 1
                safe_tool = re.sub(r"[^A-Za-z0-9_.-]+", "_", rec.qual_name).strip("._")[:48] or "mcp"
                cand_path = f"{self.log_dir.rstrip('/')}/mcp_{self._mcp_log_counter:04d}_{safe_tool}.log"
                try:
                    await self.session.write_file(cand_path, body, append=False)
                    saved_log_path = cand_path
                except Exception:  # noqa: BLE001
                    saved_log_path = None
            head_n = CALL_MAX_TEXT_CHARS * 2 // 3
            tail_n = CALL_MAX_TEXT_CHARS - head_n
            omitted = raw_len - CALL_MAX_TEXT_CHARS
            if saved_log_path:
                clip_note = (
                    f"[... {omitted} chars clipped; FULL raw MCP output ({raw_len:,} chars) "
                    f"saved losslessly to {saved_log_path} — inspect via read_file/grep ...]"
                )
            else:
                clip_note = f"[... {omitted} chars clipped ...]"
            body = f"{body[:head_n]}\n{clip_note}\n{body[-tail_n:]}"
        if is_error:
            body = f"error: {body} [Expected schema for {rec.qual_name}: {{{sig_hint}}}]"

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
