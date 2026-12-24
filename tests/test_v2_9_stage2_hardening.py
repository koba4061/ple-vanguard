"""PLE-Vanguard v2.9.0 Stage-2 hardening & 12-model alignment tests (F-46..F-49).

Verifies:
- F-46: Stage 2 100M total-token guard (cached + uncached input + output) cleanly
  triggers wrap-up at `MAX_TASK_TOTAL_TOKENS` (88M default) and hard-stops emergency
  packaging well below 100M.
- F-47: 2-stage zero-cost `solve_state.py` -> `render_deliverables.py` rescue chain
  and turn-axis Mid-Run 2-Story X-Ray Challenger trigger on wide Stage-2 budgets.
- F-48: Emergency compaction uses `_run_compaction_with_telemetry` (Prefix-Replay)
  and upstream API retry exhaustion still executes zero-cost rescue + post-wrapup
  finalization (`tools=None`) without emitting extra LLM calls.
- F-49: Upstream 40357c9 12-model support (`google-cloud/gemini-helium` pricing &
  profile, `gemini-4-hydrogen` `xhigh`, safe HTTP 400 `xhigh -> high -> None`
  two-step downgrade, and `#761530` fallback pricing parity).
"""

from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace
from typing import Any

import openai
import pytest

SRC_DIR = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from vanguard import protocol_bridge
from vanguard.agent_loop import DEFAULT_MAX_TASK_TOTAL_TOKENS, VanguardAgent
from vanguard.challenger import ChallengerVerdict
from vanguard.model_client import (
    ModelClient,
    StreamReply,
    detect_profile,
    estimate_call_cost_usd,
)


class _V29FakeSession:
    """Minimal Session double with token usage counters for v2.9 tests."""

    def __init__(
        self,
        *,
        workdir: str = "/workspace",
        instruction: str = "Complete the structural design and write output/submission.zip.",
        time_limit_sec: float = 3600.0,
        estimated_cost_usd: float = 0.0,
        total_input_tokens: int = 0,
        total_output_tokens: int = 0,
        total_cache_read_tokens: int = 0,
    ) -> None:
        self.workdir = workdir
        self.instruction = instruction
        self.time_limit_sec = time_limit_sec
        self.estimated_cost_usd = estimated_cost_usd
        self.total_input_tokens = total_input_tokens
        self.total_output_tokens = total_output_tokens
        self.total_cache_read_tokens = total_cache_read_tokens
        self.mcp_servers: list[dict[str, Any]] = []
        self.draft_final_message = ""
        self.verified_final_message = ""
        self.logs: list[str] = []
        self.exec_cmds: list[str] = []
        self.files: dict[str, str] = {}
        self.cancelled = SimpleNamespace(is_set=lambda: False)
        self.cancel_reason = ""

    @property
    def effective_final_message(self) -> str:
        return self.verified_final_message or self.draft_final_message

    def time_left(self) -> float:
        return self.time_limit_sec

    def _max_exec_timeout(self) -> int:
        return 600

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

    async def exec(self, command: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        self.exec_cmds.append(command)
        return {"exit_code": 0, "stdout": "ok", "stderr": "", "output": "ok"}


def _make_v29_agent(session: _V29FakeSession, **kwargs: Any) -> VanguardAgent:
    mc = ModelClient(
        model_name="google-cloud/gemini-4-neon",
        model_api="google-cloud/gemini-4-neon",
        base_url="http://127.0.0.1:9/v1",
        api_key="test-key",
        session=session,
    )
    return VanguardAgent(session, model_client=mc, **kwargs)  # type: ignore[arg-type]


def test_f49_helium_profile_pricing_and_xhigh_two_step_400_downgrade() -> None:
    # 1. Gemini Helium profile: xhigh + 65k output + minimal support
    hel = detect_profile("gemini-helium", "google-cloud/gemini-helium")
    assert hel.family == "gemini"
    assert hel.allow_xhigh is True
    assert hel.default_effort == "xhigh"
    assert hel.default_max_output_tokens == 65536
    assert hel.normalize_effort("max") == "xhigh"
    assert hel.normalize_effort("minimal") == "minimal"

    # 2. Helium & #761530 parity across both model_client and protocol_bridge
    cost_mc = estimate_call_cost_usd("google-cloud/gemini-helium", 1_000_000, 100_000, 800_000)
    cost_pb = protocol_bridge.estimate_call_cost_usd(
        "google-cloud/gemini-helium", 1_000_000, 100_000, 800_000
    )
    # 0.2M uncached * $1.50 + 0.8M cached * $0.075 + 0.1M out * $7.50 = 0.30 + 0.06 + 0.75 = $1.11
    assert cost_mc == pytest.approx(1.11, rel=1e-6)
    assert cost_pb == pytest.approx(1.11, rel=1e-6)

    # 3. Two-step HTTP 400 fallback: xhigh -> high -> None
    mc = ModelClient(
        model_name="gemini-4-hydrogen",
        model_api="google-cloud/gemini-4-hydrogen",
        base_url="http://127.0.0.1:9/v1",
        api_key="k",
    )
    assert mc.effort == "xhigh"
    kw0 = mc.build_chat_kwargs([{"role": "user", "content": "hi"}])
    assert kw0["reasoning_effort"] == "xhigh"

    # First 400 mentioning reasoning_effort / thinkingLevel downgrades xhigh -> high
    assert mc._adapt_on_400("Invalid reasoning_effort 'xhigh' for endpoint") is True
    assert mc.effort == "high"
    assert mc._effort_unsupported is False
    kw1 = mc.build_chat_kwargs(
        [{"role": "user", "content": "hi"}], reasoning_effort="xhigh"
    )
    assert kw1["reasoning_effort"] == "high"

    # Second 400 drops reasoning_effort completely
    assert mc._adapt_on_400("Unsupported parameter reasoning_effort") is True
    assert mc.effort is None
    assert mc._effort_unsupported is True
    kw2 = mc.build_chat_kwargs([{"role": "user", "content": "hi"}])
    assert "reasoning_effort" not in kw2


@pytest.mark.asyncio
async def test_f46_stage2_100m_token_guard_triggers_clean_wrapup() -> None:
    assert DEFAULT_MAX_TASK_TOTAL_TOKENS == 88_000_000
    sess = _V29FakeSession(
        total_input_tokens=87_500_000,
        total_cache_read_tokens=78_000_000,
        total_output_tokens=600_000,
    )
    agent = _make_v29_agent(
        sess,
        max_task_cost_usd=20.0,
        max_task_total_tokens=88_000_000,
        enable_baseline_snapshot=False,
        enable_auto_audit=False,
        wrap_up_tool_turns=0,
    )
    assert agent._total_tokens_used() == 88_100_000
    assert agent._token_cap_triggered(frac=1.0) is True

    wrap_called = False

    async def _fake_wrap(messages: list[dict[str, Any]], *, tools: Any = None) -> str:
        nonlocal wrap_called
        wrap_called = True
        return "Wrapped cleanly before 100M Stage-2 token limit."

    agent._wrap_up_before_deadline = _fake_wrap  # type: ignore[method-assign]
    out = await agent.run()
    assert wrap_called is True
    assert "100M" in out
    assert any("total token cap reached" in lg for lg in sess.logs)


@pytest.mark.asyncio
async def test_f47_two_stage_solver_to_renderer_zero_cost_rescue_and_turn_midrun() -> None:
    sess = _V29FakeSession(estimated_cost_usd=5.0)
    agent = _make_v29_agent(
        sess,
        max_task_cost_usd=20.0,
        enable_baseline_snapshot=False,
        enable_auto_audit=True,
    )

    # Simulate writing render_deliverables.py (already executed once) then updating solve_state.py without running it
    agent._last_written_generator_script = "/tmp/_vanguard/render_deliverables.py"
    agent._last_written_generator_executed = True
    agent._last_written_solver_script = "/tmp/_vanguard/solve_state.py"
    agent._last_written_solver_executed = False

    rescued = await agent._run_zero_cost_generator_rescue()
    assert rescued is True
    assert len(sess.exec_cmds) == 2
    assert "solve_state.py" in sess.exec_cmds[0]
    assert "render_deliverables.py" in sess.exec_cmds[1]

    # Verify turn-axis Mid-Run 2-Story Challenger fires at Turn 24 even when cost_frac=25% on $20 Stage-2 budget
    agent.baseline_snapshot = set()
    agent.has_valid_deliverable = True
    agent.verified_deliverable_paths = ["/workspace/output/submission.zip"]

    challenger_calls: list[dict[str, Any]] = []

    async def _fake_audit_gate(**kwargs: Any) -> Any:
        return SimpleNamespace(ok=True, critical_errors=[], warnings=[], files=[])

    async def _fake_verify(**kwargs: Any) -> ChallengerVerdict:
        challenger_calls.append(kwargs)
        return ChallengerVerdict(
            passed=False,
            skipped=False,
            issues=["Check governing load combo in solve_state.py."],
            summary="Mid-run X-ray found 1 structural defect.",
        )

    agent._run_audit_gate = _fake_audit_gate  # type: ignore[method-assign]
    agent.challenger.verify = _fake_verify  # type: ignore[method-assign]

    msgs = [{"role": "user", "content": "start"}]
    msgs_after = await agent._maybe_run_midrun_challenger(turn_idx=23, messages=msgs)
    assert len(challenger_calls) == 1
    assert challenger_calls[0]["mode"] == "midrun"
    assert any("MID-RUN 2-STORY X-RAY AUDIT" in str(m.get("content", "")) for m in msgs_after)


@pytest.mark.asyncio
async def test_f48_upstream_api_exhaustion_runs_zero_cost_rescue_and_finalization() -> None:
    sess = _V29FakeSession()
    agent = _make_v29_agent(
        sess,
        max_task_cost_usd=20.0,
        enable_baseline_snapshot=False,
        enable_auto_audit=True,
    )
    agent._last_written_generator_script = "/tmp/_vanguard/render_deliverables.py"
    agent._last_written_generator_executed = False

    async def _fail_rate_limit(*args: Any, **kwargs: Any) -> Any:
        raise openai.APITimeoutError(request=None)  # type: ignore[arg-type]

    finalized_tools_arg: list[Any] = []

    async def _fake_finalize(
        work_msgs: list[dict[str, Any]],
        candidate_text: str,
        *,
        tools: Any = None,
    ) -> str:
        finalized_tools_arg.append(tools)
        return f"FINALIZED_ZERO_LLM: {candidate_text}"

    agent._complete_with_overflow_recovery = _fail_rate_limit  # type: ignore[method-assign]
    agent._finalize_post_wrapup = _fake_finalize  # type: ignore[method-assign]

    res = await agent.run()
    assert res.startswith("FINALIZED_ZERO_LLM:")
    assert finalized_tools_arg == [None]
    assert any("render_deliverables.py" in c for c in sess.exec_cmds)
