"""PHASE 8 — 실거래 활성화 전 필수 점검 (risk-register §3 자동화).

risk-register.md §3 이 요구하는 7개 항목을 코드로 검사한다.
하나라도 실패하면 실거래를 시작하지 않는다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from .gate import LiveGate
from .token import LiveTokenIssuer

logger = logging.getLogger(__name__)


@dataclass
class ChecklistItem:
    key: str
    title: str
    ok: bool
    detail: str = ""
    required: bool = True


@dataclass
class ChecklistReport:
    items: list[ChecklistItem] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(i.ok for i in self.items if i.required)

    @property
    def blocking(self) -> list[ChecklistItem]:
        return [i for i in self.items if i.required and not i.ok]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "items": [
                {"key": i.key, "title": i.title, "ok": i.ok,
                 "detail": i.detail, "required": i.required}
                for i in self.items
            ],
            "blocking": [i.title for i in self.blocking],
        }

    def to_korean(self) -> str:
        n = len(self.items)
        passed = sum(1 for i in self.items if i.ok)
        head = f"사전 점검 {passed}/{n} 통과."
        if self.passed:
            return head + " 모든 필수 항목을 충족했습니다. 실거래를 시작할 수 있습니다."
        return head + " 차단 항목: " + ", ".join(i.title for i in self.blocking[:5])


def run_checklist(
    *,
    gate: LiveGate,
    token_issuer: LiveTokenIssuer,
    paper_days: Callable[[], float] | None = None,
    backup_verified: Callable[[], bool] | None = None,
    user_tax_reviewed: bool = False,
    user_explicit_approval: bool = False,
) -> ChecklistReport:
    """risk-register §3 의 7개 항목을 검사한다."""
    rep = ChecklistReport()
    P = gate.policy

    # 1. 정책 유효성 (R-003/R-005/R-006 완화책의 설정 근거)
    errors = P.validation_errors()
    rep.items.append(ChecklistItem(
        "policy", "실거래 정책 유효성",
        not errors, "; ".join(errors[:3]) if errors else "정책 값 정상",
    ))

    # 2. 실거래 준비 상태 (게이트/브로커/플래그/킬스위치)
    r = gate.readiness()
    rep.items.append(ChecklistItem(
        "readiness", "실거래 준비 상태",
        r.ready, " / ".join(r.blocking[:3]) if r.blocking else "준비 완료",
    ))

    # 3. Kill Switch dry-run 가능 (활성 아님)
    ks = gate._kill_switch()
    rep.items.append(ChecklistItem(
        "kill_switch", "긴급 정지 정상 (비활성)",
        not ks, "긴급 정지가 켜져 있습니다" if ks else "정상",
    ))

    # 4. 토큰 서명키 구성
    rep.items.append(ChecklistItem(
        "token_key", "실거래 토큰 서명키 구성",
        token_issuer.configured,
        "LIVE_TOKEN_SIGNING_KEY 미설정 (32자 이상 필요)" if not token_issuer.configured else "구성됨",
    ))

    # 5. 모의매매 경과 (동일 전략 30일 권장)
    if paper_days is not None:
        try:
            days = float(paper_days())
        except Exception:  # noqa: BLE001
            days = 0.0
        rep.items.append(ChecklistItem(
            "paper_period", "모의매매 경과 (30일 이상 권장)",
            days >= 30, f"{days:.1f}일 경과",
        ))

    # 6. 백업/복구 검증
    if backup_verified is not None:
        try:
            ok = bool(backup_verified())
        except Exception:  # noqa: BLE001
            ok = False
        rep.items.append(ChecklistItem(
            "backup", "백업/복구 절차 검증", ok, "검증 완료" if ok else "백업 검증 미완료",
        ))

    # 7. 사용자 본인 확인 항목
    rep.items.append(ChecklistItem(
        "tax_review", "세무/법률 검토 완료 (사용자 확인)",
        user_tax_reviewed, "사용자 확인 필요",
    ))
    rep.items.append(ChecklistItem(
        "explicit_approval", "사용자 명시적 실거래 승인",
        user_explicit_approval, "사용자 명시 승인 필요",
    ))

    logger.warning("실거래 사전 점검: %s", rep.to_korean())
    return rep
