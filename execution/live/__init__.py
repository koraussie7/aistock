"""PHASE 8 — 제한적 실거래 (Limited Live Trading).

기본값은 언제나 **차단**이다. 다음이 모두 충족되어야 주문이 나간다.

  1. 사용자의 명시적 승인 (live_enabled + risk_acknowledged + 거래 한도 합의)
  2. voice-live 토큰 발급 (분리된 비밀키 서명)
  3. QuantDinger 측 플래그 (LIVE_TRADING_ENABLED + AGENT_LIVE_TRADING_ENABLED)
  4. broker 계정이 Alpaca live (AK... 키)
  5. Risk Engine 통과
  6. 건별 사용자 승인 문구 일치
  7. 일일/건당 한도 이내
  8. Kill Switch 비활성
"""

from .gate import LiveGate, LiveGateDecision, LivePolicy, LiveReadiness
from .approval import LiveApprovalRegistry

__all__ = [
    "LiveGate",
    "LiveGateDecision",
    "LivePolicy",
    "LiveReadiness",
    "LiveApprovalRegistry",
]
