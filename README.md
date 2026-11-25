# PLE-Vanguard: Verification-First Agentic Control & Empirical Cross-Family Harness

**PLE-Vanguard (`v1.3.0`)** is a clean-room, zero-task-ID-branching WebSocket v1 agent harness for **Google — Physical-Engineering's Last Exam (PLE)**.

## Stage 2 Configuration & Official Ruling Disclosures (`#761330` & `#761530`)

- **Primary Stage 2 Model (`submission.yaml`)**: `google-cloud/gemini-4-carbon` (`MAX_OUTPUT_TOKENS: "65536"`, `COMPACT_AT_TOKENS: "68000"`, `VERIFY_MAX_ROUNDS: "2"`, `MAX_AGENT_TURNS: "80"`, `WRAP_UP_TOOL_TURNS: "10"`, `MAX_TASK_COST_USD: "10.00"`, `ADAPTIVE_EFFORT: "1"`).
- **Uniform Single-Model Dev `artifacts/` (`Ruling #761330`)**: Committed `artifacts/` are exported strictly from single-model `google-cloud/gemini-3.8-flash` Harbor runs via `eval/run.py` / `kit artifacts --from` without manual edits to `artifacts/manifest.json`. Switching `submission.yaml` `model_api` to `google-cloud/gemini-4-carbon` prior to final commit accounts for the expected `submission.yaml` entry delta in `artifacts/manifest.json`.
- **Stage 2 Pareto Token Economics (`Ruling #761530`)**: Built-in telemetry and cost governors use the official fixed Stage-2 Pareto unit rates across all 11 `kit/models.py` (`5cf736f`) models.

## 4-Layer Architecture (`src/vanguard/`)

| Layer | Module(s) | Core Responsibility & Engineering Failure Modes Prevented |
|---|---|---|
| **Layer 0** | `protocol_bridge.py` | Concurrency-bounded WebSocket v1 `Session` (`MAX_IN_FLIGHT = 6`), `<= 16 MiB` UTF-8 framing (`ensure_ascii=False`), `>35k` log offloading to `/tmp/_vanguard/logs/`, `< 7.5s` `cancel` grace unwinding (`< 10s` `CANCEL_GRACE_SEC`) preserving `verified_final_message`, and `ast.parse`-guarded `safe_edit_file`. |
| **Layer 1** | `model_client.py`, `prompts.py` | Zero-400 streaming adapter (`stream=True` everywhere) across all **11 official `google-cloud/*` models** (`gemini-4-carbon`, `gemini-4-neon`, `gemini-4-argon`, `gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.1-pro-preview`, `claude-opus-5-5`, `gpt-oss-120b`, `glm-5.2`, `gemma-4-26b`, `llama-4-maverick`), ID-keyed `extra_content.google.thought_signature` deep-merge, `Gemma` `<channel\|>call:` rescue + `8,192` output / `56,320` proactive compaction caps, and static token-0 prefix caching. |
| **Layer 2** | `mcp_supervisor.py`, `context_compactor.py`, `eng_toolkit.py` | Streamable-HTTP `MCPClient` (exact URL preservation, `Mcp-Session-Id` recovery, `inputSchema` scalar coercion, `evaluate_pre_completion_gate` readback audit), atomic `[assistant(tool_calls), tool_1..tool_k]` `68k` APEC compaction, and `/tmp/_vanguard/eng_toolkit.py` (corner-anchored IFC4 `IfcRelAggregates`, 3D A* MEP routing, NIST 135 `UPV*`, FDS `D*/dx`, cumulative AC `V_drop` + Neher-McGrath + NEC 310.10(G) MILP, Terzaghi settlement, ASCE 7 LRFD shear, sparse CSC solver, and bidirectional `/filesystem/` + `/app/files/filesystem/` mirroring). |
| **Layer 3** | `container_audit.py`, `challenger.py`, `agent_loop.py` | **Gate 1** (`$0` deterministic audit): container `.venv` site-packages discovery, pure-stdlib STEP `ISO-10303-21` entity check, `.zip` inspection (`0`-byte, `<300 B` `'Initial Draft'` stubs, `<120 B` empty `.dxf`, nested wrappers, Pandas `Unnamed: 0` CSV shifts), and workspace `templates/` JSON/CSV/XLSX schema parity. **Gate 2** (`VeriHarnessChallenger`): fresh-context (`enable_cache=False`) `bash_readonly_check` recomputation (`VERIFY_MAX_ROUNDS = 2`), Turn-18/24 Hard `v1` Gate, and 18-Turn SHA-256 Sync Gate. |

## Reproducible Verification & Evaluation Commands

```bash
# 1. Unit, E2E WebSocket & Protocol Tests + Static Preflight
uv run --with pytest --with pytest-asyncio --with websockets --with openai --with pyyaml pytest tests -q
uv run --with pyyaml python scripts/preflight_local.py

# 2. Official Artifact Validation & Live 8-Stage Docker Kit Check (run from google-research/ple checkout)
uv run python -m kit artifacts ../ple-vanguard
uv run python -m kit check --rebuild --cancel-test ../ple-vanguard

# 3. Dev Evaluation (Exported Uniform Artifacts vs. Cross-Family --no-export)
uv run python eval/run.py ../ple-vanguard --tasks landscape-sheet-revision,seismic-diaphragm-shear --trials 1
uv run python eval/run.py ../ple-vanguard --no-export --tasks data-center-site-model,lv-cable-sizing --trials 1
```

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
