"""PHASE 9 — 자동매매 실행 엔진.

안전 원칙 (모두 테스트로 고정)
  1. 주문 **직전마다** 7조건 + Risk Engine + 실거래 게이트를 재평가한다.
  2. 조건이 하나라도 깨지면 **즉시 정지**한다 (HALTED). 자동 재개 없음.
  3. 정지 후에는 사용자가 명시적으로 재시작해야 한다.
  4. 시장 데이터/브로커/손실/긴급정지 어느 것이든 실패 시 주문하지 않는다.
  5. 주문 사이에도 모니터링 틱에서 조건을 검사해 선제적으로 멈춘다.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from ..status import ExecutionStatus
from .guard import AutoTradeGuard, AutoTradeVerdict
from .mandate import StrategyMandate

logger = logging.getLogger(__name__)


class AutoTradeState(str, Enum):
    IDLE = "idle"          # 시작 전
    RUNNING = "running"    # 조건 만족 중
    HALTED = "halted"      # 조건 위반으로 정지 (사용자 재시작 필요)
    STOPPED = "stopped"    # 사용자가 중지


@dataclass
class AutoTradeEvent:
    ts: float
    kind: str          # start | order | halt | stop | tick | error
    message: str
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"ts": self.ts, "kind": self.kind, "message": self.message, "detail": self.detail}


@dataclass
class AutoTradeResult:
    """자동매매 1회 실행 시도 결과."""

    attempted: bool
    executed: bool
    symbol: str
    side: str
    qty: float
    reason: str = ""
    blocked_by: str = ""
    status: ExecutionStatus | None = None
    order_id: str = ""
    filled_qty: float = 0.0
    avg_price: float = 0.0

    def to_korean(self) -> str:
        if not self.attempted:
            return f"자동매매 중단: {self.reason}"
        if not self.executed:
            return f"자동매매 주문 미실행: {self.reason}"
        return (
            f"[자동매매] {self.symbol} {self.filled_qty:g}주 "
            f"{'매수' if self.side=='buy' else '매도'} 체결 "
            f"{self.avg_price:,.2f}달러."
        )


class AutoTradeEngine:
    """사용자 위임 범위 안에서만 동작하는 자동매매 엔진."""

    def __init__(
        self,
        guard: AutoTradeGuard,
        *,
        mandate: StrategyMandate,
        risk: Any,
        executor: Callable[..., Any] | None = None,
        price_lookup: Callable[[str], float | None] | None = None,
        position_lookup: Callable[[], dict[str, float]] | None = None,
        equity_lookup: Callable[[], float | None] | None = None,
    ):
        self.guard = guard
        self.mandate = mandate
        self.risk = risk
        self._executor = executor
        self._price = price_lookup or (lambda s: None)
        self._positions = position_lookup or (lambda: {})
        self._equity = equity_lookup or (lambda: None)

        self._state = AutoTradeState.IDLE
        self._events: list[AutoTradeEvent] = []
        self._lock = threading.RLock()
        self._last_verdict: AutoTradeVerdict | None = None

    # ── 상태 ─────────────────────────────────────────────
    @property
    def state(self) -> AutoTradeState:
        with self._lock:
            return self._state

    def _set_state(self, s: AutoTradeState, message: str, **detail: Any) -> None:
        with self._lock:
            prev = self._state
            self._state = s
        self._log(s.value, message, **detail)
        logger.warning("자동매매 상태 %s → %s (%s)", prev.value, s.value, message)

    def _log(self, kind: str, message: str, **detail: Any) -> None:
        with self._lock:
            self._events.append(AutoTradeEvent(time.time(), kind, message, detail))
            if len(self._events) > 500:
                del self._events[:250]

    def events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return [e.to_dict() for e in self._events[-limit:]]

    # ── 시작 / 중지 ──────────────────────────────────────
    def start(self) -> tuple[bool, str]:
        """자동매매를 시작한다. 위임이 유효하지 않으면 시작하지 않는다."""
        errors = self.mandate.validation_errors()
        if errors:
            msg = "자동매매를 시작할 수 없습니다: " + "; ".join(errors[:3])
            self._log("start_denied", msg)
            return False, msg

        # 시작 전에도 7조건 사전 확인 (가격 조회 없이 가능한 항목)
        snap = self.guard.daily_snapshot()
        if self.guard.daily_loss_limit > 0 and snap["realized_pnl"] <= -abs(
            self.guard.daily_loss_limit
        ):
            msg = "일일 손실 한도에 도달해 자동매매를 시작할 수 없습니다"
            self._set_state(AutoTradeState.HALTED, msg)
            return False, msg

        self._set_state(AutoTradeState.RUNNING, "자동매매 시작",
                        strategy=self.mandate.strategy_id)
        return True, "자동매매를 시작했습니다"

    def stop(self, *, reason: str = "사용자 요청") -> None:
        """사용자 즉시 중단."""
        self._set_state(AutoTradeState.STOPPED, f"자동매매 중지: {reason}")

    def halt(self, *, reason: str) -> None:
        """조건 위반으로 정지 (자동 재개 없음)."""
        self._set_state(AutoTradeState.HALTED, f"자동매매 정지: {reason}")

    def resume(self, *, user_confirmed: bool = False) -> tuple[bool, str]:
        """정지된 자동매매를 **사용자 확인 후에만** 재개한다."""
        if self._state != AutoTradeState.HALTED:
            return False, f"현재 상태({self._state.value})에서는 재개할 대상이 없습니다"
        if not user_confirmed:
            return False, "정지된 자동매매는 사용자가 직접 확인해야 재개할 수 있습니다"
        errors = self.mandate.validation_errors()
        if errors:
            return False, "재개할 수 없습니다: " + "; ".join(errors[:2])
        self._set_state(AutoTradeState.RUNNING, "사용자 확인 후 자동매매 재개")
        return True, "자동매매를 재개했습니다"

    # ── 모니터링 틱 (주문 없이 조건 검사) ─────────────────
    def tick(self) -> AutoTradeVerdict:
        """주기적으로 조건을 검사한다. 위반 시 선제적으로 정지."""
        sym = self.mandate.symbols[0] if self.mandate.symbols else ""
        price = self._price(sym) if sym else None
        verdict = self.guard.evaluate(
            symbol=sym, side="buy", qty=0, price=price,
            risk_decision={"approved": True, "reasons": []},
        )
        self._last_verdict = verdict
        if self._state == AutoTradeState.RUNNING and not verdict.approved:
            self.halt(reason=verdict.reasons[0] if verdict.reasons else verdict.summary_ko())
        return verdict

    # ── 1회 실행 ─────────────────────────────────────────
    def execute_once(
        self, *, symbol: str, side: str, qty: float, has_stop_loss: bool = True
    ) -> AutoTradeResult:
        """자동매매 주문 1회를 시도한다.

        순서: 상태 확인 → Risk Engine → 7조건 → 실행
        어느 하나라도 실패하면 주문하지 않는다.
        """
        sym = symbol.upper()

        with self._lock:
            state = self._state

        if state != AutoTradeState.RUNNING:
            return AutoTradeResult(
                attempted=False, executed=False, symbol=sym, side=side, qty=qty,
                reason=f"자동매매가 실행 중이 아닙니다 ({state.value})",
                blocked_by="state",
            )

        price = self._price(sym)
        positions = self._positions()
        equity = self._equity()

        # ── Risk Engine ──
        risk_decision: dict[str, Any] | None = None
        try:
            raw = self.risk.evaluate({
                "request_id": f"auto-{int(time.time()*1000)}",
                "channel": "voice-live",
                "market": "USStock", "symbol": sym, "side": side, "qty": float(qty),
                "order_type": "market", "price": price,
                "price_age_ms": 0 if price else None,
                "positions": positions, "equity": equity,
                "user_approved": True, "token_scopes": "T", "token_paper_only": False,
                "leverage": 1.0, "has_stop_loss": has_stop_loss,
                "broker_ok": True, "server_ok": True,
            })
            risk_decision = raw if isinstance(raw, dict) else {
                "approved": bool(getattr(raw, "approved", False)),
                "reasons": list(getattr(raw, "reasons", [])),
            }
        except Exception as exc:  # noqa: BLE001
            logger.exception("자동매매 Risk Engine 오류")
            self.halt(reason="Risk Engine 오류")
            return AutoTradeResult(
                attempted=True, executed=False, symbol=sym, side=side, qty=qty,
                reason=f"Risk Engine 오류: {exc}", blocked_by="risk_error",
            )

        # ── 7조건 ──
        verdict = self.guard.evaluate(
            symbol=sym, side=side, qty=qty, price=price,
            positions=positions, equity=equity,
            has_stop_loss=has_stop_loss, risk_decision=risk_decision,
        )
        self._last_verdict = verdict

        if not verdict.approved:
            # 조건 위반은 자동매매 정지 사유다.
            self.halt(reason=verdict.reasons[0] if verdict.reasons else "조건 위반")
            return AutoTradeResult(
                attempted=True, executed=False, symbol=sym, side=side, qty=qty,
                reason=verdict.reasons[0] if verdict.reasons else "조건 미충족",
                blocked_by=verdict.blocked_by,
            )

        # ── 실행 ──
        if self._executor is None:
            self.halt(reason="실행기가 구성되지 않았습니다")
            return AutoTradeResult(
                attempted=True, executed=False, symbol=sym, side=side, qty=qty,
                reason="실행기가 구성되지 않았습니다", blocked_by="executor",
            )

        try:
            result = self._executor(symbol=sym, side=side, qty=qty, price=price)
        except Exception as exc:  # noqa: BLE001
            logger.exception("자동매매 실행 오류")
            self.halt(reason=f"실행 오류: {exc}")
            return AutoTradeResult(
                attempted=True, executed=False, symbol=sym, side=side, qty=qty,
                reason=f"실행 오류: {exc}", blocked_by="executor",
            )

        status = getattr(result, "status", None)
        filled_qty = float(getattr(result, "filled_qty", 0) or 0)
        avg_price = float(getattr(result, "avg_price", 0) or 0)
        order_id = str(getattr(result, "order_id", "") or "")

        self.guard.record_order(filled_qty * avg_price)
        self._log("order", f"{sym} {side} {qty:g}", status=str(status),
                  order_id=order_id, filled=filled_qty)

        # 실행 실패도 정지 사유로 볼 수 있다 (연속 실패 방지)
        if status in (ExecutionStatus.ERROR, ExecutionStatus.REJECTED_BY_BROKER):
            self.halt(reason=f"주문 실패: {status.value}")

        return AutoTradeResult(
            attempted=True, executed=True, symbol=sym, side=side, qty=qty,
            status=status, order_id=order_id, filled_qty=filled_qty, avg_price=avg_price,
        )

    # ── 요약 ─────────────────────────────────────────────
    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._state.value
        return {
            "state": state,
            "strategy": self.mandate.to_dict(),
            "daily": self.guard.daily_snapshot(),
            "last_verdict": self._last_verdict.to_dict() if self._last_verdict else None,
        }
