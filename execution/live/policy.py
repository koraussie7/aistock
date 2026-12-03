"""PHASE 8 — 실거래 정책 (사용자 합의 값).

모든 기본값은 **0 / 비허용**이다.
사용자가 명시적으로 합의하기 전까지는 어떤 주문도 나갈 수 없다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 실거래 승인 문구 — 이 문구와 **정확히** 일치해야 승인으로 인정한다.
# (예/아니오 같은 짧은 응답으로 실거래를 승인하게 두지 않는다)
LIVE_APPROVAL_PHRASE = "실거래 승인"


@dataclass(frozen=True)
class LivePolicy:
    """사용자가 합의한 실거래 한도."""

    # ── 마스터 스위치 (기본 꺼짐) ──
    live_enabled: bool = False

    # 사용자가 위험을 이해하고 승인했는지 (세무/법률 검토 포함)
    risk_acknowledged: bool = False

    # ── 금액 한도 ──
    # 건당 최대 주문 금액
    max_order_notional: float = 0.0
    # 일일 누적 최대 금액
    max_daily_notional: float = 0.0
    # 일일 최대 실현 손실 (초과 시 당일 실거래 중단)
    max_daily_loss: float = 0.0

    # ── 범위 제한 ──
    # 실거래 허용 종목 (비어 있으면 아무것도 허용하지 않음)
    allowed_symbols: tuple[str, ...] = ()
    # 종목당 최대 보유 수량
    max_position_qty: float = 0.0
    # 레버리지 금지 (1.0 초과 불가)
    max_leverage: float = 1.0

    # ── 절차 ──
    # 건별 사용자 승인 필요 여부 (항상 True 강제)
    require_per_order_approval: bool = True
    # 승인 문구 (변경 불가)
    approval_phrase: str = LIVE_APPROVAL_PHRASE
    # 매수 주문에 손절 기준 필수
    require_stop_loss: bool = True

    # ── 자동매매 (PHASE 9) ──
    auto_trading_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "live_enabled": self.live_enabled,
            "risk_acknowledged": self.risk_acknowledged,
            "max_order_notional": self.max_order_notional,
            "max_daily_notional": self.max_daily_notional,
            "max_daily_loss": self.max_daily_loss,
            "allowed_symbols": list(self.allowed_symbols),
            "max_position_qty": self.max_position_qty,
            "max_leverage": self.max_leverage,
            "require_per_order_approval": self.require_per_order_approval,
            "approval_phrase": self.approval_phrase,
            "auto_trading_enabled": self.auto_trading_enabled,
        }

    def validation_errors(self) -> list[str]:
        """정책 자체가 안전한지 검사한다. 비어 있지 않으면 실거래 불가."""
        errors: list[str] = []
        if not self.live_enabled:
            errors.append("실거래가 활성화되지 않았습니다")
        if not self.risk_acknowledged:
            errors.append("사용자의 위험 승인이 없습니다")
        if self.max_order_notional <= 0:
            errors.append("건당 주문 한도가 설정되지 않았습니다")
        if self.max_daily_notional <= 0:
            errors.append("일일 누적 한도가 설정되지 않았습니다")
        if self.max_daily_notional < self.max_order_notional:
            errors.append("일일 한도가 건당 한도보다 작습니다")
        if self.max_daily_loss <= 0:
            errors.append("일일 손실 한도가 설정되지 않았습니다")
        if not self.allowed_symbols:
            errors.append("실거래 허용 종목이 비어 있습니다")
        if self.max_position_qty <= 0:
            errors.append("종목당 최대 보유 수량이 설정되지 않았습니다")
        if self.max_leverage > 1.0:
            errors.append("레버리지는 1.0 을 넘을 수 없습니다")
        if not self.require_per_order_approval:
            errors.append("건별 승인 없이 실거래할 수 없습니다 (강제)")
        if self.approval_phrase != LIVE_APPROVAL_PHRASE:
            errors.append(f"승인 문구는 '{LIVE_APPROVAL_PHRASE}' 로 고정입니다")
        return errors

    @property
    def valid(self) -> bool:
        return not self.validation_errors()
