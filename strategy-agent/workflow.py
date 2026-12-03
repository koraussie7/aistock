"""PHASE 3 — 자연어 전략 생성 워크플로우.

V1.2 §6 PHASE 3 이 **강제**하는 흐름:

  1. 사용자가 자연어로 전략 설명
  2. GPT가 Strategy API V2 코드 생성
  3. compile_strategy_code 로 컴파일 검증
  4. 짧은 기간 smoke backtest 실행
  5. 결과(수익률, MDD, 승률 등)를 음성으로 보고
  6. 사용자 승인 후 정식 백테스트 / 전략 저장

이 모듈은 3~5 단계를 결정적으로 수행하고, 6단계(승인)는 호출 측에 넘긴다.
즉 **승인 없이는 정식 백테스트도 저장도 일어나지 않는다.**

설계 원칙
  - 각 단계 실패 시 즉시 중단하고 정직하게 알린다 (거짓 성공 보고 금지).
  - 컴파일 실패 시 최대 N회까지 코드를 재생성할 수 있으나, 무한 루프는 금지.
  - 모든 결과에는 면책 문구가 붙는다 (V1.2 §6 PHASE 3).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .gateway import GatewayError, JobResult, QuantDingerGateway

logger = logging.getLogger(__name__)

DISCLAIMER_KO = "이 결과는 미래 수익을 보장하지 않습니다."

# smoke backtest 기본 구간: 짧게 (약 3개월)
SMOKE_DAYS = 90
# 정식 백테스트 기본 구간
FULL_DAYS = 730


# ─────────────────────────────────────────────────────────────
# 데이터 구조
# ─────────────────────────────────────────────────────────────
@dataclass
class StrategyProposal:
    """사용자가 승인하기 전의 전략 제안."""

    proposal_id: str
    description_ko: str
    code: str
    manifest: dict[str, Any] = field(default_factory=dict)
    compile_message: str = ""
    attempts: int = 1

    def target_symbols(self) -> list[str]:
        """manifest 에서 대상 종목 심볼을 뽑는다.

        실측 manifest 구조 (PHASE 3):
          universe = {"kind": "static", "instruments": [{"market","symbol","instrument_id"}]}
        """
        universe = (self.manifest or {}).get("universe") or {}
        if isinstance(universe, dict):
            items = universe.get("instruments") or []
        elif isinstance(universe, list):
            items = universe
        else:
            items = []
        out: list[str] = []
        for item in items:
            if isinstance(item, dict) and item.get("symbol"):
                out.append(str(item["symbol"]))
            elif isinstance(item, str):
                out.append(item)
        return out

    def summary_ko(self) -> str:
        symbols = self.target_symbols()
        freq = (self.manifest or {}).get("primaryFrequency") or "1d"
        direction = (self.manifest or {}).get("directionMode") or "long_only"
        direction_ko = {"long_only": "롱 온리", "long_short": "롱숏"}.get(direction, direction)
        targets = ", ".join(symbols) if symbols else "미지정"
        return (
            f"전략 컴파일을 통과했습니다. 대상은 {targets}, 주기는 {freq}, "
            f"방향은 {direction_ko} 입니다."
        )


@dataclass
class BacktestReport:
    """백테스트 결과 (음성 보고용)."""

    job_id: str
    ok: bool
    status: str
    start_date: str
    end_date: str
    initial_capital: float
    metrics: dict[str, Any] = field(default_factory=dict)
    audit_passed: bool | None = None
    error: str | None = None

    # ── 음성 보고 ────────────────────────────────────────
    def to_korean(self, *, smoke: bool = True) -> str:
        """음성으로 읽어 줄 한국어 요약을 만든다.

        숫자는 반올림하고, 읽기 좋게 문장으로 만든다.
        """
        if not self.ok:
            reason = self.error or self.status
            return f"백테스트가 실패했습니다. 사유는 {reason} 입니다. {DISCLAIMER_KO}"

        m = self.metrics

        def pct(key: str, default: str = "알 수 없음") -> str:
            v = m.get(key)
            if v is None:
                return default
            try:
                return f"{float(v):+.2f}퍼센트"
            except (TypeError, ValueError):
                return default

        def num(key: str, default: str = "알 수 없음") -> str:
            v = m.get(key)
            if v is None:
                return default
            try:
                return f"{float(v):.2f}"
            except (TypeError, ValueError):
                return default

        parts = []
        if smoke:
            parts.append("짧은 구간 시험 백테스트 결과입니다.")
        else:
            parts.append("정식 백테스트 결과입니다.")

        parts.append(f"기간은 {self.start_date} 부터 {self.end_date} 까지입니다.")
        parts.append(f"총수익률은 {pct('totalReturn')}.")
        parts.append(f"최대 낙폭은 {pct('maxDrawdown')}.")
        parts.append(f"샤프 지수는 {num('sharpeRatio')}.")

        win = m.get("winRate")
        if win is not None:
            parts.append(f"승률은 {float(win):.1f}퍼센트.")
        trades = m.get("totalTrades")
        if trades is not None:
            parts.append(f"총 {int(trades)}회 거래했습니다.")

        final_eq = m.get("finalEquity")
        if final_eq is not None:
            parts.append(f"최종 자산은 {float(final_eq):,.0f}달러입니다.")

        if self.audit_passed is False:
            parts.append("주의, 자산 대조 검증에 실패했습니다. 결과를 신뢰하지 마세요.")

        parts.append(DISCLAIMER_KO)
        return " ".join(parts)

    def to_markdown(self, *, smoke: bool = True) -> str:
        m = self.metrics
        title = "smoke 백테스트" if smoke else "정식 백테스트"
        if not self.ok:
            return f"## {title} — 실패\n\n- 사유: `{self.error or self.status}`\n\n> {DISCLAIMER_KO}"
        return (
            f"## {title} 결과\n\n"
            f"- 기간: {self.start_date} ~ {self.end_date}\n"
            f"- 초기 자본: ${self.initial_capital:,.0f}\n"
            f"- 총수익률: {m.get('totalReturn')}\n"
            f"- 연환산 수익률: {m.get('annualizedReturn')}\n"
            f"- 최대 낙폭(MDD): {m.get('maxDrawdown')}\n"
            f"- 샤프: {m.get('sharpeRatio')} / 소르티노: {m.get('sortinoRatio')}\n"
            f"- 칼마: {m.get('calmarRatio')}\n"
            f"- 승률: {m.get('winRate')}\n"
            f"- 거래 횟수: {m.get('totalTrades')} (이익 {m.get('winningTrades')}, 손실 {m.get('losingTrades')})\n"
            f"- 평균 이익: {m.get('avgWin')} / 평균 손실: {m.get('avgLoss')}\n"
            f"- 손익비: {m.get('profitFactor')}\n"
            f"- 최종 자산: ${m.get('finalEquity')}\n"
            f"- 커미션 합계: ${m.get('totalCommission')}\n"
            f"- 벤치마크 대비: {m.get('excessReturn')}\n"
            f"- 감사(audit): {'통과' if self.audit_passed else '실패/미확인'}\n\n"
            f"> {DISCLAIMER_KO}"
        )


# ─────────────────────────────────────────────────────────────
# 워크플로우
# ─────────────────────────────────────────────────────────────
CodeGenerator = Callable[[str, str | None], str]
"""자연어 설명 (+이전 오류) → Strategy API V2 코드 문자열."""


class StrategyWorkflow:
    """자연어 → 코드 → 컴파일 → smoke → (승인) → 정식 백테스트/저장."""

    def __init__(
        self,
        gateway: QuantDingerGateway,
        code_generator: CodeGenerator,
        *,
        max_compile_attempts: int = 3,
    ):
        self.gw = gateway
        self.generate_code = code_generator
        self.max_compile_attempts = max_compile_attempts

    # ── 1~3 단계: 설명 → 코드 → 컴파일 ──────────────────
    def propose(self, description_ko: str) -> StrategyProposal:
        """전략을 제안한다 (컴파일 검증까지). 저장/실행은 하지 않는다."""
        proposal_id = f"prop-{uuid.uuid4().hex[:12]}"
        last_error: str | None = None
        code = ""

        for attempt in range(1, self.max_compile_attempts + 1):
            code = self.generate_code(description_ko, last_error)
            try:
                result = self.gw.compile_strategy(
                    code, idem=f"{proposal_id}-compile-{attempt}"
                )
            except GatewayError as exc:
                last_error = str(exc)
                logger.warning("컴파일 실패 (시도 %d): %s", attempt, last_error)
                continue

            logger.info("컴파일 성공 (시도 %d), manifest=%s", attempt, result.manifest)
            return StrategyProposal(
                proposal_id=proposal_id,
                description_ko=description_ko,
                code=code,
                manifest=result.manifest,
                compile_message=result.message,
                attempts=attempt,
            )

        raise RuntimeError(
            f"전략 컴파일에 {self.max_compile_attempts}회 실패했습니다. 마지막 오류: {last_error}"
        )

    # ── 4 단계: smoke 백테스트 ───────────────────────────
    def smoke_backtest(
        self,
        proposal: StrategyProposal,
        *,
        end_date: date | None = None,
        days: int = SMOKE_DAYS,
        initial_capital: float = 10_000.0,
        params: dict[str, Any] | None = None,
        timeout_s: float = 240.0,
    ) -> BacktestReport:
        end = end_date or (date.today() - timedelta(days=1))
        start = end - timedelta(days=days)
        return self._run_backtest(
            proposal,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            initial_capital=initial_capital,
            params=params,
            timeout_s=timeout_s,
            tag="smoke",
        )

    # ── 6 단계: 사용자 승인 후 ───────────────────────────
    def full_backtest(
        self,
        proposal: StrategyProposal,
        *,
        approved: bool,
        end_date: date | None = None,
        days: int = FULL_DAYS,
        initial_capital: float = 10_000.0,
        params: dict[str, Any] | None = None,
        timeout_s: float = 600.0,
    ) -> BacktestReport:
        """정식 백테스트. approved=False 면 실행하지 않는다."""
        if not approved:
            raise PermissionError("사용자 승인 없이 정식 백테스트를 실행할 수 없습니다.")
        end = end_date or (date.today() - timedelta(days=1))
        start = end - timedelta(days=days)
        return self._run_backtest(
            proposal,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            initial_capital=initial_capital,
            params=params,
            timeout_s=timeout_s,
            tag="full",
        )

    def save(
        self, proposal: StrategyProposal, *, name: str, approved: bool
    ) -> dict[str, Any]:
        """전략 저장. approved=False 면 저장하지 않는다."""
        if not approved:
            raise PermissionError("사용자 승인 없이 전략을 저장할 수 없습니다.")
        return self.gw.save_strategy_source(
            name=name, code=proposal.code, idem=f"{proposal.proposal_id}-save"
        )

    # ── 내부 ─────────────────────────────────────────────
    def _run_backtest(
        self,
        proposal: StrategyProposal,
        *,
        start_date: str,
        end_date: str,
        initial_capital: float,
        params: dict[str, Any] | None,
        timeout_s: float,
        tag: str,
    ) -> BacktestReport:
        idem = f"{proposal.proposal_id}-{tag}"
        try:
            job_id = self.gw.run_backtest(
                proposal.code,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                params=params,
                idem=idem,
            )
        except GatewayError as exc:
            return BacktestReport(
                job_id="",
                ok=False,
                status="submit_failed",
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                error=str(exc),
            )

        job: JobResult = self.gw.wait_for_job(job_id, timeout_s=timeout_s)
        if not job.succeeded:
            return BacktestReport(
                job_id=job_id,
                ok=False,
                status=job.status,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                error=job.error or f"상태={job.status}",
            )

        result = job.result or {}
        audit = result.get("audit") or {}
        return BacktestReport(
            job_id=job_id,
            ok=True,
            status=job.status,
            start_date=start_date,
            end_date=end_date,
            initial_capital=initial_capital,
            metrics=result,
            audit_passed=audit.get("passed"),
        )


# ─────────────────────────────────────────────────────────────
# 계약/템플릿 로더 (프롬프트 구성용)
# ─────────────────────────────────────────────────────────────
_TEMPLATES = __import__("pathlib").Path(__file__).resolve().parent / "templates"


def load_authoring_contract() -> dict[str, Any]:
    return json.loads((_TEMPLATES / "authoring-contract.json").read_text(encoding="utf-8"))


def load_starter_template() -> str:
    return (_TEMPLATES / "ma_trend.py").read_text(encoding="utf-8")
