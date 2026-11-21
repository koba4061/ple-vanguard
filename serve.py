#!/usr/bin/env python3
# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Root WebSocket v1 entrypoint for the PLE-Vanguard submission harness."""

from __future__ import annotations

import pathlib
import sys

_REPO_ROOT = pathlib.Path(__file__).resolve().parent
_SRC_DIR = str(_REPO_ROOT / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from vanguard.agent_loop import solve  # noqa: E402
from vanguard.protocol_bridge import run_server  # noqa: E402


def main() -> None:
    run_server(solve)


if __name__ == "__main__":
    main()
