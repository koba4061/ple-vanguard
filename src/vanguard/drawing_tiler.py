# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Vector-First Takeoff, Streaming Physical-Overlap High-DPI Tiler & SHX Cropper.

Implements Pillar 3 of PLE-Vanguard v2.0:
1. Vector-First CAD/PDF Takeoff: extracts vector text spans with bounding boxes,
   title-block revision tables, and DXF `MODELSPACE`/`PAPERSPACE` block attributes
   (`INSERT`+`ATTRIB`, `DIMENSION`, `LWPOLYLINE`) before touching pixels.
2. Streaming `5x4` Physical `36mm` Overlap High-DPI Tiler: renders one tile at a
   time via `pymupdf` `clip=Rect(...)` into `/tmp/_vanguard/input_tiles/` so peak
   RAM stays `< 25 MB` (safe inside 4 GB containers) while achieving `>= 1.80`
   visual tokens per `3.0 mm` symbol and exact `36.0 mm` (`102.05 pt`) seam overlap.
3. Affine Tile-to-Sheet Coordinate Mapper & Spatial NMS Deduplicator: maps tile
   pixel detections back to global sheet coordinates (`pt` & `mm`) and merges
   duplicate callouts across `36 mm` overlap borders.
4. AutoCAD SHX Vector-Stroke Detector & `350 DPI` Micro-Cropper: detects regions
   of short vector stroke polylines lacking TrueType `get_text()` characters and
   exports crisp micro-crops into `/tmp/_vanguard/shx_crops/`.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Any, Sequence

PT_PER_INCH: float = 72.0
MM_PER_INCH: float = 25.4
PT_PER_MM: float = PT_PER_INCH / MM_PER_INCH  # 2.834645669291339
MM_PER_PT: float = MM_PER_INCH / PT_PER_INCH  # 0.3527777777777778

DEFAULT_GRID_COLS: int = 5
DEFAULT_GRID_ROWS: int = 4
DEFAULT_OVERLAP_MM: float = 36.0
DEFAULT_MIN_SYMBOL_MM: float = 3.0
DEFAULT_PATCH_SIZE_PX: int = 14


def _load_pymupdf() -> Any:
    """Import `pymupdf` cleanly (avoiding deprecated `import fitz` warning)."""
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError:
        import fitz  # type: ignore

        return fitz


@dataclass(frozen=True)
class TileSpec:
    """Exact geometry and affine transform metadata for one streaming drawing tile."""

    tile_id: str
    row: int
    col: int
    x0_pt: float
    y0_pt: float
    x1_pt: float
    y1_pt: float
    dpi: int
    width_px: int
    height_px: int
    overlap_x_mm: float
    overlap_y_mm: float
    visual_tokens_per_symbol: float

    def to_dict(self) -> dict[str, Any]:
        scale_pt_per_px = PT_PER_INCH / float(self.dpi)
        return {
            "tile_id": self.tile_id,
            "row": self.row,
            "col": self.col,
            "bbox_pt": [self.x0_pt, self.y0_pt, self.x1_pt, self.y1_pt],
            "bbox_mm": [
                self.x0_pt * MM_PER_PT,
                self.y0_pt * MM_PER_PT,
                self.x1_pt * MM_PER_PT,
                self.y1_pt * MM_PER_PT,
            ],
            "dpi": self.dpi,
            "width_px": self.width_px,
            "height_px": self.height_px,
            "overlap_x_mm": self.overlap_x_mm,
            "overlap_y_mm": self.overlap_y_mm,
            "visual_tokens_per_symbol": self.visual_tokens_per_symbol,
            "affine_px_to_sheet_pt": {
                "tx_pt": self.x0_pt,
                "ty_pt": self.y0_pt,
                "scale_x_pt_per_px": scale_pt_per_px,
                "scale_y_pt_per_px": scale_pt_per_px,
            },
        }


def compute_streaming_tile_grid(
    page_width_pt: float,
    page_height_pt: float,
    *,
    cols: int = DEFAULT_GRID_COLS,
    rows: int = DEFAULT_GRID_ROWS,
    overlap_mm: float = DEFAULT_OVERLAP_MM,
    min_symbol_mm: float = DEFAULT_MIN_SYMBOL_MM,
    target_dpi: int | None = None,
    max_tile_edge_px: int = 2600,
    patch_size_px: int = DEFAULT_PATCH_SIZE_PX,
) -> list[TileSpec]:
    """Compute a `cols x rows` physical-overlap tile grid covering `[0, W] x [0, H]`.

    For `cols > 1` and physical overlap `O_pt = overlap_mm * PT_PER_MM`:
        tile_w = (W + (cols - 1) * O_pt) / cols
        stride_x = tile_w - O_pt
    guaranteeing every adjacent pair overlaps by exact `overlap_mm` (`36.0 mm`)
    while tile `0` starts at `0` and tile `cols - 1` ends at exact `W`.
    """
    if page_width_pt <= 0 or page_height_pt <= 0:
        raise ValueError(f"Page dimensions must be positive, got {(page_width_pt, page_height_pt)}")
    c_cnt = max(1, int(cols))
    r_cnt = max(1, int(rows))
    req_ov_pt = max(0.0, float(overlap_mm)) * PT_PER_MM

    ox_pt = min(req_ov_pt, 0.40 * page_width_pt) if c_cnt > 1 else 0.0
    oy_pt = min(req_ov_pt, 0.40 * page_height_pt) if r_cnt > 1 else 0.0

    tile_w_pt = (page_width_pt + (c_cnt - 1) * ox_pt) / c_cnt if c_cnt > 1 else page_width_pt
    tile_h_pt = (page_height_pt + (r_cnt - 1) * oy_pt) / r_cnt if r_cnt > 1 else page_height_pt
    stride_x = tile_w_pt - ox_pt if c_cnt > 1 else 0.0
    stride_y = tile_h_pt - oy_pt if r_cnt > 1 else 0.0

    sym_in = max(0.5, float(min_symbol_mm)) / MM_PER_INCH
    # Ensure >= 1.80 2D vision patch tokens per `min_symbol_mm` callout character/symbol
    min_dpi_for_tokens = int(math.ceil((patch_size_px * math.sqrt(1.85)) / sym_in))
    if target_dpi is not None:
        dpi = max(72, int(target_dpi))
    else:
        max_tile_in = max(tile_w_pt, tile_h_pt) / PT_PER_INCH
        dpi_cap = int(max_tile_edge_px / max(0.1, max_tile_in))
        dpi = max(min_dpi_for_tokens, min(220, max(165, dpi_cap)))

    sym_px = sym_in * float(dpi)
    vis_tokens_per_sym = (sym_px / float(patch_size_px)) ** 2

    tiles: list[TileSpec] = []
    for r in range(r_cnt):
        y0 = r * stride_y
        y1 = page_height_pt if r == r_cnt - 1 else (y0 + tile_h_pt)
        for c in range(c_cnt):
            x0 = c * stride_x
            x1 = page_width_pt if c == c_cnt - 1 else (x0 + tile_w_pt)
            w_px = max(1, int(round(((x1 - x0) / PT_PER_INCH) * dpi)))
            h_px = max(1, int(round(((y1 - y0) / PT_PER_INCH) * dpi)))
            tiles.append(
                TileSpec(
                    tile_id=f"r{r:02d}_c{c:02d}",
                    row=r,
                    col=c,
                    x0_pt=x0,
                    y0_pt=y0,
                    x1_pt=x1,
                    y1_pt=y1,
                    dpi=dpi,
                    width_px=w_px,
                    height_px=h_px,
                    overlap_x_mm=ox_pt * MM_PER_PT,
                    overlap_y_mm=oy_pt * MM_PER_PT,
                    visual_tokens_per_symbol=vis_tokens_per_sym,
                )
            )
    return tiles


def tile_px_to_sheet_pt(
    tile: TileSpec | dict[str, Any],
    px_x: float,
    px_y: float,
) -> tuple[float, float]:
    """Map pixel coordinates `(px_x, px_y)` inside `tile` to global sheet `(pt_x, pt_y)`."""
    if isinstance(tile, TileSpec):
        x0, y0, dpi = tile.x0_pt, tile.y0_pt, tile.dpi
    else:
        bbox = tile["bbox_pt"]
        x0, y0 = float(bbox[0]), float(bbox[1])
        dpi = int(tile["dpi"])
    scale = PT_PER_INCH / float(dpi)
    return (x0 + float(px_x) * scale, y0 + float(px_y) * scale)


def sheet_pt_to_tile_px(
    tile: TileSpec | dict[str, Any],
    pt_x: float,
    pt_y: float,
) -> tuple[float, float]:
    """Inverse affine transform from global sheet `(pt_x, pt_y)` to local tile pixels."""
    if isinstance(tile, TileSpec):
        x0, y0, dpi = tile.x0_pt, tile.y0_pt, tile.dpi
    else:
        bbox = tile["bbox_pt"]
        x0, y0 = float(bbox[0]), float(bbox[1])
        dpi = int(tile["dpi"])
    scale = float(dpi) / PT_PER_INCH
    return ((float(pt_x) - x0) * scale, (float(pt_y) - y0) * scale)


def _bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix0 = max(float(a[0]), float(b[0]))
    iy0 = max(float(a[1]), float(b[1]))
    ix1 = min(float(a[2]), float(b[2]))
    iy1 = min(float(a[3]), float(b[3]))
    iw = max(0.0, ix1 - ix0)
    ih = max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, float(a[2]) - float(a[0])) * max(0.0, float(a[3]) - float(a[1]))
    area_b = max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))
    denom = area_a + area_b - inter
    return inter / denom if denom > 0.0 else 0.0


def deduplicate_tile_detections_nms(
    detections: Sequence[dict[str, Any]],
    *,
    iou_threshold: float = 0.40,
    center_dist_mm: float = 8.0,
) -> list[dict[str, Any]]:
    """Deduplicate overlapping detections from `36mm` seam zones in global sheet coordinates.

    Each detection dict expects `"bbox_pt": [x0, y0, x1, y1]` and optional
    `"label"` / `"text"` and `"confidence"` (default `1.0`).
    """
    center_thresh_pt = max(0.0, float(center_dist_mm)) * PT_PER_MM

    def _area(d: dict[str, Any]) -> float:
        b = d["bbox_pt"]
        return max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))

    ordered = sorted(
        detections,
        key=lambda d: (float(d.get("confidence", 1.0)), _area(d)),
        reverse=True,
    )
    kept: list[dict[str, Any]] = []
    for cand in ordered:
        cb = cand["bbox_pt"]
        cx = 0.5 * (float(cb[0]) + float(cb[2]))
        cy = 0.5 * (float(cb[1]) + float(cb[3]))
        clabel = str(cand.get("label") or cand.get("text") or "").strip().casefold()

        is_dup = False
        for prev in kept:
            pb = prev["bbox_pt"]
            plabel = str(prev.get("label") or prev.get("text") or "").strip().casefold()
            if clabel and plabel and clabel != plabel:
                continue
            if _bbox_iou(cb, pb) >= iou_threshold:
                is_dup = True
                break
            px = 0.5 * (float(pb[0]) + float(pb[2]))
            py = 0.5 * (float(pb[1]) + float(pb[3]))
            if math.hypot(cx - px, cy - py) <= center_thresh_pt:
                is_dup = True
                break
        if not is_dup:
            kept.append(dict(cand))
    return kept


def render_pdf_page_tiles_streaming(
    pdf_path: str | Path,
    output_dir: str | Path = "/tmp/_vanguard/input_tiles",
    *,
    page_index: int = 0,
    cols: int = DEFAULT_GRID_COLS,
    rows: int = DEFAULT_GRID_ROWS,
    overlap_mm: float = DEFAULT_OVERLAP_MM,
    min_symbol_mm: float = DEFAULT_MIN_SYMBOL_MM,
    target_dpi: int | None = None,
) -> dict[str, Any]:
    """Stream-render one PDF sheet into `cols x rows` PNG tiles using `clip=Rect(...)`.

    Never rasterizes the full ARCH-E/ANSI-D page at once, bounding single-pixmap
    memory under ~25 MB inside 4 GB containers. Saves tiles to `output_dir`
    (default `/tmp/_vanguard/input_tiles`, exempt from self-render caps).
    """
    pymupdf = _load_pymupdf()
    p = Path(pdf_path)
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(p))
    try:
        if page_index < 0 or page_index >= len(doc):
            raise IndexError(f"page_index {page_index} out of range (pages={len(doc)})")
        page = doc[page_index]
        rect = page.rect
        w_pt = float(rect.width)
        h_pt = float(rect.height)
        specs = compute_streaming_tile_grid(
            w_pt,
            h_pt,
            cols=cols,
            rows=rows,
            overlap_mm=overlap_mm,
            min_symbol_mm=min_symbol_mm,
            target_dpi=target_dpi,
        )

        rendered_tiles: list[dict[str, Any]] = []
        peak_pixmap_bytes = 0
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_", p.stem)[:40]

        for spec in specs:
            clip_rect = pymupdf.Rect(
                rect.x0 + spec.x0_pt,
                rect.y0 + spec.y0_pt,
                rect.x0 + spec.x1_pt,
                rect.y0 + spec.y1_pt,
            )
            pix = page.get_pixmap(dpi=spec.dpi, clip=clip_rect, alpha=False)
            raw_ram = int(pix.width) * int(pix.height) * int(pix.n)
            if raw_ram > peak_pixmap_bytes:
                peak_pixmap_bytes = raw_ram
            tile_filename = f"{stem}_p{page_index + 1}_{spec.tile_id}.png"
            tile_path = out_root / tile_filename
            pix.save(str(tile_path))
            entry = spec.to_dict()
            entry["path"] = str(tile_path).replace("\\", "/")
            entry["actual_px"] = [int(pix.width), int(pix.height)]
            rendered_tiles.append(entry)
            del pix

        manifest = {
            "pdf_path": str(p).replace("\\", "/"),
            "page_index": page_index,
            "page_size_pt": [w_pt, h_pt],
            "page_size_in": [w_pt / PT_PER_INCH, h_pt / PT_PER_INCH],
            "grid": [cols, rows],
            "overlap_mm": specs[0].overlap_x_mm if specs else 0.0,
            "dpi": specs[0].dpi if specs else 0,
            "visual_tokens_per_symbol": specs[0].visual_tokens_per_symbol if specs else 0.0,
            "peak_tile_ram_bytes": peak_pixmap_bytes,
            "tiles": rendered_tiles,
        }
        manifest_path = out_root / f"{stem}_p{page_index + 1}_tiles_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        manifest["manifest_path"] = str(manifest_path).replace("\\", "/")
        return manifest
    finally:
        doc.close()


_REVISION_KEYWORDS_RE = re.compile(
    r"\b(?:rev(?:ision)?\.?|addendum|asi\b|bulletin|issued\s+for|ifc\b|ifp\b|superseded|sheet|scale)\b",
    re.IGNORECASE,
)


def extract_pdf_vector_takeoff(
    pdf_path: str | Path,
    *,
    page_indices: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Vector-first PDF extractor capturing positioned text spans and title-block metadata."""
    pymupdf = _load_pymupdf()
    p = Path(pdf_path)
    doc = pymupdf.open(str(p))
    try:
        indices = (
            list(page_indices)
            if page_indices is not None
            else list(range(len(doc)))
        )
        pages_out: list[dict[str, Any]] = []
        for idx in indices:
            if idx < 0 or idx >= len(doc):
                continue
            page = doc[idx]
            w_pt = float(page.rect.width)
            h_pt = float(page.rect.height)
            text_dict = page.get_text("dict")
            spans_out: list[dict[str, Any]] = []
            title_block_lines: list[str] = []

            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    line_txt_parts: list[str] = []
                    line_bbox = line.get("bbox", [0.0, 0.0, 0.0, 0.0])
                    for sp in line.get("spans", []):
                        txt = str(sp.get("text") or "").strip()
                        if not txt:
                            continue
                        sb = sp.get("bbox", line_bbox)
                        spans_out.append(
                            {
                                "text": txt,
                                "bbox_pt": [float(x) for x in sb],
                                "font": str(sp.get("font") or ""),
                                "size_pt": float(sp.get("size") or 0.0),
                            }
                        )
                        line_txt_parts.append(txt)
                    joined_line = " ".join(line_txt_parts).strip()
                    if not joined_line:
                        continue
                    # Title block / revision table typically resides in right 32% or bottom 25% of sheet
                    in_title_zone = (float(line_bbox[0]) >= 0.65 * w_pt) or (
                        float(line_bbox[1]) >= 0.72 * h_pt
                    )
                    if in_title_zone and _REVISION_KEYWORDS_RE.search(joined_line):
                        title_block_lines.append(joined_line)

            drawings = page.get_drawings()
            pages_out.append(
                {
                    "page_index": idx,
                    "size_pt": [w_pt, h_pt],
                    "span_count": len(spans_out),
                    "vector_path_count": len(drawings),
                    "has_searchable_text": len(spans_out) > 0,
                    "likely_shx_stroke_text": len(drawings) >= 40 and len(spans_out) < 5,
                    "title_block_candidates": title_block_lines[:40],
                    "spans": spans_out,
                }
            )
        return {
            "pdf_path": str(p).replace("\\", "/"),
            "page_count": len(doc),
            "pages": pages_out,
        }
    finally:
        doc.close()


def detect_and_crop_shx_stroke_regions(
    pdf_path: str | Path,
    output_dir: str | Path = "/tmp/_vanguard/shx_crops",
    *,
    page_index: int = 0,
    crop_dpi: int = 350,
    max_stroke_span_pt: float = 22.0,
    min_strokes_per_cluster: int = 6,
    pad_mm: float = 5.0,
    max_crops: int = 24,
) -> dict[str, Any]:
    """Detect AutoCAD SHX vector-stroke callout/dimension clusters and render `350 DPI` micro-crops.

    SHX fonts (`simplex.shx`, `romans.shx`) export to PDF as clusters of tiny vector
    strokes (`0.25..22 pt`) with zero `get_text()` spans. This detector isolates
    un-texted short-stroke clusters and renders high-DPI crops to `/tmp/_vanguard/shx_crops/`.
    """
    pymupdf = _load_pymupdf()
    p = Path(pdf_path)
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(p))
    try:
        page = doc[page_index]
        w_pt = float(page.rect.width)
        h_pt = float(page.rect.height)

        text_bboxes: list[tuple[float, float, float, float]] = []
        for blk in page.get_text("dict").get("blocks", []):
            if blk.get("type") == 0:
                b = blk.get("bbox")
                if b and len(b) == 4:
                    text_bboxes.append((float(b[0]) - 2.0, float(b[1]) - 2.0, float(b[2]) + 2.0, float(b[3]) + 2.0))

        def _inside_ttf_text(rx0: float, ry0: float, rx1: float, ry1: float) -> bool:
            cx, cy = 0.5 * (rx0 + rx1), 0.5 * (ry0 + ry1)
            for tx0, ty0, tx1, ty1 in text_bboxes:
                if tx0 <= cx <= tx1 and ty0 <= cy <= ty1:
                    return True
            return False

        short_strokes: list[tuple[float, float, float, float]] = []
        for d in page.get_drawings():
            items = d.get("items") or []
            extracted_any_sub = False
            for item in items:
                if not item:
                    continue
                op = item[0]
                pts = [pt for pt in item[1:] if hasattr(pt, "x") and hasattr(pt, "y")]
                if len(pts) >= 2 and op in ("l", "c", "v", "y"):
                    xs = [float(pt.x) for pt in pts]
                    ys = [float(pt.y) for pt in pts]
                    ix0, iy0, ix1, iy1 = min(xs), min(ys), max(xs), max(ys)
                    extracted_any_sub = True
                    max_sub = max(ix1 - ix0, iy1 - iy0)
                    if 0.25 <= max_sub <= max_stroke_span_pt and not _inside_ttf_text(ix0, iy0, ix1, iy1):
                        short_strokes.append((ix0, iy0, ix1, iy1))
            if not extracted_any_sub:
                r = d.get("rect")
                if r is not None:
                    x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
                    max_dim = max(x1 - x0, y1 - y0)
                    if 0.25 <= max_dim <= max_stroke_span_pt and not _inside_ttf_text(x0, y0, x1, y1):
                        short_strokes.append((x0, y0, x1, y1))

        # Spatial grid connected-components clustering (cell size = 18 pt ~ 6.35 mm)
        cell_pt = 18.0
        grid_bins: dict[tuple[int, int], list[int]] = {}
        for idx, (x0, y0, x1, y1) in enumerate(short_strokes):
            gx = int(0.5 * (x0 + x1) // cell_pt)
            gy = int(0.5 * (y0 + y1) // cell_pt)
            grid_bins.setdefault((gx, gy), []).append(idx)

        visited_cells: set[tuple[int, int]] = set()
        clusters: list[tuple[int, float, float, float, float]] = []
        for cell_key in grid_bins:
            if cell_key in visited_cells:
                continue
            stack = [cell_key]
            visited_cells.add(cell_key)
            member_indices: list[int] = []
            while stack:
                cx_i, cy_i = stack.pop()
                member_indices.extend(grid_bins.get((cx_i, cy_i), []))
                for dx_i in (-1, 0, 1):
                    for dy_i in (-1, 0, 1):
                        nb = (cx_i + dx_i, cy_i + dy_i)
                        if nb in grid_bins and nb not in visited_cells:
                            visited_cells.add(nb)
                            stack.append(nb)
            if len(member_indices) >= min_strokes_per_cluster:
                xs0 = min(short_strokes[k][0] for k in member_indices)
                ys0 = min(short_strokes[k][1] for k in member_indices)
                xs1 = max(short_strokes[k][2] for k in member_indices)
                ys1 = max(short_strokes[k][3] for k in member_indices)
                clusters.append((len(member_indices), xs0, ys0, xs1, ys1))

        clusters.sort(key=lambda t: t[0], reverse=True)
        pad_pt = max(2.0, float(pad_mm) * PT_PER_MM)
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_", p.stem)[:40]
        crops_out: list[dict[str, Any]] = []

        for c_idx, (stroke_cnt, xs0, ys0, xs1, ys1) in enumerate(clusters[:max_crops]):
            cx0 = max(0.0, xs0 - pad_pt)
            cy0 = max(0.0, ys0 - pad_pt)
            cx1 = min(w_pt, xs1 + pad_pt)
            cy1 = min(h_pt, ys1 + pad_pt)
            clip_r = pymupdf.Rect(
                page.rect.x0 + cx0,
                page.rect.y0 + cy0,
                page.rect.x0 + cx1,
                page.rect.y0 + cy1,
            )
            pix = page.get_pixmap(dpi=crop_dpi, clip=clip_r, alpha=False)
            crop_path = out_root / f"{stem}_p{page_index + 1}_shx_{c_idx + 1:02d}.png"
            pix.save(str(crop_path))
            crops_out.append(
                {
                    "crop_id": f"shx_{c_idx + 1:02d}",
                    "path": str(crop_path).replace("\\", "/"),
                    "stroke_count": stroke_cnt,
                    "bbox_pt": [cx0, cy0, cx1, cy1],
                    "dpi": crop_dpi,
                    "size_px": [int(pix.width), int(pix.height)],
                }
            )
            del pix

        return {
            "pdf_path": str(p).replace("\\", "/"),
            "page_index": page_index,
            "short_stroke_count": len(short_strokes),
            "cluster_count": len(clusters),
            "crops": crops_out,
        }
    finally:
        doc.close()


def extract_dxf_spatial_takeoff(dxf_path: str | Path) -> dict[str, Any]:
    """Extract `MODELSPACE` + `PAPERSPACE` block attributes, texts, dimensions, and closed polylines."""
    import ezdxf  # type: ignore

    p = Path(dxf_path)
    doc = ezdxf.readfile(str(p))
    insunits = int(doc.header.get("$INSUNITS", 0))
    layouts_out: list[dict[str, Any]] = []

    for layout in doc.layouts:
        texts: list[dict[str, Any]] = []
        inserts: list[dict[str, Any]] = []
        dimensions: list[dict[str, Any]] = []
        closed_polys: list[dict[str, Any]] = []

        for ent in layout:
            dtype = ent.dxftype()
            layer = str(getattr(ent.dxf, "layer", "0"))
            if dtype in ("TEXT", "MTEXT"):
                raw_txt = ent.plain_text() if hasattr(ent, "plain_text") else str(getattr(ent.dxf, "text", ""))
                pt = getattr(ent.dxf, "insert", None)
                xyz = [float(pt.x), float(pt.y), float(pt.z)] if pt is not None else [0.0, 0.0, 0.0]
                if raw_txt.strip():
                    texts.append({"layer": layer, "text": raw_txt.strip(), "xyz": xyz})
            elif dtype == "INSERT":
                pt = ent.dxf.insert
                attribs = {str(a.dxf.tag): str(a.dxf.text) for a in getattr(ent, "attribs", [])}
                inserts.append(
                    {
                        "layer": layer,
                        "block": str(ent.dxf.name),
                        "xyz": [float(pt.x), float(pt.y), float(pt.z)],
                        "attribs": attribs,
                    }
                )
            elif dtype == "DIMENSION":
                meas = getattr(ent.dxf, "actual_measurement", None)
                if meas is None and hasattr(ent, "get_measurement"):
                    try:
                        meas = ent.get_measurement()
                    except Exception:  # noqa: BLE001
                        meas = None
                dimensions.append(
                    {
                        "layer": layer,
                        "text_override": str(getattr(ent.dxf, "text", "")),
                        "measurement": float(meas) if isinstance(meas, (int, float)) else None,
                    }
                )
            elif dtype == "LWPOLYLINE" and bool(ent.closed):
                pts = [(float(x), float(y)) for x, y, *_ in ent.get_points()]
                if len(pts) >= 3:
                    # Shoelace 2D polygon area & perimeter
                    area = 0.5 * abs(
                        sum(
                            pts[i][0] * pts[(i + 1) % len(pts)][1]
                            - pts[(i + 1) % len(pts)][0] * pts[i][1]
                            for i in range(len(pts))
                        )
                    )
                    perim = sum(
                        math.hypot(
                            pts[(i + 1) % len(pts)][0] - pts[i][0],
                            pts[(i + 1) % len(pts)][1] - pts[i][1],
                        )
                        for i in range(len(pts))
                    )
                    closed_polys.append(
                        {"layer": layer, "vertices": len(pts), "area": area, "perimeter": perim}
                    )

        layouts_out.append(
            {
                "name": layout.name,
                "texts": texts,
                "inserts": inserts,
                "dimensions": dimensions,
                "closed_polylines": closed_polys,
            }
        )

    return {
        "dxf_path": str(p).replace("\\", "/"),
        "insunits": insunits,
        "layers": sorted(l.dxf.name for l in doc.layers),
        "layouts": layouts_out,
    }


DRAWING_TILER_SOURCE: str = (
    Path(__file__).read_text(encoding="utf-8") if "__file__" in globals() else ""
)

__all__ = [
    "DEFAULT_GRID_COLS",
    "DEFAULT_GRID_ROWS",
    "DEFAULT_MIN_SYMBOL_MM",
    "DEFAULT_OVERLAP_MM",
    "DRAWING_TILER_SOURCE",
    "MM_PER_INCH",
    "MM_PER_PT",
    "PT_PER_INCH",
    "PT_PER_MM",
    "TileSpec",
    "compute_streaming_tile_grid",
    "deduplicate_tile_detections_nms",
    "detect_and_crop_shx_stroke_regions",
    "extract_dxf_spatial_takeoff",
    "extract_pdf_vector_takeoff",
    "render_pdf_page_tiles_streaming",
    "sheet_pt_to_tile_px",
    "tile_px_to_sheet_pt",
]
