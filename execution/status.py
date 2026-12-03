"""주문/체결 상태 정규화.

QuantDinger 와 Alpaca 는 상태 문자열이 조금씩 다르다.
내부에서 하나의 enum 으로 정규화해 추적/대조를 단순화한다.
"""

from __future__ import annotations

from enum import Enum


class ExecutionStatus(str, Enum):
    REJECTED_BY_RISK = "rejected_by_risk"  # Risk Engine 이 거부
    REJECTED_BY_BROKER = "rejected_by_broker"
    SUBMITTED = "submitted"   # 브로커에 접수됨
    PARTIAL = "partial"       # 부분 체결
    FILLED = "filled"         # 전량 체결
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    PENDING = "pending"       # 접수 후 상태 미확정
    TIMEOUT = "timeout"       # 상태 확인 시간 초과
    ERROR = "error"

    @property
    def terminal(self) -> bool:
        return self in (
            ExecutionStatus.REJECTED_BY_RISK,
            ExecutionStatus.REJECTED_BY_BROKER,
            ExecutionStatus.FILLED,
            ExecutionStatus.CANCELLED,
            ExecutionStatus.EXPIRED,
            ExecutionStatus.ERROR,
        )


# Alpaca / QuantDinger → 내부 상태
_STATUS_MAP: dict[str, ExecutionStatus] = {
    # Alpaca
    "new": ExecutionStatus.SUBMITTED,
    "accepted": ExecutionStatus.SUBMITTED,
    "pending_new": ExecutionStatus.SUBMITTED,
    "partially_filled": ExecutionStatus.PARTIAL,
    "filled": ExecutionStatus.FILLED,
    "canceled": ExecutionStatus.CANCELLED,
    "cancelled": ExecutionStatus.CANCELLED,
    "expired": ExecutionStatus.EXPIRED,
    "rejected": ExecutionStatus.REJECTED_BY_BROKER,
    "done_for_day": ExecutionStatus.FILLED,
    "stopped": ExecutionStatus.CANCELLED,
    "suspended": ExecutionStatus.PENDING,
    # QuantDinger quick-trade
    "submitted": ExecutionStatus.SUBMITTED,
    "queued": ExecutionStatus.PENDING,
    "failed": ExecutionStatus.ERROR,
}


def normalize_status(raw: str | None) -> ExecutionStatus:
    if not raw:
        return ExecutionStatus.PENDING
    return _STATUS_MAP.get(str(raw).strip().lower(), ExecutionStatus.PENDING)
