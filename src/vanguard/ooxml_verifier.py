# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Pure-Python OOXML `<f>` + `<v>` Dual-Mode Formula Evaluator & Cache Injector.

Eliminates the PLE `.xlsx` grading trap where:
1. Formula-structure graders (`openpyxl(..., data_only=False)`) require live Excel
   formulas (`=SUM(...)`, `=B4*C4`, `=NPV(...)`) inside `<f>` tags, AND
2. Cached-value graders (`openpyxl(..., data_only=True)` or `pandas.read_excel`)
   require pre-computed `<v>` tags, which `openpyxl` / `XlsxWriter` omit and
   headless `soffice` cannot populate in slim containers lacking LibreOffice.

Key guarantees:
- 100% Python stdlib (`xml.etree.ElementTree`, `zipfile`, `math`, `re`) with zero
  `eval()` calls and zero external hard dependencies.
- Evaluates multi-sheet `.xlsx` workbooks in topological dependency order with
  cycle detection, expanding shared formulas (`t="shared"`), workbook/sheet
  `definedNames`, cross-sheet and 3D references, cell ranges, arithmetic/logical
  operators, and 60+ core engineering Excel functions.
- Preserves every `<f>` tag, style (`s`), merged cell, chart, drawing, and XML
  namespace intact while injecting exact finite `<v>` values alongside `<f>`.
- Operates seamlessly on raw bytes, standalone `.xlsx` files, `.xlsx` members
  nested inside `.zip` deliverables (e.g. `output/submission.zip`), and remote
  task containers over Serve-side `Session.read_file` / `Session.write_file`.
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import io
import math
from pathlib import Path
import posixpath
import re
from typing import Any, Callable
import xml.etree.ElementTree as ET
import zipfile

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ET.register_namespace("", MAIN_NS)
ET.register_namespace("r", REL_NS)

EXCEL_ERRORS = frozenset(
    {"#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A"}
)

_CELL_COORD_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)(\d+)$")
_SHIFT_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_!.$])(\$?)([A-Za-z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_(])"
)


class ExcelError(str):
    """Sentinel string representing an Excel error code (`#DIV/0!`, `#VALUE!`, etc.)."""


class _UnsupportedFormula(Exception):
    """Raised when a formula uses an unsupported external/add-in construct."""


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[1] if "}" in tag else tag


def _ns_prefix(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        return tag[: tag.index("}") + 1]
    return ""


def col_letters_to_index(letters: str) -> int:
    """1-based column index (`A` -> 1, `Z` -> 26, `AA` -> 27)."""
    idx = 0
    for ch in letters.upper():
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(1, idx)


def index_to_col_letters(index: int) -> str:
    """Convert 1-based column index to uppercase Excel column letters."""
    n = max(1, int(index))
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def parse_cell_coord(coord: str) -> tuple[int, int, bool, bool] | None:
    """Return `(col_idx, row_idx, abs_col, abs_row)` or `None`."""
    m = _CELL_COORD_RE.match(coord.strip())
    if not m:
        return None
    c_abs, c_str, r_abs, r_str = m.groups()
    return (
        col_letters_to_index(c_str),
        int(r_str),
        bool(c_abs),
        bool(r_abs),
    )


def shift_formula_references(formula: str, dcol: int, drow: int) -> str:
    """Shift relative A1 cell references in a shared formula by `(dcol, drow)`."""
    if dcol == 0 and drow == 0:
        return formula

    # Protect double-quoted string literals and single-quoted sheet names from shifting
    out: list[str] = []
    i = 0
    n = len(formula)
    while i < n:
        ch = formula[i]
        if ch == '"':
            end = i + 1
            while end < n:
                if formula[end] == '"':
                    if end + 1 < n and formula[end + 1] == '"':
                        end += 2
                        continue
                    end += 1
                    break
                end += 1
            out.append(formula[i:end])
            i = end
            continue
        if ch == "'":
            end = i + 1
            while end < n:
                if formula[end] == "'":
                    if end + 1 < n and formula[end + 1] == "'":
                        end += 2
                        continue
                    end += 1
                    break
                end += 1
            # Also consume trailing `!` if present so `'Sheet 1'!A2` keeps sheet intact
            out.append(formula[i:end])
            i = end
            continue

        next_q = min(
            (pos for pos in (formula.find('"', i), formula.find("'", i)) if pos != -1),
            default=n,
        )
        segment = formula[i:next_q]

        def _repl(m: re.Match[str]) -> str:
            c_abs, c_str, r_abs, r_str = m.groups()
            c_idx = col_letters_to_index(c_str)
            r_idx = int(r_str)
            new_c = c_idx if c_abs else max(1, c_idx + dcol)
            new_r = r_idx if r_abs else max(1, r_idx + drow)
            return f"{c_abs}{index_to_col_letters(new_c)}{r_abs}{new_r}"

        out.append(_SHIFT_REF_RE.sub(_repl, segment))
        i = next_q
    return "".join(out)


@dataclass(frozen=True)
class _RangeValue:
    """2D rectangular grid of evaluated cell values (`rows[r][c]`)."""

    rows: list[list[Any]]
    sheet: str = ""
    c1: int = 1
    r1: int = 1
    c2: int = 1
    r2: int = 1

    def flatten(self) -> list[Any]:
        return [v for row in self.rows for v in row]


@dataclass(frozen=True)
class _CellRef:
    sheet: str
    col: int
    row: int


@dataclass(frozen=True)
class _AreaRef:
    sheet_start: str
    sheet_end: str
    c1: int
    r1: int
    c2: int
    r2: int


# ---------------------------------------------------------------------------
# Formula Tokenizer & Recursive-Descent Parser
# ---------------------------------------------------------------------------

_TOKEN_SPEC = re.compile(
    r"""
    \s+                                                        | # whitespace (ignored)
    (?P<STR>"(?:""|[^"])*")                                    | # string literal
    (?P<ERR>\#(?:NULL!|DIV/0!|VALUE!|REF!|NAME\?|NUM!|N/A))    | # error literal
    (?P<QREF>'(?:''|[^'])+'![\$A-Za-z0-9:$]+)                  | # quoted sheet ref
    (?P<SREF>[A-Za-z0-9_.\s]+?:[A-Za-z0-9_.]+![\$A-Za-z0-9:$]+)| # 3D unquoted sheet ref
    (?P<UREF>[A-Za-z_][A-Za-z0-9_.]*![\$A-Za-z0-9:$]+)         | # unquoted sheet ref
    (?P<NUM>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)           | # number
    (?P<OP><=|>=|<>|[+\-*/^&=<>:%])                            | # operators
    (?P<PUNC>[(),;{}])                                         | # punctuation
    (?P<AT>@)                                                  | # implicit intersection
    (?P<IDENT>[\$A-Za-z_][\$A-Za-z0-9_.]*)                       # identifier / cell / func
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class _Token:
    kind: str
    value: str


def _tokenize_formula(expr: str) -> list[_Token]:
    s = expr.strip()
    if s.startswith("="):
        s = s[1:].lstrip()
    tokens: list[_Token] = []
    pos = 0
    n = len(s)
    while pos < n:
        if s[pos].isspace():
            pos += 1
            continue
        # Handle quoted 3D sheet `'Sheet 1:Sheet 3'!A1:B2` or `'Sheet 1'!A1:B2`
        if s[pos] == "'":
            end = pos + 1
            while end < n:
                if s[end] == "'":
                    if end + 1 < n and s[end + 1] == "'":
                        end += 2
                        continue
                    end += 1
                    break
                end += 1
            if end < n and s[end] == "!":
                ref_end = end + 1
                while ref_end < n and (
                    s[ref_end].isalnum() or s[ref_end] in ("$", ":")
                ):
                    ref_end += 1
                tokens.append(_Token("QREF", s[pos:ref_end]))
                pos = ref_end
                continue
        m = _TOKEN_SPEC.match(s, pos)
        if not m:
            raise _UnsupportedFormula(f"Unexpected character in formula at {pos}: {s[pos:pos+16]!r}")
        kind = m.lastgroup
        val = m.group()
        pos = m.end()
        if kind is None:
            continue
        if kind == "AT":
            continue
        tokens.append(_Token(kind, val))
    return tokens


def _to_number_strict(val: Any) -> float | ExcelError:
    if isinstance(val, ExcelError):
        return val
    if isinstance(val, _RangeValue):
        flat = val.flatten()
        if len(flat) == 1:
            return _to_number_strict(flat[0])
        return ExcelError("#VALUE!")
    if val is None or val == "":
        return 0.0
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    if isinstance(val, (int, float)):
        fv = float(val)
        return fv if math.isfinite(fv) else ExcelError("#NUM!")
    if isinstance(val, str):
        st = val.strip()
        if st in EXCEL_ERRORS:
            return ExcelError(st)
        if not st:
            return 0.0
        clean = st.replace(",", "")
        pct = False
        if clean.endswith("%"):
            pct = True
            clean = clean[:-1].strip()
        try:
            fv = float(clean)
            if not math.isfinite(fv):
                return ExcelError("#NUM!")
            return fv / 100.0 if pct else fv
        except ValueError:
            return ExcelError("#VALUE!")
    return ExcelError("#VALUE!")


def _to_bool_strict(val: Any) -> bool | ExcelError:
    if isinstance(val, ExcelError):
        return val
    if isinstance(val, _RangeValue):
        flat = val.flatten()
        if len(flat) == 1:
            return _to_bool_strict(flat[0])
        return ExcelError("#VALUE!")
    if isinstance(val, bool):
        return val
    if val is None:
        return False
    if isinstance(val, (int, float)):
        return float(val) != 0.0
    if isinstance(val, str):
        up = val.strip().upper()
        if up == "TRUE":
            return True
        if up == "FALSE":
            return False
        if up in EXCEL_ERRORS:
            return ExcelError(up)
    return ExcelError("#VALUE!")


def _to_string(val: Any) -> str | ExcelError:
    if isinstance(val, ExcelError):
        return val
    if isinstance(val, _RangeValue):
        flat = val.flatten()
        val = flat[0] if flat else ""
    if isinstance(val, ExcelError):
        return val
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer() and abs(val) < 1e15:
            return str(int(val))
        return format(val, ".15g")
    return str(val)


def _excel_compare(left: Any, right: Any, op: str) -> bool | ExcelError:
    if isinstance(left, _RangeValue):
        flat = left.flatten()
        left = flat[0] if flat else None
    if isinstance(right, _RangeValue):
        flat = right.flatten()
        right = flat[0] if flat else None
    if isinstance(left, ExcelError):
        return left
    if isinstance(right, ExcelError):
        return right

    # Normalize None (blank cell) in comparisons per Excel semantics
    if left is None and isinstance(right, (int, float)) and not isinstance(right, bool):
        left = 0.0
    elif right is None and isinstance(left, (int, float)) and not isinstance(left, bool):
        right = 0.0
    elif left is None and isinstance(right, str):
        left = ""
    elif right is None and isinstance(left, str):
        right = ""
    elif left is None and isinstance(right, bool):
        left = False
    elif right is None and isinstance(left, bool):
        right = False
    elif left is None and right is None:
        left, right = 0.0, 0.0

    def _type_rank(v: Any) -> int:
        if isinstance(v, bool):
            return 3
        if isinstance(v, str):
            return 2
        return 1

    r_l, r_r = _type_rank(left), _type_rank(right)
    if r_l != r_r:
        cmp_val = -1 if r_l < r_r else 1
    elif r_l == 1:
        fl, fr = float(left), float(right)
        if abs(fl - fr) <= 1e-12 * max(1.0, abs(fl), abs(fr)):
            cmp_val = 0
        else:
            cmp_val = -1 if fl < fr else 1
    elif r_l == 2:
        sl, sr = str(left).casefold(), str(right).casefold()
        cmp_val = 0 if sl == sr else (-1 if sl < sr else 1)
    else:
        bl, br = bool(left), bool(right)
        cmp_val = 0 if bl == br else (-1 if not bl and br else 1)

    if op == "=":
        return cmp_val == 0
    if op == "<>":
        return cmp_val != 0
    if op == "<":
        return cmp_val < 0
    if op == "<=":
        return cmp_val <= 0
    if op == ">":
        return cmp_val > 0
    if op == ">=":
        return cmp_val >= 0
    return ExcelError("#VALUE!")


def _matches_excel_criteria(cell_val: Any, criteria: Any) -> bool:
    """Evaluate Excel `COUNTIF` / `SUMIF` / `SUMIFS` criteria matching."""
    if isinstance(criteria, ExcelError):
        return str(cell_val) == str(criteria)
    if isinstance(criteria, (int, float)) and not isinstance(criteria, bool):
        if isinstance(cell_val, (int, float)) and not isinstance(cell_val, bool):
            return abs(float(cell_val) - float(criteria)) <= 1e-12 * max(
                1.0, abs(float(criteria))
            )
        if isinstance(cell_val, str):
            try:
                return abs(float(cell_val.strip()) - float(criteria)) <= 1e-12 * max(
                    1.0, abs(float(criteria))
                )
            except ValueError:
                return False
        return False
    if isinstance(criteria, bool):
        return isinstance(cell_val, bool) and cell_val == criteria

    crit_str = "" if criteria is None else str(criteria)
    m = re.match(r"^(<=|>=|<>|=|<|>)(.*)$", crit_str)
    if m:
        op, rhs_raw = m.groups()
        rhs_strip = rhs_raw.strip()
        if rhs_strip == "":
            if op == "=":
                return cell_val is None or cell_val == ""
            if op == "<>":
                return cell_val is not None and cell_val != ""
        try:
            rhs_val: Any = float(rhs_strip)
        except ValueError:
            if rhs_strip.upper() in ("TRUE", "FALSE"):
                rhs_val = rhs_strip.upper() == "TRUE"
            else:
                rhs_val = rhs_raw
        res = _excel_compare(cell_val, rhs_val, op)
        return bool(res) if not isinstance(res, ExcelError) else False

    # Direct string / numeric / wildcard match
    try:
        num_c = float(crit_str.strip())
        if isinstance(cell_val, (int, float)) and not isinstance(cell_val, bool):
            return abs(float(cell_val) - num_c) <= 1e-12 * max(1.0, abs(num_c))
    except ValueError:
        pass

    target_s = "" if cell_val is None else str(cell_val)
    if "*" in crit_str or "?" in crit_str:
        return fnmatch.fnmatchcase(target_s.casefold(), crit_str.casefold())
    return target_s.casefold() == crit_str.casefold()


def _iter_numeric_args(args: list[Any], *, count_booleans_direct: bool = True) -> list[float] | ExcelError:
    nums: list[float] = []
    for arg in args:
        if isinstance(arg, ExcelError):
            return arg
        if isinstance(arg, _RangeValue):
            for cell in arg.flatten():
                if isinstance(cell, ExcelError):
                    return cell
                if isinstance(cell, (int, float)) and not isinstance(cell, bool):
                    if not math.isfinite(float(cell)):
                        return ExcelError("#NUM!")
                    nums.append(float(cell))
        else:
            if arg is None:
                continue
            if isinstance(arg, bool) and not count_booleans_direct:
                continue
            nv = _to_number_strict(arg)
            if isinstance(nv, ExcelError):
                return nv
            nums.append(nv)
    return nums


def _round_half_away_from_zero(val: float, digits: int) -> float:
    scale = 10.0 ** digits
    scaled = val * scale
    if scaled >= 0.0:
        rounded = math.floor(scaled + 0.5 + 1e-15)
    else:
        rounded = math.ceil(scaled - 0.5 - 1e-15)
    return rounded / scale


class _WorkbookEvalContext:
    """Holds parsed OOXML sheets, sharedStrings, definedNames, and lazy cell evaluation."""

    def __init__(
        self,
        sheet_order: list[str],
        cells_by_sheet: dict[str, dict[tuple[int, int], dict[str, Any]]],
        max_bounds_by_sheet: dict[str, tuple[int, int]],
        defined_names: dict[tuple[str | None, str], str],
    ) -> None:
        self.sheet_order = sheet_order
        self.sheet_lookup = {s.casefold(): s for s in sheet_order}
        self.cells_by_sheet = cells_by_sheet
        self.max_bounds_by_sheet = max_bounds_by_sheet
        self.defined_names = defined_names
        self._memo: dict[tuple[str, int, int], Any] = {}
        self._evaluating: set[tuple[str, int, int]] = set()
        self.circular_cells: list[str] = []
        self.unresolved_cells: list[str] = []

    def resolve_sheet_name(self, raw_sheet: str) -> str | None:
        clean = raw_sheet.strip()
        if clean.startswith("'") and clean.endswith("'"):
            clean = clean[1:-1].replace("''", "'")
        return self.sheet_lookup.get(clean.casefold())

    def get_cell_value(self, sheet: str, col: int, row: int) -> Any:
        real_sh = self.resolve_sheet_name(sheet)
        if real_sh is None:
            return ExcelError("#REF!")
        key = (real_sh, col, row)
        if key in self._memo:
            return self._memo[key]
        cell_info = self.cells_by_sheet.get(real_sh, {}).get((col, row))
        if cell_info is None:
            return None
        formula = cell_info.get("formula")
        if formula is None:
            val = cell_info.get("static_value")
            self._memo[key] = val
            return val
        if key in self._evaluating:
            ref_label = f"{real_sh}!{index_to_col_letters(col)}{row}"
            if ref_label not in self.circular_cells:
                self.circular_cells.append(ref_label)
            existing = cell_info.get("static_value")
            return existing if existing is not None else 0.0

        self._evaluating.add(key)
        try:
            computed = self.eval_formula_string(formula, current_sheet=real_sh, current_col=col, current_row=row)
        except _UnsupportedFormula:
            ref_label = f"{real_sh}!{index_to_col_letters(col)}{row}"
            if ref_label not in self.unresolved_cells:
                self.unresolved_cells.append(ref_label)
            computed = cell_info.get("static_value")
        finally:
            self._evaluating.discard(key)

        self._memo[key] = computed
        return computed

    def resolve_area(self, area: _AreaRef) -> _RangeValue | ExcelError:
        s1 = self.resolve_sheet_name(area.sheet_start)
        s2 = self.resolve_sheet_name(area.sheet_end)
        if s1 is None or s2 is None:
            return ExcelError("#REF!")
        idx1 = self.sheet_order.index(s1)
        idx2 = self.sheet_order.index(s2)
        if idx1 > idx2:
            idx1, idx2 = idx2, idx1
        c1, c2 = min(area.c1, area.c2), max(area.c1, area.c2)
        r1, r2 = min(area.r1, area.r2), max(area.r1, area.r2)

        if idx1 == idx2:
            rows_2d = [
                [self.get_cell_value(s1, c, r) for c in range(c1, c2 + 1)]
                for r in range(r1, r2 + 1)
            ]
            return _RangeValue(rows=rows_2d, sheet=s1, c1=c1, r1=r1, c2=c2, r2=r2)

        # 3D range across sheets `Sheet1:Sheet3!B2:C5` flattened across sheets
        stacked: list[list[Any]] = []
        for sh in self.sheet_order[idx1 : idx2 + 1]:
            for r in range(r1, r2 + 1):
                stacked.append([self.get_cell_value(sh, c, r) for c in range(c1, c2 + 1)])
        return _RangeValue(rows=stacked, sheet=s1, c1=c1, r1=r1, c2=c2, r2=r2)

    def resolve_defined_name(self, name: str, current_sheet: str) -> Any:
        key_local = (current_sheet.casefold(), name.casefold())
        key_global = (None, name.casefold())
        expr = self.defined_names.get(key_local) or self.defined_names.get(key_global)
        if expr is None:
            raise _UnsupportedFormula(f"Unknown definedName {name!r}")
        return self.eval_formula_string(expr, current_sheet=current_sheet, current_col=1, current_row=1, preserve_range=True)

    def eval_formula_string(
        self,
        formula: str,
        *,
        current_sheet: str,
        current_col: int,
        current_row: int,
        preserve_range: bool = False,
    ) -> Any:
        tokens = _tokenize_formula(formula)
        if not tokens:
            return None
        parser = _FormulaParser(
            tokens,
            ctx=self,
            current_sheet=current_sheet,
            current_col=current_col,
            current_row=current_row,
        )
        val = parser.parse_expression()
        if parser.pos < len(parser.tokens):
            raise _UnsupportedFormula(f"Unconsumed formula tokens in {formula!r}")
        if isinstance(val, _CellRef):
            val = self.get_cell_value(val.sheet, val.col, val.row)
        elif isinstance(val, _AreaRef):
            area_val = self.resolve_area(val)
            if preserve_range:
                return area_val
            if isinstance(area_val, ExcelError):
                return area_val
            flat = area_val.flatten()
            return flat[0] if len(flat) == 1 else area_val
        if isinstance(val, _RangeValue) and not preserve_range:
            flat = val.flatten()
            if len(flat) == 1:
                return flat[0]
        return val


class _FormulaParser:
    """Recursive-descent Excel expression parser."""

    def __init__(
        self,
        tokens: list[_Token],
        *,
        ctx: _WorkbookEvalContext,
        current_sheet: str,
        current_col: int,
        current_row: int,
    ) -> None:
        self.tokens = tokens
        self.pos = 0
        self.ctx = ctx
        self.current_sheet = current_sheet
        self.current_col = current_col
        self.current_row = current_row

    def _peek(self) -> _Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _advance(self) -> _Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _deref_scalar(self, val: Any) -> Any:
        if isinstance(val, _CellRef):
            return self.ctx.get_cell_value(val.sheet, val.col, val.row)
        if isinstance(val, _AreaRef):
            rv = self.ctx.resolve_area(val)
            if isinstance(rv, ExcelError):
                return rv
            flat = rv.flatten()
            return flat[0] if len(flat) == 1 else ExcelError("#VALUE!")
        if isinstance(val, _RangeValue):
            flat = val.flatten()
            return flat[0] if len(flat) == 1 else ExcelError("#VALUE!")
        return val

    def _deref_arg(self, val: Any) -> Any:
        if isinstance(val, _CellRef):
            v = self.ctx.get_cell_value(val.sheet, val.col, val.row)
            return _RangeValue(
                rows=[[v]],
                sheet=val.sheet,
                c1=val.col,
                r1=val.row,
                c2=val.col,
                r2=val.row,
            )
        if isinstance(val, _AreaRef):
            return self.ctx.resolve_area(val)
        return val

    def parse_expression(self) -> Any:
        return self._parse_comparison()

    def _parse_comparison(self) -> Any:
        left = self._parse_concat()
        while True:
            tok = self._peek()
            if tok and tok.kind == "OP" and tok.value in ("=", "<>", "<", "<=", ">", ">="):
                op = self._advance().value
                right = self._parse_concat()
                left = _excel_compare(self._deref_scalar(left), self._deref_scalar(right), op)
            else:
                break
        return left

    def _parse_concat(self) -> Any:
        left = self._parse_additive()
        while True:
            tok = self._peek()
            if tok and tok.kind == "OP" and tok.value == "&":
                self._advance()
                right = self._parse_additive()
                sl = _to_string(self._deref_scalar(left))
                if isinstance(sl, ExcelError):
                    left = sl
                    continue
                sr = _to_string(self._deref_scalar(right))
                if isinstance(sr, ExcelError):
                    left = sr
                    continue
                left = sl + sr
            else:
                break
        return left

    def _parse_additive(self) -> Any:
        left = self._parse_multiplicative()
        while True:
            tok = self._peek()
            if tok and tok.kind == "OP" and tok.value in ("+", "-"):
                op = self._advance().value
                right = self._parse_multiplicative()
                nl = _to_number_strict(self._deref_scalar(left))
                if isinstance(nl, ExcelError):
                    left = nl
                    continue
                nr = _to_number_strict(self._deref_scalar(right))
                if isinstance(nr, ExcelError):
                    left = nr
                    continue
                res = nl + nr if op == "+" else nl - nr
                left = res if math.isfinite(res) else ExcelError("#NUM!")
            else:
                break
        return left

    def _parse_multiplicative(self) -> Any:
        left = self._parse_power()
        while True:
            tok = self._peek()
            if tok and tok.kind == "OP" and tok.value in ("*", "/"):
                op = self._advance().value
                right = self._parse_power()
                nl = _to_number_strict(self._deref_scalar(left))
                if isinstance(nl, ExcelError):
                    left = nl
                    continue
                nr = _to_number_strict(self._deref_scalar(right))
                if isinstance(nr, ExcelError):
                    left = nr
                    continue
                if op == "*":
                    res = nl * nr
                    left = res if math.isfinite(res) else ExcelError("#NUM!")
                else:
                    if abs(nr) == 0.0:
                        left = ExcelError("#DIV/0!")
                    else:
                        res = nl / nr
                        left = res if math.isfinite(res) else ExcelError("#NUM!")
            else:
                break
        return left

    def _parse_power(self) -> Any:
        # In Excel, unary minus binds tighter than exponentiation (`=-2^2` == 4)!
        left = self._parse_unary()
        while True:
            tok = self._peek()
            if tok and tok.kind == "OP" and tok.value == "^":
                self._advance()
                right = self._parse_unary()
                nl = _to_number_strict(self._deref_scalar(left))
                if isinstance(nl, ExcelError):
                    left = nl
                    continue
                nr = _to_number_strict(self._deref_scalar(right))
                if isinstance(nr, ExcelError):
                    left = nr
                    continue
                if nl == 0.0 and nr < 0.0:
                    left = ExcelError("#DIV/0!")
                elif nl < 0.0 and not nr.is_integer():
                    left = ExcelError("#NUM!")
                else:
                    try:
                        res = math.pow(nl, nr)
                        left = res if math.isfinite(res) else ExcelError("#NUM!")
                    except (ValueError, OverflowError):
                        left = ExcelError("#NUM!")
            else:
                break
        return left

    def _parse_unary(self) -> Any:
        tok = self._peek()
        if tok and tok.kind == "OP" and tok.value in ("+", "-"):
            op = self._advance().value
            operand = self._parse_unary()
            nv = _to_number_strict(self._deref_scalar(operand))
            if isinstance(nv, ExcelError):
                return nv
            return -nv if op == "-" else nv
        return self._parse_postfix()

    def _parse_postfix(self) -> Any:
        val = self._parse_range()
        while True:
            tok = self._peek()
            if tok and tok.kind == "OP" and tok.value == "%":
                self._advance()
                nv = _to_number_strict(self._deref_scalar(val))
                if isinstance(nv, ExcelError):
                    val = nv
                else:
                    val = nv / 100.0
            else:
                break
        return val

    def _parse_range(self) -> Any:
        left = self._parse_primary()
        tok = self._peek()
        if tok and tok.kind == "OP" and tok.value == ":":
            self._advance()
            right = self._parse_primary()
            if isinstance(left, _CellRef) and isinstance(right, _CellRef):
                return _AreaRef(
                    sheet_start=left.sheet,
                    sheet_end=right.sheet,
                    c1=left.col,
                    r1=left.row,
                    c2=right.col,
                    r2=right.row,
                )
            # Whole column `A:A` or `$B:$D`
            if isinstance(left, str) and isinstance(right, str):
                c1 = col_letters_to_index(left.lstrip("$"))
                c2 = col_letters_to_index(right.lstrip("$"))
                max_c, max_r = self.ctx.max_bounds_by_sheet.get(self.current_sheet, (26, 200))
                return _AreaRef(
                    sheet_start=self.current_sheet,
                    sheet_end=self.current_sheet,
                    c1=c1,
                    r1=1,
                    c2=min(max(c1, c2), max(max_c, c2)),
                    r2=max(1, max_r),
                )
            raise _UnsupportedFormula("Unsupported dynamic range endpoint")
        return left

    def _parse_sheet_qualified_ref(self, raw_token: str) -> _CellRef | _AreaRef:
        bang = raw_token.rfind("!")
        sheet_part = raw_token[:bang].strip()
        addr_part = raw_token[bang + 1 :].strip()
        if sheet_part.startswith("'") and sheet_part.endswith("'"):
            sheet_part = sheet_part[1:-1].replace("''", "'")
        if ":" in sheet_part:
            sh1, sh2 = sheet_part.split(":", 1)
        else:
            sh1 = sh2 = sheet_part

        if ":" in addr_part:
            a1, a2 = addr_part.split(":", 1)
            p1 = parse_cell_coord(a1)
            p2 = parse_cell_coord(a2)
            if p1 and p2:
                return _AreaRef(sh1, sh2, p1[0], p1[1], p2[0], p2[1])
            # Whole-column `Sheet1!B:B` or whole-row `Sheet1!2:2`
            a1_clean, a2_clean = a1.lstrip("$"), a2.lstrip("$")
            real_sh = self.ctx.resolve_sheet_name(sh1) or self.current_sheet
            max_c, max_r = self.ctx.max_bounds_by_sheet.get(real_sh, (26, 200))
            if a1_clean.isalpha() and a2_clean.isalpha():
                return _AreaRef(
                    sh1,
                    sh2,
                    col_letters_to_index(a1_clean),
                    1,
                    col_letters_to_index(a2_clean),
                    max(1, max_r),
                )
            if a1_clean.isdigit() and a2_clean.isdigit():
                return _AreaRef(
                    sh1, sh2, 1, int(a1_clean), max(1, max_c), int(a2_clean)
                )
            raise _UnsupportedFormula(f"Unsupported sheet range {raw_token!r}")

        p = parse_cell_coord(addr_part)
        if p:
            return _CellRef(sh1, p[0], p[1])
        # Defined name qualified by sheet `Sheet1!MyRate`
        return self.ctx.resolve_defined_name(addr_part, sh1)

    def _parse_primary(self) -> Any:
        tok = self._peek()
        if tok is None:
            raise _UnsupportedFormula("Unexpected end of formula")

        if tok.kind == "NUM":
            self._advance()
            fv = float(tok.value)
            return int(fv) if fv.is_integer() and "." not in tok.value and "e" not in tok.value.lower() else fv

        if tok.kind == "STR":
            self._advance()
            return tok.value[1:-1].replace('""', '"')

        if tok.kind == "ERR":
            self._advance()
            return ExcelError(tok.value)

        if tok.kind in ("QREF", "UREF", "SREF"):
            self._advance()
            return self._parse_sheet_qualified_ref(tok.value)

        if tok.kind == "PUNC" and tok.value == "(":
            self._advance()
            inner = self.parse_expression()
            close_tok = self._peek()
            if not close_tok or close_tok.value != ")":
                raise _UnsupportedFormula("Unclosed '(' in formula")
            self._advance()
            return inner

        if tok.kind == "PUNC" and tok.value == "{":
            return self._parse_array_literal()

        if tok.kind == "IDENT":
            ident = self._advance().value
            nxt = self._peek()
            if nxt and nxt.kind == "PUNC" and nxt.value == "(":
                return self._parse_function_call(ident)

            up = ident.upper()
            if up == "TRUE":
                return True
            if up == "FALSE":
                return False

            # Check whole-column range `A:A`
            if nxt and nxt.kind == "OP" and nxt.value == ":" and ident.lstrip("$").isalpha():
                return ident

            coord = parse_cell_coord(ident)
            if coord is not None:
                return _CellRef(self.current_sheet, coord[0], coord[1])

            return self.ctx.resolve_defined_name(ident, self.current_sheet)

        raise _UnsupportedFormula(f"Unsupported token {tok!r}")

    def _parse_array_literal(self) -> _RangeValue:
        self._advance()  # consume '{'
        rows: list[list[Any]] = [[]]
        while True:
            tok = self._peek()
            if tok is None:
                raise _UnsupportedFormula("Unclosed array literal")
            if tok.kind == "PUNC" and tok.value == "}":
                self._advance()
                break
            rows[-1].append(self._deref_scalar(self.parse_expression()))
            sep = self._peek()
            if sep and sep.kind == "PUNC" and sep.value == ",":
                self._advance()
            elif sep and sep.kind == "PUNC" and sep.value == ";":
                self._advance()
                rows.append([])
            elif sep and sep.kind == "PUNC" and sep.value == "}":
                self._advance()
                break
            else:
                raise _UnsupportedFormula("Invalid array literal separator")
        return _RangeValue(rows=rows, sheet=self.current_sheet)

    def _parse_raw_call_args_lazy(self) -> list[Callable[[], Any]]:
        """Parse function arguments lazily so `IF` / `IFERROR` / `CHOOSE` short-circuit cleanly."""
        self._advance()  # consume '('
        thunks: list[Callable[[], Any]] = []
        if self._peek() and self._peek().kind == "PUNC" and self._peek().value == ")":  # type: ignore[union-attr]
            self._advance()
            return thunks

        while True:
            nxt = self._peek()
            if nxt and nxt.kind == "PUNC" and nxt.value in (",", ")"):
                # Omitted argument like `IF(A1, , 0)` -> evaluates to 0 / None
                thunks.append(lambda: None)
            else:
                start_idx = self.pos
                depth = 0
                while self.pos < len(self.tokens):
                    t = self.tokens[self.pos]
                    if t.kind == "PUNC" and t.value in ("(", "{"):
                        depth += 1
                    elif t.kind == "PUNC" and t.value in (")", "}"):
                        if depth == 0:
                            break
                        depth -= 1
                    elif depth == 0 and t.kind == "PUNC" and t.value == ",":
                        break
                    self.pos += 1
                sub_tokens = self.tokens[start_idx : self.pos]

                def _make_thunk(stoks: list[_Token]) -> Callable[[], Any]:
                    def _run() -> Any:
                        sub_p = _FormulaParser(
                            stoks,
                            ctx=self.ctx,
                            current_sheet=self.current_sheet,
                            current_col=self.current_col,
                            current_row=self.current_row,
                        )
                        res = sub_p.parse_expression()
                        if sub_p.pos < len(sub_p.tokens):
                            raise _UnsupportedFormula("Trailing tokens in function argument")
                        return res

                    return _run

                thunks.append(_make_thunk(sub_tokens))

            sep = self._peek()
            if sep and sep.kind == "PUNC" and sep.value == ",":
                self._advance()
                continue
            if sep and sep.kind == "PUNC" and sep.value == ")":
                self._advance()
                break
            raise _UnsupportedFormula("Malformed function argument list")
        return thunks

    def _parse_function_call(self, raw_fn_name: str) -> Any:
        fn = raw_fn_name.upper()
        for pref in ("_XLFN._XLWS.", "_XLFN."):
            if fn.startswith(pref):
                fn = fn[len(pref) :]

        thunks = self._parse_raw_call_args_lazy()

        # --- Short-circuiting logical / error functions ---
        if fn == "IF":
            if not (2 <= len(thunks) <= 3):
                return ExcelError("#VALUE!")
            cond = _to_bool_strict(self._deref_scalar(thunks[0]()))
            if isinstance(cond, ExcelError):
                return cond
            if cond:
                res = thunks[1]()
                return 0.0 if res is None else self._deref_arg_or_scalar(res)
            if len(thunks) == 3:
                res = thunks[2]()
                return 0.0 if res is None else self._deref_arg_or_scalar(res)
            return False

        if fn == "IFS":
            if len(thunks) < 2 or len(thunks) % 2 != 0:
                return ExcelError("#VALUE!")
            for i in range(0, len(thunks), 2):
                cond = _to_bool_strict(self._deref_scalar(thunks[i]()))
                if isinstance(cond, ExcelError):
                    return cond
                if cond:
                    res = thunks[i + 1]()
                    return 0.0 if res is None else self._deref_arg_or_scalar(res)
            return ExcelError("#N/A")

        if fn == "IFERROR":
            if len(thunks) != 2:
                return ExcelError("#VALUE!")
            primary = self._deref_arg_or_scalar(thunks[0]())
            if isinstance(primary, ExcelError):
                fallback = thunks[1]()
                return "" if fallback is None else self._deref_arg_or_scalar(fallback)
            return 0.0 if primary is None else primary

        if fn == "IFNA":
            if len(thunks) != 2:
                return ExcelError("#VALUE!")
            primary = self._deref_arg_or_scalar(thunks[0]())
            if isinstance(primary, ExcelError) and str(primary) == "#N/A":
                fallback = thunks[1]()
                return "" if fallback is None else self._deref_arg_or_scalar(fallback)
            return 0.0 if primary is None else primary

        if fn == "CHOOSE":
            if len(thunks) < 2:
                return ExcelError("#VALUE!")
            idx_num = _to_number_strict(self._deref_scalar(thunks[0]()))
            if isinstance(idx_num, ExcelError):
                return idx_num
            idx_i = int(math.floor(idx_num))
            if idx_i < 1 or idx_i >= len(thunks):
                return ExcelError("#VALUE!")
            return self._deref_arg_or_scalar(thunks[idx_i]())

        if fn == "SWITCH":
            if len(thunks) < 3:
                return ExcelError("#VALUE!")
            expr_v = self._deref_scalar(thunks[0]())
            if isinstance(expr_v, ExcelError):
                return expr_v
            pairs_end = len(thunks) - (1 if (len(thunks) - 1) % 2 == 1 else 0)
            for i in range(1, pairs_end, 2):
                cand = self._deref_scalar(thunks[i]())
                eq = _excel_compare(expr_v, cand, "=")
                if eq is True:
                    return self._deref_arg_or_scalar(thunks[i + 1]())
            if pairs_end < len(thunks):
                return self._deref_arg_or_scalar(thunks[-1]())
            return ExcelError("#N/A")

        # --- Reference introspection functions (`ROW`, `COLUMN`, `ROWS`, `COLUMNS`, `OFFSET`, `INDIRECT`) ---
        if fn in ("ROW", "COLUMN"):
            if len(thunks) == 0:
                return self.current_row if fn == "ROW" else self.current_col
            raw_ref = thunks[0]()
            if isinstance(raw_ref, _CellRef):
                return raw_ref.row if fn == "ROW" else raw_ref.col
            if isinstance(raw_ref, _AreaRef):
                return min(raw_ref.r1, raw_ref.r2) if fn == "ROW" else min(raw_ref.c1, raw_ref.c2)
            if isinstance(raw_ref, _RangeValue):
                return raw_ref.r1 if fn == "ROW" else raw_ref.c1
            return ExcelError("#VALUE!")

        if fn == "INDIRECT":
            if not (1 <= len(thunks) <= 2):
                return ExcelError("#VALUE!")
            ref_txt = _to_string(self._deref_scalar(thunks[0]()))
            if isinstance(ref_txt, ExcelError):
                return ref_txt
            try:
                return self.ctx.eval_formula_string(
                    "=" + ref_txt.strip(),
                    current_sheet=self.current_sheet,
                    current_col=self.current_col,
                    current_row=self.current_row,
                    preserve_range=True,
                )
            except _UnsupportedFormula:
                return ExcelError("#REF!")

        if fn == "OFFSET":
            if not (3 <= len(thunks) <= 5):
                return ExcelError("#VALUE!")
            base_ref = thunks[0]()
            dr = _to_number_strict(self._deref_scalar(thunks[1]()))
            dc = _to_number_strict(self._deref_scalar(thunks[2]()))
            if isinstance(dr, ExcelError):
                return dr
            if isinstance(dc, ExcelError):
                return dc
            if isinstance(base_ref, _CellRef):
                sh, c0, r0, w0, h0 = base_ref.sheet, base_ref.col, base_ref.row, 1, 1
            elif isinstance(base_ref, _AreaRef):
                sh = base_ref.sheet_start
                c0 = min(base_ref.c1, base_ref.c2)
                r0 = min(base_ref.r1, base_ref.r2)
                w0 = abs(base_ref.c2 - base_ref.c1) + 1
                h0 = abs(base_ref.r2 - base_ref.r1) + 1
            else:
                return ExcelError("#VALUE!")
            h_new = h0
            w_new = w0
            if len(thunks) >= 4:
                hv = thunks[3]()
                if hv is not None:
                    hn = _to_number_strict(self._deref_scalar(hv))
                    if isinstance(hn, ExcelError):
                        return hn
                    h_new = int(hn)
            if len(thunks) == 5:
                wv = thunks[4]()
                if wv is not None:
                    wn = _to_number_strict(self._deref_scalar(wv))
                    if isinstance(wn, ExcelError):
                        return wn
                    w_new = int(wn)
            r_start = r0 + int(dr)
            c_start = c0 + int(dc)
            if r_start < 1 or c_start < 1 or h_new < 1 or w_new < 1:
                return ExcelError("#REF!")
            return self.ctx.resolve_area(
                _AreaRef(sh, sh, c_start, r_start, c_start + w_new - 1, r_start + h_new - 1)
            )

        # Evaluate all arguments (preserving ranges as `_RangeValue` for range functions)
        eval_args = [self._deref_arg_or_range(t()) for t in thunks]
        return self._dispatch_standard_function(fn, eval_args)

    def _deref_arg_or_range(self, val: Any) -> Any:
        if isinstance(val, _CellRef):
            return self.ctx.get_cell_value(val.sheet, val.col, val.row)
        if isinstance(val, _AreaRef):
            return self.ctx.resolve_area(val)
        return val

    def _deref_arg_or_scalar(self, val: Any) -> Any:
        if isinstance(val, _CellRef):
            return self.ctx.get_cell_value(val.sheet, val.col, val.row)
        if isinstance(val, _AreaRef):
            rv = self.ctx.resolve_area(val)
            if isinstance(rv, ExcelError):
                return rv
            flat = rv.flatten()
            return flat[0] if len(flat) == 1 else rv
        return val

    def _dispatch_standard_function(self, fn: str, args: list[Any]) -> Any:
        # 1. Constants & Zero-Arg
        if fn == "PI":
            return math.pi
        if fn == "TRUE":
            return True
        if fn == "FALSE":
            return False
        if fn == "NA":
            return ExcelError("#N/A")

        # 2. Aggregations
        if fn == "SUM":
            nums = _iter_numeric_args(args)
            return nums if isinstance(nums, ExcelError) else math.fsum(nums)

        if fn == "PRODUCT":
            nums = _iter_numeric_args(args)
            if isinstance(nums, ExcelError):
                return nums
            if not nums:
                return 0.0
            prod = 1.0
            for x in nums:
                prod *= x
            return prod if math.isfinite(prod) else ExcelError("#NUM!")

        if fn == "SUMSQ":
            nums = _iter_numeric_args(args)
            return nums if isinstance(nums, ExcelError) else math.fsum(x * x for x in nums)

        if fn == "AVERAGE":
            nums = _iter_numeric_args(args)
            if isinstance(nums, ExcelError):
                return nums
            return ExcelError("#DIV/0!") if not nums else math.fsum(nums) / len(nums)

        if fn == "MEDIAN":
            nums = _iter_numeric_args(args)
            if isinstance(nums, ExcelError):
                return nums
            if not nums:
                return ExcelError("#NUM!")
            s = sorted(nums)
            mid = len(s) // 2
            return s[mid] if len(s) % 2 == 1 else 0.5 * (s[mid - 1] + s[mid])

        if fn in ("MIN", "MAX"):
            nums = _iter_numeric_args(args)
            if isinstance(nums, ExcelError):
                return nums
            if not nums:
                return 0.0
            return min(nums) if fn == "MIN" else max(nums)

        if fn in ("LARGE", "SMALL"):
            if len(args) != 2:
                return ExcelError("#VALUE!")
            nums = _iter_numeric_args([args[0]])
            if isinstance(nums, ExcelError):
                return nums
            kv = _to_number_strict(args[1])
            if isinstance(kv, ExcelError):
                return kv
            k = int(kv)
            if k < 1 or k > len(nums):
                return ExcelError("#NUM!")
            s = sorted(nums, reverse=(fn == "LARGE"))
            return s[k - 1]

        if fn == "COUNT":
            cnt = 0
            for a in args:
                if isinstance(a, _RangeValue):
                    cnt += sum(
                        1
                        for v in a.flatten()
                        if isinstance(v, (int, float)) and not isinstance(v, bool)
                    )
                elif a is not None and not isinstance(a, bool):
                    if not isinstance(_to_number_strict(a), ExcelError):
                        cnt += 1
            return cnt

        if fn == "COUNTA":
            cnt = 0
            for a in args:
                if isinstance(a, _RangeValue):
                    cnt += sum(1 for v in a.flatten() if v is not None and v != "")
                elif a is not None and a != "":
                    cnt += 1
            return cnt

        if fn == "COUNTBLANK":
            if len(args) != 1:
                return ExcelError("#VALUE!")
            a0 = args[0]
            cells = a0.flatten() if isinstance(a0, _RangeValue) else [a0]
            return sum(1 for v in cells if v is None or v == "")

        if fn in ("STDEV", "STDEV.S", "STDEVP", "STDEV.P", "VAR", "VAR.S", "VARP", "VAR.P"):
            nums = _iter_numeric_args(args)
            if isinstance(nums, ExcelError):
                return nums
            is_pop = fn in ("STDEVP", "STDEV.P", "VARP", "VAR.P")
            min_n = 1 if is_pop else 2
            if len(nums) < min_n:
                return ExcelError("#DIV/0!")
            mean = math.fsum(nums) / len(nums)
            var = math.fsum((x - mean) ** 2 for x in nums) / (len(nums) if is_pop else (len(nums) - 1))
            return math.sqrt(var) if fn.startswith("STDEV") else var

        if fn == "SUMPRODUCT":
            if not args:
                return ExcelError("#VALUE!")
            arrays: list[list[Any]] = []
            for a in args:
                if isinstance(a, ExcelError):
                    return a
                if isinstance(a, _RangeValue):
                    arrays.append(a.flatten())
                else:
                    arrays.append([a])
            length = len(arrays[0])
            if any(len(arr) != length for arr in arrays):
                return ExcelError("#VALUE!")
            terms: list[float] = []
            for idx in range(length):
                prod = 1.0
                for arr in arrays:
                    v = arr[idx]
                    if isinstance(v, ExcelError):
                        return v
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        prod *= float(v)
                    else:
                        prod = 0.0
                terms.append(prod)
            return math.fsum(terms)

        # 3. Conditional Aggregations (`COUNTIF`, `COUNTIFS`, `SUMIF`, `SUMIFS`, `AVERAGEIF`, `AVERAGEIFS`, `MINIFS`, `MAXIFS`)
        if fn == "COUNTIF":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            cells = args[0].flatten() if isinstance(args[0], _RangeValue) else [args[0]]
            return sum(1 for v in cells if _matches_excel_criteria(v, args[1]))

        if fn == "COUNTIFS":
            if len(args) < 2 or len(args) % 2 != 0:
                return ExcelError("#VALUE!")
            ranges = [
                a.flatten() if isinstance(a, _RangeValue) else [a]
                for a in args[0::2]
            ]
            crits = args[1::2]
            n_cells = len(ranges[0])
            if any(len(r) != n_cells for r in ranges):
                return ExcelError("#VALUE!")
            return sum(
                1
                for idx in range(n_cells)
                if all(_matches_excel_criteria(ranges[p][idx], crits[p]) for p in range(len(crits)))
            )

        if fn in ("SUMIF", "AVERAGEIF"):
            if not (2 <= len(args) <= 3):
                return ExcelError("#VALUE!")
            crit_cells = args[0].flatten() if isinstance(args[0], _RangeValue) else [args[0]]
            sum_cells = (
                (args[2].flatten() if isinstance(args[2], _RangeValue) else [args[2]])
                if len(args) == 3
                else crit_cells
            )
            matched_nums: list[float] = []
            for idx, cv in enumerate(crit_cells):
                if _matches_excel_criteria(cv, args[1]) and idx < len(sum_cells):
                    sv = sum_cells[idx]
                    if isinstance(sv, ExcelError):
                        return sv
                    if isinstance(sv, (int, float)) and not isinstance(sv, bool):
                        matched_nums.append(float(sv))
            if fn == "SUMIF":
                return math.fsum(matched_nums)
            return ExcelError("#DIV/0!") if not matched_nums else math.fsum(matched_nums) / len(matched_nums)

        if fn in ("SUMIFS", "AVERAGEIFS", "MINIFS", "MAXIFS"):
            if len(args) < 3 or (len(args) - 1) % 2 != 0:
                return ExcelError("#VALUE!")
            target_cells = args[0].flatten() if isinstance(args[0], _RangeValue) else [args[0]]
            ranges = [
                a.flatten() if isinstance(a, _RangeValue) else [a]
                for a in args[1::2]
            ]
            crits = args[2::2]
            n_cells = len(target_cells)
            if any(len(r) != n_cells for r in ranges):
                return ExcelError("#VALUE!")
            matched_nums = []
            for idx in range(n_cells):
                if all(_matches_excel_criteria(ranges[p][idx], crits[p]) for p in range(len(crits))):
                    sv = target_cells[idx]
                    if isinstance(sv, ExcelError):
                        return sv
                    if isinstance(sv, (int, float)) and not isinstance(sv, bool):
                        matched_nums.append(float(sv))
            if fn == "SUMIFS":
                return math.fsum(matched_nums)
            if fn == "AVERAGEIFS":
                return ExcelError("#DIV/0!") if not matched_nums else math.fsum(matched_nums) / len(matched_nums)
            if not matched_nums:
                return 0.0
            return min(matched_nums) if fn == "MINIFS" else max(matched_nums)

        # 4. Logical & Information Functions
        if fn in ("AND", "OR", "XOR"):
            bools: list[bool] = []
            for a in args:
                if isinstance(a, ExcelError):
                    return a
                if isinstance(a, _RangeValue):
                    for v in a.flatten():
                        if isinstance(v, ExcelError):
                            return v
                        if isinstance(v, bool):
                            bools.append(v)
                        elif isinstance(v, (int, float)):
                            bools.append(float(v) != 0.0)
                elif a is not None:
                    bv = _to_bool_strict(a)
                    if isinstance(bv, ExcelError):
                        return bv
                    bools.append(bv)
            if not bools:
                return ExcelError("#VALUE!")
            if fn == "AND":
                return all(bools)
            if fn == "OR":
                return any(bools)
            return sum(1 for b in bools if b) % 2 == 1

        if fn == "NOT":
            if len(args) != 1:
                return ExcelError("#VALUE!")
            bv = _to_bool_strict(self._deref_scalar(args[0]))
            return bv if isinstance(bv, ExcelError) else (not bv)

        if fn in ("ISBLANK", "ISNUMBER", "ISTEXT", "ISERROR", "ISNA", "ISLOGICAL"):
            if len(args) != 1:
                return ExcelError("#VALUE!")
            v = args[0].flatten()[0] if isinstance(args[0], _RangeValue) and args[0].flatten() else args[0]
            if fn == "ISBLANK":
                return v is None
            if fn == "ISERROR":
                return isinstance(v, ExcelError)
            if fn == "ISNA":
                return isinstance(v, ExcelError) and str(v) == "#N/A"
            if fn == "ISNUMBER":
                return isinstance(v, (int, float)) and not isinstance(v, bool)
            if fn == "ISTEXT":
                return isinstance(v, str) and not isinstance(v, ExcelError)
            return isinstance(v, bool)

        # 5. Scalar Math & Trig Functions
        if fn in (
            "ABS",
            "SIGN",
            "SQRT",
            "EXP",
            "LN",
            "LOG10",
            "SIN",
            "COS",
            "TAN",
            "ASIN",
            "ACOS",
            "ATAN",
            "RADIANS",
            "DEGREES",
            "INT",
            "EVEN",
            "ODD",
            "FACT",
        ):
            if len(args) != 1:
                return ExcelError("#VALUE!")
            x = _to_number_strict(args[0])
            if isinstance(x, ExcelError):
                return x
            try:
                if fn == "ABS":
                    return abs(x)
                if fn == "SIGN":
                    return 0.0 if x == 0.0 else (1.0 if x > 0.0 else -1.0)
                if fn == "SQRT":
                    return ExcelError("#NUM!") if x < 0.0 else math.sqrt(x)
                if fn == "EXP":
                    r = math.exp(x)
                    return r if math.isfinite(r) else ExcelError("#NUM!")
                if fn == "LN":
                    return ExcelError("#NUM!") if x <= 0.0 else math.log(x)
                if fn == "LOG10":
                    return ExcelError("#NUM!") if x <= 0.0 else math.log10(x)
                if fn == "SIN":
                    return math.sin(x)
                if fn == "COS":
                    return math.cos(x)
                if fn == "TAN":
                    return math.tan(x)
                if fn == "ASIN":
                    return ExcelError("#NUM!") if abs(x) > 1.0 else math.asin(x)
                if fn == "ACOS":
                    return ExcelError("#NUM!") if abs(x) > 1.0 else math.acos(x)
                if fn == "ATAN":
                    return math.atan(x)
                if fn == "RADIANS":
                    return math.radians(x)
                if fn == "DEGREES":
                    return math.degrees(x)
                if fn == "INT":
                    return float(math.floor(x))
                if fn == "EVEN":
                    sign = -1 if x < 0 else 1
                    c = int(math.ceil(abs(x)))
                    if c % 2 != 0:
                        c += 1
                    return float(sign * c)
                if fn == "ODD":
                    if x == 0.0:
                        return 1.0
                    sign = -1 if x < 0 else 1
                    c = int(math.ceil(abs(x)))
                    if c % 2 == 0:
                        c += 1
                    return float(sign * c)
                if fn == "FACT":
                    if x < 0.0:
                        return ExcelError("#NUM!")
                    return float(math.factorial(int(math.floor(x))))
            except (ValueError, OverflowError):
                return ExcelError("#NUM!")

        if fn == "LOG":
            if not (1 <= len(args) <= 2):
                return ExcelError("#VALUE!")
            x = _to_number_strict(args[0])
            base = _to_number_strict(args[1]) if len(args) == 2 and args[1] is not None else 10.0
            if isinstance(x, ExcelError):
                return x
            if isinstance(base, ExcelError):
                return base
            if x <= 0.0 or base <= 0.0 or base == 1.0:
                return ExcelError("#NUM!")
            return math.log(x, base)

        if fn == "POWER":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            x = _to_number_strict(args[0])
            y = _to_number_strict(args[1])
            if isinstance(x, ExcelError):
                return x
            if isinstance(y, ExcelError):
                return y
            try:
                r = math.pow(x, y)
                return r if math.isfinite(r) else ExcelError("#NUM!")
            except (ValueError, OverflowError):
                return ExcelError("#NUM!")

        if fn == "ATAN2":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            # Note: Excel ATAN2(x_num, y_num) takes X first, then Y!
            x = _to_number_strict(args[0])
            y = _to_number_strict(args[1])
            if isinstance(x, ExcelError):
                return x
            if isinstance(y, ExcelError):
                return y
            if x == 0.0 and y == 0.0:
                return ExcelError("#DIV/0!")
            return math.atan2(y, x)

        if fn == "MOD":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            n_val = _to_number_strict(args[0])
            d_val = _to_number_strict(args[1])
            if isinstance(n_val, ExcelError):
                return n_val
            if isinstance(d_val, ExcelError):
                return d_val
            if d_val == 0.0:
                return ExcelError("#DIV/0!")
            return n_val - d_val * math.floor(n_val / d_val)

        if fn in ("ROUND", "ROUNDUP", "ROUNDDOWN", "TRUNC"):
            if not (1 <= len(args) <= 2):
                return ExcelError("#VALUE!")
            x = _to_number_strict(args[0])
            digits_f = _to_number_strict(args[1]) if len(args) == 2 and args[1] is not None else 0.0
            if isinstance(x, ExcelError):
                return x
            if isinstance(digits_f, ExcelError):
                return digits_f
            digits = int(math.trunc(digits_f))
            if fn == "ROUND":
                return _round_half_away_from_zero(x, digits)
            scale = 10.0 ** digits
            scaled = x * scale
            if fn == "ROUNDUP":
                r = math.ceil(scaled - 1e-14) if x >= 0 else math.floor(scaled + 1e-14)
            else:
                r = math.floor(scaled + 1e-14) if x >= 0 else math.ceil(scaled - 1e-14)
            return r / scale

        if fn == "MROUND":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            x = _to_number_strict(args[0])
            mult = _to_number_strict(args[1])
            if isinstance(x, ExcelError):
                return x
            if isinstance(mult, ExcelError):
                return mult
            if mult == 0.0:
                return 0.0
            if (x > 0 and mult < 0) or (x < 0 and mult > 0):
                return ExcelError("#NUM!")
            return _round_half_away_from_zero(x / mult, 0) * mult

        if fn in ("CEILING", "CEILING.MATH", "CEILING.PRECISE", "FLOOR", "FLOOR.MATH", "FLOOR.PRECISE"):
            if not (1 <= len(args) <= 3):
                return ExcelError("#VALUE!")
            x = _to_number_strict(args[0])
            sig = _to_number_strict(args[1]) if len(args) >= 2 and args[1] is not None else 1.0
            if isinstance(x, ExcelError):
                return x
            if isinstance(sig, ExcelError):
                return sig
            if sig == 0.0:
                return 0.0
            if fn == "CEILING" and x > 0 and sig < 0:
                return ExcelError("#NUM!")
            if fn == "FLOOR" and x > 0 and sig < 0:
                return ExcelError("#NUM!")
            step = abs(sig)
            if fn.startswith("CEILING"):
                return math.ceil((x - 1e-14 * step) / step) * step
            return math.floor((x + 1e-14 * step) / step) * step

        if fn in ("GCD", "LCM"):
            nums = _iter_numeric_args(args)
            if isinstance(nums, ExcelError):
                return nums
            if not nums or any(x < 0 for x in nums):
                return ExcelError("#NUM!")
            ints = [int(math.trunc(x)) for x in nums]
            acc = ints[0]
            for v in ints[1:]:
                acc = math.gcd(acc, v) if fn == "GCD" else (0 if acc == 0 or v == 0 else abs(acc * v) // math.gcd(acc, v))
            return float(acc)

        # 6. Lookup & Matrix Functions (`VLOOKUP`, `HLOOKUP`, `XLOOKUP`, `INDEX`, `MATCH`, `LOOKUP`, `ROWS`, `COLUMNS`)
        if fn in ("ROWS", "COLUMNS"):
            if len(args) != 1:
                return ExcelError("#VALUE!")
            a0 = args[0]
            if isinstance(a0, _RangeValue):
                return len(a0.rows) if fn == "ROWS" else (len(a0.rows[0]) if a0.rows else 0)
            return 1

        if fn == "VLOOKUP":
            if not (3 <= len(args) <= 4):
                return ExcelError("#VALUE!")
            key = args[0]
            if isinstance(key, ExcelError):
                return key
            tbl = args[1]
            if isinstance(tbl, ExcelError):
                return tbl
            if not isinstance(tbl, _RangeValue) or not tbl.rows:
                return ExcelError("#N/A")
            col_n = _to_number_strict(args[2])
            if isinstance(col_n, ExcelError):
                return col_n
            col_i = int(col_n)
            if col_i < 1:
                return ExcelError("#VALUE!")
            if col_i > len(tbl.rows[0]):
                return ExcelError("#REF!")
            approx = True
            if len(args) == 4 and args[3] is not None:
                bv = _to_bool_strict(args[3])
                if isinstance(bv, ExcelError):
                    return bv
                approx = bv

            if not approx:
                for row in tbl.rows:
                    if _matches_excel_criteria(row[0], key):
                        ret = row[col_i - 1]
                        return 0.0 if ret is None else ret
                return ExcelError("#N/A")

            best_idx: int | None = None
            for r_idx, row in enumerate(tbl.rows):
                le = _excel_compare(row[0], key, "<=")
                if le is True:
                    best_idx = r_idx
                elif _excel_compare(row[0], key, ">") is True:
                    break
            if best_idx is None:
                return ExcelError("#N/A")
            ret = tbl.rows[best_idx][col_i - 1]
            return 0.0 if ret is None else ret

        if fn == "HLOOKUP":
            if not (3 <= len(args) <= 4):
                return ExcelError("#VALUE!")
            key = args[0]
            tbl = args[1]
            if isinstance(key, ExcelError):
                return key
            if isinstance(tbl, ExcelError):
                return tbl
            if not isinstance(tbl, _RangeValue) or not tbl.rows:
                return ExcelError("#N/A")
            row_n = _to_number_strict(args[2])
            if isinstance(row_n, ExcelError):
                return row_n
            row_i = int(row_n)
            if row_i < 1:
                return ExcelError("#VALUE!")
            if row_i > len(tbl.rows):
                return ExcelError("#REF!")
            approx = True
            if len(args) == 4 and args[3] is not None:
                bv = _to_bool_strict(args[3])
                if isinstance(bv, ExcelError):
                    return bv
                approx = bv
            hdr = tbl.rows[0]
            if not approx:
                for c_idx, cell_v in enumerate(hdr):
                    if _matches_excel_criteria(cell_v, key):
                        ret = tbl.rows[row_i - 1][c_idx]
                        return 0.0 if ret is None else ret
                return ExcelError("#N/A")
            best_c: int | None = None
            for c_idx, cell_v in enumerate(hdr):
                if _excel_compare(cell_v, key, "<=") is True:
                    best_c = c_idx
                elif _excel_compare(cell_v, key, ">") is True:
                    break
            if best_c is None:
                return ExcelError("#N/A")
            ret = tbl.rows[row_i - 1][best_c]
            return 0.0 if ret is None else ret

        if fn == "XLOOKUP":
            if not (3 <= len(args) <= 6):
                return ExcelError("#VALUE!")
            key = args[0]
            lk_arr = args[1].flatten() if isinstance(args[1], _RangeValue) else [args[1]]
            ret_arr = args[2].flatten() if isinstance(args[2], _RangeValue) else [args[2]]
            not_found = args[3] if len(args) >= 4 and args[3] is not None else ExcelError("#N/A")
            match_mode = int(_to_number_strict(args[4])) if len(args) >= 5 and args[4] is not None else 0  # type: ignore[arg-type]
            for idx, v in enumerate(lk_arr):
                if match_mode in (0, 2) and _matches_excel_criteria(v, key):
                    if idx < len(ret_arr):
                        r = ret_arr[idx]
                        return 0.0 if r is None else r
                elif _excel_compare(v, key, "=") is True and idx < len(ret_arr):
                    r = ret_arr[idx]
                    return 0.0 if r is None else r
            return not_found

        if fn == "MATCH":
            if not (2 <= len(args) <= 3):
                return ExcelError("#VALUE!")
            key = args[0]
            if isinstance(key, ExcelError):
                return key
            arr = args[1].flatten() if isinstance(args[1], _RangeValue) else [args[1]]
            mtype = 1
            if len(args) == 3 and args[2] is not None:
                mn = _to_number_strict(args[2])
                if isinstance(mn, ExcelError):
                    return mn
                mtype = int(mn)
            if mtype == 0:
                for idx, v in enumerate(arr, start=1):
                    if _matches_excel_criteria(v, key):
                        return idx
                return ExcelError("#N/A")
            if mtype > 0:
                best: int | None = None
                for idx, v in enumerate(arr, start=1):
                    if _excel_compare(v, key, "<=") is True:
                        best = idx
                    elif _excel_compare(v, key, ">") is True:
                        break
                return best if best is not None else ExcelError("#N/A")
            best_ge: int | None = None
            for idx, v in enumerate(arr, start=1):
                if _excel_compare(v, key, ">=") is True:
                    best_ge = idx
                elif _excel_compare(v, key, "<") is True:
                    break
            return best_ge if best_ge is not None else ExcelError("#N/A")

        if fn == "INDEX":
            if not (2 <= len(args) <= 3):
                return ExcelError("#VALUE!")
            tbl = args[0]
            if isinstance(tbl, ExcelError):
                return tbl
            rn = _to_number_strict(args[1])
            if isinstance(rn, ExcelError):
                return rn
            r_idx = int(rn)
            c_idx = 1
            if len(args) == 3 and args[2] is not None:
                cn = _to_number_strict(args[2])
                if isinstance(cn, ExcelError):
                    return cn
                c_idx = int(cn)
            if not isinstance(tbl, _RangeValue):
                return tbl if r_idx in (0, 1) and c_idx in (0, 1) else ExcelError("#REF!")
            nrows = len(tbl.rows)
            ncols = len(tbl.rows[0]) if nrows else 0
            # 1D horizontal vector convenience: `INDEX(A1:E1, 3)` selects 3rd element!
            if len(args) == 2 and nrows == 1 and ncols > 1 and r_idx >= 1:
                if r_idx > ncols:
                    return ExcelError("#REF!")
                ret = tbl.rows[0][r_idx - 1]
                return 0.0 if ret is None else ret
            if r_idx == 0:
                if c_idx < 1 or c_idx > ncols:
                    return ExcelError("#REF!")
                return _RangeValue(rows=[[row[c_idx - 1]] for row in tbl.rows], sheet=tbl.sheet)
            if c_idx == 0:
                if r_idx < 1 or r_idx > nrows:
                    return ExcelError("#REF!")
                return _RangeValue(rows=[list(tbl.rows[r_idx - 1])], sheet=tbl.sheet)
            if r_idx < 1 or r_idx > nrows or c_idx < 1 or c_idx > ncols:
                return ExcelError("#REF!")
            ret = tbl.rows[r_idx - 1][c_idx - 1]
            return 0.0 if ret is None else ret

        if fn == "LOOKUP":
            if not (2 <= len(args) <= 3):
                return ExcelError("#VALUE!")
            key = args[0]
            lk_arr = args[1].flatten() if isinstance(args[1], _RangeValue) else [args[1]]
            res_arr = (
                (args[2].flatten() if isinstance(args[2], _RangeValue) else [args[2]])
                if len(args) == 3
                else lk_arr
            )
            best_i: int | None = None
            for i, v in enumerate(lk_arr):
                if _excel_compare(v, key, "<=") is True:
                    best_i = i
            if best_i is None or best_i >= len(res_arr):
                return ExcelError("#N/A")
            ret = res_arr[best_i]
            return 0.0 if ret is None else ret

        # 7. Financial Functions (`NPV`, `PV`, `FV`, `PMT`, `SLN`)
        if fn == "NPV":
            if len(args) < 2:
                return ExcelError("#VALUE!")
            rate = _to_number_strict(args[0])
            if isinstance(rate, ExcelError):
                return rate
            if rate <= -1.0:
                return ExcelError("#DIV/0!")
            cfs = _iter_numeric_args(args[1:])
            if isinstance(cfs, ExcelError):
                return cfs
            return math.fsum(cf / ((1.0 + rate) ** t) for t, cf in enumerate(cfs, start=1))

        if fn == "PV":
            if not (3 <= len(args) <= 5):
                return ExcelError("#VALUE!")
            rate = _to_number_strict(args[0])
            nper = _to_number_strict(args[1])
            pmt = _to_number_strict(args[2])
            fv = _to_number_strict(args[3]) if len(args) >= 4 and args[3] is not None else 0.0
            ptype = _to_number_strict(args[4]) if len(args) == 5 and args[4] is not None else 0.0
            for x in (rate, nper, pmt, fv, ptype):
                if isinstance(x, ExcelError):
                    return x
            t_mult = 1.0 + rate if ptype != 0.0 else 1.0  # type: ignore[operator]
            if abs(rate) < 1e-12:  # type: ignore[arg-type]
                return -(fv + pmt * nper)  # type: ignore[operator]
            disc = (1.0 + rate) ** nper  # type: ignore[operator]
            return -(fv + pmt * t_mult * ((disc - 1.0) / rate)) / disc  # type: ignore[operator]

        if fn == "FV":
            if not (3 <= len(args) <= 5):
                return ExcelError("#VALUE!")
            rate = _to_number_strict(args[0])
            nper = _to_number_strict(args[1])
            pmt = _to_number_strict(args[2])
            pv = _to_number_strict(args[3]) if len(args) >= 4 and args[3] is not None else 0.0
            ptype = _to_number_strict(args[4]) if len(args) == 5 and args[4] is not None else 0.0
            for x in (rate, nper, pmt, pv, ptype):
                if isinstance(x, ExcelError):
                    return x
            t_mult = 1.0 + rate if ptype != 0.0 else 1.0  # type: ignore[operator]
            if abs(rate) < 1e-12:  # type: ignore[arg-type]
                return -(pv + pmt * nper)  # type: ignore[operator]
            disc = (1.0 + rate) ** nper  # type: ignore[operator]
            return -(pv * disc + pmt * t_mult * ((disc - 1.0) / rate))  # type: ignore[operator]

        if fn == "PMT":
            if not (3 <= len(args) <= 5):
                return ExcelError("#VALUE!")
            rate = _to_number_strict(args[0])
            nper = _to_number_strict(args[1])
            pv = _to_number_strict(args[2])
            fv = _to_number_strict(args[3]) if len(args) >= 4 and args[3] is not None else 0.0
            ptype = _to_number_strict(args[4]) if len(args) == 5 and args[4] is not None else 0.0
            for x in (rate, nper, pv, fv, ptype):
                if isinstance(x, ExcelError):
                    return x
            if nper == 0.0:
                return ExcelError("#DIV/0!")
            if abs(rate) < 1e-12:  # type: ignore[arg-type]
                return -(pv + fv) / nper  # type: ignore[operator]
            t_mult = 1.0 + rate if ptype != 0.0 else 1.0  # type: ignore[operator]
            disc = (1.0 + rate) ** nper  # type: ignore[operator]
            return -rate * (pv * disc + fv) / (t_mult * (disc - 1.0))  # type: ignore[operator]

        if fn == "SLN":
            if len(args) != 3:
                return ExcelError("#VALUE!")
            cost = _to_number_strict(args[0])
            salv = _to_number_strict(args[1])
            life = _to_number_strict(args[2])
            for x in (cost, salv, life):
                if isinstance(x, ExcelError):
                    return x
            return ExcelError("#DIV/0!") if life == 0.0 else (cost - salv) / life  # type: ignore[operator]

        # 8. Text Functions
        if fn in ("CONCAT", "CONCATENATE"):
            parts: list[str] = []
            for a in args:
                if isinstance(a, _RangeValue):
                    for v in a.flatten():
                        s = _to_string(v)
                        if isinstance(s, ExcelError):
                            return s
                        parts.append(s)
                else:
                    s = _to_string(a)
                    if isinstance(s, ExcelError):
                        return s
                    parts.append(s)
            return "".join(parts)

        if fn in ("LEN", "LOWER", "UPPER", "TRIM"):
            if len(args) != 1:
                return ExcelError("#VALUE!")
            s = _to_string(args[0])
            if isinstance(s, ExcelError):
                return s
            if fn == "LEN":
                return len(s)
            if fn == "LOWER":
                return s.lower()
            if fn == "UPPER":
                return s.upper()
            return " ".join(s.split())

        if fn in ("LEFT", "RIGHT"):
            if not (1 <= len(args) <= 2):
                return ExcelError("#VALUE!")
            s = _to_string(args[0])
            n_ch = _to_number_strict(args[1]) if len(args) == 2 and args[1] is not None else 1.0
            if isinstance(s, ExcelError):
                return s
            if isinstance(n_ch, ExcelError):
                return n_ch
            k = int(n_ch)
            if k < 0:
                return ExcelError("#VALUE!")
            if k == 0:
                return ""
            return s[:k] if fn == "LEFT" else s[-k:]

        if fn == "MID":
            if len(args) != 3:
                return ExcelError("#VALUE!")
            s = _to_string(args[0])
            st_n = _to_number_strict(args[1])
            ln_n = _to_number_strict(args[2])
            if isinstance(s, ExcelError):
                return s
            if isinstance(st_n, ExcelError):
                return st_n
            if isinstance(ln_n, ExcelError):
                return ln_n
            st_i, ln_i = int(st_n), int(ln_n)
            if st_i < 1 or ln_i < 0:
                return ExcelError("#VALUE!")
            return s[st_i - 1 : st_i - 1 + ln_i]

        if fn == "SUBSTITUTE":
            if not (3 <= len(args) <= 4):
                return ExcelError("#VALUE!")
            s = _to_string(args[0])
            old_s = _to_string(args[1])
            new_s = _to_string(args[2])
            for x in (s, old_s, new_s):
                if isinstance(x, ExcelError):
                    return x
            if not old_s:
                return s
            if len(args) == 4 and args[3] is not None:
                inst = _to_number_strict(args[3])
                if isinstance(inst, ExcelError):
                    return inst
                k = int(inst)
                if k < 1:
                    return ExcelError("#VALUE!")
                parts = str(s).split(str(old_s))
                if len(parts) <= k:
                    return s
                return str(old_s).join(parts[:k]) + str(new_s) + str(old_s).join(parts[k:])
            return str(s).replace(str(old_s), str(new_s))

        if fn == "VALUE":
            if len(args) != 1:
                return ExcelError("#VALUE!")
            return _to_number_strict(args[0])

        if fn == "TEXT":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            nv = _to_number_strict(args[0])
            fmt = _to_string(args[1])
            if isinstance(nv, ExcelError):
                return _to_string(args[0])
            if isinstance(fmt, ExcelError):
                return fmt
            fmt_s = str(fmt)
            if "%" in fmt_s:
                dec = len(fmt_s.split(".", 1)[1].rstrip("%")) if "." in fmt_s else 0
                return f"{nv * 100.0:.{dec}f}%"
            dec = len(fmt_s.split(".", 1)[1]) if "." in fmt_s else 0
            dec = sum(1 for c in fmt_s.split(".", 1)[1] if c in "0#") if "." in fmt_s else 0
            return f"{nv:,.{dec}f}" if "," in fmt_s else f"{nv:.{dec}f}"

        if fn == "EXACT":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            s1, s2 = _to_string(args[0]), _to_string(args[1])
            if isinstance(s1, ExcelError):
                return s1
            if isinstance(s2, ExcelError):
                return s2
            return s1 == s2

        if fn == "REPT":
            if len(args) != 2:
                return ExcelError("#VALUE!")
            s = _to_string(args[0])
            n_r = _to_number_strict(args[1])
            if isinstance(s, ExcelError):
                return s
            if isinstance(n_r, ExcelError):
                return n_r
            return ExcelError("#VALUE!") if n_r < 0 else str(s) * int(n_r)

        if fn in ("FIND", "SEARCH"):
            if not (2 <= len(args) <= 3):
                return ExcelError("#VALUE!")
            needle = _to_string(args[0])
            hay = _to_string(args[1])
            st_n = _to_number_strict(args[2]) if len(args) == 3 and args[2] is not None else 1.0
            for x in (needle, hay, st_n):
                if isinstance(x, ExcelError):
                    return x
            st_i = int(st_n)  # type: ignore[arg-type]
            if st_i < 1 or st_i > len(str(hay)) + 1:
                return ExcelError("#VALUE!")
            h_sub = str(hay)[st_i - 1 :]
            pos = h_sub.find(str(needle)) if fn == "FIND" else h_sub.casefold().find(str(needle).casefold())
            return ExcelError("#VALUE!") if pos < 0 else (st_i + pos)

        raise _UnsupportedFormula(f"Unsupported Excel function {fn!r}")


# ---------------------------------------------------------------------------
# OOXML Workbook Parser, Evaluator & `<v>` Tag Injector
# ---------------------------------------------------------------------------


def _parse_static_cell_value(
    c_type: str,
    v_text: str | None,
    inline_text: str | None,
    shared_strings: list[str],
) -> Any:
    if c_type == "inlineStr":
        return inline_text if inline_text is not None else ""
    if v_text is None:
        return None
    st = v_text.strip()
    if c_type == "s":
        if st.isdigit():
            idx = int(st)
            if 0 <= idx < len(shared_strings):
                return shared_strings[idx]
        return v_text
    if c_type == "str":
        return v_text
    if c_type == "b":
        return st in ("1", "TRUE", "true")
    if c_type == "e":
        return ExcelError(st) if st in EXCEL_ERRORS else ExcelError("#VALUE!")
    if st == "":
        return None
    try:
        fv = float(st)
        if not math.isfinite(fv):
            return ExcelError("#NUM!")
        return int(fv) if fv.is_integer() and "." not in st and "e" not in st.lower() else fv
    except ValueError:
        return v_text


def _inject_cached_value_into_cell_xml(
    cell_el: ET.Element,
    computed_val: Any,
    ws_ns_prefix: str,
) -> bool:
    """Inject or update `<v>` child right after `<f>` while preserving `<f>` untouched."""
    if computed_val is None or isinstance(computed_val, _RangeValue):
        return False
    if isinstance(computed_val, ExcelError):
        # Do NOT overwrite non-error cells with a synthetic error if the formula couldn't resolve cleanly;
        # only write ExcelError if the formula genuinely evaluates to an error like #DIV/0! and has no valid <v>.
        cell_el.set("t", "e")
        target_v_text = str(computed_val)
    elif isinstance(computed_val, bool):
        cell_el.set("t", "b")
        target_v_text = "1" if computed_val else "0"
    elif isinstance(computed_val, (int, float)):
        fv = float(computed_val)
        if not math.isfinite(fv):
            return False
        # Numeric formula cells omit `t` (default numeric type in OOXML)
        if "t" in cell_el.attrib:
            del cell_el.attrib["t"]
        if isinstance(computed_val, int) or (fv.is_integer() and abs(fv) < 1e15):
            target_v_text = str(int(round(fv))) if fv.is_integer() else format(fv, ".15g")
        else:
            target_v_text = format(fv, ".15g")
    elif isinstance(computed_val, str):
        cell_el.set("t", "str")
        target_v_text = computed_val
    else:
        return False

    f_idx: int | None = None
    v_el: ET.Element | None = None
    is_indices: list[int] = []
    for idx, child in enumerate(list(cell_el)):
        ln = _local_name(child.tag)
        if ln == "f":
            f_idx = idx
        elif ln == "v":
            v_el = child
        elif ln == "is":
            is_indices.append(idx)

    for idx in reversed(is_indices):
        cell_el.remove(list(cell_el)[idx])

    v_tag = f"{ws_ns_prefix}v" if ws_ns_prefix else "v"
    if v_el is not None:
        changed = v_el.text != target_v_text
        v_el.text = target_v_text
        return changed

    new_v = ET.Element(v_tag)
    new_v.text = target_v_text
    if f_idx is not None:
        cell_el.insert(f_idx + 1, new_v)
    else:
        cell_el.append(new_v)
    return True


def evaluate_and_inject_xlsx_bytes(
    xlsx_bytes: bytes,
    *,
    only_missing_or_stale: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """Evaluate all formulas in `xlsx_bytes` and inject `<v>` cached values alongside `<f>`.

    Returns `(patched_xlsx_bytes, summary_dict)`. When zero formula cells exist,
    returns `(xlsx_bytes, summary_dict)` byte-for-byte unchanged!
    """
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf_in:
        members = zf_in.namelist()
        member_set = set(members)
        if "xl/workbook.xml" not in member_set:
            return xlsx_bytes, {
                "valid_xlsx": False,
                "modified": False,
                "formula_cells_total": 0,
                "injected_cells": 0,
                "circular_cells": [],
                "unresolved_cells": [],
            }

        raw_files: dict[str, bytes] = {m: zf_in.read(m) for m in members}
        in_infos: list[zipfile.ZipInfo] = [zf_in.getinfo(m) for m in members]

    shared_strings: list[str] = []
    if "xl/sharedStrings.xml" in member_set:
        ss_root = ET.fromstring(raw_files["xl/sharedStrings.xml"])
        for si in ss_root.iter():
            if _local_name(si.tag) == "si":
                shared_strings.append(
                    "".join(t.text or "" for t in si.iter() if _local_name(t.tag) == "t")
                )

    rel_map: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in member_set:
        rels_root = ET.fromstring(raw_files["xl/_rels/workbook.xml.rels"])
        for rel in rels_root.iter():
            if _local_name(rel.tag) == "Relationship":
                rid = rel.attrib.get("Id", "")
                tgt = rel.attrib.get("Target", "").lstrip("/")
                if tgt and not tgt.startswith("xl/"):
                    tgt = posixpath.normpath(posixpath.join("xl", tgt))
                if rid and tgt:
                    rel_map[rid] = tgt

    wb_root = ET.fromstring(raw_files["xl/workbook.xml"])
    sheet_entries: list[tuple[str, str]] = []
    for elem in wb_root.iter():
        if _local_name(elem.tag) == "sheet":
            sname = elem.attrib.get("name", "Sheet")
            rid = next(
                (v for k, v in elem.attrib.items() if k.endswith("}id") or k == "r:id"),
                "",
            )
            tgt = rel_map.get(rid, "")
            if tgt in member_set:
                sheet_entries.append((sname, tgt))

    if not sheet_entries:
        for m in sorted(members):
            if m.startswith("xl/worksheets/") and m.endswith(".xml"):
                sheet_entries.append((posixpath.splitext(posixpath.basename(m))[0], m))

    sheet_order = [s for s, _ in sheet_entries]

    # Parse workbook & localSheetId `definedNames`
    defined_names: dict[tuple[str | None, str], str] = {}
    for elem in wb_root.iter():
        if _local_name(elem.tag) == "definedName":
            dname = (elem.attrib.get("name") or "").strip()
            dbody = (elem.text or "").strip()
            if not dname or not dbody or dname.startswith("_xlnm."):
                continue
            local_sid = elem.attrib.get("localSheetId")
            scope_sheet: str | None = None
            if local_sid is not None and local_sid.isdigit():
                sid_int = int(local_sid)
                if 0 <= sid_int < len(sheet_order):
                    scope_sheet = sheet_order[sid_int].casefold()
            defined_names[(scope_sheet, dname.casefold())] = (
                dbody if dbody.startswith("=") else f"={dbody}"
            )

    ws_trees: dict[str, ET.Element] = {}
    ws_members: dict[str, str] = {}
    cells_by_sheet: dict[str, dict[tuple[int, int], dict[str, Any]]] = {}
    max_bounds_by_sheet: dict[str, tuple[int, int]] = {}
    total_formula_cells = 0

    for sh_name, member_path in sheet_entries:
        ws_root = ET.fromstring(raw_files[member_path])
        ws_trees[sh_name] = ws_root
        ws_members[sh_name] = member_path
        sheet_cells: dict[tuple[int, int], dict[str, Any]] = {}
        shared_masters: dict[str, tuple[int, int, str]] = {}
        pending_shared_followers: list[tuple[int, int, str, dict[str, Any]]] = []
        max_c = 1
        max_r = 1

        row_seq = 0
        for row_el in ws_root.iter():
            if _local_name(row_el.tag) != "row":
                continue
            row_seq += 1
            r_attr = row_el.attrib.get("r", "")
            r_idx = int(r_attr) if r_attr.isdigit() else row_seq
            col_seq = 0
            for cell_el in row_el:
                if _local_name(cell_el.tag) != "c":
                    continue
                col_seq += 1
                coord_str = cell_el.attrib.get("r", "")
                parsed_c = parse_cell_coord(coord_str) if coord_str else None
                c_idx = parsed_c[0] if parsed_c else col_seq
                r_eff = parsed_c[1] if parsed_c else r_idx
                if c_idx > max_c:
                    max_c = c_idx
                if r_eff > max_r:
                    max_r = r_eff

                c_type = cell_el.attrib.get("t", "")
                f_el: ET.Element | None = None
                v_text: str | None = None
                inline_parts: list[str] | None = None
                for ch in cell_el:
                    ln = _local_name(ch.tag)
                    if ln == "f":
                        f_el = ch
                    elif ln == "v":
                        v_text = ch.text if ch.text is not None else ""
                    elif ln == "is":
                        inline_parts = [
                            t.text or "" for t in ch.iter() if _local_name(t.tag) == "t"
                        ]

                static_val = _parse_static_cell_value(
                    c_type,
                    v_text,
                    "".join(inline_parts) if inline_parts is not None else None,
                    shared_strings,
                )
                formula_str: str | None = None
                if f_el is not None:
                    total_formula_cells += 1
                    f_type = f_el.attrib.get("t", "")
                    si = f_el.attrib.get("si", "")
                    raw_f = (f_el.text or "").strip()
                    if f_type == "shared" and si:
                        if raw_f:
                            shared_masters[si] = (c_idx, r_eff, raw_f)
                            formula_str = raw_f
                        else:
                            rec_placeholder: dict[str, Any] = {
                                "element": cell_el,
                                "formula": None,
                                "static_value": static_val,
                                "had_v": v_text is not None and v_text != "",
                            }
                            sheet_cells[(c_idx, r_eff)] = rec_placeholder
                            pending_shared_followers.append((c_idx, r_eff, si, rec_placeholder))
                            continue
                    else:
                        formula_str = raw_f

                sheet_cells[(c_idx, r_eff)] = {
                    "element": cell_el,
                    "formula": formula_str,
                    "static_value": static_val,
                    "had_v": v_text is not None and v_text != "",
                }

        for fc, fr, si, rec in pending_shared_followers:
            master = shared_masters.get(si)
            if master is not None:
                mc, mr, mf = master
                rec["formula"] = shift_formula_references(mf, fc - mc, fr - mr)

        cells_by_sheet[sh_name] = sheet_cells
        max_bounds_by_sheet[sh_name] = (max_c, max_r)

    if total_formula_cells == 0:
        return xlsx_bytes, {
            "valid_xlsx": True,
            "modified": False,
            "formula_cells_total": 0,
            "injected_cells": 0,
            "circular_cells": [],
            "unresolved_cells": [],
        }

    ctx = _WorkbookEvalContext(
        sheet_order=sheet_order,
        cells_by_sheet=cells_by_sheet,
        max_bounds_by_sheet=max_bounds_by_sheet,
        defined_names=defined_names,
    )

    injected_count = 0
    modified_members: dict[str, bytes] = {}

    for sh_name in sheet_order:
        ws_root = ws_trees[sh_name]
        ws_ns = _ns_prefix(ws_root.tag)
        sheet_modified = False
        for (c_idx, r_idx), info in cells_by_sheet[sh_name].items():
            if info.get("formula") is None:
                continue
            if only_missing_or_stale and info.get("had_v"):
                continue
            val = ctx.get_cell_value(sh_name, c_idx, r_idx)
            if val is None and info.get("had_v"):
                continue
            if _inject_cached_value_into_cell_xml(info["element"], val, ws_ns):
                injected_count += 1
                sheet_modified = True
            elif not info.get("had_v") and val is not None:
                injected_count += 1
                sheet_modified = True
        if sheet_modified:
            modified_members[ws_members[sh_name]] = ET.tostring(
                ws_root, encoding="utf-8", xml_declaration=True
            )

    # Also ensure `workbook.xml` does NOT force Excel/graders to treat cached values as invalid:
    # if `<calcPr fullCalcOnLoad="1"/>` is left alongside freshly injected `<v>`, openpyxl
    # `data_only=True` still reads `<v>`, which is ideal! Leave `workbook.xml` untouched.
    if not modified_members:
        return xlsx_bytes, {
            "valid_xlsx": True,
            "modified": False,
            "formula_cells_total": total_formula_cells,
            "injected_cells": 0,
            "circular_cells": ctx.circular_cells,
            "unresolved_cells": ctx.unresolved_cells,
        }

    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf_out:
        for info in in_infos:
            m_name = info.filename
            payload = modified_members.get(m_name, raw_files[m_name])
            new_info = zipfile.ZipInfo(filename=m_name, date_time=info.date_time)
            new_info.compress_type = zipfile.ZIP_DEFLATED
            new_info.external_attr = info.external_attr
            zf_out.writestr(new_info, payload)

    return out_buf.getvalue(), {
        "valid_xlsx": True,
        "modified": True,
        "formula_cells_total": total_formula_cells,
        "injected_cells": injected_count,
        "circular_cells": ctx.circular_cells,
        "unresolved_cells": ctx.unresolved_cells,
    }


def evaluate_and_inject_xlsx_file(
    xlsx_path: str | Path,
    *,
    only_missing_or_stale: bool = False,
) -> dict[str, Any]:
    """Evaluate all formulas in `xlsx_path` and atomically inject `<v>` cached values."""
    target = Path(xlsx_path)
    raw = target.read_bytes()
    patched, summary = evaluate_and_inject_xlsx_bytes(
        raw, only_missing_or_stale=only_missing_or_stale
    )
    if summary.get("modified"):
        tmp_target = target.with_suffix(target.suffix + ".vanguard_tmp")
        tmp_target.write_bytes(patched)
        tmp_target.replace(target)
    return {"path": str(target), **summary}


def evaluate_and_inject_zip_bytes(
    zip_bytes: bytes,
    *,
    only_missing_or_stale: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """Patch all `.xlsx` members inside a `.zip` archive (e.g. `submission.zip`) in memory."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf_in:
        infos = [zf_in.getinfo(m) for m in zf_in.namelist()]
        xlsx_members = [
            i.filename
            for i in infos
            if not i.filename.endswith("/") and i.filename.lower().endswith(".xlsx")
        ]
        if not xlsx_members:
            return zip_bytes, {
                "modified": False,
                "xlsx_members_checked": 0,
                "xlsx_members_modified": 0,
                "injected_cells_total": 0,
                "details": {},
            }
        raw_map = {i.filename: zf_in.read(i.filename) for i in infos}

    modified_any = False
    modified_xlsx_count = 0
    injected_total = 0
    details: dict[str, Any] = {}
    for m_name in xlsx_members:
        try:
            patched_m, m_sum = evaluate_and_inject_xlsx_bytes(
                raw_map[m_name], only_missing_or_stale=only_missing_or_stale
            )
            details[m_name] = m_sum
            if m_sum.get("modified"):
                raw_map[m_name] = patched_m
                modified_any = True
                modified_xlsx_count += 1
                injected_total += int(m_sum.get("injected_cells", 0))
        except Exception as exc:  # noqa: BLE001
            details[m_name] = {"valid_xlsx": False, "modified": False, "error": str(exc)}

    if not modified_any:
        return zip_bytes, {
            "modified": False,
            "xlsx_members_checked": len(xlsx_members),
            "xlsx_members_modified": 0,
            "injected_cells_total": 0,
            "details": details,
        }

    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf_out:
        for info in infos:
            new_info = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
            new_info.compress_type = zipfile.ZIP_DEFLATED
            new_info.external_attr = info.external_attr
            zf_out.writestr(new_info, raw_map[info.filename])

    return out_buf.getvalue(), {
        "modified": True,
        "xlsx_members_checked": len(xlsx_members),
        "xlsx_members_modified": modified_xlsx_count,
        "injected_cells_total": injected_total,
        "details": details,
    }


def evaluate_and_inject_zip_file(
    zip_path: str | Path,
    *,
    only_missing_or_stale: bool = False,
) -> dict[str, Any]:
    """Atomically patch every `.xlsx` member inside `zip_path` on disk."""
    target = Path(zip_path)
    raw = target.read_bytes()
    patched, summary = evaluate_and_inject_zip_bytes(
        raw, only_missing_or_stale=only_missing_or_stale
    )
    if summary.get("modified"):
        tmp_target = target.with_suffix(target.suffix + ".vanguard_tmp")
        tmp_target.write_bytes(patched)
        tmp_target.replace(target)
    return {"path": str(target), **summary}


async def patch_session_deliverables_ooxml(
    session: Any,
    deliverable_records: list[dict[str, Any]],
    *,
    max_file_bytes: int = 20 * 1024 * 1024,
) -> dict[str, Any]:
    """Serve-side OOXML `<f>`+`<v>` auto-injector over `Session.read_file` / `write_file`.

    Reads `.xlsx` and `.zip` deliverables from the task container into the Serve
    container's Python 3.12 runtime, evaluates all Excel formulas without needing
    `soffice` inside the task container, and writes patched bytes back cleanly.
    """
    patched_paths: list[str] = []
    total_injected = 0
    for rec in deliverable_records:
        p = str(rec.get("path") or "").strip()
        sz = int(rec.get("size_bytes", 0) or 0)
        ext = str(rec.get("ext") or posixpath.splitext(p)[1]).lower()
        if not p or sz <= 0 or sz > max_file_bytes or ext not in (".xlsx", ".zip"):
            continue
        try:
            raw_bytes = await session.read_file(p)
            if ext == ".xlsx":
                new_bytes, summary = evaluate_and_inject_xlsx_bytes(raw_bytes)
                inj = int(summary.get("injected_cells", 0))
            else:
                new_bytes, summary = evaluate_and_inject_zip_bytes(raw_bytes)
                inj = int(summary.get("injected_cells_total", 0))
            if summary.get("modified") and new_bytes != raw_bytes:
                await session.write_file(p, new_bytes, append=False)
                patched_paths.append(p)
                total_injected += inj
        except Exception:  # noqa: BLE001
            continue

    return {
        "patched_files": patched_paths,
        "total_injected_cells": total_injected,
    }


OOXML_VERIFIER_SOURCE: str = (
    Path(__file__).read_text(encoding="utf-8") if "__file__" in globals() else ""
)

__all__ = [
    "EXCEL_ERRORS",
    "ExcelError",
    "OOXML_VERIFIER_SOURCE",
    "col_letters_to_index",
    "evaluate_and_inject_xlsx_bytes",
    "evaluate_and_inject_xlsx_file",
    "evaluate_and_inject_zip_bytes",
    "evaluate_and_inject_zip_file",
    "index_to_col_letters",
    "parse_cell_coord",
    "patch_session_deliverables_ooxml",
    "shift_formula_references",
]
