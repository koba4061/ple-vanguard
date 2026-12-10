"""Regression tests for PLE-Vanguard v2.6 (Dual-Loop Round 2 fixes F-39 through F-41)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from vanguard import agent_loop
from vanguard.model_client import _StreamAccumulator


def _dummy_mc() -> Any:
    return SimpleNamespace(
        session=None,
        profile=SimpleNamespace(
            family="gemini",
            default_effort="high",
            supports_vision=True,
        ),
    )


@pytest.mark.asyncio
async def test_f39_write_file_large_scratch_py_rewrite_triggers_edit_file_tip(tmp_path: Path) -> None:
    """F-39: Rewriting an existing >=12KB /tmp/_vanguard/*.py via write_file emits TOKEN EFFICIENCY TIP."""
    class _Sess:
        instruction = "Test"
        workdir = str(tmp_path)
        time_limit_sec = 3600.0
        mcp_servers: dict[str, Any] = {}
        estimated_cost_usd = 0.0
        draft_final_message = ""
        verified_final_message = ""
        effective_final_message = ""

        def time_left(self) -> float:
            return 3000.0

        def _max_exec_timeout(self) -> int:
            return 120

        async def log(self, _m: str) -> None:
            pass

        async def write_file(self, path: str, content: bytes | str, append: bool = False) -> dict[str, Any]:
            p = tmp_path / Path(path).name
            p.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                p.write_bytes(content)
            else:
                p.write_text(content, encoding="utf-8")
            return {"ok": True, "size": len(content)}

    ag = agent_loop.VanguardAgent(_Sess(), model_client=_dummy_mc())
    ag.scratch_root = "/tmp/_vanguard"
    big_code = "# comment\n" + ("x = 1\n" * 2500)
    script_path = "/tmp/_vanguard/generate_deliverables.py"

    # First write: no tip (initial creation)
    m1, _ = await ag._execute_single_call(
        {
            "id": "w1",
            "name": "write_file",
            "parsed_arguments": {"path": script_path, "content": big_code},
        }
    )
    assert "TOKEN EFFICIENCY TIP" not in str(m1["content"])

    # Second full rewrite of >=12KB script: MUST emit surgical edit_file tip
    m2, _ = await ag._execute_single_call(
        {
            "id": "w2",
            "name": "write_file",
            "parsed_arguments": {"path": script_path, "content": big_code + "y = 2\n"},
        }
    )
    assert "TOKEN EFFICIENCY TIP" in str(m2["content"])
    assert "edit_file" in str(m2["content"])


@pytest.mark.asyncio
async def test_f40_emergency_bash_blocks_late_extracted_reads_but_allows_generator(tmp_path: Path) -> None:
    """F-40: In the final 2 emergency turns, block pure inline bash inspection of /extracted/, allow generator exec."""
    class _Sess:
        instruction = "Test"
        workdir = str(tmp_path)
        time_limit_sec = 3600.0
        mcp_servers: dict[str, Any] = {}
        estimated_cost_usd = 0.0
        draft_final_message = ""
        verified_final_message = ""
        effective_final_message = ""

        def time_left(self) -> float:
            return 3000.0

        def _max_exec_timeout(self) -> int:
            return 120

        async def log(self, _m: str) -> None:
            pass

        async def exec(self, command: str, timeout_sec: int = 60) -> dict[str, Any]:
            return {"exit_code": 0, "output": "OK"}

    ag = agent_loop.VanguardAgent(_Sess(), model_client=_dummy_mc())
    ag.scratch_root = str(tmp_path / "_vanguard")
    ag._in_emergency_packaging = True
    ag._emergency_turns_remaining = 2

    m_blk, _ = await ag._execute_single_call(
        {
            "id": "b1",
            "name": "bash",
            "parsed_arguments": {
                "command": "python3 -c \"print(open('/tmp/_vanguard/extracted/memo.txt').read()[:200])\""
            },
        }
    )
    assert "EMERGENCY PACKAGING WINDOW BLOCKED EXPLORATORY BASH READ" in str(m_blk["content"])

    m_ok, _ = await ag._execute_single_call(
        {
            "id": "b2",
            "name": "bash",
            "parsed_arguments": {
                "command": "python3 /tmp/_vanguard/generate_deliverables.py"
            },
        }
    )
    assert "BLOCKED" not in str(m_ok["content"])


def test_f41_stream_accumulator_counts_reasoning_tokens_when_completion_zero() -> None:
    """F-41: If a provider reports reasoning_tokens with completion_tokens=0, count them accurately."""
    acc = _StreamAccumulator("google-cloud/gemini-4-hydrogen")
    acc.add_usage(
        {
            "prompt_tokens": 50000,
            "completion_tokens": 0,
            "completion_tokens_details": {"reasoning_tokens": 4200},
            "prompt_tokens_details": {"cached_tokens": 40000},
        }
    )
    assert acc.output_tokens == 4200
    assert acc.cache_read_tokens == 40000

    # When completion_tokens is already populated, do NOT double count
    acc2 = _StreamAccumulator("google-cloud/gemini-4-hydrogen")
    acc2.add_usage(
        {
            "prompt_tokens": 50000,
            "completion_tokens": 5000,
            "completion_tokens_details": {"reasoning_tokens": 4200},
        }
    )
    assert acc2.output_tokens == 5000


def test_e24_mv_neher_mcgrath_and_shield_check() -> None:
    """E-24: Neher-McGrath MV ampacity, soil rho derating, and 3-phase R*cos+X*sin VD check."""
    from vanguard import vanguard_elec as ve

    res = ve.mv_neher_mcgrath_and_shield_check(
        tc_max_c=90.0,
        ta_c=25.0,
        delta_td_c=1.2,
        r_dc_ohm_per_ft=0.000025,
        yc_skin_prox=0.05,
        r_ca_eff_thermal_ohm_ft=5.2,
        shield_loss_factor_qs=1.08,
        soil_rho_actual=120.0,
        soil_rho_base=90.0,
        base_ampacity_a=420.0,
        load_current_a=310.0,
        v_ll_volts=13800.0,
        length_kft=2.5,
        r_ohm_per_kft=0.032,
        x_ohm_per_kft=0.045,
        power_factor=0.90,
        n_parallel=1,
        max_vd_pct=3.0,
    )
    assert res["neher_mcgrath_ampacity_a"] > 400.0
    assert res["neher_mcgrath_passed"] is True
    assert res["rho_adjusted_ampacity_a"] == pytest.approx(420.0 * (90.0 / 120.0) ** 0.5)
    assert res["mv_vd_passed"] is True
    assert res["mv_line_loss_kw"] > 0.0


def test_f42_report_draft_placeholder_zero_fp() -> None:
    """F-42: Detect unfinished '(v2 Draft)' / 'being refined in subsequent updates' wording with zero FP on final reports."""
    from vanguard import container_audit as ca

    draft_txt = (
        "# 13.8 kV Site Distribution Conveyance Study (v2 Draft)\n\n"
        "## 1. Basis\nGoverned by UFC 3-550-01 and NFPA 70. Rated 13.8 kV, 640 A, 2.5% VD.\n\n"
        "## 2. Preliminary Summary\nDetailed routing and cost optimization are being refined in subsequent updates.\n"
        + ("Engineering criteria and compliance discussion per NEC 310.60 with 13.8 kV feeders and 65 kAIC bracing. " * 18)
    )
    w1 = ca._audit_narrative_report_text("submission.zip::conveyance_study_report.md", "conveyance_study_report.md", draft_txt)
    assert any("[REPORT_DRAFT_PLACEHOLDER]" in w for w in w1), w1

    final_txt = (
        "# 13.8 kV Site Distribution Conveyance Study (Final)\n\n"
        "## 1. Basis\nGoverned by UFC 3-550-01 and NFPA 70. Rated 13.8 kV, 640 A, 2.5% VD.\n\n"
        "## 2. Final Verified Summary\nSelected concrete-encased ductbank for C01-C07 with total LCC $1,420,000.\n"
        + ("Engineering criteria and compliance discussion per NEC 310.60 with 13.8 kV feeders and 65 kAIC bracing. " * 18)
    )
    w2 = ca._audit_narrative_report_text("submission.zip::conveyance_study_report.md", "conveyance_study_report.md", final_txt)
    assert not any("[REPORT_DRAFT_PLACEHOLDER]" in w for w in w2), w2


