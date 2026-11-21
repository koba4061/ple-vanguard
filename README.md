# PLE-Vanguard: Verification-Gated Two-Stage Engineering Harness

**PLE-Vanguard** is an open-source, container-isolated WebSocket v1 agent harness designed for **Physical-Engineering's Last Exam (PLE)**.

## Architecture Overview

1. **Layer 0 — Resilient WebSocket v1 Protocol Bridge (`src/vanguard/protocol_bridge.py`)**
   - Concurrency-bounded container I/O (`MAX_IN_FLIGHT = 6`, safely inside the 8-request evaluator limit).
   - Non-ASCII UTF-8 JSON framing (`ensure_ascii=False`) with strict 16 MiB frame checks and 4 MiB chunked writes.
   - Protected final-message slots (`verified_final_message` vs `draft_final_message`) and `< 7.5s` `cancel` grace unwinding.
   - Multimodal `WorkspaceTools` (`bash` with `>35k` char log offloading to `/tmp/_vanguard/logs/`, paged `read_file` with PNG/JPEG/WEBP vision, `write_file`, and CRLF-tolerant `edit_file`).

2. **Layer 1 — Strict Multi-Provider Streaming Client & Prefix Caching (`src/vanguard/model_client.py`, `src/vanguard/prompts.py`)**
   - Byte-identical token-0 `STATIC_SYSTEM_PROMPT` + pure 3-breakpoint ephemeral `apply_cache_control` for 90–95% Vertex AI prefix cache savings.
   - Provider-aware `ModelProfile` parameter hygiene across `claude-opus-5-5` (`drop_params: false` strict parameter stripping, orphan-proof `thinking_blocks` signature merging), `gemini-4-argon` (`HIGH` effort cap, `thought_signature` deep merge), `gpt-6` (Responses API), `glm-5.2`, `gpt-oss-120b`, `gemma-4-26b`, and `llama-4-maverick`.

3. **Layer 2 — Archipelago MCP Catalog & Non-Destructive APEC Compaction (`src/vanguard/mcp_supervisor.py`, `src/vanguard/context_compactor.py`)**
   - Streamable-HTTP `MCPClient` with automatic `Mcp-Session-Id` stale-session recovery, exact URL preservation, and 264-tool Archipelago Catalog compression (`mcp_search` + `mcp_call` preserving `structuredContent` and images).
   - Atomic `[assistant(tool_calls), tool_1..tool_k]` turn-group `ContextCompactor` with deterministic engineering state ledgers and `DoomLoopDetector`.

4. **Layer 3 — Two-Gate Pre-Completion Verification (`src/vanguard/container_audit.py`, `src/vanguard/challenger.py`, `src/vanguard/agent_loop.py`)**
   - **4-Stage PE Solver Workflow**: Revision/distractor triage (`corpus_triage.json`) -> `Default-FAIL` requirements register (`requirements_register.json`) -> Phase 3A strict physical feasibility ($G = 1$) -> Phase 3B programmatic optimization ($O' \to 1$).
   - **Gate 1 (`run_container_audit`)**: Zero-LLM-cost container audit checking size/count caps, symlinks, case collisions, dual-path `/filesystem/` sync, `.xlsx` formula errors & uncached formulas (with `soffice --headless` recalc), `.dxf` `ezdxf` audit, `.ifc` `ifcopenshell` hierarchy & 3D clash detection, and rendering `.pdf`/`.docx`/`.dxf` previews to `/tmp/_vanguard/renders/*.png`.
   - **Gate 2 (`VeriHarnessChallenger`)**: Fresh-context, ephemeral (`enable_cache=False`) independent verification & Python recomputation loop that strictly rejects empty/ambiguous verdicts and blocks mutating MCP calls during audit.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
