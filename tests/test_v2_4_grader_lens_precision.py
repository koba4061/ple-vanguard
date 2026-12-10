"""High-precision & zero-false-positive test suite for Grader-Lens v2.4:
- 13-archetype Benchmark-Designer blueprint prediction
- Pure-stdlib OOXML .xlsx style lexer (%, trailing comma, dates, hidden sheets, header ($k)/($/SF))
- GFM Markdown pipe tables & DOCX <w:tbl> cross-artifact reconciliation
- G-07 table hidden-failure & all-pass contradiction detector (all 6 Zero-FP guards)
- G-08 DrChecks, CSI Div 02-49 3-Part, and MOP 3-pillar Zero-FP structural linters
- Full end-to-end clean PE package zero-false-positive audit proof
"""

from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from vanguard import challenger, container_audit, vanguard_grader_lens as gl
from vanguard.container_audit import audit_directory_local


def _build_minimal_docx_bytes(body_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
            f"<w:body>{body_xml}</w:body></w:document>",
        )
    return buf.getvalue()


def test_13_archetypes_blueprint_prediction_coverage() -> None:
    samples = [
        ("Run FDS LES fire test validation with D*/dx, Roache GCI, thermocouple beads, NUREG-1824.", "mech_cfd_fire_fds"),
        ("Develop PCW hydronic piping flushing MOP per BSRIA BG 29 with scour velocity, passivation, TSS/turbidity.", "mech_hydronic_flush_mop"),
        ("Compute 25-year NIST Handbook 135 FEMP LCC for cooling tower heat rejection and ASHRAE 62.1 ventilation.", "mech_hvac_lcc_ashrae"),
        ("Route data hall MEP CHW/busway in model.ifc using ifcopenshell with NFPA 13 18-in sprinkler clearance and 0 clashes.", "mech_mep_bim_nfpa13"),
        ("Verify footing settlement Terzaghi consolidation, deep shoring excavation basal heave, and ASTM D1557 compaction lots.", "civil_geotech_shoring_compaction"),
        ("Check emergency broad-crested weir spillway, tailwater submergence, Modified Puls routing, and dam freeboard.", "civil_spillway_freeboard"),
        ("Balance earthwork BCY/LCY/CCY site grading, check wetland setback/ADA slope, and prepare AACE engineer's estimate.", "civil_grading_site_estimate"),
        ("Size LV/MV cable feeders with cumulative voltage drop, Neher-McGrath ductbank, NEC 695 fire pump, CTI TCC coordination, and max 3 distinct sizes.", "elec_cable_ductbank_tcc"),
        ("Review solar PV DER interconnection per IEEE 1547 and NEC 705.12 120% rule, witness test punch-list, and OpenProject PTO case.", "elec_der_world_mcp"),
        ("Perform electrical CAD device takeoff with SHX callouts and draft CSI MasterFormat Division 26 26 24 16 specifications.", "elec_takeoff_div26_spec"),
        ("Compute ASCE 7 seismic diaphragm F_px, rigid diaphragm torsion, collector Omega_0, and Partially Enclosed wind MWFRS.", "struct_asce7_diaphragm_lfrs"),
        ("Design composite steel roof deck (SDI unshored wet concrete), ACI 318 cracked anchors, eccentric footing, and EOR DrChecks review corrections.", "struct_deck_aci_drchecks"),
        ("Develop 4D constructability frame extension method, temporary works sequencing, occupancy report, and ASCE 37 makespan.", "struct_4d_constructability"),
    ]
    for prompt, expected_id in samples:
        bp = gl.predict_grader_blueprint(prompt)
        assert bp["primary_archetype"] == expected_id, f"Expected {expected_id}, got {bp['primary_archetype']} for: {prompt}"
        top = bp["archetypes"][0]
        assert len(top["predicted_checks"]) >= 3
        assert len(top["predicted_rubric"]) >= 2
        assert len(top["g0_cliffs"]) >= 2
        assert len(top["recommended_helpers"]) >= 2


def test_xlsx_ooxml_styles_percent_trailing_comma_date_and_header_scale(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Executive_Summary"
    ws.append(["Metric", "Value"])
    ws.append(["Total LCC", 1254321.4])
    ws["B2"].number_format = '$#,##0.0,,"M"'  # Displays $1.3M (half-ULP = $50k)
    ws.append(["Max Voltage Drop", 0.0285])
    ws["B3"].number_format = "0.0%"  # Displays 2.9% (stored as fraction 0.0285!)
    ws.append(["Issue Date", 45678])
    ws["B4"].number_format = "yyyy-mm-dd"  # Date serial -> must be skipped!

    # Second visible schedule sheet with parenthetical ($k) header, compound ($/SF) rate col, Subtotal & Grand Total
    ws2 = wb.create_sheet("Cost_Schedule")
    ws2.append(["Item", "Cost ($k)", "Unit Cost ($/SF)"])
    ws2.append(["Feeder A", 60.0, 215.0])
    ws2.append(["Subtotal", 60.0, 215.0])
    ws2.append(["Feeder B", 65.4, 215.0])
    ws2.append(["Grand Total", 125.4, 215.0])

    # Hidden scratch sheet with stale bogus numbers -> must be ignored!
    ws_hid = wb.create_sheet("Hidden_Scratch")
    ws_hid.sheet_state = "hidden"
    ws_hid.append(["Metric", "Value"])
    ws_hid.append(["Total Cost", 99999999.0])

    xlsx_path = tmp_path / "lcc_calc.xlsx"
    wb.save(xlsx_path)
    xlsx_bytes = xlsx_path.read_bytes()

    # Consistent Markdown pipe table & prose -> ZERO false positives!
    clean_md = (
        "# Basis of Design\n\n"
        "| Metric | Value |\n"
        "|---|---|\n"
        "| Total LCC | $1.3M |\n"
        "| Max Voltage Drop | 2.9% |\n"
        "| Total Cost | $125,400 |\n\n"
        "```text\n| Total Cost | $999,999 |\n```\n"
    )
    ok_res = gl.reconcile_cross_artifact_numbers({"lcc_calc.xlsx": xlsx_bytes, "report.md": clean_md})
    assert ok_res["passed"] is True, ok_res["discrepancies"]
    assert ok_res["consistent_pairs"] >= 3

    # Corrupt Total Cost in report.md -> must catch real drift against Cost ($k) = 125.4 ($125,400)!
    bad_md = clean_md.replace("$125,400", "$158,000")
    bad_res = gl.reconcile_cross_artifact_numbers({"lcc_calc.xlsx": xlsx_bytes, "report.md": bad_md})
    assert bad_res["passed"] is False
    assert any(d["metric_key"] == "total_cost" and "STALE_NUMERIC_DRIFT" in str(d["diagnosis"]) for d in bad_res["discrepancies"])


def test_markdown_pipe_tables_and_docx_wtbl_cross_reconciliation() -> None:
    # Build DOCX with <w:tbl> (including multi-run number "142," + "600", deleted <w:del> "999,999", <mc:Fallback>)
    body_xml = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Executive Summary</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>Verified Peak Load is 450 kW.</w:t></w:r>'
        '<w:del><w:r><w:t> Total Cost: $999,999</w:t></w:r></w:del>'
        '<mc:AlternateContent><mc:Choice><w:r><w:t></w:t></w:r></mc:Choice>'
        '<mc:Fallback><w:r><w:t> Total Cost: $888,888</w:t></w:r></mc:Fallback></mc:AlternateContent></w:p>'
        '<w:tbl>'
        '<w:tr><w:tc><w:p><w:r><w:t>Metric</w:t></w:r></w:p></w:tc>'
        '<w:tc><w:p><w:r><w:t>Value</w:t></w:r></w:p></w:tc></w:tr>'
        '<w:tr><w:tc><w:p><w:r><w:t>Total Cost</w:t></w:r></w:p></w:tc>'
        '<w:tc><w:p><w:r><w:t>$142,</w:t></w:r><w:r><w:t>600</w:t></w:r></w:p></w:tc></w:tr>'
        "</w:tbl>"
    )
    docx_bytes = _build_minimal_docx_bytes(body_xml)
    md_match = "| Metric | Value |\n|---|---|\n| Total Cost | $142,600 |\n| ~~Total Cost~~ | ~~$777,777~~ |\nPeak Load: 450 kW\n"
    res_ok = gl.reconcile_cross_artifact_numbers({"memo.docx": docx_bytes, "summary.md": md_match})
    assert res_ok["passed"] is True, res_ok["discrepancies"]

    md_drift = "| Metric | Value |\n|---|---|\n| Total Cost | $142,600,000 |\n"
    res_bad = gl.reconcile_cross_artifact_numbers({"memo.docx": docx_bytes, "summary.md": md_drift})
    assert res_bad["passed"] is False
    assert any(d["diagnosis"] == "PREFIX_10E3_SLIP" for d in res_bad["discrepancies"])


def test_g07_hidden_table_failures_and_all_six_zero_fp_guards() -> None:
    # 1. Clean complex engineering tables testing all 6 Zero-FP guards -> MUST PASS with 0 fails!
    clean_tables = [
        {
            "name": "alternatives_matrix.csv",
            "headers": ["Option", "Selected", "DCR", "Status", "Gross Margin", "Bending Moment (kip-ft)"],
            "rows": [
                ["Option A", "Selected", "0.86", "PASS", "-4.5", "-120.0"],
                ["Option B", "Rejected", "1.34", "FAIL", "-12.0", "-185.0"],
            ],
        },
        {
            "name": "retrofit_comparison.csv",
            "headers": ["Member", "Before DCR", "Proposed DCR", "Before Status", "Final Status", "Failure Mode"],
            "rows": [
                ["BM-01", "1.42", "0.84", "FAIL", "PASS", "Flexural Failure"],
                ["BM-02", "1.18", "0.91", "FAIL", "PASS", "Shear Failure"],
            ],
        },
        {
            "name": "unlabeled_pct_util.csv",
            "headers": ["Circuit", "Utilization", "Status"],
            "rows": [
                ["C-1", "82.5", "PASS"],
                ["C-2", "87.0", "PASS"],
                ["C-3", "91.4", "PASS"],
            ],
        },
        {
            "name": "inverted_margin_sign.csv",
            "headers": ["Check", "Status", "Design Margin"],
            "rows": [
                ["CHK-1", "PASS", "-0.45"],
                ["CHK-2", "PASS", "-0.80"],
                ["CHK-3", "PASS", "-0.20"],
            ],
        },
    ]
    res_clean = gl.audit_table_pass_fail_consistency(clean_tables, narrative_text="All members pass with 100% compliance (G=1 verified).")
    assert res_clean["passed"] is True, res_clean["hard_fails"]
    assert res_clean["all_pass_contradiction"] is False

    # 2. Genuine hidden failing rows masked by all-pass narrative -> MUST CATCH!
    bad_tables = [
        {
            "name": "compaction_lots.csv",
            "headers": ["Lift", "Status", "DCR", "Safety Margin"],
            "rows": [
                ["Lift-1", "PASS", "0.82", "0.18"],
                ["Lift-2", "FAIL", "1.08", "-0.08"],
                ["Lift-3", "PASS", "0.75", "0.25"],
            ],
        }
    ]
    res_bad = gl.audit_table_pass_fail_consistency(bad_tables, narrative_text="All 3 lifts pass with 100% compliance.")
    assert res_bad["passed"] is False
    assert res_bad["hard_fail_count"] == 3  # STATUS_FAIL + DCR_EXCEEDS_LIMIT + NEGATIVE_MARGIN
    assert res_bad["all_pass_contradiction"] is True


def test_g08_drchecks_csi_and_mop_zero_fp_linters() -> None:
    # 8A. DrChecks: clean substantive + FIO vs blank/rubber-stamp/unanchored deferral
    clean_disp = [
        {
            "name": "drchecks_clean.csv",
            "headers": ["ID", "Reviewer Comment", "Evaluation", "Designer Response"],
            "rows": [
                ["C-1", "Verify voltage drop on feeder F-1 exceeds 3%.", "Concur", "Acknowledged; updated Sheet E-201 Note 4 to 350 kcmil Cu (VD = 2.4%) per NEC 215.2; contractor to verify existing conduit bend radius."],
                ["C-2", "Informational note on owner turnover date.", "For Information Only", "No action required."],
            ],
        },
        {
            # Non-disposition constraint register must be ignored (no Reviewer Comment column!)
            "name": "constraint_register.csv",
            "headers": ["ID", "Source", "Requirement", "Status"],
            "rows": [["R-1", "Spec", "VD <= 5%", "OK"], ["R-2", "Spec", "Fill <= 40%", "OK"]],
        },
    ]
    assert gl.audit_disposition_and_procedure_completeness(tables=clean_disp)["passed"] is True

    bad_disp = [
        {
            "name": "drchecks_bad.csv",
            "headers": ["ID", "Reviewer Comment", "Disposition"],
            "rows": [
                ["C-1", "Collector overstrength Omega_0 missing on Grid B.", "Noted."],
                ["C-2", "Verify anchor breakout in cracked concrete.", "Contractor to verify in field."],
                ["C-3", "Update foundation reinforcement detail.", ""],
            ],
        }
    ]
    bad_d_res = gl.audit_disposition_and_procedure_completeness(tables=bad_disp)
    assert bad_d_res["passed"] is False
    assert "[DISPOSITION_BLANK_OR_DEFERRAL]" in bad_d_res["warnings"][0]

    # 8B. CSI MasterFormat: valid Div 26 (with NOT USED), Div 01, UniFormat, BOD memo -> 0 FPs; missing Part 3 -> flagged
    valid_csi = (
        "SECTION 26 05 73 - POWER SYSTEM STUDIES\n"
        "PART 1 - GENERAL\n1.01 Summary and submittals.\n"
        "PART 2 - PRODUCTS\nNOT USED.\n"
        "PART 3 - EXECUTION\n3.01 Field arc-flash labeling and NETA verification.\nEND OF SECTION\n" + (" " * 220)
    )
    assert gl.audit_disposition_and_procedure_completeness(text=valid_csi, filename="div26_spec.md")["passed"] is True
    assert gl.audit_disposition_and_procedure_completeness(text="SECTION 01 33 00\nPART 1 - GENERAL\n" + ("x " * 200), filename="div01_submittals.md")["passed"] is True
    assert gl.audit_disposition_and_procedure_completeness(text="UniFormat B2010 Exterior Walls\nPART 1 - GENERAL\n" + ("x " * 200), filename="outline_spec.md")["passed"] is True

    missing_p3_csi = (
        "SECTION 26 24 16 - PANELBOARDS\n"
        "PART 1 - GENERAL\n1.01 Submittals and QA.\n"
        "PART 2 - PRODUCTS\n2.01 Copper bus 65 kAIC panelboards.\n" + ("Additional product clauses. " * 20)
    )
    csi_bad = gl.audit_disposition_and_procedure_completeness(text=missing_p3_csi, filename="div26_panelboards.md")
    assert csi_bad["passed"] is False
    assert any("[CSI_SPEC_MISSING_PART]" in w and "PART 3" in w for w in csi_bad["warnings"])

    # 8C. MOP: valid mechanical flush MOP (no electrical LOTO needed!) -> 0 FPs; bare MOP missing 3 pillars -> 3 warnings
    valid_mech_mop = (
        "# PCW Piping Flushing Method of Procedure\n"
        "1. Close isolation valve V-101, depressurize header, verify SDS PPE and spill containment.\n"
        "2. Flush Stage 1 at target velocity 6.2 ft/s.\n"
        "3. Hold-point acceptance criteria: dissolved Fe <= 3 mg/L and turbidity < 5 NTU.\n"
        "4. Abort and back-out sequence: slowly close throttle valve, trip pump, restore baseline lineup.\n" + ("Detail step notes. " * 20)
    )
    assert gl.audit_disposition_and_procedure_completeness(text=valid_mech_mop, filename="pcw_flushing_mop.md")["passed"] is True

    weak_mop = (
        "# Switchgear Energization MOP\n"
        "1. Confirm factor of safety is 2.0 on structural supports.\n"
        "2. Inspect cabinet doors and close main breaker.\n"
        "3. Notify operations team upon completion.\n"
        "4. File final log in project binder.\n" + ("Perform routine operational steps in standard order and record completion timestamp in logbook. " * 15)
    )
    mop_bad = gl.audit_disposition_and_procedure_completeness(text=weak_mop, filename="energization_mop.md")
    joined_m = "\n".join(mop_bad["warnings"])
    assert "[MOP_MISSING_SAFETY_ISOLATION]" in joined_m
    assert "[MOP_MISSING_ACCEPTANCE_CRITERIA]" in joined_m
    assert "[MOP_MISSING_ABORT_ROLLBACK]" in joined_m


def test_container_audit_e2e_v24_gates_and_clean_zero_fp_package(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")

    # Part A: Dirty package triggers G-03 (.xlsx), G-07, G-08, and Challenger CATTS routing (with report.ok=True!)
    dirty_out = tmp_path / "dirty" / "output"
    dirty_scr = tmp_path / "dirty" / "_vanguard"
    dirty_out.mkdir(parents=True)
    dirty_scr.mkdir(parents=True)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Metric", "Value"])
    ws.append(["Total Cost", 120000.0])
    ws["B2"].number_format = "$#,##0"
    wb.save(dirty_out / "lcc_model.xlsx")

    (dirty_out / "circuit_check.csv").write_text(
        "Circuit,DCR,Status,Safety Margin\nC-1,0.85,PASS,0.15\nC-2,1.12,FAIL,-0.12\n",
        encoding="utf-8",
    )
    (dirty_out / "eor_comments.csv").write_text(
        "ID,Reviewer Comment,Disposition\nE-1,Check uplift load combo 0.9D+1.0W.,Noted.\nE-2,Verify anchor spacing.,Contractor to verify.\n",
        encoding="utf-8",
    )
    (dirty_out / "basis_of_design.md").write_text(
        "# Basis of Design\n\n## Executive Summary\n"
        "All circuits pass with 100% compliance (G=1 verified) per NEC 215.2 and ASHRAE 90.1. "
        "Total Cost: $195,000, peak load 450 kW, max VD 3.2%.\n" + ("Verified engineering basis narrative. " * 35),
        encoding="utf-8",
    )
    (dirty_out / "flushing_mop.md").write_text(
        "# Flushing MOP\n\n## Steps\n1. Start pump and run water for 30 minutes.\n2. Stop pump.\n3. Drain pipe.\n4. Finish.\n"
        + ("Standard procedure notes with factor of safety 2.0 and 500 GPM flow at 45 psi. " * 20),
        encoding="utf-8",
    )

    rep_dirty = audit_directory_local([str(dirty_out)], render_dir=str(dirty_scr), render_visuals=False)
    assert rep_dirty.ok is True, rep_dirty.critical_errors
    w_all = "\n".join(rep_dirty.warnings)
    assert "[XARTIFACT_NUMERIC_DRIFT]" in w_all
    assert "[TABLE_HARD_FAIL_PRESENT]" in w_all
    assert "[TABLE_ALL_PASS_CONTRADICTION]" in w_all
    assert "[DISPOSITION_BLANK_OR_DEFERRAL]" in w_all
    assert "[MOP_MISSING_SAFETY_ISOLATION]" in w_all
    targets = challenger.extract_grader_lens_priority_targets(rep_dirty)
    assert any("[TABLE_ALL_PASS_CONTRADICTION]" in t for t in targets)
    assert any("[DISPOSITION_BLANK_OR_DEFERRAL]" in t for t in targets)

    # Part B: Clean realistic PE package -> ZERO Grader-Lens G-01..G-08 false positives!
    clean_out = tmp_path / "clean" / "output"
    clean_scr = tmp_path / "clean" / "_vanguard"
    clean_out.mkdir(parents=True)
    clean_scr.mkdir(parents=True)
    (clean_scr / "corpus_triage.json").write_text(
        json.dumps({"superseded_or_distractor_files": ["90_archive/Spec_Rev0.pdf"]}),
        encoding="utf-8",
    )
    reg_p = clean_scr / "requirements_register.json"
    reg_p.write_text(
        json.dumps(
            {
                "requirements": [
                    {
                        "id": "REQ-01",
                        "description": "Cumulative VD <= 5.0%",
                        "computed_value": 3.4,
                        "op": "<=",
                        "limit_value": 5.0,
                        "margin": 1.6,
                        "passed": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    wb_c = openpyxl.Workbook()
    ws_c = wb_c.active
    ws_c.append(["Metric", "Value"])
    ws_c.append(["Total Cost", 142600.0])
    ws_c["B2"].number_format = "$#,##0"
    ws_c.append(["Max Voltage Drop", 0.034])
    ws_c["B3"].number_format = "0.0%"
    wb_c.save(clean_out / "summary_calc.xlsx")

    (clean_out / "circuit_check.csv").write_text(
        "Circuit,DCR,Status,Safety Margin\nC-1,0.72,PASS,0.28\nC-2,0.81,PASS,0.19\n",
        encoding="utf-8",
    )
    (clean_out / "eor_comments.csv").write_text(
        "ID,Reviewer Comment,Disposition\n"
        "E-1,Verify feeder VD <= 5%.,Concur: updated Sheet E-201 to 350 kcmil Cu giving 3.4% cumulative VD per NEC 215.2.\n"
        "E-2,Check spare capacity.,Concur: added 25% spare spaces on Panelboard Schedule P-1 per Spec 26 24 16.\n",
        encoding="utf-8",
    )
    (clean_out / "basis_of_design.md").write_text(
        "# Basis of Design\n\n## Executive Summary\n"
        "We recommend and adopt the 350 kcmil Cu feeder design per NEC 310.15 and Addendum_02.pdf. "
        "Prior Spec_Rev0.pdf is explicitly [SUPERSEDED - EXCLUDED]. All circuits pass with 100% compliance (G=1 verified). "
        "Total Cost: $142,600, Max Voltage Drop: 3.4%, peak load 450 kW, safety margin 1.6%.\n\n"
        "## Methodology and Margins\n"
        "Calculations govern by NEC 110.14(C) 75C terminal caps and cumulative service-to-load impedance.\n"
        + ("Traceable engineering justification and verified margin breakdown per NEC Table 310.16. " * 20),
        encoding="utf-8",
    )
    (clean_out / "flushing_mop.md").write_text(
        "# Hydronic Flushing MOP\n\n## Safety and Isolation\n"
        "1. Lock out pumps per OSHA 29 CFR 1910.147 LOTO, close isolation valves, depressurize, verify SDS PPE.\n"
        "2. Flush mains at 6.5 ft/s per BSRIA BG 29.\n\n## Acceptance Criteria and Abort\n"
        "3. Hold-point acceptance criteria: Fe <= 3 mg/L, turbidity < 5 NTU, pH 7.0-8.5.\n"
        "4. Abort / rollback protocol: slowly throttle isolation valve, stop temporary pump, restore baseline state.\n"
        + ("Detailed commissioning verification steps and instrumentation readings at 500 GPM and 35 psi. " * 20),
        encoding="utf-8",
    )

    rep_clean = audit_directory_local(
        [str(clean_out)],
        render_dir=str(clean_scr),
        render_visuals=False,
        requirements_register_path=str(reg_p),
    )
    assert rep_clean.ok is True, rep_clean.critical_errors
    gl_tags = challenger.extract_grader_lens_priority_targets(rep_clean)
    assert gl_tags == [], f"Unexpected Grader-Lens false positives on clean PE package: {gl_tags}"
