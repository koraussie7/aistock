"""PHASE 8 — 실거래 게이트.

모든 실거래 주문은 이 게이트를 통과해야 한다.
게이트는 **여러 독립 조건을 모두** 만족할 때만 통과시킨다.

V1.2 §6 PHASE 8:
  - 소액 한도, 허용 종목 제한, 사용자 승인 필수
  - `voice-live` Token 은 이 단계에서만 발급
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..status import ExecutionStatus
from .approval import LiveApprovalRegistry
from .policy import LIVE_APPROVAL_PHRASE, LivePolicy

logger = logging.getLogger(__name__)


@dataclass
class GateCheck:
    name: str
    ok: bool
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class LiveGateDecision:
    approved: bool
    checks: list[GateCheck] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "checks": {c.name: {"ok": c.ok, "reason": c.reason, **c.detail} for c in self.checks},
            "reasons": self.reasons,
        }

    def summary_ko(self) -> str:
        if self.approved:
            return "실거래 게이트를 통과했습니다."
        return "실거래가 차단되었습니다. " + " ".join(self.reasons[:4])


@dataclass
class LiveReadiness:
    """실거래 준비 상태 (운영자 점검용)."""

    ready: bool
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "blocking": self.blocking,
            "warnings": self.warnings,
        }


class LiveGate:
    """실거래 주문 게이트."""

    def __init__(
        self,
        policy: LivePolicy,
        approvals: LiveApprovalRegistry,
        *,
        kill_switch_active: Callable[[], bool] | None = None,
        qd_live_enabled: Callable[[], bool] | None = None,
        broker_is_live: Callable[[], bool] | None = None,
        daily_used: Callable[[], float] | None = None,
    ):
        self.policy = policy
        self.approvals = approvals
        self._kill_switch = kill_switch_active or (lambda: False)
        self._qd_live = qd_live_enabled or (lambda: False)
        self._broker_live = broker_is_live or (lambda: False)
        self._daily_used = daily_used or (lambda: 0.0)

    # ── 준비 상태 ────────────────────────────────────────
    def readiness(self) -> LiveReadiness:
        """실거래를 시작할 수 있는지 점검한다."""
        blocking: list[str] = list(self.policy.validation_errors())
        warnings: list[str] = []

        if not self._broker_live():
            blocking.append("브로커가 live 계정이 아닙니다 (Alpaca AK... 키 필요)")
        if not self._qd_live():
            blocking.append(
                "QuantDinger 실거래 플래그가 꺼져 있습니다 "
                "(LIVE_TRADING_ENABLED, AGENT_LIVE_TRADING_ENABLED)"
            )
        if self._kill_switch():
            blocking.append("긴급 정지가 활성 상태입니다")
        if self.policy.auto_trading_enabled:
            warnings.append("자동매매 플래그가 켜져 있습니다 (PHASE 9 범위)")

        return LiveReadiness(ready=not blocking, blocking=blocking, warnings=warnings)

    # ── 주문 게이트 ──────────────────────────────────────
    def check(
        self,
        *,
        request_id: str,
        symbol: str,
        side: str,
        qty: float,
        notional: float | None,
        positions: dict[str, float] | None = None,
        token_scopes: str = "",
        token_paper_only: bool = True,
        has_stop_loss: bool = True,
        approval_consumed: tuple[bool, str] | None = None,
    ) -> LiveGateDecision:
        """실거래 가능 여부를 판단한다 (Risk Engine 이전 단계)."""
        checks: list[GateCheck] = []
        positions = positions or {}
        sym = symbol.upper()

        def add(name: str, ok: bool, reason: str | None = None, **detail: Any) -> None:
            checks.append(GateCheck(name, ok, reason, detail))

        P = self.policy

        # 1. 정책 유효성
        errors = P.validation_errors()
        add("policy_valid", not errors, errors[0] if errors else None, errors=errors)

        # 2. Kill Switch
        ks = self._kill_switch()
        add("kill_switch", not ks, "긴급 정지 상태입니다" if ks else None)

        # 3. QuantDinger 실거래 플래그
        qd = self._qd_live()
        add("qd_live_enabled", qd, None if qd else "QuantDinger 실거래 플래그가 꺼져 있습니다")

        # 4. 브로커 live 계정
        live = self._broker_live()
        add("broker_live", live, None if live else "브로커가 live 계정이 아닙니다")

        # 5. 토큰 scope/paper_only
        scopes = (token_scopes or "").upper()
        scope_ok = "T" in scopes
        add("token_scope_t", scope_ok, None if scope_ok else "토큰에 T 권한이 없습니다", scopes=scopes)
        not_paper = not token_paper_only
        add("token_not_paper", not_paper,
            "실거래에는 paper_only 가 아닌 토큰이 필요합니다" if not not_paper else None)

        # 6. 종목 허용
        allowed = {s.upper() for s in P.allowed_symbols}
        ok = sym in allowed
        add("symbol_allowed", ok, None if ok else f"{sym} 은(는) 실거래 허용 종목이 아닙니다",
            allowed=sorted(allowed))

        # 7. 건당 금액
        if notional is None:
            add("order_notional", False, "금액을 계산할 수 없습니다")
        else:
            ok = notional <= P.max_order_notional
            add("order_notional", ok,
                None if ok else
                f"주문 금액 {notional:,.0f}달러가 건당 한도 {P.max_order_notional:,.0f}달러를 넘습니다",
                notional=round(notional, 2), limit=P.max_order_notional)

            # 8. 일일 누적
            used = float(self._daily_used())
            daily_ok = (used + notional) <= P.max_daily_notional
            add("daily_notional", daily_ok,
                None if daily_ok else
                f"일일 누적 {used + notional:,.0f}달러가 한도 {P.max_daily_notional:,.0f}달러를 넘습니다",
                used=round(used, 2), limit=P.max_daily_notional)

        # 9. 포지션 한도
        held = float(positions.get(sym, 0) or 0)
        if side.lower() == "sell":
            ok = held >= float(qty)
            add("no_oversell", ok, None if ok else f"보유 {held:g}주보다 많은 매도 불가",
                held=held, qty=qty)
        else:
            ok = (held + float(qty)) <= P.max_position_qty
            add("position_cap", ok,
                None if ok else f"보유 {held + float(qty):g}주가 한도 {P.max_position_qty:g}주를 넘습니다",
                held=held, limit=P.max_position_qty)

        # 10. 손절 기준
        if P.require_stop_loss and side.lower() == "buy":
            add("stop_loss", has_stop_loss,
                "매수 주문에는 손절 기준이 필요합니다" if not has_stop_loss else None)

        # 11. 건별 사용자 승인 (소비 결과를 전달받아 반영)
        if P.require_per_order_approval:
            if approval_consumed is None:
                add("user_approval", False, "건별 실거래 승인이 필요합니다")
            else:
                ok, msg = approval_consumed
                add("user_approval", ok, None if ok else msg)

        approved = all(c.ok for c in checks)
        reasons = [c.reason for c in checks if not c.ok and c.reason]

        if not approved:
            logger.warning("실거래 게이트 차단: %s %s %s → %s", sym, side, qty, reasons[:3])
        else:
            logger.warning("실거래 게이트 통과: %s %s %s", sym, side, qty)

        return LiveGateDecision(approved=approved, checks=checks, reasons=reasons)

    # ── 승인 흐름 헬퍼 ───────────────────────────────────
    def request_approval(self, *, request_id: str, symbol: str, side: str,
                         qty: float, notional: float) -> tuple[str, str]:
        """승인 대기 요청을 만들고 안내 문구를 돌려준다."""
        aid = self.approvals.request(
            request_id=request_id, symbol=symbol, side=side, qty=qty, notional=notional
        )
        msg = (
            f"실거래 주문입니다. {symbol} {qty:g}주 "
            f"{'매수' if side.lower() == 'buy' else '매도'}, 약 {notional:,.0f}달러입니다. "
            f"실제 돈이 나갑니다. 진행하려면 '{LIVE_APPROVAL_PHRASE}' 라고 정확히 말해 주세요."
        )
        return aid, msg

    def approve(self, request_id: str, phrase: str) -> tuple[bool, str]:
        return self.approvals.approve(
            request_id, phrase, expected_phrase=self.policy.approval_phrase
        )

    @staticmethod
    def is_live_status(status: ExecutionStatus) -> bool:
        return status not in (ExecutionStatus.REJECTED_BY_RISK, ExecutionStatus.ERROR)
