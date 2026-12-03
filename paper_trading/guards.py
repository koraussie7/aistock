"""PHASE 4 — 주문 안전 검사 (서버 공백 보완).

실측으로 확인한 서버의 공백 (PHASE 4):
  1. paper 주문은 max_order_notional / max_daily_notional 을 **검사하지 않는다**
     (그 로직 `_reserve_live_notional` 은 live 경로 전용이다).
  2. 포지션 초과 매도(oversell)를 **허용한다** (보유 1주에 5주 매도가 filled).
  3. 잘못된 심볼은 서버가 거부하지만, 그 전에 우리가 막으면 불필요한 호출이 줄어든다.

따라서 주문 전에 다음을 **우리가 먼저** 검사한다.
이것은 V1.2 §5 Risk Engine 의 12개 항목 중 paper 단계에서 필요한 부분의 선행 구현이며,
PHASE 5 에서 이 모듈이 독립 Risk Engine 으로 승격된다.

검사 항목 (paper 단계):
  1. 허용 종목 (allowlist)           — 초기: TSLA, NVDA, AAPL
  2. 주문 수량 > 0
  3. 주문 금액 상한 (per-order)
  4. 일일 누적 금액 상한
  5. 포지션 초과 매도 금지
  6. 시세 신선도 (가격 조회 실패 시 차단)
  7. 중복 request_id 금지
  8. 긴급 정지 상태 아님
  9. paper_only 토큰 확인
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_ALLOWLIST = ("TSLA", "NVDA", "AAPL")


@dataclass(frozen=True)
class RiskLimits:
    """paper 단계 위험 한도."""

    allowed_symbols: tuple[str, ...] = DEFAULT_ALLOWLIST
    max_order_notional: float = 5_000.0
    max_daily_notional: float = 20_000.0
    max_position_qty_per_symbol: float = 100.0
    require_price: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed_symbols": list(self.allowed_symbols),
            "max_order_notional": self.max_order_notional,
            "max_daily_notional": self.max_daily_notional,
            "max_position_qty_per_symbol": self.max_position_qty_per_symbol,
            "require_price": self.require_price,
        }


@dataclass
class GuardDecision:
    approved: bool
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    estimated_price: float | None = None
    estimated_notional: float | None = None

    def add(self, name: str, ok: bool, **detail: Any) -> None:
        self.checks[name] = {"ok": ok, **detail}
        if not ok:
            reason = detail.get("reason") or name
            self.reasons.append(str(reason))


class OrderGuards:
    """주문 전 안전 검사기.

    상태(일일 누적, request_id 기록)는 메모리에 보관한다.
    PHASE 5 에서 DB 기반 Risk Engine 으로 이전한다.
    """

    def __init__(
        self,
        limits: RiskLimits | None = None,
        *,
        price_lookup=None,
        position_lookup=None,
        kill_switch_active=None,
    ):
        self.limits = limits or RiskLimits()
        self._price_lookup = price_lookup          # (market, symbol) -> float|None
        self._position_lookup = position_lookup    # () -> dict[symbol, qty]
        self._kill_switch_active = kill_switch_active  # () -> bool
        self._seen_ids: set[str] = set()
        self._daily_used: float = 0.0
        self._daily_date: str = ""
        self._lock = threading.Lock()

    # ── 일일 누적 ─────────────────────────────────────────
    def _today(self) -> str:
        return time.strftime("%Y-%m-%d")

    def _roll_day(self) -> None:
        today = self._today()
        if today != self._daily_date:
            self._daily_date = today
            self._daily_used = 0.0

    def daily_used(self) -> float:
        with self._lock:
            self._roll_day()
            return self._daily_used

    def record_fill(self, notional: float) -> None:
        """체결된 주문 금액을 일일 누적에 반영한다."""
        with self._lock:
            self._roll_day()
            self._daily_used += max(0.0, float(notional))

    def reset_daily(self) -> None:
        with self._lock:
            self._daily_date = self._today()
            self._daily_used = 0.0

    # ── 메인 검사 ─────────────────────────────────────────
    def evaluate(
        self,
        *,
        request_id: str,
        market: str,
        symbol: str,
        side: str,
        qty: float,
        order_type: str = "market",
        price: float | None = None,
        paper_only_confirmed: bool = True,
    ) -> GuardDecision:
        d = GuardDecision(approved=True)
        L = self.limits
        side = side.lower()

        # 1. paper_only 토큰
        d.add(
            "paper_only_token",
            paper_only_confirmed,
            reason=None if paper_only_confirmed else "paper_only 토큰이 아닙니다",
        )

        # 2. 긴급 정지
        ks = bool(self._kill_switch_active and self._kill_switch_active())
        d.add("kill_switch", not ks, reason="긴급 정지 상태입니다" if ks else None)

        # 3. 중복 request_id
        with self._lock:
            dup = request_id in self._seen_ids
        d.add("duplicate_request", not dup, reason="중복 요청입니다" if dup else None)

        # 4. 종목 허용 목록
        allowed = symbol.upper() in {s.upper() for s in L.allowed_symbols}
        d.add("symbol_allowlist", allowed, symbol=symbol,
              reason=None if allowed else f"{symbol} 은(는) 허용 종목이 아닙니다")

        # 5. 수량
        qty_ok = float(qty) > 0
        d.add("qty_positive", qty_ok, qty=qty,
              reason=None if qty_ok else "수량은 0보다 커야 합니다")

        # 6. 가격 확보
        est_price = price
        if est_price is None and self._price_lookup is not None:
            try:
                est_price = self._price_lookup(market, symbol)
            except Exception:  # noqa: BLE001 - 시세 조회 실패는 차단 사유
                est_price = None
        price_ok = est_price is not None and float(est_price) > 0
        if L.require_price:
            d.add("price_available", price_ok,
                  price=est_price,
                  reason=None if price_ok else "시세를 확인할 수 없습니다")
        d.estimated_price = float(est_price) if price_ok else None

        # 7. 주문 금액 상한
        if price_ok and qty_ok:
            notional = float(est_price) * float(qty)
            d.estimated_notional = notional
            under = notional <= L.max_order_notional
            d.add("order_notional_cap", under, notional=round(notional, 2),
                  limit=L.max_order_notional,
                  reason=None if under else
                  f"주문 금액 {notional:,.0f}달러가 1회 한도 {L.max_order_notional:,.0f}달러를 넘습니다")
            # 8. 일일 누적 상한
            used = self.daily_used()
            daily_ok = (used + notional) <= L.max_daily_notional
            d.add("daily_notional_cap", daily_ok,
                  used_today=round(used, 2), limit=L.max_daily_notional,
                  reason=None if daily_ok else
                  f"일일 누적 {used + notional:,.0f}달러가 한도 {L.max_daily_notional:,.0f}달러를 넘습니다")
        else:
            d.add("order_notional_cap", False, reason="금액을 계산할 수 없습니다")
            d.add("daily_notional_cap", False, reason="금액을 계산할 수 없습니다")

        # 9. 포지션 초과 매도
        if side == "sell":
            positions = {}
            if self._position_lookup is not None:
                try:
                    positions = self._position_lookup() or {}
                except Exception:  # noqa: BLE001
                    positions = {}
            held = float(positions.get(symbol.upper(), positions.get(symbol, 0)) or 0)
            sell_ok = held >= float(qty)
            d.add("no_oversell", sell_ok, held=held, qty=qty,
                  reason=None if sell_ok else
                  f"보유 {held:g}주보다 많은 {qty:g}주를 매도할 수 없습니다")
        else:
            # 10. 종목당 최대 보유 수량
            positions = {}
            if self._position_lookup is not None:
                try:
                    positions = self._position_lookup() or {}
                except Exception:  # noqa: BLE001
                    positions = {}
            held = float(positions.get(symbol.upper(), positions.get(symbol, 0)) or 0)
            cap_ok = (held + float(qty)) <= L.max_position_qty_per_symbol
            d.add("position_qty_cap", cap_ok, held=held, qty=qty,
                  limit=L.max_position_qty_per_symbol,
                  reason=None if cap_ok else
                  f"보유 {held + float(qty):g}주가 종목 한도 {L.max_position_qty_per_symbol:g}주를 넘습니다")

        d.approved = all(c["ok"] for c in d.checks.values())
        if d.approved:
            with self._lock:
                self._seen_ids.add(request_id)
        logger.info(
            "guard %s %s %s x%s -> %s %s",
            market, symbol, side, qty,
            "APPROVED" if d.approved else "REJECTED",
            "" if d.approved else d.reasons,
        )
        return d

    def to_dict(self) -> dict[str, Any]:
        return {
            "limits": self.limits.to_dict(),
            "daily_used": round(self.daily_used(), 2),
            "tracked_requests": len(self._seen_ids),
        }
