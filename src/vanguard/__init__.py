# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""PLE-Vanguard autonomous physical-engineering harness package."""

from __future__ import annotations

from .agent_loop import VanguardAgent, safe_edit_file, solve
from .challenger import ChallengerVerdict, VeriHarnessChallenger
from .container_audit import AuditReport, audit_directory_local, run_container_audit
from .context_compactor import ContextCompactor, DoomLoopDetector
from .mcp_supervisor import (
    MCPClient,
    MCPSupervisor,
    NamespaceState,
    evaluate_pre_completion_gate,
)
from .model_client import (
    ModelClient,
    ModelProfile,
    StreamReply,
    coerce_tool_args,
    detect_profile,
    estimate_call_cost_usd,
    normalize_assistant_turn,
)
from .protocol_bridge import (
    Session,
    WorkspaceTools,
    run_server,
)

__version__ = "1.3.0"

__all__ = [
    "AuditReport",
    "ChallengerVerdict",
    "ContextCompactor",
    "DoomLoopDetector",
    "MCPClient",
    "MCPSupervisor",
    "ModelClient",
    "ModelProfile",
    "NamespaceState",
    "Session",
    "StreamReply",
    "VanguardAgent",
    "VeriHarnessChallenger",
    "WorkspaceTools",
    "audit_directory_local",
    "coerce_tool_args",
    "detect_profile",
    "estimate_call_cost_usd",
    "evaluate_pre_completion_gate",
    "normalize_assistant_turn",
    "run_container_audit",
    "run_server",
    "safe_edit_file",
    "solve",
]
