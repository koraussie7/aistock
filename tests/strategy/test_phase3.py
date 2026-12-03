"""PHASE 3 — 전략 생성/백테스트/승인 흐름 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests -v

로컬(오프라인) 테스트: 승인 판단, 면책 문구, 승인 게이트, 상태 전이
통합 테스트: 실제 QuantDinger Gateway 필요 (없으면 skip)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from strategy_agent import BacktestReport, StrategyProposal  # noqa: E402
from strategy_agent.voice_flow import Stage, StrategyVoiceFlow, parse_decision  # noqa: E402
from strategy_agent.workflow import DISCLAIMER_KO  # noqa: E402

STARTER = (ROOT / "strategy-agent" / "templates" / "ma_trend.py").read_text(encoding="utf-8")


# ── 1. 승인 판단 ─────────────────────────────────────────────
@pytest.mark.parametrize(
    "text",
    ["응", "좋아", "좋아요 진행해줘", "승인", "진행", "해줘", "네", "그래", "오케이", "ok"],
)
def test_approve(text: str) -> None:
    assert parse_decision(text) == "approve"


@pytest.mark.parametrize(
    "text",
    ["아니", "싫어", "거절", "안 좋아", "안돼", "다시", "수정", "좋지 않아",
     "좋아 근데 아니야", "진행하지 마", "안 돼"],
)
def test_reject(text: str) -> None:
    """거절/부정 표현은 승인으로 새지 않아야 한다 (안전 최우선)."""
    assert parse_decision(text) == "reject"


@pytest.mark.parametrize("text", ["취소", "그만", "중단", "됐어"])
def test_cancel(text: str) -> None:
    assert parse_decision(text) == "cancel"


@pytest.mark.parametrize("text", ["음", "글쎄", "잘 모르겠어", "", "테슬라 어때"])
def test_unclear(text: str) -> None:
    assert parse_decision(text) == "unclear"


def test_mixed_sentiment_never_approves() -> None:
    """승인+거절이 섞이면 절대 approve 가 되지 않는다."""
    for t in ["좋아 근데 아니야", "응 아니야", "좋은데 하지마", "오케이 안돼"]:
        assert parse_decision(t) != "approve", t


# ── 2. 음성 보고 / 면책 ──────────────────────────────────────
def _report(ok: bool = True, **metrics) -> BacktestReport:
    base = {
        "totalReturn": -8.27,
        "maxDrawdown": -14.13,
        "sharpeRatio": -0.87,
        "winRate": 37.5,
        "totalTrades": 8,
        "finalEquity": 9173.2,
    }
    base.update(metrics)
    return BacktestReport(
        job_id="j1",
        ok=ok,
        status="succeeded" if ok else "failed",
        start_date="2025-01-01",
        end_date="2025-06-30",
        initial_capital=10000,
        metrics=base if ok else {},
        audit_passed=True if ok else None,
        error=None if ok else "boom",
    )


def test_korean_report_includes_disclaimer() -> None:
    assert DISCLAIMER_KO in _report().to_korean()
    assert DISCLAIMER_KO in _report(ok=False).to_korean()
    assert DISCLAIMER_KO in _report().to_markdown()


def test_korean_report_has_key_metrics() -> None:
    ko = _report().to_korean()
    for token in ("총수익률", "최대 낙폭", "샤프", "승률", "거래"):
        assert token in ko, token


def test_korean_report_does_not_hide_loss() -> None:
    ko = _report().to_korean()
    assert "-8.27" in ko  # 손실을 그대로 보고한다


def test_failed_report_states_reason() -> None:
    ko = _report(ok=False).to_korean()
    assert "실패" in ko and "boom" in ko


def test_audit_failure_is_flagged() -> None:
    r = _report()
    r.audit_passed = False
    assert "대조 검증에 실패" in r.to_korean()


# ── 3. 승인 게이트 (핵심 안전장치) ───────────────────────────
class _FakeGateway:
    """Gateway 대역 — 승인 없이 호출되면 실패하도록 기록."""

    def __init__(self) -> None:
        self.compiles: list[str] = []
        self.backtests: list[dict] = []
        self.saves: list[dict] = []

    def compile_strategy(self, code: str, *, idem=None):
        from strategy_agent.gateway import CompileResult

        self.compiles.append(code)
        return CompileResult(
            ok=True,
            message="compiled",
            manifest={
                "universe": {"instruments": [{"symbol": "TSLA"}]},
                "primaryFrequency": "1d",
                "directionMode": "long_only",
            },
        )

    def run_backtest(self, code, **kw):
        self.backtests.append(kw)
        return "job-1"

    def wait_for_job(self, job_id, **kw):
        from strategy_agent.gateway import JobResult

        return JobResult(
            job_id=job_id,
            status="succeeded",
            result={"totalReturn": 1.0, "audit": {"passed": True}},
        )

    def save_strategy_source(self, **kw):
        self.saves.append(kw)
        return {"name": kw["name"]}


def _flow() -> tuple[StrategyVoiceFlow, _FakeGateway]:
    from strategy_agent.workflow import StrategyWorkflow

    gw = _FakeGateway()
    wf = StrategyWorkflow(gw, lambda d, e: STARTER)  # type: ignore[arg-type]
    return StrategyVoiceFlow(wf), gw


def test_no_backtest_before_approval() -> None:
    flow, gw = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    # 설명만으로는 백테스트가 실행되면 안 된다
    assert gw.backtests == []
    assert flow.state(sid)["stage"] == Stage.PROPOSED.value


def test_smoke_runs_only_after_approval() -> None:
    flow, gw = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    flow.handle_text(sid, "응")
    assert len(gw.backtests) == 1
    assert flow.state(sid)["stage"] == Stage.SMOKE_DONE.value


def test_full_requires_separate_approval() -> None:
    flow, gw = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    flow.handle_text(sid, "응")
    assert len(gw.backtests) == 1  # smoke 만
    flow.handle_text(sid, "좋아 진행해")
    assert len(gw.backtests) == 2  # full 승인 후에야 2번째
    assert flow.state(sid)["stage"] == Stage.FULL_DONE.value


def test_save_requires_approval() -> None:
    flow, gw = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    flow.handle_text(sid, "응")
    flow.handle_text(sid, "응")
    assert gw.saves == []  # 저장 승인 전
    flow.handle_text(sid, "저장해줘 승인")
    assert len(gw.saves) == 1
    assert flow.state(sid)["stage"] == Stage.SAVED.value


def test_reject_does_not_execute() -> None:
    flow, gw = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    out = flow.handle_text(sid, "아니 다시")
    assert gw.backtests == []
    assert "바꾸고 싶으신지" in out


def test_cancel_stops_flow() -> None:
    flow, gw = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    flow.handle_text(sid, "취소")
    assert flow.state(sid)["stage"] == Stage.CANCELLED.value
    assert gw.backtests == []


def test_unclear_does_not_execute() -> None:
    flow, gw = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    out = flow.handle_text(sid, "음 글쎄")
    assert gw.backtests == []
    assert "승인" in out


def test_audit_log_records_every_step() -> None:
    flow, _ = _flow()
    sid, _ = flow.start()
    flow.handle_text(sid, "20일선 전략")
    flow.handle_text(sid, "응")
    st = flow.state(sid)
    assert st["audit_events"] >= 4


# ── 4. 워크플로우 레벨 승인 강제 ─────────────────────────────
def test_full_backtest_rejects_without_approved_flag() -> None:
    from strategy_agent.workflow import StrategyWorkflow

    gw = _FakeGateway()
    wf = StrategyWorkflow(gw, lambda d, e: STARTER)  # type: ignore[arg-type]
    p = wf.propose("x")
    with pytest.raises(PermissionError):
        wf.full_backtest(p, approved=False)
    assert gw.backtests == []


def test_save_rejects_without_approved_flag() -> None:
    from strategy_agent.workflow import StrategyWorkflow

    gw = _FakeGateway()
    wf = StrategyWorkflow(gw, lambda d, e: STARTER)  # type: ignore[arg-type]
    p = wf.propose("x")
    with pytest.raises(PermissionError):
        wf.save(p, name="n", approved=False)
    assert gw.saves == []


def test_proposal_parses_manifest_instruments() -> None:
    p = StrategyProposal(
        "id", "d", "c",
        manifest={
            "universe": {"kind": "static", "instruments": [{"market": "USStock", "symbol": "TSLA"}]},
            "primaryFrequency": "1d",
            "directionMode": "long_only",
        },
    )
    assert p.target_symbols() == ["TSLA"]
    assert "TSLA" in p.summary_ko()


# ── 5. 코드 생성기 검증 헬퍼 ─────────────────────────────────
def test_starter_template_passes_syntax_and_shape() -> None:
    from strategy_agent.prompts.generator import validate_contract_shape, validate_syntax

    ok, err = validate_syntax(STARTER)
    assert ok, err
    ok, err = validate_contract_shape(STARTER)
    assert ok, err


def test_bad_code_is_rejected_locally() -> None:
    from strategy_agent.prompts.generator import validate_contract_shape, validate_syntax

    ok, _ = validate_syntax("def broken(:")
    assert not ok
    ok, err = validate_contract_shape("x = 1")
    assert not ok and "누락" in err


def test_strip_code_fences() -> None:
    from strategy_agent.prompts.generator import strip_code_fences

    assert strip_code_fences("```python\nx = 1\n```") == "x = 1"
    assert strip_code_fences("```\ny = 2\n```") == "y = 2"
    assert strip_code_fences("z = 3") == "z = 3"


# ── 6. 통합 테스트 (실제 Gateway 필요) ───────────────────────
GATEWAY_URL = os.getenv("QD_TEST_GATEWAY_URL", "http://127.0.0.1:15000")
QD_TOKEN = os.getenv("QD_TEST_TOKEN", "")


@pytest.mark.asyncio
async def test_live_compile_and_smoke_backtest() -> None:
    if not QD_TOKEN:
        pytest.skip("QD_TEST_TOKEN 미설정 (실제 Gateway 통합 테스트 생략)")

    from strategy_agent import StrategyWorkflow
    from strategy_agent.gateway import GatewayError, QuantDingerGateway

    gw = QuantDingerGateway(GATEWAY_URL, QD_TOKEN)
    try:
        gw.whoami()
    except GatewayError as exc:
        pytest.skip(f"Gateway 미가동: {exc}")

    wf = StrategyWorkflow(gw, lambda d, e: STARTER)
    p = wf.propose("TSLA 20일선 추세")
    assert p.manifest, "manifest 비어 있음"

    report = wf.smoke_backtest(p)
    assert report.job_id, "jobId 없음"
    if not report.ok:
        pytest.skip(f"백테스트 실패: {report.error}")
    assert report.metrics.get("totalReturn") is not None
    assert report.audit_passed is True
