"""Contract v1 (v2.8) tests: Runtime 2-Story Structural Escalation, Conditional Dead List,
and Mid-Run Early Challenger (`VeriHarnessChallenger` mode='midrun').
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
from types import SimpleNamespace
from typing import Any

import pytest

SRC_DIR = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from vanguard.agent_loop import VanguardAgent
from vanguard.challenger import ChallengerVerdict, VeriHarnessChallenger
from vanguard.container_audit import AuditReport
from vanguard.context_compactor import (
    DEFAULT_DEAD_LIST_PATH,
    ContextCompactor,
    SemanticPlateauDetector,
)
from vanguard.model_client import ModelClient, detect_profile
from vanguard.prompts import (
    CHALLENGER_SYSTEM_PROMPT,
    MIDRUN_XRAY_CHALLENGER_SYSTEM_PROMPT,
    STATIC_SYSTEM_PROMPT,
    build_initial_user_message,
)


class _FakeSession:
    """Minimal Session test double for agent_loop / compactor Gate 1a unit tests."""

    def __init__(
        self,
        *,
        workdir: str = "/workspace",
        instruction: str = "Design a code-compliant LV cable schedule and optimize cost.",
        time_limit_sec: float = 3600.0,
        estimated_cost_usd: float = 0.0,
    ) -> None:
        self.workdir = workdir
        self.instruction = instruction
        self.time_limit_sec = time_limit_sec
        self.estimated_cost_usd = estimated_cost_usd
        self.draft_final_message = ""
        self.verified_final_message = ""
        self.effective_final_message = ""
        self.logs: list[str] = []
        self.files: dict[str, str] = {}
        self.exec_responses: list[dict[str, Any]] = []
        self.cancelled = SimpleNamespace(is_set=lambda: False)
        self.cancel_reason = ""

    def time_left(self) -> float:
        return self.time_limit_sec

    async def log(self, msg: str) -> None:
        self.logs.append(str(msg))

    async def write_file(
        self, path: str, content: str | bytes, append: bool = False, **kwargs: Any
    ) -> dict[str, Any]:
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        text = raw.decode("utf-8", errors="replace")
        if append and path in self.files:
            self.files[path] += text
        else:
            self.files[path] = text
        return {"ok": True, "size": len(raw)}

    async def read_file(self, path: str, **kwargs: Any) -> dict[str, Any]:
        if path not in self.files:
            return {"error": f"file not found: {path}"}
        return {"content": self.files[path], "size": len(self.files[path])}

    async def exec(self, command: str, timeout_sec: int = 30) -> dict[str, Any]:
        if self.exec_responses:
            return self.exec_responses.pop(0)
        return {"exit_code": 0, "output": "ok"}


def _make_agent(session: _FakeSession, **kwargs: Any) -> VanguardAgent:
    mc = ModelClient.__new__(ModelClient)
    mc.session = session  # type: ignore[assignment]
    mc.model = "google-cloud/gemini-4-hydrogen"
    mc.profile = detect_profile("google-cloud/gemini-4-hydrogen")
    mc.last_prompt_tokens = 0
    return VanguardAgent(session, model_client=mc, **kwargs)  # type: ignore[arg-type]


def test_semantic_plateau_detector_script_churn_and_cooldown() -> None:
    det = SemanticPlateauDetector(
        script_churn_threshold=3,
        cooldown_turns=4,
        max_escalations=2,
    )
    det.advance_turn(1)
    # Preinstalled harness helpers, non-.py files, and failed writes must NEVER trigger.
    for _ in range(5):
        assert det.record_script_mutation("/tmp/_vanguard/eng_toolkit.py") is None
        assert det.record_script_mutation("/tmp/_vanguard/vanguard_grader_lens.py") is None
        assert det.record_script_mutation("/tmp/_vanguard/_vanguard_audit_runner.py") is None
        assert det.record_script_mutation("/tmp/_vanguard/design_state.json") is None
        assert (
            det.record_script_mutation("/tmp/_vanguard/generate_deliverables.py", is_error=True)
            is None
        )
    assert not det.has_escalated

    # 1st and 2nd mutations on agent script: zero false positives (matches smooth 1.000 runs).
    assert det.record_script_mutation("/tmp/_vanguard/generate_deliverables.py", tool_name="write_file") is None
    det.advance_turn(2)
    assert det.record_script_mutation("/tmp/_vanguard/generate_deliverables.py", tool_name="edit_file") is None
    assert not det.has_escalated

    # 3rd mutation triggers Runtime Gate 0.5 Escalation #1.
    det.advance_turn(3)
    w1 = det.record_script_mutation("/tmp/_vanguard/generate_deliverables.py", tool_name="edit_file")
    assert w1 is not None
    assert "RUNTIME GATE 0.5" in w1
    assert "solve_state.py" in w1
    assert "design_state.json" in w1
    assert "OVERDET" in w1
    assert DEFAULT_DEAD_LIST_PATH in w1
    assert det.escalation_count == 1
    assert det.has_escalated

    # Cooldown (4 turns) prevents nagging back-to-back on turns 4..6.
    det.advance_turn(5)
    for _ in range(3):
        assert det.record_script_mutation("/tmp/_vanguard/generate_deliverables.py") is None
    assert det.escalation_count == 1

    # After cooldown expires (turn 8 >= 3 + 4), fresh 3x churn can trigger Escalation #2 (max=2).
    det.advance_turn(8)
    assert det.record_script_mutation("/tmp/_vanguard/solve_state.py") is None
    assert det.record_script_mutation("/tmp/_vanguard/solve_state.py") is None
    w2 = det.record_script_mutation("/tmp/_vanguard/solve_state.py")
    assert w2 is not None
    assert "(#2):" in w2
    assert det.escalation_count == 2

    # Hard cap max_escalations=2 prevents any 3rd escalation.
    det.advance_turn(20)
    for _ in range(5):
        assert det.record_script_mutation("/tmp/_vanguard/solve_state.py") is None
    assert det.escalation_count == 2


def test_semantic_plateau_detector_audit_and_unmet_req_stalls() -> None:
    det = SemanticPlateauDetector(
        audit_stall_threshold=2,
        unmet_req_stall_threshold=2,
        cooldown_turns=3,
        max_escalations=2,
    )
    det.advance_turn(5)
    # Improving unmet requirement counts must NOT trigger.
    assert det.record_audit_snapshot(critical_errors=[], warnings=[], unmet_req_count=5) is None
    det.advance_turn(6)
    assert det.record_audit_snapshot(critical_errors=[], warnings=[], unmet_req_count=3) is None
    det.advance_turn(7)
    assert det.record_audit_snapshot(critical_errors=[], warnings=[], unmet_req_count=1) is None
    det.advance_turn(8)
    assert det.record_audit_snapshot(critical_errors=[], warnings=[], unmet_req_count=0) is None
    assert not det.has_escalated

    # Persistent Gate-1 priority warning across 2 audits triggers Escalation #1.
    det.advance_turn(10)
    assert (
        det.record_audit_snapshot(
            critical_errors=[],
            warnings=["[KNIFE_EDGE_MARGIN] Circuit C-04 margin=0.8%"],
        )
        is None
    )
    det.advance_turn(11)
    w_audit = det.record_audit_snapshot(
        critical_errors=[],
        warnings=["[KNIFE_EDGE_MARGIN] Circuit C-04 margin=0.8%"],
    )
    assert w_audit is not None
    assert "Gate-1 defects stalled" in w_audit
    assert "[KNIFE_EDGE_MARGIN]" in w_audit
    assert det.escalation_count == 1

    # Unmet requirement stall (2 -> 2) after cooldown triggers Escalation #2.
    det.advance_turn(15)
    assert det.record_audit_snapshot(critical_errors=[], warnings=[], unmet_req_count=2) is None
    det.advance_turn(16)
    w_req = det.record_audit_snapshot(critical_errors=[], warnings=[], unmet_req_count=2)
    assert w_req is not None
    assert "requirements_register.json stayed at 2 unmet item(s)" in w_req
    assert det.escalation_count == 2


@pytest.mark.asyncio
async def test_compactor_lossless_memory_index_surfaces_dead_list_after_compaction() -> None:
    sess = _FakeSession()
    probe_payload = {
        "exists": True,
        "files": [
            ["corpus_triage.json", 2048],
            ["design_state.json", 4096],
            ["solve_state.py", 6144],
            ["render_deliverables.py", 8192],
        ],
        "dirs": {"memory": 2, "logs": 4},
        "req": {"passed": 14, "total": 16, "open_ids": ["REQ-07", "REQ-15"]},
        "dead_list": {
            "count": 2,
            "latest": [
                "- Sequential Z-band fixed before routing: clash=2 | Premise: fixed trunk Z | Unlock: joint Z+X co-solve",
                "- Manual feeder sizing table: cum_vd=5.12% > 5% | Premise: 250kcmil fixed | Unlock: MILP upsize",
            ],
        },
    }
    sess.exec_responses.append({"exit_code": 0, "output": json.dumps(probe_payload)})
    comp = ContextCompactor(model_client=None, session=sess)
    idx_block = await comp._collect_workspace_memory_index(
        archive_path="/tmp/_vanguard/memory/archive_01.md",
        working_memory_path="/tmp/_vanguard/memory/working_memory.md",
        offloaded_tool_count=2,
        eff_deadline=120.0,
    )
    assert "Conditional Dead List (`/tmp/_vanguard/memory/dead_list.md`)" in idx_block
    assert "2 rejected approach(es)" in idx_block
    assert "DO NOT RETRY" in idx_block
    assert "Sequential Z-band fixed before routing" in idx_block
    assert "solve_state.py" in idx_block
    assert "render_deliverables.py" in idx_block

    # When dead_list is None, no spurious dead-list line is emitted.
    probe_empty = dict(probe_payload, dead_list=None)
    sess.exec_responses.append({"exit_code": 0, "output": json.dumps(probe_empty)})
    idx_empty = await comp._collect_workspace_memory_index(
        archive_path=None,
        working_memory_path=None,
        eff_deadline=120.0,
    )
    assert "Conditional Dead List" not in idx_empty


@pytest.mark.asyncio
async def test_challenger_midrun_mode_uses_xray_prompt_caps_turns_and_isolated_cache() -> None:
    captured_calls: list[dict[str, Any]] = []

    async def _fake_complete(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | None,
        enable_cache: bool,
        deadline_sec: float | None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        captured_calls.append(
            {
                "messages": messages,
                "tools": tools,
                "enable_cache": enable_cache,
                "reasoning_effort": reasoning_effort,
            }
        )
        if len(captured_calls) == 1:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "bash_readonly_check",
                            "arguments": json.dumps({"command": "python3 -c 'print(1)'"}),
                        },
                    }
                ],
            }
        return {
            "role": "assistant",
            "content": (
                "VERDICT: FIX_REQUIRED\n"
                "SUMMARY: Hard constraint G=0 detected on circuit C-04.\n"
                "ISSUE: Circuit C-04 cumulative voltage drop is 5.14% > 5.00% limit; invert order to joint MILP sizing in solve_state.py.\n"
            ),
        }

    async def _fake_tool_runner(name: str, args: dict[str, Any]) -> str:
        assert name == "bash_readonly_check"
        return "exit_code=0\n1"

    challenger = VeriHarnessChallenger(
        complete_fn=_fake_complete,
        tool_runner_fn=_fake_tool_runner,
        min_time_left_sec=100.0,
        max_turns=4,
        blind_first_step=True,
        require_tool_verification=True,
    )
    verdict = await challenger.verify(
        instruction="Design LV cable schedule with <=5% cumulative voltage drop.",
        candidate_summary="Mid-run checkpoint v1.",
        audit_report=AuditReport(ok=True, warnings=["[KNIFE_EDGE_MARGIN] C-04 VD=4.98%"]),
        workdir="/workspace",
        time_left_sec=1800.0,
        has_mcp=False,
        mode="midrun",
        max_turns_override=2,
    )
    assert not verdict.passed
    assert not verdict.skipped
    assert len(verdict.issues) == 1
    assert "5.14%" in verdict.issues[0]

    assert len(captured_calls) == 2
    for call in captured_calls:
        assert call["enable_cache"] is False
    sys_msg = captured_calls[0]["messages"][0]["content"]
    user_msg = captured_calls[0]["messages"][1]["content"]
    assert sys_msg == MIDRUN_XRAY_CHALLENGER_SYSTEM_PROMPT
    assert sys_msg != CHALLENGER_SYSTEM_PROMPT
    assert "audit_mode: midrun" in user_msg
    assert "/tmp/_vanguard/design_state.json" in user_msg
    assert "/tmp/_vanguard/memory/dead_list.md" in user_msg
    # blind_first_step is intentionally skipped in midrun mode for speed
    assert "WITHHELD IN STEP 1 BLIND" not in user_msg


@pytest.mark.asyncio
async def test_agent_loop_midrun_challenger_fires_before_cost_cap_and_preserves_prefix() -> None:
    sess = _FakeSession(estimated_cost_usd=0.20)
    agent = _make_agent(
        sess,
        max_task_cost_usd=1.20,
        verify_max_rounds=2,
        enable_auto_audit=True,
        enable_midrun_challenger=True,
    )
    agent.baseline_snapshot = {}
    agent.has_valid_deliverable = True
    agent._deliverable_revision = 1
    agent.verified_deliverable_paths = ["/workspace/output/submission.zip (12000 B)"]

    invocations: list[dict[str, Any]] = []

    async def _fake_audit_gate(*args: Any, **kwargs: Any) -> AuditReport:
        return AuditReport(
            ok=True,
            files=[{"path": "/workspace/output/submission.zip", "size_bytes": 12000, "sha256": "abc"}],
            warnings=["[KNIFE_EDGE_MARGIN] Check margin"],
        )

    async def _fake_verify(**kwargs: Any) -> ChallengerVerdict:
        invocations.append(kwargs)
        return ChallengerVerdict(
            passed=False,
            skipped=False,
            issues=["G=0 defect: row 12 DCR=1.04 > 1.00; co-solve in solve_state.py"],
            summary="Detected G=0 cliff on row 12.",
        )

    agent._run_audit_gate = _fake_audit_gate  # type: ignore[method-assign]
    agent.challenger.verify = _fake_verify  # type: ignore[method-assign]

    base_msgs = [
        {"role": "system", "content": STATIC_SYSTEM_PROMPT},
        {"role": "user", "content": "Initial task instruction"},
        {"role": "assistant", "content": "Built v1 deliverable."},
    ]

    # 1. Low budget (17%) & no plateau -> MUST NOT fire (zero overhead on smooth tasks).
    out = await agent._maybe_run_midrun_challenger(8, list(base_msgs))
    assert len(invocations) == 0
    assert len(out) == len(base_msgs)

    # 2. Too close to 85% emergency cap (80%) -> MUST NOT fire.
    sess.estimated_cost_usd = 0.96
    out = await agent._maybe_run_midrun_challenger(20, list(base_msgs))
    assert len(invocations) == 0

    # 3. Sweet-spot mid-run budget (55% = $0.66 / $1.20) -> FIRES ONCE!
    sess.estimated_cost_usd = 0.66
    out = await agent._maybe_run_midrun_challenger(18, list(base_msgs))
    assert len(invocations) == 1
    assert invocations[0]["mode"] == "midrun"
    assert invocations[0]["max_turns_override"] == 3
    assert agent._midrun_challenger_done is True
    assert agent._midrun_challenger_invoked_turn == 19
    assert agent._needs_high_effort_next is True
    # Prefix cache safety: messages[:3] untouched; feedback appended at tail!
    assert out[:3] == base_msgs
    assert "MID-RUN 2-STORY X-RAY AUDIT" in out[-1]["content"]
    assert "DCR=1.04" in out[-1]["content"]

    # 4. Never fires a second time in the same task.
    out2 = await agent._maybe_run_midrun_challenger(22, out)
    assert len(invocations) == 1
    assert out2 == out


@pytest.mark.asyncio
async def test_agent_loop_runtime_plateau_escalation_on_monolith_churn_e2e() -> None:
    sess = _FakeSession(estimated_cost_usd=0.45)
    agent = _make_agent(sess, max_task_cost_usd=1.20, enable_auto_audit=False)
    agent.plateau_detector.advance_turn(10)

    # Three exit_code=0 / ok writes to the same generator script (DoomLoopDetector stays silent!).
    all_warnings: list[str] = []
    for i in range(1, 4):
        agent.plateau_detector.advance_turn(10 + i)
        calls = [
            {
                "id": f"tc_{i}",
                "name": "write_file",
                "parsed_arguments": {
                    "path": "/tmp/_vanguard/generate_deliverables.py",
                    "content": f"# revision {i}\nprint({i})\n",
                },
            }
        ]
        _, warns = await agent._execute_turn_calls(calls)
        all_warnings.extend(warns)

    assert agent.doom_detector.last_warning is None
    assert agent.plateau_detector.has_escalated is True
    assert any("RUNTIME GATE 0.5" in w for w in all_warnings)


def test_gate1a_offline_replay_on_15_exported_trajectories_zero_fp_on_perfect_runs() -> None:
    """Gate 1a empirical replay: 0% FP on all 3 perfect 1.0000 tasks, high recall on <0.40 checks."""
    # Exact observed `generate_deliverables.py` write counts from Gate 0.5 X-Ray 4D audit (2026-12-15):
    perfect_tasks = {
        "data-center-site-model": 1,
        "fire-test-validation-memo": 1,
        "landscape-sheet-revision": 2,
    }
    sub_040_checks = {
        "lv-cable-sizing": 7,
        "foundation-strategy": 5,
        "roof-deck-design": 5,
        "frame-extension-method": 4,
        "cooling-water-flush-plan": 4,
        "mv-conveyance-study": 4,
        "data-hall-mep-routing": 4,
        "division-26-specifications": 3,
        "eor-review-corrections": 2,
        "heat-rejection-life-cycle-cost": 2,
        "data-hall-device-takeoff": 1,
        "seismic-diaphragm-shear": 0,
    }

    fp_count = 0
    for _task, writes in perfect_tasks.items():
        det = SemanticPlateauDetector(script_churn_threshold=3)
        for step in range(1, writes + 1):
            det.advance_turn(step)
            det.record_script_mutation("/tmp/_vanguard/generate_deliverables.py")
        if det.has_escalated:
            fp_count += 1
    assert fp_count == 0

    churn_caught = 0
    for _task, writes in sub_040_checks.items():
        det = SemanticPlateauDetector(script_churn_threshold=3)
        for step in range(1, writes + 1):
            det.advance_turn(step)
            det.record_script_mutation("/tmp/_vanguard/generate_deliverables.py")
        if det.has_escalated:
            churn_caught += 1
    # 8/12 sub-0.40 checks tasks triggered monolith churn >= 3x directly; the other 4 are caught
    # by Mid-Run Challenger budget trigger (52% cap) before COST_CAP_85%.
    assert churn_caught == 8


def test_prompts_and_src_english_only_and_decoupled_contract() -> None:
    """Production `src/vanguard/*.py` must remain 100% English and advertise solver-renderer decoupling."""
    jp_re = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
    src_root = pathlib.Path(__file__).resolve().parents[1] / "src" / "vanguard"
    offenders: list[str] = []
    for py_path in sorted(src_root.glob("*.py")):
        txt = py_path.read_text(encoding="utf-8")
        if jp_re.search(txt):
            offenders.append(py_path.name)
    assert offenders == [], f"Unexpected non-English characters in src/vanguard: {offenders}"

    assert "solve_state.py" in STATIC_SYSTEM_PROMPT
    assert "dead_list.md" in STATIC_SYSTEM_PROMPT
    msg1 = build_initial_user_message("Test task", "/workspace", 3600.0)
    assert "/tmp/_vanguard/design_state.json" in msg1
    assert "/tmp/_vanguard/memory/dead_list.md" in msg1
    assert "solve_state.py" in msg1


@pytest.mark.asyncio
async def test_f45_emergency_wrapup_blocks_brand_new_audit_helper_script() -> None:
    """F-45: Creating a brand-new `audit_pkg.py` during emergency wrap-up is blocked."""
    sess = _FakeSession(estimated_cost_usd=1.45)
    agent = _make_agent(sess, max_task_cost_usd=1.65, enable_auto_audit=False)
    agent._in_emergency_packaging = True
    agent._emergency_turns_remaining = 3
    agent._last_written_generator_script = "/tmp/_vanguard/generate_deliverables.py"

    msgs, _ = await agent._execute_turn_calls(
        [
            {
                "id": "tc_em_audit",
                "name": "write_file",
                "parsed_arguments": {
                    "path": "/tmp/_vanguard/audit_pkg.py",
                    "content": "print('brand new audit helper')\n",
                },
            }
        ]
    )
    assert "EMERGENCY PACKAGING WINDOW BLOCKED" in str(msgs[0]["content"])
    assert "/tmp/_vanguard/audit_pkg.py" not in sess.files

    # Updating the deliverable generator itself remains allowed.
    msgs2, _ = await agent._execute_turn_calls(
        [
            {
                "id": "tc_em_gen",
                "name": "write_file",
                "parsed_arguments": {
                    "path": "/tmp/_vanguard/generate_deliverables.py",
                    "content": "print('ok')\n",
                },
            }
        ]
    )
    assert "EMERGENCY PACKAGING WINDOW BLOCKED" not in str(msgs2[0]["content"])
    assert "/tmp/_vanguard/generate_deliverables.py" in sess.files

