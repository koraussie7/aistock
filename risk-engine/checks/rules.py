"""V1.2 §5 — 12개 검사 항목.

각 함수는 OrderContext 를 받아 CheckResult 를 돌려준다.
순수 함수로 유지해 단위 테스트가 쉽도록 한다.
"""

from __future__ import annotations

from typing import Any, Callable

from .base import CheckResult, OrderContext

Limits = dict[str, Any]


# 1. 계좌 잔고 ------------------------------------------------------
def check_balance(ctx: OrderContext, limits: Limits, *, daily_used: float) -> CheckResult:
    if ctx.equity is None:
        return CheckResult("balance", False, "계좌 잔고를 확인할 수 없습니다")
    n = ctx.notional
    if n is None:
        return CheckResult("balance", False, "주문 금액을 계산할 수 없습니다")
    if ctx.side == "buy" and n > ctx.equity:
        return CheckResult(
            "balance", False,
            f"주문 금액 {n:,.0f}달러가 잔고 {ctx.equity:,.0f}달러를 넘습니다",
            {"equity": ctx.equity, "notional": round(n, 2)},
        )
    return CheckResult("balance", True, detail={"equity": ctx.equity})


# 2. 보유 포지션 ----------------------------------------------------
def check_position(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    held = ctx.held_qty
    if ctx.side == "sell":
        if held < float(ctx.qty):
            return CheckResult(
                "position", False,
                f"보유 {held:g}주보다 많은 {ctx.qty:g}주를 매도할 수 없습니다",
                {"held": held, "qty": ctx.qty},
            )
        return CheckResult("position", True, detail={"held": held})
    cap = float(limits.get("max_position_qty", 100))
    if held + float(ctx.qty) > cap:
        return CheckResult(
            "position", False,
            f"보유 {held + float(ctx.qty):g}주가 종목 한도 {cap:g}주를 넘습니다",
            {"held": held, "cap": cap},
        )
    return CheckResult("position", True, detail={"held": held})


# 3. 종목별 투자 한도 (허용 목록) ------------------------------------
def check_symbol_allowlist(ctx: OrderContext, limits: Limits, *, allowlist: set[str]) -> CheckResult:
    sym = (ctx.symbol or "").upper()
    if not sym:
        return CheckResult("symbol_allowlist", False, "종목이 지정되지 않았습니다")
    if sym not in allowlist:
        return CheckResult(
            "symbol_allowlist", False,
            f"{sym} 은(는) 허용 종목이 아닙니다",
            {"allowed": sorted(allowlist)},
        )
    return CheckResult("symbol_allowlist", True)


# 4. 주문 금액 ------------------------------------------------------
def check_order_notional(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    n = ctx.notional
    cap = float(limits.get("max_order_notional", 5000))
    if n is None:
        return CheckResult("order_notional", False, "시세를 확인할 수 없어 금액을 계산할 수 없습니다")
    if n > cap:
        return CheckResult(
            "order_notional", False,
            f"주문 금액 {n:,.0f}달러가 1회 한도 {cap:,.0f}달러를 넘습니다",
            {"notional": round(n, 2), "limit": cap},
        )
    return CheckResult("order_notional", True, detail={"notional": round(n, 2), "limit": cap})


# 5. 손절/익절 조건 -------------------------------------------------
def check_stop_take_profit(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    # 위험 관리 관점: 신규 매수에는 손절 계획이 있어야 한다.
    # (paper 단계에서는 설정 여부만 확인하고, 실제 손절 주문은 별도 기능)
    if ctx.side == "buy" and not ctx.has_stop_loss:
        return CheckResult(
            "stop_take_profit", False,
            "손절 기준이 설정되지 않았습니다. 손절선을 먼저 정해 주세요",
        )
    return CheckResult("stop_take_profit", True)


# 6. 레버리지 제한 --------------------------------------------------
def check_leverage(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    cap = float(limits.get("max_leverage", 1.0))
    if float(ctx.leverage) > cap:
        return CheckResult(
            "leverage", False,
            f"레버리지 {ctx.leverage:g}배가 한도 {cap:g}배를 넘습니다",
        )
    return CheckResult("leverage", True, detail={"leverage": ctx.leverage, "cap": cap})


# 7. 일일 최대 손실 ------------------------------------------------
def check_daily_loss(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    if ctx.daily_realized_pnl is None:
        return CheckResult("daily_loss", True, detail={"unknown": True})
    cap = -abs(float(limits.get("max_daily_loss", 500)))
    pnl = float(ctx.daily_realized_pnl)
    if pnl <= cap:
        return CheckResult(
            "daily_loss", False,
            f"일일 손실 {pnl:,.0f}달러가 한도 {cap:,.0f}달러에 도달했습니다",
            {"pnl": pnl, "limit": cap},
        )
    return CheckResult("daily_loss", True, detail={"pnl": pnl, "limit": cap})


# 8. 중복 주문 여부 ------------------------------------------------
def check_duplicate(ctx: OrderContext, limits: Limits, *, seen_request: bool) -> CheckResult:
    if seen_request:
        return CheckResult("duplicate", False, "이미 처리된 요청입니다 (중복 주문 방지)")
    return CheckResult("duplicate", True)


# 9. 시장 데이터 신선도 --------------------------------------------
def check_price_freshness(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    if ctx.price is None:
        return CheckResult("price_freshness", False, "시세를 확인할 수 없습니다")
    max_age = int(limits.get("max_price_age_ms", 60000))
    age = ctx.price_age_ms
    if age is None:
        return CheckResult("price_freshness", True, detail={"unknown": True})
    if age > max_age:
        return CheckResult(
            "price_freshness", False,
            f"시세가 {age / 1000:.0f}초 지연되었습니다 (허용 {max_age / 1000:.0f}초)",
            {"age_ms": age, "max_ms": max_age},
        )
    return CheckResult("price_freshness", True, detail={"age_ms": age})


# 10. 사용자 승인 여부 ---------------------------------------------
def check_user_approval(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    if not ctx.user_approved:
        return CheckResult("user_approval", False, "사용자 승인이 없습니다")
    return CheckResult("user_approval", True)


# 11. 브로커 및 서버 연결 상태 --------------------------------------
def check_connectivity(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    if not ctx.server_ok:
        return CheckResult("connectivity", False, "서버 상태가 정상이 아닙니다")
    if not ctx.broker_ok:
        return CheckResult("connectivity", False, "브로커 연결이 정상이 아닙니다")
    return CheckResult("connectivity", True)


# 12. Token Scope 적합성 ------------------------------------------
def check_token_scope(ctx: OrderContext, limits: Limits, **_: Any) -> CheckResult:
    scopes = (ctx.token_scopes or "").upper()
    if "T" not in scopes:
        return CheckResult(
            "token_scope", False, "이 토큰에는 주문(T) 권한이 없습니다", {"scopes": scopes}
        )
    if ctx.channel == "voice-live" and ctx.token_paper_only:
        return CheckResult(
            "token_scope", False,
            "실거래에는 paper_only 가 아닌 토큰이 필요합니다",
        )
    if ctx.channel == "voice-paper" and not ctx.token_paper_only:
        return CheckResult(
            "token_scope", False,
            "모의매매에는 paper_only 토큰만 사용할 수 있습니다",
        )
    return CheckResult("token_scope", True, detail={"scopes": scopes})


RULES: list[tuple[str, Callable[..., CheckResult]]] = [
    ("balance", check_balance),
    ("position", check_position),
    ("symbol_allowlist", check_symbol_allowlist),
    ("order_notional", check_order_notional),
    ("stop_take_profit", check_stop_take_profit),
    ("leverage", check_leverage),
    ("daily_loss", check_daily_loss),
    ("duplicate", check_duplicate),
    ("price_freshness", check_price_freshness),
    ("user_approval", check_user_approval),
    ("connectivity", check_connectivity),
    ("token_scope", check_token_scope),
]

RULE_NAMES = tuple(name for name, _ in RULES)
