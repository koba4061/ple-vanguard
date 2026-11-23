# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""PLE-Vanguard autonomous physical-engineering harness package."""

from __future__ import annotations

from .agent_loop import VanguardAgent, solve
from .challenger import ChallengerVerdict, VeriHarnessChallenger
from .container_audit import AuditReport, audit_directory_local, run_container_audit
from .context_compactor import ContextCompactor, DoomLoopDetector
from .mcp_supervisor import MCPClient, MCPSupervisor
from .model_client import (
    ModelClient,
    ModelProfile,
    StreamReply,
    detect_profile,
    estimate_call_cost_usd,
)
from .protocol_bridge import (
    Session,
    WorkspaceTools,
    run_server,
)

__version__ = "1.1.0"

__all__ = [
    "AuditReport",
    "ChallengerVerdict",
    "ContextCompactor",
    "DoomLoopDetector",
    "MCPClient",
    "MCPSupervisor",
    "ModelClient",
    "ModelProfile",
    "Session",
    "StreamReply",
    "VanguardAgent",
    "VeriHarnessChallenger",
    "WorkspaceTools",
    "audit_directory_local",
    "detect_profile",
    "estimate_call_cost_usd",
    "run_container_audit",
    "run_server",
    "solve",
]
