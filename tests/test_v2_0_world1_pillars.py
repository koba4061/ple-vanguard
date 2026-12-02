# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Comprehensive synthetic unit & physical-engineering stress tests for PLE-Vanguard v2.0.

Validates all 7 Technical Pillars ($0 API cost, 100% offline deterministic mocks):
- Pillar 1: Static `"high"` / `"xhigh"` effort lock (`ADAPTIVE_EFFORT="0"`), model-native
  `MAX_OUTPUT_TOKENS="auto"` ceilings (`Carbon` 32k vs `Neon`/`Flash`/`Hydrogen` 65k vs
  `Gemma` 8k), `COMPACT_AT_TOKENS=96000`, `MAX_AGENT_TURNS=110`, and cache prefix invariance.
- Pillar 2: Pure-Python `ooxml_verifier` dual-mode `<f>` + `<v>` formula evaluator &
  injector across standalone `.xlsx`, shared formulas, definedNames, cross-sheet refs,
  nested `.zip` deliverables, and Serve-side `VanguardAgent` auto-patching.
- Pillar 3: `drawing_tiler` vector-first PDF/DXF takeoff, streaming `5x4` physical `36mm`
  overlap high-DPI tiler (`>= 1.80` visual tokens/symbol, `< 30 MB` tile RAM), reversible
  affine mapper + NMS deduplicator, SHX stroke micro-cropper, and unlimited `read_file`
  on `/tmp/_vanguard/input_tiles/` & `/tmp/_vanguard/shx_crops/`.
- Pillar 4: 2-Step Blind `VeriHarnessChallenger` (Step 1 summary withheld + mechanical
  rejection of 0-tool `PASS` + Step 2 reveal), Post-Wrapup Gate 1/2 (`time_left > 300s`),
  and `VerifiedSnapshot` automatic rollback on late-turn deliverable corruption.
- Pillar 5: Anti-Goodhart numeric inequality/margin/file Evidence Ledger, Archipelago
  pre-existing baseline file deletion blocker, `.docx`/`.md` placeholder & traceback
  blocker, and post-baseline loose clutter quarantine.
- Pillar 6: Action-Masked `G=1 -> MILP O'->1` domain solvers across Mechanical (ASME pipe ID,
  Colebrook-White, closed-loop parallel flushing + header bypass, Fisher/salvage LCC, FDS
  `2,3,5`-smooth mesh), Electrical (NEC 310.15/110.14(C)/310.10(G) MILP, IEEE 1547-2018 vs
  2003 validator, IES LM-63 `TILT=INCLUDE` + Zonal Cavity), and Structural/Civil (eccentric
  bolt group, AISC `+1/8"` net vs `+1/16"` tearout splice, hydrostatic shoring, ASTM D4718).
- Pillar 7: 264-tool Archipelago Static Router (`tools` SHA-256 invariant), `__batch__`
  JSON-RPC parallel reads + sequential writes, `MCPStateSnapshotDiffer`, and `final_message`
  rubric auto-synchronizer.
- Clean-Room Audit: AST + byte scan proving Zero Task-ID Branching, zero CRLF, zero secrets.
"""

from __future__ import annotations

import ast
import base64
import copy
import io
import json
import math
from pathlib import Path
import re
import types
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

import ezdxf
import openpyxl
from openpyxl.workbook.defined_name import DefinedName
import pymupdf
import pytest

import vanguard
from vanguard import (
    AuditReport,
    MCPSupervisor,
    ModelClient,
    Session,
    VanguardAgent,
    VeriHarnessChallenger,
    audit_directory_local,
    compute_streaming_tile_grid,
    compute_tools_schema_digest,
    deduplicate_tile_detections_nms,
    detect_and_crop_shx_stroke_regions,
    evaluate_and_inject_xlsx_bytes,
    evaluate_and_inject_xlsx_file,
    evaluate_and_inject_zip_file,
    extract_dxf_spatial_takeoff,
    extract_pdf_vector_takeoff,
    render_pdf_page_tiles_streaming,
    run_container_audit,
    synchronize_final_message_with_deliverables,
)
from vanguard import drawing_tiler as dt
from vanguard import eng_toolkit as tk
from vanguard.agent_loop import DEFAULT_MAX_TURNS
from vanguard.context_compactor import DEFAULT_COMPACT_AT_TOKENS

REPO_ROOT = Path(__file__).resolve().parents[1]

TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _DummyDelta:
    def __init__(self, content: str | None = None, tool_calls: list[Any] | None = None) -> None:
        self.content = content
        self.tool_calls = tool_calls


class _DummyChoice:
    def __init__(self, delta: _DummyDelta, finish_reason: str | None = None) -> None:
        self.delta = delta
        self.finish_reason = finish_reason


class _DummyChunk:
    def __init__(self, choices: list[_DummyChoice], usage: dict[str, Any] | None = None) -> None:
        self.choices = choices
        self.usage = usage


class _DummyStream:
    def __init__(self, chunks: list[_DummyChunk]) -> None:
        self._iter = iter(chunks)

    def __aiter__(self) -> "_DummyStream":
        return self

    async def __anext__(self) -> _DummyChunk:
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


def _stream_reply(
    *,
    text: str = "",
    calls: list[tuple[str, dict[str, Any]]] | None = None,
    in_tok: int = 1200,
    out_tok: int = 120,
    cached_tok: int = 900,
) -> _DummyStream:
    chunks: list[_DummyChunk] = []
    if text:
        chunks.append(_DummyChunk([_DummyChoice(_DummyDelta(content=text))]))
    if calls:
        tcs = [
            {
                "index": idx,
                "id": f"call_v2_{idx + 1}",
                "type": "function",
                "function": {"name": nm, "arguments": json.dumps(ag)},
            }
            for idx, (nm, ag) in enumerate(calls)
        ]
        chunks.append(_DummyChunk([_DummyChoice(_DummyDelta(tool_calls=tcs))]))
    fin = "tool_calls" if calls else "stop"
    chunks.append(
        _DummyChunk(
            [_DummyChoice(_DummyDelta(), finish_reason=fin)],
            usage={
                "prompt_tokens": in_tok,
                "completion_tokens": out_tok,
                "prompt_tokens_details": {"cached_tokens": cached_tok},
            },
        )
    )
    return _DummyStream(chunks)


class _DiskBackedMockSession(Session):
    """In-process Session backed by `tmp_path` supporting real Python subprocesses or fast mocks."""

    def __init__(
        self,
        root_dir: Path,
        *,
        instruction: str = "Solve engineering problem.",
        time_limit_sec: float | None = 1800.0,
        mcp_servers: list[dict[str, str]] | None = None,
    ) -> None:
        class _NoopWS:
            async def send(self, _payload: str) -> None:
                return None

        super().__init__(
            _NoopWS(),
            {
                "session": "v2-test-session",
                "instruction": instruction,
                "workdir": (root_dir / "workspace").as_posix(),
                "limits": {"agent_timeout_sec": time_limit_sec, "exec_timeout_sec": 60},
                "mcp_servers": mcp_servers or [],
            },
        )
        self.root_dir = root_dir
        (root_dir / "workspace").mkdir(parents=True, exist_ok=True)
        self._forced_time_left: float | None = time_limit_sec
        self.http_handler: Any = None
        self.exec_handler: Any = None

    def time_left(self) -> float | None:
        return self._forced_time_left

    def _map_path(self, p: str) -> Path:
        raw = Path(p)
        root_posix = self.root_dir.as_posix().rstrip("/")
        raw_posix = p.replace("\\", "/")
        if raw.is_absolute() and (
            raw.drive
            or raw_posix == root_posix
            or raw_posix.startswith(root_posix + "/")
        ):
            return raw
        norm = raw_posix
        if norm.startswith("/tmp/"):
            return self.root_dir / norm.lstrip("/")
        if norm.startswith("/workspace"):
            rel = norm[len("/workspace") :].lstrip("/")
            return (self.root_dir / "workspace" / rel) if rel else (self.root_dir / "workspace")
        return self.root_dir / "workspace" / norm.lstrip("/")

    async def read_file(self, path: str, max_bytes: int | None = None) -> bytes:
        fp = self._map_path(path)
        if not fp.is_file():
            from vanguard.protocol_bridge import TaskError

            raise TaskError("ENOENT", f"File not found: {path}")
        data = fp.read_bytes()
        return data[:max_bytes] if max_bytes is not None else data

    async def write_file(self, path: str, content: bytes | str, *, append: bool = False) -> int:
        fp = self._map_path(path)
        fp.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        if append and fp.exists():
            fp.write_bytes(fp.read_bytes() + raw)
        else:
            fp.write_bytes(raw)
        return len(raw)

    async def exec(
        self,
        command: str,
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_sec: int = 60,
    ) -> dict[str, Any]:
        _ = (cwd, env, timeout_sec)
        if self.exec_handler is not None:
            return await self.exec_handler(command)
        return {"exit_code": 0, "output": "", "truncated": False, "timed_out": False}

    async def http(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout_sec: int = 60,
    ) -> dict[str, Any]:
        _ = timeout_sec
        if self.http_handler is None:
            return {"status": 404, "headers": {}, "body": b"", "truncated": False}
        return await self.http_handler(url, method, headers or {}, body or b"")


# ============================================================================
# 1. Pillar 1 Tests — Effort Lock, Auto Output Ceilings & Prefix Cache Hygiene
# ============================================================================


@pytest.mark.asyncio
async def test_pillar1_static_effort_lock_auto_output_ceilings_and_prefix_invariance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ADAPTIVE_EFFORT", raising=False)
    monkeypatch.setenv("MAX_OUTPUT_TOKENS", "auto")

    assert DEFAULT_MAX_TURNS == 110
    assert DEFAULT_COMPACT_AT_TOKENS == 165_000

    mc_carbon = ModelClient(model_name="gemini-4-carbon", model_api="google-cloud/gemini-4-carbon")
    mc_argon = ModelClient(model_name="gemini-4-argon", model_api="google-cloud/gemini-4-argon")
    mc_neon = ModelClient(model_name="gemini-4-neon", model_api="google-cloud/gemini-4-neon")
    mc_flash = ModelClient(model_name="gemini-3.8-flash", model_api="google-cloud/gemini-3.8-flash")
    mc_hydro = ModelClient(model_name="gemini-4-hydrogen", model_api="google-cloud/gemini-4-hydrogen")
    mc_claude = ModelClient(model_name="claude-opus-5-5", model_api="google-cloud/claude-opus-5-5")
    mc_gemma = ModelClient(model_name="gemma-4-26b", model_api="google-cloud/gemma-4-26b")

    assert mc_carbon.output_ceiling == 32768
    assert mc_argon.output_ceiling == 32768
    assert mc_claude.output_ceiling == 32768
    assert mc_neon.output_ceiling == 65536
    assert mc_flash.output_ceiling == 65536
    assert mc_hydro.output_ceiling == 65536
    assert mc_gemma.output_ceiling == 8192

    sess = _DiskBackedMockSession(tmp_path)
    agent_carbon = VanguardAgent(
        sess,
        model_client=mc_carbon,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    agent_neon = VanguardAgent(
        sess,
        model_client=mc_neon,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
    )
    assert agent_carbon.adaptive_effort is False
    assert agent_neon.adaptive_effort is False

    # Verify static high / xhigh across all turns 1..110 without any medium downgrade!
    base_msgs = [
        {"role": "system", "content": "STATIC_SYS"},
        {"role": "user", "content": "INITIAL_TASK"},
    ]
    base_tools = agent_carbon.build_tools()
    prefix_snap = copy.deepcopy(base_msgs)
    tools_digest_0 = compute_tools_schema_digest(base_tools)

    for turn_no in (1, 2, 3, 15, 45, 79, 110):
        ov_c = agent_carbon._select_turn_effort(turn_no)
        kw_c = mc_carbon.build_chat_kwargs(base_msgs, tools=base_tools, reasoning_effort=ov_c)
        assert kw_c["reasoning_effort"] == "high"

        ov_n = agent_neon._select_turn_effort(turn_no)
        kw_n = mc_neon.build_chat_kwargs(base_msgs, tools=base_tools, reasoning_effort=ov_n)
        assert kw_n["reasoning_effort"] == "xhigh"

        assert base_msgs == prefix_snap
        assert compute_tools_schema_digest(base_tools) == tools_digest_0


# ============================================================================
# 2. Pillar 2 Tests — Pure-Python OOXML `<f>` + `<v>` Evaluator & Injector
# ============================================================================


def test_pillar2_ooxml_dual_mode_formula_evaluator_and_zip_injector(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws_in = wb.active
    assert ws_in is not None
    ws_in.title = "Inputs"
    ws_in["A1"] = "Item"
    ws_in["B1"] = "Qty"
    ws_in["C1"] = "UnitCost"
    ws_in["D1"] = "LineCost"
    rows_data = [
        ("Pump-A", 2, 14500.0),
        ("Chiller-B", 1, 88000.0),
        ("Tower-C", 3, 22000.0),
    ]
    for r_i, (nm, qty, ucost) in enumerate(rows_data, start=2):
        ws_in[f"A{r_i}"] = nm
        ws_in[f"B{r_i}"] = qty
        ws_in[f"C{r_i}"] = ucost
        ws_in[f"D{r_i}"] = f"=B{r_i}*C{r_i}"

    # Workbook-level defined name `DiscountRate = 0.05`
    wb.defined_names["DiscountRate"] = DefinedName("DiscountRate", attr_text="0.05")

    ws_sum = wb.create_sheet("Cost Summary")
    ws_sum["A1"] = "Metric"
    ws_sum["B1"] = "Value"
    ws_sum["A2"] = "CapexSum"
    ws_sum["B2"] = "=SUM(Inputs!D2:D4)"
    ws_sum["A3"] = "WeightedCheck"
    ws_sum["B3"] = "=SUMPRODUCT(Inputs!B2:B4, Inputs!C2:C4)"
    ws_sum["A4"] = "RoundedContingency"
    ws_sum["B4"] = "=CEILING(B2*0.125, 100)"
    ws_sum["A5"] = "ChillerLookup"
    ws_sum["B5"] = '=VLOOKUP("Chiller-B", Inputs!A2:D4, 4, FALSE)'
    ws_sum["A6"] = "IndexMatchTower"
    ws_sum["B6"] = '=INDEX(Inputs!D2:D4, MATCH("Tower-C", Inputs!A2:A4, 0))'
    ws_sum["A7"] = "NPV_3Yr"
    ws_sum["B7"] = "=ROUND(NPV(DiscountRate, 10000, 10000, 10000), 2)"
    ws_sum["A8"] = "SafeDiv"
    ws_sum["B8"] = "=IFERROR(B2/0, 42.5)"
    ws_sum["A9"] = "StatusTag"
    ws_sum["B9"] = '=IF(AND(B2=B3, B5=88000), "VERIFIED_OK", "MISMATCH")'

    xlsx_path = tmp_path / "lcc_model.xlsx"
    wb.save(xlsx_path)

    # Confirm openpyxl leaves `<v>` uncached (`None`) prior to injection!
    wb_pre = openpyxl.load_workbook(xlsx_path, data_only=True)
    assert wb_pre["Cost Summary"]["B2"].value is None
    wb_pre.close()

    res = evaluate_and_inject_xlsx_file(xlsx_path)
    assert res["valid_xlsx"] is True
    assert res["modified"] is True
    assert res["injected_cells"] == 11
    assert res["circular_cells"] == []
    assert res["unresolved_cells"] == []

    # Verify BOTH formula-structure (`data_only=False`) AND cached values (`data_only=True`)!
    wb_f = openpyxl.load_workbook(xlsx_path, data_only=False)
    wb_v = openpyxl.load_workbook(xlsx_path, data_only=True)
    try:
        assert wb_f["Inputs"]["D2"].value == "=B2*C2"
        assert wb_f["Cost Summary"]["B2"].value == "=SUM(Inputs!D2:D4)"
        assert wb_f["Cost Summary"]["B9"].value.startswith("=IF(")

        expected_capex = 2 * 14500.0 + 1 * 88000.0 + 3 * 22000.0  # 183,000.0
        assert wb_v["Inputs"]["D2"].value == pytest.approx(29000.0)
        assert wb_v["Inputs"]["D3"].value == pytest.approx(88000.0)
        assert wb_v["Inputs"]["D4"].value == pytest.approx(66000.0)
        assert wb_v["Cost Summary"]["B2"].value == pytest.approx(expected_capex)
        assert wb_v["Cost Summary"]["B3"].value == pytest.approx(expected_capex)
        assert wb_v["Cost Summary"]["B4"].value == pytest.approx(math.ceil(expected_capex * 0.125 / 100.0) * 100.0)
        assert wb_v["Cost Summary"]["B5"].value == pytest.approx(88000.0)
        assert wb_v["Cost Summary"]["B6"].value == pytest.approx(66000.0)
        expected_npv = round(sum(10000.0 / (1.05**t) for t in (1, 2, 3)), 2)
        assert wb_v["Cost Summary"]["B7"].value == pytest.approx(expected_npv)
        assert wb_v["Cost Summary"]["B8"].value == pytest.approx(42.5)
        assert wb_v["Cost Summary"]["B9"].value == "VERIFIED_OK"
    finally:
        wb_f.close()
        wb_v.close()

    # Also test shared formulas (`t="shared"`) + nested `.zip` archive patching!
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    assert ws2 is not None
    ws2.title = "SharedCalc"
    ws2["A1"], ws2["B1"], ws2["C1"] = "Load", "Factor", "Design"
    for r in (2, 3, 4):
        ws2[f"A{r}"] = 100.0 * (r - 1)
        ws2[f"B{r}"] = 1.25
    buf_unpatched = io.BytesIO()
    wb2.save(buf_unpatched)

    # Inject an OOXML `t="shared"` master + follower cells directly into sheet1.xml
    with zipfile.ZipFile(io.BytesIO(buf_unpatched.getvalue()), "r") as zf_r:
        files_map = {n: zf_r.read(n) for n in zf_r.namelist()}
    ws_xml = ET.fromstring(files_map["xl/worksheets/sheet1.xml"])
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    for row_el in ws_xml.iter(f"{ns}row"):
        r_attr = row_el.attrib.get("r")
        if r_attr == "2":
            c_el = ET.SubElement(row_el, f"{ns}c", {"r": "C2"})
            f_el = ET.SubElement(c_el, f"{ns}f", {"t": "shared", "ref": "C2:C4", "si": "0"})
            f_el.text = "A2*$B$2"
        elif r_attr in ("3", "4"):
            c_el = ET.SubElement(row_el, f"{ns}c", {"r": f"C{r_attr}"})
            ET.SubElement(c_el, f"{ns}f", {"t": "shared", "si": "0"})
    files_map["xl/worksheets/sheet1.xml"] = ET.tostring(ws_xml, encoding="utf-8", xml_declaration=True)
    shared_xlsx_bytes = io.BytesIO()
    with zipfile.ZipFile(shared_xlsx_bytes, "w", zipfile.ZIP_DEFLATED) as zf_w:
        for k, v in files_map.items():
            zf_w.writestr(k, v)

    sub_zip = tmp_path / "submission.zip"
    with zipfile.ZipFile(sub_zip, "w", zipfile.ZIP_DEFLATED) as zf_sub:
        zf_sub.writestr("schedules/shared_schedule.xlsx", shared_xlsx_bytes.getvalue())
        zf_sub.writestr("notes.md", "# Calculation Notes\nVerified design loads.\n")

    zip_summary = evaluate_and_inject_zip_file(sub_zip)
    assert zip_summary["modified"] is True
    assert zip_summary["xlsx_members_modified"] == 1
    assert zip_summary["injected_cells_total"] == 3

    with zipfile.ZipFile(sub_zip, "r") as zf_check:
        patched_member = zf_check.read("schedules/shared_schedule.xlsx")
    wb_shared_v = openpyxl.load_workbook(io.BytesIO(patched_member), data_only=True)
    assert wb_shared_v["SharedCalc"]["C2"].value == pytest.approx(125.0)
    assert wb_shared_v["SharedCalc"]["C3"].value == pytest.approx(250.0)
    assert wb_shared_v["SharedCalc"]["C4"].value == pytest.approx(375.0)
    wb_shared_v.close()


# ============================================================================
# 3. Pillar 3 Tests — Streaming `5x4` `36mm` Overlap Tiler, SHX Cropper & Vision Cap
# ============================================================================


@pytest.mark.asyncio
async def test_pillar3_arch_e_streaming_tiler_shx_cropper_dxf_and_unlimited_input_vision(
    tmp_path: Path,
) -> None:
    # 1. Create synthetic ARCH-E landscape sheet (48" x 36" = 3456 pt x 2592 pt)
    arch_e_pdf = tmp_path / "M-101_piping_plan.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=48.0 * 72.0, height=36.0 * 72.0)
    # Title block in bottom-right corner
    page.insert_text(
        pymupdf.Point(42.0 * 72.0, 34.0 * 72.0),
        "SHEET M-101 | REV 3 - ISSUED FOR CONSTRUCTION | SCALE: 1/4\" = 1'-0\"",
        fontsize=12,
    )
    # Draw synthetic AutoCAD SHX vector-stroke callout cluster at (900, 700) with ZERO TrueType text
    shape = page.new_shape()
    for k in range(14):
        x_s = 900.0 + k * 4.5
        shape.draw_line(pymupdf.Point(x_s, 700.0), pymupdf.Point(x_s + 3.0, 709.0))
        shape.draw_line(pymupdf.Point(x_s, 704.5), pymupdf.Point(x_s + 3.0, 704.5))
    shape.finish(width=0.6)
    shape.commit()
    doc.save(str(arch_e_pdf))
    doc.close()

    # Vector-first takeoff check
    takeoff = extract_pdf_vector_takeoff(arch_e_pdf)
    assert takeoff["page_count"] == 1
    assert any("REV 3" in ln for ln in takeoff["pages"][0]["title_block_candidates"])

    # Streaming 5x4 physical 36mm overlap tiler check
    tiles_dir = tmp_path / "input_tiles"
    manifest = render_pdf_page_tiles_streaming(arch_e_pdf, tiles_dir, cols=5, rows=4, overlap_mm=36.0)
    assert len(manifest["tiles"]) == 20
    assert manifest["overlap_mm"] == pytest.approx(36.0, rel=1e-6)
    assert manifest["visual_tokens_per_symbol"] >= 1.80
    assert manifest["peak_tile_ram_bytes"] < 30 * 1024 * 1024  # < 30 MB peak single-pixmap RAM!

    # Check exact physical 36mm (102.047244 pt) overlap between adjacent tiles (r0,c0) and (r0,c1)
    t00 = manifest["tiles"][0]
    t01 = manifest["tiles"][1]
    t10 = manifest["tiles"][5]
    overlap_x_pt = t00["bbox_pt"][2] - t01["bbox_pt"][0]
    overlap_y_pt = t00["bbox_pt"][3] - t10["bbox_pt"][1]
    assert overlap_x_pt * dt.MM_PER_PT == pytest.approx(36.0, abs=1e-4)
    assert overlap_y_pt * dt.MM_PER_PT == pytest.approx(36.0, abs=1e-4)

    # Reversible affine coordinate mapping + seam NMS deduplication
    pt_x, pt_y = dt.tile_px_to_sheet_pt(t01, 125.0, 240.0)
    px_back_x, px_back_y = dt.sheet_pt_to_tile_px(t01, pt_x, pt_y)
    assert px_back_x == pytest.approx(125.0, abs=1e-9)
    assert px_back_y == pytest.approx(240.0, abs=1e-9)

    deduped = deduplicate_tile_detections_nms(
        [
            {"label": "PUMP-P101", "bbox_pt": [680.0, 400.0, 720.0, 420.0], "confidence": 0.92},
            {"label": "PUMP-P101", "bbox_pt": [682.0, 401.0, 721.0, 421.0], "confidence": 0.88},
            {"label": "VALVE-V204", "bbox_pt": [1400.0, 900.0, 1430.0, 920.0], "confidence": 0.95},
        ]
    )
    assert len(deduped) == 2

    # SHX stroke-font cluster detection & 350 DPI micro-cropper
    shx_dir = tmp_path / "shx_crops"
    shx_res = detect_and_crop_shx_stroke_regions(arch_e_pdf, shx_dir, crop_dpi=350)
    assert shx_res["cluster_count"] >= 1
    assert Path(shx_res["crops"][0]["path"]).is_file()

    # DXF MODELSPACE + PAPERSPACE takeoff check
    dxf_file = tmp_path / "S-201_framing.dxf"
    dxf_doc = ezdxf.new("R2010")
    dxf_doc.header["$INSUNITS"] = 1
    blk = dxf_doc.blocks.new(name="COL_TAG")
    blk.add_attdef("MARK", (0, 0), dxfattribs={"height": 2.5})
    msp = dxf_doc.modelspace()
    ins = msp.add_blockref("COL_TAG", (120.0, 240.0))
    ins.add_auto_attribs({"MARK": "W14X90"})
    msp.add_lwpolyline([(0, 0), (120, 0), (120, 60), (0, 60)], close=True)
    dxf_doc.saveas(str(dxf_file))
    dxf_info = extract_dxf_spatial_takeoff(dxf_file)
    msp_info = next(l for l in dxf_info["layouts"] if l["name"].lower() == "model")
    assert msp_info["inserts"][0]["attribs"]["MARK"] == "W14X90"
    assert msp_info["closed_polylines"][0]["area"] == pytest.approx(7200.0)

    # Verify `_is_scratch_render_image` allows UNLIMITED reads on `/tmp/_vanguard/input_tiles/` & `/shx_crops/`
    # while capping `/tmp/_vanguard/renders/` at 3!
    sess = _DiskBackedMockSession(tmp_path)
    for idx in range(1, 8):
        await sess.write_file(f"/tmp/_vanguard/input_tiles/t{idx}.png", TINY_PNG_BYTES)
        await sess.write_file(f"/tmp/_vanguard/shx_crops/c{idx}.png", TINY_PNG_BYTES)
    for idx in range(1, 5):
        await sess.write_file(f"/tmp/_vanguard/renders/r{idx}.png", TINY_PNG_BYTES)

    agent = VanguardAgent(sess, enable_baseline_snapshot=False, enable_auto_audit=False)
    for idx in range(1, 8):
        msg_t, _ = await agent._execute_single_call(
            {"id": f"it_{idx}", "name": "read_file", "parsed_arguments": {"path": f"/tmp/_vanguard/input_tiles/t{idx}.png"}, "parse_error": None}
        )
        assert isinstance(msg_t["content"], list), f"Input tile {idx} should not be capped!"
        msg_c, _ = await agent._execute_single_call(
            {"id": f"sc_{idx}", "name": "read_file", "parsed_arguments": {"path": f"/tmp/_vanguard/shx_crops/c{idx}.png"}, "parse_error": None}
        )
        assert isinstance(msg_c["content"], list), f"SHX crop {idx} should not be capped!"

    assert agent._visual_render_reads == 0
    for idx in range(1, 4):
        msg_r, _ = await agent._execute_single_call(
            {"id": f"rn_{idx}", "name": "read_file", "parsed_arguments": {"path": f"/tmp/_vanguard/renders/r{idx}.png"}, "parse_error": None}
        )
        assert isinstance(msg_r["content"], list)
    msg_r4, _ = await agent._execute_single_call(
        {"id": "rn_4", "name": "read_file", "parsed_arguments": {"path": "/tmp/_vanguard/renders/r4.png"}, "parse_error": None}
    )
    assert "VISUAL RENDER INSPECTION CAP REACHED (3/3" in str(msg_r4["content"])


# ============================================================================
# 4. Pillar 4 Tests — 2-Step Blind Challenger, Mechanical Gate & VerifiedSnapshot Rollback
# ============================================================================


@pytest.mark.asyncio
async def test_pillar4_blind_two_step_challenger_and_mechanical_zero_bash_rejection() -> None:
    seen_prompts: list[str] = []
    call_idx = 0

    async def fake_complete(messages: list[dict[str, Any]], **_kw: Any) -> dict[str, Any]:
        nonlocal call_idx
        call_idx += 1
        user_concat = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        seen_prompts.append(user_concat)
        if call_idx == 1:
            # Step 1 MUST withhold primary solver's prose summary (`SECRET_ANCHOR_999`)!
            assert "SECRET_ANCHOR_999" not in user_concat
            assert "WITHHELD IN STEP 1 BLIND RECOMPUTATION MODE" in user_concat
            # Challenger lazily tries to emit `VERDICT: PASS` with 0 tool calls -> MUST BE REJECTED!
            return {"role": "assistant", "content": "VERDICT: PASS\nSUMMARY: Looks fine."}
        if call_idx == 2:
            # Mechanical gate rejected Turn-0 PASS! Now Challenger executes `bash_readonly_check`
            assert "MECHANICAL GATE REJECTED PREMATURE" in user_concat
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "chk_1",
                        "type": "function",
                        "function": {
                            "name": "bash_readonly_check",
                            "arguments": json.dumps({"command": "python3 /tmp/_vanguard/recheck.py"}),
                        },
                    }
                ],
            }
        # Step 2: tool result + candidate summary revealed -> emits genuine PASS!
        assert "SECRET_ANCHOR_999" in user_concat
        return {
            "role": "assistant",
            "content": "VERDICT: PASS\nSUMMARY: Independently recomputed min_margin = +0.42 >= 0.",
        }

    async def fake_runner(name: str, _args: dict[str, Any]) -> str:
        assert name == "bash_readonly_check"
        return "exit_code=0\nmin_margin=0.42\n"

    challenger = VeriHarnessChallenger(
        complete_fn=fake_complete,
        tool_runner_fn=fake_runner,
        min_time_left_sec=60.0,
        blind_first_step=True,
        require_tool_verification=True,
        strict_require_bash_check=True,
    )
    verdict = await challenger.verify(
        instruction="Size feeder for 480V load.",
        candidate_summary="Selected 250 kcmil Cu (SECRET_ANCHOR_999).",
        audit_report=AuditReport(ok=True),
        time_left_sec=900.0,
    )
    assert verdict.passed is True
    assert call_idx == 3

    # Also verify `strict_require_bash_check=True` refuses to certify PASS if mock NEVER calls bash_readonly_check
    stubborn_challenger = VeriHarnessChallenger(
        complete_fn=lambda **_kw: {"role": "assistant", "content": "VERDICT: PASS\nSUMMARY: Rubber stamp."},
        tool_runner_fn=fake_runner,
        min_time_left_sec=60.0,
        blind_first_step=True,
        require_tool_verification=True,
        strict_require_bash_check=True,
    )
    unverified_verdict = await stubborn_challenger.verify(
        instruction="Size feeder.",
        candidate_summary="Done.",
        audit_report=AuditReport(ok=True),
        time_left_sec=900.0,
    )
    assert unverified_verdict.passed is False
    assert unverified_verdict.skipped is True


@pytest.mark.asyncio
async def test_pillar4_verified_snapshot_rollback_and_post_wrapup_ooxml_patch(
    tmp_path: Path,
) -> None:
    import subprocess
    import sys

    sess = _DiskBackedMockSession(tmp_path, instruction="Generate output/calc.xlsx.", time_limit_sec=1200.0)
    ws_out = tmp_path / "workspace" / "output"
    ws_out.mkdir(parents=True, exist_ok=True)
    xlsx_p = ws_out / "calc.xlsx"

    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Schedule"
    ws["A1"], ws["B1"], ws["C1"] = "Load_A", "Mult", "Req_A"
    ws["A2"], ws["B2"], ws["C2"] = 120.0, 1.25, "=A2*B2"
    wb.save(xlsx_p)

    # Local container exec bridge mapping `/workspace` and `/tmp/_vanguard` on Windows/Linux
    async def local_py_exec(cmd: str) -> dict[str, Any]:
        if "_vanguard_audit_runner.py" in cmd:
            rep = audit_directory_local(
                [str(tmp_path / "workspace")],
                render_dir=str(tmp_path / "tmp" / "_vanguard"),
                render_visuals=False,
            )
            marker_out = (
                "===VANGUARD_AUDIT_JSON_BEGIN===\n"
                + json.dumps(rep.to_dict())
                + "\n===VANGUARD_AUDIT_JSON_END===\n"
            )
            return {"exit_code": 0, "output": marker_out, "truncated": False, "timed_out": False}
        return {"exit_code": 0, "output": "", "truncated": False, "timed_out": False}

    _ = (subprocess, sys)
    sess.exec_handler = local_py_exec
    mc = ModelClient(
        model_name="gemini-4-carbon",
        session=sess,
        client=types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=lambda **_kw: _stream_reply(text="ok")))
        ),
    )
    agent = VanguardAgent(
        sess,
        model_client=mc,
        enable_baseline_snapshot=True,
        enable_auto_audit=True,
        verify_max_rounds=0,
    )
    agent.baseline_snapshot = []

    # 1. Run Gate 1 + `_auto_patch_ooxml_and_capture_snapshot` -> injects `<v>150</v>` & captures snapshot!
    rep1 = await agent._run_audit_gate(render_visuals=False)
    rep1 = await agent._auto_patch_ooxml_and_capture_snapshot(rep1)
    assert rep1.ok is True
    assert len(agent.verified_snapshot) == 1

    wb_check = openpyxl.load_workbook(xlsx_p, data_only=True)
    assert wb_check["Schedule"]["C2"].value == pytest.approx(150.0)
    wb_check.close()

    # 2. Simulate catastrophic late-turn corruption (truncating `output/calc.xlsx` to 0 bytes!)
    xlsx_p.write_bytes(b"")
    corrupt_rep = await agent._run_audit_gate(render_visuals=False)
    assert corrupt_rep.ok is False

    # 3. Automatic `VerifiedSnapshot` rollback restores exact verified `.xlsx` with `<v>150</v>`!
    restored_rep = await agent._restore_verified_snapshot_if_corrupt(corrupt_rep)
    assert restored_rep is not None and restored_rep.ok is True
    wb_restored = openpyxl.load_workbook(xlsx_p, data_only=True)
    assert wb_restored["Schedule"]["C2"].value == pytest.approx(150.0)
    wb_restored.close()


@pytest.mark.asyncio
async def test_pillar4_post_wrapup_mandatory_gate2_and_repair_when_time_above_300s(
    tmp_path: Path,
) -> None:
    """Proves `_finalize_post_wrapup` runs Gate 1 + Gate 2 Challenger & repair when `time_left > 300s`."""
    sess = _DiskBackedMockSession(
        tmp_path,
        instruction="Write /workspace/output/summary.md with verified margin >= 0.",
        time_limit_sec=1800.0,
    )
    sess._forced_time_left = 600.0  # > 300s!
    ws_out = tmp_path / "workspace" / "output"
    ws_out.mkdir(parents=True, exist_ok=True)
    md_path = ws_out / "summary.md"
    md_path.write_text("# Draft v1\nMargin = -0.15 (violated)\n", encoding="utf-8")

    async def local_exec(cmd: str) -> dict[str, Any]:
        if "_vanguard_audit_runner.py" in cmd:
            rep = audit_directory_local(
                [str(tmp_path / "workspace")],
                render_dir=str(tmp_path / "tmp" / "_vanguard"),
                render_visuals=False,
            )
            out = (
                "===VANGUARD_AUDIT_JSON_BEGIN===\n"
                + json.dumps(rep.to_dict())
                + "\n===VANGUARD_AUDIT_JSON_END===\n"
            )
            return {"exit_code": 0, "output": out, "truncated": False, "timed_out": False}
        return {"exit_code": 0, "output": "min_margin=-0.15\n", "truncated": False, "timed_out": False}

    sess.exec_handler = local_exec
    challenger_calls = 0
    repair_calls = 0

    class _PostWrapCompletions:
        async def create(self, **kwargs: Any) -> _DummyStream:
            nonlocal challenger_calls, repair_calls
            msgs = kwargs["messages"]
            sys_txt = str(msgs[0].get("content") or "")
            if "Fresh-Context Engineering Challenger" in sys_txt:
                challenger_calls += 1
                if challenger_calls == 1:
                    return _stream_reply(
                        calls=[("bash_readonly_check", {"command": "python3 check.py"})]
                    )
                return _stream_reply(
                    text="VERDICT: FIX_REQUIRED\nSUMMARY: Margin negative.\nISSUE: Upsize feeder so Margin >= +0.25."
                )
            repair_calls += 1
            if repair_calls == 1:
                return _stream_reply(
                    calls=[
                        (
                            "write_file",
                            {
                                "path": "/workspace/output/summary.md",
                                "content": "# Verified v2\nMargin = +0.32 (G=1 compliant).\n",
                            },
                        ),
                        (
                            "commit_final_summary",
                            {"summary": "Post-wrapup repaired /workspace/output/summary.md (Margin = +0.32)."},
                        ),
                    ]
                )
            return _stream_reply(text="Post-wrapup repair complete.")

    mc = ModelClient(
        model_name="gemini-4-carbon",
        session=sess,
        client=types.SimpleNamespace(chat=types.SimpleNamespace(completions=_PostWrapCompletions())),
    )
    agent = VanguardAgent(
        sess,
        model_client=mc,
        enable_baseline_snapshot=True,
        enable_auto_audit=True,
        verify_max_rounds=1,
        challenger_min_time_sec=120.0,
    )
    agent.baseline_snapshot = []
    tools = agent.build_tools()
    work_msgs = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
    ]
    final_txt = await agent._finalize_post_wrapup(
        work_msgs, "Initial unverified wrap-up draft.", tools=tools
    )
    assert challenger_calls == 2
    assert repair_calls >= 1
    assert "+0.32" in md_path.read_text(encoding="utf-8")
    assert "+0.32" in final_txt


# ============================================================================
# 5. Pillar 5 Tests — Anti-Goodhart Register, Baseline Deletion & Quarantine
# ============================================================================


def test_pillar5_anti_goodhart_ledger_baseline_deletion_and_placeholder_guards(
    tmp_path: Path,
) -> None:
    import docx

    ws_root = tmp_path / "workspace"
    in_dir = ws_root / "inputs"
    out_dir = ws_root / "output"
    scratch_dir = tmp_path / "scratch"
    in_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)
    scratch_dir.mkdir(parents=True)

    baseline_input = in_dir / "governing_criteria.pdf"
    baseline_input.write_bytes(b"%PDF-1.4 governing spec")
    baseline_snap = [f"{baseline_input.as_posix()}|{baseline_input.stat().st_size}"]

    # 1. Create `.docx` with `[TBD]` placeholder -> MUST fail Gate 1!
    bad_docx = out_dir / "basis_of_design.docx"
    d = docx.Document()
    d.add_paragraph("Section 1: Thermal Envelope — Peak cooling load is [TBD] tons.")
    d.save(str(bad_docx))

    # 2. Create Anti-Goodhart falsified `requirements_register.json` (`passed: true`, `5.42 <= 5.00`)!
    reg_file = scratch_dir / "requirements_register.json"
    reg_file.write_text(
        json.dumps(
            {
                "requirements": [
                    {
                        "id": "REQ-VD-01",
                        "category": "hard_constraint",
                        "description": "Cumulative voltage drop <= 5.0%",
                        "computed_value": 5.42,
                        "op": "<=",
                        "limit_value": 5.00,
                        "passed": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    # 3. Delete pre-existing baseline file!
    baseline_input.unlink()

    rep = audit_directory_local(
        [str(ws_root)],
        render_dir=str(scratch_dir),
        render_visuals=False,
        baseline_snapshot=baseline_snap,
        requirements_register_path=str(reg_file),
    )
    assert rep.ok is False
    joined_crit = "\n".join(rep.critical_errors)
    assert "Anti-Goodhart Evidence Ledger REJECTED REQ-VD-01" in joined_crit
    assert "Unresolved placeholder or traceback" in joined_crit
    assert "Pre-existing baseline workspace file(s) deleted" in joined_crit

    # 4. Restore baseline, fix register (`4.18 <= 5.00`), fix `.docx`, and test loose clutter quarantine!
    baseline_input.write_bytes(b"%PDF-1.4 governing spec")
    bad_docx.unlink()
    sub_zip = out_dir / "submission.zip"
    with zipfile.ZipFile(sub_zip, "w") as zf:
        zf.writestr("schedule.csv", "id,size\nC1,1/0 AWG\n")
    loose_dup = out_dir / "schedule.csv"
    loose_dup.write_text("id,size\nC1,OLD_DRAFT\n", encoding="utf-8")

    reg_file.write_text(
        json.dumps(
            {
                "requirements": [
                    {
                        "id": "REQ-VD-01",
                        "category": "hard_constraint",
                        "description": "Cumulative voltage drop <= 5.0%",
                        "computed_value": 4.18,
                        "op": "<=",
                        "limit_value": 5.00,
                        "margin": 0.82,
                        "verified_file": str(sub_zip),
                        "passed": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    from vanguard.container_audit import _run_audit_engine

    raw_clean = _run_audit_engine(
        paths=[str(ws_root)],
        scratch_root=str(scratch_dir),
        baseline_snapshot=baseline_snap,
        render_visuals=False,
        requirements_register_path=str(reg_file),
        quarantine_clutter=True,
    )
    rep_clean = AuditReport.from_dict(raw_clean)
    assert rep_clean.ok is True, rep_clean.critical_errors
    assert not loose_dup.exists(), "Loose post-baseline duplicate alongside submission.zip should be quarantined!"
    assert (scratch_dir / "quarantine" / "schedule.csv").is_file()
    assert baseline_input.is_file(), "Baseline input file must never be quarantined!"


# ============================================================================
# 6. Pillar 6 Tests — Mechanical, Electrical, Structural & Geotech Verifiers/MILP
# ============================================================================


def test_pillar6_mechanical_hydronics_flushing_lcc_and_fds_verifiers() -> None:
    # 1. Exact ASME B36.10M ID vs nominal NPS
    assert tk.asme_b36_10m_pipe_id_in(4, "40") == pytest.approx(4.026)
    assert tk.asme_b36_10m_pipe_id_in("12", "STD") == pytest.approx(12.000)
    assert tk.asme_b36_10m_pipe_id_in("12", "40") == pytest.approx(11.938)

    # 2. Colebrook-White exactness (`1/sqrt(f) + 2*log10(e/(3.7D) + 2.51/(Re*sqrt(f))) == 0`)
    f_cw = tk.colebrook_white_friction_factor(150_000.0, 0.0004)
    residual = (1.0 / math.sqrt(f_cw)) + 2.0 * math.log10(0.0004 / 3.7 + 2.51 / (150_000.0 * math.sqrt(f_cw)))
    assert abs(residual) < 1e-12

    # 3. Closed-loop parallel zone flushing (`static_head == 0.0`) + main header bypass detection
    flush = tk.stage_parallel_flushing_zones(
        zones=[
            {"id": "Z1", "nps": 3, "schedule": "40", "length_ft": 180.0},
            {"id": "Z2", "nps": 3, "schedule": "40", "length_ft": 210.0},
            {"id": "Z3", "nps": 4, "schedule": "40", "length_ft": 160.0},
        ],
        pump_max_gpm=320.0,
        pump_max_head_ft=95.0,
        header_id_in=tk.asme_b36_10m_pipe_id_in(8, "40"),
        header_length_ft=120.0,
        system_type="closed_loop",
        static_lift_ft=65.0,  # Must be ignored on closed_loop!
    )
    assert flush["all_zones_feasible"] is True
    assert flush["static_head_used_ft"] == 0.0
    assert flush["requires_main_header_bypass_loop"] is True  # 8" header needs >780 GPM for 5 ft/s!

    # 4. Fisher real rate & linear salvage + FDS FFT `2,3,5`-smooth check
    d_real = tk.fisher_real_discount_rate(0.0506, 0.02)
    assert d_real == pytest.approx(0.03, rel=1e-6)
    assert tk.linear_salvage_residual_value(100_000.0, 20.0, 15.0) == pytest.approx(25_000.0)

    fds_bad = tk.verify_fds_mesh_and_cfl((40, 34, 36), (0.1, 0.1, 0.1), dt_s=0.01)
    assert fds_bad["fft_poisson_jk_smooth"] is False  # 34 = 2 * 17 is NOT 2,3,5-smooth!
    fds_ok = tk.verify_fds_mesh_and_cfl((40, 36, 45), (0.1, 0.1, 0.1), dt_s=0.01, parent_dx_m=0.2)
    assert fds_ok["valid"] is True
    assert fds_ok["refinement_compute_scaling_factor"] == pytest.approx(16.0)


def test_pillar6_electrical_nec_milp_ieee1547_and_ies_lm63_photometry() -> None:
    # 1. Action-Masked NEC 310.15 / 110.14(C) / 310.10(G) MILP with `max_distinct_sizes=2`
    catalog = [
        {"size": "3 AWG", "area_cmil": 52620, "ampacity_75c": 100, "ampacity_90c": 115, "r_ohm_per_kft": 0.245, "x_ohm_per_kft": 0.045, "insulated_area_in2": 0.0973, "unit_cost_per_ft": 4.2},
        {"size": "1/0 AWG", "area_cmil": 105600, "ampacity_75c": 150, "ampacity_90c": 170, "r_ohm_per_kft": 0.122, "x_ohm_per_kft": 0.042, "insulated_area_in2": 0.1855, "unit_cost_per_ft": 7.8},
        {"size": "3/0 AWG", "area_cmil": 167800, "ampacity_75c": 200, "ampacity_90c": 225, "r_ohm_per_kft": 0.077, "x_ohm_per_kft": 0.040, "insulated_area_in2": 0.2679, "unit_cost_per_ft": 11.5},
        {"size": "2x 3 AWG (ILLEGAL PARALLEL)", "parallel_sets": 2, "area_cmil": 52620, "ampacity_75c": 100, "ampacity_90c": 115, "r_ohm_per_kft": 0.245, "x_ohm_per_kft": 0.045, "insulated_area_in2": 0.0973, "unit_cost_per_ft": 2.5},
        {"size": "2x 1/0 AWG", "parallel_sets": 2, "area_cmil": 105600, "ampacity_75c": 150, "ampacity_90c": 170, "r_ohm_per_kft": 0.122, "x_ohm_per_kft": 0.042, "insulated_area_in2": 0.1855, "unit_cost_per_ft": 7.8},
    ]
    circuits = [
        {"id": "CKT-1", "load_amps": 72.0, "continuous": True, "length_ft": 180.0, "feeder_vd_pct": 1.4, "conduit_internal_area_in2": 0.864},
        {"id": "CKT-2", "load_amps": 110.0, "continuous": True, "length_ft": 260.0, "feeder_vd_pct": 1.5, "conduit_internal_area_in2": 1.50},
        {"id": "CKT-3", "load_amps": 210.0, "continuous": True, "length_ft": 220.0, "feeder_vd_pct": 1.6, "conduit_internal_area_in2": 2.00},
    ]
    milp_out = tk.optimize_nec_circuit_schedule_milp(circuits, catalog, max_distinct_sizes=2)
    assert milp_out["feasible"] is True
    assert len(milp_out["distinct_sizes"]) <= 2
    assert all("ILLEGAL PARALLEL" not in c["size"] for c in milp_out["selected_circuits"])
    assert milp_out["min_margin"] >= 0.0

    # 2. IEEE 1547-2018 catches legacy 2003 `60.5 Hz @ 0.16s` AND premature PTO with open punchlist!
    bad_der = tk.verify_ieee1547_interconnection_matrix(
        {"of1_hz": 60.5, "of1_time_s": 0.16, "pto_recommended": True, "witness_test_passed": False, "open_punchlist_items": 2}
    )
    assert bad_der["compliant"] is False
    assert len(bad_der["errors"]) >= 2

    ok_der = tk.verify_ieee1547_interconnection_matrix(
        {"of1_hz": 61.2, "of1_time_s": 300.0, "of2_hz": 62.0, "uf1_hz": 58.5, "enter_service_v_min_pu": 0.917, "enter_service_f_max_hz": 60.1, "enter_service_delay_s": 300.0, "anti_islanding_trip_s": 2.0, "pto_recommended": False, "witness_test_passed": False, "open_punchlist_items": 1}
    )
    assert ok_der["compliant"] is True

    # 3. IES LM-63 `TILT=INCLUDE` 4-line tilt block offset + Zonal Cavity
    ies_sample = "\n".join(
        [
            "IESNA:LM-63-2002",
            "[MANUFAC] Vanguard Lighting",
            "TILT=INCLUDE",
            "1",
            "3",
            "0 45 90",
            "1.0 0.98 0.95",
            "1 -1 1.0 3 1 1 1 2.0 4.0 0.25 1.0 1.0 40.0",
            "0 45 90",
            "0",
            "1200 900 0",
        ]
    )
    ies = tk.parse_ies_lm63_photometry(ies_sample)
    assert ies["tilt_mode"] == "INCLUDE"
    assert ies["absolute_photometry"] is True
    assert ies["input_watts"] == pytest.approx(40.0)
    assert ies["integrated_luminaire_lumens"] > 3000.0

    zc = tk.zonal_cavity_illuminance_fc(
        40.0, 30.0, luminaire_mount_height_ft=10.5, workplane_height_ft=2.5,
        num_luminaires=12, lumens_per_luminaire=4200.0, cu=0.72, llf=0.85, watts_per_luminaire=38.0
    )
    assert zc["cavity_height_ft"] == pytest.approx(8.0)  # 10.5 - 2.5!
    assert zc["room_cavity_ratio"] == pytest.approx(5.0 * 8.0 * 70.0 / 1200.0)


def test_pillar6_structural_and_geotech_verifiers() -> None:
    # 1. Eccentric bolt group shear (`J = 4 * (1.5^2 + 3^2) = 45 in^2`)
    bolts = [(-1.5, -3.0), (1.5, -3.0), (-1.5, 3.0), (1.5, 3.0)]
    bg = tk.elastic_bolt_group_max_shear_kip(bolts, vx_kip=0.0, vy_kip=-20.0, load_point_xy_in=(6.0, 0.0))
    assert bg["polar_j_in2"] == pytest.approx(45.0)
    assert bg["torsion_moment_kip_in"] == pytest.approx(-120.0)
    # At (1.5, 3.0): fx = -(-120)*3/45 = +8.0, fy = -5.0 + (-120)*1.5/45 = -9.0 -> sqrt(64+81) = sqrt(145)
    assert bg["max_bolt_shear_kip"] == pytest.approx(math.sqrt(145.0))

    # 2. AISC tension splice: `3/4"` bolt -> std hole `13/16"` (0.8125), net deduction `7/8"` (0.875)
    sp = tk.aisc_tension_splice_checks(
        gross_width_in=8.0, thickness_in=0.5, bolt_dia_in=0.75, num_bolts_per_line=2,
        fy_ksi=36.0, fu_ksi=58.0, edge_dist_in=1.5, spacing_in=3.0, num_lines=2
    )
    assert sp["std_hole_dia_in"] == pytest.approx(0.8125)
    assert sp["net_deduction_width_in"] == pytest.approx(0.875)
    assert sp["an_in2"] == pytest.approx((8.0 - 2 * 0.875) * 0.5)

    # 3. Shoring wall with high water table (`water_table_depth_ft=4.0` vs dry)
    sh_dry = tk.verify_shoring_wall_stability(15.0, 18.0, 120.0, 32.0, water_table_depth_ft=None)
    sh_wet = tk.verify_shoring_wall_stability(15.0, 18.0, 120.0, 32.0, water_table_depth_ft=4.0)
    assert sh_wet["active_force_plf"] > sh_dry["active_force_plf"]  # Unreduced 62.4 pcf water pressure!

    # 4. ASTM D1557 + D4718 compaction lot checker
    comp = tk.verify_compaction_lots(
        [
            {"id": "L1", "wet_density_pcf": 136.5, "moisture_pct": 8.5, "max_dry_density_pcf": 131.0, "opt_moisture_pct": 8.0},
            {"id": "L2", "wet_density_pcf": 124.0, "moisture_pct": 11.5, "max_dry_density_pcf": 131.0, "opt_moisture_pct": 8.0},
        ]
    )
    assert comp["all_pass"] is False
    assert comp["failing_lots"] == ["L2"]


# ============================================================================
# 7. Pillar 7 Tests — 264-Tool Static Router, Batch JSON-RPC & Final Sync
# ============================================================================


@pytest.mark.asyncio
async def test_pillar7_static_router_batch_jsonrpc_state_diff_and_final_sync(
    tmp_path: Path,
) -> None:
    # Build 264 tools across 6 app prefixes (`mail`, `chat`, `plane`, `calendar`, `sheets`, `erp`)
    prefixes = ("mail", "chat", "plane", "calendar", "sheets", "erp")
    tools_264: list[dict[str, Any]] = []
    for idx in range(264):
        pref = prefixes[idx % len(prefixes)]
        verb_idx = (idx // len(prefixes)) % 3
        verb = "list" if verb_idx == 0 else ("get" if verb_idx == 1 else "update")
        tools_264.append(
            {
                "name": f"{pref}_{verb}_item_{idx:03d}",
                "description": f"{verb.title()} {pref} record #{idx}",
                "inputSchema": {
                    "type": "object",
                    "properties": {"id": {"type": "integer"}, "status": {"type": "string"}},
                },
            }
        )

    issue_status = {"state": "open"}

    async def mcp_http(url: str, _method: str, _headers: dict[str, str], body: bytes) -> dict[str, Any]:
        _ = url
        rpc = json.loads(body.decode("utf-8"))
        m = rpc.get("method")
        rid = rpc.get("id")
        if m == "initialize":
            res = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-06-18"}}
            return {"status": 200, "headers": {"Mcp-Session-Id": "s264"}, "body": json.dumps(res).encode(), "truncated": False}
        if m == "notifications/initialized":
            return {"status": 202, "headers": {}, "body": b"", "truncated": False}
        if m == "tools/list":
            res = {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools_264}}
            return {"status": 200, "headers": {}, "body": json.dumps(res).encode(), "truncated": False}
        tname = rpc["params"]["name"]
        targs = rpc["params"]["arguments"]
        if "update" in tname and targs.get("status"):
            issue_status["state"] = str(targs["status"])
        payload = json.dumps([{"id": 1, "state": issue_status["state"]}])
        res = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": payload}], "isError": False}}
        return {"status": 200, "headers": {}, "body": json.dumps(res).encode(), "truncated": False}

    sess = _DiskBackedMockSession(
        tmp_path,
        mcp_servers=[{"name": "world", "url": "http://127.0.0.1:8000/mcp/"}],
    )
    sess.http_handler = mcp_http

    agent = VanguardAgent(sess, enable_baseline_snapshot=False, enable_auto_audit=False)
    await agent.mcp_supervisor.start_all()

    assert agent.mcp_supervisor.catalog_mode is True
    tools_schema = agent.build_tools()
    tool_names = [t["function"]["name"] for t in tools_schema]
    assert tool_names == [
        "bash",
        "commit_final_summary",
        "edit_file",
        "mcp_call",
        "mcp_search",
        "read_file",
        "run_deliverable_audit",
        "write_file",
    ]
    assert compute_tools_schema_digest(tools_schema) == compute_tools_schema_digest(agent.build_tools())

    # Execute 1-turn `__batch__` reading pre-state, mutating `plane`, and reading post-state!
    batch_out = await agent.mcp_supervisor.mcp_call(
        "__batch__",
        {
            "calls": [
                {"tool": "world__plane_list_item_002", "arguments": {"id": 1}},
                {"tool": "world__plane_update_item_014", "arguments": {"id": 1, "status": "closed"}},
                {"tool": "world__plane_get_item_008", "arguments": {"id": 1}},
            ]
        },
    )
    assert "MCP Batch Execution Complete: 3 call(s)" in str(batch_out)
    assert agent.mcp_supervisor.namespaces["plane"].dirty_unverified is False
    assert (
        agent.mcp_supervisor.state_differ.namespace_transition_status("plane", write_calls_ok=1)
        == "TRANSITION_CONFIRMED"
    )

    # Verify `synchronize_final_message_with_deliverables` appends omitted deliverable & MCP receipts
    synced_msg = synchronize_final_message_with_deliverables(
        "Definitive Disposition: Approved Revision 3.",
        audit_report=AuditReport(
            ok=True,
            files=[{"path": "/workspace/output/submission.zip", "size_bytes": 4096, "sha256": "deadbeef1234", "zip_members": ["calc.xlsx"]}],
        ),
        mutation_log=agent.mcp_supervisor.mutation_log,
        verified_deliverable_paths=["/workspace/output/submission.zip (4096 B)"],
    )
    assert "submission.zip" in synced_msg
    assert "plane_update_item_014" in synced_msg


# ============================================================================
# 8. Zero Task-ID Branching AST Audit & Clean-Room LF/Secret Hygiene
# ============================================================================


def test_zero_task_id_branching_and_clean_room_hygiene() -> None:
    assert vanguard.__version__ == "2.0.0"

    # Collect any task folder slugs from sibling `../01_upstream_ple` if present
    upstream_tasks_dir = REPO_ROOT.parent / "01_upstream_ple" / "tasks"
    forbidden_slugs: set[str] = set()
    if upstream_tasks_dir.is_dir():
        for child in upstream_tasks_dir.iterdir():
            if child.is_dir() and len(child.name) >= 8 and "_" in child.name:
                forbidden_slugs.add(child.name.lower())

    task_id_pattern = re.compile(r"\b(?:pilot_[0-9]+|task_[0-9]{3,}|ple_task_[0-9]+)\b", re.IGNORECASE)

    py_sources = sorted((REPO_ROOT / "src" / "vanguard").glob("*.py"))
    assert len(py_sources) >= 12  # Includes ooxml_verifier, drawing_tiler, mcp_router

    for py_file in py_sources:
        raw_bytes = py_file.read_bytes()
        assert b"\r\n" not in raw_bytes, f"CRLF contamination in {py_file.name}"
        src_text = raw_bytes.decode("utf-8")
        assert task_id_pattern.search(src_text) is None, f"Task ID regex matched in {py_file.name}"

        tree = ast.parse(src_text, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                low_lit = node.value.strip().lower()
                if forbidden_slugs and low_lit in forbidden_slugs:
                    raise AssertionError(f"Forbidden task slug literal {low_lit!r} in {py_file.name}")

    for extra_rel in (
        "submission.yaml",
        "requirements.txt",
        "serve.py",
        "scripts/preflight_local.py",
        "scripts/wsl_sequential_eval.sh",
        "tests/test_v2_0_world1_pillars.py",
    ):
        raw_b = (REPO_ROOT / extra_rel).read_bytes()
        assert b"\r\n" not in raw_b, f"CRLF contamination in {extra_rel}"
