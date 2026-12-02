#!/usr/bin/env bash
# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0
#
# WSL2-safe sequential image pre-builder and `--no-export` canary runner.
# Prevents WSL2 BuildKit `runc` parallel mount deadlocks on World-MCP tasks by
# enforcing `DOCKER_BUILDKIT=0`, `COMPOSE_DOCKER_CLI_BUILD=0`, and `--max-concurrent 1`.

set -euo pipefail

export DOCKER_BUILDKIT=0
export COMPOSE_DOCKER_CLI_BUILD=0

PLE_ROOT="${PLE_ROOT:-/mnt/d/情報空間写真/midori411/01_upstream_ple}"
HARNESS_DIR="${HARNESS_DIR:-/mnt/d/情報空間写真/midori411/02_harness_v2_world1}"
OUT_ROOT="${OUT_ROOT:-/mnt/d/情報空間写真/midori411/04_experiments/runs}"

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 <run_tag> <task_slug_1> [task_slug_2 ...]" >&2
  exit 1
fi

RUN_TAG="$1"
shift
TASKS=("$@")

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_DIR="${OUT_ROOT}/${TIMESTAMP}_${RUN_TAG}"
mkdir -p "${RUN_DIR}"

echo "[wsl_sequential_eval] DOCKER_BUILDKIT=${DOCKER_BUILDKIT} max_concurrent=1"
echo "[wsl_sequential_eval] Harness: ${HARNESS_DIR}"
echo "[wsl_sequential_eval] Output : ${RUN_DIR} (--no-export enforced)"

cd "${PLE_ROOT}"

for task_slug in "${TASKS[@]}"; do
  echo "========================================================================"
  echo "[wsl_sequential_eval] Running task sequentially: ${task_slug}"
  echo "========================================================================"
  uv run ple run \
    --harness "${HARNESS_DIR}" \
    --tasks "${task_slug}" \
    --out "${RUN_DIR}/${task_slug}" \
    --max-concurrent 1 \
    --no-export
done

echo "[wsl_sequential_eval] Completed ${#TASKS[@]} task(s) cleanly into ${RUN_DIR}"
