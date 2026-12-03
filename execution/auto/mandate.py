"""PHASE 9 — 자동매매 위임(사용자 승인 범위).

자동매매는 사용자가 **특정 전략에 대해 명시적으로 위임**한 범위 안에서만 동작한다.

위임 없음 = 자동매매 불가.
위임의 모든 필드는 사용자가 명시적으로 설정해야 하며 기본값은 "불허"다.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StrategyMandate:
    """자동매매 위임 (명세 §6 PHASE 9 조건 1·2)."""

    strategy_id: str = ""
    strategy_name: str = ""

    # 조건 1: 사용자가 이 전략을 승인했는가
    user_approved: bool = False

    # 조건 2: 자동 실행 범위
    symbols: tuple[str, ...] = ()
    max_orders_per_day: int = 0
    max_order_notional: float = 0.0
    max_daily_notional: float = 0.0

    # 위임 기간
    granted_at: float = 0.0
    expires_at: float = 0.0
    # 사용자가 이전에 명시적으로 거부한 표현 (예: "이 전략은 다시 제안하지 마")
    user_blacklisted: bool = False

    # 자동매매 파라미터
    allowed_sides: tuple[str, ...] = ("buy", "sell")
    require_stop_loss: bool = True

    def validation_errors(self) -> list[str]:
        errors: list[str] = []
        if not self.strategy_id:
            errors.append("전략 ID 가 없습니다")
        if not self.user_approved:
            errors.append("사용자가 이 전략의 자동매매를 승인하지 않았습니다")
        if self.user_blacklisted:
            errors.append("사용자가 이 전략을 거부했습니다")
        if not self.symbols:
            errors.append("자동 실행 종목 범위가 비어 있습니다")
        if self.max_orders_per_day <= 0:
            errors.append("일일 주문 횟수 한도가 설정되지 않았습니다")
        if self.max_order_notional <= 0:
            errors.append("건당 주문 한도가 설정되지 않았습니다")
        if self.max_daily_notional <= 0:
            errors.append("일일 누적 한도가 설정되지 않았습니다")
        if self.expires_at <= 0:
            errors.append("위임 만료 시각이 없습니다")
        if self.expires_at and time.time() > self.expires_at:
            errors.append("위임 기간이 만료되었습니다")
        return errors

    @property
    def valid(self) -> bool:
        return not self.validation_errors()

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "strategy_name": self.strategy_name,
            "user_approved": self.user_approved,
            "symbols": list(self.symbols),
            "max_orders_per_day": self.max_orders_per_day,
            "max_order_notional": self.max_order_notional,
            "max_daily_notional": self.max_daily_notional,
            "allowed_sides": list(self.allowed_sides),
            "granted_until": self.expires_at,
            "expired": bool(self.expires_at and time.time() > self.expires_at),
            "user_blacklisted": self.user_blacklisted,
        }
