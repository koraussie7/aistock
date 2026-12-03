"""PHASE 7 — Execution Engine (승인된 주문 실행 + 체결 검증).

V1.2 §5 불변식:
  "Risk Engine을 우회하는 경로는 존재하지 않아야 한다."

이 패키지의 모든 주문 경로는 RiskEngine.evaluate() 를 먼저 호출하며,
approved=True 인 경우에만 브로커에 전달한다.
"""

from .engine import ExecutionEngine, ExecutionResult, ExecutionStatus
from .reconcile import FillRecord, ReconcileReport, reconcile

__all__ = [
    "ExecutionEngine",
    "ExecutionResult",
    "ExecutionStatus",
    "FillRecord",
    "ReconcileReport",
    "reconcile",
]
