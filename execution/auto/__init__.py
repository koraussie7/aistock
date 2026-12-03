"""PHASE 9 — 제한적 자동매매.

명세 §6 PHASE 9: 자동매매는 다음 조건을 **모두** 만족해야 한다.
  1. 사용자가 해당 전략을 승인
  2. 자동 실행 범위 설정
  3. Risk Engine 허용
  4. 시장 데이터 정상
  5. 브로커 연결 정상
  6. 손실 한도 미도달
  7. 긴급 정지 상태 아님

핵심: 조건은 **주문 직전마다 재검사**한다.
      한 번 통과했다고 계속 주문하는 것이 자동매매의 주된 위험이기 때문이다.
"""

from .guard import AutoTradeGuard, AutoTradeVerdict, ConditionResult, StrategyMandate
from .engine import AutoTradeEngine, AutoTradeEvent, AutoTradeState

__all__ = [
    "AutoTradeGuard",
    "AutoTradeVerdict",
    "ConditionResult",
    "StrategyMandate",
    "AutoTradeEngine",
    "AutoTradeEvent",
    "AutoTradeState",
]
