# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""PLE-Vanguard autonomous physical-engineering harness package."""

from __future__ import annotations

from . import eng_standards_50
from .agent_loop import VanguardAgent, safe_edit_file, solve
from .challenger import ChallengerVerdict, VeriHarnessChallenger
from .container_audit import AuditReport, audit_directory_local, run_container_audit
from .context_compactor import (
    ContextCompactor,
    DoomLoopDetector,
    SemanticPlateauDetector,
    evict_old_images,
)
from .drawing_tiler import (
    TileSpec,
    compute_streaming_tile_grid,
    deduplicate_tile_detections_nms,
    detect_and_crop_shx_stroke_regions,
    extract_dxf_spatial_takeoff,
    extract_pdf_vector_takeoff,
    render_pdf_page_tiles_streaming,
)
from .mcp_router import (
    MCPStateSnapshotDiffer,
    compute_tools_schema_digest,
    execute_mcp_batch_calls,
    synchronize_final_message_with_deliverables,
)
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
from .ooxml_verifier import (
    evaluate_and_inject_xlsx_bytes,
    evaluate_and_inject_xlsx_file,
    evaluate_and_inject_zip_bytes,
    evaluate_and_inject_zip_file,
)
from .protocol_bridge import (
    Session,
    WorkspaceTools,
    check_fair_play_access,
    extract_project_anchor_candidates,
    run_server,
)

__version__ = "2.1.0"

__all__ = [
    "AuditReport",
    "ChallengerVerdict",
    "ContextCompactor",
    "DoomLoopDetector",
    "MCPClient",
    "MCPStateSnapshotDiffer",
    "MCPSupervisor",
    "ModelClient",
    "ModelProfile",
    "NamespaceState",
    "SemanticPlateauDetector",
    "Session",
    "StreamReply",
    "TileSpec",
    "VanguardAgent",
    "VeriHarnessChallenger",
    "WorkspaceTools",
    "audit_directory_local",
    "check_fair_play_access",
    "coerce_tool_args",
    "compute_streaming_tile_grid",
    "compute_tools_schema_digest",
    "deduplicate_tile_detections_nms",
    "detect_and_crop_shx_stroke_regions",
    "detect_profile",
    "eng_standards_50",
    "estimate_call_cost_usd",
    "evaluate_and_inject_xlsx_bytes",
    "evaluate_and_inject_xlsx_file",
    "evaluate_and_inject_zip_bytes",
    "evaluate_and_inject_zip_file",
    "evaluate_pre_completion_gate",
    "evict_old_images",
    "execute_mcp_batch_calls",
    "extract_dxf_spatial_takeoff",
    "extract_pdf_vector_takeoff",
    "extract_project_anchor_candidates",
    "normalize_assistant_turn",
    "render_pdf_page_tiles_streaming",
    "run_container_audit",
    "run_server",
    "safe_edit_file",
    "solve",
    "synchronize_final_message_with_deliverables",
]
