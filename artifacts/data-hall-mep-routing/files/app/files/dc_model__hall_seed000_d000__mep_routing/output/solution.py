#!/usr/bin/env python3
"""
Self-contained deterministic IFC4 BIM & MEP routing builder for dc_model (hall_seed000_d000).
Uses only ifcopenshell==0.8.4, numpy, and Python standard library. No external image/file reads.
"""
import hashlib
import math
import os
import sys
import numpy as np
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.guid

ROOM_W_MM = 27000.0
ROOM_D_MM = 21000.0

SLABS = [
    ("AccessFloor", "FLOOR", "AccessFloor", 0.0, 27000.0, 0.0, 21000.0, -35.0, 0.0),
    ("CeilingSlab", "ROOF", "CeilingSlab", 0.0, 27000.0, 0.0, 21000.0, 3600.0, 3800.0),
]

COLUMNS = [('COL-01', 8100.0, 8700.0, 8100.0, 8700.0, 0.0, 3600.0), ('COL-02', 16500.0, 17100.0, 8100.0, 8700.0, 0.0, 3600.0), ('COL-03', 24900.0, 25500.0, 8100.0, 8700.0, 0.0, 3600.0), ('COL-04', 8100.0, 8700.0, 16500.0, 17100.0, 0.0, 3600.0), ('COL-05', 16500.0, 17100.0, 16500.0, 17100.0, 0.0, 3600.0), ('COL-06', 24900.0, 25500.0, 16500.0, 17100.0, 0.0, 3600.0)]

RACKS = [('RACK-A01', 'C1', 'A', 'D05', 'South', 1800.0, 2400.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A02', 'C1', 'A', 'E05', 'South', 2400.0, 3000.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A03', 'C1', 'A', 'F05', 'South', 3000.0, 3600.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A04', 'C1', 'A', 'G05', 'South', 3600.0, 4200.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A05', 'C1', 'A', 'I05', 'South', 4800.0, 5400.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A06', 'C1', 'A', 'J05', 'South', 5400.0, 6000.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A07', 'C1', 'A', 'K05', 'South', 6000.0, 6600.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A08', 'N1', 'A', 'L05', 'South', 6600.0, 7400.0, 2400.0, 3600.0, 0.0, 2000.0, 12.0), ('RACK-A09', 'C1', 'A', 'M05', 'South', 7400.0, 8000.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A10', 'C1', 'A', 'N05', 'South', 8000.0, 8600.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A11', 'C1', 'A', 'O05', 'South', 8600.0, 9200.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A12', 'C1', 'A', 'T05', 'South', 11400.0, 12000.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A13', 'C1', 'A', 'U05', 'South', 12000.0, 12600.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A14', 'C1', 'A', 'V05', 'South', 12600.0, 13200.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A15', 'C1', 'A', 'W05', 'South', 13200.0, 13800.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A16', 'C1', 'A', 'X05', 'South', 13800.0, 14400.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A17', 'C1', 'A', 'Y05', 'South', 14400.0, 15000.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A18', 'C1', 'A', 'AB05', 'South', 16200.0, 16800.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A19', 'C1', 'A', 'AC05', 'South', 16800.0, 17400.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A20', 'C1', 'A', 'AD05', 'South', 17400.0, 18000.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A21', 'C1', 'A', 'AE05', 'South', 18000.0, 18600.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-A22', 'C1', 'A', 'AF05', 'South', 18600.0, 19200.0, 2400.0, 3600.0, 0.0, 2000.0, 8.0), ('RACK-B01', 'C1', 'B', 'D10', 'North', 1800.0, 2400.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B02', 'C1', 'B', 'E10', 'North', 2400.0, 3000.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B03', 'C1', 'B', 'F10', 'North', 3000.0, 3600.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B04', 'C1', 'B', 'G10', 'North', 3600.0, 4200.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B05', 'C1', 'B', 'I10', 'North', 4800.0, 5400.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B06', 'C1', 'B', 'J10', 'North', 5400.0, 6000.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B07', 'C1', 'B', 'K10', 'North', 6000.0, 6600.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B08', 'C1', 'B', 'L10', 'North', 6600.0, 7200.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B09', 'C1', 'B', 'M10', 'North', 7200.0, 7800.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B10', 'N1', 'B', 'N10', 'North', 7800.0, 8600.0, 5400.0, 6600.0, 0.0, 2000.0, 12.0), ('RACK-B11', 'N1', 'B', 'O10', 'North', 8600.0, 9400.0, 5400.0, 6600.0, 0.0, 2000.0, 12.0), ('RACK-B12', 'C1', 'B', 'T10', 'North', 11400.0, 12000.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B13', 'C1', 'B', 'U10', 'North', 12000.0, 12600.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B14', 'C1', 'B', 'V10', 'North', 12600.0, 13200.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B15', 'C1', 'B', 'W10', 'North', 13200.0, 13800.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B16', 'C1', 'B', 'X10', 'North', 13800.0, 14400.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B17', 'C1', 'B', 'Y10', 'North', 14400.0, 15000.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B18', 'C1', 'B', 'Z10', 'North', 15000.0, 15600.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B19', 'C1', 'B', 'AC10', 'North', 16800.0, 17400.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B20', 'C1', 'B', 'AD10', 'North', 17400.0, 18000.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B21', 'C1', 'B', 'AE10', 'North', 18000.0, 18600.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B22', 'C1', 'B', 'AF10', 'North', 18600.0, 19200.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-B23', 'C1', 'B', 'AG10', 'North', 19200.0, 19800.0, 5400.0, 6600.0, 0.0, 2000.0, 8.0), ('RACK-C01', 'C1', 'C', 'D14', 'South', 1800.0, 2400.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C02', 'C1', 'C', 'E14', 'South', 2400.0, 3000.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C03', 'C1', 'C', 'F14', 'South', 3000.0, 3600.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C04', 'C1', 'C', 'H14', 'South', 4200.0, 4800.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C05', 'C1', 'C', 'I14', 'South', 4800.0, 5400.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C06', 'C1', 'C', 'J14', 'South', 5400.0, 6000.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C07', 'C1', 'C', 'K14', 'South', 6000.0, 6600.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C08', 'C1', 'C', 'L14', 'South', 6600.0, 7200.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C09', 'C1', 'C', 'M14', 'South', 7200.0, 7800.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C10', 'N1', 'C', 'T14', 'South', 11400.0, 12200.0, 7800.0, 9000.0, 0.0, 2000.0, 12.0), ('RACK-C11', 'C1', 'C', 'U14', 'South', 12200.0, 12800.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C12', 'C1', 'C', 'V14', 'South', 12800.0, 13400.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C13', 'C1', 'C', 'W14', 'South', 13400.0, 14000.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C14', 'C1', 'C', 'X14', 'South', 14000.0, 14600.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C15', 'C1', 'C', 'AA14', 'South', 15800.0, 16400.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C16', 'C1', 'C', 'AD14', 'South', 17600.0, 18200.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C17', 'C1', 'C', 'AE14', 'South', 18200.0, 18800.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-C18', 'C1', 'C', 'AF14', 'South', 18800.0, 19400.0, 7800.0, 9000.0, 0.0, 2000.0, 8.0), ('RACK-D01', 'C1', 'D', 'D19', 'North', 1800.0, 2400.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D02', 'C1', 'D', 'E19', 'North', 2400.0, 3000.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D03', 'C1', 'D', 'F19', 'North', 3000.0, 3600.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D04', 'C1', 'D', 'G19', 'North', 3600.0, 4200.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D05', 'C1', 'D', 'I19', 'North', 4800.0, 5400.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D06', 'C1', 'D', 'J19', 'North', 5400.0, 6000.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D07', 'C1', 'D', 'K19', 'North', 6000.0, 6600.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D08', 'N1', 'D', 'L19', 'North', 6600.0, 7400.0, 10800.0, 12000.0, 0.0, 2000.0, 12.0), ('RACK-D09', 'N1', 'D', 'M19', 'North', 7400.0, 8200.0, 10800.0, 12000.0, 0.0, 2000.0, 12.0), ('RACK-D10', 'C1', 'D', 'N19', 'North', 8200.0, 8800.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D11', 'C1', 'D', 'O19', 'North', 8800.0, 9400.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D12', 'C1', 'D', 'T19', 'North', 11400.0, 12000.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D13', 'C1', 'D', 'U19', 'North', 12000.0, 12600.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D14', 'C1', 'D', 'V19', 'North', 12600.0, 13200.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D15', 'C1', 'D', 'W19', 'North', 13200.0, 13800.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D16', 'C1', 'D', 'X19', 'North', 13800.0, 14400.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D17', 'C1', 'D', 'Y19', 'North', 14400.0, 15000.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D18', 'C1', 'D', 'Z19', 'North', 15000.0, 15600.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D19', 'C1', 'D', 'AC19', 'North', 16800.0, 17400.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D20', 'C1', 'D', 'AD19', 'North', 17400.0, 18000.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D21', 'C1', 'D', 'AE19', 'North', 18000.0, 18600.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D22', 'C1', 'D', 'AF19', 'North', 18600.0, 19200.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-D23', 'C1', 'D', 'AG19', 'North', 19200.0, 19800.0, 10800.0, 12000.0, 0.0, 2000.0, 8.0), ('RACK-E01', 'C1', 'E', 'D23', 'South', 1800.0, 2400.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E02', 'C1', 'E', 'E23', 'South', 2400.0, 3000.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E03', 'C1', 'E', 'F23', 'South', 3000.0, 3600.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E04', 'C1', 'E', 'G23', 'South', 3600.0, 4200.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E05', 'C1', 'E', 'I23', 'South', 4800.0, 5400.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E06', 'C1', 'E', 'J23', 'South', 5400.0, 6000.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E07', 'C1', 'E', 'K23', 'South', 6000.0, 6600.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E08', 'C1', 'E', 'L23', 'South', 6600.0, 7200.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E09', 'C1', 'E', 'M23', 'South', 7200.0, 7800.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E10', 'N1', 'E', 'N23', 'South', 7800.0, 8600.0, 13200.0, 14400.0, 0.0, 2000.0, 12.0), ('RACK-E11', 'C1', 'E', 'O23', 'South', 8600.0, 9200.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E12', 'C1', 'E', 'T23', 'South', 11400.0, 12000.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E13', 'C1', 'E', 'U23', 'South', 12000.0, 12600.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E14', 'C1', 'E', 'V23', 'South', 12600.0, 13200.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E15', 'C1', 'E', 'W23', 'South', 13200.0, 13800.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E16', 'C1', 'E', 'X23', 'South', 13800.0, 14400.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E17', 'C1', 'E', 'Y23', 'South', 14400.0, 15000.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E18', 'C1', 'E', 'AB23', 'South', 16200.0, 16800.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E19', 'C1', 'E', 'AC23', 'South', 16800.0, 17400.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E20', 'C1', 'E', 'AD23', 'South', 17400.0, 18000.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E21', 'C1', 'E', 'AE23', 'South', 18000.0, 18600.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-E22', 'C1', 'E', 'AF23', 'South', 18600.0, 19200.0, 13200.0, 14400.0, 0.0, 2000.0, 8.0), ('RACK-F01', 'C1', 'F', 'D28', 'North', 1800.0, 2400.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F02', 'C1', 'F', 'E28', 'North', 2400.0, 3000.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F03', 'C1', 'F', 'F28', 'North', 3000.0, 3600.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F04', 'C1', 'F', 'G28', 'North', 3600.0, 4200.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F05', 'C1', 'F', 'I28', 'North', 4800.0, 5400.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F06', 'C1', 'F', 'J28', 'North', 5400.0, 6000.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F07', 'C1', 'F', 'K28', 'North', 6000.0, 6600.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F08', 'C1', 'F', 'L28', 'North', 6600.0, 7200.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F09', 'C1', 'F', 'M28', 'North', 7200.0, 7800.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F10', 'N1', 'F', 'T28', 'North', 11400.0, 12200.0, 16200.0, 17400.0, 0.0, 2000.0, 12.0), ('RACK-F11', 'N1', 'F', 'U28', 'North', 12200.0, 13000.0, 16200.0, 17400.0, 0.0, 2000.0, 12.0), ('RACK-F12', 'C1', 'F', 'V28', 'North', 13000.0, 13600.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F13', 'C1', 'F', 'W28', 'North', 13600.0, 14200.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F14', 'C1', 'F', 'X28', 'North', 14200.0, 14800.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F15', 'C1', 'F', 'Y28', 'North', 14800.0, 15400.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F16', 'C1', 'F', 'Z28', 'North', 15400.0, 16000.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F17', 'C1', 'F', 'AD28', 'North', 17800.0, 18400.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F18', 'C1', 'F', 'AE28', 'North', 18400.0, 19000.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F19', 'C1', 'F', 'AF28', 'North', 19000.0, 19600.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0), ('RACK-F20', 'C1', 'F', 'AG28', 'North', 19600.0, 20200.0, 16200.0, 17400.0, 0.0, 2000.0, 8.0)]

CRAHS = [('CRAH-A01', 'CU', 'A', 'H05', 'South', 4200.0, 4800.0, 2400.0, 3600.0, 0.0, 2000.0, 150.0), ('CRAH-A02', 'CU', 'A', 'P05', 'South', 9200.0, 9800.0, 2400.0, 3600.0, 0.0, 2000.0, 150.0), ('CRAH-A03', 'CU', 'A', 'AA05', 'South', 15600.0, 16200.0, 2400.0, 3600.0, 0.0, 2000.0, 150.0), ('CRAH-B01', 'CU', 'B', 'H10', 'North', 4200.0, 4800.0, 5400.0, 6600.0, 0.0, 2000.0, 150.0), ('CRAH-B02', 'CU', 'B', 'P10', 'North', 9400.0, 10000.0, 5400.0, 6600.0, 0.0, 2000.0, 150.0), ('CRAH-B03', 'CU', 'B', 'AB10', 'North', 16200.0, 16800.0, 5400.0, 6600.0, 0.0, 2000.0, 150.0), ('CRAH-C01', 'CU', 'C', 'G14', 'South', 3600.0, 4200.0, 7800.0, 9000.0, 0.0, 2000.0, 150.0), ('CRAH-C02', 'CU', 'C', 'P14', 'South', 9000.0, 9600.0, 7800.0, 9000.0, 0.0, 2000.0, 150.0), ('CRAH-C03', 'CU', 'C', 'Y14', 'South', 14600.0, 15200.0, 7800.0, 9000.0, 0.0, 2000.0, 150.0), ('CRAH-D01', 'CU', 'D', 'H19', 'North', 4200.0, 4800.0, 10800.0, 12000.0, 0.0, 2000.0, 150.0), ('CRAH-D02', 'CU', 'D', 'P19', 'North', 9400.0, 10000.0, 10800.0, 12000.0, 0.0, 2000.0, 150.0), ('CRAH-D03', 'CU', 'D', 'AB19', 'North', 16200.0, 16800.0, 10800.0, 12000.0, 0.0, 2000.0, 150.0), ('CRAH-E01', 'CU', 'E', 'H23', 'South', 4200.0, 4800.0, 13200.0, 14400.0, 0.0, 2000.0, 150.0), ('CRAH-E02', 'CU', 'E', 'P23', 'South', 9200.0, 9800.0, 13200.0, 14400.0, 0.0, 2000.0, 150.0), ('CRAH-E03', 'CU', 'E', 'AA23', 'South', 15600.0, 16200.0, 13200.0, 14400.0, 0.0, 2000.0, 150.0), ('CRAH-F01', 'CU', 'F', 'H28', 'North', 4200.0, 4800.0, 16200.0, 17400.0, 0.0, 2000.0, 150.0), ('CRAH-F02', 'CU', 'F', 'P28', 'North', 9000.0, 9600.0, 16200.0, 17400.0, 0.0, 2000.0, 150.0), ('CRAH-F03', 'CU', 'F', 'AC28', 'North', 17200.0, 17800.0, 16200.0, 17400.0, 0.0, 2000.0, 150.0), ('CRAH-01', 'CRAH', 'SouthWall', 'B01', 'North', 600.0, 1800.0, 0.0, 900.0, 0.0, 2000.0, 250.0), ('CRAH-02', 'CRAH', 'SouthWall', 'P01', 'North', 9000.0, 10200.0, 0.0, 900.0, 0.0, 2000.0, 250.0), ('CRAH-03', 'CRAH', 'SouthWall', 'AC01', 'North', 16800.0, 18000.0, 0.0, 900.0, 0.0, 2000.0, 250.0), ('CRAH-04', 'CRAH', 'SouthWall', 'AQ01', 'North', 25200.0, 26400.0, 0.0, 900.0, 0.0, 2000.0, 250.0)]

PDUS = [('PDU-01', '', 'AJ05', 'North', 21000.0, 21762.0, 2400.0, 3213.0, 0.0, 1959.0, 225.0), ('PDU-02', '', 'AK10', 'North', 21600.0, 22362.0, 5787.0, 6600.0, 0.0, 1959.0, 225.0), ('PDU-03', '', 'AJ14', 'North', 21000.0, 21762.0, 7800.0, 8613.0, 0.0, 1959.0, 225.0), ('PDU-04', '', 'AK19', 'North', 21600.0, 22362.0, 11187.0, 12000.0, 0.0, 1959.0, 225.0), ('PDU-05', '', 'AJ23', 'North', 21000.0, 21762.0, 13200.0, 14013.0, 0.0, 1959.0, 225.0), ('PDU-06', '', 'AK28', 'North', 21600.0, 22362.0, 16587.0, 17400.0, 0.0, 1959.0, 225.0)]

CONTAINMENT_ROOFS = [('CAC-BC-Roof-West', 'CAC-BC', 'West', 1800.0, 10200.0, 6500.0, 7900.0, 2000.0, 2055.5), ('CAC-BC-Roof-East', 'CAC-BC', 'East', 11400.0, 19800.0, 6500.0, 7900.0, 2000.0, 2055.5), ('CAC-DE-Roof-West', 'CAC-DE', 'West', 1800.0, 10200.0, 11900.0, 13300.0, 2000.0, 2055.5), ('CAC-DE-Roof-East', 'CAC-DE', 'East', 11400.0, 19800.0, 11900.0, 13300.0, 2000.0, 2055.5)]

CONTAINMENT_DOORS = [('CAC-BC-Door-WestW', 'CAC-BC', 'West', 1740.0, 1800.0, 6600.0, 7800.0, 0.0, 2055.5), ('CAC-BC-Door-WestE', 'CAC-BC', 'West', 10200.0, 10260.0, 6600.0, 7800.0, 0.0, 2055.5), ('CAC-BC-Door-EastW', 'CAC-BC', 'East', 11340.0, 11400.0, 6600.0, 7800.0, 0.0, 2055.5), ('CAC-BC-Door-EastE', 'CAC-BC', 'East', 19800.0, 19860.0, 6600.0, 7800.0, 0.0, 2055.5), ('CAC-DE-Door-WestW', 'CAC-DE', 'West', 1740.0, 1800.0, 12000.0, 13200.0, 0.0, 2055.5), ('CAC-DE-Door-WestE', 'CAC-DE', 'West', 10200.0, 10260.0, 12000.0, 13200.0, 0.0, 2055.5), ('CAC-DE-Door-EastW', 'CAC-DE', 'East', 11340.0, 11400.0, 12000.0, 13200.0, 0.0, 2055.5), ('CAC-DE-Door-EastE', 'CAC-DE', 'East', 19800.0, 19860.0, 12000.0, 13200.0, 0.0, 2055.5)]

SPRINKLERS = [('SPK-C01', 'Ceiling', 1500.0, 1500.0, 3574.6, 3600.0), ('SPK-C02', 'Ceiling', 4500.0, 1500.0, 3574.6, 3600.0), ('SPK-C03', 'Ceiling', 7500.0, 1500.0, 3574.6, 3600.0), ('SPK-C04', 'Ceiling', 10500.0, 1500.0, 3574.6, 3600.0), ('SPK-C05', 'Ceiling', 13500.0, 1500.0, 3574.6, 3600.0), ('SPK-C06', 'Ceiling', 16500.0, 1500.0, 3574.6, 3600.0), ('SPK-C07', 'Ceiling', 19500.0, 1500.0, 3574.6, 3600.0), ('SPK-C08', 'Ceiling', 22500.0, 1500.0, 3574.6, 3600.0), ('SPK-C09', 'Ceiling', 25500.0, 1500.0, 3574.6, 3600.0), ('SPK-C10', 'Ceiling', 1500.0, 4500.0, 3574.6, 3600.0), ('SPK-C11', 'Ceiling', 4500.0, 4500.0, 3574.6, 3600.0), ('SPK-C12', 'Ceiling', 7500.0, 4500.0, 3574.6, 3600.0), ('SPK-C13', 'Ceiling', 10500.0, 4500.0, 3574.6, 3600.0), ('SPK-C14', 'Ceiling', 13500.0, 4500.0, 3574.6, 3600.0), ('SPK-C15', 'Ceiling', 16500.0, 4500.0, 3574.6, 3600.0), ('SPK-C16', 'Ceiling', 19500.0, 4500.0, 3574.6, 3600.0), ('SPK-C17', 'Ceiling', 22500.0, 4500.0, 3574.6, 3600.0), ('SPK-C18', 'Ceiling', 25500.0, 4500.0, 3574.6, 3600.0), ('SPK-C19', 'Ceiling', 1500.0, 7500.0, 3574.6, 3600.0), ('SPK-C20', 'Ceiling', 4500.0, 7500.0, 3574.6, 3600.0), ('SPK-C21', 'Ceiling', 7500.0, 7500.0, 3574.6, 3600.0), ('SPK-C22', 'Ceiling', 10500.0, 7500.0, 3574.6, 3600.0), ('SPK-C23', 'Ceiling', 13500.0, 7500.0, 3574.6, 3600.0), ('SPK-C24', 'Ceiling', 16500.0, 7500.0, 3574.6, 3600.0), ('SPK-C25', 'Ceiling', 19500.0, 7500.0, 3574.6, 3600.0), ('SPK-C26', 'Ceiling', 22500.0, 7500.0, 3574.6, 3600.0), ('SPK-C27', 'Ceiling', 25500.0, 7500.0, 3574.6, 3600.0), ('SPK-C28', 'Ceiling', 1500.0, 10500.0, 3574.6, 3600.0), ('SPK-C29', 'Ceiling', 4500.0, 10500.0, 3574.6, 3600.0), ('SPK-C30', 'Ceiling', 7500.0, 10500.0, 3574.6, 3600.0), ('SPK-C31', 'Ceiling', 10500.0, 10500.0, 3574.6, 3600.0), ('SPK-C32', 'Ceiling', 13500.0, 10500.0, 3574.6, 3600.0), ('SPK-C33', 'Ceiling', 16500.0, 10500.0, 3574.6, 3600.0), ('SPK-C34', 'Ceiling', 19500.0, 10500.0, 3574.6, 3600.0), ('SPK-C35', 'Ceiling', 22500.0, 10500.0, 3574.6, 3600.0), ('SPK-C36', 'Ceiling', 25500.0, 10500.0, 3574.6, 3600.0), ('SPK-C37', 'Ceiling', 1500.0, 13500.0, 3574.6, 3600.0), ('SPK-C38', 'Ceiling', 4500.0, 13500.0, 3574.6, 3600.0), ('SPK-C39', 'Ceiling', 7500.0, 13500.0, 3574.6, 3600.0), ('SPK-C40', 'Ceiling', 10500.0, 13500.0, 3574.6, 3600.0), ('SPK-C41', 'Ceiling', 13500.0, 13500.0, 3574.6, 3600.0), ('SPK-C42', 'Ceiling', 16500.0, 13500.0, 3574.6, 3600.0), ('SPK-C43', 'Ceiling', 19500.0, 13500.0, 3574.6, 3600.0), ('SPK-C44', 'Ceiling', 22500.0, 13500.0, 3574.6, 3600.0), ('SPK-C45', 'Ceiling', 25500.0, 13500.0, 3574.6, 3600.0), ('SPK-C46', 'Ceiling', 1500.0, 16500.0, 3574.6, 3600.0), ('SPK-C47', 'Ceiling', 4500.0, 16500.0, 3574.6, 3600.0), ('SPK-C48', 'Ceiling', 7500.0, 16500.0, 3574.6, 3600.0), ('SPK-C49', 'Ceiling', 10500.0, 16500.0, 3574.6, 3600.0), ('SPK-C50', 'Ceiling', 13500.0, 16500.0, 3574.6, 3600.0), ('SPK-C51', 'Ceiling', 16440.0, 16470.0, 3574.6, 3600.0), ('SPK-C52', 'Ceiling', 19500.0, 16500.0, 3574.6, 3600.0), ('SPK-C53', 'Ceiling', 22500.0, 16500.0, 3574.6, 3600.0), ('SPK-C54', 'Ceiling', 25500.0, 16410.0, 3574.6, 3600.0), ('SPK-C55', 'Ceiling', 1500.0, 19500.0, 3574.6, 3600.0), ('SPK-C56', 'Ceiling', 4500.0, 19500.0, 3574.6, 3600.0), ('SPK-C57', 'Ceiling', 7500.0, 19500.0, 3574.6, 3600.0), ('SPK-C58', 'Ceiling', 10500.0, 19500.0, 3574.6, 3600.0), ('SPK-C59', 'Ceiling', 13500.0, 19500.0, 3574.6, 3600.0), ('SPK-C60', 'Ceiling', 16500.0, 19500.0, 3574.6, 3600.0), ('SPK-C61', 'Ceiling', 19500.0, 19500.0, 3574.6, 3600.0), ('SPK-C62', 'Ceiling', 22500.0, 19500.0, 3574.6, 3600.0), ('SPK-C63', 'Ceiling', 25500.0, 19500.0, 3574.6, 3600.0), ('SPK-A01', 'InAisle', 2300.0, 7200.0, 1890.0, 2000.0), ('SPK-A02', 'InAisle', 4766.7, 7200.0, 1890.0, 2000.0), ('SPK-A03', 'InAisle', 7233.3, 7200.0, 1890.0, 2000.0), ('SPK-A04', 'InAisle', 9700.0, 7200.0, 1890.0, 2000.0), ('SPK-A05', 'InAisle', 11900.0, 7200.0, 1890.0, 2000.0), ('SPK-A06', 'InAisle', 14366.7, 7200.0, 1890.0, 2000.0), ('SPK-A07', 'InAisle', 16833.3, 7200.0, 1890.0, 2000.0), ('SPK-A08', 'InAisle', 19300.0, 7200.0, 1890.0, 2000.0), ('SPK-A09', 'InAisle', 2300.0, 12600.0, 1890.0, 2000.0), ('SPK-A10', 'InAisle', 4766.7, 12600.0, 1890.0, 2000.0), ('SPK-A11', 'InAisle', 7233.3, 12600.0, 1890.0, 2000.0), ('SPK-A12', 'InAisle', 9700.0, 12600.0, 1890.0, 2000.0), ('SPK-A13', 'InAisle', 11900.0, 12600.0, 1890.0, 2000.0), ('SPK-A14', 'InAisle', 14366.7, 12600.0, 1890.0, 2000.0), ('SPK-A15', 'InAisle', 16833.3, 12600.0, 1890.0, 2000.0), ('SPK-A16', 'InAisle', 19300.0, 12600.0, 1890.0, 2000.0)]

ROUTES = [('BW-CD', 'BW-1', 'Branch', 'X', 'rect', 0.0, 18700.0, 9836.0, 9964.0, 2600.0, 2747.0, 18700.0), ('BW-TRUNK-S', 'BW-1', 'Trunk', 'Y', 'rect', 1136.0, 1264.0, 4436.0, 9836.0, 2600.0, 2747.0, 5400.0), ('BW-TRUNK-N', 'BW-1', 'Trunk', 'Y', 'rect', 1136.0, 1264.0, 9964.0, 15364.0, 2600.0, 2747.0, 5400.0), ('BW-AB', 'BW-1', 'Branch', 'X', 'rect', 1264.0, 18700.0, 4436.0, 4564.0, 2600.0, 2747.0, 17436.0), ('BW-EF', 'BW-1', 'Branch', 'X', 'rect', 1264.0, 19100.0, 15236.0, 15364.0, 2600.0, 2747.0, 17836.0), ('CT-CD', 'CT-1', 'Branch', 'X', 'rect', 0.0, 18700.0, 9558.5, 10241.5, -200.0, -73.0, 18700.0), ('CT-TRUNK-S', 'CT-1', 'Trunk', 'Y', 'rect', 858.5, 1541.5, 4158.5, 9558.5, -200.0, -73.0, 5400.0), ('CT-TRUNK-N', 'CT-1', 'Trunk', 'Y', 'rect', 858.5, 1541.5, 10241.5, 15641.5, -200.0, -73.0, 5400.0), ('CT-AB', 'CT-1', 'Branch', 'X', 'rect', 1541.5, 18700.0, 4158.5, 4841.5, -200.0, -73.0, 17158.5), ('CT-EF', 'CT-1', 'Branch', 'X', 'rect', 1541.5, 19100.0, 14958.5, 15641.5, -200.0, -73.0, 17558.5), ('CHW-CD', 'CHW-1', 'Branch', 'X', 'pipe', 0.0, 18700.0, 9815.85, 9984.15, -584.15, -415.85, 18700.0), ('CHW-TRUNK-N', 'CHW-1', 'Trunk', 'Y', 'pipe', 1115.85, 1284.15, 9984.15, 15384.15, -584.15, -415.85, 5400.0), ('CHW-TRUNK-S1', 'CHW-1', 'Trunk', 'Y', 'pipe', 1115.85, 1284.15, 4584.15, 9815.85, -584.15, -415.85, 5231.7), ('CHW-AB', 'CHW-1', 'Branch', 'X', 'pipe', 1115.85, 18700.0, 4415.85, 4584.15, -584.15, -415.85, 17584.15), ('CHW-TRUNK-S2', 'CHW-1', 'Trunk', 'Y', 'pipe', 1115.85, 1284.15, 365.85, 4415.85, -584.15, -415.85, 4050.0), ('CHW-SOUTH', 'CHW-1', 'Branch', 'X', 'pipe', 1284.15, 25200.0, 365.85, 534.15, -584.15, -415.85, 23915.85), ('CHW-EF', 'CHW-1', 'Branch', 'X', 'pipe', 1284.15, 19100.0, 15215.85, 15384.15, -584.15, -415.85, 17815.85)]


def det_guid(key: str) -> str:
    h = hashlib.md5(key.encode("utf-8")).hexdigest()
    return ifcopenshell.guid.compress(h)


def make_mat_z(cx_mm: float, cy_mm: float, z0_mm: float, facing_deg: float = 0.0) -> np.ndarray:
    """Placement 4x4 matrix with translation in METRES and Z rotation about local origin."""
    th = math.radians(facing_deg)
    c, s = math.cos(th), math.sin(th)
    M = np.eye(4, dtype=float)
    M[0, 0], M[0, 1] = c, -s
    M[1, 0], M[1, 1] = s, c
    M[0, 3] = cx_mm / 1000.0
    M[1, 3] = cy_mm / 1000.0
    M[2, 3] = z0_mm / 1000.0
    return M


def make_mat_axis(axis: str, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> np.ndarray:
    """Right-handed placement matrix (translation in METRES) aligning local +Z along X, Y, or Z."""
    M = np.eye(4, dtype=float)
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    cz = 0.5 * (z0 + z1)
    if axis == "X":
        M[:3, :3] = np.array([
            [0.0, 0.0, 1.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
        ], dtype=float)
        M[0, 3], M[1, 3], M[2, 3] = x0 / 1000.0, cy / 1000.0, cz / 1000.0
    elif axis == "Y":
        M[:3, :3] = np.array([
            [-1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, 1.0, 0.0],
        ], dtype=float)
        M[0, 3], M[1, 3], M[2, 3] = cx / 1000.0, y0 / 1000.0, cz / 1000.0
    else:
        M[0, 3], M[1, 3], M[2, 3] = cx / 1000.0, cy / 1000.0, z0 / 1000.0
    return M


def add_extruded_rect(f, body, elem, width_mm: float, depth_mm: float, height_mm: float, M: np.ndarray) -> None:
    p2d = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0))
    pos2d = f.create_entity("IfcAxis2Placement2D", Location=p2d)
    prof = f.create_entity("IfcRectangleProfileDef", ProfileType="AREA", Position=pos2d, XDim=float(width_mm), YDim=float(depth_mm))
    p3d = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    d_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    d_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    pos3d = f.create_entity("IfcAxis2Placement3D", Location=p3d, Axis=d_z, RefDirection=d_x)
    solid = f.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, Position=pos3d, ExtrudedDirection=d_z, Depth=float(height_mm))
    rep = f.create_entity("IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[solid])
    ifcopenshell.api.run("geometry.assign_representation", f, product=elem, representation=rep)
    ifcopenshell.api.run("geometry.edit_object_placement", f, product=elem, matrix=M)


def add_extruded_circle(f, body, elem, radius_mm: float, height_mm: float, M: np.ndarray) -> None:
    p2d = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0))
    pos2d = f.create_entity("IfcAxis2Placement2D", Location=p2d)
    prof = f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Position=pos2d, Radius=float(radius_mm))
    p3d = f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    d_z = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    d_x = f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    pos3d = f.create_entity("IfcAxis2Placement3D", Location=p3d, Axis=d_z, RefDirection=d_x)
    solid = f.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, Position=pos3d, ExtrudedDirection=d_z, Depth=float(height_mm))
    rep = f.create_entity("IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[solid])
    ifcopenshell.api.run("geometry.assign_representation", f, product=elem, representation=rep)
    ifcopenshell.api.run("geometry.edit_object_placement", f, product=elem, matrix=M)


def add_pset(f, elem, pset_name: str, props: dict) -> None:
    pset = ifcopenshell.api.run("pset.add_pset", f, product=elem, name=pset_name)
    ifcopenshell.api.run("pset.edit_pset", f, pset=pset, properties=props)


def build_model(out_path: str) -> None:
    f = ifcopenshell.file(schema="IFC4")
    project = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name="dc_model")
    project.GlobalId = det_guid("Project:dc_model")
    ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "MILLIMETRE"})

    ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
    body = ifcopenshell.api.run(
        "context.add_context", f,
        context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx
    )

    site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="DataCenter_Site")
    site.GlobalId = det_guid("Site:DataCenter_Site")
    building = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="Hall_Seed000_D000")
    building.GlobalId = det_guid("Building:Hall_Seed000_D000")
    storey = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="Level_01")
    storey.GlobalId = det_guid("Storey:Level_01")
    storey.Elevation = 0.0

    ifcopenshell.api.run("aggregate.assign_object", f, relating_object=project, products=[site])
    ifcopenshell.api.run("aggregate.assign_object", f, relating_object=site, products=[building])
    ifcopenshell.api.run("aggregate.assign_object", f, relating_object=building, products=[storey])

    products = []
    sys_members = {"CT-1": [], "BW-1": [], "CHW-1": []}

    for name, predef, obj_type, x0, x1, y0, y1, z0, z1 in SLABS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSlab", predefined_type=predef, name=name)
        el.GlobalId = det_guid(f"Slab:{name}")
        el.ObjectType = obj_type
        el.Tag = name
        M = make_mat_z(0.5 * (x0 + x1), 0.5 * (y0 + y1), z0, 0.0)
        add_extruded_rect(f, body, el, x1 - x0, y1 - y0, z1 - z0, M)
        add_pset(f, el, "Pset_DCM_Structure", {
            "Category": obj_type,
            "BottomElevation_mm": float(z0),
            "TopElevation_mm": float(z1),
            "Thickness_mm": float(z1 - z0),
        })
        products.append(el)

    for tag, x0, x1, y0, y1, z0, z1 in COLUMNS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcColumn", predefined_type="COLUMN", name=tag)
        el.GlobalId = det_guid(f"Col:{tag}")
        el.ObjectType = "StructuralColumn"
        el.Tag = tag
        M = make_mat_z(0.5 * (x0 + x1), 0.5 * (y0 + y1), z0, 0.0)
        add_extruded_rect(f, body, el, x1 - x0, y1 - y0, z1 - z0, M)
        add_pset(f, el, "Pset_DCM_Structure", {
            "Category": "StructuralColumn",
            "Width_mm": float(x1 - x0),
            "Depth_mm": float(y1 - y0),
            "Height_mm": float(z1 - z0),
        })
        products.append(el)

    for tag, rtype, row, tile_addr, facing, x0, x1, y0, y1, z0, z1, pwr in RACKS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcFurniture", predefined_type="USERDEFINED", name=tag)
        el.GlobalId = det_guid(f"Rack:{tag}")
        el.ObjectType = "Rack"
        el.Tag = tag
        deg = 180.0 if facing == "South" else 0.0
        M = make_mat_z(0.5 * (x0 + x1), 0.5 * (y0 + y1), z0, deg)
        add_extruded_rect(f, body, el, x1 - x0, y1 - y0, z1 - z0, M)
        add_pset(f, el, "Pset_DCM_Equipment", {
            "ServiceCategory": "Cabinet",
            "Type": rtype,
            "Row": row,
            "TileAddress": tile_addr,
            "Facing": facing,
            "FacingAngle_deg": float(deg),
            "Width_mm": float(x1 - x0),
            "Depth_mm": float(y1 - y0),
            "Height_mm": float(z1 - z0),
            "Power_kW": float(pwr),
        })
        products.append(el)

    for tag, ctype, row, tile_addr, facing, x0, x1, y0, y1, z0, z1, cool in CRAHS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcUnitaryEquipment", predefined_type="AIRCONDITIONINGUNIT", name=tag)
        el.GlobalId = det_guid(f"CRAH:{tag}")
        el.ObjectType = "CRAH"
        el.Tag = tag
        deg = 180.0 if facing == "South" else 0.0
        M = make_mat_z(0.5 * (x0 + x1), 0.5 * (y0 + y1), z0, deg)
        add_extruded_rect(f, body, el, x1 - x0, y1 - y0, z1 - z0, M)
        add_pset(f, el, "Pset_DCM_Equipment", {
            "ServiceCategory": "CRAH",
            "Type": ctype,
            "Row": row,
            "TileAddress": tile_addr,
            "Facing": facing,
            "FacingAngle_deg": float(deg),
            "Width_mm": float(x1 - x0),
            "Depth_mm": float(y1 - y0),
            "Height_mm": float(z1 - z0),
            "Cooling_kW": float(cool),
        })
        products.append(el)

    for tag, row, tile_addr, facing, x0, x1, y0, y1, z0, z1, kva in PDUS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcElectricDistributionBoard", predefined_type="DISTRIBUTIONBOARD", name=tag)
        el.GlobalId = det_guid(f"PDU:{tag}")
        el.ObjectType = "PDU"
        el.Tag = tag
        deg = 180.0 if facing == "South" else 0.0
        M = make_mat_z(0.5 * (x0 + x1), 0.5 * (y0 + y1), z0, deg)
        add_extruded_rect(f, body, el, x1 - x0, y1 - y0, z1 - z0, M)
        add_pset(f, el, "Pset_DCM_Equipment", {
            "ServiceCategory": "PDU",
            "Type": "PDU",
            "Row": row,
            "TileAddress": tile_addr,
            "Facing": facing,
            "FacingAngle_deg": float(deg),
            "Width_mm": float(x1 - x0),
            "Depth_mm": float(y1 - y0),
            "Height_mm": float(z1 - z0),
            "Rating_kVA": float(kva),
            "DedicatedSpaceTop_mm": 3600.0,
        })
        products.append(el)

    for name, aisle, side, x0, x1, y0, y1, z0, z1 in CONTAINMENT_ROOFS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcPlate", predefined_type="USERDEFINED", name=name)
        el.GlobalId = det_guid(f"Roof:{name}")
        el.ObjectType = "ContainmentRoof"
        el.Tag = name
        M = make_mat_z(0.5 * (x0 + x1), 0.5 * (y0 + y1), z0, 0.0)
        add_extruded_rect(f, body, el, x1 - x0, y1 - y0, z1 - z0, M)
        add_pset(f, el, "Pset_DCM_Containment", {
            "Aisle": aisle,
            "Block": side,
            "Component": "Roof",
            "BottomElevation_mm": float(z0),
            "TopElevation_mm": float(z1),
        })
        products.append(el)

    for name, aisle, side, x0, x1, y0, y1, z0, z1 in CONTAINMENT_DOORS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcDoor", predefined_type="DOOR", name=name)
        el.GlobalId = det_guid(f"Door:{name}")
        el.ObjectType = "ContainmentDoor"
        el.Tag = name
        M = make_mat_z(0.5 * (x0 + x1), 0.5 * (y0 + y1), z0, 0.0)
        add_extruded_rect(f, body, el, x1 - x0, y1 - y0, z1 - z0, M)
        add_pset(f, el, "Pset_DCM_Containment", {
            "Aisle": aisle,
            "Block": side,
            "Component": "EndDoor",
            "BottomElevation_mm": float(z0),
            "TopElevation_mm": float(z1),
        })
        products.append(el)

    for tag, zone, hx, hy, def_z, z_top in SPRINKLERS:
        el = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcFireSuppressionTerminal", predefined_type="SPRINKLER", name=tag)
        el.GlobalId = det_guid(f"SPK:{tag}")
        el.ObjectType = "SprinklerHead"
        el.Tag = tag
        M = make_mat_z(hx, hy, def_z, 0.0)
        add_extruded_circle(f, body, el, 25.0, z_top - def_z, M)
        add_pset(f, el, "Pset_DCM_Sprinkler", {
            "Zone": zone,
            "DeflectorElevation_mm": float(def_z),
            "TopElevation_mm": float(z_top),
            "RequiredClearanceBelow_mm": 460.0,
            "ObstructionCheckDepth_mm": 450.0,
        })
        products.append(el)

    for name, svc, role, axis, shape, x0, x1, y0, y1, z0, z1, length_mm in ROUTES:
        if svc == "CT-1":
            ifc_cls, predef, obj_t = "IfcCableCarrierSegment", "CABLELADDERSEGMENT", "CableTray"
            sys_name, zone = "Telecom", "UnderFloor"
        elif svc == "BW-1":
            ifc_cls, predef, obj_t = "IfcCableSegment", "BUSBARSEGMENT", "Busway"
            sys_name, zone = "Power", "Overhead"
        else:
            ifc_cls, predef, obj_t = "IfcPipeSegment", "RIGIDSEGMENT", "CHWPipe"
            sys_name, zone = "ChilledWater", "UnderFloor"

        el = ifcopenshell.api.run("root.create_entity", f, ifc_class=ifc_cls, predefined_type=predef, name=name)
        el.GlobalId = det_guid(f"Route:{name}")
        el.ObjectType = obj_t
        el.Tag = name

        M = make_mat_axis(axis, x0, x1, y0, y1, z0, z1)
        if shape == "pipe":
            r_ins = 0.5 * (z1 - z0)
            add_extruded_circle(f, body, el, r_ins, length_mm, M)
        else:
            w_prof = (y1 - y0) if axis == "X" else (x1 - x0)
            h_prof = z1 - z0
            add_extruded_rect(f, body, el, w_prof, h_prof, length_mm, M)

        props = {
            "Service": svc,
            "System": sys_name,
            "Role": role,
            "Axis": axis,
            "ElevationZone": zone,
            "BottomElevation_mm": float(z0),
            "TopElevation_mm": float(z1),
            "CenterElevation_mm": float(0.5 * (z0 + z1)),
            "Length_mm": float(length_mm),
            "Width_mm": float(683.0 if svc == "CT-1" else (128.0 if svc == "BW-1" else 168.3)),
            "Height_mm": float(z1 - z0),
        }
        if svc == "CHW-1":
            props["BareOD_mm"] = 114.3
            props["InsulationThickness_mm"] = 27.0
            props["InsulatedOD_mm"] = 168.3
            props["MinCodeInsulation_mm"] = 25.4
        add_pset(f, el, "Pset_DCM_Service", props)
        products.append(el)
        sys_members[svc].append(el)

    ifcopenshell.api.run("spatial.assign_container", f, relating_structure=storey, products=products)

    for svc, desc in [("CT-1", "Telecom Cable Tray System"), ("BW-1", "Power Busway System"), ("CHW-1", "Chilled Water Piping System")]:
        sysobj = ifcopenshell.api.run("system.add_system", f, ifc_class="IfcDistributionSystem")
        sysobj.GlobalId = det_guid(f"System:{svc}")
        sysobj.Name = svc
        sysobj.Description = desc
        ifcopenshell.api.run("system.assign_system", f, products=sys_members[svc], system=sysobj)

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    f.write(out_path)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"
    build_model(target)
