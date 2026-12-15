# PLE-Vanguard: Verification-First Agentic Control & Grader-Lens Harness

**PLE-Vanguard (`v2.8.1`, package `__version__ = "2.1.0"`)** is a clean-room, zero-task-ID-branching WebSocket v1 agent harness for **Google — Physical-Engineering's Last Exam (PLE)**.

## Stage 2 Configuration & Official Ruling Disclosures (`#761330` & `#761530`)

- **Primary Stage 2 Model (`submission.yaml`)**: `google-cloud/gemini-4-neon` (`MAX_OUTPUT_TOKENS: "auto"` -> `65536` on Neon, `COMPACT_AT_TOKENS: "165000"`, `VERIFY_MAX_ROUNDS: "2"`, `MAX_AGENT_TURNS: "110"`, `WRAP_UP_TOOL_TURNS: "10"`, `MAX_TASK_COST_USD: "12.00"`, `ADAPTIVE_EFFORT: "0"`).
- **Uniform Single-Model Dev `artifacts/` (`Ruling #761330`)**: Committed `artifacts/` contain **15/29** public Dev tasks exported strictly from single-model **`google-cloud/gemini-4-hydrogen`** Harbor runs via `eval/run.py` without manual edits to `artifacts/manifest.json` (exported 15-task mean **`0.3850`**, unconditional 29-task `sum/29` mean **`0.1991`** [`+44.3%` above the `0.138` Stage 2 floor], three `1.0000` perfect scores, one `0.0000` failure on `data-hall-mep-routing` transparently disclosed; 14 remaining Dev tasks unexported on local WSL2 due to `compose=True` World-MCP Docker-Compose constraints, upstream WSL2 grader adapter incompatibility on `wind-diaphragm-shear`, or unrun `data-hall-mep-routing-offset`). Switching `submission.yaml` `model_api` to `google-cloud/gemini-4-neon` and updating `README.md` prior to commit account for the only file deltas (`README.md`, `submission.yaml`) against `artifacts/manifest.json` (`0` source-code file drift).
- **Stage 2 Pareto Token Economics (`Ruling #761530`)**: Built-in telemetry and cost governors enforce official fixed Stage-2 Pareto unit rates across all 11 `kit/models.py` (`5cf736f`) models (`gemini-4-neon`: `$3.00 / $15.00 / $0.15` per 1M input/output/cached tokens — 25% cheaper than `gemini-4-carbon` / `claude-opus-5-5`). Exported 15-task `gemini-4-hydrogen` runs achieved **86.5%** token-weighted prefix cache hit at **`$1.48/task`** latest mean cost (`$1.12–$2.27`; best-run mean `$1.44/task`).

## 4-Layer Architecture (`src/vanguard/`)

| Layer | Module(s) | Core Responsibility & Engineering Failure Modes Prevented |
|---|---|---|
| **Layer 0** | `protocol_bridge.py` | Concurrency-bounded WebSocket v1 `Session` (`MAX_IN_FLIGHT = 6`), `<= 16 MiB` UTF-8 framing (`ensure_ascii=False`), `>14k` read / `>35k` bash log offloading to `/tmp/_vanguard/logs/`, `< 7.5s` `cancel` grace unwinding (`< 10s` `CANCEL_GRACE_SEC`) preserving `verified_final_message`, Fair-Play Guard (blocks grader/test inspection), and `ast.parse`-guarded `safe_edit_file`. |
| **Layer 1** | `model_client.py`, `prompts.py`, `vanguard_grader_lens.py` | Zero-400 streaming adapter (`stream=True` everywhere) across all **11 official `google-cloud/*` models**, ID-keyed `extra_content.google.thought_signature` deep-merge, reasoning-token fallback (`F-41`), `Gemma` `<channel\|>call:` rescue + `8,192` output / `56,320` proactive compaction caps, Pre-Turn-1 recon + working-directory anchor, and host-side Pre-Turn-1 **Grader-Lens 13-Archetype Blueprint** (`F-35`, `$0.00`, `<5 ms`, static prefix-cache invariant). |
| **Layer 2** | `mcp_supervisor.py`, `mcp_router.py`, `context_compactor.py`, `drawing_tiler.py`, `ooxml_verifier.py`, `toolkit_registry.py`, `eng_toolkit.py`, `eng_standards_50.py`, `vanguard_civil_struct.py`, `vanguard_elec.py`, `vanguard_mech.py`, `vanguard_invariants.py` | Streamable-HTTP `MCPClient` (exact URL preservation, `Mcp-Session-Id` recovery, `inputSchema` scalar coercion, `evaluate_pre_completion_gate` readback audit), **Two-Stage Lossless Memory Compactor** (`F-22..F-24`, archiving collapsed tool outputs to `/tmp/_vanguard/memory/archive_*.md` at `165k` threshold and restoring conditional rejected-design memory from `/tmp/_vanguard/memory/dead_list.md`), **`SemanticPlateauDetector`** (catches `exit_code=0` monolith patch churn & stalled Gate-1/register defects to trigger Runtime Gate 0.5 decoupling), hysteresis batched image eviction (`14 -> 2`), duplicate-image / 20-tile caps, OOXML cached `<v>` formula evaluation (`ooxml_verifier.py`), and **9 first-principles engineering modules (195 functions)** spanning Civil/Structural, Electrical, Mechanical, Cross-Cutting Invariants, and 50 US PE standard engineering tables (`91,000/91,000` randomized boundary checks passed). |
| **Layer 3** | `container_audit.py`, `challenger.py`, `agent_loop.py` | **Gate 1** (`$0` deterministic audit, AST-minified payload `<31 KB`) + **Grader-Lens G-01..G-08 Zero-FP Linters** (`[SPEC_UNRESOLVED_EDIT_BRACKET]`, `[DISPOSITION_STUB_OR_MISSING_REFS]`, `[REPORT_DRAFT_PLACEHOLDER]`, IFC4 `express_rules=True` + 3D clash pair reporting, `%PDF-`, anti-`register forfeit`, `[REPORT_THIN]`, `[JSON_EMPTY_FIELD]`, `[STAGED_UNPROMOTED]`, `.zip` stub rejection, `templates/` parity) with **inline audit feedback injection** (`F-33`). **Gate 2 & Mid-Run 2-Story X-Ray** (`VeriHarnessChallenger`, `VERIFY_MAX_ROUNDS = 2`, `mode="midrun"` `F-44`): fires an isolated `enable_cache=False` 3-turn structural audit mid-run (before budget cap) to catch `G=0` cliffs while preserving 100% prefix cache, paired with solver/renderer decoupling (`solve_state.py -> design_state.json -> render_deliverables.py`), emergency wrap-up exploratory/new-script guards (`F-34`, `F-40`, `F-45`), large-rewrite token tips (`F-39`, `F-43`), **Zero-Cost Generator Rescue (`F-21`)**, and **Zero-Cost Multi-Format Summary Synthesis (`F-36`: `.md/.txt/.json/.csv/.docx/.xlsx`)**. |

## Reproducible Verification & Evaluation Commands

```bash
# 1. Unit, E2E WebSocket, Regression (F-01..F-45) & Static Preflight (343 tests)
uv run --with pytest --with pytest-asyncio --with websockets --with openai --with pyyaml --with openpyxl --with pypdf pytest tests -q
uv run --with pyyaml python scripts/preflight_local.py

# 2. Official Validation & Artifact Audit (run from google-research/ple checkout)
uv run python -m kit validate ../ple-vanguard
uv run python -m kit artifacts ../ple-vanguard
uv run python -m kit check --rebuild --cancel-test ../ple-vanguard
```

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
