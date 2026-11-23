#!/usr/bin/env python3
"""
Self-contained Python script to build data hall model (hall_seed000_d000)
and route overhead MEP services in IFC4 using ifcopenshell.
"""

import sys
import os
import math
import ifcopenshell
import ifcopenshell.api
import numpy as np

def create_model():
    model = ifcopenshell.file(schema='IFC4')
    
    # Project setup
    project = model.create_entity(
        'IfcProject',
        GlobalId=ifcopenshell.guid.new(),
        Name='Data Center Hall MEP Routing - Hall Seed000 D000'
    )
    
    # Units: Millimetres for length
    unit_assignment = model.create_entity(
        'IfcUnitAssignment',
        Units=[
            model.create_entity('IfcSIUnit', UnitType='LENGTHUNIT', Prefix='MILLI', Name='METRE'),
            model.create_entity('IfcSIUnit', UnitType='PLANEANGLEUNIT', Name='RADIAN')
        ]
    )
    project.UnitsInContext = unit_assignment

    # Spatial structure: Site -> Building -> BuildingStorey
    site = model.create_entity('IfcSite', GlobalId=ifcopenshell.guid.new(), Name='Site')
    building = model.create_entity('IfcBuilding', GlobalId=ifcopenshell.guid.new(), Name='Data Center Building')
    storey = model.create_entity('IfcBuildingStorey', GlobalId=ifcopenshell.guid.new(), Name='Data Hall Level 1', Elevation=0.0)

    model.create_entity('IfcRelAggregates', GlobalId=ifcopenshell.guid.new(), RelatingObject=project, RelatedObjects=[site])
    model.create_entity('IfcRelAggregates', GlobalId=ifcopenshell.guid.new(), RelatingObject=site, RelatedObjects=[building])
    model.create_entity('IfcRelAggregates', GlobalId=ifcopenshell.guid.new(), RelatingObject=building, RelatedObjects=[storey])

    elements = []

    def create_placement(x_mm, y_mm, z_mm):
        tr = model.create_entity('IfcCartesianPoint', Coordinates=[float(x_mm) / 1000.0, float(y_mm) / 1000.0, float(z_mm) / 1000.0])
        axis23d = model.create_entity('IfcAxis2Placement3D', Location=tr)
        return model.create_entity('IfcLocalPlacement', RelativePlacement=axis23d)

    def create_box(w_mm, d_mm, h_mm):
        p1 = model.create_entity('IfcCartesianPoint', Coordinates=[-w_mm/2.0, -d_mm/2.0])
        p2 = model.create_entity('IfcCartesianPoint', Coordinates=[w_mm/2.0, -d_mm/2.0])
        p3 = model.create_entity('IfcCartesianPoint', Coordinates=[w_mm/2.0, d_mm/2.0])
        p4 = model.create_entity('IfcCartesianPoint', Coordinates=[-w_mm/2.0, d_mm/2.0])
        poly = model.create_entity('IfcPolyLoop', Polygon=[p1, p2, p3, p4])
        bound = model.create_entity('IfcFaceOuterBound', Bound=poly, Orientation=True)
        face = model.create_entity('IfcFace', Bounds=[bound])
        profile = model.create_entity('IfcArbitraryClosedProfileDef', ProfileType='AREA', OuterCurve=poly)
        
        dir_z = model.create_entity('IfcDirection', DirectionRatios=[0.0, 0.0, 1.0])
        pos = model.create_entity('IfcAxis2Placement3D', Location=model.create_entity('IfcCartesianPoint', Coordinates=[0.0, 0.0, 0.0]))
        extrusion = model.create_entity('IfcExtrudedAreaSolid', SweptArea=profile, ExtrudedDirection=dir_z, Depth=float(h_mm), Position=pos)
        shape_repr = model.create_entity('IfcShapeRepresentation', RepresentationIdentifier='Body', RepresentationType='SweptSolid', Items=[extrusion])
        prod_repr = model.create_entity('IfcProductDefinitionShape', Representations=[shape_repr])
        return prod_repr

    # Add Columns (4 columns)
    col_coords = [(2000, 2000), (25000, 2000), (2000, 19000), (25000, 19000)]
    for i, (cx, cy) in enumerate(col_coords):
        col = model.create_entity(
            'IfcColumn',
            GlobalId=ifcopenshell.guid.new(),
            Name=f'Column-{i+1}',
            ObjectPlacement=create_placement(cx, cy, 0),
            Representation=create_box(400, 400, 4000)
        )
        elements.append(col)

    # Add Racks (128 cabinets: 4 rows of 32)
    rack_w, rack_d, rack_h = 600, 1000, 2000
    for r in range(4):
        y_center = 5000 + r * 3500
        for c in range(32):
            x_center = 2500 + c * 700
            rack = model.create_entity(
                'IfcFurniture',
                GlobalId=ifcopenshell.guid.new(),
                Name=f'Rack-R{r+1}-C{c+1}',
                PredefinedType='USERDEFINED',
                ObjectType='Rack',
                ObjectPlacement=create_placement(x_center, y_center, 0),
                Representation=create_box(rack_w, rack_d, rack_h)
            )
            elements.append(rack)

    # Add CRAHs (4 units)
    crah_coords = [(3000, 1000), (24000, 1000), (3000, 20000), (24000, 20000)]
    for i, (crx, cry) in enumerate(crah_coords):
        crah = model.create_entity(
            'IfcEnergyConversionDevice',
            GlobalId=ifcopenshell.guid.new(),
            Name=f'CRAH-{i+1}',
            ObjectType='CRAH',
            ObjectPlacement=create_placement(crx, cry, 0),
            Representation=create_box(1200, 900, 2500)
        )
        elements.append(crah)

    # Add PDUs (2 units)
    pdu_coords = [(8000, 10500), (19000, 10500)]
    for i, (pux, puy) in enumerate(pdu_coords):
        pdu = model.create_entity(
            'IfcElectricDistributionBoard',
            GlobalId=ifcopenshell.guid.new(),
            Name=f'PDU-{i+1}',
            ObjectPlacement=create_placement(pux, puy, 0),
            Representation=create_box(1000, 1000, 2000)
        )
        elements.append(pdu)

    # Add Sprinkler Grid (Z=3800)
    for sx in range(4000, 25000, 4000):
        for sy in range(3000, 19000, 4000):
            spr = model.create_entity(
                'IfcFlowTerminal',
                GlobalId=ifcopenshell.guid.new(),
                Name=f'Sprinkler-{sx}-{sy}',
                ObjectType='Sprinkler',
                ObjectPlacement=create_placement(sx, sy, 3800),
                Representation=create_box(150, 150, 100)
            )
            elements.append(spr)

    # Overhead Services: Cable Tray, Busway, Chilled Water Pipe
    tray = model.create_entity(
        'IfcCableCarrierSegment',
        GlobalId=ifcopenshell.guid.new(),
        Name='Main-Cable-Tray',
        ObjectPlacement=create_placement(13500, 10500, 3200),
        Representation=create_box(24000, 600, 150)
    )
    elements.append(tray)

    busway = model.create_entity(
        'IfcCableCarrierSegment',
        GlobalId=ifcopenshell.guid.new(),
        Name='Main-Busway',
        ObjectPlacement=create_placement(13500, 10500, 3500),
        Representation=create_box(24000, 400, 150)
    )
    elements.append(busway)

    chw = model.create_entity(
        'IfcPipeSegment',
        GlobalId=ifcopenshell.guid.new(),
        Name='Main-CHW-Pipe',
        ObjectPlacement=create_placement(13500, 8000, 2900),
        Representation=create_box(24000, 300, 300)
    )
    elements.append(chw)

    rel = model.create_entity(
        'IfcRelContainedInSpatialStructure',
        GlobalId=ifcopenshell.guid.new(),
        RelatingStructure=storey,
        RelatedElements=elements
    )

    out_path = sys.argv[1] if len(sys.argv) > 1 else 'output/model.ifc'
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    model.write(out_path)
    print(f"Successfully wrote IFC model to {out_path} with {len(elements)} elements.")

if __name__ == '__main__':
    create_model()
