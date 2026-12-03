"""PHASE 8 — 실거래 실행 오케스트레이터.

V1.2 §5 주문 흐름의 실거래 판:

  1. 주문 정보 검증
  2. LiveGate (실거래 전용 안전 조건)
  3. RiskEngine.evaluate (12개 항목, 공통)
  4. 건별 사용자 승인 소비
  5. Alpaca 주문 제출 (client_order_id = request_id, 멱등)
  6. 체결 재조회로 최종 상태 확정
  7. 감사 기록

순서가 중요하다: **승인은 마지막 관문**이다.
앞 단계에서 거부되면 사용자에게 승인 요구조차 하지 않는다.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..status import ExecutionStatus
from .alpaca_live import AlpacaLiveClient, LiveBrokerError, LiveOrderResult
from .gate import LiveGate
from .policy import LivePolicy

logger = logging.getLogger(__name__)


@dataclass
class LiveExecutionResult:
    request_id: str
    status: ExecutionStatus
    stage: str = ""            # 어느 단계에서 결정됐는지
    symbol: str = ""
    side: str = ""
    qty: float = 0.0
    order_id: str = ""
    filled_qty: float = 0.0
    avg_price: float = 0.0
    message: str = ""
    reasons: list[str] = field(default_factory=list)
    gate_checks: dict[str, Any] = field(default_factory=dict)
    risk_audit_id: str = ""
    is_paper: bool = False
    duration_ms: float = 0.0

    @property
    def filled(self) -> bool:
        return self.status == ExecutionStatus.FILLED

    @property
    def notional(self) -> float:
        return self.filled_qty * self.avg_price

    def to_korean(self) -> str:
        tag = "[모의] " if self.is_paper else "[실거래] "
        if self.status == ExecutionStatus.REJECTED_BY_RISK:
            return f"{tag}안전 검사에서 거절되었습니다. " + " ".join(self.reasons[:3])
        if self.status == ExecutionStatus.ERROR and self.stage == "gate":
            return f"{tag}실거래 조건을 충족하지 못했습니다. " + " ".join(self.reasons[:3])
        if self.status == ExecutionStatus.REJECTED_BY_BROKER:
            return f"{tag}브로커가 주문을 거절했습니다. {self.message}"
        if self.status == ExecutionStatus.FILLED:
            return f"{tag}{self.symbol} {self.filled_qty:g}주가 {self.avg_price:,.2f}달러에 체결되었습니다."
        if self.status == ExecutionStatus.PARTIAL:
            return f"{tag}{self.symbol} 일부만 체결되었습니다. {self.filled_qty:g}주."
        if self.status == ExecutionStatus.TIMEOUT:
            return f"{tag}주문 상태 확인이 지연되고 있습니다. 중복 주문하지 마세요."
        return f"{tag}주문 상태는 {self.status.value} 입니다. {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "status": self.status.value,
            "stage": self.stage,
            "symbol": self.symbol,
            "side": self.side,
            "qty": self.qty,
            "order_id": self.order_id,
            "filled_qty": self.filled_qty,
            "avg_price": self.avg_price,
            "notional": round(self.notional, 2),
            "message": self.message,
            "reasons": self.reasons,
            "risk_audit_id": self.risk_audit_id,
            "is_paper": self.is_paper,
            "duration_ms": round(self.duration_ms, 2),
        }


class LiveRunner:
    """실거래 주문 실행기."""

    def __init__(
        self,
        *,
        gate: LiveGate,
        policy: LivePolicy,
        risk: Any,
        alpaca: AlpacaLiveClient,
        poll_timeout_s: float = 20.0,
        poll_interval_s: float = 1.0,
    ):
        self.gate = gate
        self.policy = policy
        self.risk = risk
        self.alpaca = alpaca
        self.poll_timeout_s = poll_timeout_s
        self.poll_interval_s = poll_interval_s

    # ── 1단계: 승인 요청 준비 ────────────────────────────
    def prepare(
        self,
        *,
        symbol: str,
        side: str,
        qty: float,
        positions: dict[str, float] | None = None,
        token_scopes: str = "T",
        token_paper_only: bool = False,
        has_stop_loss: bool = True,
        request_id: str | None = None,
    ) -> tuple[str, str, LiveExecutionResult | None]:
        """승인 전 검사를 수행하고 안내 문구를 돌려준다.

        Returns:
            (request_id, 안내문구, None) — 승인 대기 가능
            (request_id, "", 실패결과)     — 애초에 승인 요구 불가
        """
        rid = request_id or f"live-{uuid.uuid4().hex[:16]}"
        sym = symbol.upper()
        price = self.alpaca.latest_price(sym)
        notional = (price or 0.0) * float(qty)

        if not price:
            return rid, "", LiveExecutionResult(
                request_id=rid, status=ExecutionStatus.ERROR, stage="price",
                symbol=sym, side=side, qty=qty,
                message="시세를 확인할 수 없어 실거래를 진행할 수 없습니다",
                reasons=["시세 확인 실패"], is_paper=self.alpaca.is_paper,
            )

        # 게이트를 승인 '전에' 미리 검사 (승인을 낭비하지 않도록)
        pre = self.gate.check(
            request_id=rid, symbol=sym, side=side, qty=qty, notional=notional,
            positions=positions or {}, token_scopes=token_scopes,
            token_paper_only=token_paper_only, has_stop_loss=has_stop_loss,
            approval_consumed=(True, ""),  # 승인 항목은 잠시 통과 처리
        )
        if not pre.approved:
            return rid, "", LiveExecutionResult(
                request_id=rid, status=ExecutionStatus.ERROR, stage="gate",
                symbol=sym, side=side, qty=qty, reasons=pre.reasons,
                gate_checks=pre.to_dict()["checks"],
                message="실거래 조건 미충족", is_paper=self.alpaca.is_paper,
            )

        _, msg = self.gate.request_approval(
            request_id=rid, symbol=sym, side=side, qty=qty, notional=notional
        )
        return rid, msg, None

    # ── 2단계: 승인 후 실행 ──────────────────────────────
    def execute_approved(
        self,
        *,
        request_id: str,
        symbol: str,
        side: str,
        qty: float,
        user_phrase: str,
        equity: float | None = None,
        positions: dict[str, float] | None = None,
        token_scopes: str = "T",
        token_paper_only: bool = False,
        has_stop_loss: bool = True,
    ) -> LiveExecutionResult:
        started = time.perf_counter()
        sym = symbol.upper()
        P = self.policy

        # ── 승인 확인 ──
        ok, msg = self.gate.approve(request_id, user_phrase)
        if not ok:
            return LiveExecutionResult(
                request_id=request_id, status=ExecutionStatus.ERROR, stage="approval",
                symbol=sym, side=side, qty=qty, message=msg, reasons=[msg],
                is_paper=self.alpaca.is_paper,
            )

        # ── 승인 소비 (내용 일치 확인) ──
        consumed = self.gate.approvals.consume(
            request_id, symbol=sym, side=side, qty=qty
        )

        price = self.alpaca.latest_price(sym)
        notional = (price or 0.0) * float(qty)

        # ── 게이트 재확인 (승인 포함) ──
        decision = self.gate.check(
            request_id=request_id, symbol=sym, side=side, qty=qty, notional=notional,
            positions=positions or {}, token_scopes=token_scopes,
            token_paper_only=token_paper_only, has_stop_loss=has_stop_loss,
            approval_consumed=consumed,
        )
        if not decision.approved:
            return LiveExecutionResult(
                request_id=request_id, status=ExecutionStatus.ERROR, stage="gate",
                symbol=sym, side=side, qty=qty, reasons=decision.reasons,
                gate_checks=decision.to_dict()["checks"],
                message="실거래 게이트 재검사 실패",
                duration_ms=(time.perf_counter() - started) * 1000,
                is_paper=self.alpaca.is_paper,
            )

        # ── Risk Engine (12개 항목, 공통) ──
        try:
            risk_decision = self.risk.evaluate({
                "request_id": request_id, "channel": "voice-live",
                "market": "USStock", "symbol": sym, "side": side, "qty": float(qty),
                "order_type": "market", "price": price, "price_age_ms": 0,
                "positions": positions or {}, "equity": equity,
                "user_approved": True, "token_scopes": token_scopes,
                "token_paper_only": token_paper_only,
                "leverage": 1.0, "has_stop_loss": has_stop_loss,
                "broker_ok": True, "server_ok": True,
            })
        except Exception as exc:
            logger.exception("실거래 Risk Engine 오류")
            return LiveExecutionResult(
                request_id=request_id, status=ExecutionStatus.ERROR, stage="risk",
                symbol=sym, side=side, qty=qty,
                message=f"Risk Engine 오류로 차단: {exc}",
                reasons=[str(exc)], is_paper=self.alpaca.is_paper,
            )

        approved = bool(risk_decision.get("approved")) if isinstance(risk_decision, dict) else False
        if not approved:
            reasons = risk_decision.get("reasons", []) if isinstance(risk_decision, dict) else []
            return LiveExecutionResult(
                request_id=request_id, status=ExecutionStatus.REJECTED_BY_RISK, stage="risk",
                symbol=sym, side=side, qty=qty, reasons=list(reasons),
                risk_audit_id=str(risk_decision.get("audit_id", "")),
                is_paper=self.alpaca.is_paper,
                duration_ms=(time.perf_counter() - started) * 1000,
            )

        # ── 제출 (멱등 키 = request_id) ──
        try:
            res: LiveOrderResult = self.alpaca.submit_market_order(
                symbol=sym, side=side, qty=qty, client_order_id=request_id
            )
        except LiveBrokerError as exc:
            logger.error("실거래 제출 실패: %s", exc)
            return LiveExecutionResult(
                request_id=request_id, status=ExecutionStatus.ERROR, stage="submit",
                symbol=sym, side=side, qty=qty, message=str(exc), reasons=[str(exc)],
                risk_audit_id=str(risk_decision.get("audit_id", "")),
                is_paper=self.alpaca.is_paper,
                duration_ms=(time.perf_counter() - started) * 1000,
            )

        # ── 체결 확정 ──
        final = self._confirm(request_id, res)
        result = LiveExecutionResult(
            request_id=request_id, status=final.status, stage="done",
            symbol=sym, side=side, qty=qty, order_id=final.order_id,
            filled_qty=final.filled_qty, avg_price=final.avg_price,
            message=final.message, risk_audit_id=str(risk_decision.get("audit_id", "")),
            is_paper=self.alpaca.is_paper,
            gate_checks=decision.to_dict()["checks"],
        )
        result.duration_ms = (time.perf_counter() - started) * 1000
        logger.warning(
            "실거래 실행 %s %s %s → %s (filled %s @ %s)",
            sym, side, qty, result.status.value, result.filled_qty, result.avg_price,
        )
        return result

    def _confirm(self, client_order_id: str, first: LiveOrderResult) -> LiveOrderResult:
        """client_order_id 로 재조회해 최종 상태를 확정한다."""
        deadline = time.time() + self.poll_timeout_s
        last = first
        saw_partial = first.status == ExecutionStatus.PARTIAL
        while time.time() < deadline:
            if last.status.terminal:
                return last
            try:
                refreshed = self.alpaca.order_by_client_id(client_order_id)
            except LiveBrokerError as exc:
                logger.warning("실거래 상태 조회 실패: %s", exc)
                refreshed = None
            if refreshed is not None:
                last = refreshed
                if last.status == ExecutionStatus.PARTIAL:
                    saw_partial = True
            time.sleep(self.poll_interval_s)

        if saw_partial or last.status == ExecutionStatus.PARTIAL:
            return last
        if last.status.terminal:
            return last
        last.status = ExecutionStatus.TIMEOUT
        return last
