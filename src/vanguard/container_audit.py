"""Deterministic zero-cost deliverable & container audit gate for PLE-Vanguard.

Provides:
- ``AuditReport`` dataclass
- ``CONTAINER_AUDIT_SCRIPT``: 100% self-contained pure-Python script string that
  runs inside isolated task containers via ``exec_fn`` while writing temporary
  artifacts (recalculated workbooks, visual PNG renders) ONLY to ``/tmp/_vanguard/``.
- ``run_container_audit(...)``: async container runner over ``exec_fn``.
- ``audit_directory_local(...)``: synchronous local runner for fast unit tests
  and local inspection on both Linux and Windows.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import inspect
import json
from pathlib import Path
import shlex
from typing import Any, Callable
import zlib


@dataclass
class AuditReport:
    """Structured result of deterministic deliverable & workspace verification."""

    ok: bool
    critical_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files: list[dict[str, Any]] = field(default_factory=list)
    dual_path_alerts: list[str] = field(default_factory=list)
    xlsx_issues: list[str] = field(default_factory=list)
    cad_bim_issues: list[str] = field(default_factory=list)
    rendered_pngs: list[str] = field(default_factory=list)
    requirements_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "critical_errors": list(self.critical_errors),
            "warnings": list(self.warnings),
            "files": list(self.files),
            "dual_path_alerts": list(self.dual_path_alerts),
            "xlsx_issues": list(self.xlsx_issues),
            "cad_bim_issues": list(self.cad_bim_issues),
            "rendered_pngs": list(self.rendered_pngs),
            "requirements_summary": dict(self.requirements_summary),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuditReport:
        critical_errors = [str(x) for x in data.get("critical_errors", [])]
        raw_ok = data.get("ok")
        ok = bool(raw_ok) if raw_ok is not None else (len(critical_errors) == 0)
        if critical_errors:
            ok = False
        return cls(
            ok=ok,
            critical_errors=critical_errors,
            warnings=[str(x) for x in data.get("warnings", [])],
            files=list(data.get("files", [])),
            dual_path_alerts=[str(x) for x in data.get("dual_path_alerts", [])],
            xlsx_issues=[str(x) for x in data.get("xlsx_issues", [])],
            cad_bim_issues=[str(x) for x in data.get("cad_bim_issues", [])],
            rendered_pngs=[str(x) for x in data.get("rendered_pngs", [])],
            requirements_summary=dict(data.get("requirements_summary", {})),
        )

    def format_for_prompt(self) -> str:
        lines = [
            f"AuditReport(ok={self.ok}, files={len(self.files)}, "
            f"critical_errors={len(self.critical_errors)}, warnings={len(self.warnings)})"
        ]
        if self.critical_errors:
            lines.append("CRITICAL ERRORS (MUST FIX):")
            for err in self.critical_errors:
                lines.append(f"  - {err}")
        if self.dual_path_alerts:
            lines.append("DUAL-PATH ALERTS:")
            for alert in self.dual_path_alerts:
                lines.append(f"  - {alert}")
        if self.xlsx_issues:
            lines.append("XLSX ISSUES:")
            for item in self.xlsx_issues:
                lines.append(f"  - {item}")
        if self.cad_bim_issues:
            lines.append("CAD/BIM ISSUES:")
            for item in self.cad_bim_issues:
                lines.append(f"  - {item}")
        if self.warnings:
            lines.append("WARNINGS:")
            for warn in self.warnings:
                lines.append(f"  - {warn}")
        if self.requirements_summary:
            lines.append(f"REQUIREMENTS REGISTER: {json.dumps(self.requirements_summary, ensure_ascii=False)}")
        if self.rendered_pngs:
            lines.append("RENDERED VISUAL PNGS (inspect via read_file):")
            for png in self.rendered_pngs:
                lines.append(f"  - {png}")
        return "\n".join(lines)


# === BEGIN_STANDALONE_AUDIT_ENGINE ===
import ast as _ast
import csv as _csv
import hashlib as _hashlib
import io as _io
import json as _json
import math as _math
import os as _os
from pathlib import Path as _Path
import posixpath as _posixpath
import re as _re
import shutil as _shutil
import subprocess as _subprocess
import tempfile as _tempfile
import xml.etree.ElementTree as _ET
import zipfile as _zipfile

_AUDIT_BEGIN_MARKER = "===VANGUARD_AUDIT_JSON_BEGIN==="
_AUDIT_END_MARKER = "===VANGUARD_AUDIT_JSON_END==="

_MAX_SINGLE_FILE_BYTES = 95 * 1024 * 1024  # 95 MiB
_MAX_TOTAL_TASK_BYTES = 256 * 1024 * 1024  # 256 MiB
_MAX_TASK_FILES = 2000

_UNREADABLE_OFFICE_EXTS = {".odt", ".ods", ".odp"}
_XLSX_ERROR_TOKENS = (
    "#REF!",
    "#DIV/0!",
    "#VALUE!",
    "#NAME?",
    "#N/A",
    "#NUM!",
    "#NULL!",
)
_XLSX_NAN_INF_STRINGS = frozenset({"nan", "inf", "-inf", "+inf"})
_SKIP_DIR_NAMES = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".venv",
    "venv",
    "_vanguard",
    ".apps_data",
}
_BENIGN_ZERO_BYTE_NAMES = {"__init__.py", ".gitkeep", ".keep", ".placeholder"}


def _norm_slash(p: str) -> str:
    return p.replace("\\", "/").rstrip("/") or "/"


def _sha256_prefix(path: str, max_bytes: int = 8 * 1024 * 1024) -> str:
    h = _hashlib.sha256()
    read_total = 0
    with open(path, "rb") as f:
        while read_total < max_bytes:
            chunk = f.read(min(65536, max_bytes - read_total))
            if not chunk:
                break
            h.update(chunk)
            read_total += len(chunk)
    return h.hexdigest()


def _parse_baseline_set(baseline_snapshot: list[str] | None) -> tuple[set[str], dict[str, int]]:
    """Parse baseline entries supporting either raw paths or 'path|size|...' records."""
    if not baseline_snapshot:
        return set(), {}
    paths: set[str] = set()
    sizes: dict[str, int] = {}
    for entry in baseline_snapshot:
        if not entry:
            continue
        raw_p = entry.split("|", 1)[0] if "|" in entry else entry
        norm_p = _norm_slash(raw_p)
        paths.add(norm_p)
        sz_val: int | None = None
        if "|" in entry:
            parts = entry.split("|")
            if len(parts) >= 2 and parts[1].isdigit():
                sz_val = int(parts[1])
                sizes[norm_p] = sz_val
        try:
            if _os.path.exists(raw_p):
                real_p = _norm_slash(_os.path.realpath(raw_p))
                paths.add(real_p)
                if sz_val is not None:
                    sizes[real_p] = sz_val
        except OSError:
            pass
    return paths, sizes


def _xml_local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _col_index_from_coord(coord: str) -> int:
    col = 0
    for ch in coord:
        if "A" <= ch <= "Z":
            col = col * 26 + (ord(ch) - ord("A") + 1)
        elif "a" <= ch <= "z":
            col = col * 26 + (ord(ch) - ord("a") + 1)
        else:
            break
    return max(1, col)


def _check_headless_table_rows(
    display_name: str,
    sh_name: str,
    first_two_rows: list[list[Any]],
) -> str | None:
    """Detect when a >=4-column tabular worksheet overwrote Row 1 headers with data."""
    if len(first_two_rows) < 2:
        return None
    r1, r2 = first_two_rows[0], first_two_rows[1]
    width = max(len(r1), len(r2))
    if width < 4:
        return None
    p1 = list(r1) + [None] * (width - len(r1))
    p2 = list(r2) + [None] * (width - len(r2))
    non_empty_r1 = [v for v in p1 if v is not None and str(v).strip() != ""]
    if len(non_empty_r1) < 4:
        return None

    def _cell_kind(v: Any) -> str:
        if v is None or isinstance(v, bool):
            return "empty"
        if isinstance(v, (int, float)):
            return "num"
        s = str(v).strip()
        return "empty" if not s else "str"

    sig1 = [_cell_kind(v) for v in p1]
    sig2 = [_cell_kind(v) for v in p2]
    nums_r1 = [
        float(v)
        for v in p1
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    if len(nums_r1) < 2:
        return None

    # Allow sequential integer headers (e.g., ['Category', 2026, 2027, 2028] or [1, 2, 3])
    if all(n.is_integer() for n in nums_r1) and all(
        int(nums_r1[i + 1]) - int(nums_r1[i]) == 1 for i in range(len(nums_r1) - 1)
    ):
        return None

    if sig1 == sig2:
        preview = [v for v in p1[:6]]
        return (
            f"{display_name}!{sh_name}!Row1: missing column header row — Row 1 contains raw "
            f"numeric data {preview!r} matching Row 2's data signature instead of string "
            "column headers (preserve template/schema Row 1 headers and start data in Row 2)"
        )
    return None


def _scan_xlsx_ooxml_stdlib(xlsx_source: str | bytes, display_name: str) -> tuple[list[str], list[str]]:
    """Pure-stdlib OOXML scanner for formula errors and uncached formulas."""
    errors: list[str] = []
    uncached: list[str] = []
    try:
        zf_target: str | _io.BytesIO = (
            _io.BytesIO(xlsx_source) if isinstance(xlsx_source, bytes) else xlsx_source
        )
        with _zipfile.ZipFile(zf_target, "r") as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names:
                errors.append(f"{display_name}: invalid .xlsx archive (missing xl/workbook.xml)")
                return errors, uncached

            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = _ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    if _xml_local_name(si.tag) == "si":
                        chunks: list[str] = []
                        for _ch in si:
                            _cln = _xml_local_name(_ch.tag)
                            if _cln == "t" and _ch.text:
                                chunks.append(_ch.text)
                            elif _cln == "r":
                                for _sub in _ch:
                                    if _xml_local_name(_sub.tag) == "t" and _sub.text:
                                        chunks.append(_sub.text)
                        shared_strings.append("".join(chunks))

            rel_map: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                rels_root = _ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in rels_root.iter():
                    if _xml_local_name(rel.tag) == "Relationship":
                        r_id = rel.attrib.get("Id", "")
                        target = rel.attrib.get("Target", "").lstrip("/")
                        if target and not target.startswith("xl/"):
                            target = _posixpath.normpath(_posixpath.join("xl", target))
                        if r_id and target:
                            rel_map[r_id] = target

            sheet_entries: list[tuple[str, str]] = []
            wb_root = _ET.fromstring(zf.read("xl/workbook.xml"))
            for sh in wb_root.iter():
                if _xml_local_name(sh.tag) == "sheet":
                    sh_name = sh.attrib.get("name", "Sheet")
                    r_id = ""
                    for k, v in sh.attrib.items():
                        if k.endswith("}id") or k == "r:id":
                            r_id = v
                            break
                    target = rel_map.get(r_id, "")
                    if target in names:
                        sheet_entries.append((sh_name, target))

            if not sheet_entries:
                for n in sorted(names):
                    if n.startswith("xl/worksheets/") and n.endswith(".xml"):
                        sheet_entries.append((_posixpath.basename(n), n))

            for sh_name, ws_member in sheet_entries:
                ws_root = _ET.fromstring(zf.read(ws_member))
                parsed_rows_map: dict[int, dict[int, Any]] = {}
                for row_idx_fallback, row_el in enumerate(ws_root.iter(), start=1):
                    if _xml_local_name(row_el.tag) != "row":
                        continue
                    r_attr = row_el.attrib.get("r", "")
                    r_num = int(r_attr) if r_attr.isdigit() else row_idx_fallback
                    for cell in row_el:
                        if _xml_local_name(cell.tag) != "c":
                            continue
                        coord = cell.attrib.get("r", "?")
                        c_type = cell.attrib.get("t", "")
                        has_f = False
                        f_text = ""
                        has_v = False
                        v_text = ""
                        inline_texts: list[str] = []

                        for child in cell:
                            lname = _xml_local_name(child.tag)
                            if lname == "f":
                                has_f = True
                                f_text = child.text or ""
                            elif lname == "v":
                                has_v = True
                                v_text = child.text or ""
                            elif lname == "is":
                                for t_node in child.iter():
                                    if _xml_local_name(t_node.tag) == "t" and t_node.text:
                                        inline_texts.append(t_node.text)

                        resolved_val: Any = v_text
                        typed_val: Any = None
                        if c_type == "s" and v_text.strip().isdigit():
                            idx = int(v_text.strip())
                            if 0 <= idx < len(shared_strings):
                                resolved_val = shared_strings[idx]
                            typed_val = str(resolved_val)
                        elif c_type == "inlineStr":
                            resolved_val = "".join(inline_texts)
                            typed_val = resolved_val
                        elif c_type in ("str", "e"):
                            typed_val = str(resolved_val)
                        elif c_type == "b":
                            typed_val = v_text.strip() == "1"
                        elif has_v and v_text.strip() != "":
                            try:
                                fv = float(v_text.strip())
                                typed_val = int(fv) if fv.is_integer() and "." not in v_text else fv
                            except ValueError:
                                typed_val = v_text

                        if len(parsed_rows_map) < 2 or r_num in parsed_rows_map:
                            col_i = _col_index_from_coord(coord)
                            parsed_rows_map.setdefault(r_num, {})[col_i] = (
                                str(typed_val) if has_f and typed_val is None else typed_val
                            )

                        if f_text:
                            for tok in _XLSX_ERROR_TOKENS:
                                if tok in f_text:
                                    errors.append(
                                        f"{display_name}!{sh_name}!{coord}: formula contains error {tok} ({f_text!r})"
                                    )
                                    break

                        val_error_hit = False
                        if isinstance(resolved_val, str) and resolved_val:
                            for tok in _XLSX_ERROR_TOKENS:
                                if resolved_val.strip() == tok or (c_type == "e" and tok in resolved_val):
                                    errors.append(
                                        f"{display_name}!{sh_name}!{coord}: cell error value {resolved_val!r}"
                                    )
                                    val_error_hit = True
                                    break
                            if not val_error_hit and resolved_val.strip().lower() in _XLSX_NAN_INF_STRINGS:
                                errors.append(
                                    f"{display_name}!{sh_name}!{coord}: invalid NaN/Inf cell value {resolved_val!r}"
                                )
                                val_error_hit = True
                        elif isinstance(typed_val, float) and not _math.isfinite(typed_val):
                            errors.append(
                                f"{display_name}!{sh_name}!{coord}: invalid NaN/Inf numeric cell value {typed_val!r}"
                            )
                            val_error_hit = True
                        if c_type == "e" and not val_error_hit:
                            errors.append(
                                f"{display_name}!{sh_name}!{coord}: Excel error cell {resolved_val!r}"
                            )

                        if has_f and (not has_v or v_text == "") and not inline_texts:
                            formula_repr = f"={f_text}" if f_text and not f_text.startswith("=") else (f_text or "<shared_formula>")
                            uncached.append(
                                f"{display_name}!{sh_name}!{coord}: uncached formula {formula_repr!r} (cached value is None)"
                            )

                if len(parsed_rows_map) >= 2:
                    first_r_nums = sorted(parsed_rows_map.keys())[:2]
                    max_c = max(
                        max(parsed_rows_map[rn].keys(), default=0) for rn in first_r_nums
                    )
                    two_rows = [
                        [parsed_rows_map[rn].get(ci) for ci in range(1, max_c + 1)]
                        for rn in first_r_nums
                    ]
                    hdr_err = _check_headless_table_rows(display_name, sh_name, two_rows)
                    if hdr_err:
                        errors.append(hdr_err)
    except Exception as exc:
        errors.append(f"{display_name}: corrupt or unreadable .xlsx file ({exc})")
    return errors, uncached


def _scan_xlsx_openpyxl_or_fallback(path: str, display_name: str) -> tuple[list[str], list[str]]:
    """Scan .xlsx via openpyxl (data_only=False & True) when available, else stdlib OOXML."""
    try:
        import openpyxl  # type: ignore
    except ImportError:
        return _scan_xlsx_ooxml_stdlib(path, display_name)

    errors: list[str] = []
    uncached: list[str] = []
    wb_f = None
    wb_v = None
    try:
        wb_f = openpyxl.load_workbook(path, data_only=False)
        wb_v = openpyxl.load_workbook(path, data_only=True)
        for sh_name in wb_f.sheetnames:
            ws_f = wb_f[sh_name]
            ws_v = wb_v[sh_name]
            populated_rows: list[list[Any]] = []
            for row_f in ws_f.iter_rows():
                row_vals_v: list[Any] = []
                for cell_f in row_f:
                    coord = cell_f.coordinate
                    cell_v = ws_v[coord]
                    f_val = cell_f.value
                    v_val = cell_v.value
                    row_vals_v.append(v_val)

                    nan_inf_hit = False
                    if isinstance(f_val, str):
                        for tok in _XLSX_ERROR_TOKENS:
                            if tok in f_val:
                                errors.append(
                                    f"{display_name}!{sh_name}!{coord}: formula/text error {f_val!r}"
                                )
                                break
                        if not f_val.lstrip().startswith("=") and f_val.strip().lower() in _XLSX_NAN_INF_STRINGS:
                            errors.append(
                                f"{display_name}!{sh_name}!{coord}: invalid NaN/Inf cell value {f_val!r}"
                            )
                            nan_inf_hit = True
                    elif isinstance(f_val, float) and not _math.isfinite(f_val):
                        errors.append(
                            f"{display_name}!{sh_name}!{coord}: invalid NaN/Inf numeric cell value {f_val!r}"
                        )
                        nan_inf_hit = True

                    if isinstance(v_val, str):
                        err_hit = False
                        for tok in _XLSX_ERROR_TOKENS:
                            if v_val.strip() == tok or ( getattr(cell_v, "data_type", "") == "e" and tok in v_val ):
                                errors.append(
                                    f"{display_name}!{sh_name}!{coord}: cached error value {v_val!r}"
                                )
                                err_hit = True
                                break
                        if not err_hit and not nan_inf_hit and v_val.strip().lower() in _XLSX_NAN_INF_STRINGS:
                            errors.append(
                                f"{display_name}!{sh_name}!{coord}: invalid NaN/Inf cell value {v_val!r}"
                            )
                            nan_inf_hit = True
                    elif isinstance(v_val, float) and not _math.isfinite(v_val) and not nan_inf_hit:
                        errors.append(
                            f"{display_name}!{sh_name}!{coord}: invalid NaN/Inf numeric cell value {v_val!r}"
                        )
                    elif getattr(cell_v, "data_type", "") == "e":
                        errors.append(
                            f"{display_name}!{sh_name}!{coord}: Excel error cell ({v_val!r})"
                        )

                    is_formula = (
                        (isinstance(f_val, str) and f_val.startswith("="))
                        or getattr(cell_f, "data_type", "") == "f"
                    )
                    if is_formula and v_val is None:
                        uncached.append(
                            f"{display_name}!{sh_name}!{coord}: uncached formula {f_val!r} (data_only=True is None)"
                        )
                if len(populated_rows) < 2 and any(
                    x is not None and str(x).strip() != "" for x in row_vals_v
                ):
                    populated_rows.append(row_vals_v)
            hdr_err = _check_headless_table_rows(display_name, sh_name, populated_rows)
            if hdr_err:
                errors.append(hdr_err)
    except Exception as exc:
        errors.append(f"{display_name}: failed to open .xlsx with openpyxl ({exc})")
    finally:
        if wb_f is not None:
            try:
                wb_f.close()
            except Exception:
                pass
        if wb_v is not None:
            try:
                wb_v.close()
            except Exception:
                pass
    return errors, uncached


def _audit_single_xlsx(path: str, recalc_dir: str, display_name: str | None = None) -> tuple[list[str], list[str], list[str]]:
    """Return (critical_errors, warnings, xlsx_issues) for an .xlsx workbook without touching deliverables."""
    label = display_name or path
    errors, uncached = _scan_xlsx_openpyxl_or_fallback(path, label)
    xlsx_issues: list[str] = []
    critical_errors: list[str] = []
    warnings: list[str] = []

    for err in errors:
        xlsx_issues.append(err)
        critical_errors.append(f"XLSX formula/cell error: {err}")

    # F-27 (DOC-04): flag offline-breaking external workbook links inside XLSX archive.
    # F-28: soft-warn when a calculation workbook (`calc`/`lcc`/`model`/`sizing`/`load`...)
    # has >= 8 populated rows but ZERO live Excel `=` formulas (all hardcoded literals).
    try:
        import zipfile as _ext_zf
        import xml.etree.ElementTree as _ext_et
        with _ext_zf.ZipFile(path, "r") as _xzf:
            xnames = _xzf.namelist()
            ext_links = [n for n in xnames if n.startswith("xl/externalLinks/")]
            if ext_links:
                msg = f"[XLSX_EXTERNAL_LINK] {label} contains external workbook link(s) ({ext_links[0]}), which break offline evaluation."
                xlsx_issues.append(msg)
                critical_errors.append(msg)
            low_lbl = _os.path.basename(label).lower()
            if (
                _re.search(r"(?:calc|model|lcc|sizing|load|hydraulic|seismic|thermal|balance)", low_lbl)
                and "register" not in low_lbl
            ):
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                tot_rows = 0
                tot_formulas = 0
                for _sn in xnames:
                    if _re.match(r"xl/worksheets/sheet\d+\.xml$", _sn):
                        _root = _ext_et.fromstring(_xzf.read(_sn))
                        tot_rows += sum(1 for _ in _root.iter(f"{ns}row"))
                        tot_formulas += sum(1 for _ in _root.iter(f"{ns}f"))
                if tot_rows >= 8 and tot_formulas == 0:
                    warnings.append(
                        f"[XLSX_NO_FORMULAS] Calculation workbook {label} has {tot_rows} rows across "
                        "sheets but 0 live Excel `=` formulas (all values hardcoded). Add live `=` "
                        "formulas for totals/derived engineering checks and populate cached `<v>` via "
                        "`ooxml_verifier.evaluate_and_inject_xlsx_file` (or LibreOffice)."
                    )
            # G-05a: Detect isolated hardcoded numeric literals inside formula-dominated columns
            ns_hc = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            hc_hits: list[str] = []
            for _sn in xnames:
                if not _re.match(r"xl/worksheets/sheet\d+\.xml$", _sn):
                    continue
                _root = _ext_et.fromstring(_xzf.read(_sn))
                col_cells: dict[str, list[tuple[int, bool, str]]] = {}
                for _c in _root.iter(f"{ns_hc}c"):
                    _ref = _c.attrib.get("r", "")
                    _cm = _re.match(r"^([A-Z]+)(\d+)$", _ref)
                    if not _cm:
                        continue
                    _col_l, _r_num = _cm.group(1), int(_cm.group(2))
                    if _r_num <= 1:
                        continue
                    _has_f = _c.find(f"{ns_hc}f") is not None
                    _t_attr = _c.attrib.get("t", "")
                    _v_el = _c.find(f"{ns_hc}v")
                    _is_num = False
                    if _v_el is not None and _v_el.text and _t_attr in ("", "n"):
                        try:
                            float(_v_el.text.strip())
                            _is_num = True
                        except ValueError:
                            _is_num = False
                    if _has_f or _is_num:
                        col_cells.setdefault(_col_l, []).append((_r_num, _has_f, _ref))
                for _col_l, _entries in col_cells.items():
                    if len(_entries) < 5:
                        continue
                    _entries.sort(key=lambda x: x[0])
                    # Exclude bottom-most row in case it is a manual summary/override row
                    _body = _entries[:-1]
                    _f_cnt = sum(1 for _, _hf, _ in _body if _hf)
                    _h_refs = [_rf for _, _hf, _rf in _body if not _hf]
                    if _f_cnt >= 3 and _h_refs and (_f_cnt / len(_body)) >= 0.75 and len(_h_refs) <= 2:
                        hc_hits.append(f"{_os.path.basename(_sn)}:{','.join(_h_refs)}")
            if hc_hits:
                warnings.append(
                    f"[XLSX_HARDCODE_IN_FORMULA_COL] Workbook {label} has isolated hardcoded numeric "
                    f"cell(s) inside formula-dominated column(s): {'; '.join(hc_hits[:5])}. Verify "
                    "no formula was accidentally overwritten with a stale static literal."
                )
    except Exception:
        pass

    if uncached:
        preview = "; ".join(uncached[:5])
        suffix = f" (+{len(uncached) - 5} more)" if len(uncached) > 5 else ""
        xlsx_issues.extend(uncached[:20])

        soffice_bin = _shutil.which("soffice") or _shutil.which("libreoffice")
        if soffice_bin:
            uncached_msg = (
                f"XLSX uncached formulas ({len(uncached)}) in {label}: {preview}{suffix}. "
                "LibreOffice (soffice) is installed in this container: run soffice --headless "
                "--convert-to xlsx so both live formulas and cached values are populated."
            )
            critical_errors.append(uncached_msg)
            try:
                _os.makedirs(recalc_dir, exist_ok=True)
                stem_hash = _hashlib.md5(path.encode("utf-8", errors="replace")).hexdigest()[:8]
                work_sub = _os.path.join(recalc_dir, f"xlsx_{stem_hash}")
                lo_prof = _os.path.join(work_sub, "lo_profile")
                _os.makedirs(lo_prof, exist_ok=True)
                src_copy = _os.path.join(work_sub, _os.path.basename(path))
                _shutil.copy2(path, src_copy)
                out_sub = _os.path.join(work_sub, "out")
                _os.makedirs(out_sub, exist_ok=True)
                prof_uri = _Path(lo_prof).resolve().as_uri()
                _subprocess.run(
                    [
                        soffice_bin,
                        f"-env:UserInstallation={prof_uri}",
                        "--headless",
                        "--convert-to",
                        "xlsx",
                        "--outdir",
                        out_sub,
                        src_copy,
                    ],
                    stdout=_subprocess.PIPE,
                    stderr=_subprocess.PIPE,
                    timeout=45,
                    check=False,
                )
                recalc_path = _os.path.join(out_sub, _os.path.basename(path))
                if _os.path.isfile(recalc_path):
                    rec_errors, _ = _scan_xlsx_openpyxl_or_fallback(
                        recalc_path, f"{label} [soffice-recalc]"
                    )
                    for r_err in rec_errors:
                        xlsx_issues.append(r_err)
                        critical_errors.append(f"XLSX error after soffice recalculation: {r_err}")
            except Exception as exc:
                xlsx_issues.append(f"{label}: soffice headless recalculation check failed ({exc})")
        else:
            warnings.append(
                f"XLSX uncached formulas ({len(uncached)}) in {label}: {preview}{suffix}. "
                "LibreOffice (soffice) is not installed in this container; preserve required live "
                "Excel formulas intact (do NOT overwrite required formulas with static numbers "
                "unless requested) and verify numeric outputs in Python."
            )

    return critical_errors, warnings, xlsx_issues


def _audit_dxf_file(path: str, renders_dir: str, render_visuals: bool, display_name: str | None = None) -> tuple[list[str], list[str], list[str], list[str]]:
    """Return (critical_errors, warnings, cad_bim_issues, rendered_pngs) for a .dxf file."""
    label = display_name or path
    crit: list[str] = []
    warns: list[str] = []
    cad_issues: list[str] = []
    pngs: list[str] = []

    try:
        with open(path, "rb") as f:
            raw_dxf = f.read(2 * 1024 * 1024)
        file_sz = _os.path.getsize(path)
        if file_sz < 120:
            msg = (
                f"Empty/stub DXF deliverable {label} ({file_sz} B): contains no engineering drawing "
                "geometry or schedule entities — build real CAD entities (LWPOLYLINE/LINE/TEXT/MTEXT) via ezdxf."
            )
            cad_issues.append(msg)
            crit.append(msg)
            return crit, warns, cad_issues, pngs
    except OSError as exc:
        msg = f"Unreadable DXF file {label}: {exc}"
        cad_issues.append(msg)
        crit.append(msg)
        return crit, warns, cad_issues, pngs

    try:
        import ezdxf  # type: ignore
    except ImportError:
        dxf_upper = raw_dxf.decode("latin-1", errors="ignore").upper()
        if not _re.search(
            r"\b(?:LINE|LWPOLYLINE|POLYLINE|CIRCLE|ARC|TEXT|MTEXT|INSERT|SOLID|HATCH|DIMENSION|LEADER|3DFACE|MESH)\b",
            dxf_upper,
        ):
            msg = f"Empty DXF deliverable {label}: contains zero recognizable CAD entity records."
            cad_issues.append(msg)
            crit.append(msg)
        return crit, warns, cad_issues, pngs

    try:
        doc = ezdxf.readfile(path)
        auditor = doc.audit()
        if auditor.has_errors:
            err_Samples = [str(e) for e in auditor.errors[:5]]
            msg = f"DXF audit failed ({len(auditor.errors)} error(s)) in {label}: {'; '.join(err_Samples)}"
            cad_issues.append(msg)
            crit.append(msg)
        if auditor.fixes:
            fix_msg = f"DXF audit noted {len(auditor.fixes)} minor fixable notice(s) in {label}"
            cad_issues.append(fix_msg)
            warns.append(fix_msg)
        total_entities = len(doc.modelspace()) + sum(
            len(lyt) for lyt in doc.layouts if lyt.name.lower() != "model"
        )
        if total_entities == 0:
            e_msg = (
                f"Empty DXF drawing {label}: contains 0 modelspace/paperspace CAD entities "
                "(stub file — draw actual plan geometry/schedule entities before packaging)."
            )
            cad_issues.append(e_msg)
            crit.append(e_msg)
        insunits = doc.header.get("$INSUNITS", 0)
        if insunits == 0:
            u_msg = f"DXF {label} has $INSUNITS=0 (Unitless); confirm drawing coordinate scale."
            warns.append(u_msg)
        else:
            measurement = doc.header.get("$MEASUREMENT", None)
            if measurement == 0 and insunits in (4, 5, 6, 7):
                warns.append(
                    f"[DXF_UNITS_MISMATCH] DXF {label} has $MEASUREMENT=0 (Imperial) but $INSUNITS={insunits} (Metric)."
                )
            elif measurement == 1 and insunits in (1, 2, 3):
                warns.append(
                    f"[DXF_UNITS_MISMATCH] DXF {label} has $MEASUREMENT=1 (Metric) but $INSUNITS={insunits} (Imperial)."
                )

        # X-19: Closed LWPOLYLINE Shoelace degenerate-area check (skip title-block/annotation layers)
        try:
            degen_count = 0
            for ent in doc.modelspace().query("LWPOLYLINE"):
                if not getattr(ent, "closed", False):
                    continue
                lyr = str(getattr(ent.dxf, "layer", "") or "").lower()
                if any(tok in lyr for tok in ("title", "border", "anno", "text", "defpoints")):
                    continue
                pts_2d = [(float(p[0]), float(p[1])) for p in ent.get_points("xy")]
                if len(pts_2d) >= 3:
                    area2 = 0.0
                    for idx_p in range(len(pts_2d)):
                        x1, y1 = pts_2d[idx_p]
                        x2, y2 = pts_2d[(idx_p + 1) % len(pts_2d)]
                        area2 += x1 * y2 - x2 * y1
                    if abs(area2) * 0.5 <= 1e-12:
                        degen_count += 1
            if degen_count > 0:
                warns.append(
                    f"[DXF_DEGENERATE_POLYLINE] DXF {label} has {degen_count} closed LWPOLYLINE(s) with zero Shoelace area."
                )
        except Exception:
            pass

        # G-04: Detect DXF DIMENSION text overrides that contradict measured CAD geometry
        try:
            dim_mismatches: list[str] = []
            for ent in doc.modelspace().query("DIMENSION"):
                override_raw = str(getattr(ent.dxf, "text", "") or "").strip()
                if not override_raw or "<>" in override_raw:
                    continue
                num_m = _re.search(r"-?\d+(?:\.\d+)?", override_raw.replace(",", ""))
                if not num_m:
                    continue
                ov_val = float(num_m.group(0))
                meas_raw = getattr(ent.dxf, "actual_measurement", None)
                if meas_raw is None or float(meas_raw) <= 1e-6:
                    get_m = getattr(ent, "get_measurement", None)
                    if callable(get_m):
                        try:
                            meas_raw = get_m()
                        except Exception:
                            meas_raw = None
                if meas_raw is None:
                    continue
                meas_val = float(meas_raw)
                if meas_val > 1e-6 and ov_val > 1e-6:
                    rel_err = abs(ov_val - meas_val) / max(abs(ov_val), abs(meas_val))
                    if rel_err > 0.01 and abs(ov_val - meas_val) > 0.01:
                        dim_mismatches.append(f"text={override_raw!r} vs geom={meas_val:.4g}")
            if dim_mismatches:
                warns.append(
                    f"[DXF_DIM_OVERRIDE_MISMATCH] DXF {label} has {len(dim_mismatches)} DIMENSION entity "
                    f"text override(s) disagreeing with measured geometry ({'; '.join(dim_mismatches[:4])}). "
                    "Use associative `<>` dimensions or fix CAD geometry to match stated dimensions."
                )
        except Exception:
            pass

        if render_visuals:
            try:
                import matplotlib  # type: ignore
                matplotlib.use("Agg")
                import matplotlib.pyplot as plt  # type: ignore
                from ezdxf.addons.drawing import Frontend, RenderContext  # type: ignore
                from ezdxf.addons.drawing.matplotlib import MatplotlibBackend  # type: ignore

                _os.makedirs(renders_dir, exist_ok=True)
                stem_hash = _hashlib.md5(label.encode("utf-8", errors="replace")).hexdigest()[:6]
                stem = _Path(path).stem
                out_png = _os.path.join(renders_dir, f"{stem}_{stem_hash}_dxf.png")
                fig = plt.figure(figsize=(10, 8), dpi=200)
                ax = fig.add_axes([0, 0, 1, 1])
                ctx = RenderContext(doc)
                backend = MatplotlibBackend(ax)
                Frontend(ctx, backend).draw_layout(doc.modelspace(), finalize=True)
                fig.savefig(out_png, dpi=200)
                plt.close(fig)
                if _os.path.isfile(out_png) and _os.path.getsize(out_png) > 0:
                    pngs.append(out_png)
            except Exception as render_exc:
                warns.append(f"DXF visual render skipped for {label}: {render_exc}")
    except Exception as exc:
        msg = f"DXF corrupt or unreadable ({label}): {exc}"
        cad_issues.append(msg)
        crit.append(msg)

    return crit, warns, cad_issues, pngs


def _audit_python_file(path: str, display_name: str | None = None) -> list[str]:
    """Verify Python syntax of a modified/created .py deliverable via ast.parse."""
    label = display_name or path
    try:
        with open(path, "rb") as f:
            src_bytes = f.read()
        _ast.parse(src_bytes, filename=label)
        return []
    except SyntaxError as exc:
        lineno = exc.lineno or "?"
        col = exc.offset or "?"
        return [
            f"Python SyntaxError in deliverable {label} (line {lineno}, col {col}): {exc.msg}"
        ]
    except (UnicodeDecodeError, ValueError) as exc:
        return [f"Python source/syntax error in deliverable {label}: {exc}"]
    except OSError as exc:
        return [f"Unreadable Python deliverable {label}: {exc}"]


def _audit_ifc_file(path: str, display_name: str | None = None) -> tuple[list[str], list[str], list[str]]:
    """Return (critical_errors, warnings, cad_bim_issues) for an .ifc file."""
    label = display_name or path
    crit: list[str] = []
    warns: list[str] = []
    cad_issues: list[str] = []

    try:
        with open(path, "rb") as f:
            raw_ifc = f.read(32 * 1024 * 1024)
        head = raw_ifc[:4096]
        if b"ISO-10303-21" not in head and b"ifcXML" not in head:
            msg = f"IFC file {label} lacks ISO-10303-21 / ifcXML header."
            cad_issues.append(msg)
            crit.append(msg)
            return crit, warns, cad_issues
        if b"ISO-10303-21" in head:
            txt_upper = raw_ifc.decode("latin-1", errors="ignore").upper()
            if "END-ISO-10303-21;" not in txt_upper:
                msg = (
                    f"IFC file {label} is truncated or malformed STEP: missing 'END-ISO-10303-21;' footer."
                )
                cad_issues.append(msg)
                crit.append(msg)
            if len(_re.findall(r"(?m)^\s*DATA\s*;", txt_upper)) > 1 or "PAYLOAD_START" in txt_upper:
                msg = (
                    f"IFC file {label} contains multiple DATA; sections or raw JSON comment payloads "
                    "(use ifcopenshell or eng_toolkit.create_ifc4_project_skeleton / add_ifc_extruded_box)."
                )
                cad_issues.append(msg)
                crit.append(msg)
            bad_step_ent = _re.search(
                r"\b(IFCBEGINNINGENTITY|IFCAPPLICATIONDEFINITION|IFCRELATIONSHIP)\s*\(",
                txt_upper,
            )
            if bad_step_ent:
                msg = (
                    f"IFC file {label} instantiates invalid/hallucinated STEP entity "
                    f"{bad_step_ent.group(1)!r} (use ifcopenshell or eng_toolkit IFC4 helpers)."
                )
                cad_issues.append(msg)
                crit.append(msg)
            if crit:
                return crit, warns, cad_issues
    except Exception as exc:
        msg = f"Failed reading IFC file {label}: {exc}"
        cad_issues.append(msg)
        crit.append(msg)
        return crit, warns, cad_issues

    try:
        import ifcopenshell  # type: ignore
    except ImportError:
        if b"ISO-10303-21" in head:
            txt_upper = raw_ifc.decode("latin-1", errors="ignore").upper()
            if "IFCPROJECT(" not in txt_upper:
                m1 = f"IFC file {label} contains no IfcProject entity."
                cad_issues.append(m1)
                crit.append(m1)
            if "IFCSITE(" not in txt_upper and "IFCBUILDING(" not in txt_upper:
                m2 = f"IFC file {label} contains neither IfcSite nor IfcBuilding spatial root."
                cad_issues.append(m2)
                crit.append(m2)
            if "IFCPRODUCTDEFINITIONSHAPE(" not in txt_upper:
                m3 = (
                    f"IFC file {label} contains zero IfcProductDefinitionShape 3D geometry representations "
                    "(skeleton-only IFC written without physical geometry)."
                )
                cad_issues.append(m3)
                crit.append(m3)
        return crit, warns, cad_issues

    try:
        ifc = ifcopenshell.open(path)
        projects = ifc.by_type("IfcProject")
        if not projects:
            msg = f"IFC file {path} contains no IfcProject entity."
            cad_issues.append(msg)
            crit.append(msg)

        sites_or_bldgs = list(ifc.by_type("IfcSite")) + list(ifc.by_type("IfcBuilding"))
        if not sites_or_bldgs:
            msg = f"IFC file {path} contains neither IfcSite nor IfcBuilding spatial root."
            cad_issues.append(msg)
            crit.append(msg)

        products = list(ifc.by_type("IfcProduct"))
        if len(products) < 2:
            p_msg = (
                f"IFC file {path} contains fewer than 2 IfcProduct elements "
                f"(found {len(products)}; empty or incomplete IFC deliverable)."
            )
            cad_issues.append(p_msg)
            crit.append(p_msg)

        # X-20: IfcUnitAssignment LENGTHUNIT & IfcElementQuantity finite positive check
        try:
            if projects:
                u_ctx = getattr(projects[0], "UnitsInContext", None)
                u_list = getattr(u_ctx, "Units", None) or ()
                has_len_unit = any(
                    getattr(u, "UnitType", None) == "LENGTHUNIT" for u in u_list
                )
                if not has_len_unit:
                    warns.append(
                        f"[IFC_MISSING_LENGTHUNIT] IFC {label} lacks LENGTHUNIT in IfcProject.UnitsInContext."
                    )
            bad_qty = 0
            for qset in ifc.by_type("IfcElementQuantity"):
                for q in getattr(qset, "Quantities", None) or ():
                    for attr in ("LengthValue", "AreaValue", "VolumeValue", "WeightValue", "CountValue"):
                        val = getattr(q, attr, None)
                        if val is not None:
                            try:
                                fv = float(val)
                                if not (fv > 0.0) or fv != fv:
                                    bad_qty += 1
                            except (TypeError, ValueError):
                                bad_qty += 1
            if bad_qty > 0:
                warns.append(
                    f"[IFC_INVALID_QUANTITY] IFC {label} has {bad_qty} non-positive or NaN IfcElementQuantity value(s)."
                )
        except Exception:
            pass

        represented_products = [
            p for p in products if getattr(p, "Representation", None) is not None
        ]
        if not represented_products:
            r_msg = (
                f"IFC file {path} contains zero IfcProduct elements with a 3D Representation "
                "(skeleton-only IFC written without physical geometry)."
            )
            cad_issues.append(r_msg)
            crit.append(r_msg)

        try:
            import ifcopenshell.validate as _ifc_validate  # type: ignore

            _val_logger: Any
            if hasattr(_ifc_validate, "json_logger"):
                _val_logger = _ifc_validate.json_logger()
            else:
                import logging as _logging

                class _ListLogHandler(_logging.Handler):
                    def __init__(self) -> None:
                        super().__init__()
                        self.statements: list[dict[str, Any]] = []

                    def emit(self, record: Any) -> None:
                        self.statements.append(
                            {
                                "level": str(getattr(record, "levelname", "ERROR")),
                                "message": self.format(record),
                            }
                        )

                _val_logger = _logging.getLogger("vanguard.ifc_validate")
                _val_logger.handlers.clear()
                _val_logger.propagate = False
                _val_logger.setLevel(_logging.WARNING)
                _lh = _ListLogHandler()
                _val_logger.addHandler(_lh)
                _val_logger.statements = _lh.statements  # type: ignore[attr-defined]

            try:
                _ifc_validate.validate(ifc, _val_logger, express_rules=True)
            except TypeError:
                _ifc_validate.validate(ifc, _val_logger)

            raw_stmts = list(getattr(_val_logger, "statements", []) or [])
            val_errs: list[str] = []
            val_warns: list[str] = []
            for st in raw_stmts:
                if isinstance(st, dict):
                    lvl = str(st.get("level") or "ERROR").upper()
                    msg_txt = str(st.get("message") or st.get("description") or st).strip()
                    inst = st.get("instance")
                    inst_tag = f" ({inst})" if inst else ""
                    formatted = f"{msg_txt}{inst_tag}"
                else:
                    lvl = "ERROR"
                    formatted = str(st).strip()
                if not formatted:
                    continue
                if lvl in ("WARNING", "WARN", "INFO"):
                    val_warns.append(formatted)
                else:
                    val_errs.append(formatted)
            if val_errs:
                preview = "; ".join(val_errs[:6])
                extra = f" (+{len(val_errs) - 6} more)" if len(val_errs) > 6 else ""
                v_msg = (
                    f"IFC EXPRESS schema validation failed ({len(val_errs)} error(s)) in {label}: "
                    f"{preview}{extra}"
                )
                cad_issues.append(v_msg)
                crit.append(v_msg)
            if val_warns:
                w_preview = "; ".join(val_warns[:4])
                warns.append(
                    f"IFC EXPRESS validation noted {len(val_warns)} warning(s) in {label}: {w_preview}"
                )
        except ImportError:
            pass
        except Exception as val_exc:
            warns.append(f"IFC EXPRESS validation skipped for {label}: {val_exc}")

        if products:
            try:
                import ifcopenshell.geom  # type: ignore

                settings = ifcopenshell.geom.settings()
                try:
                    settings.set("use-world-coords", True)
                except Exception:
                    settings.set(settings.USE_WORLD_COORDS, True)
                tree = ifcopenshell.geom.tree()
                iterator = ifcopenshell.geom.iterator(settings, ifc)
                added = 0
                if iterator.initialize():
                    while True:
                        tree.add_element(iterator.get_native())
                        added += 1
                        if not iterator.next():
                            break
                if added >= 2 and hasattr(tree, "clash_intersection_many"):
                    flow_elems = list(ifc.by_type("IfcDistributionElement"))
                    bldg_elems = list(ifc.by_type("IfcBuildingElement"))

                    def _clash_pair_label(c_obj: Any) -> str:
                        try:
                            ea = getattr(c_obj, "a", None)
                            eb = getattr(c_obj, "b", None)
                            na = getattr(ea, "Name", None) or getattr(ea, "GlobalId", None) or str(ea)
                            nb = getattr(eb, "Name", None) or getattr(eb, "GlobalId", None) or str(eb)
                            if callable(getattr(ea, "get_argument", None)):
                                na = ea.get_argument("Name") or na
                            if callable(getattr(eb, "get_argument", None)):
                                nb = eb.get_argument("Name") or nb
                            return f"{na} x {nb}"
                        except Exception:
                            return str(c_obj)[:60]

                    if flow_elems and bldg_elems:
                        clashes = tree.clash_intersection_many(
                            flow_elems,
                            bldg_elems,
                            tolerance=0.002,
                            check_all=True,
                        )
                        if clashes:
                            sample_pairs = ", ".join(_clash_pair_label(c) for c in list(clashes)[:5])
                            c_msg = (
                                f"IFC geometric clash detected in {label}: "
                                f"{len(clashes)} intersection(s) between MEP distribution and building elements "
                                f"(sample: {sample_pairs})."
                            )
                            cad_issues.append(c_msg)
                            crit.append(c_msg)
                    if len(flow_elems) >= 2:
                        mep_clashes = tree.clash_intersection_many(
                            flow_elems,
                            flow_elems,
                            tolerance=0.005,
                            check_all=True,
                        )
                        if mep_clashes:
                            sample_mep = ", ".join(_clash_pair_label(c) for c in list(mep_clashes)[:5])
                            m_msg = (
                                f"IFC MEP-to-MEP clash detected in {label}: "
                                f"{len(mep_clashes)} intersection(s) among IfcDistributionElement pairs "
                                f"(sample: {sample_mep}); verify unintended cross-service overlaps."
                            )
                            cad_issues.append(m_msg)
                            warns.append(m_msg)
            except Exception as geom_exc:
                warns.append(f"IFC geometry tree check skipped for {label}: {geom_exc}")
    except Exception as exc:
        msg = f"IFC corrupt or failed to parse ({path}): {exc}"
        cad_issues.append(msg)
        crit.append(msg)

    return crit, warns, cad_issues


def _render_pdf_pages(path: str, renders_dir: str, prefix: str | None = None, max_pages: int = 2) -> tuple[list[str], list[str], list[str]]:
    """Render up to first ``max_pages`` of a PDF via PyMuPDF (fitz) if installed."""
    crit: list[str] = []
    warns: list[str] = []
    pngs: list[str] = []

    try:
        with open(path, "rb") as f:
            head = f.read(1024)
        if b"%PDF-" not in head:
            crit.append(f"Corrupt PDF file {path}: missing %PDF- header.")
            return crit, warns, pngs
    except Exception as exc:
        crit.append(f"Unreadable PDF file {path}: {exc}")
        return crit, warns, pngs

    try:
        import fitz  # type: ignore
    except ImportError:
        return crit, warns, pngs

    doc = None
    try:
        doc = fitz.open(path)
        if len(doc) == 0:
            crit.append(f"PDF file {path} has 0 pages.")
            return crit, warns, pngs
        _os.makedirs(renders_dir, exist_ok=True)
        stem_hash = _hashlib.md5(path.encode("utf-8", errors="replace")).hexdigest()[:6]
        base = prefix or f"{_Path(path).stem}_{stem_hash}"
        for page_idx in range(min(max_pages, len(doc))):
            page = doc[page_idx]
            pix = page.get_pixmap(dpi=150)
            out_png = _os.path.join(renders_dir, f"{base}_p{page_idx + 1}.png")
            pix.save(out_png)
            if _os.path.isfile(out_png) and _os.path.getsize(out_png) > 0:
                pngs.append(out_png)
    except Exception as exc:
        crit.append(f"Failed to open/render PDF {path}: {exc}")
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass
    return crit, warns, pngs


def _audit_docx_file(
    path: str,
    recalc_dir: str,
    renders_dir: str,
    render_visuals: bool,
    superseded_basenames: set[str] | None = None,
    check_silent_exclusion: bool = True,
) -> tuple[list[str], list[str], list[str]]:
    """Check .docx OOXML validity and optionally render first 3 pages via soffice + fitz."""
    crit: list[str] = []
    warns: list[str] = []
    pngs: list[str] = []

    try:
        with _zipfile.ZipFile(path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                crit.append(f"Corrupt .docx archive {path}: bad CRC on member {bad!r}")
                return crit, warns, pngs
            if "word/document.xml" not in zf.namelist():
                crit.append(f"Invalid .docx file {path}: missing word/document.xml")
                return crit, warns, pngs
            # X-18: Broken Word field-code errors across document, headers, and footers
            _fld_err_re = _re.compile(
                r"Error!\s*(?:Reference source not found|Bookmark not defined|Not a valid bookmark self-reference|Syntax error)"
                r"|!Undefined Bookmark",
                _re.IGNORECASE,
            )
            for _mname in zf.namelist():
                if _mname.startswith("word/") and _mname.endswith(".xml") and (
                    _mname == "word/document.xml"
                    or _mname.startswith("word/header")
                    or _mname.startswith("word/footer")
                ):
                    try:
                        _xroot = _ET.fromstring(zf.read(_mname))
                        _para_txt = " ".join(
                            "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t") or t.tag == "t")
                            for p in _xroot.iter()
                            if p.tag.endswith("}p") or p.tag == "p"
                        )
                        _fm = _fld_err_re.search(_para_txt)
                        if _fm:
                            crit.append(
                                f"[DOCX_BROKEN_FIELD] DOCX {path} ({_mname}) contains broken Word field text: {_fm.group(0)!r}"
                            )
                            break
                    except Exception:
                        pass
        docx_txt = _extract_docx_text_stdlib(path)
        crit.extend(_scan_text_for_placeholders(docx_txt, path, check_mustache=True))
        warns.extend(
            _audit_narrative_report_text(
                path,
                _os.path.basename(path),
                docx_txt,
                superseded_basenames=superseded_basenames,
                check_silent_exclusion=check_silent_exclusion,
            )
        )
    except Exception as exc:
        crit.append(f"Corrupt or unreadable .docx file {path}: {exc}")
        return crit, warns, pngs

    if render_visuals:
        soffice_bin = _shutil.which("soffice")
        if soffice_bin:
            try:
                import fitz  # noqa: F401  # type: ignore

                stem_hash = _hashlib.md5(path.encode("utf-8", errors="replace")).hexdigest()[:8]
                work_sub = _os.path.join(recalc_dir, f"docx_{stem_hash}")
                lo_prof = _os.path.join(work_sub, "lo_profile")
                out_sub = _os.path.join(work_sub, "pdf")
                _os.makedirs(lo_prof, exist_ok=True)
                _os.makedirs(out_sub, exist_ok=True)
                src_copy = _os.path.join(work_sub, _os.path.basename(path))
                _shutil.copy2(path, src_copy)
                prof_uri = _Path(lo_prof).resolve().as_uri()
                _subprocess.run(
                    [
                        soffice_bin,
                        f"-env:UserInstallation={prof_uri}",
                        "--headless",
                        "--convert-to",
                        "pdf",
                        "--outdir",
                        out_sub,
                        src_copy,
                    ],
                    stdout=_subprocess.PIPE,
                    stderr=_subprocess.PIPE,
                    timeout=45,
                    check=False,
                )
                pdf_path = _os.path.join(out_sub, f"{_Path(path).stem}.pdf")
                if _os.path.isfile(pdf_path):
                    _, p_warns, p_pngs = _render_pdf_pages(
                        pdf_path,
                        renders_dir,
                        prefix=f"{_Path(path).stem}_{stem_hash}_docx",
                        max_pages=2,
                    )
                    warns.extend(p_warns)
                    pngs.extend(p_pngs)
            except ImportError:
                pass
            except Exception as exc:
                warns.append(f"DOCX visual render skipped for {path}: {exc}")

    return crit, warns, pngs


def _find_sibling_templates_dir(deliverable_path: str) -> _Path | None:
    """Locate `<proj>/templates/` directory adjacent to `<proj>/output/submission.zip` if present."""
    cur = _Path(deliverable_path).parent
    for _ in range(4):
        cand = cur / "templates"
        try:
            if cand.is_dir():
                return cand
        except OSError:
            pass
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def _extract_xlsx_sheet_names_stdlib(xlsx_bytes: bytes) -> list[str]:
    """Extract ordered worksheet names from `xl/workbook.xml` via pure Python stdlib."""
    names: list[str] = []
    try:
        with _zipfile.ZipFile(_io.BytesIO(xlsx_bytes), "r") as xzf:
            if "xl/workbook.xml" not in xzf.namelist():
                return names
            root = _ET.fromstring(xzf.read("xl/workbook.xml"))
            for elem in root.iter():
                if elem.tag.endswith("sheet"):
                    nm = elem.attrib.get("name")
                    if nm:
                        names.append(nm)
    except Exception:
        return []
    return names


def _audit_template_member_parity(
    tpl_dir: _Path | None,
    zip_path: str,
    member_name: str,
    raw_bytes: bytes,
) -> tuple[list[str], list[str]]:
    """Task-agnostic parity check between a deliverable member and workspace `templates/` schemas."""
    crit: list[str] = []
    warns: list[str] = []
    bname = _posixpath.basename(member_name.rstrip("/"))
    stem, ext = _posixpath.splitext(bname)
    ext = ext.lower()

    if ext == ".json" and not bname.lower().endswith(".schema.json"):
        try:
            sub_obj = _json.loads(raw_bytes.decode("utf-8-sig"))
        except Exception as exc:
            crit.append(f"Invalid JSON in deliverable {zip_path}::{member_name}: {exc}")
            return crit, warns
        if tpl_dir is not None and isinstance(sub_obj, dict):
            tpl_json = tpl_dir / bname
            if tpl_json.is_file():
                try:
                    tpl_obj = _json.loads(tpl_json.read_text(encoding="utf-8-sig"))
                    if isinstance(tpl_obj, dict):
                        missing_keys = [k for k in tpl_obj.keys() if k not in sub_obj]
                        if missing_keys:
                            crit.append(
                                f"Template JSON key mismatch in {zip_path}::{member_name}: "
                                f"missing required top-level key(s) {missing_keys[:10]} from {tpl_json}. "
                                f"Load {tpl_json} and preserve all template keys!"
                            )
                except Exception:
                    pass

    elif ext == ".csv":
        txt_csv = raw_bytes.decode("utf-8", errors="replace")
        if txt_csv.startswith("\ufeff"):
            warns.append(
                f"UTF-8 BOM detected at start of CSV {zip_path}::{member_name}; save with encoding='utf-8' (no BOM)."
            )
            txt_csv = txt_csv.lstrip("\ufeff")
        try:
            rows = list(_csv.reader(_io.StringIO(txt_csv)))
        except Exception as exc:
            crit.append(f"Malformed CSV in {zip_path}::{member_name}: {exc}")
            return crit, warns
        if not rows or not any(c.strip() for c in rows[0]):
            crit.append(f"Empty CSV header in {zip_path}::{member_name}.")
            return crit, warns
        header = [c.strip() for c in rows[0]]
        if any(c.startswith("Unnamed:") for c in header):
            crit.append(
                f"Pandas index column ('Unnamed: 0') leaked into CSV {zip_path}::{member_name}; "
                "re-export with index=False!"
            )
        if tpl_dir is not None:
            tpl_schema = tpl_dir / f"{stem}.schema.json"
            if tpl_schema.is_file():
                try:
                    sch = _json.loads(tpl_schema.read_text(encoding="utf-8-sig"))
                    item_sch = sch.get("items") if isinstance(sch, dict) and isinstance(sch.get("items"), dict) else sch
                    req_cols = item_sch.get("required") if isinstance(item_sch, dict) else None
                    if isinstance(req_cols, list) and req_cols:
                        hdr_fold = {c.casefold() for c in header}
                        missing_cols = [str(rc) for rc in req_cols if str(rc).strip().casefold() not in hdr_fold]
                        if missing_cols:
                            crit.append(
                                f"CSV header mismatch in {zip_path}::{member_name} against {tpl_schema}: "
                                f"missing required column(s) {missing_cols[:10]} (found {header[:12]})."
                            )
                except Exception:
                    pass

    elif ext == ".xlsx" and tpl_dir is not None:
        tpl_xlsx = tpl_dir / bname
        if not tpl_xlsx.is_file():
            alt_tpl = tpl_dir / f"{stem}_template.xlsx"
            if alt_tpl.is_file():
                tpl_xlsx = alt_tpl
        if tpl_xlsx.is_file():
            try:
                tpl_sheets = _extract_xlsx_sheet_names_stdlib(tpl_xlsx.read_bytes())
                sub_sheets = _extract_xlsx_sheet_names_stdlib(raw_bytes)
                if tpl_sheets and sub_sheets:
                    missing_sheets = [s for s in tpl_sheets if s not in sub_sheets]
                    if missing_sheets:
                        crit.append(
                            f"Template XLSX sheet mismatch in {zip_path}::{member_name}: "
                            f"missing required worksheet(s) {missing_sheets} from {tpl_xlsx} "
                            f"(submitted sheets: {sub_sheets}). Start from {tpl_xlsx}!"
                        )
            except Exception:
                pass

    return crit, warns


_CONSTRAINT_REG_FILENAME_RE = _re.compile(
    r"(?:constraint|requirement|criteria|compliance|code)[_-]?register\.(?:csv|xlsx|json)$",
    _re.IGNORECASE,
)
_REG_PLACEHOLDER_CELL_RE = _re.compile(
    r"^(?:\[?\s*(?:tbd|todo|n/?a|pending|insert|placeholder|xxx|\?\?\?)\s*\]?)$",
    _re.IGNORECASE,
)


def _load_superseded_basenames(scratch_root: str) -> set[str]:
    """Load excluded superseded/distractor basenames from `<scratch_root>/corpus_triage.json`."""
    triage_path = _os.path.join(scratch_root, "corpus_triage.json")
    if not _os.path.isfile(triage_path):
        return set()
    try:
        with open(triage_path, "r", encoding="utf-8-sig", errors="replace") as f:
            data = _json.load(f)
    except Exception:
        return set()
    if not isinstance(data, dict):
        return set()
    raw_items = data.get("superseded_or_distractor_files")
    if not isinstance(raw_items, list):
        return set()
    names: set[str] = set()
    for item in raw_items:
        cand = ""
        if isinstance(item, str):
            cand = item
        elif isinstance(item, dict):
            for k in ("file", "path", "filename", "name", "document"):
                if isinstance(item.get(k), str) and item[k].strip():
                    cand = item[k]
                    break
        if cand:
            bname = _posixpath.basename(cand.replace("\\", "/").strip()).lower()
            if len(bname) >= 6:
                names.add(bname)
    return names


def _parse_register_rows_from_bytes(
    ext: str, raw_bytes: bytes
) -> tuple[list[str], list[list[str]]]:
    """Parse `(headers, data_rows)` from a `.csv`, `.json`, or `.xlsx` register deliverable."""
    if ext == ".csv":
        txt = raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")
        raw_rows = [
            [str(c or "").strip() for c in r]
            for r in _csv.reader(_io.StringIO(txt))
            if any(str(c or "").strip() for c in r)
        ]
        if not raw_rows:
            return [], []
        return raw_rows[0], raw_rows[1:]

    if ext == ".json":
        try:
            obj = _json.loads(raw_bytes.decode("utf-8-sig", errors="replace"))
        except Exception:
            return [], []
        rec_list: list[Any] = []
        if isinstance(obj, list):
            rec_list = obj
        elif isinstance(obj, dict):
            for k in ("rows", "constraints", "requirements", "items", "register"):
                if isinstance(obj.get(k), list):
                    rec_list = obj[k]
                    break
        dict_recs = [r for r in rec_list if isinstance(r, dict)]
        if not dict_recs:
            return [], []
        hdrs: list[str] = []
        for rec in dict_recs:
            for k in rec.keys():
                ks = str(k)
                if ks not in hdrs:
                    hdrs.append(ks)
        rows_out = [[str(rec.get(h, "") or "").strip() for h in hdrs] for rec in dict_recs]
        return hdrs, rows_out

    if ext == ".xlsx":
        try:
            import openpyxl  # type: ignore

            wb = openpyxl.load_workbook(_io.BytesIO(raw_bytes), data_only=True)
            try:
                chosen = wb.sheetnames[0]
                for sn in wb.sheetnames:
                    if any(tok in sn.lower() for tok in ("register", "constraint", "criteria", "requirement")):
                        chosen = sn
                        break
                ws = wb[chosen]
                all_r: list[list[str]] = []
                for row in ws.iter_rows(values_only=True):
                    vals = [("" if v is None else str(v).strip()) for v in row]
                    if any(vals):
                        all_r.append(vals)
                if not all_r:
                    return [], []
                hdr_idx = 0
                if (
                    len(all_r) >= 2
                    and sum(1 for c in all_r[0] if c) <= 1
                    and sum(1 for c in all_r[1] if c) >= 3
                ):
                    hdr_idx = 1
                return all_r[hdr_idx], all_r[hdr_idx + 1 :]
            finally:
                wb.close()
        except Exception:
            # Pure-stdlib OOXML fallback: count populated `<row>` elements in first sheet
            try:
                with _zipfile.ZipFile(_io.BytesIO(raw_bytes), "r") as zf:
                    sh_members = sorted(
                        n for n in zf.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")
                    )
                    if not sh_members:
                        return [], []
                    shared: list[str] = []
                    if "xl/sharedStrings.xml" in zf.namelist():
                        ss_r = _ET.fromstring(zf.read("xl/sharedStrings.xml"))
                        for si in ss_r:
                            if _xml_local_name(si.tag) != "si":
                                continue
                            _parts_ss: list[str] = []
                            for _ch_ss in si:
                                _cln_ss = _xml_local_name(_ch_ss.tag)
                                if _cln_ss == "t" and _ch_ss.text:
                                    _parts_ss.append(_ch_ss.text)
                                elif _cln_ss == "r":
                                    for _sub_ss in _ch_ss:
                                        if _xml_local_name(_sub_ss.tag) == "t" and _sub_ss.text:
                                            _parts_ss.append(_sub_ss.text)
                            shared.append("".join(_parts_ss))
                    ws_r = _ET.fromstring(zf.read(sh_members[0]))
                    all_r2: list[list[str]] = []
                    for row_el in ws_r.iter():
                        if _xml_local_name(row_el.tag) != "row":
                            continue
                        rvals: list[str] = []
                        for c_el in row_el:
                            if _xml_local_name(c_el.tag) != "c":
                                continue
                            ct = c_el.attrib.get("t", "")
                            v_txt = ""
                            for ch in c_el:
                                ln = _xml_local_name(ch.tag)
                                if ln == "v" and ch.text:
                                    v_txt = ch.text
                                elif ln == "is":
                                    v_txt = "".join(
                                        t.text or "" for t in ch.iter() if _xml_local_name(t.tag) == "t"
                                    )
                            if ct == "s" and v_txt.isdigit() and int(v_txt) < len(shared):
                                v_txt = shared[int(v_txt)]
                            rvals.append(v_txt.strip())
                        if any(rvals):
                            all_r2.append(rvals)
                    if not all_r2:
                        return [], []
                    return all_r2[0], all_r2[1:]
            except Exception:
                return [], []
    return [], []


def _audit_constraint_register_deliverable(
    display_name: str,
    bname: str,
    ext: str,
    raw_bytes: bytes,
    superseded_basenames: set[str],
) -> tuple[list[str], list[str]]:
    """Deterministic Gate 1 anti-'register forfeit' audit for constraint/criteria registers."""
    if not _CONSTRAINT_REG_FILENAME_RE.search(bname):
        return [], []
    crit: list[str] = []
    warns: list[str] = []

    headers, data_rows = _parse_register_rows_from_bytes(ext, raw_bytes)
    n_rows = len(data_rows)
    if n_rows < 8:
        crit.append(
            f"Stub/incomplete constraint register {display_name} has only {n_rows} data row(s) "
            "(< 8 minimum): a sparse constraint register causes 'register forfeit' across ALL "
            "omitted engineering families! Extract EVERY governing numeric constraint (1 atomic "
            "requirement per row with authoritative governing document, exact section/clause, "
            "numeric limit, unit, and HARD/SOFT classification; target 20-45+ atomic rows across "
            "all governing project specs/addenda/memos/criteria, excluding superseded files)."
        )
    elif n_rows < 20:
        warns.append(
            f"Constraint register {display_name} has {n_rows} data row(s) (< 20 target): verify zero governing "
            "specs, addenda, correspondence memos, site instructions, SDS/safety rules, utility/water/soil/climate "
            "criteria, or equipment schedules were omitted (missing binding IDs trigger 'register forfeit' across downstream checks)."
        )

    if headers and data_rows:
        hdr_low = [h.lower() for h in headers]

        def _is_id_col(h_name: str) -> bool:
            h_s = h_name.strip()
            return h_s == "id" or h_s.endswith("_id") or h_s.endswith(" id") or h_s.endswith("-id")

        source_cols = [
            i
            for i, h in enumerate(hdr_low)
            if not _is_id_col(h)
            and any(k in h for k in ("source", "document", "doc", "reference", "authority", "basis"))
        ]
        req_cols = [
            i
            for i, h in enumerate(hdr_low)
            if not _is_id_col(h)
            and any(k in h for k in ("requirement", "constraint", "description", "criterion", "rule", "parameter"))
        ]
        bad_blank_rows: list[int] = []
        superseded_hits: list[str] = []

        for r_idx, row in enumerate(data_rows, start=2):
            for col_i in source_cols[:1] + req_cols[:1]:
                cell = row[col_i] if col_i < len(row) else ""
                if not cell or _REG_PLACEHOLDER_CELL_RE.match(cell):
                    bad_blank_rows.append(r_idx)
                    break
            if superseded_basenames:
                check_cols = source_cols if source_cols else list(range(len(row)))
                row_text = " ".join(row[i] for i in check_cols if i < len(row))
                row_low = row_text.lower()
                if "superseded" not in row_low and "excluded" not in row_low:
                    for sup in superseded_basenames:
                        if sup in row_low:
                            superseded_hits.append(f"Row {r_idx} ({sup})")
                            break

        if bad_blank_rows:
            sample_r = ", ".join(str(x) for x in bad_blank_rows[:8])
            more_r = f" (+{len(bad_blank_rows) - 8} more)" if len(bad_blank_rows) > 8 else ""
            crit.append(
                f"Constraint register {display_name} has blank/placeholder source or requirement "
                f"field(s) at row(s) {sample_r}{more_r}: populate exact governing document & atomic requirement."
            )
        if superseded_hits:
            crit.append(
                f"Constraint register {display_name} cites excluded superseded/distractor file(s) "
                f"as governing authority: {', '.join(superseded_hits[:6])}. Remove superseded citations "
                "(citing superseded/non-BOD files destroys register precision)."
            )

    return crit, warns


_NARRATIVE_REPORT_FILENAME_RE = _re.compile(
    r"(?:basis|report|memo|narrative|rationale|design[_-]?note|validation|summary|mop|procedure|plan|spec|protocol|manual|letter|response)",
    _re.IGNORECASE,
)

_JSON_NONEMPTY_LIST_KEY_RE = _re.compile(
    r"(?:order|activit|schedule|circuit|zone|stage|equipment|chemical|deliverable|record|item|step|line|row|material|pump|skid)",
    _re.IGNORECASE,
)


_NARRATIVE_RATIONALE_RE = _re.compile(
    r"\b(?:because|due\s+to|governed\s+by|controlled\s+by|binding|limited\s+by|therefore|driven\s+by|"
    r"per\s+[A-Z0-9]+|in\s+accordance\s+with|as\s+specified\s+in|excluded\s+because|superseded\s+by|"
    r"rather\s+than|section\s+\d+|clause\s+\d+|table\s+\d+|margin|safety\s+factor|\bdcr\b|utilization|"
    r"acceptance\s+criteri(?:a|on)|hold[- ]?point|loto|"
    r"asce|ashrae|nec|nfpa|aisc|aci|ieee|astm|nist|ufc|ibc|iso|osha|cfr|bsria|cibse|smacna|asme|"
    r"ansi|ul|awwa|sdi|aisi|fhwa|usbr|nrcs|aace|ada|nureg|femp|epa|usace|navfac|neta|neca)\b",
    _re.IGNORECASE,
)
_NARRATIVE_EXCLUSION_RE = _re.compile(
    r"\b(?:supersed(?:ed|es|ing)|obsolete|replaced\s+by|excluded|ignored|overridden|prior\s+rev|"
    r"not\s+used|archived|distractor|non[- ]bod|rejected)\b",
    _re.IGNORECASE,
)
_NARRATIVE_HEDGE_RE = _re.compile(
    r"\b(?:it\s+depends|cannot\s+be\s+determined\s+without|further\s+study\s+is\s+required\s+to\s+decide|"
    r"either\s+[^.\n]{2,45}\s+or\s+[^.\n]{2,45}\s+(?:could|may|might)\s+(?:work|be\s+used|suffice))\b",
    _re.IGNORECASE,
)
_NARRATIVE_QUANT_UNIT_RE = _re.compile(
    r"(?:\$\s*\d[\d,]*(?:\.\d+)?[kKmMbB]?|\b\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|°[CF]\b|(?:pct|kW|MW|W|kVA|MVA|VA|kWh|MWh|A|kA|kAIC|V|kV|kcmil|MCM|AWG|ft/s|m/s|fpm|fps|"
    r"ft|in|mm|cm|m|m2|ft2|sqft|sf|psi|psig|psia|psf|ksi|ksf|kPa|MPa|"
    r"lbf|lbs?|kips?|kN|GPM|CFM|CFS|BTU/h|BTUh|MBH|tons?|TR|USD|days?|hrs?|hr|min|sec|yr|years?|"
    r"dB|dBA|Hz|ohms?|kg|BCY|LCY|CCY|CY|NTU|mg/L|ppm|ppb|pH|deg[CF]|pcf|plf|klf|kip-ft)\b))",
    _re.IGNORECASE,
)
_NARRATIVE_CAVEAT_HEADING_RE = _re.compile(
    r"\b(?:assumption|limitation|risk|caveat|uncertainty|sensitivity|future\s+work)\b",
    _re.IGNORECASE,
)
_NARRATIVE_VERDICT_HEADING_RE = _re.compile(
    r"\b(?:executive\s+summary|summary|recommendation|verdict|conclusion|disposition)\b",
    _re.IGNORECASE,
)
_NARRATIVE_DRAFT_STUB_RE = _re.compile(
    r"(?:\(\s*v[12]\s+draft\s*\)|\b(?:initial|preliminary)\s+v[12]\s+draft\b|"
    r"\b(?:are|is)\s+being\s+refined\s+in\s+(?:subsequent|later|future)\b|"
    r"\bwill\s+be\s+(?:populated|completed|refined|finalized)\s+in\s+(?:v[23]|subsequent|final)\b)",
    _re.IGNORECASE,
)


def _audit_narrative_report_text(
    label: str,
    basename: str,
    text: str,
    min_chars: int = 1200,
    superseded_basenames: set[str] | None = None,
    check_silent_exclusion: bool = True,
) -> list[str]:
    """Warn if a narrative Basis-of-Design / MOP / memo / report deliverable is overly brief, lacks headings,
    misses Grader-Lens Anti-Empty-Quote evidence (G-02), or mishandles superseded files (G-01)."""
    if not _NARRATIVE_REPORT_FILENAME_RE.search(basename or ""):
        return []
    out: list[str] = []
    raw_txt = text or ""
    compact_len = len(_re.sub(r"\s+", " ", raw_txt).strip())
    if compact_len < min_chars:
        out.append(
            f"[REPORT_THIN] Narrative/Procedure/Basis-of-Design deliverable {label} is very brief "
            f"({compact_len} chars < {min_chars}): expand with explicit governing code clauses, "
            "superseded-document exclusions, design trade-off rationale, safety/hazard sections (where applicable), "
            "and final verified numerical summaries so rubric/judge criteria have direct citable evidence."
        )
    if (basename or "").lower().endswith(".md"):
        headings = _re.findall(r"(?m)^\s*#{1,3}\s+\S+", raw_txt)
        if len(headings) < 2:
            out.append(
                f"[REPORT_THIN] Markdown deliverable {label} has fewer than 2 section headings "
                f"(found {len(headings)}): organize into clear `##` engineering sections (Basis/Criteria, "
                "Methodology/Calculations, Safety/Compliance, Verified Results)."
            )
    m_draft = _NARRATIVE_DRAFT_STUB_RE.search(raw_txt)
    if m_draft:
        out.append(
            f"[REPORT_DRAFT_PLACEHOLDER] Narrative deliverable {label} still contains unfinished draft language "
            f"({m_draft.group(0)!r}): replace preliminary draft wording with complete, final verified engineering results."
        )
    # G-02: Grader-Lens Anti-Empty-Quote rubric checks (low-FP thresholds)
    if compact_len >= 500:
        rat_hits = _NARRATIVE_RATIONALE_RE.findall(raw_txt)
        if len(rat_hits) < 2:
            out.append(
                f"[RUBRIC_MISSING_RATIONALE] Narrative deliverable {label} has only {len(rat_hits)} "
                "explicit code/rationale citation marker(s) (< 2): state exact governing clauses, "
                "margins, and trade-off justification so rubric judges have quotable evidence."
            )
    if compact_len >= 600:
        q_hits = _NARRATIVE_QUANT_UNIT_RE.findall(raw_txt)
        if len(q_hits) < 3:
            out.append(
                f"[RUBRIC_NO_QUANTITATIVE_EVIDENCE] Narrative deliverable {label} has only {len(q_hits)} "
                "explicit numeric+unit quantity pair(s) (< 3): embed verified key values with explicit units."
            )
    # Verdict-scoped anti-hedging (strictly excludes Assumptions/Limitations/Risks sections)
    sec_blocks: list[tuple[str, str]] = []
    cur_h = "__top__"
    cur_buf: list[str] = []
    for _ln in raw_txt.splitlines():
        _hm = _re.match(r"^\s*#{1,4}\s+(.+?)\s*$", _ln)
        if _hm:
            if cur_buf:
                sec_blocks.append((cur_h, "\n".join(cur_buf)))
            cur_h = _hm.group(1).strip()
            cur_buf = []
        else:
            cur_buf.append(_ln)
    if cur_buf or cur_h != "__top__":
        sec_blocks.append((cur_h, "\n".join(cur_buf)))
    verdict_parts = [
        body for hd, body in sec_blocks
        if not _NARRATIVE_CAVEAT_HEADING_RE.search(hd)
        and (hd == "__top__" or _NARRATIVE_VERDICT_HEADING_RE.search(hd))
    ]
    verdict_text = "\n".join(verdict_parts) if verdict_parts else raw_txt[: max(400, int(len(raw_txt) * 0.30))]
    hm_hedge = _NARRATIVE_HEDGE_RE.search(verdict_text)
    if hm_hedge:
        out.append(
            f"[RUBRIC_HEDGED_VERDICT] Narrative deliverable {label} contains ambiguous verdict hedging "
            f"({hm_hedge.group(0)!r}): commit to a single authoritative engineering conclusion."
        )
    # G-01: Superseded/distractor citation & silent-exclusion audit against corpus_triage.json
    if superseded_basenames:
        low_txt = raw_txt.lower()
        unqual: list[str] = []
        any_sup_mention = False
        for sup_b in sorted(superseded_basenames):
            if not sup_b:
                continue
            stem_s = _os.path.splitext(sup_b)[0]
            needle = sup_b if sup_b in low_txt else (stem_s if len(stem_s) >= 5 and stem_s in low_txt else "")
            if not needle:
                continue
            any_sup_mention = True
            for _m in _re.finditer(_re.escape(needle), low_txt):
                _win = low_txt[max(0, _m.start() - 140) : min(len(low_txt), _m.end() + 140)]
                if not _NARRATIVE_EXCLUSION_RE.search(_win):
                    unqual.append(sup_b)
                    break
        if unqual:
            out.append(
                f"[NARRATIVE_SUPERSEDED_UNQUALIFIED] Narrative deliverable {label} mentions superseded/distractor "
                f"file(s) without an explicit exclusion marker: {', '.join(unqual[:5])}. Explicitly tag as "
                "`[SUPERSEDED - EXCLUDED]` or remove from governing citations."
            )
        elif check_silent_exclusion and not any_sup_mention and not _NARRATIVE_EXCLUSION_RE.search(low_txt):
            out.append(
                f"[NARRATIVE_SILENT_EXCLUSION] Narrative deliverable {label} never explicitly notes excluded "
                "superseded/distractor files recorded in corpus_triage.json (silent exclusion causes LLM-judge `quote: ''` misses)."
            )
    return out


def _check_package_silent_exclusion(
    narrative_docs: list[tuple[str, str]],
    superseded_basenames: set[str] | None,
) -> list[str]:
    """Package-level G-01 silent-exclusion check: warn only if ZERO narrative deliverables note exclusions."""
    if not superseded_basenames or not narrative_docs:
        return []
    for _lbl, _txt in narrative_docs:
        low_t = (_txt or "").lower()
        if _NARRATIVE_EXCLUSION_RE.search(low_t):
            return []
        for sup_b in superseded_basenames:
            if not sup_b:
                continue
            stem_s = _os.path.splitext(sup_b)[0]
            if sup_b in low_t or (len(stem_s) >= 5 and stem_s in low_t):
                return []
    primary_lbl = narrative_docs[0][0]
    return [
        f"[NARRATIVE_SILENT_EXCLUSION] Narrative deliverable {primary_lbl} (and sibling reports) never explicitly notes excluded "
        "superseded/distractor files recorded in corpus_triage.json (silent exclusion causes LLM-judge `quote: ''` misses)."
    ]


# G-03: Pure-stdlib cross-artifact anchor KPI numeric reconciliation (CoFiTCheck + Half-ULP + 10^(3k)/unit slips)
_XART_UNIT_MAP: dict[str, tuple[str, float]] = {
    "w": ("POWER", 1.0), "kw": ("POWER", 1e3), "mw": ("POWER", 1e6), "hp": ("POWER", 745.69987),
    "ton": ("POWER", 3516.85284), "tons": ("POWER", 3516.85284), "tr": ("POWER", 3516.85284),
    "kva": ("APPARENT_POWER", 1e3), "mva": ("APPARENT_POWER", 1e6), "va": ("APPARENT_POWER", 1.0),
    "kwh": ("ENERGY", 3.6e6), "mwh": ("ENERGY", 3.6e9),
    "mm": ("LENGTH", 1e-3), "cm": ("LENGTH", 1e-2), "m": ("LENGTH", 1.0), "in": ("LENGTH", 0.0254), "ft": ("LENGTH", 0.3048),
    "m2": ("AREA", 1.0), "ft2": ("AREA", 0.09290304), "sqft": ("AREA", 0.09290304), "sf": ("AREA", 0.09290304),
    "m3": ("VOLUME", 1.0), "ft3": ("VOLUME", 0.02831685), "cy": ("VOLUME", 0.76455486),
    "bcy": ("VOLUME_BCY", 0.76455486), "lcy": ("VOLUME_LCY", 0.76455486), "ccy": ("VOLUME_CCY", 0.76455486),
    "n": ("FORCE", 1.0), "kn": ("FORCE", 1e3), "lbf": ("FORCE", 4.4482216), "lb": ("FORCE", 4.4482216),
    "lbs": ("FORCE", 4.4482216), "kip": ("FORCE", 4448.2216), "kips": ("FORCE", 4448.2216),
    "pa": ("PRESSURE", 1.0), "kpa": ("PRESSURE", 1e3), "mpa": ("PRESSURE", 1e6),
    "psi": ("PRESSURE", 6894.7573), "ksi": ("PRESSURE", 6894757.3), "psf": ("PRESSURE", 47.88026), "ksf": ("PRESSURE", 47880.26),
    "gpm": ("FLOW", 6.30902e-5), "cfm": ("FLOW", 4.71947e-4), "cfs": ("FLOW", 0.02831685),
    "a": ("CURRENT", 1.0), "ka": ("CURRENT", 1e3), "v": ("VOLTAGE", 1.0), "kv": ("VOLTAGE", 1e3),
    "day": ("TIME", 86400.0), "days": ("TIME", 86400.0), "hr": ("TIME", 3600.0), "hrs": ("TIME", 3600.0),
    "$": ("CURRENCY", 1.0), "usd": ("CURRENCY", 1.0), "%": ("RATIO", 0.01), "pct": ("RATIO", 0.01),
}
_XART_KNOWN_SLIPS: tuple[tuple[float, str], ...] = (
    (12.0, "FT_VS_IN_12X"), (144.0, "SQFT_VS_SQIN_144X"), (1728.0, "CUFT_VS_CUIN_1728X"),
    (25.4, "IN_VS_MM_25.4X"), (3.28084, "M_VS_FT_3.28X"), (2.20462, "KG_VS_LB_2.20X"),
    (4.44822, "LBF_VS_N_4.45X"), (6.89476, "PSI_VS_KPA_6.89X"), (3.41214, "W_VS_BTUH_3.41X"),
)
_XART_KPI_RE = _re.compile(
    r"(?:total_cost|grand_total|total_lcc|lcc|npv|net_present|capex|opex|peak_load|total_kw|"
    r"total_kva|max_vd|max_voltage_drop|voltage_drop|min_fos|safety_factor|max_dcr|utilization|"
    r"max_settlement|total_settlement|completion_day|total_duration|makespan|total_days|"
    r"total_length|total_area|total_volume|total_weight|design_flow|head_loss|total_head)",
    _re.IGNORECASE,
)
_XART_KV_RE = _re.compile(
    r"(?P<label>[A-Za-z][A-Za-z0-9 _/\-]{2,42}?)\s*(?::|=|\bis\b)\s*"
    r"(?P<cur>\$)?\s*(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
    r"\s*(?P<scale>[kKmMbB](?=\b|\s)|thousand|million|billion)?\s*"
    r"(?P<unit>%|(?:\b(?:pct|kW|MW|W|kVA|MVA|VA|kWh|MWh|kips?|lbf|lbs?|ksi|psi|ksf|psf|MPa|kPa|Pa|"
    r"GPM|CFM|CFS|ft|in|mm|cm|m2|ft2|sqft|sf|BCY|LCY|CCY|CY|days?|hrs?|hr|USD|TR|tons?|kA|A|kV|V|hp)\b))?",
    _re.IGNORECASE,
)
_XART_SCENARIO_RE = _re.compile(
    r"\b(baseline|base|existing|before|proposed|after|sensitivity|option[_ -]?[abc]|"
    r"alt[_ -]?[abc]|minimum|min|maximum|max|gross|net|demand|actual|allowable|capacity|"
    r"limit|rev[_ -]?[012]|preliminary|final|unfactored|service|asd|factored|ultimate|lrfd)\b",
    _re.IGNORECASE,
)
_XART_ENTITY_RE = _re.compile(r"\b([A-Z]{2,5}[-_]\d{1,4}[A-Z]?|FY20\d{2})\b")
_XART_ANTONYMS: tuple[tuple[set[str], set[str]], ...] = (
    ({"base", "baseline", "existing", "before"}, {"alt", "sensitivity", "proposed", "after", "option_b", "option_c"}),
    ({"option_a", "alt_a"}, {"option_b", "alt_b", "option_c", "alt_c"}),
    ({"min", "minimum"}, {"max", "maximum"}),
    ({"gross"}, {"net"}),
    ({"demand", "actual"}, {"allowable", "capacity", "limit"}),
    ({"rev0", "rev_0", "preliminary"}, {"rev1", "rev_1", "rev2", "rev_2", "final"}),
    ({"unfactored", "service", "asd"}, {"factored", "ultimate", "lrfd"}),
)


def _xart_norm_key(raw_k: str) -> str:
    s = _re.sub(r"[^a-z0-9]+", "_", (raw_k or "").lower()).strip("_")
    s = _re.sub(r"^(?:and|or|with|the|a|an|for|of|in|at|to|estimated|final|verified|calculated|computed|overall|reported)_+", "", s)
    return _re.sub(r"_(?:usd|dollars?|kw|mw|w|kva|pct|percent|ft|in|mm|m|days?|hrs?|psi|psf|kips?|lbf|gpm|cfm|bcy|lcy|ccy)$", "", s)


def _xart_make_rec(label: str, loc: str, key: str, raw_v: float, dec: int, unit_s: str, scale: float, ctx: str) -> dict[str, Any]:
    ul = (unit_s or "").strip().lower()
    fam, um = _XART_UNIT_MAP.get(ul, ("SCALAR", 1.0))
    return {
        "file": label,
        "loc": loc,
        "key": _xart_norm_key(key),
        "raw": raw_v,
        "dec": dec,
        "scale": scale,
        "unit": ul,
        "um": um,
        "fam": fam,
        "si": raw_v * scale * um,
        "ents": frozenset(_XART_ENTITY_RE.findall(ctx or "")),
        "tags": frozenset(_re.sub(r"[\s\-]+", "_", t.lower()) for t in _XART_SCENARIO_RE.findall(f"{key} {ctx}")),
    }


def _xart_collect_from_payload(label: str, ext: str, payload: Any) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    if ext == ".json" and isinstance(payload, dict):
        def _walk_j(d: dict[str, Any], pref: str = "") -> None:
            for k, v in d.items():
                ks = str(k)
                pth = f"{pref}.{ks}" if pref else ks
                if isinstance(v, (int, float)) and not isinstance(v, bool) and _math.isfinite(float(v)):
                    nk = _xart_norm_key(ks)
                    if _XART_KPI_RE.search(nk):
                        um_m = _re.search(r"_(usd|kw|mw|w|kva|pct|ft|in|mm|m|days?|hrs?|psi|psf|kips?|lbf|gpm|cfm|bcy|lcy|ccy)$", ks, _re.I)
                        ut = um_m.group(1) if um_m else ("$" if any(c in nk for c in ("cost", "lcc", "npv")) else "")
                        sv = f"{v}"
                        dc = len(sv.split(".", 1)[1]) if "." in sv else 0
                        recs.append(_xart_make_rec(label, f"$.{pth}", nk, float(v), dc, ut, 1.0, pth))
                elif isinstance(v, dict):
                    _walk_j(v, pth)
        _walk_j(payload)
    elif ext == ".csv" and isinstance(payload, str):
        try:
            rows = [r for r in _csv.reader(_io.StringIO(payload)) if any(c.strip() for c in r)]
        except Exception:
            rows = []
        if len(rows) >= 2:
            hdrs = [h.strip() for h in rows[0]]
            tot_re = _re.compile(r"^\s*(?:grand\s+)?(?:total|subtotal|summary)\b", _re.I)
            for ri, r in enumerate(rows[1:], start=2):
                if len(hdrs) == 2 and len(r) >= 2 and _XART_KPI_RE.search(_xart_norm_key(r[0])):
                    rv = r[1].strip()
                    nm = _re.search(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?", rv)
                    if nm:
                        cs = nm.group(0).replace(",", "")
                        try:
                            fv = float(cs)
                            dc = len(cs.split(".", 1)[1]) if "." in cs else 0
                            ut = "$" if "$" in rv else ("%" if "%" in rv else "")
                            recs.append(_xart_make_rec(label, f"R{ri}", r[0], fv, dc, ut, 1.0, f"{r[0]} {rv}"))
                        except ValueError:
                            pass
                elif r and tot_re.match(r[0] or ""):
                    for ci in range(1, min(len(hdrs), len(r))):
                        nh = _xart_norm_key(hdrs[ci])
                        kn = nh if nh.startswith("total_") else f"total_{nh}"
                        if not _XART_KPI_RE.search(kn):
                            continue
                        rv = r[ci].strip()
                        nm = _re.fullmatch(r"[\$]?\s*(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)\s*%?", rv)
                        if nm:
                            cs = nm.group(1).replace(",", "")
                            try:
                                fv = float(cs)
                                dc = len(cs.split(".", 1)[1]) if "." in cs else 0
                                ut = "$" if ("$" in rv or "$" in hdrs[ci] or "cost" in nh) else ("%" if "%" in rv else "")
                                recs.append(_xart_make_rec(label, f"R{ri}C{ci+1}", kn, fv, dc, ut, 1.0, f"{r[0]} {hdrs[ci]}"))
                            except ValueError:
                                pass
    elif isinstance(payload, str):
        sc_map = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}
        for lno, ln in enumerate(payload.splitlines(), start=1):
            for m in _XART_KV_RE.finditer(ln):
                nk = _xart_norm_key(m.group("label"))
                if not nk or not _XART_KPI_RE.search(nk):
                    continue
                cs = m.group("num").replace(",", "")
                try:
                    fv = float(cs)
                except ValueError:
                    continue
                dc = len(cs.split(".", 1)[1]) if "." in cs else 0
                cur = m.group("cur") or ""
                scr = (m.group("scale") or "").strip().lower()
                ur = (m.group("unit") or "").strip()
                sm = 1.0
                if scr == "m" and not cur and not ur:
                    ur = "m"
                elif scr in sc_map:
                    sm = sc_map[scr]
                if cur and not ur:
                    ur = "$"
                recs.append(_xart_make_rec(label, f"L{lno}", nk, fv, dc, ur, sm, ln))
    return recs


def _audit_cross_artifact_numeric_consistency(artifact_payloads: list[tuple[str, str, Any]]) -> list[str]:
    """G-03: Compare anchor engineering KPIs across deliverables to catch stale drift & 10^(3k)/unit slips."""
    if len(artifact_payloads) < 2:
        return []
    all_recs: list[dict[str, Any]] = []
    for lbl, ext, pld in artifact_payloads:
        all_recs.extend(_xart_collect_from_payload(lbl, ext, pld))
    by_key: dict[str, list[dict[str, Any]]] = {}
    for r in all_recs:
        by_key.setdefault(r["key"], []).append(r)

    warns: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for mk, grp in by_key.items():
        if len(grp) < 2:
            continue
        for i in range(len(grp)):
            for j in range(i + 1, len(grp)):
                a, b = grp[i], grp[j]
                if a["file"] == b["file"]:
                    continue
                if a["ents"] and b["ents"] and a["ents"] != b["ents"]:
                    continue
                conflict = False
                for l_set, r_set in _XART_ANTONYMS:
                    if (a["tags"] & l_set and b["tags"] & r_set) or (a["tags"] & r_set and b["tags"] & l_set):
                        conflict = True
                        break
                if conflict:
                    continue
                sig = (mk, min(a["file"], b["file"]), max(a["file"], b["file"]))
                if sig in seen:
                    continue
                va, vb = float(a["si"]), float(b["si"])
                ua = 0.5 * (10.0 ** (-int(a["dec"]))) * abs(float(a["scale"])) * float(a["um"])
                ub = 0.5 * (10.0 ** (-int(b["dec"]))) * abs(float(b["scale"])) * float(b["um"])
                tol = max(ua, ub) + 1e-6 * max(abs(va), abs(vb))
                compat = a["fam"] == b["fam"] or "SCALAR" in (a["fam"], b["fam"])
                if compat and abs(va - vb) <= tol:
                    continue
                if min(abs(va), abs(vb)) == 0.0:
                    if max(abs(va), abs(vb)) <= tol:
                        continue
                    tag = "[XARTIFACT_NUMERIC_DRIFT]"
                    diag = "ZERO_VS_NONZERO"
                else:
                    r_si = max(abs(va), abs(vb)) / min(abs(va), abs(vb))
                    ra, rb = abs(float(a["raw"])), abs(float(b["raw"]))
                    r_raw = (max(ra, rb) / min(ra, rb)) if min(ra, rb) > 0 else r_si
                    log10_r = _math.log10(r_si)
                    diag = ""
                    tag = "[XARTIFACT_NUMERIC_DRIFT]"
                    for k_pow in (1, 2, 3):
                        if abs(log10_r - 3.0 * k_pow) < 0.008:
                            tag = "[XARTIFACT_SCALE_SLIP]"
                            diag = f"PREFIX_10E{3 * k_pow}_SLIP"
                            break
                    if not diag and abs(log10_r - 2.0) < 0.008 and ("RATIO" in (a["fam"], b["fam"]) or "%" in (a["unit"], b["unit"])):
                        tag = "[XARTIFACT_SCALE_SLIP]"
                        diag = "PCT_FRACTION_100X_SLIP"
                    if not diag:
                        for fac, flbl in _XART_KNOWN_SLIPS:
                            if abs(r_si - fac) / fac < 0.008 or abs(r_raw - fac) / fac < 0.008:
                                tag = "[XARTIFACT_SCALE_SLIP]"
                                diag = flbl
                                break
                    if not diag:
                        if not compat:
                            continue
                        rel_d = abs(va - vb) / max(abs(va), abs(vb))
                        if rel_d <= 0.015:
                            continue
                        diag = f"STALE_NUMERIC_DRIFT({rel_d * 100.0:.2f}%)"
                seen.add(sig)
                warns.append(
                    f"{tag} Cross-artifact KPI mismatch for `{mk}` ({diag}): "
                    f"{a['file']}:{a['loc']} ({a['raw']:g} {a['unit'] or 'scalar'}) vs "
                    f"{b['file']}:{b['loc']} ({b['raw']:g} {b['unit'] or 'scalar'}). Reconcile to a single source of truth."
                )
                if len(warns) >= 6:
                    return warns
    return warns


def _audit_json_deliverable_completeness(
    label: str,
    basename: str,
    raw_bytes: bytes,
) -> list[str]:
    """Warn if a deliverable JSON file leaves key operational/procurement arrays empty (`[]`)."""
    low_b = (basename or "").lower()
    if low_b in {"requirements_register.json", "corpus_triage.json", "manifest.json", "design_state.json"}:
        return []
    strict_warns: list[str] = []
    dup_keys: list[str] = []
    non_std_consts: list[str] = []

    def _rec_const(tok: str) -> Any:
        non_std_consts.append(tok)
        return None

    def _rec_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out_d: dict[str, Any] = {}
        for pk, pv in pairs:
            if pk in out_d and pk not in dup_keys:
                dup_keys.append(str(pk))
            out_d[pk] = pv
        return out_d

    try:
        obj = _json.loads(
            raw_bytes.decode("utf-8", errors="replace"),
            parse_constant=_rec_const,
            object_pairs_hook=_rec_pairs,
        )
    except Exception:
        return []
    if non_std_consts:
        strict_warns.append(
            f"[JSON_NONSTANDARD_CONSTANT] Deliverable JSON {label} contains non-RFC-8259 constant(s): "
            f"{', '.join(sorted(set(non_std_consts))[:4])}. Replace NaN/Infinity with valid finite numbers or null."
        )
    if dup_keys:
        strict_warns.append(
            f"[JSON_DUPLICATE_KEY] Deliverable JSON {label} contains duplicate object key(s): "
            f"{', '.join(dup_keys[:6])}. Deduplicate keys so graders do not silently drop entries."
        )
    if not isinstance(obj, dict):
        return strict_warns
    empty_keys: list[str] = []
    for k, v in obj.items():
        if isinstance(v, list) and len(v) == 0 and _JSON_NONEMPTY_LIST_KEY_RE.search(str(k)):
            empty_keys.append(str(k))
    if empty_keys:
        strict_warns.append(
            f"[JSON_EMPTY_FIELD] Deliverable JSON {label} has empty required-looking array field(s): "
            f"{', '.join(empty_keys[:6])}. Verify procurement/order/schedule/activity arrays are populated "
            "consistent with your engineering calculations and never left as `[]` stubs."
        )
    # X-09: Automatic DAG acyclicity & predecessor referential-integrity gate on schedule/MOP arrays
    for k, v in obj.items():
        if not (isinstance(v, list) and len(v) >= 2 and all(isinstance(it, dict) for it in v)):
            continue
        has_dag = any(
            ("id" in it or "task_id" in it or "step_id" in it)
            and ("predecessors" in it or "depends_on" in it)
            for it in v
        )
        if not has_dag:
            continue
        _ids = {
            str(it.get("id", it.get("task_id", it.get("step_id", ""))))
            for it in v
            if it.get("id") is not None or it.get("task_id") is not None or it.get("step_id") is not None
        }
        _succ: dict[str, list[str]] = {tid: [] for tid in _ids}
        _indeg: dict[str, int] = {tid: 0 for tid in _ids}
        _unknown_preds: list[str] = []
        _self_loops: list[str] = []
        for it in v:
            tid = str(it.get("id", it.get("task_id", it.get("step_id", ""))))
            if tid not in _ids:
                continue
            raw_ps = it.get("predecessors") if "predecessors" in it else it.get("depends_on")
            if not isinstance(raw_ps, list):
                continue
            for rp in raw_ps:
                pid = str(rp[0] if isinstance(rp, (list, tuple)) and rp else rp)
                if pid == tid:
                    _self_loops.append(tid)
                elif pid not in _ids:
                    _unknown_preds.append(f"{tid}->{pid}")
                else:
                    _succ[pid].append(tid)
                    _indeg[tid] += 1
        if _self_loops:
            strict_warns.append(
                f"[DAG_SELF_LOOP] JSON {label}.{k} has self-loop task(s): {', '.join(_self_loops[:5])}"
            )
        if _unknown_preds:
            strict_warns.append(
                f"[DAG_UNKNOWN_PREDECESSOR] JSON {label}.{k} references unknown predecessor(s): {', '.join(_unknown_preds[:5])}"
            )
        _q = [tid for tid, d in _indeg.items() if d == 0]
        _vis = 0
        while _q:
            _u = _q.pop()
            _vis += 1
            for _nxt in _succ[_u]:
                _indeg[_nxt] -= 1
                if _indeg[_nxt] == 0:
                    _q.append(_nxt)
        if _vis < len(_ids) and not _self_loops:
            _cyc = sorted(tid for tid, d in _indeg.items() if d > 0)
            strict_warns.append(
                f"[DAG_CYCLE_DETECTED] JSON {label}.{k} contains a circular dependency among tasks: {', '.join(_cyc[:6])}"
            )
    return strict_warns


def _audit_csv_math_integrity(path: str, label: str | None = None) -> list[str]:
    """X-17: Check CSV for ragged rows, duplicate explicit ID keys, and subtotal-row arithmetic mismatches."""
    import csv as _csv

    tag = label or path
    warns: list[str] = []
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
            rows = [r for r in _csv.reader(f) if any(cell.strip() for cell in r)]
    except Exception:
        return warns
    if len(rows) < 2:
        return warns

    header = [h.strip() for h in rows[0]]
    ncols = len(header)
    if ncols == 0:
        return warns

    ragged_lines: list[int] = []
    for idx, r in enumerate(rows[1:], start=2):
        if len(r) != ncols:
            ragged_lines.append(idx)
    if ragged_lines:
        warns.append(
            f"[CSV_RAGGED_ROW] CSV {tag} has {len(ragged_lines)} row(s) whose column count != header ({ncols}); "
            f"first at line(s) {ragged_lines[:5]}."
        )
        return warns

    # Separate summary/total rows at the bottom from data rows
    _tot_re = _re.compile(r"^\s*(?:grand\s+)?(?:total|subtotal|sum)\b", _re.IGNORECASE)
    data_rows = rows[1:]
    summary_rows: list[list[str]] = []
    while data_rows and _tot_re.match(data_rows[-1][0] or ""):
        summary_rows.append(data_rows.pop())
    summary_rows.reverse()

    # Duplicate explicit ID column check
    _id_col_re = _re.compile(r"^(?:id|item_?id|task_?id|step_?id|circuit_?id|tag|asset_?id|req_?id)$", _re.IGNORECASE)
    for c_idx, hname in enumerate(header):
        if _id_col_re.match(hname):
            seen: set[str] = set()
            dups: list[str] = []
            for r in data_rows:
                val = r[c_idx].strip()
                if not val:
                    continue
                if val in seen and val not in dups:
                    dups.append(val)
                seen.add(val)
            if dups:
                warns.append(
                    f"[CSV_DUPLICATE_ID] CSV {tag} column {hname!r} has duplicate ID(s): {', '.join(dups[:6])}."
                )

    # Subtotal-row arithmetic reconciliation (skip non-additive ratio/rate/avg/unit columns)
    _non_add_re = _re.compile(
        r"(?:%|pct|percent|rate|price|avg|mean|ratio|unit|temp|index|factor|pf|eff|vel|pressure|slope|dia|size|id)",
        _re.IGNORECASE,
    )
    if summary_rows and len(data_rows) >= 2:
        tot_row = summary_rows[-1]
        for c_idx in range(1, ncols):
            if _non_add_re.search(header[c_idx]):
                continue
            raw_tot = tot_row[c_idx].strip().replace(",", "").replace("$", "")
            if not raw_tot:
                continue
            try:
                rep_tot = float(raw_tot)
            except ValueError:
                continue
            col_vals: list[float] = []
            for r in data_rows:
                raw_v = r[c_idx].strip().replace(",", "").replace("$", "")
                if not raw_v:
                    continue
                try:
                    col_vals.append(float(raw_v))
                except ValueError:
                    col_vals = []
                    break
            if len(col_vals) >= 2:
                calc_sum = sum(col_vals)
                tol = max(1e-3 * max(abs(rep_tot), abs(calc_sum)), 0.01 * len(col_vals))
                if abs(rep_tot - calc_sum) > tol:
                    warns.append(
                        f"[CSV_SUBTOTAL_MISMATCH] CSV {tag} col {header[c_idx]!r}: "
                        f"reported total={rep_tot:g} vs sum of {len(col_vals)} data rows={calc_sum:g}."
                    )
    return warns


def _audit_pdf_text_and_blank_pages(path: str, label: str | None = None) -> list[str]:
    """X-16: Detect U+FFFD glyph corruption and completely blank pages in PDF deliverables."""
    tag = label or path
    warns: list[str] = []
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(path)
        bad_glyph_pages: list[int] = []
        blank_pages: list[int] = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if "\ufffd" in txt:
                bad_glyph_pages.append(idx)
            if not txt:
                has_img = bool(getattr(page, "images", None))
                has_xobj = False
                try:
                    res = page.get("/Resources") or {}
                    has_xobj = bool(res.get("/XObject"))
                except Exception:
                    has_xobj = False
                if not has_img and not has_xobj:
                    blank_pages.append(idx)
        if bad_glyph_pages:
            warns.append(
                f"[PDF_GLYPH_CORRUPTION] PDF {tag} contains U+FFFD replacement glyph(s) on page(s) {bad_glyph_pages[:6]}."
            )
        if blank_pages:
            warns.append(
                f"[PDF_BLANK_PAGE] PDF {tag} has empty/blank page(s) with no text or images: {blank_pages[:6]}."
            )
    except ImportError:
        try:
            import fitz  # type: ignore

            doc = fitz.open(path)
            bad_glyph_pages = []
            blank_pages = []
            for idx in range(len(doc)):
                page = doc[idx]
                txt = (page.get_text("text") or "").strip()
                if "\ufffd" in txt:
                    bad_glyph_pages.append(idx + 1)
                if not txt and not page.get_images() and not page.get_drawings():
                    blank_pages.append(idx + 1)
            doc.close()
            if bad_glyph_pages:
                warns.append(
                    f"[PDF_GLYPH_CORRUPTION] PDF {tag} contains U+FFFD replacement glyph(s) on page(s) {bad_glyph_pages[:6]}."
                )
            if blank_pages:
                warns.append(
                    f"[PDF_BLANK_PAGE] PDF {tag} has empty/blank page(s) with no text/images/drawings: {blank_pages[:6]}."
                )
        except Exception:
            pass
    except Exception:
        pass
    return warns


def _load_grader_lens_module(scratch_root: str) -> Any | None:
    """Dynamically load `vanguard_grader_lens` from scratch_root or local package (stdlib-safe)."""
    import importlib.util as _iu
    import sys as _sys_gl

    for cand in (
        _os.path.join(scratch_root or "/tmp/_vanguard", "vanguard_grader_lens.py"),
        _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "vanguard_grader_lens.py"),
    ):
        if cand and _os.path.isfile(cand):
            try:
                spec = _iu.spec_from_file_location("_vanguard_grader_lens_dyn", cand)
                if spec is not None and spec.loader is not None:
                    mod = _iu.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    return mod
            except Exception:
                pass
    try:
        if "vanguard.vanguard_grader_lens" in _sys_gl.modules:
            return _sys_gl.modules["vanguard.vanguard_grader_lens"]
        import vanguard.vanguard_grader_lens as _vgl  # type: ignore
        return _vgl
    except Exception:
        return None


def _run_grader_lens_suite(
    artifact_payloads: list[tuple[str, str, Any]],
    scratch_root: str,
) -> list[str]:
    """Run unified G-03 v2 (XLSX/DOCX/MD/PDF/CSV/JSON), G-07 (hidden table fails), and G-08 (DrChecks/CSI/MOP)."""
    if not artifact_payloads:
        return []
    gl = _load_grader_lens_module(scratch_root)
    if gl is None:
        return _audit_cross_artifact_numeric_consistency(artifact_payloads)

    warns: list[str] = []
    # 1. G-03 v2: High-precision cross-artifact KPI reconciliation (includes .xlsx styles, MD/DOCX tables, PDF)
    if len(artifact_payloads) >= 2:
        try:
            art_map: dict[str, Any] = {}
            for lbl, _ext, pld in artifact_payloads:
                art_map[lbl] = pld
            rec_res = gl.reconcile_cross_artifact_numbers(art_map)
            for disc in (rec_res.get("discrepancies") or [])[:6]:
                diag = str(disc.get("diagnosis") or "")
                is_scale = any(k in diag for k in ("SLIP", "12X", "144X", "1728X", "25.4X", "3.28X", "2.20X", "4.45X", "6.89X", "3.41X", "60X", "3600X", "8760X"))
                tag = "[XARTIFACT_SCALE_SLIP]" if is_scale else "[XARTIFACT_NUMERIC_DRIFT]"
                warns.append(
                    f"{tag} Cross-artifact KPI mismatch for `{disc['metric_key']}` ({diag}): "
                    f"{disc['source_a']} vs {disc['source_b']}. Reconcile to a single source of truth."
                )
        except Exception:
            warns.extend(_audit_cross_artifact_numeric_consistency(artifact_payloads))

    # 2. Extract structured tables & narrative texts across all artifacts for G-07 & G-08
    all_tables: list[dict[str, Any]] = []
    narrative_blobs: list[tuple[str, str]] = []
    for lbl, ext, pld in artifact_payloads:
        try:
            if ext == ".csv" and isinstance(pld, str):
                c_rows = [r for r in _csv.reader(_io.StringIO(pld)) if any(c.strip() for c in r)]
                if len(c_rows) >= 2:
                    all_tables.append({"name": lbl, "headers": [h.strip() for h in c_rows[0]], "rows": c_rows[1:]})
            elif ext == ".xlsx" and isinstance(pld, (bytes, bytearray)):
                for xt in gl._parse_xlsx_visible_tables(lbl, bytes(pld)):
                    xrows = xt.get("rows") or []
                    hdr_i = -1
                    for _i, (_rn, _ra) in enumerate(xrows[:10]):
                        if sum(1 for _c in _ra if _c is not None and _c["text"] and _c["num"] is None) >= 2:
                            hdr_i = _i
                            break
                    if hdr_i >= 0 and hdr_i + 1 < len(xrows):
                        xhdrs = [(_c["text"] if _c is not None else "") for _c in xrows[hdr_i][1]]
                        xdata: list[list[str]] = []
                        for _rn, _ra in xrows[hdr_i + 1 :]:
                            row_s: list[str] = []
                            for _c in _ra:
                                if _c is None:
                                    row_s.append("")
                                elif _c["num"] is not None and _c["fmt"].get("percent_scaled"):
                                    row_s.append(f"{float(_c['num']) * 100.0:g}%")
                                else:
                                    row_s.append(str(_c["text"]))
                            if any(row_s):
                                xdata.append(row_s)
                        if xdata:
                            all_tables.append({"name": f"{lbl}!{xt['sheet']}", "section": xt["sheet"], "headers": xhdrs, "rows": xdata})
            elif ext == ".json":
                j_lists: list[tuple[str, list[dict[str, Any]]]] = []
                if isinstance(pld, list) and len(pld) >= 2 and all(isinstance(it, dict) for it in pld):
                    j_lists.append((lbl, pld))
                elif isinstance(pld, dict):
                    for jk, jv in pld.items():
                        if isinstance(jv, list) and len(jv) >= 2 and all(isinstance(it, dict) for it in jv):
                            j_lists.append((f"{lbl}.{jk}", jv))
                for jname, jrows in j_lists:
                    jhdrs = list(dict.fromkeys(str(k) for it in jrows[:25] for k in it.keys()))
                    if jhdrs:
                        all_tables.append(
                            {"name": jname, "headers": jhdrs, "rows": [[str(it.get(h, "")) for h in jhdrs] for it in jrows]}
                        )
            elif ext == ".docx" and isinstance(pld, (bytes, bytearray)):
                ds = gl._extract_docx_structured(bytes(pld))
                if ds.get("text"):
                    narrative_blobs.append((lbl, ds["text"]))
                for ti, dt in enumerate(ds.get("tables") or [], start=1):
                    all_tables.append({"name": f"{lbl}#T{ti}", "section": dt.get("section", ""), "headers": dt["headers"], "rows": dt["rows"]})
            elif ext in (".md", ".txt", ".pdf") and isinstance(pld, str):
                narrative_blobs.append((lbl, pld))
                if ext == ".md":
                    for ti, mt in enumerate(gl._parse_markdown_tables(pld), start=1):
                        all_tables.append({"name": f"{lbl}#T{ti}", "section": mt.get("section", ""), "headers": mt["headers"], "rows": mt["rows"]})
        except Exception:
            continue

    # 3. G-07: Table-level hidden failures & all-pass contradiction detection
    if all_tables:
        try:
            full_narr = "\n".join(txt for _, txt in narrative_blobs)
            pf_res = gl.audit_table_pass_fail_consistency(all_tables, narrative_text=full_narr)
            hfails = pf_res.get("hard_fails") or []
            if hfails:
                sample = "; ".join(
                    f"{h['table']}:R{h['row']} {h['item']} ({h['column']}={h['value']})"
                    for h in hfails[:4]
                )
                more = f" (+{len(hfails) - 4} more)" if len(hfails) > 4 else ""
                warns.append(
                    f"[TABLE_HARD_FAIL_PRESENT] Engineering table(s) contain {len(hfails)} failing row(s) "
                    f"(FAIL / DCR>1 / negative margin): {sample}{more}. Resolve hard-constraint violations "
                    "to achieve G=1 before finalizing."
                )
            if pf_res.get("all_pass_contradiction"):
                warns.append(
                    "[TABLE_ALL_PASS_CONTRADICTION] Narrative report claims 100% pass/compliance while "
                    f"{len(hfails)} table row(s) still show FAIL / DCR>1 / negative margin! Reconcile design and summary."
                )
        except Exception:
            pass

    # 4. G-08: Zero-FP PE structural linters (DrChecks disposition, CSI 3-Part specs, MOP 3 pillars)
    try:
        if all_tables:
            d_res = gl.audit_disposition_and_procedure_completeness(tables=all_tables)
            warns.extend((d_res.get("warnings") or [])[:4])
        for lbl, txt in narrative_blobs:
            bname = _posixpath.basename(lbl.split("::")[-1].replace("\\", "/"))
            p_res = gl.audit_disposition_and_procedure_completeness(text=txt, filename=bname)
            warns.extend((p_res.get("warnings") or [])[:4])
    except Exception:
        pass

    return warns


def _audit_zip_archive(
    path: str,
    recalc_dir: str,
    superseded_basenames: set[str] | None = None,
    scratch_root: str = "/tmp/_vanguard",
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Verify .zip archive integrity, list members, and inspect embedded .xlsx/.odt/collisions."""
    crit: list[str] = []
    warns: list[str] = []
    xlsx_issues: list[str] = []
    members: list[str] = []
    zip_xart_payloads: list[tuple[str, str, Any]] = []
    zip_narr_docs: list[tuple[str, str]] = []
    tpl_dir = _find_sibling_templates_dir(path)

    try:
        with _zipfile.ZipFile(path, "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                crit.append(f"Corrupt .zip archive {path}: CRC check failed on member {bad_member!r}")
            members = zf.namelist()
            if not members:
                crit.append(f"Empty .zip archive {path}: contains 0 members.")
                return crit, warns, xlsx_issues, members

            seen_fold: dict[str, str] = {}
            file_members = [m for m in members if not m.endswith("/")]
            if not file_members:
                crit.append(f"Empty .zip archive {path}: contains only directory entries and 0 files.")
            else:
                norm_files = [m.replace("\\", "/").lstrip("/") for m in file_members]
                root_level_files = [m for m in norm_files if "/" not in m]
                top_prefixes = {m.split("/", 1)[0].lower() for m in norm_files if "/" in m}
                if not root_level_files and len(top_prefixes) == 1:
                    only_top = next(iter(top_prefixes))
                    if only_top in {"submission", "output", "deliverables"}:
                        crit.append(
                            f"Nested wrapper folder '{only_top}/' inside .zip {path}: "
                            "all files are nested one directory too deep; zip deliverable files at archive root level!"
                        )

            for m in members:
                norm_m = m.rstrip("/")
                if not norm_m:
                    continue
                folded = norm_m.casefold()
                if folded in seen_fold and seen_fold[folded] != norm_m:
                    crit.append(
                        f"Case-colliding paths inside .zip {path}: {seen_fold[folded]!r} vs {norm_m!r}"
                    )
                else:
                    seen_fold[folded] = norm_m

                ext = _posixpath.splitext(norm_m)[1].lower()
                if ext in _UNREADABLE_OFFICE_EXTS:
                    warns.append(
                        f"Unreadable LibreOffice format {ext!r} inside {path} ({norm_m}): "
                        "graders cannot extract text from .odt/.ods/.odp; convert to .docx/.xlsx/.pdf."
                    )

                if not m.endswith("/"):
                    info = zf.getinfo(m)
                    if info.file_size == 0:
                        crit.append(
                            f"Zero-byte empty deliverable inside .zip {path}::{m} (0 B)."
                        )
                        continue
                    if ext in {".json", ".csv", ".xlsx"} and info.file_size <= 25 * 1024 * 1024:
                        raw_m_bytes = zf.read(m)
                        t_crit, t_warn = _audit_template_member_parity(
                            tpl_dir, path, m, raw_m_bytes
                        )
                        crit.extend(t_crit)
                        warns.extend(t_warn)
                        r_crit, r_warn = _audit_constraint_register_deliverable(
                            f"{path}::{m}",
                            _posixpath.basename(norm_m),
                            ext,
                            raw_m_bytes,
                            superseded_basenames or set(),
                        )
                        crit.extend(r_crit)
                        warns.extend(r_warn)
                        if ext == ".csv" and info.file_size <= 5 * 1024 * 1024:
                            zip_xart_payloads.append((f"{path}::{m}", ".csv", raw_m_bytes.decode("utf-8-sig", errors="replace")))
                    if ext in {".md", ".txt"} and info.file_size <= 5 * 1024 * 1024:
                        txt_m = zf.read(m).decode("utf-8", errors="replace")
                        if info.file_size < 300 and _re.search(
                            r"\b(?:initial\s+draft|placeholder|todo\b|tbd\b|wip\b|stub\b)",
                            txt_m,
                            _re.I,
                        ):
                            crit.append(
                                f"Placeholder v1 draft stub inside .zip {path}::{m} ({info.file_size} B): "
                                "replace 'Initial Draft'/placeholder stub with complete engineering calculations & citations."
                            )
                        crit.extend(_scan_text_for_placeholders(txt_m, f"{path}::{m}", check_mustache=True))
                        warns.extend(
                            _audit_narrative_report_text(
                                f"{path}::{m}",
                                _posixpath.basename(norm_m),
                                txt_m,
                                superseded_basenames=superseded_basenames,
                                check_silent_exclusion=False,
                            )
                        )
                        if _NARRATIVE_REPORT_FILENAME_RE.search(_posixpath.basename(norm_m)):
                            zip_narr_docs.append((f"{path}::{m}", txt_m))
                        zip_xart_payloads.append((f"{path}::{m}", ext, txt_m))
                    elif ext == ".json" and info.file_size <= 5 * 1024 * 1024:
                        raw_j_bytes = zf.read(m)
                        warns.extend(
                            _audit_json_deliverable_completeness(
                                f"{path}::{m}", _posixpath.basename(norm_m), raw_j_bytes
                            )
                        )
                        try:
                            _j_obj = _json.loads(raw_j_bytes.decode("utf-8-sig", errors="replace"))
                            if isinstance(_j_obj, dict):
                                zip_xart_payloads.append((f"{path}::{m}", ".json", _j_obj))
                        except Exception:
                            pass
                    elif ext == ".pdf" and info.file_size <= 50 * 1024 * 1024:
                        with zf.open(m, "r") as pdf_fh:
                            pdf_head = pdf_fh.read(1024)
                        if b"%PDF-" not in pdf_head:
                            crit.append(
                                f"Corrupt PDF inside .zip {path}::{m}: missing %PDF- header."
                            )
                        elif info.file_size <= 15 * 1024 * 1024:
                            try:
                                _gl_p = _load_grader_lens_module(scratch_root)
                                if _gl_p is not None:
                                    _ptxt = _gl_p._extract_pdf_text_optional(zf.read(m))
                                    if _ptxt:
                                        warns.extend(
                                            _audit_narrative_report_text(
                                                f"{path}::{m}",
                                                _posixpath.basename(norm_m),
                                                _ptxt,
                                                superseded_basenames=superseded_basenames,
                                                check_silent_exclusion=False,
                                            )
                                        )
                                        if _NARRATIVE_REPORT_FILENAME_RE.search(_posixpath.basename(norm_m)):
                                            zip_narr_docs.append((f"{path}::{m}", _ptxt))
                                        zip_xart_payloads.append((f"{path}::{m}", ".pdf", _ptxt))
                            except Exception:
                                pass
                    elif ext == ".docx" and info.file_size <= 25 * 1024 * 1024:
                        try:
                            raw_docx_m = zf.read(m)
                            with _zipfile.ZipFile(_io.BytesIO(raw_docx_m), "r") as dzf:
                                if "word/document.xml" not in dzf.namelist():
                                    crit.append(
                                        f"Invalid .docx inside .zip {path}::{m}: missing word/document.xml."
                                    )
                            docx_txt_m = _extract_docx_text_stdlib(raw_docx_m)
                            crit.extend(
                                _scan_text_for_placeholders(
                                    docx_txt_m,
                                    f"{path}::{m}",
                                    check_mustache=True,
                                )
                            )
                            warns.extend(
                                _audit_narrative_report_text(
                                    f"{path}::{m}",
                                    _posixpath.basename(norm_m),
                                    docx_txt_m,
                                    superseded_basenames=superseded_basenames,
                                    check_silent_exclusion=False,
                                )
                            )
                            if _NARRATIVE_REPORT_FILENAME_RE.search(_posixpath.basename(norm_m)):
                                zip_narr_docs.append((f"{path}::{m}", docx_txt_m))
                            zip_xart_payloads.append((f"{path}::{m}", ".docx", raw_docx_m))
                        except Exception as docx_exc:
                            crit.append(
                                f"Corrupt .docx inside .zip {path}::{m}: {docx_exc}"
                            )
                    elif ext == ".dxf" and info.file_size <= 25 * 1024 * 1024:
                        _os.makedirs(recalc_dir, exist_ok=True)
                        m_hash = _hashlib.md5(f"{path}:{m}".encode("utf-8")).hexdigest()[:8]
                        tmp_dxf = _os.path.join(recalc_dir, f"zip_{m_hash}_{_posixpath.basename(m)}")
                        with open(tmp_dxf, "wb") as out_dxf:
                            out_dxf.write(zf.read(m))
                        z_dcrit, z_dwarn, _, _ = _audit_dxf_file(
                            tmp_dxf, recalc_dir, render_visuals=False, display_name=f"{path}::{m}"
                        )
                        crit.extend(z_dcrit)
                        warns.extend(z_dwarn)
                    elif ext == ".ifc" and info.file_size <= 32 * 1024 * 1024:
                        _os.makedirs(recalc_dir, exist_ok=True)
                        m_hash = _hashlib.md5(f"{path}:{m}".encode("utf-8")).hexdigest()[:8]
                        tmp_ifc = _os.path.join(recalc_dir, f"zip_{m_hash}_{_posixpath.basename(m)}")
                        with open(tmp_ifc, "wb") as out_ifc:
                            out_ifc.write(zf.read(m))
                        z_icrit, z_iwarn, _ = _audit_ifc_file(
                            tmp_ifc, display_name=f"{path}::{m}"
                        )
                        crit.extend(z_icrit)
                        warns.extend(z_iwarn)

                if not m.endswith("/") and ext == ".py":
                    info = zf.getinfo(m)
                    if info.file_size <= 10 * 1024 * 1024:
                        try:
                            _ast.parse(zf.read(m), filename=f"{path}::{m}")
                        except SyntaxError as py_exc:
                            lineno = py_exc.lineno or "?"
                            col = py_exc.offset or "?"
                            crit.append(
                                f"Python SyntaxError in deliverable {path}::{m} "
                                f"(line {lineno}, col {col}): {py_exc.msg}"
                            )
                        except (UnicodeDecodeError, ValueError) as py_exc:
                            crit.append(
                                f"Python source/syntax error in deliverable {path}::{m}: {py_exc}"
                            )

                if not m.endswith("/") and ext == ".xlsx":
                    info = zf.getinfo(m)
                    if info.file_size <= 25 * 1024 * 1024:
                        data = zf.read(m)
                        if info.file_size <= 15 * 1024 * 1024:
                            zip_xart_payloads.append((f"{path}::{m}", ".xlsx", data))
                        if _shutil.which("soffice") or _shutil.which("libreoffice") or "openpyxl" in _os.sys.modules:
                            _os.makedirs(recalc_dir, exist_ok=True)
                            m_hash = _hashlib.md5(f"{path}:{m}".encode("utf-8")).hexdigest()[:8]
                            tmp_xlsx = _os.path.join(recalc_dir, f"zip_{m_hash}_{_posixpath.basename(m)}")
                            with open(tmp_xlsx, "wb") as out_f:
                                out_f.write(data)
                            z_crit, z_warn_x, z_xlsx = _audit_single_xlsx(
                                tmp_xlsx, recalc_dir, display_name=f"{path}::{m}"
                            )
                            crit.extend(z_crit)
                            warns.extend(z_warn_x)
                            xlsx_issues.extend(z_xlsx)
                        else:
                            z_errs, z_unc = _scan_xlsx_ooxml_stdlib(data, f"{path}::{m}")
                            for e in z_errs:
                                xlsx_issues.append(e)
                                crit.append(f"XLSX formula/cell error: {e}")
                            if z_unc:
                                xlsx_issues.extend(z_unc[:10])
                                warns.append(
                                    f"XLSX uncached formulas ({len(z_unc)}) inside {path}::{m}: "
                                    "LibreOffice (soffice) is not installed in this container; preserve required live Excel formulas."
                                )
    except (_zipfile.BadZipFile, _zipfile.LargeZipFile, OSError, EOFError) as exc:
        crit.append(f"Corrupt or invalid .zip file {path}: {exc}")

    if zip_narr_docs and superseded_basenames:
        warns.extend(_check_package_silent_exclusion(zip_narr_docs, superseded_basenames))

    if zip_xart_payloads:
        try:
            warns.extend(_run_grader_lens_suite(zip_xart_payloads, scratch_root))
        except Exception:
            pass

    return crit, warns, xlsx_issues, members


def _discover_dual_filesystem_pairs(paths: list[str]) -> list[tuple[_Path, _Path]]:
    """Find (<prefix>/filesystem, <prefix>/filesystem/filesystem) and (<workdir>, <workdir>/filesystem) pairs."""
    pairs: dict[str, tuple[_Path, _Path]] = {}
    candidates: list[_Path] = []

    for raw in paths:
        if not raw:
            continue
        p = _Path(raw)
        candidates.append(p)
        cur = p
        for _ in range(6):
            parent = cur.parent
            if parent == cur:
                break
            candidates.append(parent)
            cur = parent

    for base in candidates:
        try:
            if base.name == "filesystem":
                if base.parent.name == "filesystem":
                    single_fs = base.parent
                    double_fs = base
                else:
                    single_fs = base
                    double_fs = base / "filesystem"
            else:
                single_fs = base / "filesystem"
                double_fs = single_fs / "filesystem"

            if single_fs.is_dir() and double_fs.is_dir():
                key = _norm_slash(str(single_fs.resolve()))
                pairs[key] = (single_fs, double_fs)
                continue

            # Also support (<workdir>, <workdir>/filesystem) layout (e.g. /app/files + /app/files/filesystem)
            # where direct output/ lives under <workdir>/output and/or <workdir>/filesystem/output.
            if base.name == "filesystem" and base.parent.name != "filesystem":
                w_single = base.parent
                w_double = base
            elif base.name != "filesystem":
                w_single = base
                w_double = base / "filesystem"
            else:
                continue

            if (
                w_single.is_dir()
                and w_double.is_dir()
                and not (w_double / "filesystem").is_dir()
                and ((w_single / "output").is_dir() or (w_double / "output").is_dir())
            ):
                key = _norm_slash(str(w_single.resolve()))
                pairs[key] = (w_single, w_double)
        except OSError:
            continue

    return list(pairs.values())


def _collect_dual_output_tree(fs_root: _Path, *, skip_nested_fs: bool) -> dict[str, _Path]:
    """Collect relative output deliverable paths under both `<fs>/output` and `<fs>/<proj>/output`."""
    collected: dict[str, _Path] = {}
    direct_out = fs_root / "output"
    if direct_out.is_dir():
        try:
            for root, _, fnames in _os.walk(str(direct_out)):
                for fn in fnames:
                    if fn in {".keep", ".gitkeep"}:
                        continue
                    full_p = _Path(root) / fn
                    rel = full_p.relative_to(fs_root).as_posix()
                    collected[rel] = full_p
        except OSError:
            pass

    try:
        for proj_entry in fs_root.iterdir():
            if not proj_entry.is_dir() or proj_entry.name == "output":
                continue
            if skip_nested_fs and proj_entry.name == "filesystem":
                continue
            out_dir = proj_entry / "output"
            if out_dir.is_dir():
                for root, _, fnames in _os.walk(str(out_dir)):
                    for fn in fnames:
                        if fn in {".keep", ".gitkeep"}:
                            continue
                        full_p = _Path(root) / fn
                        rel = full_p.relative_to(fs_root).as_posix()
                        collected[rel] = full_p
    except OSError:
        pass
    return collected


def _check_dual_paths(paths: list[str]) -> tuple[list[str], list[str]]:
    """Detect missing or out-of-sync deliverables between primary workspace and nested `/filesystem/` mirror."""
    alerts: list[str] = []
    crit: list[str] = []
    pairs = _discover_dual_filesystem_pairs(paths)

    for single_fs, double_fs in pairs:
        single_output_files = _collect_dual_output_tree(single_fs, skip_nested_fs=True)
        double_output_files = _collect_dual_output_tree(double_fs, skip_nested_fs=False)
        single_label = (
            "/filesystem/"
            if single_fs.name == "filesystem"
            else _norm_slash(str(single_fs)).rstrip("/") + "/"
        )
        double_label = (
            "/filesystem/filesystem/"
            if single_fs.name == "filesystem"
            else _norm_slash(str(double_fs)).rstrip("/") + "/"
        )

        all_rels = sorted(set(single_output_files.keys()) | set(double_output_files.keys()))
        for rel in all_rels:
            s_path = single_output_files.get(rel)
            d_path = double_output_files.get(rel)
            expected_single = single_fs / _Path(rel)
            expected_double = double_fs / _Path(rel)

            if s_path is not None and d_path is None:
                d_parent = _norm_slash(str(expected_double.parent))
                s_str = _norm_slash(str(s_path))
                d_str = _norm_slash(str(expected_double))
                cmd = f'mkdir -p "{d_parent}" && cp -f "{s_str}" "{d_str}"'
                msg = (
                    f"Dual-path mirror missing: {s_str} exists under {single_label} "
                    f"but mirror {d_str} is missing under {double_label}. "
                    f"Sync command: {cmd}"
                )
                alerts.append(msg)
                crit.append(msg)
            elif d_path is not None and s_path is None:
                s_parent = _norm_slash(str(expected_single.parent))
                s_str = _norm_slash(str(expected_single))
                d_str = _norm_slash(str(d_path))
                cmd = f'mkdir -p "{s_parent}" && cp -f "{d_str}" "{s_str}"'
                msg = (
                    f"Dual-path mirror missing: {d_str} exists under {double_label} "
                    f"but mirror {s_str} is missing under {single_label}. "
                    f"Sync command: {cmd}"
                )
                alerts.append(msg)
                crit.append(msg)
            elif s_path is not None and d_path is not None:
                try:
                    s_stat = s_path.stat()
                    d_stat = d_path.stat()
                    mismatch = s_stat.st_size != d_stat.st_size
                    if not mismatch:
                        mismatch = _sha256_prefix(str(s_path)) != _sha256_prefix(str(d_path))
                    if mismatch:
                        src, dst = (
                            (s_path, d_path)
                            if s_stat.st_mtime >= d_stat.st_mtime
                            else (d_path, s_path)
                        )
                        src_str = _norm_slash(str(src))
                        dst_str = _norm_slash(str(dst))
                        cmd = f'cp -f "{src_str}" "{dst_str}"'
                        msg = (
                            f"Dual-path files out of sync: {_norm_slash(str(s_path))} "
                            f"({s_stat.st_size} B) != {_norm_slash(str(d_path))} ({d_stat.st_size} B). "
                            f"Sync command: {cmd}"
                        )
                        alerts.append(msg)
                        crit.append(msg)
                except OSError:
                    pass

    return alerts, crit


def _extract_requirement_items(data: Any) -> list[dict[str, Any]]:
    """Normalize diverse JSON schemas for requirements_register.json into flat item dicts."""
    items: list[dict[str, Any]] = []
    if isinstance(data, list):
        for idx, elem in enumerate(data):
            if isinstance(elem, dict):
                items.append(elem)
            elif isinstance(elem, bool):
                items.append({"id": f"item_{idx + 1}", "passed": elem})
    elif isinstance(data, dict):
        if "requirements" in data and isinstance(data["requirements"], (list, dict)):
            return _extract_requirement_items(data["requirements"])

        category_keys = [
            k
            for k, v in data.items()
            if isinstance(v, list)
            and k
            in {
                "items",
                "checks",
                "constraints",
                "hard_constraints",
                "soft_constraints",
                "deliverables",
                "citations",
                "mcp_actions",
            }
        ]
        if category_keys:
            for k in category_keys:
                for sub in data[k]:
                    if isinstance(sub, dict):
                        merged = {"category": k, **sub}
                        items.append(merged)
        else:
            for k, v in data.items():
                if k in {"version", "task", "notes", "summary", "updated_at"}:
                    continue
                if isinstance(v, dict):
                    merged = {"id": str(k), **v}
                    items.append(merged)
                elif isinstance(v, bool):
                    items.append({"id": str(k), "passed": v})
    return items


def _is_requirement_passed(item: dict[str, Any]) -> bool:
    if "passed" in item:
        return item["passed"] is True
    if "PASS" in item:
        return item["PASS"] is True
    status = str(item.get("status", "")).strip().upper()
    if status in {"PASS", "PASSED", "TRUE", "OK", "VERIFIED"}:
        return True
    return False


_PLACEHOLDER_TOKEN_RE = _re.compile(
    r"(?:\[\s*(?:TBD|TODO|INSERT\b|PLACEHOLDER|FILL\s+IN)[^\]]*\]"
    r"|Traceback \(most recent call last\):)",
    _re.IGNORECASE,
)
_MUSTACHE_PLACEHOLDER_RE = _re.compile(r"\{\{\s*[A-Za-z_][A-Za-z0-9_.]*\s*\}\}")


def _scan_text_for_placeholders(text: str, label: str, *, check_mustache: bool = True) -> list[str]:
    """Flag unresolved `[TBD]`/`[TODO]`/`[INSERT...]`/`{{var}}` or leaked Python tracebacks."""
    errs: list[str] = []
    m = _PLACEHOLDER_TOKEN_RE.search(text or "")
    if m:
        snippet = m.group(0)[:60]
        errs.append(
            f"Unresolved placeholder or traceback in deliverable {label}: found {snippet!r} "
            "(replace all placeholders/tracebacks with verified engineering content)."
        )
    if check_mustache:
        mm = _MUSTACHE_PLACEHOLDER_RE.search(text or "")
        if mm:
            errs.append(
                f"Unrendered template variable in deliverable {label}: found {mm.group(0)!r}."
            )
    return errs


def _extract_docx_text_stdlib(docx_source: str | bytes) -> str:
    """Extract paragraph/table/header/footer text from `.docx` XML cleanly without splitting numbers or leaking `<w:del>`/`<mc:Fallback>`."""
    target: str | _io.BytesIO = (
        _io.BytesIO(docx_source) if isinstance(docx_source, bytes) else docx_source
    )
    lines: list[str] = []

    def _walk_para(p_el: Any) -> str:
        buf: list[str] = []

        def _rec(node: Any) -> None:
            ln = _xml_local_name(node.tag)
            if ln in ("del", "moveFrom", "instrText", "fldChar", "Fallback"):
                return
            if ln == "t" and node.text:
                buf.append(node.text)
                return
            if ln == "tab":
                buf.append("\t")
                return
            if ln in ("br", "cr"):
                buf.append("\n")
                return
            for ch in node:
                _rec(ch)

        _rec(p_el)
        return "".join(buf).strip()

    with _zipfile.ZipFile(target, "r") as zf:
        for m in zf.namelist():
            if m.startswith("word/") and m.endswith(".xml") and (
                "document" in m or "header" in m or "footer" in m
            ):
                root = _ET.fromstring(zf.read(m))
                for el in root.iter():
                    if _xml_local_name(el.tag) == "p":
                        pt = _walk_para(el)
                        if pt:
                            lines.append(pt)
    return "\n".join(lines)


def _evaluate_numeric_requirement_claim(item: dict[str, Any], req_id: str, desc: str) -> str | None:
    """Deterministic Anti-Goodhart inequality & file-existence check on `passed=true` register entries."""
    v_file = item.get("verified_file")
    if isinstance(v_file, str) and v_file.strip():
        vf = v_file.strip()
        if _os.path.isabs(vf):
            if not _os.path.exists(vf):
                return (
                    f"Anti-Goodhart Evidence Ledger REJECTED {req_id}: marked passed=true, "
                    f"but verified_file {vf!r} does not exist on disk."
                )
            if _os.path.isfile(vf) and _os.path.getsize(vf) == 0:
                return (
                    f"Anti-Goodhart Evidence Ledger REJECTED {req_id}: marked passed=true, "
                    f"but verified_file {vf!r} is 0 bytes."
                )

    raw_margin = item.get("margin")
    if isinstance(raw_margin, (int, float)) and not isinstance(raw_margin, bool):
        m_val = float(raw_margin)
        if not _math.isfinite(m_val) or m_val < -1e-9:
            return (
                f"Anti-Goodhart Evidence Ledger REJECTED {req_id}: marked passed=true, "
                f"but margin={raw_margin!r} < 0 ({desc[:80]})."
            )

    comp_raw = item.get("computed_value", item.get("actual_value"))
    lim_raw = item.get("limit_value", item.get("threshold"))
    op_raw = str(item.get("op") or item.get("operator") or "").strip()
    if comp_raw is not None and lim_raw is not None and op_raw in {"<=", "<", ">=", ">", "==", "="}:
        try:
            cv = float(comp_raw)
            lv = float(lim_raw)
        except (TypeError, ValueError):
            return (
                f"Anti-Goodhart Evidence Ledger REJECTED {req_id}: non-numeric "
                f"computed_value={comp_raw!r} / limit_value={lim_raw!r}."
            )
        if not (_math.isfinite(cv) and _math.isfinite(lv)):
            return (
                f"Anti-Goodhart Evidence Ledger REJECTED {req_id}: NaN/Inf in "
                f"computed_value={cv!r} / limit_value={lv!r}."
            )
        tol = 1e-9 * max(1.0, abs(lv))
        if op_raw == "<=":
            holds = cv <= lv + tol
        elif op_raw == "<":
            holds = cv < lv + tol
        elif op_raw == ">=":
            holds = cv >= lv - tol
        elif op_raw == ">":
            holds = cv > lv - tol
        else:
            holds = abs(cv - lv) <= 1e-6 * max(1.0, abs(lv))
        if not holds:
            return (
                f"Anti-Goodhart Evidence Ledger REJECTED {req_id}: marked passed=true, "
                f"but computed_value={cv} violates {op_raw} {lv} ({desc[:80]})."
            )
    return None


def _audit_requirements_register(reg_path: str | None) -> tuple[dict[str, Any], list[str], list[str]]:
    """Inspect requirements_register.json if present, flag passed=false items, and verify numeric claims."""
    crit: list[str] = []
    warns: list[str] = []
    if not reg_path or not _os.path.isfile(reg_path):
        return {"present": False}, crit, warns

    try:
        with open(reg_path, "r", encoding="utf-8") as f:
            raw = _json.load(f)
    except Exception as exc:
        msg = f"requirements_register.json at {reg_path} is invalid JSON: {exc}"
        crit.append(msg)
        return {"present": True, "path": reg_path, "valid_json": False, "error": str(exc)}, crit, warns

    items = _extract_requirement_items(raw)
    total = len(items)
    passed_count = 0
    unmet: list[dict[str, str]] = []
    goodhart_rejections: list[str] = []
    knife_edge_items: list[str] = []
    for idx, item in enumerate(items):
        req_id = str(item.get("id") or item.get("name") or f"REQ-{idx + 1}")
        desc = str(item.get("description") or item.get("requirement") or item.get("check") or "").strip()
        if _is_requirement_passed(item):
            gh_err = _evaluate_numeric_requirement_claim(item, req_id, desc)
            if gh_err:
                goodhart_rejections.append(gh_err)
                unmet.append({"id": req_id, "description": gh_err[:200]})
            else:
                passed_count += 1
                # G-05b: CATTS knife-edge binding margin detection (0 <= rel_margin <= 5%)
                try:
                    _raw_m = item.get("margin")
                    _lim_r = item.get("limit_value", item.get("threshold"))
                    _comp_r = item.get("computed_value", item.get("actual_value"))
                    _op_r = str(item.get("op") or item.get("operator") or "").strip()
                    _rel_m: float | None = None
                    if isinstance(_raw_m, (int, float)) and not isinstance(_raw_m, bool) and _lim_r is not None:
                        _lv = abs(float(_lim_r))
                        if _lv > 1e-12:
                            _rel_m = float(_raw_m) / _lv
                    elif _comp_r is not None and _lim_r is not None and _op_r in {"<=", "<", ">=", ">"}:
                        _cv, _lv_s = float(_comp_r), float(_lim_r)
                        if abs(_lv_s) > 1e-12:
                            _rel_m = ((_lv_s - _cv) / abs(_lv_s)) if _op_r in {"<=", "<"} else ((_cv - _lv_s) / abs(_lv_s))
                    if _rel_m is not None and _math.isfinite(_rel_m) and 0.0 <= _rel_m <= 0.05:
                        knife_edge_items.append(
                            f"{req_id} (rel_margin={_rel_m * 100.0:.2f}%, {desc[:60]})"
                        )
                except (TypeError, ValueError):
                    pass
        else:
            unmet.append({"id": req_id, "description": desc[:200]})

    crit.extend(goodhart_rejections)
    if knife_edge_items:
        warns.append(
            f"[KNIFE_EDGE_MARGIN] {len(knife_edge_items)} passed requirement(s) are within <=5% of hard "
            f"feasibility limits: {'; '.join(knife_edge_items[:6])}. Prioritize independent recomputation "
            "and unit/boundary verification on these binding constraints!"
        )
    failed_count = len(unmet)
    summary: dict[str, Any] = {
        "present": True,
        "path": reg_path,
        "valid_json": True,
        "total": total,
        "passed": passed_count,
        "failed": failed_count,
        "goodhart_rejected": len(goodhart_rejections),
        "unmet": unmet[:50],
    }

    if total == 0:
        warns.append(f"requirements_register.json ({reg_path}) contains 0 requirement entries.")
    elif failed_count > 0:
        preview = ", ".join(
            f"{u['id']}" + (f" ({u['description'][:60]})" if u["description"] else "")
            for u in unmet[:8]
        )
        more = f" (+{failed_count - 8} more)" if failed_count > 8 else ""
        crit.append(
            f"Requirements Register gate FAILED: {failed_count}/{total} requirement(s) unmet or rejected "
            f"in {reg_path}: {preview}{more}"
        )
    return summary, crit, warns


def _resolve_requirements_register_path(
    paths: list[str],
    scratch_root: str,
    explicit_reg_path: str | None,
    use_container_default: bool,
) -> str | None:
    if explicit_reg_path:
        return explicit_reg_path if _os.path.isfile(explicit_reg_path) else explicit_reg_path

    candidates: list[str] = [
        _os.path.join(scratch_root, "requirements_register.json"),
        _os.path.join(_os.path.dirname(scratch_root.rstrip("/\\")), "requirements_register.json"),
    ]
    for p in paths:
        if _os.path.isfile(p) and _os.path.basename(p) == "requirements_register.json":
            return p
        if _os.path.isdir(p):
            candidates.append(_os.path.join(p, "requirements_register.json"))
            candidates.append(_os.path.join(p, "_vanguard", "requirements_register.json"))

    if use_container_default:
        candidates.append("/tmp/_vanguard/requirements_register.json")

    for cand in candidates:
        if cand and _os.path.isfile(cand):
            return cand
    return None


def _run_audit_engine(
    paths: list[str],
    scratch_root: str,
    baseline_snapshot: list[str] | None = None,
    render_visuals: bool = True,
    requirements_register_path: str | None = None,
    use_container_default_register: bool = False,
    quarantine_clutter: bool = False,
) -> dict[str, Any]:
    if use_container_default_register:
        for _venv_root in ("/app/.venv", "/app/tools/.venv", "/opt/venv", "/root/.venv"):
            if _os.path.isdir(_venv_root):
                for _sp in _Path(_venv_root).glob("lib/python*/site-packages"):
                    _sp_s = str(_sp)
                    if _sp_s not in _os.sys.path:
                        _os.sys.path.append(_sp_s)

    critical_errors: list[str] = []
    warnings: list[str] = []
    files_meta: list[dict[str, Any]] = []
    xlsx_issues: list[str] = []
    cad_bim_issues: list[str] = []
    rendered_pngs: list[str] = []
    standalone_xart_payloads: list[tuple[str, str, Any]] = []
    standalone_narr_docs: list[tuple[str, str]] = []

    renders_dir = _os.path.join(scratch_root, "renders")
    recalc_dir = _os.path.join(scratch_root, "recalc")
    superseded_basenames = _load_superseded_basenames(scratch_root)
    _os.makedirs(scratch_root, exist_ok=True)
    scratch_norm = _norm_slash(_os.path.abspath(scratch_root))

    baseline_paths, baseline_sizes = _parse_baseline_set(baseline_snapshot)
    has_baseline = bool(baseline_paths)

    seen_abs_files: set[str] = set()
    total_deliverable_bytes = 0
    total_deliverable_count = 0

    for raw_target in paths:
        if not raw_target:
            continue
        if _os.path.islink(raw_target):
            if _os.path.isdir(raw_target):
                # Resolve container OS directory mount symlinks (e.g. World-MCP `/app/files -> /filesystem`)
                # while still rejecting symlink files and all nested symlinks inside the walked tree below.
                raw_target = _os.path.realpath(raw_target)
            else:
                critical_errors.append(
                    f"Symlink rejected in deliverable path: {raw_target} (symlinks are prohibited in deliverables)."
                )
                continue
        if not _os.path.exists(raw_target):
            continue

        if _os.path.isfile(raw_target):
            walk_items = [(_os.path.dirname(_os.path.abspath(raw_target)), [], [_os.path.basename(raw_target)])]
            root_anchor = _os.path.dirname(_os.path.abspath(raw_target))
        else:
            walk_items = list(_os.walk(raw_target, topdown=True, followlinks=False))
            root_anchor = _os.path.abspath(raw_target)

        seen_rel_casefold: dict[str, str] = {}

        for current_root, dirnames, filenames in walk_items:
            norm_curr = _norm_slash(_os.path.abspath(current_root))
            if norm_curr == scratch_norm or norm_curr.startswith(scratch_norm + "/"):
                dirnames[:] = []
                continue

            kept_dirs: list[str] = []
            for dname in dirnames:
                full_d = _os.path.join(current_root, dname)
                norm_full_d = _norm_slash(_os.path.abspath(full_d))
                if norm_full_d in ("/tests", "/grader", "/verifier", "/evaluation"):
                    continue
                if _os.path.islink(full_d):
                    critical_errors.append(
                        f"Symlink directory rejected in workspace/output: {full_d}"
                    )
                    continue
                if dname in _SKIP_DIR_NAMES:
                    continue
                rel_d = _norm_slash(_os.path.relpath(full_d, root_anchor))
                folded_d = rel_d.casefold()
                if folded_d in seen_rel_casefold and seen_rel_casefold[folded_d] != rel_d:
                    critical_errors.append(
                        f"Case-insensitive directory collision detected: "
                        f"{seen_rel_casefold[folded_d]!r} vs {rel_d!r} under {root_anchor}"
                    )
                else:
                    seen_rel_casefold[folded_d] = rel_d
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in filenames:
                full_f = _os.path.join(current_root, fname)
                if _os.path.islink(full_f):
                    critical_errors.append(
                        f"Symlink file rejected in deliverables: {full_f}"
                    )
                    continue

                if fname == "requirements_register.json" and (
                    "_vanguard" in _norm_slash(full_f) or requirements_register_path == full_f
                ):
                    continue

                rel_f = _norm_slash(_os.path.relpath(full_f, root_anchor))
                folded_f = rel_f.casefold()
                if folded_f in seen_rel_casefold and seen_rel_casefold[folded_f] != rel_f:
                    critical_errors.append(
                        f"Case-insensitive filename collision detected: "
                        f"{seen_rel_casefold[folded_f]!r} vs {rel_f!r} under {root_anchor}"
                    )
                else:
                    seen_rel_casefold[folded_f] = rel_f

                abs_norm = _norm_slash(_os.path.abspath(full_f))
                raw_norm = _norm_slash(full_f)
                if abs_norm in seen_abs_files:
                    continue
                seen_abs_files.add(abs_norm)

                try:
                    st = _os.stat(full_f)
                except OSError as exc:
                    warnings.append(f"Could not stat file {full_f}: {exc}")
                    continue

                size_bytes = st.st_size
                in_output_dir = bool(
                    _re.search(r"(?:^|/)(?:output|submission|deliverables)(?:/|$)", abs_norm, _re.IGNORECASE)
                )
                if has_baseline and not in_output_dir:
                    if raw_norm in baseline_paths or abs_norm in baseline_paths:
                        prev_size = baseline_sizes.get(raw_norm, baseline_sizes.get(abs_norm))
                        if prev_size is None or prev_size == size_bytes:
                            continue

                if fname == "requirements_register.json":
                    continue

                total_deliverable_count += 1
                total_deliverable_bytes += size_bytes
                ext = _os.path.splitext(fname)[1].lower()
                mtime_ns = int(
                    getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))
                )
                sha256_hex = ""
                if 0 < size_bytes <= _MAX_SINGLE_FILE_BYTES:
                    try:
                        sha256_hex = _sha256_prefix(full_f, max_bytes=4 * 1024 * 1024)
                    except OSError:
                        sha256_hex = ""

                file_record: dict[str, Any] = {
                    "path": full_f,
                    "rel_path": rel_f,
                    "size_bytes": size_bytes,
                    "mtime_ns": mtime_ns,
                    "sha256": sha256_hex,
                    "ext": ext,
                }

                if size_bytes > _MAX_SINGLE_FILE_BYTES:
                    mib = size_bytes / (1024 * 1024)
                    critical_errors.append(
                        f"File exceeds 95 MiB single-file limit ({mib:.2f} MiB > 95 MiB): {full_f}"
                    )

                if size_bytes == 0 and fname not in _BENIGN_ZERO_BYTE_NAMES and not fname.startswith("."):
                    critical_errors.append(
                        f"Zero-byte (0 B) deliverable file detected: {full_f}"
                    )

                if ext in _UNREADABLE_OFFICE_EXTS:
                    warnings.append(
                        f"Unreadable LibreOffice format ({ext}) at {full_f}: rubric graders "
                        "only read filename/size for .odt/.ods/.odp; export to .docx/.xlsx/.pptx/.pdf instead."
                    )

                if size_bytes > 0 and size_bytes <= _MAX_SINGLE_FILE_BYTES:
                    if ext == ".zip":
                        z_crit, z_warn, z_xlsx, z_members = _audit_zip_archive(
                            full_f,
                            recalc_dir,
                            superseded_basenames=superseded_basenames,
                            scratch_root=scratch_root,
                        )
                        file_record["zip_members"] = z_members
                        critical_errors.extend(z_crit)
                        warnings.extend(z_warn)
                        xlsx_issues.extend(z_xlsx)
                    elif ext == ".xlsx":
                        x_crit, x_warn, x_issues = _audit_single_xlsx(full_f, recalc_dir)
                        critical_errors.extend(x_crit)
                        warnings.extend(x_warn)
                        xlsx_issues.extend(x_issues)
                        if size_bytes <= 15 * 1024 * 1024:
                            try:
                                with open(full_f, "rb") as _xf:
                                    _xbytes = _xf.read()
                                standalone_xart_payloads.append((full_f, ".xlsx", _xbytes))
                                if _CONSTRAINT_REG_FILENAME_RE.search(fname):
                                    _rc, _rw = _audit_constraint_register_deliverable(
                                        full_f, fname, ext, _xbytes, superseded_basenames
                                    )
                                    critical_errors.extend(_rc)
                                    warnings.extend(_rw)
                            except OSError:
                                pass
                        elif _CONSTRAINT_REG_FILENAME_RE.search(fname) and size_bytes <= 25 * 1024 * 1024:
                            try:
                                with open(full_f, "rb") as _rf:
                                    _rc, _rw = _audit_constraint_register_deliverable(
                                        full_f, fname, ext, _rf.read(), superseded_basenames
                                    )
                                critical_errors.extend(_rc)
                                warnings.extend(_rw)
                            except OSError:
                                pass
                    elif ext in {".csv", ".json"} and _CONSTRAINT_REG_FILENAME_RE.search(fname) and size_bytes <= 25 * 1024 * 1024:
                        try:
                            with open(full_f, "rb") as _rf:
                                _rc, _rw = _audit_constraint_register_deliverable(
                                    full_f, fname, ext, _rf.read(), superseded_basenames
                                )
                            critical_errors.extend(_rc)
                            warnings.extend(_rw)
                        except OSError:
                            pass
                        if ext == ".csv":
                            warnings.extend(_audit_csv_math_integrity(full_f))
                            if size_bytes <= 5 * 1024 * 1024:
                                try:
                                    with open(full_f, "r", encoding="utf-8-sig", errors="replace") as _cf:
                                        standalone_xart_payloads.append((full_f, ".csv", _cf.read()))
                                except OSError:
                                    pass
                    elif ext == ".csv" and size_bytes <= 25 * 1024 * 1024:
                        warnings.extend(_audit_csv_math_integrity(full_f))
                        if size_bytes <= 5 * 1024 * 1024:
                            try:
                                with open(full_f, "r", encoding="utf-8-sig", errors="replace") as _cf:
                                    standalone_xart_payloads.append((full_f, ".csv", _cf.read()))
                            except OSError:
                                pass
                    elif ext == ".dxf":
                        d_crit, d_warn, d_cad, d_pngs = _audit_dxf_file(
                            full_f, renders_dir, render_visuals
                        )
                        critical_errors.extend(d_crit)
                        warnings.extend(d_warn)
                        cad_bim_issues.extend(d_cad)
                        rendered_pngs.extend(d_pngs)
                    elif ext == ".ifc":
                        i_crit, i_warn, i_cad = _audit_ifc_file(full_f)
                        critical_errors.extend(i_crit)
                        warnings.extend(i_warn)
                        cad_bim_issues.extend(i_cad)
                    elif ext == ".pdf":
                        warnings.extend(_audit_pdf_text_and_blank_pages(full_f))
                        if size_bytes <= 15 * 1024 * 1024:
                            try:
                                _gl_pf = _load_grader_lens_module(scratch_root)
                                if _gl_pf is not None:
                                    _ptxt_s = _gl_pf._extract_pdf_text_optional(full_f)
                                    if _ptxt_s:
                                        warnings.extend(
                                            _audit_narrative_report_text(
                                                full_f,
                                                _os.path.basename(full_f),
                                                _ptxt_s,
                                                superseded_basenames=superseded_basenames,
                                                check_silent_exclusion=False,
                                            )
                                        )
                                        if _NARRATIVE_REPORT_FILENAME_RE.search(_os.path.basename(full_f)):
                                            standalone_narr_docs.append((full_f, _ptxt_s))
                                        standalone_xart_payloads.append((full_f, ".pdf", _ptxt_s))
                            except Exception:
                                pass
                        if render_visuals:
                            p_crit, p_warn, p_pngs = _render_pdf_pages(
                                full_f, renders_dir, max_pages=2
                            )
                            critical_errors.extend(p_crit)
                            warnings.extend(p_warn)
                            rendered_pngs.extend(p_pngs)
                        else:
                            try:
                                with open(full_f, "rb") as _pf:
                                    _phead = _pf.read(1024)
                                if b"%PDF-" not in _phead:
                                    critical_errors.append(
                                        f"Corrupt PDF file {full_f}: missing %PDF- header."
                                    )
                            except OSError as _pexc:
                                critical_errors.append(
                                    f"Unreadable PDF file {full_f}: {_pexc}"
                                )
                    elif ext == ".docx":
                        w_crit, w_warn, w_pngs = _audit_docx_file(
                            full_f,
                            recalc_dir,
                            renders_dir,
                            render_visuals,
                            superseded_basenames=superseded_basenames,
                            check_silent_exclusion=False,
                        )
                        critical_errors.extend(w_crit)
                        warnings.extend(w_warn)
                        rendered_pngs.extend(w_pngs)
                        if size_bytes <= 15 * 1024 * 1024:
                            try:
                                with open(full_f, "rb") as _df:
                                    _dbytes = _df.read()
                                standalone_xart_payloads.append((full_f, ".docx", _dbytes))
                                if _NARRATIVE_REPORT_FILENAME_RE.search(_os.path.basename(full_f)):
                                    standalone_narr_docs.append((full_f, _extract_docx_text_stdlib(_dbytes)))
                            except Exception:
                                pass
                    elif ext == ".py":
                        critical_errors.extend(_audit_python_file(full_f))
                    elif ext in {".md", ".txt"} and size_bytes <= 5 * 1024 * 1024:
                        try:
                            with open(full_f, "r", encoding="utf-8", errors="replace") as tf:
                                md_txt = tf.read()
                            critical_errors.extend(
                                _scan_text_for_placeholders(md_txt, full_f, check_mustache=True)
                            )
                            warnings.extend(
                                _audit_narrative_report_text(
                                    full_f,
                                    _os.path.basename(full_f),
                                    md_txt,
                                    superseded_basenames=superseded_basenames,
                                    check_silent_exclusion=False,
                                )
                            )
                            if _NARRATIVE_REPORT_FILENAME_RE.search(_os.path.basename(full_f)):
                                standalone_narr_docs.append((full_f, md_txt))
                            standalone_xart_payloads.append((full_f, ext, md_txt))
                        except OSError:
                            pass
                    elif ext == ".json" and size_bytes <= 5 * 1024 * 1024:
                        try:
                            with open(full_f, "rb") as jf:
                                _j_raw = jf.read()
                            warnings.extend(
                                _audit_json_deliverable_completeness(
                                    full_f, _os.path.basename(full_f), _j_raw
                                )
                            )
                            _bn_j = _os.path.basename(full_f).lower()
                            if _bn_j not in {"requirements_register.json", "corpus_triage.json", "manifest.json", "design_state.json"}:
                                try:
                                    _j_parsed = _json.loads(_j_raw.decode("utf-8-sig", errors="replace"))
                                    if isinstance(_j_parsed, dict):
                                        standalone_xart_payloads.append((full_f, ".json", _j_parsed))
                                except Exception:
                                    pass
                        except OSError:
                            pass

                files_meta.append(file_record)

    # Archipelago Baseline Input-File Deletion Protection:
    # Flag if any pre-existing baseline file outside `output/` under an audited root was deleted!
    if baseline_snapshot:
        audited_roots = [
            _norm_slash(_os.path.abspath(rt))
            for rt in paths
            if rt and _os.path.isdir(rt)
        ]
        deleted_baseline: list[str] = []
        for entry in baseline_snapshot:
            raw_bp = entry.split("|", 1)[0].strip() if "|" in entry else entry.strip()
            if not raw_bp:
                continue
            norm_bp = _norm_slash(_os.path.abspath(raw_bp))
            bname_bp = _posixpath.basename(norm_bp)
            if bname_bp in _BENIGN_ZERO_BYTE_NAMES:
                continue
            if _re.search(r"(?:^|/)(?:output|submission|deliverables)(?:/|$)", norm_bp, _re.IGNORECASE):
                continue
            under_audited = any(
                norm_bp == ar or norm_bp.startswith(ar + "/") for ar in audited_roots
            )
            if under_audited and not _os.path.exists(raw_bp) and not _os.path.exists(norm_bp):
                deleted_baseline.append(raw_bp)
        if deleted_baseline:
            sample_del = ", ".join(deleted_baseline[:5])
            more_del = f" (+{len(deleted_baseline) - 5} more)" if len(deleted_baseline) > 5 else ""
            critical_errors.append(
                f"Pre-existing baseline workspace file(s) deleted ({len(deleted_baseline)}): "
                f"{sample_del}{more_del}. Never delete baseline workspace/input files."
            )

    if total_deliverable_bytes > _MAX_TOTAL_TASK_BYTES:
        total_mib = total_deliverable_bytes / (1024 * 1024)
        critical_errors.append(
            f"Total deliverable size exceeds 256 MiB task limit ({total_mib:.2f} MiB > 256 MiB)."
        )

    if total_deliverable_count > _MAX_TASK_FILES:
        critical_errors.append(
            f"Total deliverable file count exceeds 2000 limit ({total_deliverable_count} > 2000)."
        )

    # Warn when loose staging files coexist alongside submission.zip inside the same output/ folder
    by_parent_dir: dict[str, list[dict[str, Any]]] = {}
    for rec in files_meta:
        parent_norm = _norm_slash(_os.path.dirname(_os.path.abspath(str(rec["path"]))))
        by_parent_dir.setdefault(parent_norm, []).append(rec)
    for parent_norm, recs in by_parent_dir.items():
        sub_zips = [
            r
            for r in recs
            if _os.path.basename(str(r["path"])).lower() == "submission.zip"
            and r.get("zip_members")
        ]
        if sub_zips:
            zip_basenames = {
                _posixpath.basename(m.rstrip("/")).lower()
                for m in (sub_zips[0].get("zip_members") or [])
                if m.rstrip("/")
            }
            dup_loose_recs = [
                r
                for r in recs
                if _os.path.basename(str(r["path"])).lower() != "submission.zip"
                and int(r.get("size_bytes", 0)) > 0
                and (
                    _os.path.basename(str(r["path"])).lower() in zip_basenames
                    or bool(_re.search(r"(?:_draft|_backup|_old|\.bak$|\.tmp$)", _os.path.basename(str(r["path"])), _re.I))
                )
            ]
            if dup_loose_recs:
                if quarantine_clutter and has_baseline:
                    q_dir = _os.path.join(scratch_root, "quarantine")
                    _os.makedirs(q_dir, exist_ok=True)
                    moved_names: list[str] = []
                    for r_dup in dup_loose_recs:
                        dp_str = str(r_dup["path"])
                        dp_norm = _norm_slash(_os.path.abspath(dp_str))
                        if dp_norm in baseline_paths or _norm_slash(dp_str) in baseline_paths:
                            continue
                        try:
                            q_dst = _os.path.join(q_dir, _os.path.basename(dp_str))
                            _shutil.move(dp_str, q_dst)
                            moved_names.append(_os.path.basename(dp_str))
                            if r_dup in files_meta:
                                files_meta.remove(r_dup)
                        except OSError:
                            pass
                    if moved_names:
                        warnings.append(
                            f"Quarantined post-baseline loose staging clutter alongside submission.zip "
                            f"to {q_dir}: {', '.join(sorted(moved_names)[:8])}"
                        )
                else:
                    dup_loose = [_os.path.basename(str(r["path"])) for r in dup_loose_recs]
                    warnings.append(
                        f"Duplicate loose files in {parent_norm} alongside submission.zip "
                        f"({', '.join(sorted(dup_loose)[:6])}): stage unzipped files in /tmp/_vanguard/ "
                        "and remove loose duplicates from output/ if task.md expects only output/submission.zip."
                    )

    # Detect newer staged candidates left unpromoted in <scratch_root>/_staging
    staging_dir = _os.path.join(scratch_root, "_staging")
    if _os.path.isdir(staging_dir):
        out_by_name: dict[str, list[dict[str, Any]]] = {}
        for rec in files_meta:
            bname = _os.path.basename(str(rec.get("path") or "")).lower()
            if bname:
                out_by_name.setdefault(bname, []).append(rec)
        try:
            for st_entry in sorted(_os.listdir(staging_dir)):
                st_full = _os.path.join(staging_dir, st_entry)
                if not _os.path.isfile(st_full):
                    continue
                st_stat = _os.stat(st_full)
                if st_stat.st_size <= 0:
                    continue
                matched_outs = out_by_name.get(st_entry.lower()) or []
                for out_rec in matched_outs:
                    out_mtime_ns = int(out_rec.get("mtime_ns") or 0)
                    if st_stat.st_mtime_ns > out_mtime_ns + 1_000_000_000:
                        warnings.append(
                            f"[STAGED_UNPROMOTED] Newer staged candidate `{st_full}` ({st_stat.st_size} B) "
                            f"is newer than `{out_rec['path']}`: if the staged candidate passes validation "
                            "(0 clashes / 0 EXPRESS errors), promote it to `output/` before finalizing!"
                        )
                        break
        except OSError:
            pass

    dual_alerts, dual_crit = _check_dual_paths(paths)
    critical_errors.extend(dual_crit)

    if standalone_narr_docs and superseded_basenames:
        warnings.extend(_check_package_silent_exclusion(standalone_narr_docs, superseded_basenames))

    if standalone_xart_payloads:
        try:
            warnings.extend(_run_grader_lens_suite(standalone_xart_payloads, scratch_root))
        except Exception:
            pass

    reg_path = _resolve_requirements_register_path(
        paths=paths,
        scratch_root=scratch_root,
        explicit_reg_path=requirements_register_path,
        use_container_default=use_container_default_register,
    )
    req_summary, req_crit, req_warn = _audit_requirements_register(reg_path)
    critical_errors.extend(req_crit)
    warnings.extend(req_warn)
    # G-06: Warn in live container audits if deliverables exist without a Default-FAIL requirements_register.json
    if (
        use_container_default_register
        and not req_summary.get("present")
        and any(
            int(r.get("size_bytes", 0)) > 0
            and _os.path.basename(str(r.get("path", ""))) not in _BENIGN_ZERO_BYTE_NAMES
            for r in files_meta
        )
    ):
        warnings.append(
            "[REGISTER_MISSING] Deliverables exist on disk, but `/tmp/_vanguard/requirements_register.json` "
            "has not been created yet. Compile a Default-FAIL contract via `vanguard_grader_lens.extract_prompt_contract` "
            "and verify every requirement with numeric margins before finalizing."
        )

    return {
        "ok": len(critical_errors) == 0,
        "critical_errors": critical_errors,
        "warnings": warnings,
        "files": files_meta,
        "dual_path_alerts": dual_alerts,
        "xlsx_issues": xlsx_issues,
        "cad_bim_issues": cad_bim_issues,
        "rendered_pngs": rendered_pngs,
        "requirements_summary": req_summary,
    }
# === END_STANDALONE_AUDIT_ENGINE ===


_CONTAINER_MAIN_FOOTER = """

def _cli_main() -> None:
    import sys as _sys

    if hasattr(_sys.stdout, "reconfigure"):
        _sys.stdout.reconfigure(encoding="utf-8")

    cfg_path = _sys.argv[1]
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = _json.load(f)

    workdir = cfg.get("workdir") or "/workspace"
    scan_paths = list(cfg.get("paths") or [workdir])
    for extra in ("/filesystem", "/app/files"):
        if _os.path.isdir(extra) and extra not in scan_paths:
            scan_paths.append(extra)

    result = _run_audit_engine(
        paths=scan_paths,
        scratch_root=cfg.get("scratch_root") or "/tmp/_vanguard",
        baseline_snapshot=cfg.get("baseline_snapshot"),
        render_visuals=bool(cfg.get("render_visuals", True)),
        requirements_register_path=cfg.get("requirements_register_path"),
        use_container_default_register=True,
        quarantine_clutter=bool(cfg.get("quarantine_clutter", False)),
    )
    _sys.stdout.write(_AUDIT_BEGIN_MARKER + "\\n")
    _sys.stdout.write(_json.dumps(result, ensure_ascii=False) + "\\n")
    _sys.stdout.write(_AUDIT_END_MARKER + "\\n")
    _sys.stdout.flush()


if __name__ == "__main__":
    _cli_main()
"""


def _build_container_audit_script() -> str:
    src = Path(__file__).read_text(encoding="utf-8")
    begin_tag = "# === BEGIN_STANDALONE_AUDIT_ENGINE ==="
    end_tag = "# === END_STANDALONE_AUDIT_ENGINE ==="
    start = src.index(begin_tag) + len(begin_tag)
    end = src.index(end_tag)
    engine_code = src[start:end].strip()
    return "#!/usr/bin/env python3\nfrom __future__ import annotations\n\n" + engine_code + _CONTAINER_MAIN_FOOTER


CONTAINER_AUDIT_SCRIPT: str = _build_container_audit_script()


def audit_directory_local(
    paths: list[str],
    render_dir: str | None = None,
    *,
    render_visuals: bool = True,
    baseline_snapshot: list[str] | None = None,
    requirements_register_path: str | None = None,
) -> AuditReport:
    """Run the deterministic deliverable audit locally on Windows or Linux directories.

    Never mutates any audited directory. If ``render_dir`` is omitted, temporary
    recalc/render scratch files use an isolated OS temporary folder and are cleaned
    up unless visual PNGs were produced.
    """
    created_temp_dir: str | None = None
    if render_dir is not None:
        scratch_root = render_dir
    else:
        created_temp_dir = _tempfile.mkdtemp(prefix="vanguard_audit_")
        scratch_root = created_temp_dir

    try:
        raw = _run_audit_engine(
            paths=[str(p) for p in paths],
            scratch_root=scratch_root,
            baseline_snapshot=baseline_snapshot,
            render_visuals=render_visuals,
            requirements_register_path=requirements_register_path,
            use_container_default_register=False,
        )
        report = AuditReport.from_dict(raw)
        return report
    finally:
        if created_temp_dir and not _os.listdir(created_temp_dir):
            _shutil.rmtree(created_temp_dir, ignore_errors=True)
        elif created_temp_dir:
            renders_sub = _os.path.join(created_temp_dir, "renders")
            has_pngs = _os.path.isdir(renders_sub) and bool(_os.listdir(renders_sub))
            if not has_pngs:
                _shutil.rmtree(created_temp_dir, ignore_errors=True)


def _normalize_exec_output(raw_res: Any) -> tuple[int, str, str]:
    if isinstance(raw_res, str):
        return 0, raw_res, ""
    if isinstance(raw_res, dict):
        rc = int(raw_res.get("exit_code", raw_res.get("returncode", 0)) or 0)
        stdout = str(raw_res.get("stdout", raw_res.get("output", "")) or "")
        stderr = str(raw_res.get("stderr", "") or "")
        return rc, stdout, stderr
    if isinstance(raw_res, tuple):
        if len(raw_res) == 3:
            return int(raw_res[0]), str(raw_res[1] or ""), str(raw_res[2] or "")
        if len(raw_res) == 2:
            return 0, str(raw_res[0] or ""), str(raw_res[1] or "")
    rc = int(getattr(raw_res, "exit_code", getattr(raw_res, "returncode", 0)) or 0)
    stdout = str(getattr(raw_res, "stdout", getattr(raw_res, "output", "")) or "")
    stderr = str(getattr(raw_res, "stderr", "") or "")
    return rc, stdout, stderr


async def _invoke_exec_fn(exec_fn: Callable[..., Any], command: str, timeout_sec: float) -> tuple[int, str, str]:
    kwargs: dict[str, Any] = {}
    try:
        sig = inspect.signature(exec_fn)
        params = sig.parameters
        accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if "timeout_sec" in params or accepts_varkw:
            kwargs["timeout_sec"] = timeout_sec
        elif "timeout" in params:
            kwargs["timeout"] = timeout_sec
    except (TypeError, ValueError):
        pass

    res = exec_fn(command, **kwargs)
    if inspect.isawaitable(res):
        res = await res
    return _normalize_exec_output(res)


def _parse_audit_json_from_stdout(stdout: str) -> dict[str, Any] | None:
    if _AUDIT_BEGIN_MARKER in stdout and _AUDIT_END_MARKER in stdout:
        start = stdout.index(_AUDIT_BEGIN_MARKER) + len(_AUDIT_BEGIN_MARKER)
        end = stdout.index(_AUDIT_END_MARKER, start)
        payload = stdout[start:end].strip()
        return json.loads(payload)
    stripped = stdout.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return json.loads(stripped)
    return None


_COMPACT_AUDIT_SCRIPT_CACHE: bytes | None = None


def _get_compressed_audit_script_b64() -> str:
    """Return base64(zlib(minified CONTAINER_AUDIT_SCRIPT)) well under 32 KiB CLI limits."""
    global _COMPACT_AUDIT_SCRIPT_CACHE
    if _COMPACT_AUDIT_SCRIPT_CACHE is None:
        try:
            tree = _ast.parse(CONTAINER_AUDIT_SCRIPT)
            for node in _ast.walk(tree):
                if isinstance(node, (_ast.Module, _ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                    if (
                        node.body
                        and isinstance(node.body[0], _ast.Expr)
                        and isinstance(node.body[0].value, _ast.Constant)
                        and isinstance(node.body[0].value.value, str)
                    ):
                        node.body = node.body[1:] or [_ast.Pass()]
            compact_src = _ast.unparse(tree)
            _ast.parse(compact_src)
            src_bytes = compact_src.encode("utf-8")
        except Exception:
            src_bytes = CONTAINER_AUDIT_SCRIPT.encode("utf-8")
        _COMPACT_AUDIT_SCRIPT_CACHE = base64.b64encode(
            zlib.compress(src_bytes, level=9)
        )
    return _COMPACT_AUDIT_SCRIPT_CACHE.decode("ascii")


async def run_container_audit(
    exec_fn: Callable[..., Any],
    workdir: str,
    baseline_Snapshot: list[str] | None = None,
    render_visuals: bool = True,
    *,
    baseline_snapshot: list[str] | None = None,
    extra_paths: list[str] | None = None,
    scratch_root: str = "/tmp/_vanguard",
    requirements_register_path: str | None = None,
    quarantine_clutter: bool = False,
    timeout_sec: float = 90.0,
    write_file_fn: Callable[..., Any] | None = None,
    runner_already_deployed: bool = False,
) -> AuditReport:
    """Deploy and execute ``CONTAINER_AUDIT_SCRIPT`` strictly inside ``/tmp/_vanguard/``.

    Accepts ``baseline_Snapshot`` (and alias ``baseline_snapshot``) for pre-existing
    workspace snapshots and never modifies any pre-existing baseline file.
    """
    effective_baseline = (
        baseline_Snapshot if baseline_Snapshot is not None else baseline_snapshot
    )
    clean_workdir = (workdir or "/workspace").strip() or "/workspace"
    scan_paths = [clean_workdir]
    if extra_paths:
        for ep in extra_paths:
            if ep and ep not in scan_paths:
                scan_paths.append(ep)

    config_payload = {
        "workdir": clean_workdir,
        "paths": scan_paths,
        "scratch_root": scratch_root,
        "baseline_snapshot": effective_baseline,
        "render_visuals": render_visuals,
        "requirements_register_path": requirements_register_path,
        "quarantine_clutter": bool(quarantine_clutter),
    }

    q_scratch = shlex.quote(scratch_root)
    clean_scratch = scratch_root.rstrip("/") or "/tmp/_vanguard"
    runner_path = f"{clean_scratch}/_vanguard_audit_runner.py"
    cfg_path = f"{clean_scratch}/_vanguard_audit_cfg.json"
    cfg_json = json.dumps(config_payload, ensure_ascii=False)

    wrote_via_rpc = False
    if write_file_fn is not None:
        try:
            if not runner_already_deployed:
                r1 = write_file_fn(runner_path, CONTAINER_AUDIT_SCRIPT, append=False)
                if inspect.isawaitable(r1):
                    await r1
            r2 = write_file_fn(cfg_path, cfg_json, append=False)
            if inspect.isawaitable(r2):
                await r2
            wrote_via_rpc = True
        except Exception:  # noqa: BLE001
            wrote_via_rpc = False

    if wrote_via_rpc:
        command = f"python3 {shlex.quote(runner_path)} {shlex.quote(cfg_path)}"
    else:
        script_z_b64 = _get_compressed_audit_script_b64()
        cfg_z_b64 = base64.b64encode(
            zlib.compress(cfg_json.encode("utf-8"), level=9)
        ).decode("ascii")
        scratch_b64 = base64.b64encode(scratch_root.encode("utf-8")).decode("ascii")
        command = (
            f"mkdir -p {q_scratch} && "
            f"python3 -c \"import base64, pathlib, zlib; "
            f"d = pathlib.Path(base64.b64decode('{scratch_b64}').decode('utf-8')); "
            f"d.mkdir(parents=True, exist_ok=True); "
            f"(d / '_vanguard_audit_runner.py').write_bytes(zlib.decompress(base64.b64decode('{script_z_b64}'))); "
            f"(d / '_vanguard_audit_cfg.json').write_bytes(zlib.decompress(base64.b64decode('{cfg_z_b64}')))\" && "
            f"python3 {q_scratch}/_vanguard_audit_runner.py {q_scratch}/_vanguard_audit_cfg.json"
        )

    try:
        rc, stdout, stderr = await _invoke_exec_fn(exec_fn, command, timeout_sec=timeout_sec)
    except Exception as exc:
        return AuditReport(
            ok=False,
            critical_errors=[f"Container audit execution failed: {exc}"],
        )

    try:
        parsed = _parse_audit_json_from_stdout(stdout)
    except Exception as exc:
        parsed = None
        stderr = f"{stderr}\nJSON parse error: {exc}".strip()

    if parsed is None:
        detail = (stderr or stdout or f"exit_code={rc}")[:500]
        return AuditReport(
            ok=False,
            critical_errors=[f"Container audit did not return valid JSON report (rc={rc}): {detail}"],
        )

    return AuditReport.from_dict(parsed)
