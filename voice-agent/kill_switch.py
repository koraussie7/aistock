"""Kill Switch — 한국어 긴급 정지 명령 감지 및 상태 관리.

V1.2 §7 요구사항:
  음성 명령 "긴급 정지", "모든 거래 멈춰", "Kill Switch" 등은
  일반 대화 흐름을 무시하고 최우선으로 처리한다.

PHASE 1 에서는 실제 거래가 없으므로 다음만 담당한다.
  1. 한국어 발화에서 정지 명령을 감지
  2. 세션 단위로 상태를 기록 (in-memory + 콜백)
  3. 에이전트가 즉시 응답할 수 있도록 신호 전달

PHASE 5 에서 Risk Engine / Execution Engine / QuantDinger emergency_stop
호출과 연결된다. 이 모듈의 인터페이스는 그때 확장되지만, 감지 로직은 유지된다.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Callable

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
# 정지 트리거 표현
# ─────────────────────────────────────────────────────────────
# 띄어쓰기/조사 변형을 흡수하기 위해 정규화 후 부분 일치로 검사한다.
# 너무 짧거나 흔한 단어("정지" 단독, "멈춰")는 오탐 위험이 있어 별도 처리한다.
_STRONG_PHRASES: tuple[str, ...] = (
    "긴급정지",
    "긴급 정지",
    "모든거래멈춰",
    "모든 거래 멈춰",
    "모든거래중지",
    "모든 거래 중지",
    "킬스위치",
    "킬 스위치",
    "killswitch",
    "kill switch",
    "전부중지",
    "전부 중지",
    "전체정지",
    "전체 정지",
    "거래전부멈춰",
    "거래 전부 멈춰",
    "즉시정지",
    "즉시 정지",
    "emergency stop",
    "emergencystop",
)

# 단독으로는 오탐이 많아, "거래/주문/매매" 같은 맥락 단어가 함께 있을 때만 정지로 본다.
_WEAK_PHRASES: tuple[str, ...] = ("멈춰", "중지", "정지", "스톱", "stop")
_WEAK_CONTEXT: tuple[str, ...] = ("거래", "주문", "매매", "자동", "전략", "모두", "전부", "다")


def _normalize(text: str) -> str:
    """소문자화 + 공백/구두점 정리."""
    t = text.lower().strip()
    t = re.sub(r"[^\w가-힣\s]", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t


@dataclass
class KillSwitchState:
    """세션 단위 Kill Switch 상태."""

    active: bool = False
    activated_at: float | None = None
    trigger_text: str | None = None
    source: str | None = None  # "voice" | "dashboard" | "auto"
    history: list[dict] = field(default_factory=list)

    def snapshot(self) -> dict:
        return {
            "active": self.active,
            "activated_at": self.activated_at,
            "trigger_text": self.trigger_text,
            "source": self.source,
            "events": len(self.history),
        }


class KillSwitch:
    """한국어 정지 명령 감지 + 상태 관리.

    사용 예 (PHASE 1, 에이전트 내부):
        ks = KillSwitch(on_activate=lambda st: ...)
        if ks.detect(user_text):
            await session.say("긴급 정지 명령을 접수했습니다.")
    """

    def __init__(
        self,
        *,
        on_activate: Callable[[KillSwitchState], None] | None = None,
        on_deactivate: Callable[[KillSwitchState], None] | None = None,
    ) -> None:
        self.state = KillSwitchState()
        self._on_activate = on_activate
        self._on_deactivate = on_deactivate

    # ── 감지 ──────────────────────────────────────────────
    @staticmethod
    def is_kill_command(text: str) -> bool:
        """발화가 정지 명령인지 판정한다."""
        if not text:
            return False
        norm = _normalize(text)
        compact = norm.replace(" ", "")

        for phrase in _STRONG_PHRASES:
            p = _normalize(phrase)
            if p in norm or p.replace(" ", "") in compact:
                return True

        # 약한 표현은 맥락 단어가 함께 있을 때만 인정
        has_weak = any(w in norm for w in _WEAK_PHRASES)
        has_context = any(c in norm for c in _WEAK_CONTEXT)
        return has_weak and has_context

    def detect(self, text: str, *, source: str = "voice") -> bool:
        """정지 명령이면 활성화하고 True 를 반환한다."""
        if not self.is_kill_command(text):
            return False
        self.activate(trigger_text=text, source=source)
        return True

    # ── 상태 변경 ─────────────────────────────────────────
    def activate(self, *, trigger_text: str | None = None, source: str = "voice") -> None:
        if self.state.active:
            logger.info("Kill Switch 이미 활성 상태 (재트리거 무시): %s", trigger_text)
            return
        self.state.active = True
        self.state.activated_at = time.time()
        self.state.trigger_text = trigger_text
        self.state.source = source
        event = {
            "event": "activate",
            "ts": self.state.activated_at,
            "trigger": trigger_text,
            "source": source,
        }
        self.state.history.append(event)
        logger.warning("KILL SWITCH ACTIVATED source=%s trigger=%r", source, trigger_text)
        if self._on_activate:
            self._on_activate(self.state)

    def deactivate(self, *, source: str = "voice") -> None:
        if not self.state.active:
            return
        self.state.active = False
        self.state.activated_at = None
        self.state.trigger_text = None
        self.state.source = None
        self.state.history.append({"event": "deactivate", "ts": time.time(), "source": source})
        logger.warning("KILL SWITCH DEACTIVATED source=%s", source)
        if self._on_deactivate:
            self._on_deactivate(self.state)

    # ── 조회 ──────────────────────────────────────────────
    @property
    def is_active(self) -> bool:
        return self.state.active


# ─────────────────────────────────────────────────────────────
# 모듈 단위 기본 인스턴스 (PHASE 1: 프로세스 전역 1개)
# PHASE 5 에서 세션/사용자 단위로 분리한다.
# ─────────────────────────────────────────────────────────────
_global_kill_switch = KillSwitch()


def get_kill_switch() -> KillSwitch:
    return _global_kill_switch


def is_kill_switch_active() -> bool:
    return _global_kill_switch.is_active
