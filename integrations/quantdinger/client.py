"""QuantDinger MCP 클라이언트 (PHASE 2) — 조회 전용.

설계 원칙 (V1.2)
  1. 3중 방어: (a) 서버 측 Agent Gateway scope, (b) MCP 서버 측 token scope,
     (c) 이 클라이언트의 allowed_tools allowlist.
  2. 도구 이름은 quantdinger-mcp 0.6.0 의 실제 MCP_TOOL_NAMES 에서 가져온다.
  3. 정책 파일(config/agent-tokens.yaml)을 단일 진실 공급원(source of truth)으로 쓴다.
  4. 이 모듈은 "조회 전용". 쓰기 도구는 노출 자체를 하지 않는다.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

POLICY_PATH = Path(__file__).resolve().parents[2] / "config" / "agent-tokens.yaml"


@lru_cache(maxsize=1)
def load_token_policy(path: Path | str | None = None) -> dict[str, Any]:
    """Agent Token 정책 YAML 을 읽는다."""
    p = Path(path) if path else POLICY_PATH
    with p.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _token_entry(name: str) -> dict[str, Any]:
    for entry in load_token_policy().get("tokens", []):
        if entry.get("name") == name:
            return entry
    raise KeyError(f"토큰 정책에 '{name}' 이(가) 없습니다: {POLICY_PATH}")


# ── 정책에서 파생한 상수 (테스트에서 재사용) ──────────────────
def _readonly_allowed() -> tuple[str, ...]:
    return tuple(_token_entry("voice-readonly")["allowed_tools"])


def _write_tools() -> frozenset[str]:
    return frozenset(load_token_policy().get("write_tools", []))


READONLY_TOOLS: tuple[str, ...] = _readonly_allowed()
WRITE_TOOLS: frozenset[str] = _write_tools()


def assert_readonly_safe(tools: tuple[str, ...] | list[str] | None = None) -> None:
    """허용 목록에 쓰기 도구가 섞였는지 검사한다. 섞였다면 기동을 중단한다."""
    allowed = set(tools if tools is not None else READONLY_TOOLS)
    all_tools = set(load_token_policy().get("all_mcp_tools", []))
    leaked = allowed & WRITE_TOOLS
    if leaked:
        raise RuntimeError(f"readonly allowlist 에 쓰기 도구가 포함됨: {sorted(leaked)}")
    unknown = allowed - all_tools
    if unknown:
        raise RuntimeError(f"readonly allowlist 에 존재하지 않는 도구: {sorted(unknown)}")


def build_readonly_mcp_toolset(
    *,
    base_url: str,
    agent_token: str,
    mcp_url: str,
    mcp_auth_token: str = "",
    transport: str = "streamable_http",
    timeout: float = 30.0,
) -> list[Any]:
    """LiveKit AgentSession 에 넘길 MCP toolset 목록을 만든다 (조회 전용).

    Args:
        base_url: QuantDinger 웹/게이트웨이 주소 (예: http://127.0.0.1:8888)
        agent_token: qd_agent_... (voice-readonly)
        mcp_url: quantdinger-mcp 의 streamable-http 엔드포인트 (/mcp)
        mcp_auth_token: MCP 리스너 자체의 bearer 토큰 (non-loopback 바인딩 시 필수)
        transport: 'streamable_http' | 'sse'
    """
    from livekit.agents import mcp

    assert_readonly_safe()

    headers: dict[str, str] = {}
    if mcp_auth_token:
        # quantdinger-mcp 는 non-loopback 바인딩 시 자체 bearer 인증을 요구한다.
        # 이 토큰은 Agent Gateway 토큰과 달라야 한다.
        headers["Authorization"] = f"Bearer {mcp_auth_token}"

    server = mcp.MCPServerHTTP(
        url=mcp_url,
        transport_type=transport,  # type: ignore[arg-type]
        allowed_tools=list(READONLY_TOOLS),
        headers=headers or None,
        client_session_timeout_seconds=timeout,
    )
    logger.info(
        "QuantDinger MCP 준비 (readonly): url=%s transport=%s tools=%d base=%s",
        mcp_url,
        transport,
        len(READONLY_TOOLS),
        base_url,
    )
    return [mcp.MCPToolset(id="quantdinger-readonly", mcp_server=server)]


# ── PHASE 2 진입 시 실제로 호출할 대표 조회 3종 ─────────────────
REQUIRED_READONLY_DEMOS: tuple[str, ...] = (
    "get_price",            # 관심 종목 현재가
    "get_account_snapshot",  # 계좌 잔고
    "list_account_positions",  # 보유 포지션
)
