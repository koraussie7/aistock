"""PHASE 10 — 일일/주간 보고.

명세 §10: "아침 시장 요약, 일일 거래 결과 보고, 전략 성과 보고"

두 형태로 만든다.
  1. 음성 보고 (TTS 로 읽을 한국어 문장)
  2. 마크다운 보고 (기록/대시보드용)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .audit import AuditEntry


@dataclass
class DailyReport:
    date: str
    risk_approved: int = 0
    risk_denied: int = 0
    live_events: int = 0
    realized_pnl: float = 0.0
    open_positions: dict[str, float] = field(default_factory=dict)
    top_denials: list[dict[str, Any]] = field(default_factory=list)
    health_status: str = "ok"
    health_failed: list[str] = field(default_factory=list)
    market_summary: str = ""

    def to_korean(self) -> str:
        """TTS 로 읽을 문장. 숫자를 읽기 좋게 만든다."""
        parts = [f"{self.date} 보고입니다."]

        if self.health_failed:
            parts.append(
                f"시스템 점검에서 {len(self.health_failed)}개 항목이 정상이 아닙니다. "
                f"{', '.join(self.health_failed[:3])}."
            )
        else:
            parts.append("시스템은 정상입니다.")

        if self.risk_approved or self.risk_denied:
            parts.append(
                f"오늘 주문 검사는 {self.risk_approved + self.risk_denied}건이었고, "
                f"승인 {self.risk_approved}건, 거절 {self.risk_denied}건입니다."
            )
        else:
            parts.append("오늘 주문은 없었습니다.")

        if self.realized_pnl:
            sign = "이익" if self.realized_pnl > 0 else "손실"
            parts.append(f"실현 손익은 {abs(self.realized_pnl):,.0f}달러 {sign}입니다.")

        if self.open_positions:
            pos = ", ".join(f"{s} {q:g}주" for s, q in list(self.open_positions.items())[:4])
            parts.append(f"보유 종목은 {pos} 입니다.")

        if self.top_denials:
            r = self.top_denials[0]
            parts.append(f"가장 많았던 거절 사유는 {r['reason']} 입니다.")

        if self.live_events:
            parts.append(f"실거래 관련 이벤트가 {self.live_events}건 있었습니다.")

        if self.market_summary:
            parts.append(self.market_summary)

        parts.append("이 보고는 투자 조언이 아닙니다.")
        return " ".join(parts)

    def to_markdown(self) -> str:
        lines = [f"# 일일 보고 — {self.date}", ""]
        lines.append(f"- 시스템 상태: **{self.health_status}**")
        if self.health_failed:
            lines.append(f"  - 비정상: {', '.join(self.health_failed)}")
        lines.append("")
        lines.append("## 주문")
        lines.append(f"- 승인: {self.risk_approved}")
        lines.append(f"- 거절: {self.risk_denied}")
        if self.top_denials:
            lines.append("")
            lines.append("### 주요 거절 사유")
            for r in self.top_denials:
                lines.append(f"- {r['reason']}: {r['count']}회")
        lines.append("")
        lines.append("## 손익 / 포지션")
        lines.append(f"- 실현 손익: ${self.realized_pnl:,.2f}")
        if self.open_positions:
            for s, q in self.open_positions.items():
                lines.append(f"- {s}: {q:g}주")
        else:
            lines.append("- 보유 종목 없음")
        if self.market_summary:
            lines.append("")
            lines.append("## 시장")
            lines.append(self.market_summary)
        lines.append("")
        lines.append("> 이 보고는 투자 조언이 아니며 미래 수익을 보장하지 않습니다.")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "risk_approved": self.risk_approved,
            "risk_denied": self.risk_denied,
            "live_events": self.live_events,
            "realized_pnl": self.realized_pnl,
            "open_positions": self.open_positions,
            "top_denials": self.top_denials,
            "health_status": self.health_status,
            "health_failed": self.health_failed,
            "market_summary": self.market_summary,
        }


def build_daily_report(
    *,
    entries: list[AuditEntry],
    health: Any | None = None,
    realized_pnl: float = 0.0,
    open_positions: dict[str, float] | None = None,
    market_summary: str = "",
    date: str | None = None,
) -> DailyReport:
    from .audit import summarize

    s = summarize(entries)
    health_status = "ok"
    health_failed: list[str] = []
    if health is not None:
        health_status = getattr(health, "status", "ok")
        failed = getattr(health, "checks", [])
        health_failed = [c.name for c in failed if getattr(c, "status", "ok") != "ok"]

    return DailyReport(
        date=date or time.strftime("%Y-%m-%d"),
        risk_approved=s["risk_approved"],
        risk_denied=s["risk_denied"],
        live_events=s["live_token_events"],
        realized_pnl=realized_pnl,
        open_positions=open_positions or {},
        top_denials=s["denial_reasons"],
        health_status=health_status,
        health_failed=health_failed,
        market_summary=market_summary,
    )
