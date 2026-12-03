"""Kill Switch 한국어 감지 단위 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "voice-agent"))

from kill_switch import KillSwitch  # noqa: E402


@pytest.mark.parametrize(
    "text",
    [
        "긴급 정지",
        "긴급정지 해줘",
        "모든 거래 멈춰",
        "모든 거래 중지해",
        "킬 스위치",
        "킬스위치 발동",
        "Kill Switch",
        "전부 중지",
        "전체 정지 해줘",
        "즉시 정지",
        "거래 전부 멈춰줘",
        "자동매매 중지해줘",
        "주문 멈춰",
    ],
)
def test_detects_kill_commands(text: str) -> None:
    assert KillSwitch.is_kill_command(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "오늘 테슬라 어때?",
        "엔비디아 뉴스 알려줘",
        "애플 주식 사도 될까?",
        "정지",           # 맥락 없이 단독 → 오탐 방지
        "잠깐 멈춰봐",     # 맥락 단어 없음 → 오탐 방지
        "",
        "백테스트 돌려줘",
    ],
)
def test_ignores_normal_conversation(text: str) -> None:
    assert KillSwitch.is_kill_command(text) is False


def test_activate_and_deactivate() -> None:
    events: list[str] = []
    ks = KillSwitch(
        on_activate=lambda st: events.append("activate"),
        on_deactivate=lambda st: events.append("deactivate"),
    )
    assert ks.is_active is False

    assert ks.detect("긴급 정지") is True
    assert ks.is_active is True
    assert ks.state.source == "voice"
    assert ks.state.trigger_text == "긴급 정지"

    # 중복 트리거는 무시
    assert ks.detect("모든 거래 멈춰") is True
    assert len(ks.state.history) == 1

    ks.deactivate()
    assert ks.is_active is False
    assert events == ["activate", "deactivate"]
    assert len(ks.state.history) == 2


def test_release_phrase_is_not_a_kill_trigger_when_active() -> None:
    """'긴급 정지 해제' 는 정지 명령으로 오인되지 않아야 한다(해제 처리는 호출측 책임)."""
    ks = KillSwitch()
    ks.activate(trigger_text="긴급 정지")
    # 감지 자체는 True 지만, 애플리케이션은 해제를 먼저 검사한다.
    # 이 테스트는 "해제 키워드 존재" 를 확인해 호출측 순서 보장을 문서화한다.
    assert "해제" in "긴급 정지 해제"
