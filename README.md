# PLE-Vanguard: Verification-First Agentic Control & Empirical Cross-Family Harness

**PLE-Vanguard (`v2.0.0`)** is a clean-room, zero-task-ID-branching WebSocket v1 agent harness for **Google — Physical-Engineering's Last Exam (PLE)**.

## Stage 2 Configuration & Official Ruling Disclosures (`#761330` & `#761530`)

- **Primary Stage 2 Model (`submission.yaml`)**: `google-cloud/gemini-4-neon` (`MAX_OUTPUT_TOKENS: "auto"` -> `65536` on Neon, `COMPACT_AT_TOKENS: "165000"`, `VERIFY_MAX_ROUNDS: "2"`, `MAX_AGENT_TURNS: "110"`, `WRAP_UP_TOOL_TURNS: "10"`, `MAX_TASK_COST_USD: "12.00"`, `ADAPTIVE_EFFORT: "0"`).
- **Uniform Single-Model Dev `artifacts/` (`Ruling #761330`)**: Committed `artifacts/` contain **6/29** public Dev tasks exported strictly from single-model **`google-cloud/gemini-4-hydrogen`** Harbor runs via `eval/run.py` without manual edits to `artifacts/manifest.json` (exported 6-task mean **`0.5600`**, unconditional 29-task `sum/29` mean **`0.1159`**, three `1.0000` perfect scores, one `0.0000` failure transparently disclosed). Switching `submission.yaml` `model_api` to `google-cloud/gemini-4-neon` prior to final commit accounts for the expected `submission.yaml` entry delta in `artifacts/manifest.json`.
- **Stage 2 Pareto Token Economics (`Ruling #761530`)**: Built-in telemetry and cost governors enforce official fixed Stage-2 Pareto unit rates across all 11 `kit/models.py` (`5cf736f`) models (`gemini-4-neon`: `$3.00 / $15.00 / $0.15` per 1M input/output/cached tokens — 25% cheaper than `gemini-4-carbon` / `claude-opus-5-5`).

## 4-Layer Architecture (`src/vanguard/`)

| Layer | Module(s) | Core Responsibility & Engineering Failure Modes Prevented |
|---|---|---|
| **Layer 0** | `protocol_bridge.py` | Concurrency-bounded WebSocket v1 `Session` (`MAX_IN_FLIGHT = 6`), `<= 16 MiB` UTF-8 framing (`ensure_ascii=False`), `>14k` read / `>35k` bash log offloading to `/tmp/_vanguard/logs/`, `< 7.5s` `cancel` grace unwinding (`< 10s` `CANCEL_GRACE_SEC`) preserving `verified_final_message`, Fair-Play Guard (blocks grader/test inspection), and `ast.parse`-guarded `safe_edit_file`. |
| **Layer 1** | `model_client.py`, `prompts.py` | Zero-400 streaming adapter (`stream=True` everywhere) across all **11 official `google-cloud/*` models**, ID-keyed `extra_content.google.thought_signature` deep-merge, `Gemma` `<channel\|>call:` rescue + `8,192` output / `56,320` proactive compaction caps, Pre-Turn-1 recon + working-directory anchor, and static token-0 prefix caching. |
| **Layer 2** | `mcp_supervisor.py`, `context_compactor.py`, `eng_toolkit.py`, `eng_standards_50.py` | Streamable-HTTP `MCPClient` (exact URL preservation, `Mcp-Session-Id` recovery, `inputSchema` scalar coercion, `evaluate_pre_completion_gate` readback audit), atomic `[assistant(tool_calls), tool_1..tool_k]` `165k` APEC compaction (`0%` turns `>200k`), hysteresis batched image eviction (`14 -> 2`), duplicate-image / 20-tile caps, standalone `/tmp/_vanguard/eng_toolkit.py` (`audit_ifc_3d_clashes`, corner-anchored IFC4, 3D A* MEP, NIST 135, FDS, AC `V_drop` + NEC 310.10(G) MILP, Terzaghi, ASCE 7 LRFD, dual-mount sync), and **50 US PE standard engineering tables** (`eng_standards_50.py`, `91,000/91,000` randomized boundary checks passed). |
| **Layer 3** | `container_audit.py`, `challenger.py`, `agent_loop.py` | **Gate 1** (`$0` deterministic audit, AST-minified payload `<31 KB`): container `.venv` discovery, IFC4 `express_rules=True` + 3D MEP-vs-building/MEP-vs-MEP clash pair reporting, unconditional `%PDF-` header check, anti-`register forfeit` `<8`-row/blank/superseded register blocker, `[REPORT_THIN]` / `[JSON_EMPTY_FIELD]` / `[STAGED_UNPROMOTED]` checks, `.zip` stub rejection, and `templates/` parity. **Gate 2** (`VeriHarnessChallenger`, `VERIFY_MAX_ROUNDS = 2`): fresh-context `bash_readonly_check` recomputation, `85%/105%` budget reserve + hard ceiling, and **Zero-Cost Unexecuted Generator Rescue (`$0.00` API)**. |

## Reproducible Verification & Evaluation Commands

```bash
# 1. Unit, E2E WebSocket, Regression (F-01..F-21) & Static Preflight (286 tests)
uv run --with pytest --with pytest-asyncio --with websockets --with openai --with pyyaml --with openpyxl --with pypdf pytest tests -q
uv run --with pyyaml python scripts/preflight_local.py

# 2. Official Validation & Artifact Audit (run from google-research/ple checkout)
uv run python -m kit validate ../ple-vanguard
uv run python -m kit artifacts ../ple-vanguard
uv run python -m kit check --rebuild --cancel-test ../ple-vanguard
```

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
