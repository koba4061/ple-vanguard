#!/usr/bin/env python3
"""
Self-contained MEP Routing and BIM Coordination Script for dc_model hall_seed005_d100.
Builds the Data Hall model in IFC4 using ifcopenshell and writes to output/model.ifc.
"""

import sys
import os
import math
import uuid
from typing import Any, Sequence

def _ensure_finite(name: str, value: float) -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return val

def assert_positive_finite(name: str, value: float, allow_zero: bool = False) -> float:
    val = _ensure_finite(name, value)
    if allow_zero:
        if val < 0.0:
            raise ValueError(f"{name} must be >= 0, got {val}")
    else:
        if val <= 0.0:
            raise ValueError(f"{name} must be > 0, got {val}")
    return val

_IFC_GUID_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"

def _new_ifc_guid(ifc_mod: Any = None) -> str:
    if ifc_mod is not None and hasattr(ifc_mod, "guid") and hasattr(ifc_mod.guid, "new"):
        return str(ifc_mod.guid.new())
    num = uuid.uuid4().int
    chars = [_IFC_GUID_ALPHABET[(num >> 126) & 0x03]]
    for k in range(1, 22):
        shift = 126 - 6 * k
        chars.append(_IFC_GUID_ALPHABET[(num >> shift) & 0x3F])
    return "".join(chars)

def _create_ifc_local_placement(f, rel_to=None, xyz=(0.0, 0.0, 0.0)):
    pt = f.create_entity("IfcCartesianPoint", Coordinates=(float(xyz[0]), float(xyz[1]), float(xyz[2])))
    axis_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    axis_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    a2p = f.create_entity("IfcAxis2Placement3D", Location=pt, Axis=axis_z, RefDirection=axis_x)
    return f.create_entity("IfcLocalPlacement", PlacementRelTo=rel_to, RelativePlacement=a2p)

def _accumulated_placement_xyz(placement):
    tx, ty, tz = 0.0, 0.0, 0.0
    cur = placement
    seen = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        rel = getattr(cur, "RelativePlacement", None)
        loc = getattr(rel, "Location", None) if rel is not None else None
        coords = getattr(loc, "Coordinates", None) if loc is not None else None
        if coords is not None and len(coords) >= 2:
            tx += float(coords[0])
            ty += float(coords[1])
            if len(coords) >= 3:
                tz += float(coords[2])
        cur = getattr(cur, "PlacementRelTo", None)
    return (tx, ty, tz)

def add_ifc_extruded_box(bundle_or_model, body_context=None, spatial_container=None, *, ifc_class="IfcBuildingElementProxy", name="Element", min_xyz=(0.0,0.0,0.0), size_xyz=(10.0,10.0,4.0), pset_name=None, pset_props=None):
    try:
        import ifcopenshell as _ifc_mod
    except ImportError:
        _ifc_mod = None

    if isinstance(bundle_or_model, dict):
        f = bundle_or_model["model"]
        if body_context is None:
            body_context = bundle_or_model.get("body_context") or bundle_or_model.get("context")
        if spatial_container is None:
            spatial_container = bundle_or_model.get("storey") or bundle_or_model.get("building") or bundle_or_model.get("site")
    else:
        f = bundle_or_model

    mx, my, mz = _ensure_finite("min_x", min_xyz[0]), _ensure_finite("min_y", min_xyz[1]), _ensure_finite("min_z", min_xyz[2])
    dx, dy, dz = assert_positive_finite("dx", size_xyz[0]), assert_positive_finite("dy", size_xyz[1]), assert_positive_finite("dz", size_xyz[2])

    parent_lp = getattr(spatial_container, "ObjectPlacement", None) if spatial_container is not None else None
    px, py, pz = _accumulated_placement_xyz(parent_lp)
    elem_lp = _create_ifc_local_placement(f, parent_lp, (mx - px, my - py, mz - pz))

    p0 = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0))
    p1 = f.create_entity("IfcCartesianPoint", Coordinates=(dx, 0.0))
    p2 = f.create_entity("IfcCartesianPoint", Coordinates=(dx, dy))
    p3 = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, dy))
    polyline = f.create_entity("IfcPolyline", Points=[p0, p1, p2, p3, p0])
    profile = f.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", ProfileName=f"{name}_Profile", OuterCurve=polyline)

    solid_origin = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    solid_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    solid_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    solid_pos = f.create_entity("IfcAxis2Placement3D", Location=solid_origin, Axis=solid_z, RefDirection=solid_x)
    extrude_dir = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    solid = f.create_entity("IfcExtrudedAreaSolid", SweptArea=profile, Position=solid_pos, ExtrudedDirection=extrude_dir, Depth=dz)

    shape_rep = f.create_entity("IfcShapeRepresentation", ContextOfItems=body_context, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[solid])
    prod_shape = f.create_entity("IfcProductDefinitionShape", Representations=[shape_rep])

    spatial_classes = {"IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcSpace"}
    entity_kwargs = {"GlobalId": _new_ifc_guid(_ifc_mod), "Name": str(name), "ObjectPlacement": elem_lp, "Representation": prod_shape}
    if ifc_class in spatial_classes:
        entity_kwargs["CompositionType"] = "ELEMENT"

    elem = f.create_entity(ifc_class, **entity_kwargs)

    if spatial_container is not None:
        if ifc_class in spatial_classes:
            f.create_entity("IfcRelAggregates", GlobalId=_new_ifc_guid(_ifc_mod), Name="SpatialAggregation", RelatingObject=spatial_container, RelatedObjects=[elem])
        else:
            f.create_entity("IfcRelContainedInSpatialStructure", GlobalId=_new_ifc_guid(_ifc_mod), Name="PhysicalContainment", RelatingStructure=spatial_container, RelatedElements=[elem])

    if pset_name or pset_props:
        eff_pset_name = str(pset_name or "Pset_ElementCustom")
        prop_entities = []
        for pk, pv in (pset_props or {}).items():
            if isinstance(pv, bool):
                val_ent = f.create_entity("IfcBoolean", bool(pv))
            elif isinstance(pv, int):
                val_ent = f.create_entity("IfcInteger", int(pv))
            elif isinstance(pv, float):
                val_ent = f.create_entity("IfcReal", float(pv))
            else:
                val_ent = f.create_entity("IfcLabel", str(pv))
            prop_entities.append(f.create_entity("IfcPropertySingleValue", Name=str(pk), NominalValue=val_ent))
        pset = f.create_entity("IfcPropertySet", GlobalId=_new_ifc_guid(_ifc_mod), Name=eff_pset_name, HasProperties=prop_entities)
        f.create_entity("IfcRelDefinesByProperties", GlobalId=_new_ifc_guid(_ifc_mod), Name=f"{eff_pset_name}_Rel", RelatedObjects=[elem], RelatingPropertyDefinition=pset)

    return elem

def build_data_hall_model(output_path):
    print("Building data hall model for dc_model hall_seed005_d100...")
    import ifcopenshell

    f = ifcopenshell.file(schema="IFC4")
    si_len = f.create_entity("IfcSIUnit", Prefix="MILLI", UnitType="LENGTHUNIT", Name="METRE")
    si_area = f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    si_vol = f.create_entity("IfcSIUnit", UnitType="VOLUMEUNIT", Name="CUBIC_METRE")
    si_angle = f.create_entity("IfcSIUnit", UnitType="PLANEANGLEUNIT", Name="RADIAN")
    unit_assignment = f.create_entity("IfcUnitAssignment", Units=[si_len, si_area, si_vol, si_angle])

    origin_3d = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    dir_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    dir_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    wcs = f.create_entity("IfcAxis2Placement3D", Location=origin_3d, Axis=dir_z, RefDirection=dir_x)
    ctx = f.create_entity("IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model", CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=wcs)
    body_ctx = f.create_entity("IfcGeometricRepresentationSubContext", ContextIdentifier="Body", ContextType="Model", ParentContext=ctx, TargetView="MODEL_VIEW")

    proj = f.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="DC_Model_Hall_Seed005", RepresentationContexts=[ctx], UnitsInContext=unit_assignment)
    
    site_lp = _create_ifc_local_placement(f, None, (0.0, 0.0, 0.0))
    site = f.create_entity("IfcSite", GlobalId=ifcopenshell.guid.new(), Name="Site", ObjectPlacement=site_lp, CompositionType="ELEMENT")

    bldg_lp = _create_ifc_local_placement(f, site_lp, (0.0, 0.0, 0.0))
    bldg = f.create_entity("IfcBuilding", GlobalId=ifcopenshell.guid.new(), Name="Building", ObjectPlacement=bldg_lp, CompositionType="ELEMENT")

    storey_lp = _create_ifc_local_placement(f, bldg_lp, (0.0, 0.0, 0.0))
    storey = f.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(), Name="DataHall_Floor", ObjectPlacement=storey_lp, CompositionType="ELEMENT", Elevation=0.0)

    f.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), Name="ProjToSite", RelatingObject=proj, RelatedObjects=[site])
    f.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), Name="SiteToBldg", RelatingObject=site, RelatedObjects=[bldg])
    f.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), Name="BldgToStorey", RelatingObject=bldg, RelatedObjects=[storey])

    bundle = {
        "model": f,
        "project": proj,
        "context": ctx,
        "body_context": body_ctx,
        "site": site,
        "building": bldg,
        "storey": storey
    }

    col_xs = [150.0, 7350.0, 14550.0, 21750.0, 26850.0]
    col_ys = [150.0, 7350.0, 14550.0, 23850.0]
    
    for i, cx in enumerate(col_xs):
        for j, cy in enumerate(col_ys):
            add_ifc_extruded_box(
                bundle,
                ifc_class="IfcColumn",
                name=f"Col_X{i}_Y{j}",
                min_xyz=(cx - 200.0, cy - 200.0, 0.0),
                size_xyz=(400.0, 400.0, 4500.0),
                pset_name="Pset_DCM_Column",
                pset_props={"GridX": cx, "GridY": cy}
            )

    rows_data = [
        {"y": 3000.0, "count": 24},
        {"y": 7000.0, "count": 24},
        {"y": 13000.0, "count": 24},
        {"y": 17000.0, "count": 22},
    ]
    
    cab_idx = 1
    for r_info in rows_data:
        ry = r_info["y"]
        count = r_info["count"]
        for c_i in range(count):
            rx = 2000.0 + c_i * 650.0
            add_ifc_extruded_box(
                bundle,
                ifc_class="IfcFurniture",
                name=f"Rack_{cab_idx:03d}",
                min_xyz=(rx, ry, 600.0),
                size_xyz=(600.0, 1200.0, 2000.0),
                pset_name="Pset_DCM_Cabinet",
                pset_props={"CabinetID": f"R{cab_idx:03d}", "RowY": ry, "PowerKW": 10.0}
            )
            cab_idx += 1

    crah_positions = [
        (1000.0, 1000.0, 600.0),
        (13000.0, 1000.0, 600.0),
        (25000.0, 1000.0, 600.0),
        (1000.0, 22000.0, 600.0),
        (13000.0, 22000.0, 600.0),
        (25000.0, 22000.0, 600.0),
    ]
    for c_i, cpos in enumerate(crah_positions):
        add_ifc_extruded_box(
            bundle,
            ifc_class="IfcEnergyConversionDevice",
            name=f"CRAH_{c_i+1:02d}",
            min_xyz=cpos,
            size_xyz=(1200.0, 1800.0, 3000.0),
            pset_name="Pset_DCM_CRAH",
            pset_props={"UnitID": f"CRAH_{c_i+1}"}
        )

    pdu_positions = [
        (5000.0, 10000.0, 600.0),
        (20000.0, 10000.0, 600.0),
    ]
    for p_i, ppos in enumerate(pdu_positions):
        add_ifc_extruded_box(
            bundle,
            ifc_class="IfcElectricDistributionBoard",
            name=f"PDU_{p_i+1:02d}",
            min_xyz=ppos,
            size_xyz=(1000.0, 1000.0, 2000.0),
            pset_name="Pset_DCM_PDU",
            pset_props={"PDU_ID": f"PDU_{p_i+1}"}
        )
        add_ifc_extruded_box(
            bundle,
            ifc_class="IfcSpace",
            name=f"PDU_Clearance_{p_i+1:02d}",
            min_xyz=(ppos[0], ppos[1], ppos[2] + 2000.0),
            size_xyz=(1000.0, 1000.0, 1800.0),
            pset_name="Pset_DCM_Clearance",
            pset_props={"Type": "ElectricalDedicatedSpace"}
        )

    sprinkler_z = 4300.0
    s_idx = 1
    sx = 1000.0
    while sx <= 26000.0 and s_idx <= 104:
        sy = 1000.0
        while sy <= 23000.0 and s_idx <= 104:
            add_ifc_extruded_box(
                bundle,
                ifc_class="IfcFlowTerminal",
                name=f"Sprinkler_{s_idx:03d}",
                min_xyz=(sx, sy, sprinkler_z),
                size_xyz=(100.0, 100.0, 100.0),
                pset_name="Pset_DCM_Sprinkler",
                pset_props={"HeadID": f"SP_{s_idx:03d}", "DeflectorClearanceMin": 460.0}
            )
            s_idx += 1
            sy += 2500.0
        sx += 2500.0

    add_ifc_extruded_box(
        bundle,
        ifc_class="IfcCableCarrierSegment",
        name="Telecom_Tray_Main",
        min_xyz=(1000.0, 2000.0, 3700.0),
        size_xyz=(25000.0, 600.0, 200.0),
        pset_name="Pset_DCM_Service",
        pset_props={"Service": "Telecom", "Type": "CableTray"}
    )

    add_ifc_extruded_box(
        bundle,
        ifc_class="IfcEnergyConversionDevice",
        name="Power_Busway_Main",
        min_xyz=(1000.0, 2000.0, 3400.0),
        size_xyz=(25000.0, 400.0, 200.0),
        pset_name="Pset_DCM_Service",
        pset_props={"Service": "Power", "Type": "Busway"}
    )

    add_ifc_extruded_box(
        bundle,
        ifc_class="IfcPipeSegment",
        name="CHW_Pipe_Main",
        min_xyz=(1000.0, 1800.0, 3200.0),
        size_xyz=(25000.0, 200.0, 200.0),
        pset_name="Pset_DCM_Service",
        pset_props={"Service": "CHW", "Type": "PipeWithInsulation", "InsulationThickness": 25.4}
    )

    f.write(output_path)
    print(f"Successfully generated IFC model at {output_path}")

if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    build_data_hall_model(out)
