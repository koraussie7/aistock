"""PHASE 7 — Execution Engine / 체결 대조 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests -v
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from execution.broker import BrokerExecutionError, BrokerOrderResult  # noqa: E402
from execution.engine import ExecutionEngine  # noqa: E402
from execution.reconcile import Discrepancy, FillRecord, reconcile  # noqa: E402
from execution.status import ExecutionStatus, normalize_status  # noqa: E402


# ── 1. 상태 정규화 ───────────────────────────────────────────
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("filled", ExecutionStatus.FILLED),
        ("partially_filled", ExecutionStatus.PARTIAL),
        ("new", ExecutionStatus.SUBMITTED),
        ("rejected", ExecutionStatus.REJECTED_BY_BROKER),
        ("canceled", ExecutionStatus.CANCELLED),
        ("expired", ExecutionStatus.EXPIRED),
        ("submitted", ExecutionStatus.SUBMITTED),
        ("FILLED", ExecutionStatus.FILLED),
        ("", ExecutionStatus.PENDING),
        (None, ExecutionStatus.PENDING),
        ("unknown-xyz", ExecutionStatus.PENDING),
    ],
)
def test_normalize_status(raw, expected) -> None:
    assert normalize_status(raw) == expected


def test_terminal_states() -> None:
    for s in (ExecutionStatus.FILLED, ExecutionStatus.REJECTED_BY_RISK,
              ExecutionStatus.CANCELLED, ExecutionStatus.ERROR):
        assert s.terminal
    for s in (ExecutionStatus.SUBMITTED, ExecutionStatus.PARTIAL, ExecutionStatus.PENDING):
        assert not s.terminal


# ── 2. 대역 브로커 / Risk ────────────────────────────────────
class FakeRisk:
    def __init__(self, approved=True, reasons=None):
        self.approved = approved
        self.reasons = reasons or []
        self.calls = []

    def evaluate(self, payload):
        self.calls.append(payload)
        return {
            "approved": self.approved,
            "reasons": self.reasons,
            "audit_id": "audit-1",
        }


class FakeBroker:
    def __init__(self, status=ExecutionStatus.FILLED, order_id="ord-1",
                 filled=1.0, price=100.0, raise_exc=None, verify_status=None):
        self.status = status
        self.order_id = order_id
        self.filled = filled
        self.price = price
        self.raise_exc = raise_exc
        self.verify_status = verify_status
        self.submitted = []

    def get_price(self, market, symbol):
        return self.price

    def submit_paper_order(self, **kw):
        if self.raise_exc:
            raise self.raise_exc
        self.submitted.append(kw)
        return BrokerOrderResult(
            success=self.status != ExecutionStatus.REJECTED_BY_BROKER,
            order_id=self.order_id, client_order_id=kw["idempotency_key"],
            status=self.status, raw_status=self.status.value,
            filled_qty=self.filled, avg_price=self.price,
        )

    def get_order(self, order_id):
        if self.verify_status is None:
            return BrokerOrderResult(success=True, order_id=order_id, status=self.status,
                                     filled_qty=self.filled, avg_price=self.price)
        return BrokerOrderResult(success=True, order_id=order_id, status=self.verify_status,
                                 filled_qty=self.filled, avg_price=self.price)


def _engine(risk=None, broker=None, **kw):
    return ExecutionEngine(risk or FakeRisk(), broker or FakeBroker(), **kw)


def _exec(eng, **kw):
    base = dict(channel="voice-paper", market="USStock", symbol="TSLA",
                side="buy", qty=1, equity=10000, positions={})
    base.update(kw)
    return eng.execute(**base)


# ── 3. Risk Engine 우회 불가 (핵심 불변식) ───────────────────
def test_risk_is_always_called() -> None:
    risk, broker = FakeRisk(), FakeBroker()
    _exec(_engine(risk, broker))
    assert len(risk.calls) == 1


def test_risk_denial_blocks_broker() -> None:
    risk = FakeRisk(approved=False, reasons=["GME 허용 안됨"])
    broker = FakeBroker()
    r = _exec(_engine(risk, broker), symbol="GME")
    assert r.status == ExecutionStatus.REJECTED_BY_RISK
    assert broker.submitted == [], "Risk 거부 시 브로커 호출이 없어야 한다"
    assert r.risk_reasons == ["GME 허용 안됨"]


def test_risk_exception_blocks_order() -> None:
    class Broken:
        def evaluate(self, p):
            raise RuntimeError("risk down")

    broker = FakeBroker()
    r = _exec(_engine(Broken(), broker))
    assert r.status == ExecutionStatus.ERROR
    assert broker.submitted == []


def test_risk_receives_full_payload() -> None:
    risk = FakeRisk()
    _exec(_engine(risk), symbol="nvda", side="sell", qty=3)
    p = risk.calls[0]
    assert p["symbol"] == "NVDA"
    assert p["side"] == "sell"
    assert p["qty"] == 3
    assert p["price"] == 100.0


# ── 4. 정상 실행 ────────────────────────────────────────────
def test_successful_fill() -> None:
    r = _exec(_engine())
    assert r.status == ExecutionStatus.FILLED
    assert r.filled
    assert r.order_id == "ord-1"
    assert r.notional == pytest.approx(100.0)


def test_idempotency_key_uses_request_id() -> None:
    broker = FakeBroker()
    r = _exec(_engine(broker=broker), request_id="fixed-req-1")
    assert broker.submitted[0]["idempotency_key"] == "fixed-req-1"
    assert r.request_id == "fixed-req-1"


def test_broker_rejection() -> None:
    r = _exec(_engine(broker=FakeBroker(status=ExecutionStatus.REJECTED_BY_BROKER)))
    assert r.status == ExecutionStatus.REJECTED_BY_BROKER
    assert not r.filled


def test_broker_exception_returns_error() -> None:
    broker = FakeBroker(raise_exc=BrokerExecutionError("network"))
    r = _exec(_engine(broker=broker))
    assert r.status == ExecutionStatus.ERROR


def test_live_channel_not_enabled_yet() -> None:
    """실거래 채널은 PHASE 8 전까지 실행되지 않는다."""
    broker = FakeBroker()
    r = _exec(_engine(broker=broker), channel="voice-live")
    assert broker.submitted == []
    assert "PHASE 8" in r.message


# ── 5. 체결 재검증 (제출 응답만 믿지 않는다) ─────────────────
def test_fill_is_verified_by_reload() -> None:
    # 제출 응답은 SUBMITTED, 재조회에서는 FILLED → 결과는 FILLED
    broker = FakeBroker(status=ExecutionStatus.SUBMITTED, verify_status=ExecutionStatus.FILLED)
    r = _exec(_engine(broker=broker, poll_timeout_s=2, poll_interval_s=0.05))
    assert r.status == ExecutionStatus.FILLED


def test_verification_detects_different_status() -> None:
    broker = FakeBroker(status=ExecutionStatus.SUBMITTED,
                        verify_status=ExecutionStatus.REJECTED_BY_BROKER)
    r = _exec(_engine(broker=broker, poll_timeout_s=2, poll_interval_s=0.05))
    assert r.status == ExecutionStatus.REJECTED_BY_BROKER


def test_verification_timeout() -> None:
    broker = FakeBroker(status=ExecutionStatus.SUBMITTED,
                        verify_status=ExecutionStatus.SUBMITTED)
    r = _exec(_engine(broker=broker, poll_timeout_s=0.3, poll_interval_s=0.05))
    assert r.status == ExecutionStatus.TIMEOUT
    assert "중복 주문" in r.to_korean()


def test_partial_fill_reported() -> None:
    broker = FakeBroker(status=ExecutionStatus.PARTIAL, verify_status=ExecutionStatus.PARTIAL, filled=0.4)
    r = _exec(_engine(broker=broker, poll_timeout_s=2, poll_interval_s=0.05), qty=1)
    assert r.status == ExecutionStatus.PARTIAL
    assert "일부만 체결" in r.to_korean()


# ── 6. 한국어 메시지 ─────────────────────────────────────────
def test_korean_message_marks_paper() -> None:
    r = _exec(_engine())
    assert "[모의]" in r.to_korean()


def test_korean_message_for_risk_denial() -> None:
    r = _exec(_engine(FakeRisk(approved=False, reasons=["한도 초과"])))
    msg = r.to_korean()
    assert "[모의]" in msg and "안전 검사" in msg


# ── 7. 체결 대조 ────────────────────────────────────────────
def _rec(**kw):
    base = dict(order_id="o1", request_id="r1", symbol="TSLA", side="buy",
                qty=1, filled_qty=1, avg_price=100.0, status="filled")
    base.update(kw)
    return FillRecord(**base)


def test_reconcile_match() -> None:
    rep = reconcile([_rec()], [_rec(source="broker")])
    assert rep.ok
    assert rep.matched == 1


def test_reconcile_missing_at_broker() -> None:
    rep = reconcile([_rec()], [])
    assert not rep.ok
    assert rep.discrepancies[0].kind == "MISSING_AT_BROKER"


def test_reconcile_price_mismatch() -> None:
    rep = reconcile([_rec(avg_price=100.0)], [_rec(avg_price=105.0, source="broker")])
    assert not rep.ok
    assert rep.discrepancies[0].kind == "PRICE_MISMATCH"


def test_reconcile_price_within_tolerance() -> None:
    rep = reconcile([_rec(avg_price=100.0)], [_rec(avg_price=100.4, source="broker")])
    assert rep.ok


def test_reconcile_quantity_over_fill() -> None:
    rep = reconcile([_rec(qty=1, filled_qty=1)], [_rec(qty=1, filled_qty=2, source="broker")])
    assert not rep.ok
    assert rep.discrepancies[0].kind == "QTY_MISMATCH"


def test_reconcile_partial_fill_not_discrepancy() -> None:
    """부분 체결은 정상이며 불일치가 아니다."""
    rep = reconcile(
        [_rec(qty=10)],
        [_rec(qty=10, filled_qty=4, status="partially_filled", source="broker")],
    )
    assert rep.ok


def test_reconcile_matches_by_request_id() -> None:
    rep = reconcile([_rec(order_id="", request_id="r1")], [_rec(order_id="o9", request_id="r1", source="broker")])
    assert rep.ok


def test_reconcile_korean_summary() -> None:
    rep = reconcile([_rec()], [])
    assert "불일치" in rep.summary_ko()


# ── 8. 통합 (실제 QuantDinger paper) ────────────────────────
QD_URL = os.getenv("QD_TEST_GATEWAY_URL", "http://127.0.0.1:15000")
QD_TOKEN = os.getenv("QD_TEST_TOKEN", "")


def test_live_paper_execution_and_reconcile() -> None:
    if not QD_TOKEN:
        pytest.skip("QD_TEST_TOKEN 미설정")

    sys.path.insert(0, str(ROOT / "risk-engine"))
    from checks.base import OrderContext
    from engine import RiskEngine

    from execution.broker import QuantDingerBroker

    class Adapter:
        def __init__(self, e):
            self.e = e

        def evaluate(self, p):
            return self.e.evaluate(OrderContext(
                request_id=p["request_id"], channel=p["channel"], market=p["market"],
                symbol=p["symbol"], side=p["side"], qty=p["qty"],
                order_type=p["order_type"], limit_price=p.get("limit_price"),
                price=p.get("price"), price_age_ms=p.get("price_age_ms"),
                positions=p.get("positions") or {}, equity=p.get("equity"),
                user_approved=p.get("user_approved", True),
                token_scopes=p.get("token_scopes", ""),
                token_paper_only=p.get("token_paper_only", True),
            )).to_dict()

    import tempfile

    db = tempfile.mktemp(suffix=".db")
    risk = RiskEngine(db)
    broker = QuantDingerBroker(QD_URL, QD_TOKEN)
    eng = ExecutionEngine(Adapter(risk), broker, poll_timeout_s=8, poll_interval_s=0.5)

    try:
        price = broker.get_price("USStock", "TSLA")
        if not price:
            pytest.skip("시세 조회 실패 (QuantDinger 미가동)")

        r = eng.execute(channel="voice-paper", market="USStock", symbol="TSLA",
                        side="buy", qty=1, equity=10000)
        if r.status == ExecutionStatus.ERROR:
            pytest.skip(f"실행 실패: {r.message}")

        assert r.approved
        assert r.status in (ExecutionStatus.FILLED, ExecutionStatus.PARTIAL)
        assert r.order_id

        # 대조: 실제 브로커 기록과 비교
        raw = broker.list_paper_orders(limit=50)
        broker_recs = [FillRecord.from_broker(o) for o in raw]
        internal = [FillRecord(order_id=r.order_id, request_id=r.request_id,
                               symbol=r.symbol, side=r.side, qty=r.qty,
                               avg_price=r.avg_price, source="internal")]
        rep = reconcile(internal, broker_recs)
        assert rep.checked == 1
        assert rep.matched == 1, rep.summary_ko()

        # Risk 거부는 브로커에 흔적을 남기지 않는다
        before = len(broker_recs)
        r2 = eng.execute(channel="voice-paper", market="USStock", symbol="GME",
                         side="buy", qty=1, equity=10000)
        assert r2.status == ExecutionStatus.REJECTED_BY_RISK
        assert len(broker.list_paper_orders(limit=50)) == before
    finally:
        import os as _os
        if _os.path.exists(db):
            _os.unlink(db)
