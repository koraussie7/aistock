"""`strategy-agent/` 디렉터리를 `strategy_agent` 패키지로 노출한다.

디렉터리 이름에 하이픈(strategy-agent)이 있어 일반 import 가 불가능하므로,
이 패키지가 실제 구현 디렉터리를 하위 검색 경로(__path__)에 추가한다.
그 결과 하위 모듈은 `strategy_agent.workflow` 처럼 정상 패키지로 로드되고,
구현 파일 내부의 상대 import(`from .gateway import ...`)도 그대로 동작한다.

사용:
    from strategy_agent import StrategyWorkflow, BacktestReport
    from strategy_agent.gateway import QuantDingerGateway
    from strategy_agent.factory import build_strategy_flow
"""

from __future__ import annotations

from pathlib import Path

_IMPL_DIR = Path(__file__).resolve().parent.parent / "strategy-agent"

# 하위 모듈 검색 경로에 구현 디렉터리를 추가한다.
if str(_IMPL_DIR) not in __path__:  # type: ignore[name-defined]
    __path__.append(str(_IMPL_DIR))  # type: ignore[name-defined]

from .workflow import (  # noqa: E402
    DISCLAIMER_KO,
    BacktestReport,
    StrategyProposal,
    StrategyWorkflow,
    load_authoring_contract,
    load_starter_template,
)

__all__ = [
    "DISCLAIMER_KO",
    "BacktestReport",
    "StrategyProposal",
    "StrategyWorkflow",
    "load_authoring_contract",
    "load_starter_template",
]
