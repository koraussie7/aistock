"""PHASE 4 — 모의매매 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests -v

정적 테스트: 안전 검사(guards), 장부 계산, 승인 판단, 음성 표시
통합 테스트: 실제 QuantDinger paper 주문 (paper 토큰 필요, 없으면 skip)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from paper_trading.flow import PAPER_TAG, PaperFlow, parse_order_approval  # noqa: E402
from paper_trading.guards import OrderGuards, RiskLimits  # noqa: E402
from paper_trading.ledger import PaperLedger  # noqa: E402
from paper_trading.paper_client import PaperOrder  # noqa: E402

PRICE = 100.0


def _guards(positions=None, price=PRICE, kill=False, **limit_kw):
    limits = RiskLimits(**limit_kw) if limit_kw else RiskLimits()
    return OrderGuards(
        limits,
        price_lookup=lambda m, s: price,
        position_lookup=lambda: (positions or {}),
        kill_switch_active=lambda: kill,
    )


def _order(**kw):
    base = dict(
        order_uid="o1", status="filled", symbol="TSLA", market="USStock",
        side="buy", qty=1, filled_qty=1, filled_price=100.0, fee=0.1,
    )
    base.update(kw)
    return PaperOrder(**base)


# ── 1. 안전 검사 ─────────────────────────────────────────────
def test_normal_buy_approved() -> None:
    d = _guards().evaluate(
        request_id="r1", market="USStock", symbol="TSLA", side="buy", qty=1
    )
    assert d.approved, d.reasons
    assert d.estimated_notional == 100.0


def test_oversell_blocked() -> None:
    """실측: 서버는 초과 매도를 허용한다. 우리가 반드시 막아야 한다."""
    d = _guards(positions={"TSLA": 1}).evaluate(
        request_id="r2", market="USStock", symbol="TSLA", side="sell", qty=5
    )
    assert not d.approved
    assert any("매도" in r for r in d.reasons)


def test_sell_within_position_allowed() -> None:
    d = _guards(positions={"TSLA": 5}).evaluate(
        request_id="r3", market="USStock", symbol="TSLA", side="sell", qty=5
    )
    assert d.approved, d.reasons


def test_order_notional_cap_enforced_client_side() -> None:
    """실측: paper 경로는 max_order_notional 을 서버가 검사하지 않는다."""
    d = _guards(price=500.0, max_order_notional=1000.0).evaluate(
        request_id="r4", market="USStock", symbol="TSLA", side="buy", qty=10
    )
    assert not d.approved
    assert any("한도" in r for r in d.reasons)


def test_daily_notional_cap() -> None:
    g = _guards(max_order_notional=1000.0, max_daily_notional=1500.0)
    d1 = g.evaluate(request_id="r5a", market="USStock", symbol="TSLA", side="buy", qty=10)
    assert d1.approved
    g.record_fill(d1.estimated_notional or 0)
    d2 = g.evaluate(request_id="r5b", market="USStock", symbol="TSLA", side="buy", qty=10)
    assert not d2.approved
    assert any("일일" in r for r in d2.reasons)


def test_disallowed_symbol_blocked() -> None:
    d = _guards().evaluate(
        request_id="r6", market="USStock", symbol="GME", side="buy", qty=1
    )
    assert not d.approved


def test_position_qty_cap() -> None:
    d = _guards(positions={"TSLA": 95}, max_position_qty_per_symbol=100).evaluate(
        request_id="r7", market="USStock", symbol="TSLA", side="buy", qty=10
    )
    assert not d.approved


def test_kill_switch_blocks_orders() -> None:
    d = _guards(kill=True).evaluate(
        request_id="r8", market="USStock", symbol="TSLA", side="buy", qty=1
    )
    assert not d.approved
    assert any("긴급 정지" in r for r in d.reasons)


def test_duplicate_request_blocked() -> None:
    g = _guards()
    d1 = g.evaluate(request_id="dup", market="USStock", symbol="TSLA", side="buy", qty=1)
    assert d1.approved
    d2 = g.evaluate(request_id="dup", market="USStock", symbol="TSLA", side="buy", qty=1)
    assert not d2.approved
    assert any("중복" in r for r in d2.reasons)


def test_missing_price_blocks() -> None:
    g = OrderGuards(RiskLimits(), price_lookup=lambda m, s: None, position_lookup=lambda: {})
    d = g.evaluate(request_id="r9", market="USStock", symbol="TSLA", side="buy", qty=1)
    assert not d.approved
    assert any("시세" in r for r in d.reasons)


def test_non_paper_token_blocked() -> None:
    d = _guards().evaluate(
        request_id="r10", market="USStock", symbol="TSLA", side="buy", qty=1,
        paper_only_confirmed=False,
    )
    assert not d.approved


def test_zero_qty_blocked() -> None:
    d = _guards().evaluate(
        request_id="r11", market="USStock", symbol="TSLA", side="buy", qty=0
    )
    assert not d.approved


def test_negative_qty_blocked() -> None:
    d = _guards().evaluate(
        request_id="r12", market="USStock", symbol="TSLA", side="buy", qty=-3
    )
    assert not d.approved


# ── 2. 장부 계산 ─────────────────────────────────────────────
def test_ledger_buy_updates_position() -> None:
    l = PaperLedger()
    l.apply_order(_order(qty=10, filled_qty=10, filled_price=100.0))
    assert l.quantity_map()["TSLA"] == 10
    assert l.position("TSLA").avg_price == 100.0


def test_ledger_average_price() -> None:
    l = PaperLedger()
    l.apply_order(_order(qty=10, filled_qty=10, filled_price=100.0))
    l.apply_order(_order(order_uid="o2", qty=10, filled_qty=10, filled_price=200.0))
    assert l.position("TSLA").avg_price == 150.0


def test_ledger_sell_realizes_pnl() -> None:
    l = PaperLedger()
    l.apply_order(_order(qty=10, filled_qty=10, filled_price=100.0, fee=0))
    l.apply_order(_order(order_uid="o2", side="sell", qty=10, filled_qty=10,
                         filled_price=120.0, fee=0))
    assert l.quantity_map().get("TSLA", 0) == 0
    assert l.summary().realized_pnl == pytest.approx(200.0)


def test_ledger_ignores_non_filled() -> None:
    l = PaperLedger()
    l.apply_order(_order(status="rejected"))
    assert l.quantity_map() == {}


def test_ledger_oversell_does_not_go_negative() -> None:
    l = PaperLedger()
    l.apply_order(_order(qty=1, filled_qty=1, filled_price=100.0))
    l.apply_order(_order(order_uid="o2", side="sell", qty=5, filled_qty=5, filled_price=110.0))
    assert l.quantity_map().get("TSLA", 0) == 0


# ── 3. 승인 판단 ─────────────────────────────────────────────
@pytest.mark.parametrize("t", ["승인", "응", "좋아", "실행", "네", "ok", "맞아"])
def test_approval_yes(t: str) -> None:
    assert parse_order_approval(t) == "approve"


@pytest.mark.parametrize("t", ["아니", "취소", "하지 마", "그만", "안돼", "거절"])
def test_approval_no(t: str) -> None:
    assert parse_order_approval(t) == "reject"


@pytest.mark.parametrize("t", ["음", "글쎄", "", "테슬라 어때"])
def test_approval_unclear(t: str) -> None:
    assert parse_order_approval(t) == "unclear"


# ── 4. 음성 흐름 (대역 Gateway) ───────────────────────────────
class _FakeGW:
    def __init__(self, paper_only=True):
        self._paper_only = paper_only
        self.placed: list[dict] = []
        self.orders: list[PaperOrder] = []

    def verify_paper_only(self, force=False):
        return self._paper_only

    def get_price(self, m, s):
        return 100.0

    def place_order(self, **kw):
        self.placed.append(kw)
        o = _order(symbol=kw["symbol"], side=kw["side"], qty=kw["qty"],
                   filled_qty=kw["qty"], filled_price=100.0)
        self.orders.append(o)
        return o

    def list_orders(self, limit=100):
        return list(self.orders)


def _flow(paper_only=True):
    gw = _FakeGW(paper_only)
    ledger = PaperLedger()
    guards = OrderGuards(RiskLimits(), price_lookup=gw.get_price,
                         position_lookup=lambda: ledger.quantity_map())
    return PaperFlow(gw, guards, ledger), gw


def test_propose_does_not_execute() -> None:
    flow, gw = _flow()
    out = flow.propose("s1", symbol="TSLA", side="buy", qty=1)
    assert gw.placed == []
    assert PAPER_TAG in out
    assert "모의매매" in out
    assert "승인" in out


def test_approve_executes() -> None:
    flow, gw = _flow()
    flow.propose("s1", symbol="TSLA", side="buy", qty=1)
    out = flow.respond("s1", "승인")
    assert len(gw.placed) == 1
    assert PAPER_TAG in out


def test_reject_does_not_execute() -> None:
    flow, gw = _flow()
    flow.propose("s1", symbol="TSLA", side="buy", qty=1)
    out = flow.respond("s1", "취소")
    assert gw.placed == []
    assert PAPER_TAG in out


def test_unclear_does_not_execute() -> None:
    flow, gw = _flow()
    flow.propose("s1", symbol="TSLA", side="buy", qty=1)
    flow.respond("s1", "음 글쎄")
    assert gw.placed == []


def test_all_responses_marked_as_paper() -> None:
    flow, _ = _flow()
    outs = [
        flow.propose("s1", symbol="TSLA", side="buy", qty=1),
        flow.respond("s1", "승인"),
        flow.positions_text(),
    ]
    for o in outs:
        assert PAPER_TAG in o, o


def test_guard_rejection_blocks_execution() -> None:
    flow, gw = _flow()
    out = flow.propose("s1", symbol="TSLA", side="buy", qty=1000)  # 한도 초과
    assert gw.placed == []
    assert "거절" in out


def test_non_paper_token_prevents_order() -> None:
    flow, gw = _flow(paper_only=False)
    out = flow.propose("s1", symbol="TSLA", side="buy", qty=1)
    assert gw.placed == []
    assert "거절" in out


def test_pending_order_blocks_second_propose() -> None:
    flow, _ = _flow()
    flow.propose("s1", symbol="TSLA", side="buy", qty=1)
    out = flow.propose("s1", symbol="NVDA", side="buy", qty=1)
    assert "확인하지 않은 주문" in out


# ── 5. 통합 테스트 (실제 Gateway) ────────────────────────────
GATEWAY_URL = os.getenv("QD_TEST_GATEWAY_URL", "http://127.0.0.1:15000")
QD_PAPER_TOKEN = os.getenv("QD_TEST_PAPER_TOKEN", "")


def test_live_paper_order() -> None:
    if not QD_PAPER_TOKEN:
        pytest.skip("QD_TEST_PAPER_TOKEN 미설정")

    from paper_trading.paper_client import PaperGateway, PaperOrderError

    gw = PaperGateway(GATEWAY_URL, QD_PAPER_TOKEN)
    try:
        assert gw.verify_paper_only() is True
    except PaperOrderError as exc:
        pytest.skip(f"Gateway 미가동: {exc}")

    ledger = PaperLedger()
    guards = OrderGuards(RiskLimits(), price_lookup=gw.get_price,
                         position_lookup=lambda: ledger.quantity_map())
    flow = PaperFlow(gw, guards, ledger)

    out = flow.propose("live-test", symbol="AAPL", side="buy", qty=1)
    assert "승인" in out
    done = flow.respond("live-test", "승인")
    assert gw.verify_paper_only() is True
    assert "모의매매" in done
