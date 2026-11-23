# Copyright 2026 PLE-Vanguard Authors
# Licensed under the Apache License, Version 2.0

"""Unit tests for PLE-Vanguard v1.1.0 IFC4 builders, G=1 solvers, audit upgrades, and Challenger."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
import re
import sys
import types
from typing import Any
import warnings
import zipfile

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from vanguard import eng_toolkit as tk  # noqa: E402
from vanguard.challenger import (  # noqa: E402
    DEFAULT_CHALLENGER_MAX_TURNS,
    VeriHarnessChallenger,
)
from vanguard.container_audit import (  # noqa: E402
    AuditReport,
    audit_directory_local,
)

SECRET_SCANNER_RE = re.compile(
    r"(?:sk-(?:ant-|proj-)?|AIza|gh[pousr]_|hf_|xox[baprs]-)[A-Za-z0-9_-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)


# ==============================================================================
# Lightweight IFC4 Schema-Accurate Stub for Host Environments Without ifcopenshell
# ==============================================================================

_IFC4_PRODUCT_SUBTYPES = frozenset(
    {
        "IfcProduct",
        "IfcSpatialElement",
        "IfcSpatialStructureElement",
        "IfcSite",
        "IfcBuilding",
        "IfcBuildingStorey",
        "IfcSpace",
        "IfcElement",
        "IfcBuildingElement",
        "IfcBuildingElementProxy",
        "IfcWall",
        "IfcSlab",
        "IfcBeam",
        "IfcColumn",
        "IfcDistributionElement",
    }
)


class _StubIfcEntity:
    def __init__(self, ifc_type: str, *pos_args: Any, **kwargs: Any) -> None:
        self._ifc_type = ifc_type
        if pos_args:
            self.wrappedValue = pos_args[0]
        for k, v in kwargs.items():
            setattr(self, k, v)

    def is_a(self, query: str | None = None) -> Any:
        if query is None:
            return self._ifc_type
        if query == self._ifc_type:
            return True
        if query == "IfcProduct" and self._ifc_type in _IFC4_PRODUCT_SUBTYPES:
            return True
        return False


class _StubIfcFile:
    def __init__(self, schema: str = "IFC4") -> None:
        self.schema = schema
        self.entities: list[_StubIfcEntity] = []

    def create_entity(self, ifc_type: str, *pos_args: Any, **kwargs: Any) -> _StubIfcEntity:
        # Mirror strict ifcopenshell SELECT check on IfcPropertySingleValue.NominalValue
        if ifc_type == "IfcPropertySingleValue" and "NominalValue" in kwargs:
            nv = kwargs["NominalValue"]
            if nv is not None and not hasattr(nv, "is_a"):
                raise TypeError(
                    f"IfcPropertySingleValue.NominalValue requires typed IFC value entity, got {type(nv)!r}"
                )
        if ifc_type == "IfcMeasureWithUnit" and "ValueComponent" in kwargs:
            vc = kwargs["ValueComponent"]
            if not hasattr(vc, "is_a"):
                raise TypeError(
                    f"IfcMeasureWithUnit.ValueComponent requires typed IFC measure entity, got {type(vc)!r}"
                )
        ent = _StubIfcEntity(ifc_type, *pos_args, **kwargs)
        self.entities.append(ent)
        return ent

    def by_type(self, ifc_type: str) -> list[_StubIfcEntity]:
        return [e for e in self.entities if e.is_a(ifc_type)]


def _install_stub_ifcopenshell_if_missing(
    monkeypatch: pytest.MonkeyPatch,
    open_registry: dict[str, _StubIfcFile] | None = None,
) -> bool:
    """Ensure ``ifcopenshell`` is importable (real if installed, else IFC4 stub)."""
    try:
        import ifcopenshell  # noqa: F401  # type: ignore

        return True
    except ImportError:
        stub_mod = types.ModuleType("ifcopenshell")
        stub_mod.file = lambda schema="IFC4": _StubIfcFile(schema=schema)  # type: ignore[attr-defined]
        if open_registry is not None:
            stub_mod.open = lambda p: open_registry[str(Path(p).resolve())]  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "ifcopenshell", stub_mod)
        return False


def _write_minimal_xlsx(
    xlsx_path: Path,
    rows: list[list[tuple[str, str, str | None, str | None]]],
) -> None:
    """Build a valid OOXML .xlsx workbook with multiple rows and cell types."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Results" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )

    row_parts: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        c_parts: list[str] = []
        for coord, c_type, formula, val in row:
            t_attr = f' t="{c_type}"' if c_type else ""
            if c_type == "inlineStr":
                c_parts.append(f'<c r="{coord}"{t_attr}><is><t>{val or ""}</t></is></c>')
            else:
                inner = ""
                if formula is not None:
                    inner += f"<f>{formula}</f>"
                if val is not None:
                    inner += f"<v>{val}</v>"
                c_parts.append(f'<c r="{coord}"{t_attr}>{inner}</c>')
        row_parts.append(f'<row r="{r_idx}">{"".join(c_parts)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(row_parts)}</sheetData>"
        "</worksheet>"
    )

    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


# ==============================================================================
# 1. IFC4 Spatial Skeleton, Extruded Box Builder & Setback/Clash Verifier
# ==============================================================================


def test_ifc4_skeleton_and_extruded_box_builder_metre_and_foot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_stub_ifcopenshell_if_missing(monkeypatch)

    # 1. METRE skeleton + extruded building element + property set + additional IfcBuilding
    bundle_m = tk.create_ifc4_project_skeleton(
        project_name="CampusPlan",
        site_name="MainLot",
        building_name="HallA",
        storey_name="Ground",
        length_unit="METRE",
    )
    f_m = bundle_m["model"]
    assert f_m.schema == "IFC4"
    assert len(f_m.by_type("IfcProject")) == 1
    assert len(f_m.by_type("IfcSite")) == 1
    assert len(f_m.by_type("IfcBuilding")) == 1
    assert len(f_m.by_type("IfcBuildingStorey")) == 1
    assert len(f_m.by_type("IfcRelAggregates")) == 3

    box1 = tk.add_ifc_extruded_box(
        bundle_m,
        bundle_m["body_context"],
        bundle_m["storey"],
        ifc_class="IfcBuildingElementProxy",
        name="ChillerSkid_01",
        min_xyz=(12.0, 15.0, 0.0),
        size_xyz=(8.0, 5.0, 3.5),
        pset_name="Pset_Equipment",
        pset_props={"CapacityKW": 750.0, "Redundant": True, "StageCount": 2, "Tag": "CH-1"},
    )
    assert box1.is_a() == "IfcBuildingElementProxy"
    assert box1.Name == "ChillerSkid_01"

    # Verify exact corner-anchored (0,0)->(dx,0)->(dx,dy)->(0,dy)->(0,0) polyline (no dx/2 center offset!)
    solid = box1.Representation.Representations[0].Items[0]
    assert solid.is_a() == "IfcExtrudedAreaSolid"
    assert solid.Depth == pytest.approx(3.5)
    poly_pts = [tuple(pt.Coordinates) for pt in solid.SweptArea.OuterCurve.Points]
    assert poly_pts == [(0.0, 0.0), (8.0, 0.0), (8.0, 5.0), (0.0, 5.0), (0.0, 0.0)]
    lp_coords = tuple(box1.ObjectPlacement.RelativePlacement.Location.Coordinates)
    assert lp_coords == pytest.approx((12.0, 15.0, 0.0))

    # Verify spatial containment & property set attachment
    cont_rels = f_m.by_type("IfcRelContainedInSpatialStructure")
    assert len(cont_rels) == 1
    assert box1 in cont_rels[0].RelatedElements
    pset_rels = f_m.by_type("IfcRelDefinesByProperties")
    assert len(pset_rels) == 1
    assert pset_rels[0].RelatingPropertyDefinition.Name == "Pset_Equipment"
    assert len(pset_rels[0].RelatingPropertyDefinition.HasProperties) == 4

    # Verify IfcBuilding massing block uses IfcRelAggregates on site (not IfcRelContainedInSpatialStructure)
    bldg_b = tk.add_ifc_extruded_box(
        f_m,
        bundle_m["body_context"],
        bundle_m["site"],
        ifc_class="IfcBuilding",
        name="HallB",
        min_xyz=(40.0, 20.0, 0.0),
        size_xyz=(25.0, 18.0, 12.0),
    )
    assert bldg_b.is_a() == "IfcBuilding"
    site_aggs = [
        r for r in f_m.by_type("IfcRelAggregates") if r.RelatingObject == bundle_m["site"]
    ]
    assert any(bldg_b in r.RelatedObjects for r in site_aggs)

    # 2. FOOT unit skeleton + non-zero parent storey Z-offset compensation
    bundle_ft = tk.create_ifc4_project_skeleton(length_unit="FOOT")
    f_ft = bundle_ft["model"]
    conv_units = f_ft.by_type("IfcConversionBasedUnit")
    assert any(getattr(u, "Name", "") == "FOOT" for u in conv_units)

    # Shift storey placement to z = 14.0 ft and verify world min_xyz=(10, 20, 14) places relative z=0!
    bundle_ft["storey"].ObjectPlacement.RelativePlacement.Location.Coordinates = (0.0, 0.0, 14.0)
    upper_box = tk.add_ifc_extruded_box(
        bundle_ft,
        ifc_class="IfcSlab",
        name="Level2Deck",
        min_xyz=(10.0, 20.0, 14.0),
        size_xyz=(30.0, 40.0, 1.0),
    )
    rel_coords = tuple(upper_box.ObjectPlacement.RelativePlacement.Location.Coordinates)
    assert rel_coords == pytest.approx((10.0, 20.0, 0.0))

    with pytest.raises(ValueError):
        tk.create_ifc4_project_skeleton(length_unit="PARSEC")


def test_verify_boxes_setbacks_and_clashes_2d_and_3d() -> None:
    # 1. Compliant 2-building campus + stacked penthouse on Building A
    compliant_boxes = [
        {"name": "Bldg_A", "min_xyz": (10.0, 12.0, 0.0), "size_xyz": (20.0, 15.0, 12.0)},
        {"name": "Bldg_B", "min_xyz": (40.0, 12.0, 0.0), "max_xyz": (60.0, 27.0, 10.0)},
    ]
    res_ok = tk.verify_boxes_setbacks_and_clashes(
        compliant_boxes,
        boundary_min_xy=(0.0, 0.0),
        boundary_max_xy=(80.0, 50.0),
        min_setback=10.0,
        min_separation=8.0,
    )
    assert res_ok["feasible"] is True
    assert res_ok["setback_violations"] == []
    assert res_ok["separation_violations"] == []
    assert res_ok["clashes_3d"] == []
    # Tightest margin is Bldg_A min_x clearance 10.0 - 10.0 = 0.0
    assert res_ok["min_margin"] == pytest.approx(0.0, abs=1e-9)

    # 2. Stacked storeys with min_separation=0.0 (touching at z=4.0 -> NO 3D clash!)
    stacked = [
        {"name": "Level1", "min_xyz": (5.0, 5.0, 0.0), "max_xyz": (25.0, 25.0, 4.0)},
        {"name": "Level2", "min_xyz": (5.0, 5.0, 4.0), "max_xyz": (25.0, 25.0, 8.0)},
    ]
    res_stack = tk.verify_boxes_setbacks_and_clashes(
        stacked,
        boundary_min_xy=(0.0, 0.0),
        boundary_max_xy=(30.0, 30.0),
        min_setback=5.0,
        min_separation=0.0,
    )
    assert res_stack["feasible"] is True
    assert res_stack["clashes_3d"] == []
    assert res_stack["separation_violations"] == []

    # 3. Simultaneous setback violation + 2D separation violation + 3D clash
    bad_boxes = [
        {"name": "WestWing", "min_xyz": (3.0, 10.0, 0.0), "size_xyz": (15.0, 15.0, 8.0)},
        {"name": "CoreClash", "min_xyz": (16.0, 12.0, 2.0), "size_xyz": (10.0, 10.0, 6.0)},
        {"name": "EastTooClose", "min_xyz": (30.0, 12.0, 0.0), "size_xyz": (10.0, 10.0, 6.0)},
    ]
    res_bad = tk.verify_boxes_setbacks_and_clashes(
        bad_boxes,
        boundary_min_xy=(0.0, 0.0),
        boundary_max_xy=(50.0, 40.0),
        min_setback=5.0,
        min_separation=6.0,
    )
    assert res_bad["feasible"] is False
    assert res_bad["min_margin"] < 0.0
    assert any(v["name"] == "WestWing" and v["edge"] == "min_x" for v in res_bad["setback_violations"])
    assert len(res_bad["clashes_3d"]) == 1
    assert res_bad["clashes_3d"][0]["box_a"] == "WestWing"
    assert res_bad["clashes_3d"][0]["box_b"] == "CoreClash"
    assert any(
        v["box_a"] == "CoreClash" and v["box_b"] == "EastTooClose"
        for v in res_bad["separation_violations"]
    )


# ==============================================================================
# 2. Universal G=1 Engineering Verifiers
# ==============================================================================


def test_verify_diaphragm_equilibrium_and_load_factors() -> None:
    # 1. Valid LRFD diaphragm with symmetric + torsional shear equilibrium
    # Total V = 120 kip applied at x = 60 ft; walls at x = [0, 100] ft -> R1*0 + R2*100 = 120*60 => R2=72, R1=48
    ok_lrfd = tk.verify_diaphragm_equilibrium_and_load_factors(
        design_philosophy="LRFD",
        wind_factor_used=1.0,
        total_applied_shear=120.0,
        wall_reactions=[48.0, 72.0],
        wall_coords=[0.0, 100.0],
        load_centroid=60.0,
    )
    assert ok_lrfd["valid"] is True
    assert ok_lrfd["errors"] == []
    assert ok_lrfd["shear_residual"] == pytest.approx(0.0)
    assert ok_lrfd["moment_residual"] == pytest.approx(0.0)

    # 2. Rejects ASD 0.6W factor mistakenly used in LRFD!
    bad_lrfd_factor = tk.verify_diaphragm_equilibrium_and_load_factors(
        design_philosophy="LRFD",
        wind_factor_used=0.6,
        total_applied_shear=72.0,
        wall_reactions=[36.0, 36.0],
    )
    assert bad_lrfd_factor["valid"] is False
    assert any("ASD" in e and "1.0" in e for e in bad_lrfd_factor["errors"])

    # 3. Valid ASD (0.6W) vs rejected 1.0W under ASD
    ok_asd = tk.verify_diaphragm_equilibrium_and_load_factors(
        design_philosophy="ASD",
        wind_factor_used=0.6,
        total_applied_shear=72.0,
        wall_reactions=[36.0, 36.0],
    )
    assert ok_asd["valid"] is True
    assert ok_asd["moment_residual"] is None

    bad_asd_factor = tk.verify_diaphragm_equilibrium_and_load_factors(
        design_philosophy="ASD",
        wind_factor_used=1.0,
        total_applied_shear=120.0,
        wall_reactions=[60.0, 60.0],
    )
    assert bad_asd_factor["valid"] is False
    assert any("LRFD" in e and "0.6" in e for e in bad_asd_factor["errors"])

    # 4. Rejects force disequilibrium and torsional moment disequilibrium
    bad_eq = tk.verify_diaphragm_equilibrium_and_load_factors(
        design_philosophy="LRFD",
        wind_factor_used=1.0,
        total_applied_shear=100.0,
        wall_reactions=[55.0, 55.0],
        wall_coords=[0.0, 100.0],
        load_centroid=40.0,
    )
    assert bad_eq["valid"] is False
    assert len(bad_eq["errors"]) == 2
    assert bad_eq["shear_residual"] == pytest.approx(10.0)
    assert bad_eq["moment_residual"] == pytest.approx(5500.0 - 4000.0)


def test_enforce_lv_schedule_g1_compliance_upsizing_and_parallel_sets() -> None:
    catalog = [
        {"size": "10 AWG", "ampacity_75c": 35.0, "r_ohm_per_kft": 1.24, "x_ohm_per_kft": 0.050, "unit_cost_per_ft": 1.8},
        {"size": "6 AWG", "ampacity_75c": 65.0, "r_ohm_per_kft": 0.491, "x_ohm_per_kft": 0.051, "unit_cost_per_ft": 3.4},
        {"size": "2 AWG", "ampacity_75c": 115.0, "r_ohm_per_kft": 0.194, "x_ohm_per_kft": 0.045, "unit_cost_per_ft": 6.8},
        {"size": "1/0 AWG", "ampacity_75c": 150.0, "r_ohm_per_kft": 0.122, "x_ohm_per_kft": 0.044, "unit_cost_per_ft": 9.5},
        {"size": "250 kcmil", "ampacity_75c": 255.0, "r_ohm_per_kft": 0.0515, "x_ohm_per_kft": 0.041, "unit_cost_per_ft": 18.0},
        {"size": "500 kcmil", "ampacity_75c": 380.0, "r_ohm_per_kft": 0.0268, "x_ohm_per_kft": 0.039, "unit_cost_per_ft": 33.0},
    ]

    circuits = [
        # Short light load with continuous=True (28A * 1.25 = 35A required -> 10 AWG with derating 0.8 needs 6 AWG!)
        {
            "id": "LP-1",
            "load_amps": 28.0,
            "continuous": True,
            "length_ft": 80.0,
            "feeder_vd_pct": 1.1,
            "derating_factor": 0.80,
            "power_factor": 0.90,
        },
        # Long branch circuit on high upstream feeder drop (feeder=2.6%, so branch MUST be <= 5.0 - 0.05 - 2.6 = 2.35%!)
        {
            "id": "PUMP-4",
            "load_amps": 95.0,
            "length_ft": 480.0,
            "feeder_vd_pct": 2.60,
            "derating_factor": 1.0,
            "power_factor": 0.85,
        },
        # Heavy 620A feeder requiring parallel sets (>= 2 sets of 500 kcmil)
        {
            "id": "MCC-MAIN",
            "load_amps": 620.0,
            "length_ft": 320.0,
            "feeder_vd_pct": 0.80,
            "derating_factor": 0.90,
            "power_factor": 0.85,
        },
    ]

    res = tk.enforce_lv_schedule_g1_compliance(
        circuits,
        catalog,
        voltage_ll=480.0,
        phases=3,
        max_branch_vd_pct=3.0,
        max_total_vd_pct=5.0,
        margin_pct=0.05,
    )
    assert res["all_compliant"] is True
    assert res["violations"] == []
    assert res["min_margin_pct"] >= 0.05 - 1e-9

    by_id = {c["id"]: c for c in res["circuits"]}
    assert by_id["LP-1"]["cable_size"] == "6 AWG"
    assert by_id["LP-1"]["derated_ampacity"] >= 35.0
    # 2 AWG would pass 95A ampacity (115A), but fails VD on 480 ft + 2.6% feeder -> upsized!
    assert by_id["PUMP-4"]["cable_size"] != "2 AWG"
    assert by_id["PUMP-4"]["total_vd_pct"] <= 4.95 + 1e-9
    assert by_id["MCC-MAIN"]["parallel_sets"] >= 2
    assert by_id["MCC-MAIN"]["derated_ampacity"] >= 620.0
    assert by_id["MCC-MAIN"]["total_vd_pct"] <= 4.95 + 1e-9

    # Verify infeasible circuit is surfaced in violations
    infeas = tk.enforce_lv_schedule_g1_compliance(
        [{"id": "IMPOSSIBLE-RUN", "load_amps": 900.0, "length_ft": 5000.0, "feeder_vd_pct": 4.5}],
        catalog[:2],
        max_parallel_sets=2,
    )
    assert infeas["all_compliant"] is False
    assert len(infeas["violations"]) == 1
    assert infeas["violations"][0]["id"] == "IMPOSSIBLE-RUN"


def test_weir_flow_and_required_head_roundtrip_and_standalone_export() -> None:
    q = tk.broad_crested_weir_flow(coeff_c=3.05, length=40.0, head=2.25)
    assert q == pytest.approx(3.05 * 40.0 * (2.25**1.5), rel=1e-14)
    assert tk.broad_crested_weir_flow(3.05, 40.0, 0.0) == 0.0
    assert tk.broad_crested_weir_flow(3.05, 40.0, -0.5) == 0.0

    h_back = tk.required_weir_head(flow_q=q, coeff_c=3.05, length=40.0)
    assert h_back == pytest.approx(2.25, rel=1e-14)
    assert tk.required_weir_head(0.0, 3.05, 40.0) == 0.0

    # Backward-compatible length_ft / head_ft keyword aliases still work
    assert tk.broad_crested_weir_flow(coeff_c=3.0, length_ft=10.0, head_ft=4.0) == pytest.approx(240.0)
    assert tk.required_weir_head(flow_q=240.0, coeff_c=3.0, length_ft=10.0) == pytest.approx(4.0)

    # Verify ENG_TOOLKIT_SOURCE executes standalone and exposes all v1.1 functions
    standalone_ns: dict[str, Any] = {"__name__": "eng_toolkit_standalone_v1_1"}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        exec(compile(tk.ENG_TOOLKIT_SOURCE, "<eng_toolkit_v1_1>", "exec"), standalone_ns)
    for fn_name in (
        "create_ifc4_project_skeleton",
        "add_ifc_extruded_box",
        "verify_boxes_setbacks_and_clashes",
        "verify_diaphragm_equilibrium_and_load_factors",
        "enforce_lv_schedule_g1_compliance",
        "broad_crested_weir_flow",
        "required_weir_head",
    ):
        assert callable(standalone_ns[fn_name]), f"Missing {fn_name} in standalone ENG_TOOLKIT_SOURCE"


# ==============================================================================
# 3. Container Audit v1.1 Upgrades (.py Syntax, Stronger .ifc, .xlsx NaN/Inf)
# ==============================================================================


def test_audit_python_deliverable_syntax_check_and_zip_member(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    out_dir = ws / "output"
    out_dir.mkdir(parents=True)

    # Unchanged baseline .py outside output/ is ignored; modified/deliverable .py is audited
    legacy_script = ws / "legacy_helper.py"
    legacy_script.write_text("x = 1\n", encoding="utf-8", newline="\n")
    baseline = [f"{legacy_script.resolve().as_posix()}|{legacy_script.stat().st_size}"]

    broken_py = out_dir / "solve_schedule.py"
    broken_py.write_text("def compute_total(items):\n    return sum(items\n", encoding="utf-8", newline="\n")

    rep_bad = audit_directory_local([str(ws)], render_visuals=False, baseline_snapshot=baseline)
    assert rep_bad.ok is False
    assert any("SyntaxError" in e and "solve_schedule.py" in e for e in rep_bad.critical_errors)

    # Fix standalone .py, then test broken .py inside output/submission.zip
    broken_py.write_text("def compute_total(items):\n    return sum(items)\n", encoding="utf-8", newline="\n")
    rep_clean = audit_directory_local([str(ws)], render_visuals=False, baseline_snapshot=baseline)
    assert rep_clean.ok is True

    with zipfile.ZipFile(out_dir / "submission.zip", "w") as zf:
        zf.writestr("bad_inside_zip.py", "for i in range(5)\n    print(i)\n")
    rep_zip_bad = audit_directory_local([str(ws)], render_visuals=False, baseline_snapshot=baseline)
    assert rep_zip_bad.ok is False
    assert any("SyntaxError" in e and "bad_inside_zip.py" in e for e in rep_zip_bad.critical_errors)


def test_audit_stronger_ifc_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()

    ifc_registry: dict[str, _StubIfcFile] = {}
    has_real_ifc = _install_stub_ifcopenshell_if_missing(monkeypatch, open_registry=ifc_registry)

    ifc_path = out_dir / "campus_model.ifc"

    # 1. Skeleton-only IFC (has IfcProject, IfcSite, IfcBuilding, IfcBuildingStorey >= 2 IfcProducts,
    #    but ZERO geometric Representation!) -> MUST fail audit!
    skel_bundle = tk.create_ifc4_project_skeleton()
    if has_real_ifc:
        skel_bundle["model"].write(str(ifc_path))
    else:
        ifc_path.write_text(
            "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
            newline="\n",
        )
        ifc_registry[str(ifc_path.resolve())] = skel_bundle["model"]

    rep_skel_only = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_skel_only.ok is False
    assert any("Representation" in e for e in rep_skel_only.critical_errors)

    # 2. IFC missing IfcSite/IfcBuilding and having < 2 IfcProducts -> MUST fail!
    bare_ifc_path = out_dir / "bare.ifc"
    if has_real_ifc:
        import ifcopenshell  # type: ignore

        bare_f = ifcopenshell.file(schema="IFC4")
        bare_f.create_entity("IfcProject", GlobalId=tk._new_ifc_guid(ifcopenshell), Name="OnlyProj")
        bare_f.write(str(bare_ifc_path))
    else:
        bare_f = _StubIfcFile(schema="IFC4")
        bare_f.create_entity("IfcProject", GlobalId=tk._new_ifc_guid(), Name="OnlyProj")
        bare_ifc_path.write_text(
            "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
            newline="\n",
        )
        ifc_registry[str(bare_ifc_path.resolve())] = bare_f

    ifc_path.unlink()
    rep_bare = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_bare.ok is False
    assert any("IfcSite" in e or "IfcBuilding" in e for e in rep_bare.critical_errors)
    assert any("fewer than 2 IfcProduct" in e for e in rep_bare.critical_errors)
    bare_ifc_path.unlink()

    # 3. Valid IFC4 model with spatial hierarchy + extruded solid geometry -> MUST pass!
    full_bundle = tk.create_ifc4_project_skeleton()
    tk.add_ifc_extruded_box(
        full_bundle,
        full_bundle["body_context"],
        full_bundle["storey"],
        name="ValidBuildingMass",
        min_xyz=(5.0, 5.0, 0.0),
        size_xyz=(12.0, 10.0, 4.0),
    )
    if has_real_ifc:
        full_bundle["model"].write(str(ifc_path))
    else:
        ifc_path.write_text(
            "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
            newline="\n",
        )
        ifc_registry[str(ifc_path.resolve())] = full_bundle["model"]

    rep_valid = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_valid.ok is True
    assert rep_valid.critical_errors == []


def test_audit_xlsx_nan_and_inf_detection_stdlib_and_openpyxl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "output"
    out_dir.mkdir()

    # Words containing 'nan'/'inf' substrings ('Finance', 'Information') must NOT trigger false positives!
    clean_xlsx = out_dir / "clean_words.xlsx"
    _write_minimal_xlsx(
        clean_xlsx,
        [
            [("A1", "inlineStr", None, "Finance"), ("B1", "inlineStr", None, "Information")],
            [("A2", "inlineStr", None, "Nantucket"), ("B2", "", None, "42.5")],
        ],
    )
    rep_clean = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_clean.ok is True
    clean_xlsx.unlink()

    # Exact case-insensitive 'NaN', 'inf', '-Inf' cells MUST fail in stdlib OOXML scanner!
    nan_xlsx = out_dir / "bad_metrics.xlsx"
    _write_minimal_xlsx(
        nan_xlsx,
        [
            [("A1", "inlineStr", None, "Metric"), ("B1", "inlineStr", None, "Value")],
            [("A2", "inlineStr", None, "Ratio"), ("B2", "inlineStr", None, "NaN")],
            [("A3", "inlineStr", None, "Peak"), ("B3", "inlineStr", None, "-Inf")],
        ],
    )
    rep_stdlib = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_stdlib.ok is False
    assert any("B2" in i and "NaN/Inf" in i for i in rep_stdlib.xlsx_issues)
    assert any("B3" in i and "NaN/Inf" in i for i in rep_stdlib.xlsx_issues)

    # Also verify openpyxl scanning path catches literal 'nan'/'inf' strings and float('nan')
    class FakeCell:
        def __init__(self, coordinate: str, value: Any, data_type: str = "s") -> None:
            self.coordinate = coordinate
            self.value = value
            self.data_type = data_type

    class FakeSheet:
        def __init__(self, cells: dict[str, FakeCell]) -> None:
            self._cells = cells

        def iter_rows(self) -> list[list[FakeCell]]:
            return [list(self._cells.values())]

        def __getitem__(self, coord: str) -> FakeCell:
            return self._cells[coord]

    class FakeWorkbook:
        def __init__(self, data_only: bool) -> None:
            self._sh = FakeSheet(
                {
                    "A1": FakeCell("A1", "Finance", "s"),
                    "C4": FakeCell("C4", "inf", "s"),
                    "D5": FakeCell("D5", float("nan"), "n"),
                }
            )
            self.sheetnames = ["Summary"]

        def __getitem__(self, name: str) -> FakeSheet:
            return self._sh

        def close(self) -> None:
            pass

    fake_openpyxl = types.ModuleType("openpyxl")
    fake_openpyxl.load_workbook = lambda path, data_only=False: FakeWorkbook(data_only=data_only)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openpyxl", fake_openpyxl)

    rep_openpyxl = audit_directory_local([str(out_dir)], render_visuals=False)
    assert rep_openpyxl.ok is False
    assert not any("A1" in i for i in rep_openpyxl.xlsx_issues)
    assert any("C4" in i and "NaN/Inf" in i for i in rep_openpyxl.xlsx_issues)
    assert any("D5" in i and "NaN/Inf" in i for i in rep_openpyxl.xlsx_issues)


# ==============================================================================
# 4. Challenger v1.1 Default Turn Cap (4) & High-Effort Synthesis
# ==============================================================================


def test_challenger_default_max_turns_4_and_high_effort_on_final_synthesis() -> None:
    assert DEFAULT_CHALLENGER_MAX_TURNS == 4
    default_ch = VeriHarnessChallenger()
    assert default_ch.max_turns == 4
    override_ch = VeriHarnessChallenger(max_turns=6)
    assert override_ch.max_turns == 6

    seen_calls: list[dict[str, Any]] = []

    async def kw_complete(
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
        enable_cache: bool = True,
        deadline_sec: float | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        seen_calls.append({"tools": tools, "reasoning_effort": reasoning_effort})
        if tools is not None:
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"tc_{len(seen_calls)}",
                        "type": "function",
                        "function": {"name": "bash_readonly_check", "arguments": '{"command": "echo ok"}'},
                    }
                ],
            }
        return {
            "role": "assistant",
            "content": "VERDICT: PASS\nSUMMARY: Verified after 4 tool turns + high-effort synthesis.",
        }

    ch = VeriHarnessChallenger(
        complete_fn=kw_complete,
        tool_runner_fn=lambda _n, _a: "ok\n",
    )
    verdict = asyncio.run(
        ch.verify(
            instruction="Check equilibrium.",
            candidate_summary="Equilibrium holds.",
            audit_report=AuditReport(ok=True),
            time_left_sec=900.0,
        )
    )
    assert verdict.passed is True
    # 4 tool turns (turns 0..3) + 1 final synthesis turn (turn 4) = 5 calls total
    assert len(seen_calls) == 5
    assert all(c["reasoning_effort"] is None for c in seen_calls[:4])
    assert seen_calls[4]["tools"] is None
    assert seen_calls[4]["reasoning_effort"] == "high"

    # Also verify ModelClient-style signature accepting `extra_kwargs` receives `{"reasoning_effort": "high"}`
    extra_seen: list[dict[str, Any] | None] = []

    async def model_client_style_complete(
        messages: list[dict[str, Any]],
        *,
        enable_cache: bool = True,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = "auto",
        deadline_sec: float | None = None,
        extra_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        extra_seen.append(extra_kwargs)
        if tools is not None:
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "tc_mc",
                        "type": "function",
                        "function": {"name": "bash_readonly_check", "arguments": '{"command": "echo 1"}'},
                    }
                ],
            }
        return {"role": "assistant", "content": "VERDICT: PASS\nSUMMARY: All checks passed."}

    ch_mc = VeriHarnessChallenger(
        complete_fn=model_client_style_complete,
        tool_runner_fn=lambda _n, _a: "1\n",
        max_turns=1,
    )
    v_mc = asyncio.run(
        ch_mc.verify("Verify", "Done", AuditReport(ok=True), time_left_sec=900.0)
    )
    assert v_mc.passed is True
    assert extra_seen == [None, {"reasoning_effort": "high"}]


def test_world_mcp_root_directory_symlink_allowed_while_nested_symlinks_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `/app/files -> /filesystem` top-level mount symlink passes while deliverable symlinks fail."""
    import os

    fs_root = tmp_path / "filesystem"
    fs_root.mkdir()
    input_doc = fs_root / "reference_spec.txt"
    input_doc.write_text("baseline spec", encoding="utf-8")
    deliverable = fs_root / "estimate_audit.md"
    deliverable.write_text("# Audit\nAll items verified.\n", encoding="utf-8")

    app_files = tmp_path / "app_files"
    try:
        os.symlink(fs_root, app_files, target_is_directory=True)
    except OSError:
        # Windows fallback without SeCreateSymbolicLinkPrivilege
        app_files.mkdir()
        (app_files / "reference_spec.txt").write_text("baseline spec", encoding="utf-8")
        (app_files / "estimate_audit.md").write_text("# Audit\nAll items verified.\n", encoding="utf-8")
        orig_islink = os.path.islink
        orig_realpath = os.path.realpath
        monkeypatch.setattr(
            os.path,
            "islink",
            lambda p: os.path.abspath(str(p)) == os.path.abspath(str(app_files)) or orig_islink(p),
        )
        monkeypatch.setattr(
            os.path,
            "realpath",
            lambda p: str(fs_root)
            if os.path.abspath(str(p)) == os.path.abspath(str(app_files))
            else orig_realpath(p),
        )

    baseline = [f"{app_files / 'reference_spec.txt'}|{input_doc.stat().st_size}"]
    rep_ok = audit_directory_local(
        [str(app_files), str(fs_root)],
        render_visuals=False,
        baseline_snapshot=baseline,
    )
    assert rep_ok.ok is True, f"Unexpected audit failure on root dir mount symlink: {rep_ok.critical_errors}"
    assert len(rep_ok.files) == 1
    assert rep_ok.files[0]["rel_path"] == "estimate_audit.md"

    # Top-level symlink to a FILE must still be rejected
    file_link = tmp_path / "direct_file_symlink.md"
    try:
        os.symlink(deliverable, file_link)
    except OSError:
        file_link.write_text("sim", encoding="utf-8")
        prev_islink = os.path.islink
        monkeypatch.setattr(
            os.path,
            "islink",
            lambda p: os.path.abspath(str(p)) == os.path.abspath(str(file_link)) or prev_islink(p),
        )
    rep_bad = audit_directory_local([str(file_link)], render_visuals=False)
    assert rep_bad.ok is False
    assert any("Symlink rejected in deliverable path" in e for e in rep_bad.critical_errors)


def test_sparse_or_dense_linear_solver_and_tabular_schema_inspector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Small 3x3 tridiagonal system
    K3 = [
        [2.0, -1.0, 0.0],
        [-1.0, 2.0, -1.0],
        [0.0, -1.0, 2.0],
    ]
    f3 = [1.0, 0.0, 1.0]
    u3 = tk.solve_sparse_or_dense_linear(K3, f3, max_dense_dof=10)
    assert u3 == pytest.approx([1.0, 1.0, 1.0], rel=1e-9)

    # 2. Larger tridiagonal system routed above max_dense_dof
    n = 80
    Kn = [[0.0] * n for _ in range(n)]
    fn = [0.0] * n
    for i in range(n):
        Kn[i][i] = 2.0
        if i > 0:
            Kn[i][i - 1] = -1.0
        if i + 1 < n:
            Kn[i][i + 1] = -1.0
    fn[0] = 1.0
    fn[-1] = 1.0
    un = tk.solve_sparse_or_dense_linear(Kn, fn, max_dense_dof=32)
    assert len(un) == n
    assert un[0] == pytest.approx(1.0, rel=1e-7)
    assert un[n // 2] == pytest.approx(1.0, rel=1e-7)

    # 3. Pure-Python Gaussian elimination fallback when numpy is absent
    monkeypatch.setitem(sys.modules, "numpy", None)
    u3_py = tk.solve_sparse_or_dense_linear(K3, f3)
    assert u3_py == pytest.approx([1.0, 1.0, 1.0], rel=1e-9)

    # 4. One-call tabular schema inspector across CSV + XLSX
    data_dir = tmp_path / "tables"
    data_dir.mkdir()
    (data_dir / "bid_items.csv").write_text(
        "item_code,description,qty,unit_price\n03-3000,Structural Concrete,120,245.50\n05-1200,Structural Steel,45,3800.00\n",
        encoding="utf-8",
    )
    _write_minimal_xlsx(
        data_dir / "summary.xlsx",
        [
            [("A1", "inlineStr", None, "Metric"), ("B1", "inlineStr", None, "Value")],
            [("A2", "inlineStr", None, "TotalUSD"), ("B2", "", "SUM(10,20)", "30")],
        ],
    )
    schemas = tk.inspect_tabular_schemas(data_dir)
    by_rel = {s["rel_path"]: s for s in schemas}
    assert "bid_items.csv" in by_rel
    assert by_rel["bid_items.csv"]["headers"] == ["item_code", "description", "qty", "unit_price"]
    assert by_rel["bid_items.csv"]["data_rows"] == 2
    assert "summary.xlsx" in by_rel
    assert len(by_rel["summary.xlsx"]["sheets"]) == 1


def test_owned_files_pure_lf_and_no_secret_patterns() -> None:
    owned_files = [
        REPO_ROOT / "src" / "vanguard" / "eng_toolkit.py",
        REPO_ROOT / "src" / "vanguard" / "container_audit.py",
        REPO_ROOT / "src" / "vanguard" / "challenger.py",
        Path(__file__),
    ]
    for fpath in owned_files:
        raw = fpath.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {fpath}"
        assert SECRET_SCANNER_RE.search(raw.decode("utf-8")) is None, f"Secret pattern in {fpath}"
