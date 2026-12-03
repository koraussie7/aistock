"""PHASE 5 — 독립 Risk Engine 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "risk-engine"))

from checks import rules  # noqa: E402
from checks.base import OrderContext  # noqa: E402
from engine import RiskEngine  # noqa: E402

BASE = dict(
    channel="voice-paper", market="USStock", symbol="TSLA", side="buy", qty=1,
    price=424.59, equity=10000.0, user_approved=True,
    token_scopes="R,W,B,T", token_paper_only=True, positions={},
    has_stop_loss=True, leverage=1.0, broker_ok=True, server_ok=True,
)


@pytest.fixture()
def eng(tmp_path):
    return RiskEngine(tmp_path / "risk.db")


def ctx(**kw) -> OrderContext:
    return OrderContext(request_id=kw.pop("request_id", "req-1"), **{**BASE, **kw})


# ── 12개 검사 항목 ───────────────────────────────────────────
def test_all_12_checks_present() -> None:
    assert len(rules.RULES) == 12
    assert len(set(rules.RULE_NAMES)) == 12


def test_normal_order_approved(eng) -> None:
    d = eng.evaluate(ctx())
    assert d.approved, d.reasons
    assert d.estimated_notional == pytest.approx(424.59)


def test_1_balance_insufficient(eng) -> None:
    d = eng.evaluate(ctx(qty=30, equity=1000.0))  # 12,737 > 1,000
    assert not d.approved
    assert any("잔고" in r for r in d.reasons)


def test_2_oversell_blocked(eng) -> None:
    d = eng.evaluate(ctx(side="sell", qty=5, positions={"TSLA": 1}))
    assert not d.approved
    assert any("매도" in r for r in d.reasons)


def test_2_sell_within_position_ok(eng) -> None:
    d = eng.evaluate(ctx(side="sell", qty=5, positions={"TSLA": 5}))
    assert d.approved, d.reasons


def test_2_position_cap(eng) -> None:
    d = eng.evaluate(ctx(qty=50, positions={"TSLA": 60}))
    assert not d.approved
    assert any("한도" in r for r in d.reasons)


def test_3_symbol_allowlist(eng) -> None:
    d = eng.evaluate(ctx(symbol="GME"))
    assert not d.approved
    assert any("허용 종목" in r for r in d.reasons)


def test_4_order_notional_cap(eng) -> None:
    d = eng.evaluate(ctx(qty=20, equity=1_000_000.0))  # 8,491 > 5,000
    assert not d.approved
    assert any("1회 한도" in r for r in d.reasons)


def test_5_stop_loss_required(eng) -> None:
    d = eng.evaluate(ctx(has_stop_loss=False))
    assert not d.approved
    assert any("손절" in r for r in d.reasons)


def test_6_leverage_limit(eng) -> None:
    d = eng.evaluate(ctx(leverage=3.0))
    assert not d.approved
    assert any("레버리지" in r for r in d.reasons)


def test_7_daily_loss_limit(eng) -> None:
    d = eng.evaluate(ctx(daily_realized_pnl=-600.0))
    assert not d.approved
    assert any("일일 손실" in r for r in d.reasons)


def test_8_duplicate_request(eng) -> None:
    assert eng.evaluate(ctx()).approved
    d2 = eng.evaluate(ctx())
    assert not d2.approved
    assert any("중복" in r for r in d2.reasons)


def test_9_stale_price(eng) -> None:
    d = eng.evaluate(ctx(price_age_ms=120_000))
    assert not d.approved
    assert any("지연" in r for r in d.reasons)


def test_9_missing_price(eng) -> None:
    d = eng.evaluate(ctx(price=None))
    assert not d.approved
    assert any("시세" in r for r in d.reasons)


def test_10_user_approval_required(eng) -> None:
    d = eng.evaluate(ctx(user_approved=False))
    assert not d.approved
    assert any("승인" in r for r in d.reasons)


def test_11_broker_down(eng) -> None:
    d = eng.evaluate(ctx(broker_ok=False))
    assert not d.approved
    assert any("브로커" in r for r in d.reasons)


def test_11_server_down(eng) -> None:
    d = eng.evaluate(ctx(server_ok=False))
    assert not d.approved


def test_12_token_without_t_scope(eng) -> None:
    d = eng.evaluate(ctx(token_scopes="R,W,B"))
    assert not d.approved
    assert any("T" in r or "권한" in r for r in d.reasons)


def test_12_live_requires_non_paper_token(eng) -> None:
    d = eng.evaluate(ctx(channel="voice-live", token_paper_only=True))
    assert not d.approved


def test_12_paper_requires_paper_token(eng) -> None:
    d = eng.evaluate(ctx(channel="voice-paper", token_paper_only=False))
    assert not d.approved


# ── 일일 누적 ────────────────────────────────────────────────
def test_daily_notional_accumulates(eng) -> None:
    # 주문당 4,245.9 달러. 일일 한도 20,000 이므로 4건까지(16,983) 허용되고
    # 5건째(21,229)에서 누적 한도를 넘어 거부된다.
    for i in range(1, 5):
        assert eng.evaluate(ctx(request_id=f"d{i}", qty=10, equity=1e9)).approved, i
    d = eng.evaluate(ctx(request_id="d5", qty=10, equity=1e9))
    assert not d.approved
    assert any("일일 누적" in r for r in d.reasons)


# ── Kill Switch ──────────────────────────────────────────────
def test_kill_switch_blocks_all(eng) -> None:
    eng.set_kill_switch(True, reason="test")
    d = eng.evaluate(ctx())
    assert not d.approved
    assert any("긴급 정지" in r for r in d.reasons)


def test_kill_switch_release(eng) -> None:
    eng.set_kill_switch(True)
    assert not eng.evaluate(ctx(request_id="k1")).approved
    eng.set_kill_switch(False)
    assert eng.evaluate(ctx(request_id="k2")).approved


def test_kill_switch_persists_across_instances(tmp_path) -> None:
    db = tmp_path / "persist.db"
    e1 = RiskEngine(db)
    e1.set_kill_switch(True, reason="persist")
    e2 = RiskEngine(db)  # 새 인스턴스 (재시작 시뮬레이션)
    assert e2.kill_switch_active() is True


# ── 감사 로그 ────────────────────────────────────────────────
def test_audit_log_records_decisions(eng) -> None:
    eng.evaluate(ctx(request_id="a1"))
    eng.evaluate(ctx(request_id="a2", symbol="GME"))
    rows = eng.recent(10)
    assert len(rows) == 2
    approved = {r["request_id"]: r["approved"] for r in rows}
    assert approved["a1"] == 1
    assert approved["a2"] == 0


def test_audit_records_all_checks(eng) -> None:
    eng.evaluate(ctx())
    row = eng.recent(1)[0]
    checks = row["checks"]
    for name in ("balance", "position", "symbol_allowlist", "order_notional",
                 "stop_take_profit", "leverage", "daily_loss", "duplicate",
                 "price_freshness", "user_approval", "connectivity", "token_scope"):
        assert name in checks, name


def test_audit_includes_kill_switch_flag(eng) -> None:
    eng.set_kill_switch(True)
    eng.evaluate(ctx())
    row = eng.recent(1)[0]
    assert row["kill_switch"] == 1


# ── 우회 불가 (핵심 불변식) ──────────────────────────────────
def test_multiple_failures_all_reported(eng) -> None:
    """여러 위반이 동시에 있으면 전부 사유로 남는다 (첫 실패에서 멈추지 않음)."""
    d = eng.evaluate(
        ctx(symbol="GME", qty=100, equity=100.0, token_scopes="R", user_approved=False)
    )
    assert not d.approved
    assert len(d.reasons) >= 3


def test_engine_never_returns_approved_with_failed_check(eng) -> None:
    for kw in (
        {"symbol": "GME"}, {"qty": 500}, {"token_scopes": "R"},
        {"user_approved": False}, {"broker_ok": False}, {"leverage": 5.0},
    ):
        d = eng.evaluate(ctx(request_id=f"x-{abs(hash(str(kw)))%99999}", **kw))
        assert not d.approved, kw
        assert all(c["ok"] is False for c in d.checks.values() if c["ok"] is False)
