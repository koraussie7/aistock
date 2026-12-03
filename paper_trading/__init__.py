"""PHASE 4 — Paper Trading (모의매매).

구성:
  - paper_client.PaperGateway   : QuantDinger quick-trade REST 클라이언트 (paper 전용)
  - guards.OrderGuards          : 서버가 강제하지 않는 안전 검사를 우리 쪽에서 수행
  - ledger.PaperLedger          : 주문 이력에서 포지션/잔고를 파생 계산
  - flow.PaperFlow              : 음성 대화 흐름 (모의/실거래 구분 표시)
"""

from .guards import GuardDecision, OrderGuards, RiskLimits
from .ledger import PaperLedger, Position
from .paper_client import PaperGateway, PaperOrder, PaperOrderError

__all__ = [
    "GuardDecision",
    "OrderGuards",
    "RiskLimits",
    "PaperLedger",
    "Position",
    "PaperGateway",
    "PaperOrder",
    "PaperOrderError",
]
