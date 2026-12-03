"""PHASE 4 — 주문 이력에서 포지션/잔고를 파생 계산한다.

왜 필요한가 (실측 발견):
  QuantDinger 의 paper 주문(qd_agent_paper_orders)과 포지션(qd_user_positions)은
  **서로 분리된 저장소**다. paper 주문을 넣어도 포지션 테이블은 갱신되지 않는다.
  (이것은 "모의매매와 실거래 상태를 명확히 구분"하는 명세 요구와 일치한다.)

따라서 우리는 paper 주문 이력으로부터 보유 수량과 평균단가, 실현손익을 계산한다.
이 계산이 곧 초과 매도 검사(position_lookup)의 근거가 된다.

계산 규칙:
  - buy : qty 누적, 평균단가 갱신, commission 차감
  - sell: 실현손익 = (체결가 - 평균단가) * qty - commission
  - 포지션이 0 이 되면 평균단가 초기화
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class Position:
    symbol: str
    market: str
    qty: float = 0.0
    avg_price: float = 0.0
    realized_pnl: float = 0.0
    fees: float = 0.0

    @property
    def is_open(self) -> bool:
        return abs(self.qty) > 1e-9

    def market_value(self, price: float | None) -> float:
        return self.qty * (price if price and price > 0 else self.avg_price)


@dataclass
class LedgerSummary:
    positions: dict[str, Position] = field(default_factory=dict)
    realized_pnl: float = 0.0
    total_fees: float = 0.0
    trade_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "positions": {
                s: {
                    "symbol": p.symbol,
                    "market": p.market,
                    "qty": p.qty,
                    "avg_price": round(p.avg_price, 4),
                    "realized_pnl": round(p.realized_pnl, 2),
                }
                for s, p in self.positions.items()
                if p.is_open
            },
            "realized_pnl": round(self.realized_pnl, 2),
            "total_fees": round(self.total_fees, 2),
            "trade_count": self.trade_count,
        }


class PaperLedger:
    """paper 주문 이력 → 포지션/손익."""

    def __init__(self) -> None:
        self._positions: dict[str, Position] = {}
        self._realized: float = 0.0
        self._fees: float = 0.0
        self._trades: int = 0

    # ── 갱신 ─────────────────────────────────────────────
    def apply_order(self, order: Any) -> None:
        """PaperOrder 를 장부에 반영한다. 체결된 주문만 반영한다."""
        if not getattr(order, "filled", False):
            return
        symbol = str(getattr(order, "symbol", "")).upper()
        if not symbol:
            return
        side = str(getattr(order, "side", "")).lower()
        qty = float(getattr(order, "filled_qty", 0) or getattr(order, "qty", 0) or 0)
        px = getattr(order, "filled_price", None) or getattr(order, "price", None)
        fee = float(getattr(order, "fee", 0) or 0)
        if qty <= 0 or px is None or float(px) <= 0:
            return

        pos = self._positions.setdefault(
            symbol, Position(symbol=symbol, market=str(getattr(order, "market", "")))
        )
        px = float(px)
        self._fees += fee
        pos.fees += fee
        self._trades += 1

        if side == "buy":
            new_qty = pos.qty + qty
            if new_qty > 0:
                pos.avg_price = (pos.avg_price * pos.qty + px * qty) / new_qty
            pos.qty = new_qty
        elif side == "sell":
            sell_qty = min(qty, pos.qty)  # 장부상 보유를 넘는 매도는 초과분 무시
            pnl = (px - pos.avg_price) * sell_qty - fee
            pos.realized_pnl += pnl
            self._realized += pnl
            pos.qty -= sell_qty
            if abs(pos.qty) < 1e-9:
                pos.qty = 0.0
                pos.avg_price = 0.0
        logger.debug(
            "ledger %s %s %s x%s @%.2f -> qty=%.4f avg=%.4f",
            side, symbol, side, qty, px, pos.qty, pos.avg_price,
        )

    def rebuild(self, orders: list[Any]) -> "PaperLedger":
        """주문 목록으로 처음부터 다시 계산한다 (과거순 적용)."""
        self._positions.clear()
        self._realized = 0.0
        self._fees = 0.0
        self._trades = 0
        ordered = sorted(orders, key=lambda o: str(getattr(o, "created_at", "") or ""))
        for o in ordered:
            self.apply_order(o)
        return self

    # ── 조회 ─────────────────────────────────────────────
    def quantity_map(self) -> dict[str, float]:
        return {s: p.qty for s, p in self._positions.items() if p.is_open}

    def position(self, symbol: str) -> Position | None:
        p = self._positions.get(symbol.upper())
        return p if p and p.is_open else None

    def summary(self) -> LedgerSummary:
        return LedgerSummary(
            positions=dict(self._positions),
            realized_pnl=self._realized,
            total_fees=self._fees,
            trade_count=self._trades,
        )
