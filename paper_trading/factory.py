"""PHASE 4 — 설정으로 PaperFlow 를 만든다."""

from __future__ import annotations

import logging
from typing import Any

from .flow import PaperFlow
from .guards import OrderGuards, RiskLimits
from .ledger import PaperLedger
from .paper_client import PaperGateway, PaperOrderError

logger = logging.getLogger(__name__)


def build_paper_flow(settings: Any, *, kill_switch_active=None) -> PaperFlow | None:
    """paper 기능이 설정되어 있으면 PaperFlow 를 돌려준다. 아니면 None."""
    qd = settings.quantdinger
    paper = getattr(settings, "paper", None)

    if paper is None or not paper.enabled:
        logger.info("모의매매 비활성 (PAPER_ENABLED=false)")
        return None
    if not qd.paper_token:
        logger.warning("paper 토큰 없음 (QUANTDINGER_PAPER_TOKEN 필요)")
        return None

    gw = PaperGateway(base_url=qd.base_url, agent_token=qd.paper_token)

    # 시작 시 paper_only 확인. 아니면 기능을 켜지 않는다.
    try:
        if gw.verify_paper_only() is not True:
            logger.error(
                "QUANTDINGER_PAPER_TOKEN 이 paper_only 토큰이 아닙니다. 모의매매를 비활성화합니다."
            )
            return None
    except PaperOrderError as exc:
        logger.error("paper 토큰 확인 실패, 모의매매 비활성: %s", exc)
        return None

    ledger = PaperLedger()
    limits = RiskLimits(
        allowed_symbols=tuple(paper.allowed_symbols),
        max_order_notional=paper.max_order_notional,
        max_daily_notional=paper.max_daily_notional,
        max_position_qty_per_symbol=paper.max_position_qty_per_symbol,
    )
    guards = OrderGuards(
        limits,
        price_lookup=gw.get_price,
        position_lookup=lambda: ledger.quantity_map(),
        kill_switch_active=kill_switch_active,
    )
    flow = PaperFlow(gw, guards, ledger)
    try:
        flow.refresh_ledger()
    except Exception as exc:  # noqa: BLE001
        logger.warning("초기 장부 갱신 실패: %s", exc)

    logger.info(
        "모의매매 활성: symbols=%s max_order=%s max_daily=%s",
        paper.allowed_symbols, paper.max_order_notional, paper.max_daily_notional,
    )
    return flow
