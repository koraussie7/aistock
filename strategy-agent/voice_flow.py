"""PHASE 3 — 승인 워크플로우와 음성 대화 흐름.

V1.2 §6 PHASE 3 의 6단계를 대화 단위로 관리한다:

  IDLE ──(전략 설명)──▶ PROPOSED ──(승인)──▶ SMOKE_DONE ──(승인)──▶ FULL_DONE ──(승인)──▶ SAVED
                            │                    │
                        (거절/수정)          (거절)

핵심 안전장치
  - 승인 없이는 정식 백테스트도 전략 저장도 실행되지 않는다.
  - 승인 표현은 명시적이어야 한다("응", "좋아", "승인", "해줘"). 애매하면 재확인.
  - 언제든 "취소" 로 IDLE 복귀.
  - 각 단계 전환마다 감사 로그를 남긴다.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .workflow import BacktestReport, StrategyProposal, StrategyWorkflow

logger = logging.getLogger(__name__)


class Stage(str, Enum):
    IDLE = "idle"
    PROPOSED = "proposed"          # 컴파일까지 통과, smoke 대기
    SMOKE_DONE = "smoke_done"      # smoke 결과 보고됨, 정식 백테스트 승인 대기
    FULL_DONE = "full_done"        # 정식 결과 보고됨, 저장 승인 대기
    SAVED = "saved"                # 저장 완료
    CANCELLED = "cancelled"


# 명시적 승인/거절/취소 표현
_APPROVE = ("승인", "좋아", "좋습니다", "응", "네", "그래", "진행", "해줘", "실행", "오케이", "ok")
_REJECT = (
    "아니", "아니요", "싫어", "안돼", "안 돼", "거절", "다시", "수정", "바꿔",
    "않아", "않습니다", "안 좋", "안좋", "하지 마", "하지마",
)
_CANCEL = ("취소", "그만", "중단", "끝", "됐어")


def parse_decision(text: str) -> str:
    """사용자 발화를 approve / reject / cancel / unclear 로 분류한다.

    안전 원칙: **거절/부정 신호가 하나라도 있으면 승인으로 보지 않는다.**
    ("좋아 근데 아니야", "안 좋아" 같은 혼합 표현이 승인으로 새면 안 된다.)
    """
    t = re.sub(r"\s+", " ", text.lower()).strip()
    if not t:
        return "unclear"

    if any(k in t for k in _CANCEL):
        return "cancel"

    has_reject = any(k in t for k in _REJECT)
    has_approve = any(k in t for k in _APPROVE)
    has_neg = bool(re.search(r"(안|않|못|하지\s*마|ㄴㄴ|no)", t))

    # 거절 표현이 있으면 무조건 거절 (혼합 표현 포함)
    if has_reject:
        return "reject"
    # 승인 단어 + 부정 → 거절로 본다 ("안 좋아", "좋지 않아")
    if has_neg and has_approve:
        return "reject"
    if has_neg:
        return "unclear"
    if has_approve:
        return "approve"
    return "unclear"


# ─────────────────────────────────────────────────────────────
# 음성 안내 문구
# ─────────────────────────────────────────────────────────────
MSG_ASK_DESCRIPTION = "어떤 전략을 만들어 볼까요? 자연스럽게 설명해 주세요."
MSG_PROPOSED = "지금부터 짧은 구간으로 시험 백테스트를 돌려볼게요. 진행할까요?"
MSG_FULL_ASK = (
    "시험 결과를 확인하셨다면, 더 긴 구간으로 정식 백테스트를 진행할 수 있습니다. "
    "진행할까요? 아니면 전략을 수정하시겠어요?"
)
MSG_SAVE_ASK = "이 전략을 저장할까요? 저장하면 나중에 다시 쓸 수 있습니다."
MSG_CANCELLED = "알겠습니다. 전략 생성을 취소했습니다."
MSG_REJECTED = "알겠습니다. 어떤 부분을 바꾸고 싶으신지 말씀해 주세요."
MSG_UNCLEAR = "죄송해요, 승인인지 아닌지 확실치 않아요. '승인' 또는 '취소' 로 말씀해 주세요."
MSG_NO_APPROVAL = "승인 없이는 실행하지 않습니다."


@dataclass
class AuditEntry:
    ts: float
    stage: str
    action: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionState:
    session_id: str
    stage: Stage = Stage.IDLE
    proposal: StrategyProposal | None = None
    smoke: BacktestReport | None = None
    full: BacktestReport | None = None
    saved_name: str | None = None
    audit: list[AuditEntry] = field(default_factory=list)

    def log(self, action: str, **detail: Any) -> None:
        self.audit.append(
            AuditEntry(ts=time.time(), stage=self.stage.value, action=action, detail=detail)
        )
        logger.info("[%s] %s %s", self.stage.value, action, detail or "")


class StrategyVoiceFlow:
    """음성 대화로 전략 생성 전 과정을 진행한다.

    사용:
        flow = StrategyVoiceFlow(workflow)
        say = flow.handle_text(text, session)
        # say 를 TTS 로 읽어 준다
    """

    def __init__(self, workflow: StrategyWorkflow):
        self.wf = workflow
        self._sessions: dict[str, SessionState] = {}

    def session(self, session_id: str) -> SessionState:
        if session_id not in self._sessions:
            self._sessions[session_id] = SessionState(session_id=session_id)
        return self._sessions[session_id]

    # ── 진입점 ───────────────────────────────────────────
    def start(self, session_id: str | None = None) -> tuple[str, str]:
        sid = session_id or f"strat-{uuid.uuid4().hex[:12]}"
        st = self.session(sid)
        st.stage = Stage.IDLE
        st.log("start")
        return sid, MSG_ASK_DESCRIPTION

    def handle_text(self, session_id: str, text: str) -> str:
        """한 번의 발화를 처리하고 음성 응답 문구를 반환한다."""
        st = self.session(session_id)

        if st.stage in (Stage.IDLE, Stage.CANCELLED):
            return self._handle_description(st, text)
        if st.stage == Stage.PROPOSED:
            return self._handle_approve_smoke(st, text)
        if st.stage == Stage.SMOKE_DONE:
            return self._handle_approve_full(st, text)
        if st.stage == Stage.FULL_DONE:
            return self._handle_approve_save(st, text)
        return MSG_ASK_DESCRIPTION

    # ── 단계별 처리 ──────────────────────────────────────
    def _handle_description(self, st: SessionState, description: str) -> str:
        decision = parse_decision(description)
        if decision == "cancel":
            return MSG_CANCELLED

        st.log("generate", description=description[:200])
        try:
            proposal = self.wf.propose(description)
        except Exception as exc:
            st.log("generate_failed", error=str(exc))
            return (
                f"전략 코드를 만드는 데 실패했습니다. "
                f"사유는 {str(exc)[:120]} 입니다. 설명을 조금 바꿔 다시 말씀해 주세요."
            )

        st.proposal = proposal
        st.stage = Stage.PROPOSED
        st.log("proposed", proposal_id=proposal.proposal_id, attempts=proposal.attempts)
        return f"{proposal.summary_ko()} {MSG_PROPOSED}"

    def _handle_approve_smoke(self, st: SessionState, text: str) -> str:
        d = parse_decision(text)
        if d == "cancel":
            st.stage = Stage.CANCELLED
            st.log("cancelled")
            return MSG_CANCELLED
        if d == "reject":
            st.log("rejected", step="smoke")
            return MSG_REJECTED
        if d != "approve":
            return MSG_UNCLEAR

        st.log("smoke_start", proposal_id=st.proposal.proposal_id if st.proposal else None)
        try:
            report = self.wf.smoke_backtest(st.proposal)  # type: ignore[arg-type]
        except Exception as exc:
            st.log("smoke_failed", error=str(exc))
            return f"시험 백테스트 중 문제가 생겼습니다. 사유는 {str(exc)[:120]} 입니다."

        st.smoke = report
        st.stage = Stage.SMOKE_DONE
        st.log("smoke_done", ok=report.ok, job_id=report.job_id)
        return f"{report.to_korean(smoke=True)} {MSG_FULL_ASK}"

    def _handle_approve_full(self, st: SessionState, text: str) -> str:
        d = parse_decision(text)
        if d == "cancel":
            st.stage = Stage.CANCELLED
            st.log("cancelled")
            return MSG_CANCELLED
        if d == "reject":
            st.stage = Stage.PROPOSED
            st.log("rejected", step="full")
            return f"{MSG_REJECTED} {MSG_PROPOSED}"
        if d != "approve":
            return MSG_UNCLEAR

        st.log("full_start")
        try:
            report = self.wf.full_backtest(st.proposal, approved=True)  # type: ignore[arg-type]
        except Exception as exc:
            st.log("full_failed", error=str(exc))
            return f"정식 백테스트 중 문제가 생겼습니다. 사유는 {str(exc)[:120]} 입니다."

        st.full = report
        st.stage = Stage.FULL_DONE
        st.log("full_done", ok=report.ok, job_id=report.job_id)
        return f"{report.to_korean(smoke=False)} {MSG_SAVE_ASK}"

    def _handle_approve_save(self, st: SessionState, text: str) -> str:
        d = parse_decision(text)
        if d in ("cancel", "reject"):
            st.stage = Stage.SMOKE_DONE
            st.log("save_declined")
            return "저장하지 않았습니다. 시험 단계로 돌아갑니다."
        if d != "approve":
            return MSG_UNCLEAR

        name = f"strategy-{st.proposal.proposal_id[-6:]}" if st.proposal else "strategy"
        try:
            result = self.wf.save(st.proposal, name=name, approved=True)  # type: ignore[arg-type]
        except PermissionError:
            st.log("save_denied_no_approval")
            return MSG_NO_APPROVAL
        except Exception as exc:
            st.log("save_failed", error=str(exc))
            return f"저장에 실패했습니다. 사유는 {str(exc)[:120]} 입니다."

        st.saved_name = result.get("name") or name
        st.stage = Stage.SAVED
        st.log("saved", name=st.saved_name)
        return (
            f"전략을 {st.saved_name} 이름으로 저장했습니다. "
            "실거래는 아직 비활성 상태이며, 모의매매는 다음 단계에서 연결됩니다."
        )

    # ── 조회 ─────────────────────────────────────────────
    def state(self, session_id: str) -> dict[str, Any]:
        st = self.session(session_id)
        return {
            "session_id": st.session_id,
            "stage": st.stage.value,
            "proposal_id": st.proposal.proposal_id if st.proposal else None,
            "smoke_ok": st.smoke.ok if st.smoke else None,
            "full_ok": st.full.ok if st.full else None,
            "saved_name": st.saved_name,
            "audit_events": len(st.audit),
        }
