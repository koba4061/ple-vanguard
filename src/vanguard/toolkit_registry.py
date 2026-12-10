"""On-demand search & help registry for all preinstalled `/tmp/_vanguard/` engineering modules.

Keeps `TOOLKIT_INDEX.md` compact (< 6,000 chars) even as the library scales to 220+ functions,
while letting the agent query exact signatures, docstrings, and module names in one command:
  python3 /tmp/_vanguard/toolkit_registry.py search "<keywords>"
  python3 /tmp/_vanguard/toolkit_registry.py help "<function_name>"
"""

from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path
from typing import Any, Sequence

DEFAULT_MODULE_FILES: tuple[tuple[str, str], ...] = (
    ("vanguard_grader_lens.py", "grader_lens"),
    ("vanguard_invariants.py", "cross_cutting"),
    ("vanguard_mech.py", "mechanical"),
    ("vanguard_elec.py", "electrical"),
    ("vanguard_civil_struct.py", "civil_structural"),
    ("eng_toolkit.py", "general_pe"),
    ("eng_standards_50.py", "standards_pe"),
    ("ooxml_verifier.py", "ooxml_excel"),
    ("drawing_tiler.py", "vision_cad"),
)

_DOMAIN_LABELS: dict[str, str] = {
    "grader_lens": "Grader-Lens QA (Prompt Contract, Precedence, T1-T8 Traps, Cross-Artifact Drift, Anti-Empty-Quote, Metamorphic/CATTS)",
    "cross_cutting": "Cross-Cutting Invariants, Conservation, DAG/CPM & V&V",
    "mechanical": "Mechanical (Psychrometrics, HX e-NTU, Pipe Networks, Heat Transfer, HVAC, CFD, Vessels/Acoustics)",
    "electrical": "Electrical (Faults/PU/Symmetrical, Protection/CTI/I2t, Power/K-Factor, PV/UPS, Grounding, Lighting)",
    "civil_structural": "Civil & Structural (Geotech, Seepage/Slope, Hydraulics, Earthwork/Curves, Beams/AISC/ACI/Foundations)",
    "general_pe": "Core PE Toolkit (Hydraulics, LCC, NEC MILP, IFC/DXF/XLSX, Diaphragms, Bolts, Compaction)",
    "standards_pe": "PE Reference Calculations (ASHRAE, NEC, IEEE, Manning/SCS/Bearing, AISC, ACI, Units)",
    "ooxml_excel": "OOXML Excel Formula Evaluator & Cache Injector",
    "vision_cad": "High-Res CAD/PDF Drawing Tiler & Cropper",
}


def _parse_module_entries(
    filename: str,
    source: str,
    domain: str = "general",
) -> list[dict[str, Any]]:
    mod_name = filename[:-3] if filename.endswith(".py") else filename
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    entries: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            args = [a.arg for a in node.args.args]
            if node.args.kwonlyargs:
                args.append("*")
                args.extend(a.arg for a in node.args.kwonlyargs)
            doc_full = (ast.get_docstring(node) or "").strip()
            doc_first = doc_full.splitlines()[0].strip() if doc_full else ""
            entries.append(
                {
                    "module": mod_name,
                    "filename": filename,
                    "domain": domain,
                    "name": node.name,
                    "args": args,
                    "signature": f"{node.name}({', '.join(args)})",
                    "summary": doc_first,
                    "doc": doc_full,
                    "line": node.lineno,
                }
            )
    return entries


def load_registry_from_dir(root_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Scan a directory containing preinstalled vanguard modules and return all public function metadata."""
    base = Path(root_dir) if root_dir is not None else Path(__file__).resolve().parent
    all_entries: list[dict[str, Any]] = []
    for fname, domain in DEFAULT_MODULE_FILES:
        p = base / fname
        if p.is_file():
            try:
                src = p.read_text(encoding="utf-8")
            except OSError:
                continue
            all_entries.extend(_parse_module_entries(fname, src, domain=domain))
    return all_entries


def load_registry_from_bundle(bundle: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """Build function metadata directly from an in-memory ``(filename, source)`` bundle."""
    domain_map = dict(DEFAULT_MODULE_FILES)
    all_entries: list[dict[str, Any]] = []
    for fname, src in bundle:
        if not src or not fname.endswith(".py") or fname == "toolkit_registry.py":
            continue
        all_entries.extend(_parse_module_entries(fname, src, domain=domain_map.get(fname, "general")))
    return all_entries


def search_toolkit(
    query: str,
    *,
    domain: str | None = None,
    top_k: int = 12,
    entries: Sequence[dict[str, Any]] | None = None,
    root_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Rank toolkit functions by keyword match against name, module, domain, and docstring."""
    pool = list(entries) if entries is not None else load_registry_from_dir(root_dir)
    tokens = [t for t in re.split(r"[^a-z0-9_]+", query.lower()) if t]
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in pool:
        if domain and item["domain"] != domain.lower() and domain.lower() not in item["module"].lower():
            continue
        name_l = item["name"].lower()
        doc_l = item["doc"].lower()
        mod_l = item["module"].lower()
        score = 0
        if not tokens:
            score = 1
        else:
            for tok in tokens:
                if tok == name_l:
                    score += 30
                elif tok in name_l:
                    score += 12
                if tok in mod_l or tok in item["domain"]:
                    score += 4
                if tok in doc_l:
                    score += 5
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["module"], pair[1]["name"]))
    return [item for _, item in scored[: max(1, int(top_k))]]


def help_toolkit(
    func_name: str,
    *,
    entries: Sequence[dict[str, Any]] | None = None,
    root_dir: str | Path | None = None,
) -> str:
    """Return full import path, signature, and docstring for a toolkit function."""
    pool = list(entries) if entries is not None else load_registry_from_dir(root_dir)
    matches = [e for e in pool if e["name"] == func_name]
    if not matches:
        fuzzy = search_toolkit(func_name, top_k=5, entries=pool)
        if not fuzzy:
            return f"No toolkit function matched {func_name!r}."
        suggestions = "\n".join(f"  - {m['module']}.{m['name']}" for m in fuzzy)
        return f"Exact match not found for {func_name!r}. Closest matches:\n{suggestions}"
    blocks: list[str] = []
    for m in matches:
        blocks.append(
            f"### `{m['module']}.{m['signature']}` (line {m['line']})\n"
            f"Import: `from {m['module']} import {m['name']}`\n\n"
            f"{m['doc'] or '(no docstring)'}"
        )
    return "\n\n".join(blocks)


def build_compact_index_markdown(bundle: Sequence[tuple[str, str]]) -> str:
    """Build a compact (< 6,500 chars) category catalog + CLI search guide for `/tmp/_vanguard/`."""
    entries = load_registry_from_bundle(bundle)
    by_mod: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        by_mod.setdefault(e["filename"], []).append(e)

    domain_map = dict(DEFAULT_MODULE_FILES)
    lines: list[str] = [
        "# Preinstalled Offline PE Engineering Toolkit (`/tmp/_vanguard/`)",
        f"Total public functions: **{len(entries)}** across **{len(by_mod)}** modules (auto-generated).",
        "",
        "## Quick Search & Usage (On-Demand — Zero Context Bloat)",
        "```bash",
        'python3 /tmp/_vanguard/toolkit_registry.py search "psychrometric"   # find solvers/invariants',
        'python3 /tmp/_vanguard/toolkit_registry.py help "roache_gci"         # full signature + units + formula',
        "```",
        "```python",
        "import sys; sys.path.insert(0, '/tmp/_vanguard')",
        "import vanguard_grader_lens, vanguard_invariants, vanguard_mech, vanguard_elec, vanguard_civil_struct",
        "import eng_toolkit, eng_standards_50, ooxml_verifier, drawing_tiler",
        "```",
        "Note: Always defer to governing project-folder specs/addenda over generic defaults.",
        "",
    ]
    for fname, _src in bundle:
        if fname not in by_mod:
            continue
        mod_entries = by_mod[fname]
        dom = domain_map.get(fname, "general")
        label = _DOMAIN_LABELS.get(dom, dom)
        lines.append(f"## `{fname}` ({len(mod_entries)} functions) — {label}")
        # Compact comma-separated function list so all 220+ names stay discoverable under 6.5k chars
        names_line = ", ".join(f"`{e['name']}`" for e in mod_entries)
        lines.append(names_line)
        lines.append("")
    return "\n".join(lines)


def _cli_main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print("Usage: toolkit_registry.py [search <query> [domain] | help <func_name> | list [domain]]")
        return 0
    cmd = args[0].lower()
    root = Path(os.environ.get("VANGUARD_TOOLKIT_DIR", Path(__file__).resolve().parent))
    if cmd == "search":
        query = args[1] if len(args) > 1 else ""
        dom = args[2] if len(args) > 2 else None
        hits = search_toolkit(query, domain=dom, top_k=15, root_dir=root)
        if not hits:
            print(f"No matches for {query!r}.")
            return 0
        for h in hits:
            print(f"- {h['module']}.{h['signature']} -- {h['summary']}")
        return 0
    if cmd == "help":
        if len(args) < 2:
            print("Usage: toolkit_registry.py help <func_name>")
            return 1
        print(help_toolkit(args[1], root_dir=root))
        return 0
    if cmd == "list":
        dom = args[1] if len(args) > 1 else None
        hits = search_toolkit("", domain=dom, top_k=500, root_dir=root)
        for h in hits:
            print(f"{h['module']}.{h['name']}")
        return 0
    print(f"Unknown command: {cmd!r}")
    return 1


TOOLKIT_REGISTRY_SOURCE: str = Path(__file__).read_text(encoding="utf-8")

if __name__ == "__main__":
    raise SystemExit(_cli_main())
