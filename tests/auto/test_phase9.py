"""PHASE 9 — 제한적 자동매매 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests/auto -v

핵심: 7개 조건 각각이 독립적으로 자동매매를 멈추는지.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from execution.auto import (  # noqa: E402
    AutoTradeEngine,
    AutoTradeGuard,
    AutoTradeState,
    StrategyMandate,
)
from execution.status import ExecutionStatus  # noqa: E402


def _mandate(**kw) -> StrategyMandate:
    base = dict(
        strategy_id="strat-1", strategy_name="TSLA 추세",
        user_approved=True, symbols=("TSLA", "NVDA"),
        max_orders_per_day=5, max_order_notional=300.0, max_daily_notional=800.0,
        granted_at=time.time(), expires_at=time.time() + 86400,
    )
    base.update(kw)
    return StrategyMandate(**base)


def _guard(mandate=None, **kw):
    args = dict(kill_switch_active=lambda: False, broker_healthy=lambda: True)
    args.update(kw)
    return AutoTradeGuard(mandate or _mandate(), daily_loss_limit=100.0, **args)


OK_RISK = {"approved": True, "reasons": []}


def _verdict(g: AutoTradeGuard, **kw):
    base = dict(symbol="TSLA", side="buy", qty=1, price=100.0, risk_decision=OK_RISK)
    base.update(kw)
    return g.evaluate(**base)


class FakeRisk:
    def __init__(self, approved=True, reasons=None, raise_exc=None):
        self.approved = approved
        self.reasons = reasons or []
        self.raise_exc = raise_exc
        self.calls = 0

    def evaluate(self, p):
        self.calls += 1
        if self.raise_exc:
            raise self.raise_exc
        return {"approved": self.approved, "reasons": self.reasons, "audit_id": "a1"}


class FakeOrder:
    def __init__(self, status=ExecutionStatus.FILLED, filled=1.0, price=100.0):
        self.status = status
        self.filled_qty = filled
        self.avg_price = price
        self.order_id = "ord-1"


def _engine(guard=None, risk=None, price=100.0, executor=None, positions=None):
    calls = []

    def default_executor(**kw):
        calls.append(kw)
        return FakeOrder(price=kw["price"])

    e = AutoTradeEngine(
        guard or _guard(),
        mandate=(guard or _guard()).mandate,
        risk=risk or FakeRisk(),
        executor=executor if executor is not None else default_executor,
        price_lookup=lambda s: price,
        position_lookup=lambda: positions or {},
    )
    e._calls = calls  # type: ignore[attr-defined]
    return e


# ── 1. 기본값 · 위임 ─────────────────────────────────────────
def test_empty_mandate_invalid() -> None:
    assert not StrategyMandate().valid


def test_engine_does_not_start_without_mandate() -> None:
    e = AutoTradeEngine(AutoTradeGuard(StrategyMandate()), mandate=StrategyMandate(), risk=FakeRisk())
    ok, msg = e.start()
    assert not ok
    assert e.state == AutoTradeState.IDLE


def test_engine_does_not_start_if_user_not_approved() -> None:
    m = _mandate(user_approved=False)
    e = AutoTradeEngine(AutoTradeGuard(m), mandate=m, risk=FakeRisk())
    ok, _ = e.start()
    assert not ok


def test_engine_does_not_start_when_blacklisted() -> None:
    m = _mandate(user_blacklisted=True)
    e = AutoTradeEngine(AutoTradeGuard(m), mandate=m, risk=FakeRisk())
    ok, msg = e.start()
    assert not ok and "거부" in msg


def test_expired_mandate_blocks() -> None:
    m = _mandate(expires_at=time.time() - 1)
    assert not m.valid
    e = AutoTradeEngine(AutoTradeGuard(m), mandate=m, risk=FakeRisk())
    assert not e.start()[0]


def test_start_when_valid() -> None:
    e = _engine()
    ok, _ = e.start()
    assert ok
    assert e.state == AutoTradeState.RUNNING


# ── 2. 7개 조건 (각각 독립적으로 차단) ───────────────────────
def test_condition1_strategy_not_approved() -> None:
    v = _verdict(_guard(mandate=_mandate(user_approved=False)))
    assert not v.approved
    assert v.blocked_by == "strategy_approved"


def test_condition2_outside_scope() -> None:
    v = _verdict(_guard(), symbol="AAPL")
    assert not v.approved
    assert v.blocked_by == "execution_scope"


def test_condition2_side_not_allowed() -> None:
    m = _mandate(allowed_sides=("buy",))
    v = _verdict(_guard(mandate=m), side="sell")
    assert not v.approved
    assert v.blocked_by == "execution_scope"


def test_condition2_daily_order_count() -> None:
    g = _guard()
    for _ in range(5):
        g.record_order(10.0)
    v = _verdict(g)
    assert not v.approved
    assert v.blocked_by == "execution_scope"


def test_condition2_per_order_notional() -> None:
    v = _verdict(_guard(), qty=5)  # 500 > 300
    assert not v.approved
    assert v.blocked_by == "execution_scope"


def test_condition3_risk_denied() -> None:
    v = _verdict(_guard(), risk_decision={"approved": False, "reasons": ["일일 한도"]})
    assert not v.approved
    assert v.blocked_by == "risk_engine"


def test_condition3_missing_risk_result_fails_closed() -> None:
    v = _verdict(_guard(), risk_decision=None)
    assert not v.approved
    assert v.blocked_by == "risk_engine"


def test_condition4_no_price() -> None:
    v = _verdict(_guard(), price=None)
    assert not v.approved
    assert v.blocked_by == "market_data"


def test_condition4_stale_price() -> None:
    g = _guard(price_age_ms=lambda s: 120_000)
    v = _verdict(g)
    assert not v.approved
    assert v.blocked_by == "market_data"


def test_condition5_broker_down() -> None:
    g = _guard(broker_healthy=lambda: False)
    v = _verdict(g)
    assert not v.approved
    assert v.blocked_by == "broker"


def test_condition6_daily_loss_reached() -> None:
    g = _guard()
    g.record_pnl(-120.0)
    v = _verdict(g)
    assert not v.approved
    assert v.blocked_by == "daily_loss"


def test_condition7_kill_switch() -> None:
    g = _guard(kill_switch_active=lambda: True)
    v = _verdict(g)
    assert not v.approved
    assert v.blocked_by == "kill_switch"


def test_all_seven_conditions_present() -> None:
    v = _verdict(_guard())
    keys = {c.key for c in v.conditions}
    assert keys == {
        "strategy_approved", "execution_scope", "risk_engine",
        "market_data", "broker", "daily_loss", "kill_switch",
    }
    assert len(v.conditions) == 7
    assert v.approved


# ── 3. 실행 엔진 ────────────────────────────────────────────
def test_execute_blocked_when_not_running() -> None:
    e = _engine()
    r = e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert not r.attempted
    assert e._calls == []


def test_execute_happy_path() -> None:
    e = _engine()
    e.start()
    r = e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert r.executed and r.status == ExecutionStatus.FILLED
    assert len(e._calls) == 1
    assert "[자동매매]" in r.to_korean()


def test_execute_halts_on_condition_breach() -> None:
    """조건 위반 시 주문하지 않고 즉시 정지 (자동 재개 없음)."""
    e = _engine(price=500.0)  # 건당 한도 300 초과
    e.start()
    r = e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert not r.executed
    assert e._calls == []
    assert e.state == AutoTradeState.HALTED


def test_execute_halts_on_risk_denial() -> None:
    e = _engine(risk=FakeRisk(approved=False, reasons=["한도"]))
    e.start()
    r = e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert not r.executed
    assert e.state == AutoTradeState.HALTED


def test_execute_halts_on_risk_exception() -> None:
    e = _engine(risk=FakeRisk(raise_exc=RuntimeError("down")))
    e.start()
    r = e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert not r.executed
    assert e.state == AutoTradeState.HALTED


def test_execute_orders_only_within_scope() -> None:
    e = _engine()
    e.start()
    r = e.execute_once(symbol="AAPL", side="buy", qty=1)  # 범위 밖
    assert not r.executed
    assert e.state == AutoTradeState.HALTED


def test_execute_halts_on_broker_failure() -> None:
    def bad(**kw):
        return FakeOrder(status=ExecutionStatus.ERROR)

    e = _engine(executor=bad)
    e.start()
    e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert e.state == AutoTradeState.HALTED


def test_execute_halts_on_executor_exception() -> None:
    def boom(**kw):
        raise RuntimeError("network")

    e = _engine(executor=boom)
    e.start()
    e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert e.state == AutoTradeState.HALTED


def test_halted_blocks_further_orders() -> None:
    e = _engine()
    e.start()
    e.halt(reason="test")
    before = len(e._calls)
    r = e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert not r.attempted
    assert len(e._calls) == before


# ── 4. 사용자 즉시 중단 · 재개 ──────────────────────────────
def test_user_stop() -> None:
    e = _engine()
    e.start()
    e.stop(reason="사용자 요청")
    assert e.state == AutoTradeState.STOPPED
    assert not e.execute_once(symbol="TSLA", side="buy", qty=1).attempted


def test_resume_requires_user_confirmation() -> None:
    e = _engine(price=500.0)
    e.start()
    e.execute_once(symbol="TSLA", side="buy", qty=1)
    assert e.state == AutoTradeState.HALTED
    ok, msg = e.resume()  # 확인 없이
    assert not ok
    assert e.state == AutoTradeState.HALTED
    ok2, _ = e.resume(user_confirmed=True)
    assert ok2
    assert e.state == AutoTradeState.RUNNING


def test_cannot_resume_when_running() -> None:
    e = _engine()
    e.start()
    ok, _ = e.resume(user_confirmed=True)
    assert not ok


# ── 5. 모니터링 틱 (선제 정지) ───────────────────────────────
def test_tick_halts_on_kill_switch() -> None:
    stop = {"on": False}
    g = _guard(kill_switch_active=lambda: stop["on"])
    e = AutoTradeEngine(g, mandate=g.mandate, risk=FakeRisk(),
                        price_lookup=lambda s: 100.0)
    e.start()
    assert e.state == AutoTradeState.RUNNING
    stop["on"] = True
    e.tick()
    assert e.state == AutoTradeState.HALTED


def test_tick_halts_on_daily_loss() -> None:
    g = _guard()
    e = AutoTradeEngine(g, mandate=g.mandate, risk=FakeRisk(), price_lookup=lambda s: 100.0)
    e.start()
    g.record_pnl(-150.0)
    e.tick()
    assert e.state == AutoTradeState.HALTED


def test_tick_does_not_order() -> None:
    g = _guard()
    e = _engine(guard=g)
    e.start()
    e.tick()
    assert e._calls == []


# ── 6. 감사 이벤트 ──────────────────────────────────────────
def test_events_recorded() -> None:
    e = _engine()
    e.start()
    e.execute_once(symbol="TSLA", side="buy", qty=1)
    kinds = [ev["kind"] for ev in e.events()]
    assert "running" in kinds
    assert "order" in kinds


def test_status_snapshot() -> None:
    e = _engine()
    e.start()
    s = e.status()
    assert s["state"] == "running"
    assert s["strategy"]["strategy_id"] == "strat-1"
    assert "daily" in s


def test_daily_state_rolls_over() -> None:
    g = _guard()
    g.record_order(100.0)
    assert g.daily_snapshot()["orders"] == 1
    g._daily.day = "1970-01-01"   # 날짜 변경 시뮬레이션
    assert g.daily_snapshot()["orders"] == 0
