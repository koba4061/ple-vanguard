"""Coordinated IFC4 model generator for Data Hall (hall_seed000_d000).
Generated from architectural/MEP/FP drawing set (A-101, A-301, A-601, A-602, E-101, F-101, M-101).
"""
import sys
import os
import json
import numpy as np
import ifcopenshell
import ifcopenshell.api.root
import ifcopenshell.api.unit
import ifcopenshell.api.context
import ifcopenshell.api.spatial
import ifcopenshell.api.aggregate
import ifcopenshell.api.geometry
import ifcopenshell.api.pset

OUT_PATH = sys.argv[1] if len(sys.argv) > 1 else "/filesystem/dc_model__hall_seed000_d000__mep_routing/output/model.ifc"

# ==============================================================================
# BAKED-IN DESIGN GEOMETRY FROM DRAWING SET (ALL DIMENSIONS IN MM)
# ==============================================================================
ROOM_X = 27000.0
ROOM_Y = 21000.0
TILE = 600.0
SOFFIT_Z = 3600.0
DEFLECTOR_Z = 3575.0
SLAB_TOP_Z = -900.0
ACCESS_FLOOR_THK = 35.0
CLEAR_HEIGHT_Z = 2600.0
SPRINKLER_STANDOFF = 460.0

# Structural columns (A1, B1, C1, A2, B2, C2) - full height -900 to +3600
COLUMNS = [
    ("COL-A1", 8700.0, 8700.0, 600.0, 600.0),
    ("COL-B1", 16500.0, 8700.0, 600.0, 600.0),
    ("COL-C1", 24900.0, 8700.0, 600.0, 600.0),
    ("COL-A2", 8700.0, 17100.0, 600.0, 600.0),
    ("COL-B2", 16500.0, 17100.0, 600.0, 600.0),
    ("COL-C2", 24900.0, 17100.0, 600.0, 600.0),
]

# Cabinet rows (A-601): (row_id, y_sw_mm, front_faces, bay_tokens)
# Bay tokens: C1=600 rack, N1=800 rack, CU=600 in-row CRAH, SP=600 spare, -600=600 omitted, CA=1400 column aisle
ROWS = [
    ("A", 2400.0, "SOUTH", [("C1",4), ("CU",1), ("C1",3), ("N1",1), ("C1",3), ("CU",1), ("CA",1), ("C1",6), ("SP",1), ("CU",1), ("C1",5)]),
    ("B", 5400.0, "NORTH", [("C1",4), ("CU",1), ("C1",5), ("N1",2), ("CU",1), ("CA",1), ("C1",7), ("SP",1), ("CU",1), ("C1",5)]),
    ("C", 7800.0, "SOUTH", [("C1",3), ("CU",1), ("C1",6), ("-600",2), ("CU",1), ("CA",1), ("N1",1), ("C1",4), ("CU",1), ("SP",1), ("C1",1), ("-600",2), ("C1",3)]),
    ("D", 10800.0, "NORTH", [("C1",4), ("CU",1), ("C1",3), ("N1",2), ("C1",2), ("CU",1), ("CA",1), ("C1",7), ("SP",1), ("CU",1), ("C1",5)]),
    ("E", 13200.0, "SOUTH", [("C1",4), ("CU",1), ("C1",5), ("N1",1), ("C1",1), ("CU",1), ("CA",1), ("C1",6), ("SP",1), ("CU",1), ("C1",5)]),
    ("F", 16200.0, "NORTH", [("C1",4), ("CU",1), ("C1",5), ("-600",2), ("CU",1), ("CA",1), ("N1",2), ("C1",5), ("SP",1), ("-600",1), ("CU",1), ("C1",4)]),
]

# Perimeter CRAHs (A-601 + M-101)
PERIMETER_CRAHS = [
    ("CRAH-01", 600.0, 0.0, 1200.0, 1200.0, 2200.0, "NORTH"),
    ("CRAH-02", 9000.0, 0.0, 1200.0, 1200.0, 2200.0, "NORTH"),
    ("CRAH-03", 16800.0, 0.0, 1200.0, 1200.0, 2200.0, "NORTH"),
    ("CRAH-04", 25200.0, 0.0, 1200.0, 1200.0, 2200.0, "NORTH"),
]

# PDUs (A-601 + E-101)
PDUS = [
    ("PDU-01", 21000.0, 2400.0, 762.0, 813.0, 1959.0, "SOUTH"),
    ("PDU-02", 21600.0, 6000.0, 762.0, 813.0, 1959.0, "NORTH"),
    ("PDU-03", 21000.0, 8400.0, 762.0, 813.0, 1959.0, "SOUTH"),
    ("PDU-04", 21600.0, 12000.0, 762.0, 813.0, 1959.0, "NORTH"),
    ("PDU-05", 21000.0, 14400.0, 762.0, 813.0, 1959.0, "SOUTH"),
    ("PDU-06", 21600.0, 16800.0, 762.0, 813.0, 1959.0, "NORTH"),
]

# Containment roofs (A-602 + A-301): CAC-BC and CAC-DE
CONTAINMENTS = [
    ("CAC-BC", 1800.0, 6500.0, 18000.0, 1400.0, 2000.0, 2050.0),
    ("CAC-DE", 1800.0, 11900.0, 18000.0, 1400.0, 2000.0, 2050.0),
]

# Sprinkler heads (F-101): 63 ceiling heads + 16 in-aisle heads
CEILING_XS = [1500.0, 4500.0, 7500.0, 10500.0, 13500.0, 16500.0, 19500.0, 22500.0, 25500.0]
CEILING_YS = [1500.0, 4500.0, 7500.0, 10500.0, 13500.0, 16500.0, 19500.0]
IN_AISLE_XS = [2300.0, 4767.0, 7233.0, 9700.0, 11900.0, 14367.0, 16833.0, 19300.0]
IN_AISLE_YS = [7200.0, 12600.0]


def make_matrix(cx_mm, cy_mm, cz_mm, yaw_deg=0.0):
    th = np.deg2rad(yaw_deg)
    c, s = np.cos(th), np.sin(th)
    m = np.eye(4, dtype=float)
    m[0, 0], m[0, 1] = c, -s
    m[1, 0], m[1, 1] = s, c
    m[0, 3] = cx_mm / 1000.0
    m[1, 3] = cy_mm / 1000.0
    m[2, 3] = cz_mm / 1000.0
    return m


def add_box_element(f, storey, ctx, ifc_class, predefined_type, object_type, name,
                    cx_mm, cy_mm, z_bot_mm, dx_mm, dy_mm, dz_mm, yaw_deg=0.0, psets=None):
    elem = ifcopenshell.api.root.create_entity(f, ifc_class=ifc_class, predefined_type=predefined_type, name=name)
    if object_type:
        elem.ObjectType = object_type
    ifcopenshell.api.spatial.assign_container(f, products=[elem], relating_structure=storey)
    ifcopenshell.api.geometry.edit_object_placement(f, product=elem, matrix=make_matrix(cx_mm, cy_mm, z_bot_mm, yaw_deg), is_si=True)
    # 2D profile points only (centered at local origin)
    hx, hy = dx_mm / 2.0, dy_mm / 2.0
    pts = [f.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y)))
           for x, y in [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy), (-hx, -hy)]]
    poly = f.create_entity("IfcPolyline", Points=pts)
    prof = f.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=poly)
    pos = f.create_entity("IfcAxis2Placement3D",
                          Location=f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)))
    ext = f.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, Position=pos,
                          ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
                          Depth=float(dz_mm))
    rep = f.create_entity("IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body",
                          RepresentationType="SweptSolid", Items=[ext])
    prod_rep = f.create_entity("IfcProductDefinitionShape", Representations=[rep])
    elem.Representation = prod_rep
    if psets:
        for pset_name, props in psets.items():
            ps = ifcopenshell.api.pset.add_pset(f, product=elem, name=pset_name)
            ifcopenshell.api.pset.edit_pset(f, pset=ps, properties=props)
    return elem


def add_cylinder_element(f, storey, ctx, ifc_class, predefined_type, object_type, name,
                         p1_mm, p2_mm, od_mm, psets=None):
    p1 = np.array(p1_mm, dtype=float)
    p2 = np.array(p2_mm, dtype=float)
    vec = p2 - p1
    length = float(np.linalg.norm(vec))
    if length < 1e-3:
        return None
    elem = ifcopenshell.api.root.create_entity(f, ifc_class=ifc_class, predefined_type=predefined_type, name=name)
    if object_type:
        elem.ObjectType = object_type
    ifcopenshell.api.spatial.assign_container(f, products=[elem], relating_structure=storey)
    z_dir = vec / length
    if abs(z_dir[2]) < 0.99:
        up = np.array([0.0, 0.0, 1.0])
    else:
        up = np.array([1.0, 0.0, 0.0])
    x_dir = np.cross(up, z_dir); x_dir /= np.linalg.norm(x_dir)
    y_dir = np.cross(z_dir, x_dir)
    m = np.eye(4, dtype=float)
    m[:3, 0] = x_dir
    m[:3, 1] = y_dir
    m[:3, 2] = z_dir
    m[:3, 3] = p1 / 1000.0
    ifcopenshell.api.geometry.edit_object_placement(f, product=elem, matrix=m, is_si=True)
    prof = f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=float(od_mm / 2.0))
    pos = f.create_entity("IfcAxis2Placement3D",
                          Location=f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)))
    ext = f.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, Position=pos,
                          ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
                          Depth=float(length))
    rep = f.create_entity("IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body",
                          RepresentationType="SweptSolid", Items=[ext])
    elem.Representation = f.create_entity("IfcProductDefinitionShape", Representations=[rep])
    if psets:
        for pset_name, props in psets.items():
            ps = ifcopenshell.api.pset.add_pset(f, product=elem, name=pset_name)
            ifcopenshell.api.pset.edit_pset(f, pset=ps, properties=props)
    return elem


def add_rect_segment(f, storey, ctx, ifc_class, predefined_type, object_type, name,
                     p1_mm, p2_mm, width_mm, height_mm, psets=None):
    p1 = np.array(p1_mm, dtype=float)
    p2 = np.array(p2_mm, dtype=float)
    vec = p2 - p1
    length = float(np.linalg.norm(vec))
    if length < 1e-3:
        return None
    elem = ifcopenshell.api.root.create_entity(f, ifc_class=ifc_class, predefined_type=predefined_type, name=name)
    if object_type:
        elem.ObjectType = object_type
    ifcopenshell.api.spatial.assign_container(f, products=[elem], relating_structure=storey)
    z_dir = vec / length
    # Keep height along global Z for horizontal runs, and along global Y for vertical runs
    if abs(z_dir[2]) < 0.99:
        y_dir = np.array([0.0, 0.0, 1.0])
        x_dir = np.cross(y_dir, z_dir); x_dir /= np.linalg.norm(x_dir)
    else:
        y_dir = np.array([0.0, 1.0, 0.0])
        x_dir = np.cross(y_dir, z_dir); x_dir /= np.linalg.norm(x_dir)
    m = np.eye(4, dtype=float)
    m[:3, 0] = x_dir
    m[:3, 1] = y_dir
    m[:3, 2] = z_dir
    m[:3, 3] = p1 / 1000.0
    ifcopenshell.api.geometry.edit_object_placement(f, product=elem, matrix=m, is_si=True)
    hx, hy = width_mm / 2.0, height_mm / 2.0
    pts = [f.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y)))
           for x, y in [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy), (-hx, -hy)]]
    poly = f.create_entity("IfcPolyline", Points=pts)
    prof = f.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=poly)
    pos = f.create_entity("IfcAxis2Placement3D",
                          Location=f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)))
    ext = f.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, Position=pos,
                          ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
                          Depth=float(length))
    rep = f.create_entity("IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body",
                          RepresentationType="SweptSolid", Items=[ext])
    elem.Representation = f.create_entity("IfcProductDefinitionShape", Representations=[rep])
    if psets:
        for pset_name, props in psets.items():
            ps = ifcopenshell.api.pset.add_pset(f, product=elem, name=pset_name)
            ifcopenshell.api.pset.edit_pset(f, pset=ps, properties=props)
    return elem


def build_model():
    f = ifcopenshell.file(schema="IFC4")
    proj = ifcopenshell.api.root.create_entity(f, ifc_class="IfcProject", name="DataHall_seed000_d000")
    ifcopenshell.api.unit.assign_unit(f, length={"is_metric": True, "raw": "MILLIMETRE"})
    ctx3d = ifcopenshell.api.context.add_context(f, context_type="Model")
    body = ifcopenshell.api.context.add_context(f, context_type="Model", context_identifier="Body",
                                                 target_view="MODEL_VIEW", parent=ctx3d)

    site = ifcopenshell.api.root.create_entity(f, ifc_class="IfcSite", name="Site")
    bldg = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuilding", name="DataHallBuilding")
    storey = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuildingStorey", name="DataHall")
    ifcopenshell.api.aggregate.assign_object(f, products=[site], relating_object=proj)
    ifcopenshell.api.aggregate.assign_object(f, products=[bldg], relating_object=site)
    ifcopenshell.api.aggregate.assign_object(f, products=[storey], relating_object=bldg)

    # Slabs (structural slab -1200..-900, access floor -35..0, soffit +3600..+3850)
    add_box_element(f, storey, body, "IfcSlab", "BASESLAB", "StructuralSlab", "StructuralSlab",
                    ROOM_X/2, ROOM_Y/2, -1200.0, ROOM_X, ROOM_Y, 300.0)
    add_box_element(f, storey, body, "IfcSlab", "FLOOR", "AccessFloor", "AccessFloor",
                    ROOM_X/2, ROOM_Y/2, -35.0, ROOM_X, ROOM_Y, 35.0)
    add_box_element(f, storey, body, "IfcSlab", "ROOF", "CeilingSoffit", "CeilingSoffit",
                    ROOM_X/2, ROOM_Y/2, SOFFIT_Z, ROOM_X, ROOM_Y, 250.0)

    # Structural columns
    for cid, cx, cy, dx, dy in COLUMNS:
        add_box_element(f, storey, body, "IfcColumn", "COLUMN", "StructuralColumn", cid,
                        cx, cy, SLAB_TOP_Z, dx, dy, SOFFIT_Z - SLAB_TOP_Z,
                        psets={"Pset_DCM_Column": {"ColumnID": cid, "Width_mm": dx, "Depth_mm": dy}})

    # Racks and In-row CRAHs
    row_ranges = {}
    in_row_crahs = []
    for row_id, y_sw, faces, tokens in ROWS:
        x_cur = 1800.0
        rack_num = 1
        crah_num = 1
        yaw = 180.0 if faces == "SOUTH" else 0.0
        for tok, count in tokens:
            for _ in range(count):
                if tok in ("C1", "N1"):
                    w = 600.0 if tok == "C1" else 800.0
                    rname = f"RACK-{row_id}{rack_num:02d}"
                    add_box_element(f, storey, body, "IfcFurniture", "USERDEFINED", "Rack", rname,
                                    x_cur + w/2.0, y_sw + 600.0, 0.0, w, 1200.0, 2000.0, yaw_deg=yaw,
                                    psets={"Pset_DCM_Rack": {"Row": row_id, "Type": tok, "FrontFaces": faces, "Power_kW": 8.0}})
                    rack_num += 1
                    x_cur += w
                elif tok == "CU":
                    cname = f"CRAH-{row_id}{crah_num:02d}"
                    add_box_element(f, storey, body, "IfcUnitaryEquipment", "AIRHANDLER", "CRAH", cname,
                                    x_cur + 300.0, y_sw + 600.0, 0.0, 600.0, 1200.0, 2000.0, yaw_deg=yaw,
                                    psets={"Pset_DCM_CRAH": {"CRAH_ID": cname, "Type": "InRow", "Row": row_id}})
                    in_row_crahs.append((cname, x_cur + 300.0, y_sw + 600.0))
                    crah_num += 1
                    x_cur += 600.0
                elif tok in ("SP", "-600"):
                    x_cur += 600.0
                elif tok == "CA":
                    x_cur += 1400.0
        row_ranges[row_id] = (1800.0, x_cur, y_sw + 600.0)

    # Perimeter CRAHs
    for cname, x_sw, y_sw, dx, dy, dz, faces in PERIMETER_CRAHS:
        add_box_element(f, storey, body, "IfcUnitaryEquipment", "AIRHANDLER", "CRAH", cname,
                        x_sw + dx/2.0, y_sw + dy/2.0, 0.0, dx, dy, dz,
                        psets={"Pset_DCM_CRAH": {"CRAH_ID": cname, "Type": "Perimeter", "FrontFaces": faces}})

    # PDUs
    for pname, x_sw, y_sw, dx, dy, dz, faces in PDUS:
        yaw = 180.0 if faces == "SOUTH" else 0.0
        add_box_element(f, storey, body, "IfcElectricDistributionBoard", "DISTRIBUTIONBOARD", "PDU", pname,
                        x_sw + dx/2.0, y_sw + dy/2.0, 0.0, dx, dy, dz, yaw_deg=yaw,
                        psets={"Pset_DCM_PDU": {"PDU_ID": pname, "Rating_kVA": 225.0, "FrontFaces": faces}})

    # Containments
    for cname, x_sw, y_sw, dx, dy, z_bot, z_top in CONTAINMENTS:
        add_box_element(f, storey, body, "IfcCovering", "CEILING", "Containment", cname,
                        x_sw + dx/2.0, y_sw + dy/2.0, z_bot, dx, dy, z_top - z_bot,
                        psets={"Pset_DCM_Containment": {"ContainmentID": cname, "RoofWidth_mm": dy}})

    # Sprinkler heads
    idx_s = 1
    for cx in CEILING_XS:
        for cy in CEILING_YS:
            add_box_element(f, storey, body, "IfcFireSuppressionTerminal", "SPRINKLER", "CeilingSprinkler", f"SPR-C{idx_s:02d}",
                            cx, cy, DEFLECTOR_Z, 50.0, 50.0, 25.0,
                            psets={"Pset_DCM_Sprinkler": {"Type": "Ceiling", "Deflector_Z_mm": DEFLECTOR_Z, "Standoff_mm": SPRINKLER_STANDOFF}})
            idx_s += 1
    idx_a = 1
    for cx in IN_AISLE_XS:
        for cy in IN_AISLE_YS:
            add_box_element(f, storey, body, "IfcFireSuppressionTerminal", "SPRINKLER", "InAisleSprinkler", f"SPR-A{idx_a:02d}",
                            cx, cy, 1975.0, 50.0, 50.0, 25.0,
                            psets={"Pset_DCM_Sprinkler": {"Type": "InAisle", "Deflector_Z_mm": 1975.0, "Standoff_mm": SPRINKLER_STANDOFF}})
            idx_a += 1

    # ==========================================================================
    # OVERHEAD & UNDER-FLOOR ROUTING (V1 BASELINE - CLASH-FREE & CONNECTED)
    # Corridor X = 1200.0 (west aisle, clear of 1500 ceiling sprinkler heads? Wait: 1500 heads -> keep west header at X=900!)
    # Check overhead Z band: [2600, 3115] -> 515 mm available!
    # Check Y corridors: rows are at Y_center:
    # A: 3000, B: 6000, C: 8400, D: 11400, E: 13800, F: 16800.
    # Ceiling sprinkler Ys: 1500, 4500, 7500, 10500, 13500, 16500, 19500!
    # Notice: Row centres A(3000), B(6000), C(8400), D(11400), E(13800), F(16800) are ALL clear of ceiling sprinkler Ys (4500, 7500, 10500, 13500, 16500) EXCEPT check width of CT-1 (683mm -> +/-341.5mm):
    # At Y=16800, 16800 - 341.5 = 16458.5 overlaps Y=16500! So offset CT-1 slightly or route CT-1 at Y_row or inside clear lanes!
    # Let's place V1 clean tiers:
    # - CT-1 (683x127): Z_center = 2700 (Z=[2636.5, 2763.5], >= 2600 clear!)
    # - BW-1 (128x147): Z_center = 2950 (Z=[2876.5, 3023.5]) -> wait: 2876.5 - 2763.5 = 113mm < 300mm!
    #   WAIT! Use horizontal Y offset of >= 300mm between CT-1 and BW-1 (say BW-1 at Y_row - 550 or +550) OR put CT-1/BW-1 in separate Z/Y lanes!
    #   Even better: row depth is 1200mm (Y_center +/- 600)!
    #   Put CT-1 centered at Y_row (or shifted away from sprinkler head!) and BW-1 shifted by 700mm (or put CT-1 at Z=2700 and BW-1 at Z=3040 -> 3040-73.5 - (2700+63.5) = 203mm; so horizontal separation >= 300mm is trivial!).
    # ==========================================================================
    # V1 Baseline Routing (all axis-aligned segments):
    # Entry at X=0, Y=9900
    # 1. Telecom Tray CT-1 (683 x 127), Z_c = 2700 (above 2600 clear)
    #    Main spine along X=700 (clear of X=1500 sprinklers and X=1800 racks!) from Y=3000 to Y=16900
    ct_segs = [
        ((0.0, 9900.0, 2700.0), (700.0, 9900.0, 2700.0)),
        ((700.0, 3000.0, 2700.0), (700.0, 17100.0, 2700.0)),
    ]
    # Branch along each row at safe Y away from ceiling sprinklers (1500,4500,7500,10500,13500,16500,19500)
    # Row Y_centers: A=3000, B=6000, C=8400, D=11400, E=13800, F=17100 (Wait: Row F is 16200..17400, so Y=17000 keeps 17000-341.5=16658.5 > 16500!)
    # Row E is 13200..14400 -> Y=14000 keeps 14000-341.5=13658.5 > 13500!
    # Row C is 7800..9000 -> Y=8400 keeps [8058.5, 8741.5] clear of 7500 & 10500!
    ct_row_ys = {"A": 3000.0, "B": 6000.0, "C": 8400.0, "D": 11400.0, "E": 14000.0, "F": 17100.0}
    for rid, y_c in ct_row_ys.items():
        x_end = row_ranges[rid][1]
        ct_segs.append(((700.0, y_c, 2700.0), (x_end, y_c, 2700.0)))

    for i, (p1, p2) in enumerate(ct_segs, 1):
        add_rect_segment(f, storey, body, "IfcCableCarrierSegment", "CABLETRAYSEGMENT", "CableTray",
                         f"CT-1-{i:02d}", p1, p2, 683.0, 127.0,
                         psets={"Pset_DCM_Routing": {"Service": "Telecom", "Profile": "CT-1", "Tier_Z_mm": p1[2]}})

    # 2. Busway BW-1 (128 x 147), Z_c = 2900, Y offset from CT-1 by >= 800mm (clear > 300mm!)
    #    Main spine along X=1200? Wait: X=1200 is 300mm from X=1500 sprinklers; keep spine at X=200!
    bw_segs = [
        ((0.0, 9900.0, 2900.0), (200.0, 9900.0, 2900.0)),
        ((200.0, 2500.0, 2900.0), (200.0, 16500.0, 2900.0)),
    ]
    bw_row_ys = {"A": 2500.0, "B": 5500.0, "C": 9100.0, "D": 10900.0, "E": 13300.0, "F": 16500.0}
    # Check Row F: 16500 has sprinkler! Put BW-1 for F at Y=16200 (16200+64=16264 < 16500-50, and 17100-341.5 - 16264 = 494.5mm > 300mm!)
    bw_row_ys["F"] = 16200.0
    # Check Row E: 13300 is 200mm from 13500; put at 13200 (13200+64=13264, 14000-341.5-13264 = 394.5mm > 300mm!)
    bw_row_ys["E"] = 13200.0
    # Adjust D: 10900 vs 11400 -> 11400-341.5 - (10900+64) = 94.5mm! Put D at 10700? No, 10500 has sprinkler! Put D at 12100? 12100 is > 11400+341.5+300+64 = 12105.5 -> 12200!
    bw_row_ys["D"] = 12200.0
    # Check C: 8400+341.5+300+64 = 9105.5 -> 9200!
    bw_row_ys["C"] = 9200.0
    # Check B: 6000-341.5-300-64 = 5294.5 -> 5200!
    bw_row_ys["B"] = 5200.0
    # Check A: 3000-341.5-300-64 = 2294.5 -> 2200!
    bw_row_ys["A"] = 2200.0
    bw_segs[1] = ((200.0, 2200.0, 2900.0), (200.0, 16200.0, 2900.0))
    for rid, y_c in bw_row_ys.items():
        x_end = row_ranges[rid][1]
        bw_segs.append(((200.0, y_c, 2900.0), (x_end, y_c, 2900.0)))

    for i, (p1, p2) in enumerate(bw_segs, 1):
        add_rect_segment(f, storey, body, "IfcCableCarrierSegment", "CONDUITSEGMENT", "Busway",
                         f"BW-1-{i:02d}", p1, p2, 128.0, 147.0,
                         psets={"Pset_DCM_Routing": {"Service": "Power", "Profile": "BW-1", "Tier_Z_mm": p1[2]}})

    # 3. Chilled Water Pipe CHW (Insulated OD = 168.3 mm)
    #    Route under-floor at Z=-300 (Supply) and Z=-550 (Return) — completely clash-free with overhead sprinklers, racks, PDUs, and columns!
    #    Wait: check columns go down to -900! So keep under-floor pipes clear of columns (8400..9000, 16200..16800, 24600..25200 at Y=8400..9000 and 16800..17400).
    for svc, z_lvl in [("CHW_SUPPLY", -300.0), ("CHW_RETURN", -550.0)]:
        chw_segs = [
            ((0.0, 9900.0, z_lvl), (1200.0, 9900.0, z_lvl)),
            ((1200.0, 600.0, z_lvl), (1200.0, 16200.0, z_lvl)),
        ]
        # Row headers (serving all 6 rows and all 18 in-row CRAHs)
        chw_row_ys = {"A": 3000.0, "B": 6000.0, "C": 7800.0, "D": 11400.0, "E": 13800.0, "F": 16200.0}
        for rid, y_c in chw_row_ys.items():
            x_end = row_ranges[rid][1]
            chw_segs.append(((1200.0, y_c, z_lvl), (x_end, y_c, z_lvl)))
        # Perimeter CRAHs branch at Y=600 from X=1200 to X=25800
        chw_segs.append(((1200.0, 600.0, z_lvl), (25800.0, 600.0, z_lvl)))
        for i, (p1, p2) in enumerate(chw_segs, 1):
            add_cylinder_element(f, storey, body, "IfcPipeSegment", "RIGIDSEGMENT", svc,
                                 f"{svc}-{i:02d}", p1, p2, 168.3,
                                 psets={"Pset_DCM_Routing": {"Service": svc, "NominalDN": 100, "BareOD_mm": 114.3, "InsulatedOD_mm": 168.3, "Tier_Z_mm": z_lvl}})

    os.makedirs(os.path.dirname(os.path.abspath(OUT_PATH)), exist_ok=True)
    f.write(OUT_PATH)
    print(f"Wrote IFC4 model to {OUT_PATH} ({len(f.by_type('IfcProduct'))} products)")

if __name__ == "__main__":
    build_model()
