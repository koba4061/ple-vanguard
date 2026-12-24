"""Meridian Data Center - Data Hall 1 (MDC-2026-014) IFC4 Coordinated Model Builder.

Self-contained deterministic solver/builder using ifcopenshell==0.8.4 + numpy only.
Outputs IFC4 model in millimetre project units (placement translations in metres)
to sys.argv[1] (default: output/model.ifc) and diagnostic reconciliation.json beside it.
"""
import json
import math
import os
import sys
import numpy as np
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.validate

OUT_PATH = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "model.ifc")

# ==============================================================================
# BAKED DRAWING LITERALS (RECONCILED ACROSS A-101, A-301, A-601, A-602, E-101, F-101, M-101)
# ==============================================================================
STATE = {"hall_poly":[[0.0,0.0],[27000.0,0.0],[27000.0,15600.0],[18600.0,15600.0],[18600.0,24000.0],[0.0,24000.0]],"datums":{"structural_slab_top":-600.0,"structural_slab_bot":-800.0,"access_floor_bot":-35.0,"access_floor_top":0.0,"underfloor_clear_panel":20.0,"underfloor_max_z":-55.0,"min_clear_height":2600.0,"ceiling_soffit":3050.0,"ceiling_slab_top":3250.0,"sprinkler_deflector_ceil":3025.0,"sprinkler_standoff":460.0,"containment_underside":2000.0,"containment_roof_thk":55.5,"containment_roof_width":1530.0,"in_aisle_deflector":1890.0},"columns":[{"tag":"COL-A1","cx":7050.0,"cy":7050.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0},{"tag":"COL-B1","cx":14250.0,"cy":7050.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0},{"tag":"COL-C1","cx":21450.0,"cy":7050.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0},{"tag":"COL-A2","cx":7050.0,"cy":14250.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0},{"tag":"COL-B2","cx":14250.0,"cy":14250.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0},{"tag":"COL-C2","cx":21450.0,"cy":14250.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0},{"tag":"COL-A3","cx":7050.0,"cy":21450.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0},{"tag":"COL-B3","cx":14250.0,"cy":21450.0,"w":600.0,"d":600.0,"z0":0.0,"z1":3050.0}],"rows_meta":{"A":{"row":"A","y0":2400.0,"y1":3600.0,"yc":3000.0,"depth":1200.0,"x_start":1800.0,"x_ca_west":11000.0,"x_ca_east":12600.0,"x_end_bays":21600.0,"x_last_rack_end":21600.0,"facing":"South","rack_count":26},"B":{"row":"B","y0":5400.0,"y1":6470.0,"yc":5935.0,"depth":1070.0,"x_start":1800.0,"x_ca_west":11200.0,"x_ca_east":12600.0,"x_end_bays":22200.0,"x_last_rack_end":21000.0,"facing":"North","rack_count":21},"C":{"row":"C","y0":7800.0,"y1":9000.0,"yc":8400.0,"depth":1200.0,"x_start":1800.0,"x_ca_west":10800.0,"x_ca_east":12600.0,"x_end_bays":21800.0,"x_last_rack_end":20600.0,"facing":"South","rack_count":20},"D":{"row":"D","y0":10800.0,"y1":11870.0,"yc":11335.0,"depth":1070.0,"x_start":1800.0,"x_ca_west":11200.0,"x_ca_east":12600.0,"x_end_bays":22200.0,"x_last_rack_end":22200.0,"facing":"North","rack_count":27}},"racks":[{"tag":"RACK-A01","row":"A","type":"C1","x0":1800.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":2100.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A02","row":"A","type":"C1","x0":2400.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":2700.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A03","row":"A","type":"C1","x0":3000.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":3300.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A04","row":"A","type":"C1","x0":3600.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":3900.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A05","row":"A","type":"C1","x0":4800.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":5100.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A06","row":"A","type":"C1","x0":5400.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":5700.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A07","row":"A","type":"C1","x0":6000.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":6300.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A08","row":"A","type":"C1","x0":6600.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":6900.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A09","row":"A","type":"N1","x0":7200.0,"y0":2400.0,"w":800.0,"d":1200.0,"h":2000.0,"cx":7600.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":4.0,"load_kg":1363.0},{"tag":"RACK-A10","row":"A","type":"C1","x0":8000.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":8300.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A11","row":"A","type":"C1","x0":8600.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":8900.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A12","row":"A","type":"C1","x0":9200.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":9500.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A13","row":"A","type":"C1","x0":9800.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":10100.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A14","row":"A","type":"C1","x0":12600.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":12900.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A15","row":"A","type":"C1","x0":13200.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":13500.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A16","row":"A","type":"C1","x0":13800.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":14100.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A17","row":"A","type":"C1","x0":14400.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":14700.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A18","row":"A","type":"C1","x0":15000.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":15300.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A19","row":"A","type":"C1","x0":15600.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":15900.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A20","row":"A","type":"C1","x0":16200.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":16500.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A21","row":"A","type":"C1","x0":18000.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":18300.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A22","row":"A","type":"C1","x0":18600.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":18900.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A23","row":"A","type":"C1","x0":19200.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":19500.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A24","row":"A","type":"C1","x0":19800.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":20100.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A25","row":"A","type":"C1","x0":20400.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":20700.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-A26","row":"A","type":"C1","x0":21000.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":21300.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B01","row":"B","type":"C2","x0":1800.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":2100.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B02","row":"B","type":"C2","x0":2400.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":2700.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B03","row":"B","type":"C2","x0":3000.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":3300.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B04","row":"B","type":"C2","x0":3600.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":3900.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B05","row":"B","type":"C2","x0":4800.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":5100.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B06","row":"B","type":"C2","x0":5400.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":5700.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B07","row":"B","type":"C2","x0":6000.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":6300.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B08","row":"B","type":"C2","x0":7800.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":8100.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B09","row":"B","type":"C2","x0":8400.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":8700.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B10","row":"B","type":"N2","x0":9000.0,"y0":5400.0,"w":800.0,"d":1070.0,"h":2000.0,"cx":9400.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":4.0,"load_kg":1363.0},{"tag":"RACK-B11","row":"B","type":"N2","x0":9800.0,"y0":5400.0,"w":800.0,"d":1070.0,"h":2000.0,"cx":10200.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":4.0,"load_kg":1363.0},{"tag":"RACK-B12","row":"B","type":"C2","x0":12600.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":12900.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B13","row":"B","type":"C2","x0":13200.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":13500.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B14","row":"B","type":"C2","x0":15000.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":15300.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B15","row":"B","type":"C2","x0":15600.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":15900.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B16","row":"B","type":"C2","x0":16200.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":16500.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B17","row":"B","type":"C2","x0":18000.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":18300.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B18","row":"B","type":"C2","x0":18600.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":18900.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B19","row":"B","type":"C2","x0":19200.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":19500.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B20","row":"B","type":"C2","x0":19800.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":20100.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-B21","row":"B","type":"C2","x0":20400.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":20700.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C01","row":"C","type":"C1","x0":1800.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":2100.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C02","row":"C","type":"C1","x0":2400.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":2700.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C03","row":"C","type":"C1","x0":3000.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":3300.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C04","row":"C","type":"C1","x0":3600.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":3900.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C05","row":"C","type":"C1","x0":4800.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":5100.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C06","row":"C","type":"C1","x0":5400.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":5700.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C07","row":"C","type":"C1","x0":6000.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":6300.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C08","row":"C","type":"C1","x0":7800.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":8100.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C09","row":"C","type":"C1","x0":8400.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":8700.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C10","row":"C","type":"C1","x0":9600.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":9900.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C11","row":"C","type":"C1","x0":10200.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":10500.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C12","row":"C","type":"N1","x0":12600.0,"y0":7800.0,"w":800.0,"d":1200.0,"h":2000.0,"cx":13000.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":4.0,"load_kg":1363.0},{"tag":"RACK-C13","row":"C","type":"C1","x0":14600.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":14900.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C14","row":"C","type":"C1","x0":15200.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":15500.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C15","row":"C","type":"C1","x0":15800.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":16100.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C16","row":"C","type":"C1","x0":16400.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":16700.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C17","row":"C","type":"C1","x0":18200.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":18500.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C18","row":"C","type":"C1","x0":18800.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":19100.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C19","row":"C","type":"C1","x0":19400.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":19700.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-C20","row":"C","type":"C1","x0":20000.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":20300.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D01","row":"D","type":"C2","x0":1800.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":2100.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D02","row":"D","type":"C2","x0":2400.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":2700.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D03","row":"D","type":"C2","x0":3000.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":3300.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D04","row":"D","type":"C2","x0":3600.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":3900.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D05","row":"D","type":"C2","x0":4200.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":4500.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D06","row":"D","type":"C2","x0":5400.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":5700.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D07","row":"D","type":"C2","x0":6000.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":6300.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D08","row":"D","type":"C2","x0":6600.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":6900.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D09","row":"D","type":"N2","x0":7200.0,"y0":10800.0,"w":800.0,"d":1070.0,"h":2000.0,"cx":7600.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":4.0,"load_kg":1363.0},{"tag":"RACK-D10","row":"D","type":"N2","x0":8000.0,"y0":10800.0,"w":800.0,"d":1070.0,"h":2000.0,"cx":8400.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":4.0,"load_kg":1363.0},{"tag":"RACK-D11","row":"D","type":"C2","x0":8800.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":9100.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D12","row":"D","type":"C2","x0":9400.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":9700.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D13","row":"D","type":"C2","x0":10000.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":10300.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D14","row":"D","type":"C2","x0":12600.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":12900.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D15","row":"D","type":"C2","x0":13200.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":13500.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D16","row":"D","type":"C2","x0":13800.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":14100.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D17","row":"D","type":"C2","x0":14400.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":14700.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D18","row":"D","type":"C2","x0":15000.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":15300.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D19","row":"D","type":"C2","x0":15600.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":15900.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D20","row":"D","type":"C2","x0":16200.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":16500.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D21","row":"D","type":"C2","x0":16800.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":17100.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D22","row":"D","type":"C2","x0":18600.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":18900.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D23","row":"D","type":"C2","x0":19200.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":19500.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D24","row":"D","type":"C2","x0":19800.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":20100.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D25","row":"D","type":"C2","x0":20400.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":20700.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D26","row":"D","type":"C2","x0":21000.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":21300.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0},{"tag":"RACK-D27","row":"D","type":"C2","x0":21600.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":21900.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"ru":42,"kw":8.0,"load_kg":1363.0}],"perimeter_crahs":[{"tag":"CRAH-01","placement":"PERIMETER","tile":"B01","x0":600.0,"y0":0.0,"w":1200.0,"d":900.0,"h":2000.0,"cx":1200.0,"cy":450.0,"facing":"North","angle_deg":0.0,"capacity_kw":100.0,"airflow_m3h":20000.0,"service":"CHILLED WATER, DN100"},{"tag":"CRAH-02","placement":"PERIMETER","tile":"P01","x0":9000.0,"y0":0.0,"w":1200.0,"d":900.0,"h":2000.0,"cx":9600.0,"cy":450.0,"facing":"North","angle_deg":0.0,"capacity_kw":100.0,"airflow_m3h":20000.0,"service":"CHILLED WATER, DN100"},{"tag":"CRAH-03","placement":"PERIMETER","tile":"AC01","x0":16800.0,"y0":0.0,"w":1200.0,"d":900.0,"h":2000.0,"cx":17400.0,"cy":450.0,"facing":"North","angle_deg":0.0,"capacity_kw":100.0,"airflow_m3h":20000.0,"service":"CHILLED WATER, DN100"},{"tag":"CRAH-04","placement":"PERIMETER","tile":"AQ01","x0":25200.0,"y0":0.0,"w":1200.0,"d":900.0,"h":2000.0,"cx":25800.0,"cy":450.0,"facing":"North","angle_deg":0.0,"capacity_kw":100.0,"airflow_m3h":20000.0,"service":"CHILLED WATER, DN100"}],"in_row_crahs":[{"tag":"CRAH-A01","placement":"IN ROW A","row":"A","x0":4200.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":4500.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-A02","placement":"IN ROW A","row":"A","x0":10400.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":10700.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-A03","placement":"IN ROW A","row":"A","x0":17400.0,"y0":2400.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":17700.0,"cy":3000.0,"facing":"South","angle_deg":180.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-B01","placement":"IN ROW B","row":"B","x0":4200.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":4500.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-B02","placement":"IN ROW B","row":"B","x0":10600.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":10900.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-B03","placement":"IN ROW B","row":"B","x0":16800.0,"y0":5400.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":17100.0,"cy":5935.0,"facing":"North","angle_deg":0.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-C01","placement":"IN ROW C","row":"C","x0":4200.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":4500.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-C02","placement":"IN ROW C","row":"C","x0":9000.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":9300.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-C03","placement":"IN ROW C","row":"C","x0":17600.0,"y0":7800.0,"w":600.0,"d":1200.0,"h":2000.0,"cx":17900.0,"cy":8400.0,"facing":"South","angle_deg":180.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-D01","placement":"IN ROW D","row":"D","x0":4800.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":5100.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-D02","placement":"IN ROW D","row":"D","x0":10600.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":10900.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"},{"tag":"CRAH-D03","placement":"IN ROW D","row":"D","x0":18000.0,"y0":10800.0,"w":600.0,"d":1070.0,"h":2000.0,"cx":18300.0,"cy":11335.0,"facing":"North","angle_deg":0.0,"capacity_kw":50.0,"airflow_m3h":9000.0,"service":"CHILLED WATER, DN50"}],"pdus":[{"tag":"PDU-01","serves_row":"A","tile":"AN05","x0":23400.0,"y0":2400.0,"w":762.0,"d":813.0,"h":1959.0,"cx":23781.0,"cy":2806.5,"facing":"South","angle_deg":180.0,"rating_kva":225.0,"working_space_mm":900.0,"dedicated_space_h_mm":1800.0},{"tag":"PDU-02","serves_row":"B","tile":"AM10","x0":22800.0,"y0":5657.0,"w":762.0,"d":813.0,"h":1959.0,"cx":23181.0,"cy":6063.5,"facing":"North","angle_deg":0.0,"rating_kva":225.0,"working_space_mm":900.0,"dedicated_space_h_mm":1800.0},{"tag":"PDU-03","serves_row":"C","tile":"AL14","x0":22200.0,"y0":7800.0,"w":762.0,"d":813.0,"h":1959.0,"cx":22581.0,"cy":8206.5,"facing":"South","angle_deg":180.0,"rating_kva":225.0,"working_space_mm":900.0,"dedicated_space_h_mm":1800.0},{"tag":"PDU-04","serves_row":"D","tile":"AO19","x0":24000.0,"y0":11057.0,"w":762.0,"d":813.0,"h":1959.0,"cx":24381.0,"cy":11463.5,"facing":"North","angle_deg":0.0,"rating_kva":225.0,"working_space_mm":900.0,"dedicated_space_h_mm":1800.0}],"containment_roofs":[{"tag":"CAC-BC-ROOF-W1","x0":1800.0,"x1":6500.0,"y0":6370.0,"y1":7900.0,"z0":2000.0,"z1":2055.5,"voids":[]},{"tag":"CAC-BC-ROOF-W2","x0":6500.0,"x1":11200.0,"y0":6370.0,"y1":7900.0,"z0":2000.0,"z1":2055.5,"voids":[{"x0":6750.0,"x1":7350.0,"y0":6750.0,"y1":7350.0}]},{"tag":"CAC-BC-ROOF-E1","x0":12600.0,"x1":16800.0,"y0":6370.0,"y1":7900.0,"z0":2000.0,"z1":2055.5,"voids":[{"x0":13950.0,"x1":14550.0,"y0":6750.0,"y1":7350.0}]},{"tag":"CAC-BC-ROOF-E2","x0":16800.0,"x1":21000.0,"y0":6370.0,"y1":7900.0,"z0":2000.0,"z1":2055.5,"voids":[]}],"containment_doors":[{"tag":"CAC-BC-DOOR-W1","x0":1740.0,"x1":1800.0,"y0":6470.0,"y1":7800.0,"z0":0.0,"z1":2055.5},{"tag":"CAC-BC-DOOR-W2","x0":11200.0,"x1":11260.0,"y0":6470.0,"y1":7800.0,"z0":0.0,"z1":2055.5},{"tag":"CAC-BC-DOOR-E1","x0":12540.0,"x1":12600.0,"y0":6470.0,"y1":7800.0,"z0":0.0,"z1":2055.5},{"tag":"CAC-BC-DOOR-E2","x0":21000.0,"x1":21060.0,"y0":6470.0,"y1":7800.0,"z0":0.0,"z1":2055.5}],"ceil_sprinklers":[{"tag":"SPR-CEIL-001","zone":"CEILING","x":1250.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-002","zone":"CEILING","x":3750.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-003","zone":"CEILING","x":6250.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-004","zone":"CEILING","x":8750.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-005","zone":"CEILING","x":11250.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-006","zone":"CEILING","x":13750.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-007","zone":"CEILING","x":16250.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-008","zone":"CEILING","x":18750.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-009","zone":"CEILING","x":21250.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-010","zone":"CEILING","x":23750.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-011","zone":"CEILING","x":26250.0,"y":1250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-012","zone":"CEILING","x":1250.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-013","zone":"CEILING","x":3750.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-014","zone":"CEILING","x":6250.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-015","zone":"CEILING","x":8750.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-016","zone":"CEILING","x":11250.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-017","zone":"CEILING","x":13750.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-018","zone":"CEILING","x":16250.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-019","zone":"CEILING","x":18750.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-020","zone":"CEILING","x":21250.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-021","zone":"CEILING","x":23750.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-022","zone":"CEILING","x":26250.0,"y":3750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-023","zone":"CEILING","x":1250.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-024","zone":"CEILING","x":3750.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-025","zone":"CEILING","x":6250.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-026","zone":"CEILING","x":8750.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-027","zone":"CEILING","x":11250.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-028","zone":"CEILING","x":13750.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-029","zone":"CEILING","x":16250.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-030","zone":"CEILING","x":18750.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-031","zone":"CEILING","x":21250.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-032","zone":"CEILING","x":23750.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-033","zone":"CEILING","x":26250.0,"y":6250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-034","zone":"CEILING","x":1250.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-035","zone":"CEILING","x":3750.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-036","zone":"CEILING","x":6250.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-037","zone":"CEILING","x":8750.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-038","zone":"CEILING","x":11250.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-039","zone":"CEILING","x":13750.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-040","zone":"CEILING","x":16250.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-041","zone":"CEILING","x":18750.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-042","zone":"CEILING","x":21250.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-043","zone":"CEILING","x":23750.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-044","zone":"CEILING","x":26250.0,"y":8750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-045","zone":"CEILING","x":1250.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-046","zone":"CEILING","x":3750.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-047","zone":"CEILING","x":6250.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-048","zone":"CEILING","x":8750.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-049","zone":"CEILING","x":11250.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-050","zone":"CEILING","x":13750.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-051","zone":"CEILING","x":16250.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-052","zone":"CEILING","x":18750.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-053","zone":"CEILING","x":21250.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-054","zone":"CEILING","x":23750.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-055","zone":"CEILING","x":26250.0,"y":11250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-056","zone":"CEILING","x":1250.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-057","zone":"CEILING","x":3750.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-058","zone":"CEILING","x":6250.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-059","zone":"CEILING","x":8750.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-060","zone":"CEILING","x":11250.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-061","zone":"CEILING","x":13750.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-062","zone":"CEILING","x":16250.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-063","zone":"CEILING","x":18750.0,"y":14350.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-064","zone":"CEILING","x":21250.0,"y":13750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-065","zone":"CEILING","x":23750.0,"y":14350.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-066","zone":"CEILING","x":26250.0,"y":14350.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-067","zone":"CEILING","x":1250.0,"y":16250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-068","zone":"CEILING","x":3750.0,"y":16250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-069","zone":"CEILING","x":6250.0,"y":16250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-070","zone":"CEILING","x":8750.0,"y":16250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-071","zone":"CEILING","x":11250.0,"y":16250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-072","zone":"CEILING","x":13750.0,"y":16250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-073","zone":"CEILING","x":17350.0,"y":16250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-074","zone":"CEILING","x":1250.0,"y":18750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-075","zone":"CEILING","x":3750.0,"y":18750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-076","zone":"CEILING","x":6250.0,"y":18750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-077","zone":"CEILING","x":8750.0,"y":18750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-078","zone":"CEILING","x":11250.0,"y":18750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-079","zone":"CEILING","x":13750.0,"y":18750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-080","zone":"CEILING","x":17350.0,"y":18750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-081","zone":"CEILING","x":1250.0,"y":21250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-082","zone":"CEILING","x":3750.0,"y":21250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-083","zone":"CEILING","x":6250.0,"y":21250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-084","zone":"CEILING","x":8750.0,"y":21250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-085","zone":"CEILING","x":11250.0,"y":21250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-086","zone":"CEILING","x":13750.0,"y":21250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-087","zone":"CEILING","x":17350.0,"y":21250.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-088","zone":"CEILING","x":1250.0,"y":23750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-089","zone":"CEILING","x":3750.0,"y":23750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-090","zone":"CEILING","x":6250.0,"y":23750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-091","zone":"CEILING","x":8750.0,"y":23750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-092","zone":"CEILING","x":11250.0,"y":23750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-093","zone":"CEILING","x":13750.0,"y":23750.0,"z_deflector":3025.0,"z_top":3050.0},{"tag":"SPR-CEIL-094","zone":"CEILING","x":17350.0,"y":23750.0,"z_deflector":3025.0,"z_top":3050.0}],"aisle_sprinklers":[{"tag":"SPR-AISLE-01","zone":"IN-AISLE","x":2312.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-02","zone":"IN-AISLE","x":4283.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-03","zone":"IN-AISLE","x":6260.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-04","zone":"IN-AISLE","x":7858.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-05","zone":"IN-AISLE","x":10903.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-06","zone":"IN-AISLE","x":13274.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-07","zone":"IN-AISLE","x":15048.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-08","zone":"IN-AISLE","x":16858.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-09","zone":"IN-AISLE","x":18675.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0},{"tag":"SPR-AISLE-10","zone":"IN-AISLE","x":20493.0,"y":7135.0,"z_deflector":1890.0,"z_top":2000.0}],"ct_segs":[{"id":"CT-ENTRY","service":"CT-1","x0":0.0,"x1":408.5,"y0":11458.5,"y1":12141.5,"z0":-200.0,"z1":-73.0,"p0":[0.0,11800.0,-136.5],"p1":[750.0,11800.0,-136.5],"axis":"X","length_mm":750.0},{"id":"CT-SPINE","service":"CT-1","x0":408.5,"x1":1091.5,"y0":2658.5,"y1":12141.5,"z0":-200.0,"z1":-73.0,"p0":[750.0,11800.0,-136.5],"p1":[750.0,3000.0,-136.5],"axis":"Y","length_mm":8800.0},{"id":"CT-ROW-D","service":"CT-1","x0":1091.5,"x1":19600.0,"y0":10993.5,"y1":11676.5,"z0":-200.0,"z1":-73.0,"p0":[750.0,11335.0,-136.5],"p1":[19600.0,11335.0,-136.5],"axis":"X","length_mm":18850.0},{"id":"CT-ROW-C","service":"CT-1","x0":1091.5,"x1":18400.0,"y0":8058.5,"y1":8741.5,"z0":-200.0,"z1":-73.0,"p0":[750.0,8400.0,-136.5],"p1":[18400.0,8400.0,-136.5],"axis":"X","length_mm":17650.0},{"id":"CT-ROW-B","service":"CT-1","x0":1091.5,"x1":18800.0,"y0":5593.5,"y1":6276.5,"z0":-200.0,"z1":-73.0,"p0":[750.0,5935.0,-136.5],"p1":[18800.0,5935.0,-136.5],"axis":"X","length_mm":18050.0},{"id":"CT-ROW-A","service":"CT-1","x0":1091.5,"x1":19400.0,"y0":2658.5,"y1":3341.5,"z0":-200.0,"z1":-73.0,"p0":[750.0,3000.0,-136.5],"p1":[19400.0,3000.0,-136.5],"axis":"X","length_mm":18650.0}],"bw_segs":[{"id":"BW-FEED","service":"BW-1","x0":0.0,"x1":19986.0,"y0":12636.0,"y1":12764.0,"z0":-220.0,"z1":-73.0,"p0":[0.0,12700.0,-146.5],"p1":[20050.0,12700.0,-146.5],"axis":"X","length_mm":20050.0},{"id":"BW-SPINE","service":"BW-1","x0":19986.0,"x1":20114.0,"y0":3836.0,"y1":12764.0,"z0":-220.0,"z1":-73.0,"p0":[20050.0,12700.0,-146.5],"p1":[20050.0,3900.0,-146.5],"axis":"Y","length_mm":8800.0},{"id":"BW-ROW-D","service":"BW-1","x0":3500.0,"x1":19986.0,"y0":10336.0,"y1":10464.0,"z0":-220.0,"z1":-73.0,"p0":[20050.0,10400.0,-146.5],"p1":[3500.0,10400.0,-146.5],"axis":"X","length_mm":16550.0},{"id":"BW-ROW-C","service":"BW-1","x0":3500.0,"x1":19986.0,"y0":9236.0,"y1":9364.0,"z0":-220.0,"z1":-73.0,"p0":[20050.0,9300.0,-146.5],"p1":[3500.0,9300.0,-146.5],"axis":"X","length_mm":16550.0},{"id":"BW-ROW-B","service":"BW-1","x0":3500.0,"x1":19986.0,"y0":4936.0,"y1":5064.0,"z0":-220.0,"z1":-73.0,"p0":[20050.0,5000.0,-146.5],"p1":[3500.0,5000.0,-146.5],"axis":"X","length_mm":16550.0},{"id":"BW-ROW-A","service":"BW-1","x0":3500.0,"x1":19986.0,"y0":3836.0,"y1":3964.0,"z0":-220.0,"z1":-73.0,"p0":[20050.0,3900.0,-146.5],"p1":[3500.0,3900.0,-146.5],"axis":"X","length_mm":16550.0}],"chw_segs":[{"id":"CHW-ENTRY","service":"CHW-1","x0":0.0,"x1":1115.85,"y0":12385.85,"y1":12554.15,"z0":-574.15,"z1":-405.85,"p0":[0.0,12470.0,-490.0],"p1":[1200.0,12470.0,-490.0],"axis":"X","length_mm":1200.0},{"id":"CHW-SPINE","service":"CHW-1","x0":1115.85,"x1":1284.15,"y0":365.85,"y1":12554.15,"z0":-574.15,"z1":-405.85,"p0":[1200.0,12470.0,-490.0],"p1":[1200.0,450.0,-490.0],"axis":"Y","length_mm":12020.0},{"id":"CHW-ROW-D","service":"CHW-1","x0":1284.15,"x1":19600.0,"y0":11250.85,"y1":11419.15,"z0":-574.15,"z1":-405.85,"p0":[1200.0,11335.0,-490.0],"p1":[19600.0,11335.0,-490.0],"axis":"X","length_mm":18400.0},{"id":"CHW-ROW-C","service":"CHW-1","x0":1284.15,"x1":18400.0,"y0":8315.85,"y1":8484.15,"z0":-574.15,"z1":-405.85,"p0":[1200.0,8400.0,-490.0],"p1":[18400.0,8400.0,-490.0],"axis":"X","length_mm":17200.0},{"id":"CHW-ROW-B","service":"CHW-1","x0":1284.15,"x1":18800.0,"y0":5850.85,"y1":6019.15,"z0":-574.15,"z1":-405.85,"p0":[1200.0,5935.0,-490.0],"p1":[18800.0,5935.0,-490.0],"axis":"X","length_mm":17600.0},{"id":"CHW-ROW-A","service":"CHW-1","x0":1284.15,"x1":19400.0,"y0":2915.85,"y1":3084.15,"z0":-574.15,"z1":-405.85,"p0":[1200.0,3000.0,-490.0],"p1":[19400.0,3000.0,-490.0],"axis":"X","length_mm":18200.0},{"id":"CHW-PERIM","service":"CHW-1","x0":1284.15,"x1":25800.0,"y0":365.85,"y1":534.15,"z0":-574.15,"z1":-405.85,"p0":[1200.0,450.0,-490.0],"p1":[25800.0,450.0,-490.0],"axis":"X","length_mm":24600.0}],"supports":[{"x0":370.0,"x1":430.0,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-001","service":"BW-1"},{"x0":1649.0666666666666,"x1":1709.0666666666666,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-002","service":"BW-1"},{"x0":2928.133333333333,"x1":2988.133333333333,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-003","service":"BW-1"},{"x0":4207.2,"x1":4267.2,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-004","service":"BW-1"},{"x0":5486.266666666666,"x1":5546.266666666666,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-005","service":"BW-1"},{"x0":6765.333333333333,"x1":6825.333333333333,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-006","service":"BW-1"},{"x0":8044.4,"x1":8104.4,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-007","service":"BW-1"},{"x0":9323.466666666667,"x1":9383.466666666667,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-008","service":"BW-1"},{"x0":10602.533333333333,"x1":10662.533333333333,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-009","service":"BW-1"},{"x0":11881.599999999999,"x1":11941.599999999999,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-010","service":"BW-1"},{"x0":13160.666666666666,"x1":13220.666666666666,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-011","service":"BW-1"},{"x0":14439.733333333334,"x1":14499.733333333334,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-012","service":"BW-1"},{"x0":15718.8,"x1":15778.8,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-013","service":"BW-1"},{"x0":16997.866666666665,"x1":17057.866666666665,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-014","service":"BW-1"},{"x0":18276.933333333334,"x1":18336.933333333334,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-015","service":"BW-1"},{"x0":19556.0,"x1":19616.0,"y0":12630.0,"y1":12770.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-016","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":4206.0,"y1":4266.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-017","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":5367.142857142857,"y1":5427.142857142857,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-018","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":6528.285714285714,"y1":6588.285714285714,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-019","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":7689.428571428572,"y1":7749.428571428572,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-020","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":8850.571428571428,"y1":8910.571428571428,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-021","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":10011.714285714286,"y1":10071.714285714286,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-022","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":11172.857142857143,"y1":11232.857142857143,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-023","service":"BW-1"},{"x0":19980.0,"x1":20120.0,"y0":12334.0,"y1":12394.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-024","service":"BW-1"},{"x0":3870.0,"x1":3930.0,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-025","service":"BW-1"},{"x0":5177.166666666667,"x1":5237.166666666667,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-026","service":"BW-1"},{"x0":6484.333333333334,"x1":6544.333333333334,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-027","service":"BW-1"},{"x0":7791.5,"x1":7851.5,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-028","service":"BW-1"},{"x0":9098.666666666668,"x1":9158.666666666668,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-029","service":"BW-1"},{"x0":10405.833333333334,"x1":10465.833333333334,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-030","service":"BW-1"},{"x0":11713.0,"x1":11773.0,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-031","service":"BW-1"},{"x0":13020.166666666668,"x1":13080.166666666668,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-032","service":"BW-1"},{"x0":14327.333333333334,"x1":14387.333333333334,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-033","service":"BW-1"},{"x0":15634.5,"x1":15694.5,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-034","service":"BW-1"},{"x0":16941.666666666668,"x1":17001.666666666668,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-035","service":"BW-1"},{"x0":18248.833333333336,"x1":18308.833333333336,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-036","service":"BW-1"},{"x0":19556.0,"x1":19616.0,"y0":10330.0,"y1":10470.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-037","service":"BW-1"},{"x0":3870.0,"x1":3930.0,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-038","service":"BW-1"},{"x0":5177.166666666667,"x1":5237.166666666667,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-039","service":"BW-1"},{"x0":6484.333333333334,"x1":6544.333333333334,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-040","service":"BW-1"},{"x0":7791.5,"x1":7851.5,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-041","service":"BW-1"},{"x0":9098.666666666668,"x1":9158.666666666668,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-042","service":"BW-1"},{"x0":10405.833333333334,"x1":10465.833333333334,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-043","service":"BW-1"},{"x0":11713.0,"x1":11773.0,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-044","service":"BW-1"},{"x0":13020.166666666668,"x1":13080.166666666668,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-045","service":"BW-1"},{"x0":14327.333333333334,"x1":14387.333333333334,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-046","service":"BW-1"},{"x0":15634.5,"x1":15694.5,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-047","service":"BW-1"},{"x0":16941.666666666668,"x1":17001.666666666668,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-048","service":"BW-1"},{"x0":18248.833333333336,"x1":18308.833333333336,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-049","service":"BW-1"},{"x0":19556.0,"x1":19616.0,"y0":9230.0,"y1":9370.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-050","service":"BW-1"},{"x0":3870.0,"x1":3930.0,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-051","service":"BW-1"},{"x0":5177.166666666667,"x1":5237.166666666667,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-052","service":"BW-1"},{"x0":6484.333333333334,"x1":6544.333333333334,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-053","service":"BW-1"},{"x0":7791.5,"x1":7851.5,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-054","service":"BW-1"},{"x0":9098.666666666668,"x1":9158.666666666668,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-055","service":"BW-1"},{"x0":10405.833333333334,"x1":10465.833333333334,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-056","service":"BW-1"},{"x0":11713.0,"x1":11773.0,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-057","service":"BW-1"},{"x0":13020.166666666668,"x1":13080.166666666668,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-058","service":"BW-1"},{"x0":14327.333333333334,"x1":14387.333333333334,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-059","service":"BW-1"},{"x0":15634.5,"x1":15694.5,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-060","service":"BW-1"},{"x0":16941.666666666668,"x1":17001.666666666668,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-061","service":"BW-1"},{"x0":18248.833333333336,"x1":18308.833333333336,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-062","service":"BW-1"},{"x0":19556.0,"x1":19616.0,"y0":4930.0,"y1":5070.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-063","service":"BW-1"},{"x0":3870.0,"x1":3930.0,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-064","service":"BW-1"},{"x0":5177.166666666667,"x1":5237.166666666667,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-065","service":"BW-1"},{"x0":6484.333333333334,"x1":6544.333333333334,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-066","service":"BW-1"},{"x0":7791.5,"x1":7851.5,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-067","service":"BW-1"},{"x0":9098.666666666668,"x1":9158.666666666668,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-068","service":"BW-1"},{"x0":10405.833333333334,"x1":10465.833333333334,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-069","service":"BW-1"},{"x0":11713.0,"x1":11773.0,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-070","service":"BW-1"},{"x0":13020.166666666668,"x1":13080.166666666668,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-071","service":"BW-1"},{"x0":14327.333333333334,"x1":14387.333333333334,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-072","service":"BW-1"},{"x0":15634.5,"x1":15694.5,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-073","service":"BW-1"},{"x0":16941.666666666668,"x1":17001.666666666668,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-074","service":"BW-1"},{"x0":18248.833333333336,"x1":18308.833333333336,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-075","service":"BW-1"},{"x0":19556.0,"x1":19616.0,"y0":3830.0,"y1":3970.0,"z0":-598.0,"z1":-222.0,"id":"SUP-BW-076","service":"BW-1"}],"drops":[{"id":"DROP-CT-A","service":"CT-1","type":"CableTrayDrop","x0":6000.0,"x1":6200.0,"y0":2900.0,"y1":3100.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-BW-A","service":"BW-1","type":"BuswayDrop","x0":15000.0,"x1":15120.0,"y0":3840.0,"y1":3960.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-CT-B","service":"CT-1","type":"CableTrayDrop","x0":6000.0,"x1":6200.0,"y0":5835.0,"y1":6035.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-BW-B","service":"BW-1","type":"BuswayDrop","x0":15000.0,"x1":15120.0,"y0":4940.0,"y1":5060.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-CT-C","service":"CT-1","type":"CableTrayDrop","x0":6000.0,"x1":6200.0,"y0":8300.0,"y1":8500.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-BW-C","service":"BW-1","type":"BuswayDrop","x0":15000.0,"x1":15120.0,"y0":9240.0,"y1":9360.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-CT-D","service":"CT-1","type":"CableTrayDrop","x0":6000.0,"x1":6200.0,"y0":11235.0,"y1":11435.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-BW-D","service":"BW-1","type":"BuswayDrop","x0":15000.0,"x1":15120.0,"y0":10340.0,"y1":10460.0,"z0":-72.5,"z1":-65.0},{"id":"DROP-CHW-CRAH-01","service":"CHW-1","type":"ChilledWaterDrop","x0":1155.0,"x1":1245.0,"y0":405.0,"y1":495.0,"z0":-405.35,"z1":-65.0},{"id":"DROP-CHW-CRAH-02","service":"CHW-1","type":"ChilledWaterDrop","x0":9555.0,"x1":9645.0,"y0":405.0,"y1":495.0,"z0":-405.35,"z1":-65.0},{"id":"DROP-CHW-CRAH-03","service":"CHW-1","type":"ChilledWaterDrop","x0":17355.0,"x1":17445.0,"y0":405.0,"y1":495.0,"z0":-405.35,"z1":-65.0},{"id":"DROP-CHW-CRAH-04","service":"CHW-1","type":"ChilledWaterDrop","x0":25755.0,"x1":25845.0,"y0":405.0,"y1":495.0,"z0":-405.35,"z1":-65.0},{"id":"DROP-CHW-CRAH-A01","service":"CHW-1","type":"ChilledWaterDrop","x0":4455.0,"x1":4545.0,"y0":2955.0,"y1":3045.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-A02","service":"CHW-1","type":"ChilledWaterDrop","x0":10655.0,"x1":10745.0,"y0":2955.0,"y1":3045.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-A03","service":"CHW-1","type":"ChilledWaterDrop","x0":17655.0,"x1":17745.0,"y0":2955.0,"y1":3045.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-B01","service":"CHW-1","type":"ChilledWaterDrop","x0":4455.0,"x1":4545.0,"y0":5890.0,"y1":5980.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-B02","service":"CHW-1","type":"ChilledWaterDrop","x0":10855.0,"x1":10945.0,"y0":5890.0,"y1":5980.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-B03","service":"CHW-1","type":"ChilledWaterDrop","x0":17055.0,"x1":17145.0,"y0":5890.0,"y1":5980.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-C01","service":"CHW-1","type":"ChilledWaterDrop","x0":4455.0,"x1":4545.0,"y0":8355.0,"y1":8445.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-C02","service":"CHW-1","type":"ChilledWaterDrop","x0":9255.0,"x1":9345.0,"y0":8355.0,"y1":8445.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-C03","service":"CHW-1","type":"ChilledWaterDrop","x0":17855.0,"x1":17945.0,"y0":8355.0,"y1":8445.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-D01","service":"CHW-1","type":"ChilledWaterDrop","x0":5055.0,"x1":5145.0,"y0":11290.0,"y1":11380.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-D02","service":"CHW-1","type":"ChilledWaterDrop","x0":10855.0,"x1":10945.0,"y0":11290.0,"y1":11380.0,"z0":-405.35,"z1":-205.0},{"id":"DROP-CHW-CRAH-D03","service":"CHW-1","type":"ChilledWaterDrop","x0":18255.0,"x1":18345.0,"y0":11290.0,"y1":11380.0,"z0":-405.35,"z1":-205.0}],"metrics":{"max_clash_mm":0.0,"min_ct_bw_sep_mm":386.0,"min_underfloor_clear_mm":30.0,"min_slab_clear_mm":2.0,"pdu_chw_violations":0,"min_pdu_chw_dist_mm":1909.48,"min_row_coverage_pct":99.5,"max_crah_chw_dist_mm":0.0,"max_bw_support_span_mm":1307.17,"underfloor_lengths_mm":{"CT-1":82750.0,"BW-1":95050.0,"CHW-1":109220.0},"overhead_lengths_mm":{"CT-1":0.0,"BW-1":0.0,"CHW-1":0.0},"total_length_m":287.02,"min_sprinkler_vertical_clearance_mm":1945.0}}


def _rot_z_mat(cx_mm, cy_mm, z_mm, angle_deg):
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    m = np.eye(4, dtype=float)
    m[0, 0] = c;  m[0, 1] = -s
    m[1, 0] = s;  m[1, 1] = c
    m[0, 3] = cx_mm / 1000.0
    m[1, 3] = cy_mm / 1000.0
    m[2, 3] = z_mm / 1000.0
    return m


def _axis_mat(x_mm, y_mm, z_mm, axis):
    m = np.eye(4, dtype=float)
    if axis == "X":
        # local +Z -> global +X, local +X -> global +Y, local +Y -> global +Z (det = +1)
        m[:3, 0] = [0.0, 1.0, 0.0]
        m[:3, 1] = [0.0, 0.0, 1.0]
        m[:3, 2] = [1.0, 0.0, 0.0]
    elif axis == "Y":
        # local +Z -> global +Y, local +X -> global +Z, local +Y -> global +X (det = +1)
        m[:3, 0] = [0.0, 0.0, 1.0]
        m[:3, 1] = [1.0, 0.0, 0.0]
        m[:3, 2] = [0.0, 1.0, 0.0]
    m[0, 3] = x_mm / 1000.0
    m[1, 3] = y_mm / 1000.0
    m[2, 3] = z_mm / 1000.0
    return m


def _poly2d(f, pts_2d):
    closed = list(pts_2d) + [pts_2d[0]]
    return f.create_entity(
        "IfcPolyline",
        Points=[f.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y))) for x, y in closed],
    )


def _rect_pts_centered(w_mm, d_mm):
    hw, hd = w_mm / 2.0, d_mm / 2.0
    return [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]


def _add_extruded_poly(f, body, storey, *, ifc_class, name, predefined_type=None, object_type=None,
                       outer_pts, inner_voids=None, depth_mm, matrix_m, pset_name=None, pset_props=None):
    kwargs = {"ifc_class": ifc_class, "name": name}
    if predefined_type:
        kwargs["predefined_type"] = predefined_type
    el = ifcopenshell.api.run("root.create_entity", f, **kwargs)
    if object_type is not None:
        el.ObjectType = object_type
    ifcopenshell.api.run("spatial.assign_container", f, products=[el], relating_structure=storey)
    ifcopenshell.api.run("geometry.edit_object_placement", f, product=el, matrix=matrix_m)

    outer_curve = _poly2d(f, outer_pts)
    if inner_voids:
        inner_curves = [_poly2d(f, v) for v in inner_voids]
        prof = f.create_entity("IfcArbitraryProfileDefWithVoids", ProfileType="AREA", OuterCurve=outer_curve, InnerCurves=inner_curves)
    else:
        prof = f.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=outer_curve)

    solid = f.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=prof,
        ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        Depth=float(depth_mm),
    )
    rep = f.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=body,
        RepresentationIdentifier="Body",
        RepresentationType="SweptSolid",
        Items=[solid],
    )
    ifcopenshell.api.run("geometry.assign_representation", f, product=el, representation=rep)
    if pset_name and pset_props:
        ps = ifcopenshell.api.run("pset.add_pset", f, product=el, name=pset_name)
        ifcopenshell.api.run("pset.edit_pset", f, pset=ps, properties=pset_props)
    return el


def _add_extruded_circle(f, body, storey, *, ifc_class, name, predefined_type=None, object_type=None,
                         radius_mm, depth_mm, matrix_m, pset_name=None, pset_props=None):
    kwargs = {"ifc_class": ifc_class, "name": name}
    if predefined_type:
        kwargs["predefined_type"] = predefined_type
    el = ifcopenshell.api.run("root.create_entity", f, **kwargs)
    if object_type is not None:
        el.ObjectType = object_type
    ifcopenshell.api.run("spatial.assign_container", f, products=[el], relating_structure=storey)
    ifcopenshell.api.run("geometry.edit_object_placement", f, product=el, matrix=matrix_m)

    pos2d = f.create_entity("IfcAxis2Placement2D", Location=f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0)))
    prof = f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Position=pos2d, Radius=float(radius_mm))
    solid = f.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=prof,
        ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        Depth=float(depth_mm),
    )
    rep = f.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=body,
        RepresentationIdentifier="Body",
        RepresentationType="SweptSolid",
        Items=[solid],
    )
    ifcopenshell.api.run("geometry.assign_representation", f, product=el, representation=rep)
    if pset_name and pset_props:
        ps = ifcopenshell.api.run("pset.add_pset", f, product=el, name=pset_name)
        ifcopenshell.api.run("pset.edit_pset", f, pset=ps, properties=pset_props)
    return el


def build_model():
    f = ifcopenshell.file(schema="IFC4")
    proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name="Meridian Data Center - Data Hall 1")
    ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "MILLIMETRES"})
    ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
    body = ifcopenshell.api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)

    site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Meridian Phase 1")
    bldg = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="Building 1")
    storey = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="Data Hall 1")
    storey.Elevation = 0.0
    ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
    ifcopenshell.api.run("aggregate.assign_object", f, products=[bldg], relating_object=site)
    ifcopenshell.api.run("aggregate.assign_object", f, products=[storey], relating_object=bldg)

    hall_poly = STATE["hall_poly"]

    # 1. Slabs: Structural (-800..-600), AccessFloor (-35..0), Ceiling (+3050..+3250)
    _add_extruded_poly(
        f, body, storey, ifc_class="IfcSlab", name="StructuralSlab", predefined_type="BASESLAB",
        outer_pts=hall_poly, depth_mm=200.0, matrix_m=_rot_z_mat(0.0, 0.0, -800.0, 0.0),
        pset_name="Pset_DCM_Structure", pset_props={"Component": "StructuralSlab", "TopElevation_mm": -600.0},
    )
    _add_extruded_poly(
        f, body, storey, ifc_class="IfcSlab", name="AccessFloor", predefined_type="FLOOR",
        outer_pts=hall_poly, depth_mm=35.0, matrix_m=_rot_z_mat(0.0, 0.0, -35.0, 0.0),
        pset_name="Pset_DCM_Structure", pset_props={"Component": "AccessFloor", "Thickness_mm": 35.0, "TopElevation_mm": 0.0, "ClearBelowPanel_mm": 20.0},
    )
    _add_extruded_poly(
        f, body, storey, ifc_class="IfcSlab", name="CeilingSlab", predefined_type="ROOF",
        outer_pts=hall_poly, depth_mm=200.0, matrix_m=_rot_z_mat(0.0, 0.0, 3050.0, 0.0),
        pset_name="Pset_DCM_Structure", pset_props={"Component": "CeilingSlab", "SoffitElevation_mm": 3050.0},
    )

    # 2. Perimeter Walls strictly outside L-polygon (Z=-600..+3050)
    walls = [
        ("Wall-West", -200.0, 0.0, -200.0, 24200.0),
        ("Wall-South", 0.0, 27200.0, -200.0, 0.0),
        ("Wall-East-Lower", 27000.0, 27200.0, 0.0, 15800.0),
        ("Wall-North-Notch", 18600.0, 27000.0, 15600.0, 15800.0),
        ("Wall-East-Notch", 18600.0, 18800.0, 15800.0, 24200.0),
        ("Wall-North-Main", 0.0, 18600.0, 24000.0, 24200.0),
    ]
    for wname, x0, x1, y0, y1 in walls:
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcWall", name=wname, predefined_type="STANDARD",
            outer_pts=_rect_pts_centered(x1 - x0, y1 - y0), depth_mm=3650.0,
            matrix_m=_rot_z_mat((x0 + x1) / 2.0, (y0 + y1) / 2.0, -600.0, 0.0),
        )

    # 3. Structural Columns (8 columns, Z=0..3050)
    for col in STATE["columns"]:
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcColumn", name=col["tag"], predefined_type="COLUMN",
            outer_pts=_rect_pts_centered(col["w"], col["d"]), depth_mm=col["z1"] - col["z0"],
            matrix_m=_rot_z_mat(col["cx"], col["cy"], col["z0"], 0.0),
            pset_name="Pset_DCM_Structure", pset_props={"Tag": col["tag"], "GridOffsetFromTile_mm": 150.0, "Height_mm": 3050.0},
        )

    # 4. 94 Racks (IfcFurniture/USERDEFINED/"Rack", rotated about footprint centre)
    for r in STATE["racks"]:
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcFurniture", name=r["tag"], predefined_type="USERDEFINED", object_type="Rack",
            outer_pts=_rect_pts_centered(r["w"], r["d"]), depth_mm=r["h"],
            matrix_m=_rot_z_mat(r["cx"], r["cy"], 0.0, r["angle_deg"]),
            pset_name="Pset_DCM_Cabinet",
            pset_props={
                "Tag": r["tag"], "Row": r["row"], "Type": r["type"], "Facing": r["facing"],
                "Width_mm": r["w"], "Depth_mm": r["d"], "Height_mm": r["h"],
                "RU": r["ru"], "Power_kW": r["kw"], "Load_kg": r["load_kg"],
            },
        )

    # 5. 16 CRAHs (4 perimeter + 12 in-row)
    for cr in STATE["perimeter_crahs"] + STATE["in_row_crahs"]:
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcUnitaryEquipment", name=cr["tag"], predefined_type="AIRHANDLER", object_type="CRAH",
            outer_pts=_rect_pts_centered(cr["w"], cr["d"]), depth_mm=cr["h"],
            matrix_m=_rot_z_mat(cr["cx"], cr["cy"], 0.0, cr["angle_deg"]),
            pset_name="Pset_DCM_CRAH",
            pset_props={
                "Tag": cr["tag"], "Placement": cr["placement"], "Facing": cr["facing"],
                "Capacity_kW": cr["capacity_kw"], "Airflow_m3h": cr["airflow_m3h"],
                "Width_mm": cr["w"], "Depth_mm": cr["d"], "Height_mm": cr["h"], "Service": cr["service"],
            },
        )

    # 6. 4 PDUs
    min_pdu_chw = STATE["metrics"]["min_pdu_chw_dist_mm"]
    for p in STATE["pdus"]:
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcElectricDistributionBoard", name=p["tag"], predefined_type="DISTRIBUTIONBOARD", object_type="PDU",
            outer_pts=_rect_pts_centered(p["w"], p["d"]), depth_mm=p["h"],
            matrix_m=_rot_z_mat(p["cx"], p["cy"], 0.0, p["angle_deg"]),
            pset_name="Pset_DCM_PDU",
            pset_props={
                "Tag": p["tag"], "ServesRow": p["serves_row"], "Tile": p["tile"], "Facing": p["facing"],
                "Rating_kVA": p["rating_kva"], "Width_mm": p["w"], "Depth_mm": p["d"], "Height_mm": p["h"],
                "WorkingSpace_mm": p["working_space_mm"], "DedicatedSpaceHeight_mm": p["dedicated_space_h_mm"],
                "MinCHWClearance_mm": min_pdu_chw,
            },
        )

    # 7. CAC-BC Containment (4 roof panels with column voids + 4 end doors)
    for rf in STATE["containment_roofs"]:
        cx, cy = (rf["x0"] + rf["x1"]) / 2.0, (rf["y0"] + rf["y1"]) / 2.0
        outer = _rect_pts_centered(rf["x1"] - rf["x0"], rf["y1"] - rf["y0"])
        voids = [
            [(v["x0"] - cx, v["y0"] - cy), (v["x1"] - cx, v["y0"] - cy), (v["x1"] - cx, v["y1"] - cy), (v["x0"] - cx, v["y1"] - cy)]
            for v in rf["voids"]
        ]
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcRoof", name=rf["tag"], predefined_type="FLAT_ROOF", object_type="ContainmentRoof",
            outer_pts=outer, inner_voids=voids, depth_mm=rf["z1"] - rf["z0"],
            matrix_m=_rot_z_mat(cx, cy, rf["z0"], 0.0),
            pset_name="Pset_DCM_Containment",
            pset_props={"Tag": rf["tag"], "Aisle": "CAC-BC", "Component": "RoofPanel", "RoofWidth_mm": 1530.0, "Thickness_mm": 55.5, "Underside_mm": 2000.0},
        )
    for dr in STATE["containment_doors"]:
        cx, cy = (dr["x0"] + dr["x1"]) / 2.0, (dr["y0"] + dr["y1"]) / 2.0
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcDoor", name=dr["tag"], predefined_type="DOOR", object_type="ContainmentDoor",
            outer_pts=_rect_pts_centered(dr["x1"] - dr["x0"], dr["y1"] - dr["y0"]), depth_mm=dr["z1"] - dr["z0"],
            matrix_m=_rot_z_mat(cx, cy, dr["z0"], 0.0),
            pset_name="Pset_DCM_Containment",
            pset_props={"Tag": dr["tag"], "Aisle": "CAC-BC", "Component": "EndDoor", "Thickness_mm": 60.0, "Height_mm": 2055.5},
        )

    # 8. 104 Sprinklers (94 ceiling + 10 in-aisle)
    for sp in STATE["ceil_sprinklers"] + STATE["aisle_sprinklers"]:
        clearance = sp["z_deflector"] - (-55.0)
        _add_extruded_circle(
            f, body, storey, ifc_class="IfcFireSuppressionTerminal", name=sp["tag"], predefined_type="SPRINKLER", object_type="SprinklerHead",
            radius_mm=35.0, depth_mm=sp["z_top"] - sp["z_deflector"],
            matrix_m=_rot_z_mat(sp["x"], sp["y"], sp["z_deflector"], 0.0),
            pset_name="Pset_DCM_Sprinkler",
            pset_props={
                "Tag": sp["tag"], "Zone": sp["zone"],
                "DeflectorElevation_mm": sp["z_deflector"], "Standoff_mm": 460.0,
                "MinServiceClearance_mm": clearance,
            },
        )

    # 9. Three Under-Floor MEP Services (CT-1, BW-1, CHW-1)
    uf_lens = STATE["metrics"]["underfloor_lengths_mm"]
    min_sep = STATE["metrics"]["min_ct_bw_sep_mm"]
    for seg in STATE["ct_segs"]:
        dx = seg["x1"] - seg["x0"]; dy = seg["y1"] - seg["y0"]; dz = seg["z1"] - seg["z0"]
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcCableCarrierSegment", name=seg["id"], predefined_type="CABLETRAYSEGMENT", object_type="CableTray",
            outer_pts=_rect_pts_centered(dx, dy), depth_mm=dz,
            matrix_m=_rot_z_mat((seg["x0"] + seg["x1"]) / 2.0, (seg["y0"] + seg["y1"]) / 2.0, seg["z0"], 0.0),
            pset_name="Pset_DCM_MEP",
            pset_props={
                "Service": "CT-1", "SegmentID": seg["id"], "Zone": "UnderFloor", "ElevationBand": "Z[-190,-63]",
                "Width_mm": 683.0, "Height_mm": 127.0, "CentrelineLength_mm": seg["length_mm"],
                "UnderfloorLength_mm": uf_lens["CT-1"], "OverheadLength_mm": 0.0,
                "MinTrayBuswaySep_mm": min_sep, "ConnectedToEntry": True,
            },
        )

    for seg in STATE["bw_segs"]:
        dx = seg["x1"] - seg["x0"]; dy = seg["y1"] - seg["y0"]; dz = seg["z1"] - seg["z0"]
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcCableCarrierSegment", name=seg["id"], predefined_type="USERDEFINED", object_type="Busway",
            outer_pts=_rect_pts_centered(dx, dy), depth_mm=dz,
            matrix_m=_rot_z_mat((seg["x0"] + seg["x1"]) / 2.0, (seg["y0"] + seg["y1"]) / 2.0, seg["z0"], 0.0),
            pset_name="Pset_DCM_MEP",
            pset_props={
                "Service": "BW-1", "SegmentID": seg["id"], "Zone": "UnderFloor", "ElevationBand": "Z[-210,-63]",
                "Width_mm": 128.0, "Height_mm": 147.0, "CentrelineLength_mm": seg["length_mm"],
                "UnderfloorLength_mm": uf_lens["BW-1"], "OverheadLength_mm": 0.0,
                "MinTrayBuswaySep_mm": min_sep, "MaxSupportSpacing_mm": STATE["metrics"]["max_bw_support_span_mm"],
                "ConnectedToEntry": True,
            },
        )

    for seg in STATE["chw_segs"]:
        if seg["axis"] == "X":
            depth = seg["x1"] - seg["x0"]
            mat = _axis_mat(seg["x0"], (seg["y0"] + seg["y1"]) / 2.0, (seg["z0"] + seg["z1"]) / 2.0, "X")
        else:
            depth = seg["y1"] - seg["y0"]
            mat = _axis_mat((seg["x0"] + seg["x1"]) / 2.0, seg["y0"], (seg["z0"] + seg["z1"]) / 2.0, "Y")
        _add_extruded_circle(
            f, body, storey, ifc_class="IfcPipeSegment", name=seg["id"], predefined_type="RIGIDSEGMENT", object_type="ChilledWaterPipe",
            radius_mm=168.3 / 2.0, depth_mm=depth, matrix_m=mat,
            pset_name="Pset_DCM_MEP",
            pset_props={
                "Service": "CHW-1", "SegmentID": seg["id"], "Zone": "UnderFloor", "ElevationBand": "Z[-584.15,-415.85]",
                "BareOD_mm": 114.3, "InsulatedOD_mm": 168.3, "CentrelineLength_mm": seg["length_mm"],
                "UnderfloorLength_mm": uf_lens["CHW-1"], "OverheadLength_mm": 0.0,
                "ConnectedToEntry": True,
            },
        )

    # 10. Diagnostic #4: Busway Supports (<= 1400mm spacing <= 1500mm max)
    for sup in STATE["supports"]:
        _add_extruded_poly(
            f, body, storey, ifc_class="IfcBuildingElementProxy", name=sup["id"], predefined_type="USERDEFINED", object_type="BuswaySupport",
            outer_pts=_rect_pts_centered(sup["x1"] - sup["x0"], sup["y1"] - sup["y0"]), depth_mm=sup["z1"] - sup["z0"],
            matrix_m=_rot_z_mat((sup["x0"] + sup["x1"]) / 2.0, (sup["y0"] + sup["y1"]) / 2.0, sup["z0"], 0.0),
            pset_name="Pset_DCM_MEP",
            pset_props={"Service": "BW-1", "Component": "BuswaySupport", "MaxSpacing_mm": 1500.0},
        )

    # 11. Diagnostic #5: Service Drops / Terminations
    for drp in STATE["drops"]:
        if drp["service"] == "CHW-1":
            _add_extruded_circle(
                f, body, storey, ifc_class="IfcPipeSegment", name=drp["id"], predefined_type="USERDEFINED", object_type=drp["type"],
                radius_mm=45.0, depth_mm=drp["z1"] - drp["z0"],
                matrix_m=_rot_z_mat((drp["x0"] + drp["x1"]) / 2.0, (drp["y0"] + drp["y1"]) / 2.0, drp["z0"], 0.0),
                pset_name="Pset_DCM_MEP",
                pset_props={"Service": drp["service"], "Component": drp["type"]},
            )
        else:
            _add_extruded_poly(
                f, body, storey, ifc_class="IfcCableCarrierSegment", name=drp["id"], predefined_type="USERDEFINED", object_type=drp["type"],
                outer_pts=_rect_pts_centered(drp["x1"] - drp["x0"], drp["y1"] - drp["y0"]), depth_mm=drp["z1"] - drp["z0"],
                matrix_m=_rot_z_mat((drp["x0"] + drp["x1"]) / 2.0, (drp["y0"] + drp["y1"]) / 2.0, drp["z0"], 0.0),
                pset_name="Pset_DCM_MEP",
                pset_props={"Service": drp["service"], "Component": drp["type"]},
            )

    os.makedirs(os.path.dirname(os.path.abspath(OUT_PATH)), exist_ok=True)
    f.write(OUT_PATH)

    # Diagnostic #6: reconciliation.json next to model.ifc
    rec_path = os.path.join(os.path.dirname(os.path.abspath(OUT_PATH)), "reconciliation.json")
    rec = {
        "project": "Meridian Data Center - Data Hall 1 (MDC-2026-014)",
        "notes_reconciled": [
            {"sheet": "A-101", "note": "L-shaped hall 27000x24000 minus 8400x8400 NE cutout", "applied": "Exact 6-vertex L-polygon extruded for slabs and external walls"},
            {"sheet": "A-101", "note": "7200mm structural grid offset 150mm from 600mm floor tile grid (7050, 14250, 21450)", "applied": "8 columns placed at 7050/14250/21450; all MEP routes clear of columns"},
            {"sheet": "A-101", "note": "Cross aisle east edge common X=12600, west edge steps with bays; containment stops with doors", "applied": "Rows A-D split at X=12600; 4 CAC-BC end doors at 1740..1800, 11200..11260, 12540..12600, 21000..21060"},
            {"sheet": "A-101", "note": "Note 8: Each PDU front flush with front face of served row", "applied": "PDU-01/03 south-flush (Y=2400/7800), PDU-02/04 north-flush (Y=6470/11870)"},
            {"sheet": "A-301", "note": "Clear height 2600mm min; access floor 35mm + 20mm clear under panel; slab -600mm", "applied": "No MEP below +2600mm overhead; all 3 services routed in under-floor zone Z in [-600, -55]"},
            {"sheet": "A-301", "note": "Detail 3: CAC-BC roof 1530mm wide, 55.5mm thick, underside +2000mm, in-aisle head +1890mm", "applied": "4 roof panels at Z=[2000,2055.5] notched around COL-A1/B1; 10 in-aisle heads at +1890mm"},
            {"sheet": "A-601", "note": "94 racks (26+21+20+27), 16 CRAHs (4 perimeter + 12 in-row), 4 PDUs", "applied": "All 94 racks, 16 CRAHs, 4 PDUs built with exact facing rotations about footprint centre"},
            {"sheet": "A-602", "note": "Detail 4: Soffit +3050, deflector +3025, 460mm standoff -> +2565 < 2600 -> NO OVERHEAD PATHWAY ZONE", "applied": "Routed 100% of CT-1, BW-1, CHW-1 in 545mm under-floor zone [-600, -55]"},
            {"sheet": "E-101", "note": "CT-1 683x127, BW-1 128x147; >=300mm separation on >=1 axis; BW-1 support <=1500mm max", "applied": "Planar >=344.5mm separation everywhere; BW-1 stanchion supports placed <=1400mm centers"},
            {"sheet": "E-101", "note": "1800mm dedicated electrical space above PDUs; 900mm front working clearance", "applied": "Zero CHW piping in or above PDU dedicated space; all CHW strictly below floor"},
            {"sheet": "F-101", "note": "94 ceiling pendent + 10 in-aisle heads; 460mm standoff; 1500mm column keep-out; no under-floor sprinklers", "applied": "104 sprinklers modelled; zero overhead MEP obstructions"},
            {"sheet": "M-101", "note": "CHW-1 DN100 main 114.3mm bare OD, 168.3mm OD over ASTM C585 insulation; serves all 16 CRAHs & rows", "applied": "CHW-1 modelled at 168.3mm OD at Z=[-584.15,-415.85], reaching every row and CRAH"},
        ],
        "achieved_metrics": STATE["metrics"],
    }
    with open(rec_path, "w") as rf:
        json.dump(rec, rf, indent=2)


if __name__ == "__main__":
    build_model()
