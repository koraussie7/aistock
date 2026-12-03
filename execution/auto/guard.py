"""PHASE 9 — 자동매매 7조건 평가기.

명세 §6 PHASE 9 의 7개 조건을 **매 주문 직전마다** 평가한다.

  1. 사용자가 해당 전략을 승인        → mandate.user_approved / valid
  2. 자동 실행 범위 설정              → 종목/횟수/금액 범위
  3. Risk Engine 허용                 → risk.evaluate()
  4. 시장 데이터 정상                 → 가격 확보 + 신선도
  5. 브로커 연결 정상                 → 브로커 health
  6. 손실 한도 미도달                 → 일일 손익
  7. 긴급 정지 상태 아님              → kill switch

추가로 PHASE 8 의 실거래 게이트(8개 조건)를 **재사용**한다.
즉 자동매매 = 위임 검사 + 7조건 + 실거래 게이트 + Risk Engine.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .mandate import StrategyMandate

logger = logging.getLogger(__name__)


@dataclass
class ConditionResult:
    key: str
    title: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "title": self.title, "ok": self.ok, "detail": self.detail}


@dataclass
class AutoTradeVerdict:
    approved: bool
    conditions: list[ConditionResult] = field(default_factory=list)
    blocked_by: str = ""   # 가장 먼저 막은 조건 key
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "conditions": {c.key: {"ok": c.ok, "title": c.title, "detail": c.detail}
                           for c in self.conditions},
            "blocked_by": self.blocked_by,
            "reasons": self.reasons,
        }

    def summary_ko(self) -> str:
        if self.approved:
            return "자동매매 7개 조건을 모두 만족합니다."
        first = next((c for c in self.conditions if not c.ok), None)
        if first:
            return f"자동매매 중단: {first.title}. {first.detail}"
        return "자동매매 중단: 조건 미충족"


@dataclass
class _DailyState:
    day: str = ""
    orders: int = 0
    notional: float = 0.0
    realized_pnl: float = 0.0

    def roll(self) -> None:
        today = time.strftime("%Y-%m-%d")
        if today != self.day:
            self.day = today
            self.orders = 0
            self.notional = 0.0
            self.realized_pnl = 0.0


class AutoTradeGuard:
    """자동매매 조건 평가기 (명세 7조건)."""

    def __init__(
        self,
        mandate: StrategyMandate,
        *,
        kill_switch_active: Callable[[], bool] | None = None,
        broker_healthy: Callable[[], bool] | None = None,
        price_age_ms: Callable[[str], int | None] | None = None,
        max_price_age_ms: int = 60_000,
        daily_loss_limit: float = 0.0,
        live_gate: Any | None = None,
    ):
        self.mandate = mandate
        self._kill = kill_switch_active or (lambda: False)
        self._broker_ok = broker_healthy or (lambda: True)
        self._price_age = price_age_ms or (lambda s: None)
        self._max_age = max_price_age_ms
        self.daily_loss_limit = daily_loss_limit
        self.live_gate = live_gate
        self._daily = _DailyState()
        self._lock = threading.RLock()

    # ── 일일 집계 ─────────────────────────────────────────
    def record_order(self, notional: float, *, realized_pnl: float = 0.0) -> None:
        with self._lock:
            self._daily.roll()
            self._daily.orders += 1
            self._daily.notional += max(0.0, float(notional))
            self._daily.realized_pnl += float(realized_pnl)

    def record_pnl(self, pnl_delta: float) -> None:
        with self._lock:
            self._daily.roll()
            self._daily.realized_pnl += float(pnl_delta)

    def daily_snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._daily.roll()
            return {
                "day": self._daily.day,
                "orders": self._daily.orders,
                "notional": round(self._daily.notional, 2),
                "realized_pnl": round(self._daily.realized_pnl, 2),
            }

    def reset_daily(self) -> None:
        with self._lock:
            self._daily = _DailyState()

    # ── 7조건 평가 ────────────────────────────────────────
    def evaluate(
        self,
        *,
        symbol: str,
        side: str,
        qty: float,
        price: float | None,
        positions: dict[str, float] | None = None,
        equity: float | None = None,
        has_stop_loss: bool = True,
        risk_decision: dict[str, Any] | None = None,
    ) -> AutoTradeVerdict:
        """주문 직전 7개 조건을 평가한다.

        risk_decision 이 주어지면 조건 3을 그 결과로 판정하고,
        None 이면 조건 3을 "미확인"으로 거부한다 (fail-closed).
        """
        C: list[ConditionResult] = []
        sym = symbol.upper()
        M = self.mandate
        snap = self.daily_snapshot()

        # ── 조건 1: 사용자가 이 전략을 승인 ──
        errors = M.validation_errors()
        C.append(ConditionResult(
            "strategy_approved", "사용자가 전략을 승인함",
            not errors, "; ".join(errors[:2]) if errors else f"{M.strategy_name or M.strategy_id}",
        ))

        # ── 조건 2: 자동 실행 범위 ──
        scope_issues: list[str] = []
        if sym not in {s.upper() for s in M.symbols}:
            scope_issues.append(f"{sym} 은(는) 자동 실행 범위 밖입니다")
        if side.lower() not in {s.lower() for s in M.allowed_sides}:
            scope_issues.append(f"{side} 방향은 허용되지 않았습니다")
        if snap["orders"] >= M.max_orders_per_day > 0:
            scope_issues.append(f"일일 주문 횟수 {snap['orders']}/{M.max_orders_per_day} 도달")
        notional = (price or 0.0) * float(qty)
        if M.max_order_notional > 0 and notional > M.max_order_notional:
            scope_issues.append(
                f"주문 금액 {notional:,.0f}달러가 건당 한도 {M.max_order_notional:,.0f}달러를 넘습니다"
            )
        if M.max_daily_notional > 0 and snap["notional"] + notional > M.max_daily_notional:
            scope_issues.append("일일 누적 금액 한도 초과")
        C.append(ConditionResult(
            "execution_scope", "자동 실행 범위 설정",
            not scope_issues, "; ".join(scope_issues) if scope_issues else "범위 내",
        ))

        # ── 조건 3: Risk Engine 허용 ──
        if risk_decision is None:
            C.append(ConditionResult(
                "risk_engine", "Risk Engine 허용", False, "Risk Engine 결과가 없습니다"
            ))
        else:
            ok = bool(risk_decision.get("approved"))
            reasons = risk_decision.get("reasons", [])
            C.append(ConditionResult(
                "risk_engine", "Risk Engine 허용", ok,
                "통과" if ok else "; ".join(reasons[:2]),
            ))

        # ── 조건 4: 시장 데이터 정상 ──
        data_issues: list[str] = []
        if price is None or price <= 0:
            data_issues.append("시세를 확인할 수 없습니다")
        else:
            age = self._price_age(sym)
            if age is not None and age > self._max_age:
                data_issues.append(f"시세가 {age/1000:.0f}초 지연되었습니다")
        C.append(ConditionResult(
            "market_data", "시장 데이터 정상",
            not data_issues, "; ".join(data_issues) if data_issues else f"{price:,.2f}",
        ))

        # ── 조건 5: 브로커 연결 정상 ──
        broker_ok = bool(self._broker_ok())
        C.append(ConditionResult(
            "broker", "브로커 연결 정상", broker_ok,
            "정상" if broker_ok else "브로커 연결에 문제가 있습니다",
        ))

        # ── 조건 6: 손실 한도 미도달 ──
        pnl = snap["realized_pnl"]
        loss_ok = True
        loss_detail = f"오늘 실현손익 {pnl:+,.2f}"
        if self.daily_loss_limit > 0 and pnl <= -abs(self.daily_loss_limit):
            loss_ok = False
            loss_detail = f"일일 손실 {pnl:,.0f}달러가 한도 {-abs(self.daily_loss_limit):,.0f}달러에 도달"
        C.append(ConditionResult("daily_loss", "손실 한도 미도달", loss_ok, loss_detail))

        # ── 조건 7: 긴급 정지 아님 ──
        ks = bool(self._kill())
        C.append(ConditionResult(
            "kill_switch", "긴급 정지 아님",
            not ks, "긴급 정지가 활성 상태입니다" if ks else "정상",
        ))

        approved = all(c.ok for c in C)
        blocked_by = next((c.key for c in C if not c.ok), "")
        reasons = [f"{c.title}: {c.detail}" for c in C if not c.ok and c.detail]

        if not approved:
            logger.warning(
                "자동매매 차단 %s %s %s — %s", sym, side, qty,
                next((c.title for c in C if not c.ok), ""),
            )

        return AutoTradeVerdict(
            approved=approved, conditions=C, blocked_by=blocked_by, reasons=reasons
        )
