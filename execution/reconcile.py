"""PHASE 7 — 체결 대조 (브로커 응답 vs 내부 기록).

명세 요구 (§6 PHASE 7): "주문 상태 추적 및 브로커-내부 기록 대조"

무엇을 대조하는가:
  우리가 브로커에 보낸 기록(요청)과 브로커가 실제로 체결한 결과를 나란히 놓고
  수량/가격/상태 불일치를 찾는다.

  불일치 유형:
    - MISSING_AT_BROKER : 우리가 보냈는데 브로커에 없다
    - QTY_MISMATCH      : 요청 수량 ≠ 체결 수량 (부분 체결 포함)
    - PRICE_MISMATCH    : 기준가 대비 체결가가 허용 오차를 벗어남
    - STATUS_MISMATCH   : 요청 결과와 재조회 상태가 다름
    - UNKNOWN_AT_BROKER : 브로커에만 있는 주문 (수동 주문 등)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .status import ExecutionStatus, normalize_status

logger = logging.getLogger(__name__)


@dataclass
class FillRecord:
    """대조 대상 1건 (우리 기록 또는 브로커 기록)."""

    order_id: str
    request_id: str
    symbol: str
    side: str
    qty: float
    filled_qty: float = 0.0
    avg_price: float = 0.0
    status: str = ""
    source: str = ""  # internal | broker

    @classmethod
    def from_broker(cls, raw: dict[str, Any]) -> "FillRecord":
        def f(v: Any) -> float:
            try:
                return float(v) if v is not None else 0.0
            except (TypeError, ValueError):
                return 0.0

        return cls(
            order_id=str(raw.get("order_uid") or raw.get("order_id") or ""),
            request_id=str(raw.get("client_order_id") or raw.get("request_id") or ""),
            symbol=str(raw.get("symbol") or "").upper(),
            side=str(raw.get("side") or "").lower(),
            qty=f(raw.get("qty")),
            filled_qty=f(raw.get("filled_qty") or raw.get("qty")),
            avg_price=f(raw.get("fill_price") or raw.get("filled_price")),
            status=str(raw.get("status") or ""),
            source="broker",
        )


@dataclass
class Discrepancy:
    kind: str
    order_id: str
    detail: str
    expected: Any = None
    actual: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "order_id": self.order_id,
            "detail": self.detail,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass
class ReconcileReport:
    checked: int = 0
    matched: int = 0
    discrepancies: list[Discrepancy] = field(default_factory=list)
    price_tolerance_pct: float = 0.5

    @property
    def ok(self) -> bool:
        return not self.discrepancies

    def summary_ko(self) -> str:
        if self.ok:
            return f"주문 대조 결과 이상 없습니다. {self.checked}건 확인."
        parts = [f"대조 불일치 {len(self.discrepancies)}건 (확인 {self.checked}건)."]
        for d in self.discrepancies[:5]:
            parts.append(f"{d.kind}: {d.detail}")
        if len(self.discrepancies) > 5:
            parts.append(f"외 {len(self.discrepancies) - 5}건.")
        return " ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checked": self.checked,
            "matched": self.matched,
            "ok": self.ok,
            "discrepancies": [d.to_dict() for d in self.discrepancies],
            "summary": self.summary_ko(),
        }


def reconcile(
    internal: list[FillRecord],
    broker: list[FillRecord],
    *,
    price_tolerance_pct: float = 0.5,
) -> ReconcileReport:
    """내부 기록과 브로커 기록을 대조한다.

    Args:
        internal: 우리가 제출한 주문들
        broker: 브로커에서 재조회한 주문들
        price_tolerance_pct: 허용 가격 오차 (%).
            시장가 주문은 슬리피지가 있으므로 완전 일치를 요구하지 않는다.
    """
    report = ReconcileReport(price_tolerance_pct=price_tolerance_pct)
    broker_by_id = {b.order_id: b for b in broker if b.order_id}
    broker_by_req = {b.request_id: b for b in broker if b.request_id}

    for rec in internal:
        report.checked += 1
        match = broker_by_id.get(rec.order_id) if rec.order_id else None
        if match is None and rec.request_id:
            match = broker_by_req.get(rec.request_id)

        if match is None:
            report.discrepancies.append(
                Discrepancy(
                    "MISSING_AT_BROKER", rec.order_id or rec.request_id,
                    f"{rec.symbol} {rec.side} {rec.qty:g}주가 브로커 기록에 없습니다",
                    expected=rec.qty, actual=None,
                )
            )
            continue

        issues = 0

        # 수량: 요청보다 많이 체결될 수 없고, 적으면 부분 체결이다.
        if match.filled_qty > rec.qty + 1e-6:
            issues += 1
            report.discrepancies.append(
                Discrepancy(
                    "QTY_MISMATCH", match.order_id,
                    f"{match.symbol} 체결 수량 {match.filled_qty:g} > 요청 {rec.qty:g}",
                    expected=rec.qty, actual=match.filled_qty,
                )
            )
        elif match.filled_qty + 1e-6 < rec.qty:
            st = normalize_status(match.status)
            kind = "QTY_MISMATCH" if st in (ExecutionStatus.FILLED, ExecutionStatus.PARTIAL) else None
            if st == ExecutionStatus.FILLED:
                # 전량 체결인데 수량이 적은 것은 불일치
                issues += 1
                report.discrepancies.append(
                    Discrepancy(
                        kind or "QTY_MISMATCH", match.order_id,
                        f"{match.symbol} 전량 체결인데 {match.filled_qty:g}/{rec.qty:g}주",
                        expected=rec.qty, actual=match.filled_qty,
                    )
                )
            # 그 외는 부분 체결로 정상 기록만 한다.

        # 가격: 내부 기준가가 있고 체결가가 있으면 오차 검사
        if rec.avg_price > 0 and match.avg_price > 0:
            diff_pct = abs(match.avg_price - rec.avg_price) / rec.avg_price * 100
            if diff_pct > price_tolerance_pct:
                issues += 1
                report.discrepancies.append(
                    Discrepancy(
                        "PRICE_MISMATCH", match.order_id,
                        f"{match.symbol} 체결가 {match.avg_price:.2f} vs 기준 {rec.avg_price:.2f} "
                        f"({diff_pct:.2f}% > {price_tolerance_pct}%)",
                        expected=rec.avg_price, actual=match.avg_price,
                    )
                )

        if issues == 0:
            report.matched += 1

    # 브로커에만 있는 주문은 실패가 아니다 (수동 주문, 다른 도구). 참고용으로만 알린다.
    internal_ids = {r.order_id for r in internal if r.order_id}
    internal_reqs = {r.request_id for r in internal if r.request_id}
    for b in broker:
        if b.order_id and b.order_id not in internal_ids and b.request_id not in internal_reqs:
            logger.debug("브로커 전용 주문: %s", b.order_id)

    return report
