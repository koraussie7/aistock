"""PHASE 3 — 환경 설정으로 StrategyWorkflow/StrategyVoiceFlow 를 만든다.

에이전트(agent.py)와 chat_server.py 가 같은 방식으로 전략 기능을 얻도록 통일한다.
"""

from __future__ import annotations

import logging
from typing import Any

from .gateway import QuantDingerGateway
from .prompts.generator import make_openai_generator
from .voice_flow import StrategyVoiceFlow
from .workflow import StrategyWorkflow

logger = logging.getLogger(__name__)


def build_strategy_flow(settings: Any) -> StrategyVoiceFlow | None:
    """설정이 준비되어 있으면 StrategyVoiceFlow 를 돌려준다. 아니면 None."""
    qd = settings.quantdinger
    strat = settings.strategy

    if not strat.enabled:
        logger.info("전략 기능 비활성 (STRATEGY_ENABLED=false)")
        return None
    if not qd.strategy_ready:
        logger.warning(
            "전략 토큰이 없어 전략 기능을 켤 수 없습니다 "
            "(QUANTDINGER_STRATEGY_TOKEN 필요)"
        )
        return None

    gateway = QuantDingerGateway(
        base_url=qd.base_url,
        agent_token=qd.strategy_token,
        timeout=max(qd.timeout_s, 60.0),
    )
    generator = make_openai_generator(strat.llm_model)
    workflow = StrategyWorkflow(
        gateway,
        generator,
        max_compile_attempts=strat.max_compile_attempts,
    )
    logger.info(
        "전략 기능 활성: model=%s attempts=%d",
        strat.llm_model,
        strat.max_compile_attempts,
    )
    return StrategyVoiceFlow(workflow)
