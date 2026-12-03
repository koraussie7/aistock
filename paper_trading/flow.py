"""PHASE 4 — 모의매매 음성 대화 흐름.

명세 요구 (V1.2 §6 PHASE 4):
  - `voice-paper` Token 사용
  - **모의매매와 실거래 상태를 명확히 구분 표시**

따라서 이 모듈은 모든 응답에 "모의" 표시를 붙이고, 실거래와 혼동될 표현을 쓰지 않는다.

주문 흐름 (V1.2 §5):
  주문 제안 → 정보 검증 → [우리 안전 검사] → 사용자 승인 → 실행

승인 후에도 실패할 수 있으므로, 성공/거절을 정직하게 보고한다.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .guards import GuardDecision, OrderGuards
from .ledger import PaperLedger

logger = logging.getLogger(__name__)

PAPER_TAG = "[모의매매]"
DISCLAIMER = "모의매매는 실제 돈이 오가지 않지만, 투자 판단의 근거가 되지 않습니다."

_SIDE_KO = {"buy": "매수", "sell": "매도"}
_APPROVE = ("승인", "좋아", "좋습니다", "응", "네", "그래", "진행", "해줘", "실행", "오케이", "ok", "맞아")
_REJECT = ("아니", "싫어", "안돼", "안 돼", "거절", "취소", "그만", "하지 마", "하지마", "됐어")


class Stage(str, Enum):
    IDLE = "idle"
    AWAITING_APPROVAL = "awaiting_approval"
    DONE = "done"


def parse_order_approval(text: str) -> str:
    """주문 승인/거절 판단. 안전 원칙: 거절 신호가 있으면 승인 아님."""
    t = text.strip().lower()
    if not t:
        return "unclear"
    if any(k in t for k in _REJECT):
        return "reject"
    if any(k in t for k in _APPROVE):
        return "approve"
    return "unclear"


@dataclass
class PendingOrder:
    request_id: str
    market: str
    symbol: str
    side: str
    qty: float
    order_type: str
    decision: GuardDecision
    created_at: float = field(default_factory=time.time)


@dataclass
class PaperSession:
    session_id: str
    stage: Stage = Stage.IDLE
    pending: PendingOrder | None = None
    last_order: Any = None
    audit: list[dict[str, Any]] = field(default_factory=list)

    def log(self, action: str, **detail: Any) -> None:
        self.audit.append({"ts": time.time(), "stage": self.stage.value,
                           "action": action, "detail": detail})


class PaperFlow:
    """음성으로 모의 주문을 제안·승인·실행한다."""

    def __init__(self, gateway, guards: OrderGuards, ledger: PaperLedger):
        self.gw = gateway
        self.guards = guards
        self.ledger = ledger
        self._sessions: dict[str, PaperSession] = {}

    def session(self, session_id: str) -> PaperSession:
        if session_id not in self._sessions:
            self._sessions[session_id] = PaperSession(session_id=session_id)
        return self._sessions[session_id]

    # ── 상태 조회 ────────────────────────────────────────
    def refresh_ledger(self) -> None:
        """서버 주문 이력으로 장부를 다시 계산한다."""
        try:
            orders = self.gw.list_orders(limit=200)
            self.ledger.rebuild(orders)
        except Exception as exc:  # noqa: BLE001
            logger.warning("장부 갱신 실패: %s", exc)

    def positions_text(self) -> str:
        self.refresh_ledger()
        qmap = self.ledger.quantity_map()
        if not qmap:
            return f"{PAPER_TAG} 현재 모의 보유 종목이 없습니다."
        parts = []
        for sym, qty in sorted(qmap.items()):
            pos = self.ledger.position(sym)
            avg = f", 평균 {pos.avg_price:.2f}달러" if pos else ""
            parts.append(f"{sym} {qty:g}주{avg}")
        s = self.ledger.summary()
        return (
            f"{PAPER_TAG} 모의 보유 종목은 {', '.join(parts)} 입니다. "
            f"실현 손익은 {s.realized_pnl:+,.2f}달러입니다."
        )

    # ── 1) 주문 제안 ────────────────────────────────────
    def propose(
        self,
        session_id: str,
        *,
        symbol: str,
        side: str,
        qty: float,
        order_type: str = "market",
        market: str = "USStock",
    ) -> str:
        st = self.session(session_id)
        if st.stage == Stage.AWAITING_APPROVAL and st.pending:
            return (
                f"{PAPER_TAG} 아직 확인하지 않은 주문이 있습니다. "
                "먼저 승인하거나 취소해 주세요."
            )

        side = side.lower()
        if side not in ("buy", "sell"):
            return f"{PAPER_TAG} 매수 또는 매도만 가능합니다."
        if qty <= 0:
            return f"{PAPER_TAG} 수량은 0보다 커야 합니다."

        self.refresh_ledger()
        try:
            paper_ok = self.gw.verify_paper_only()
        except Exception:
            paper_ok = False

        request_id = f"paper-{uuid.uuid4().hex[:14]}"
        decision = self.guards.evaluate(
            request_id=request_id,
            market=market,
            symbol=symbol.upper(),
            side=side,
            qty=qty,
            order_type=order_type,
            paper_only_confirmed=bool(paper_ok),
        )
        st.log("evaluate", request_id=request_id, approved=decision.approved,
               reasons=decision.reasons)

        if not decision.approved:
            return (
                f"{PAPER_TAG} 이 주문은 안전 검사에서 거절되었습니다. "
                + " ".join(decision.reasons)
                + " 조건을 바꿔 다시 말씀해 주세요."
            )

        st.pending = PendingOrder(
            request_id=request_id, market=market, symbol=symbol.upper(),
            side=side, qty=qty, order_type=order_type, decision=decision,
        )
        st.stage = Stage.AWAITING_APPROVAL

        px = decision.estimated_price
        amount = decision.estimated_notional
        price_txt = f"현재가 {px:,.2f}달러 기준 " if px else ""
        amount_txt = f"약 {amount:,.0f}달러" if amount else "금액 미확인"
        return (
            f"{PAPER_TAG} {symbol.upper()} {qty:g}주 "
            f"{_SIDE_KO.get(side, side)}를 제안합니다. "
            f"{price_txt}{amount_txt} 규모입니다. "
            "이것은 모의매매이며 실제 주문이 아닙니다. 승인하시겠습니까?"
        )

    # ── 2) 승인/거절 ────────────────────────────────────
    def respond(self, session_id: str, text: str) -> str:
        st = self.session(session_id)
        if st.stage != Stage.AWAITING_APPROVAL or not st.pending:
            return f"{PAPER_TAG} 지금은 확인할 주문이 없습니다."

        verdict = parse_order_approval(text)
        if verdict == "reject":
            st.log("rejected", request_id=st.pending.request_id)
            st.pending = None
            st.stage = Stage.IDLE
            return f"{PAPER_TAG} 주문을 취소했습니다. 실제 주문은 나가지 않았습니다."
        if verdict != "approve":
            return f"{PAPER_TAG} 승인인지 확인이 필요합니다. '승인' 또는 '취소'로 말씀해 주세요."

        pending = st.pending
        st.log("approved", request_id=pending.request_id)
        try:
            order = self.gw.place_order(
                market=pending.market,
                symbol=pending.symbol,
                side=pending.side,
                qty=pending.qty,
                order_type=pending.order_type,
                idem=pending.request_id,
            )
        except Exception as exc:  # noqa: BLE001
            st.log("execute_failed", error=str(exc))
            st.pending = None
            st.stage = Stage.IDLE
            return f"{PAPER_TAG} 주문 실행에 실패했습니다. 사유는 {str(exc)[:120]} 입니다."

        st.last_order = order
        st.pending = None
        st.stage = Stage.DONE

        if order.rejected:
            st.log("broker_rejected", reason=order.reason)
            reason = order.reason or "사유 미상"
            return f"{PAPER_TAG} 주문이 거절되었습니다. 사유는 {reason} 입니다."

        if order.filled:
            self.ledger.apply_order(order)
            self.guards.record_fill(order.notional)
            st.log("filled", order_uid=order.order_uid, notional=order.notional)
            pos = self.ledger.position(order.symbol)
            pos_txt = (
                f" 이제 {order.symbol} {pos.qty:g}주를 보유합니다."
                if pos else ""
            )
            return (
                f"{PAPER_TAG} {order.symbol} {order.filled_qty:g}주 "
                f"{_SIDE_KO.get(order.side, order.side)}가 "
                f"{order.filled_price:,.2f}달러에 체결되었습니다. "
                f"수수료는 {order.fee:.2f}달러입니다.{pos_txt} {DISCLAIMER}"
            )

        st.log("pending", status=order.status)
        return f"{PAPER_TAG} 주문이 접수되었습니다. 상태는 {order.status} 입니다."

    def status(self, session_id: str) -> dict[str, Any]:
        st = self.session(session_id)
        return {
            "session_id": st.session_id,
            "stage": st.stage.value,
            "pending": st.pending.request_id if st.pending else None,
            "last_order_uid": getattr(st.last_order, "order_uid", None),
            "audit_events": len(st.audit),
            "guards": self.guards.to_dict(),
        }
