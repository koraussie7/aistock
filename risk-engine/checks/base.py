"""검사 공통 타입."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CheckResult:
    name: str
    ok: bool
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = {"ok": self.ok}
        if self.reason:
            d["reason"] = self.reason
        d.update(self.detail)
        return d


@dataclass
class OrderContext:
    """검사에 필요한 모든 입력."""

    request_id: str
    channel: str            # voice-paper | voice-live
    user_id: str = ""
    market: str = "USStock"
    symbol: str = ""
    side: str = "buy"
    qty: float = 0.0
    order_type: str = "market"
    limit_price: float | None = None
    # 외부에서 제공되는 시점 정보
    price: float | None = None
    price_age_ms: int | None = None
    positions: dict[str, float] = field(default_factory=dict)
    equity: float | None = None
    daily_realized_pnl: float | None = None
    broker_ok: bool = True
    server_ok: bool = True
    user_approved: bool = False
    token_scopes: str = ""
    token_paper_only: bool = True
    leverage: float = 1.0
    has_stop_loss: bool = True

    @property
    def notional(self) -> float | None:
        px = self.limit_price if self.order_type == "limit" and self.limit_price else self.price
        if px is None:
            return None
        return float(px) * float(self.qty)

    @property
    def held_qty(self) -> float:
        return float(self.positions.get(self.symbol.upper(), 0.0) or 0.0)
