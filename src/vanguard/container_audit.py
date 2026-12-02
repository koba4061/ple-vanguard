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
                for si in ss_root.iter():
                    if _xml_local_name(si.tag) == "si":
                        chunks = [
                            t_el.text or ""
                            for t_el in si.iter()
                            if _xml_local_name(t_el.tag) == "t"
                        ]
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


def _audit_docx_file(path: str, recalc_dir: str, renders_dir: str, render_visuals: bool) -> tuple[list[str], list[str], list[str]]:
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
        docx_txt = _extract_docx_text_stdlib(path)
        crit.extend(_scan_text_for_placeholders(docx_txt, path, check_mustache=True))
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
                        for si in ss_r.iter():
                            if _xml_local_name(si.tag) == "si":
                                shared.append(
                                    "".join(
                                        t.text or ""
                                        for t in si.iter()
                                        if _xml_local_name(t.tag) == "t"
                                    )
                                )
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


def _audit_narrative_report_text(
    label: str,
    basename: str,
    text: str,
    min_chars: int = 1200,
) -> list[str]:
    """Warn if a narrative Basis-of-Design / MOP / memo / report deliverable is overly brief or lacks headings."""
    if not _NARRATIVE_REPORT_FILENAME_RE.search(basename or ""):
        return []
    out: list[str] = []
    compact_len = len(_re.sub(r"\s+", " ", text or "").strip())
    if compact_len < min_chars:
        out.append(
            f"[REPORT_THIN] Narrative/Procedure/Basis-of-Design deliverable {label} is very brief "
            f"({compact_len} chars < {min_chars}): expand with explicit governing code clauses, "
            "superseded-document exclusions, design trade-off rationale, safety/hazard sections (where applicable), "
            "and final verified numerical summaries so rubric/judge criteria have direct citable evidence."
        )
    if (basename or "").lower().endswith(".md"):
        headings = _re.findall(r"(?m)^\s*#{1,3}\s+\S+", text or "")
        if len(headings) < 2:
            out.append(
                f"[REPORT_THIN] Markdown deliverable {label} has fewer than 2 section headings "
                f"(found {len(headings)}): organize into clear `##` engineering sections (Basis/Criteria, "
                "Methodology/Calculations, Safety/Compliance, Verified Results)."
            )
    return out


def _audit_json_deliverable_completeness(
    label: str,
    basename: str,
    raw_bytes: bytes,
) -> list[str]:
    """Warn if a deliverable JSON file leaves key operational/procurement arrays empty (`[]`)."""
    low_b = (basename or "").lower()
    if low_b in {"requirements_register.json", "corpus_triage.json", "manifest.json", "design_state.json"}:
        return []
    try:
        obj = _json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except Exception:
        return []
    if not isinstance(obj, dict):
        return []
    empty_keys: list[str] = []
    for k, v in obj.items():
        if isinstance(v, list) and len(v) == 0 and _JSON_NONEMPTY_LIST_KEY_RE.search(str(k)):
            empty_keys.append(str(k))
    if empty_keys:
        return [
            f"[JSON_EMPTY_FIELD] Deliverable JSON {label} has empty required-looking array field(s): "
            f"{', '.join(empty_keys[:6])}. Verify procurement/order/schedule/activity arrays are populated "
            "consistent with your engineering calculations and never left as `[]` stubs."
        ]
    return []


def _audit_zip_archive(
    path: str,
    recalc_dir: str,
    superseded_basenames: set[str] | None = None,
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Verify .zip archive integrity, list members, and inspect embedded .xlsx/.odt/collisions."""
    crit: list[str] = []
    warns: list[str] = []
    xlsx_issues: list[str] = []
    members: list[str] = []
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
                        warns.extend(_audit_narrative_report_text(f"{path}::{m}", _posixpath.basename(norm_m), txt_m))
                    elif ext == ".json" and info.file_size <= 5 * 1024 * 1024:
                        warns.extend(
                            _audit_json_deliverable_completeness(
                                f"{path}::{m}", _posixpath.basename(norm_m), zf.read(m)
                            )
                        )
                    elif ext == ".pdf" and info.file_size <= 50 * 1024 * 1024:
                        with zf.open(m, "r") as pdf_fh:
                            pdf_head = pdf_fh.read(1024)
                        if b"%PDF-" not in pdf_head:
                            crit.append(
                                f"Corrupt PDF inside .zip {path}::{m}: missing %PDF- header."
                            )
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
                            warns.extend(_audit_narrative_report_text(f"{path}::{m}", _posixpath.basename(norm_m), docx_txt_m))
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
    """Extract paragraph/table/header/footer text from `.docx` XML via stdlib."""
    target: str | _io.BytesIO = (
        _io.BytesIO(docx_source) if isinstance(docx_source, bytes) else docx_source
    )
    chunks: list[str] = []
    with _zipfile.ZipFile(target, "r") as zf:
        for m in zf.namelist():
            if m.startswith("word/") and m.endswith(".xml") and (
                "document" in m or "header" in m or "footer" in m
            ):
                root = _ET.fromstring(zf.read(m))
                for el in root.iter():
                    if _xml_local_name(el.tag) == "t" and el.text:
                        chunks.append(el.text)
    return " ".join(chunks)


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
        else:
            unmet.append({"id": req_id, "description": desc[:200]})

    crit.extend(goodhart_rejections)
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
                            full_f, recalc_dir, superseded_basenames=superseded_basenames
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
                        if _CONSTRAINT_REG_FILENAME_RE.search(fname) and size_bytes <= 25 * 1024 * 1024:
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
                            full_f, recalc_dir, renders_dir, render_visuals
                        )
                        critical_errors.extend(w_crit)
                        warnings.extend(w_warn)
                        rendered_pngs.extend(w_pngs)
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
                                _audit_narrative_report_text(full_f, _os.path.basename(full_f), md_txt)
                            )
                        except OSError:
                            pass
                    elif ext == ".json" and size_bytes <= 5 * 1024 * 1024:
                        try:
                            with open(full_f, "rb") as jf:
                                warnings.extend(
                                    _audit_json_deliverable_completeness(
                                        full_f, _os.path.basename(full_f), jf.read()
                                    )
                                )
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

    reg_path = _resolve_requirements_register_path(
        paths=paths,
        scratch_root=scratch_root,
        explicit_reg_path=requirements_register_path,
        use_container_default=use_container_default_register,
    )
    req_summary, req_crit, req_warn = _audit_requirements_register(reg_path)
    critical_errors.extend(req_crit)
    warnings.extend(req_warn)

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

    script_z_b64 = _get_compressed_audit_script_b64()
    cfg_z_b64 = base64.b64encode(
        zlib.compress(json.dumps(config_payload, ensure_ascii=False).encode("utf-8"), level=9)
    ).decode("ascii")
    scratch_b64 = base64.b64encode(scratch_root.encode("utf-8")).decode("ascii")

    q_scratch = shlex.quote(scratch_root)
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
