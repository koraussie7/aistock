"""자연어 → Strategy API V2 코드 생성기.

핵심: 프롬프트에 **실제 authoring contract**(PHASE 3 실측)와 정답 템플릿을 그대로 넣는다.
      모델이 API 를 상상하지 않게 하려면 계약을 통째로 주는 것이 가장 안전하다.

생성된 코드는 반드시 Gateway `compile_strategy_code` 를 통과해야 하며,
여기서는 컴파일을 대신 판정하지 않는다 (검증은 워크플로우 책임).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DIR = Path(__file__).resolve().parent
_CONTRACT_PATH = _DIR.parent / "templates" / "authoring-contract.json"
_STARTER_PATH = _DIR.parent / "templates" / "ma_trend.py"

SYSTEM_PROMPT_KO = """당신은 QuantDinger Strategy API V2 전용 코드 생성기입니다.
사용자의 한국어 전략 설명을 실행 가능한 파이썬 전략 코드로 변환합니다.

반드시 지킬 것:
1. 아래 AUTHORING CONTRACT 를 엄격히 따른다. 존재하지 않는 함수나 필드를 만들지 않는다.
2. 코드만 출력한다. 설명, 마크다운 펜스(```), 인사말을 붙이지 않는다.
3. `initialize(context)` 와 `handle_data(context, data)` 두 핸들러를 반드시 정의한다.
4. 종목은 `g.symbol = "USStock:TSLA"` 처럼 `시장:심볼` 형식으로 지정한다.
   초기 관심 종목은 TSLA, NVDA, AAPL 이며 미국 주식이므로 시장은 USStock 이다.
5. 튜닝 가능한 값은 `# @param 이름 타입 기본값 설명 range=최소:최대:간격` 주석으로 노출한다.
6. 매매는 `order_target_percent(symbol, weight, reason=...)` 로만 한다. weight 는 0.0~1.0.
7. look-ahead bias 를 만들지 않는다. 미래 데이터를 참조하지 않는다.
8. 레버리지는 사용하지 않는다 (leverageAllowed=False). direction_mode 는 long_only 를 기본으로 한다.
9. 이전 시도에서 컴파일 오류가 있었다면 그 원인을 고쳐서 다시 낸다.
"""


def _load_contract() -> dict[str, Any]:
    return json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))


def _contract_brief() -> str:
    """프롬프트에 넣을 계약 요약 (토큰 절약을 위해 핵심만)."""
    data = _load_contract().get("data", {})
    parts = [
        "### REQUIRED",
        json.dumps(data.get("required"), ensure_ascii=False, indent=1)[:2500],
        "### FORBIDDEN",
        json.dumps(data.get("forbidden"), ensure_ascii=False, indent=1)[:1500],
        "### SYSTEM CONTRACT (발췌)",
        str(data.get("system_contract", ""))[:6000],
    ]
    return "\n".join(parts)


def build_messages(
    description_ko: str,
    previous_error: str | None = None,
    *,
    starter: str | None = None,
) -> list[dict[str, str]]:
    """LLM 메시지를 만든다."""
    starter_code = starter or _STARTER_PATH.read_text(encoding="utf-8")
    user = [
        "## AUTHORING CONTRACT",
        _contract_brief(),
        "",
        "## 참고: 컴파일을 통과한 정답 예시",
        "```python",
        starter_code.strip(),
        "```",
        "",
        "## 사용자 전략 설명",
        description_ko.strip(),
    ]
    if previous_error:
        user += [
            "",
            "## 이전 시도 실패 사유 (반드시 고칠 것)",
            previous_error.strip()[:1500],
        ]
    user += ["", "이제 위 계약을 만족하는 전략 코드만 출력하세요."]
    return [
        {"role": "system", "content": SYSTEM_PROMPT_KO},
        {"role": "user", "content": "\n".join(user)},
    ]


_FENCE_RE = re.compile(r"^```(?:python)?\s*|\s*```$", re.MULTILINE)


def strip_code_fences(text: str) -> str:
    """모델이 붙인 마크다운 펜스를 제거한다."""
    t = text.strip()
    t = _FENCE_RE.sub("", t).strip()
    return t


def validate_syntax(code: str) -> tuple[bool, str]:
    """로컬에서 문법만 먼저 검사한다 (컴파일 API 호출 전 저비용 필터)."""
    try:
        compile(code, "<strategy>", "exec")
        return True, ""
    except SyntaxError as exc:
        return False, f"SyntaxError: {exc.msg} (line {exc.lineno})"


def validate_contract_shape(code: str) -> tuple[bool, str]:
    """필수 요소가 코드에 있는지 최소 검사한다."""
    missing = []
    if "def initialize" not in code:
        missing.append("initialize(context)")
    if "def handle_data" not in code:
        missing.append("handle_data(context, data)")
    if "set_universe" not in code:
        missing.append("context.set_universe([...])")
    if "subscribe" not in code:
        missing.append("context.subscribe(...)")
    if missing:
        return False, "필수 요소 누락: " + ", ".join(missing)
    return True, ""


def make_openai_generator(
    model: str = "gpt-4.1-mini",
    *,
    api_key: str | None = None,
    max_tokens: int = 2000,
):
    """OpenAI 기반 코드 생성기 함수를 만든다 (workflow.CodeGenerator 호환)."""

    def generate(description_ko: str, previous_error: str | None) -> str:
        from openai import OpenAI

        client = OpenAI(api_key=api_key)
        resp = client.chat.completions.create(
            model=model,
            messages=build_messages(description_ko, previous_error),  # type: ignore[arg-type]
            temperature=0.2,
            max_tokens=max_tokens,
        )
        raw = resp.choices[0].message.content or ""
        code = strip_code_fences(raw)

        ok, err = validate_syntax(code)
        if not ok:
            raise ValueError(f"생성 코드 문법 오류: {err}")
        ok, err = validate_contract_shape(code)
        if not ok:
            raise ValueError(f"생성 코드 계약 미충족: {err}")
        return code

    return generate


def make_static_generator(code: str):
    """테스트/데모용 고정 코드 생성기."""

    def generate(description_ko: str, previous_error: str | None) -> str:
        return code

    return generate
