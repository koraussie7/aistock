"""PHASE 2 조회 전용 연결 점검 도구.

용도: quantdinger-mcp 가 실제로 응답하는지, 어떤 도구가 노출되는지,
      대표 조회 3종(get_price / get_account_snapshot / list_account_positions)이
      호출 가능한지 확인한다.

실행:
  cd voice-agent
  QUANTDINGER_MCP_URL=http://127.0.0.1:7800/mcp \\
  .venv/bin/python -m integrations.quantdinger.probe

종료 코드: 0 = 정상, 1 = 문제 발견
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "voice-agent"))

from integrations.quantdinger.client import (  # noqa: E402
    READONLY_TOOLS,
    REQUIRED_READONLY_DEMOS,
    WRITE_TOOLS,
)

MCP_URL = os.getenv("QUANTDINGER_MCP_URL", "http://127.0.0.1:7800/mcp")
# 실제 입력 스키마 (quantdinger-mcp 0.6.0 에서 추출):
#   get_price(market, symbol)   market 예: USStock (US 아님)
#   get_account_snapshot(credential_id)            credential_id 필수
#   list_account_positions(credential_id, market_type='')
#   list_trading_accounts()                        → credential_id 목록 확보용
# 실제 market 값: USStock / HKStock / Crypto / Forex / Futures / MOEX
PROBE_MARKET = os.getenv("PROBE_MARKET", "USStock")
PROBE_SYMBOL = os.getenv("PROBE_SYMBOL", "TSLA")


async def _call_tool(tool, args: dict):
    """LiveKit MCP 도구 호출.

    livekit-agents 1.9.1 은 MCP 도구를 raw_arguments(dict) 를 받는
    호출 가능 객체로 감싼다. 일반 함수/딕셔너리 반환도 함께 처리한다.
    """
    fn = getattr(tool, "__call__", None)
    if fn is None:
        return None
    try:
        return await tool(args)
    except TypeError:
        # 일부 버전은 키워드 인자 형태를 받는다.
        return await tool(**args)


def _name_of(tool) -> str | None:
    info = getattr(tool, "info", None)
    return getattr(info, "name", None) or getattr(tool, "__name__", None)


async def main() -> int:
    from livekit.agents import mcp

    toolset = mcp.MCPToolset(
        id="phase2-probe",
        mcp_server=mcp.MCPServerHTTP(
            url=MCP_URL,
            transport_type="streamable_http",
            allowed_tools=list(READONLY_TOOLS),
            client_session_timeout_seconds=20,
        ),
    )
    print(f"[1/3] MCP 연결 시도: {MCP_URL}")
    try:
        await toolset.setup()
    except Exception as exc:
        print(f"  ✗ 연결 실패: {exc}")
        return 1

    try:
        names = sorted(n for n in (_name_of(t) for t in toolset.tools) if n)
        print(f"  ✓ 연결 성공, 노출 도구 {len(names)}개")

        leaked = sorted(set(names) & WRITE_TOOLS)
        if leaked:
            print(f"  ✗ 치명적: 쓰기 도구 노출 {leaked}")
            return 1
        print("  ✓ 쓰기/거래 도구 노출 없음")

        missing = [t for t in REQUIRED_READONLY_DEMOS if t not in names]
        if missing:
            print(f"  ✗ PHASE 2 필수 조회 도구 누락: {missing}")
            return 1
        print(f"  ✓ 필수 조회 도구 3종 존재: {list(REQUIRED_READONLY_DEMOS)}")

        by_name = {_name_of(t): t for t in toolset.tools}
        print("[2/3] 대표 조회 호출 (실제 입력 스키마 기준)")

        async def call(name: str, args: dict):
            tool = by_name.get(name)
            if tool is None:
                print(f"  - {name}: 노출되지 않음(건너뜀)")
                return None
            try:
                result = await _call_tool(tool, args)
                preview = json.dumps(result, ensure_ascii=False, default=str)[:200]
                print(f"  ✓ {name}: {preview}")
                return result
            except Exception as exc:
                # 백엔드 미가동/더미 토큰이면 실패 — 예상된 결과.
                print(f"  ! {name}: 호출 실패 → {type(exc).__name__}: {str(exc)[:160]}")
                return None

        await call("whoami", {})
        await call("get_price", {"market": PROBE_MARKET, "symbol": PROBE_SYMBOL})

        # 계좌 조회는 credential_id 가 먼저 필요하다.
        accounts = await call("list_trading_accounts", {})
        credential_id = None
        if isinstance(accounts, dict):
            items = accounts.get("data") or accounts.get("accounts") or accounts.get("items")
            if isinstance(items, list) and items:
                first = items[0]
                credential_id = first.get("id") or first.get("credential_id")
        if credential_id is None:
            print("  - credential_id 확보 실패 → 계좌 조회 생략 (브로커 자격증명 미설정)")
        else:
            await call("get_account_snapshot", {"credential_id": int(credential_id)})
            await call("list_account_positions", {"credential_id": int(credential_id)})

        print("[3/3] 결과 요약")
        print("  MCP 연결/스코프 강제: OK")
        print("  실제 데이터 조회: QuantDinger 백엔드 + 유효 토큰 필요")
        return 0
    finally:
        await toolset.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
