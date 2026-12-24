#!/usr/bin/env python3
"""Local Windows/Linux preflight validator mirroring `kit/spec.py` & `kit/check.py` rules.

Allows instant $0 verification on Windows without requiring POSIX `fcntl`:
1. Validates `submission.yaml` size, UTF-8, allowed keys, `name`, `model_api`, placeholders, reserved env vars
2. Scans all tracked/unignored files in `02_harness_repo` against `kit/check.py`'s exact `KEY_RE`
3. Checks all `.py` / `.sh` / `.yaml` files for CRLF (`\r\n`) contamination
4. Verifies `LICENSE` and `serve.py` presence
"""

from __future__ import annotations

import pathlib
import re
import shlex
import sys
import yaml

ALLOWED_MODELS = frozenset({
    "gemini-4-argon",
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-helium",
    "gemini-3.8-flash",
    "gemini-3.1-pro-preview",
    "claude-opus-5-5",
    "gpt-oss-120b",
    "glm-5.2",
    "gemma-4-26b",
    "llama-4-maverick",
})
ALLOWED_KEYS = frozenset({"name", "model_api", "model_base_url", "install", "serve", "env"})
RESERVED_ENV = frozenset({
    "PORT", "HOME", "USER", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "NODE_USE_ENV_PROXY", "MODEL_API", "MODEL_NAME", "MODEL_BASE_URL", "MODEL_API_KEY",
    "OPENAI_BASE_URL", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY",
    "GOOGLE_GEMINI_BASE_URL", "GEMINI_API_KEY",
})
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}$")
ENV_KEY_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
KEY_RE = re.compile(
    rb"(?<![A-Za-z0-9])(?:(?P<prefix>sk-(?:ant-|proj-)?|AIza|gh[pousr]_|hf_|xox[baprs]-)"
    rb"(?P<body>[A-Za-z0-9_-]{20,4000})|-----BEGIN [A-Z ]{0,64}PRIVATE KEY-----)"
)


def looks_generated(m: re.Match[bytes]) -> bool:
    body = m.groupdict().get("body")
    if body is None:
        return True
    return bool(re.search(rb"[A-Z]", body) and re.search(rb"[a-z]", body) and re.search(rb"[0-9]", body))


def check_repo(repo_root: pathlib.Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    sub_path = repo_root / "submission.yaml"
    if not sub_path.is_file():
        errors.append("Missing submission.yaml at repo root")
        return errors, warnings

    raw_bytes = sub_path.read_bytes()
    if len(raw_bytes) > 16 * 1024:
        errors.append(f"submission.yaml exceeds 16 KiB ({len(raw_bytes)} bytes)")
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"submission.yaml is not valid UTF-8: {exc}")
        return errors, warnings

    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        errors.append("submission.yaml must be a YAML mapping")
        return errors, warnings

    unknown = set(data.keys()) - ALLOWED_KEYS
    if unknown:
        errors.append(f"Unknown keys in submission.yaml: {sorted(unknown)}")

    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        errors.append(f"Invalid submission name: {name!r}")

    model_api = data.get("model_api")
    if not isinstance(model_api, str) or "/" not in model_api:
        errors.append(f"Invalid model_api: {model_api!r}")
    else:
        prov, mod = model_api.split("/", 1)
        if prov != "google-cloud":
            warnings.append(f"Non-google-cloud provider {prov!r} is local-only (not submittable)")
        elif mod not in ALLOWED_MODELS:
            errors.append(f"Unsupported google-cloud model {mod!r}")

    serve = data.get("serve")
    if not isinstance(serve, str) or not serve.strip():
        errors.append("serve command is required")
    else:
        try:
            words = shlex.split(serve, comments=True)
            if not words:
                errors.append("serve command parses to empty argv")
        except ValueError as exc:
            errors.append(f"serve shlex error: {exc}")

    install = data.get("install")
    if install is not None:
        if not isinstance(install, str):
            errors.append("install must be a string")
        elif "{port}" in install:
            errors.append("install cannot reference {port}")

    env = data.get("env")
    if env is not None:
        if not isinstance(env, dict):
            errors.append("env must be a dict")
        else:
            for k, v in env.items():
                if not isinstance(k, str) or not ENV_KEY_RE.match(k):
                    errors.append(f"Invalid env key: {k!r}")
                if k in RESERVED_ENV:
                    errors.append(f"Reserved env key forbidden in submission.yaml: {k}")
                if not isinstance(v, str):
                    errors.append(f"env.{k} must be a quoted string, got {type(v).__name__}")
                elif "${" in v or "\n" in v or "\r" in v:
                    errors.append(f"env.{k} contains forbidden characters (${{ or newline)")

    if not (repo_root / "LICENSE").is_file():
        warnings.append("Missing LICENSE file (Apache-2.0 or MIT required for Stage 1)")
    if not (repo_root / "serve.py").is_file():
        warnings.append("Missing serve.py entrypoint at repo root")

    # Scan files for secrets & CRLF
    skip_dirs = {".git", "__pycache__", ".venv", "node_modules", ".pytest_cache", "artifacts"}
    for p in sorted(repo_root.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(repo_root).parts
        if any(part in skip_dirs for part in rel_parts):
            continue
        rel_posix = "/".join(rel_parts)
        b = p.read_bytes()
        for m in KEY_RE.finditer(b):
            if looks_generated(m):
                line_no = b[: m.start()].count(b"\n") + 1
                if any(part.lower() in {"test", "tests"} for part in rel_parts[:-1]):
                    warnings.append(f"Secret-like pattern in test file {rel_posix}:{line_no}")
                else:
                    errors.append(f"HARD FAIL secret-like pattern in {rel_posix}:{line_no}")
        if p.suffix in {".sh", ".bash", ".py", ".yaml", ".yml"} and b"\r\n" in b:
            warnings.append(f"CRLF (\\r\\n) detected in {rel_posix}")

    return errors, warnings


def main() -> int:
    repo = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1]
    errors, warnings = check_repo(repo)
    print(f"Preflight checked: {repo}")
    for w in warnings:
        print(f"  [WARN] {w}")
    for e in errors:
        print(f"  [FAIL] {e}")
    if not errors and not warnings:
        print("  [PASS] All local preflight checks clean (0 errors, 0 warnings).")
    elif not errors:
        print(f"  [PASS WITH WARNINGS] 0 errors, {len(warnings)} warning(s).")
    else:
        print(f"  [FAILED] {len(errors)} error(s), {len(warnings)} warning(s).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
