"""PHASE 7 — Execution Engine.

V1.2 §5 주문 흐름:
  AI 주문 제안 → 주문 정보 검증 → Risk Engine 전체 검사
  → 사용자 승인 → Execution Engine → QuantDinger / Broker

이 모듈은 **마지막 두 단계**만 담당한다:
  - Risk Engine 을 호출하고 approved=True 인 경우에만 브로커에 전달한다.
  - 실행 결과를 정규화하고 감사 가능한 형태로 반환한다.

우회 금지:
  브로커를 호출하는 유일한 공개 메서드는 execute() 이며,
  그것은 항상 risk.evaluate() 를 먼저 수행한다.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from .broker import BrokerExecutionError, BrokerOrderResult, QuantDingerBroker
from .status import ExecutionStatus

logger = logging.getLogger(__name__)


class RiskEvaluator(Protocol):
    """Risk Engine 최소 계약 (engine.RiskEngine 또는 HTTP 클라이언트)."""

    def evaluate(self, ctx: Any) -> Any: ...


class RiskHttpClient:
    """Risk Engine HTTP 클라이언트 (독립 서비스용)."""

    def __init__(self, base_url: str, token: str = "", *, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout

    def evaluate(self, payload: dict[str, Any]) -> dict[str, Any]:
        import httpx

        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["X-Risk-Token"] = self._token
        with httpx.Client(timeout=self._timeout) as c:
            r = c.post(f"{self.base_url}/evaluate", json=payload, headers=headers)
        if r.status_code >= 400:
            # Risk Engine 장애 = 주문 금지 (fail-closed)
            raise RuntimeError(f"Risk Engine 오류 {r.status_code}: {r.text[:200]}")
        return r.json()


@dataclass
class ExecutionResult:
    """주문 실행의 최종 결과 (감사 가능)."""

    request_id: str
    approved: bool
    status: ExecutionStatus
    symbol: str
    side: str
    qty: float
    order_id: str = ""
    filled_qty: float = 0.0
    avg_price: float = 0.0
    message: str = ""
    risk_reasons: list[str] = field(default_factory=list)
    risk_audit_id: str = ""
    paper: bool = True
    duration_ms: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def filled(self) -> bool:
        return self.status == ExecutionStatus.FILLED

    @property
    def notional(self) -> float:
        return float(self.filled_qty) * float(self.avg_price)

    def to_korean(self) -> str:
        tag = "[모의] " if self.paper else "[실거래] "
        if self.status == ExecutionStatus.REJECTED_BY_RISK:
            return (
                f"{tag}주문이 안전 검사에서 거절되었습니다. "
                + " ".join(self.risk_reasons[:3])
            )
        if self.status == ExecutionStatus.REJECTED_BY_BROKER:
            return f"{tag}브로커가 주문을 거절했습니다. 사유는 {self.message or '알 수 없음'} 입니다."
        if self.status == ExecutionStatus.FILLED:
            return (
                f"{tag}{self.symbol} {self.filled_qty:g}주가 "
                f"{self.avg_price:,.2f}달러에 체결되었습니다."
            )
        if self.status == ExecutionStatus.PARTIAL:
            return (
                f"{tag}{self.symbol} 주문이 일부만 체결되었습니다. "
                f"{self.filled_qty:g}주 / {self.qty:g}주."
            )
        if self.status == ExecutionStatus.TIMEOUT:
            return f"{tag}주문 상태 확인이 시간 초과되었습니다. 중복 주문하지 마세요."
        return f"{tag}주문 상태는 {self.status.value} 입니다."

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "approved": self.approved,
            "status": self.status.value,
            "symbol": self.symbol,
            "side": self.side,
            "qty": self.qty,
            "order_id": self.order_id,
            "filled_qty": self.filled_qty,
            "avg_price": self.avg_price,
            "notional": round(self.notional, 2),
            "message": self.message,
            "risk_reasons": self.risk_reasons,
            "risk_audit_id": self.risk_audit_id,
            "paper": self.paper,
            "duration_ms": round(self.duration_ms, 2),
        }


class ExecutionEngine:
    """승인된 주문만 브로커에 전달하는 실행 엔진."""

    def __init__(
        self,
        risk: RiskEvaluator,
        broker: QuantDingerBroker,
        *,
        poll_timeout_s: float = 20.0,
        poll_interval_s: float = 1.0,
    ):
        self.risk = risk
        self.broker = broker
        self.poll_timeout_s = poll_timeout_s
        self.poll_interval_s = poll_interval_s

    # ── 유일한 주문 진입점 ────────────────────────────────
    def execute(
        self,
        *,
        channel: str,
        market: str,
        symbol: str,
        side: str,
        qty: float,
        order_type: str = "market",
        limit_price: float | None = None,
        user_id: str = "",
        positions: dict[str, float] | None = None,
        equity: float | None = None,
        user_approved: bool = True,
        token_scopes: str = "R,W,B,T",
        token_paper_only: bool = True,
        request_id: str | None = None,
    ) -> ExecutionResult:
        started = time.perf_counter()
        rid = request_id or f"exec-{uuid.uuid4().hex[:16]}"
        positions = positions or {}

        # 가격 확보 (Risk Engine 신선도 검사용)
        price = None if order_type == "limit" and limit_price else self.broker.get_price(
            market, symbol
        )

        risk_payload = {
            "request_id": rid,
            "channel": channel,
            "user_id": user_id,
            "market": market,
            "symbol": symbol.upper(),
            "side": side.lower(),
            "qty": float(qty),
            "order_type": order_type,
            "limit_price": limit_price,
            "price": price if price is not None else limit_price,
            "price_age_ms": 0 if price is not None else None,
            "positions": positions,
            "equity": equity,
            "user_approved": user_approved,
            "token_scopes": token_scopes,
            "token_paper_only": token_paper_only,
            "broker_ok": True,
            "server_ok": True,
        }

        # ── 1. Risk Engine (필수, 우회 불가) ──
        try:
            decision = self.risk.evaluate(risk_payload)
        except Exception as exc:
            logger.exception("Risk Engine 호출 실패 — 주문 차단")
            return ExecutionResult(
                request_id=rid, approved=False, status=ExecutionStatus.ERROR,
                symbol=symbol.upper(), side=side, qty=float(qty),
                message=f"Risk Engine 오류로 주문을 차단했습니다: {exc}",
                duration_ms=(time.perf_counter() - started) * 1000,
            )

        approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(
            getattr(decision, "approved", False)
        )
        reasons = (
            decision.get("reasons", []) if isinstance(decision, dict)
            else getattr(decision, "reasons", [])
        )
        audit_id = (
            decision.get("audit_id", "") if isinstance(decision, dict)
            else getattr(decision, "audit_id", "")
        )

        if not approved:
            logger.warning("주문 거부 (risk): %s %s %s → %s", symbol, side, qty, reasons)
            return ExecutionResult(
                request_id=rid, approved=False,
                status=ExecutionStatus.REJECTED_BY_RISK,
                symbol=symbol.upper(), side=side, qty=float(qty),
                risk_reasons=list(reasons), risk_audit_id=str(audit_id),
                duration_ms=(time.perf_counter() - started) * 1000,
            )

        # ── 2. 브로커 전달 ──
        if channel != "voice-paper" and channel != "dashboard":
            # 실거래는 PHASE 8 에서 전략 신호 경로로 구현한다.
            return ExecutionResult(
                request_id=rid, approved=True, status=ExecutionStatus.ERROR,
                symbol=symbol.upper(), side=side, qty=float(qty),
                message="실거래 실행 경로는 아직 활성화되지 않았습니다 (PHASE 8)",
                risk_audit_id=str(audit_id),
                duration_ms=(time.perf_counter() - started) * 1000,
            )

        try:
            res: BrokerOrderResult = self.broker.submit_paper_order(
                market=market, symbol=symbol, side=side, qty=qty,
                order_type=order_type, limit_price=limit_price,
                idempotency_key=rid,
            )
        except BrokerExecutionError as exc:
            logger.error("브로커 제출 실패: %s", exc)
            return ExecutionResult(
                request_id=rid, approved=True, status=ExecutionStatus.ERROR,
                symbol=symbol.upper(), side=side, qty=float(qty),
                message=str(exc), risk_audit_id=str(audit_id),
                duration_ms=(time.perf_counter() - started) * 1000,
            )

        result = ExecutionResult(
            request_id=rid,
            approved=True,
            status=res.status,
            symbol=symbol.upper(),
            side=side,
            qty=float(qty),
            order_id=res.order_id,
            filled_qty=res.filled_qty,
            avg_price=res.avg_price,
            message=res.message,
            risk_audit_id=str(audit_id),
            paper=res.paper,
            raw=res.raw,
        )

        # ── 3. 체결 검증 (제출 응답만 믿지 않는다) ──
        if res.order_id and not res.status.terminal:
            verified = self.verify_fill(res.order_id)
            if verified is not None:
                result.status = verified.status
                result.filled_qty = verified.filled_qty
                result.avg_price = verified.avg_price
                result.message = verified.message or result.message

        result.duration_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "실행 완료 %s %s %s → %s (filled %s @ %s, %.0fms)",
            symbol, side, qty, result.status.value,
            result.filled_qty, result.avg_price, result.duration_ms,
        )
        return result

    # ── 체결 확인 ────────────────────────────────────────
    def verify_fill(self, order_id: str) -> BrokerOrderResult | None:
        """주문 상태를 폴링해 체결을 확인한다.

        제출 응답과 재조회 결과가 다를 수 있으므로 이 단계가 필요하다.

        부분 체결(PARTIAL)은 terminal 이 아니지만 **유효한 결과**다.
        따라서:
          - FILLED/REJECTED/CANCELLED 등 terminal → 즉시 반환
          - PARTIAL → 계속 폴링하되, 타임아웃 시 PARTIAL 그대로 반환
            (부분 체결을 TIMEOUT 으로 덮으면 실제 체결 수량을 잃는다)
          - 그 외 → 타임아웃 시 TIMEOUT
        """
        deadline = time.time() + self.poll_timeout_s
        last: BrokerOrderResult | None = None
        saw_partial = False

        while time.time() < deadline:
            try:
                last = self.broker.get_order(order_id)
            except BrokerExecutionError as exc:
                logger.warning("체결 조회 실패: %s", exc)
                last = None

            if last is not None:
                if last.status.terminal:
                    return last
                if last.status == ExecutionStatus.PARTIAL:
                    saw_partial = True
            time.sleep(self.poll_interval_s)

        if last is None:
            return BrokerOrderResult(
                success=False, order_id=order_id, status=ExecutionStatus.TIMEOUT,
                message="주문 상태를 확인하지 못했습니다",
            )
        if saw_partial or last.status == ExecutionStatus.PARTIAL:
            # 부분 체결 사실은 유지한다.
            return last
        last.status = ExecutionStatus.TIMEOUT
        return last
