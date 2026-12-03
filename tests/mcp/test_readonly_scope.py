"""PHASE 2 — QuantDinger MCP 조회 전용 scope 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests -v

두 종류:
  1. 정적 테스트: 정책 YAML ↔ 실제 quantdinger-mcp 도구 목록 일치, allowlist 안전성
  2. 통합 테스트: 실제 quantdinger-mcp 서버에 연결해 노출 도구를 확인 (서버 없으면 skip)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "voice-agent"))

POLICY = yaml.safe_load((ROOT / "config" / "agent-tokens.yaml").read_text(encoding="utf-8"))

# quantdinger-mcp 0.6.0 이 실제로 노출하는 도구 (검증된 ground truth)
ACTUAL_SERVER_TOOLS = {
    "add_watchlist", "cancel_job", "cancel_open_paper_orders", "check_health",
    "compile_strategy_code", "create_signal_alert", "create_strategy",
    "delete_signal_alert", "emergency_stop_trading", "get_account_snapshot",
    "get_factor", "get_indicator", "get_indicator_authoring_contract", "get_job",
    "get_klines", "get_price", "get_strategy", "get_strategy_authoring_contract",
    "get_strategy_source", "get_universe", "link_indicator_config",
    "list_account_positions", "list_agent_quick_trades", "list_factors",
    "list_indicators", "list_jobs", "list_markets", "list_paper_orders",
    "list_portfolio_positions", "list_signal_alerts", "list_strategies",
    "list_strategy_pending_orders", "list_strategy_positions",
    "list_strategy_source_versions", "list_strategy_sources",
    "list_strategy_templates", "list_strategy_trades", "list_trading_accounts",
    "list_universe_members", "list_universes", "list_watchlist",
    "place_quick_order", "remove_watchlist", "restore_strategy_source_version",
    "run_signal_alert", "runtime_overview", "save_indicator",
    "save_strategy_source", "search_symbols", "set_signal_alert_status",
    "stop_strategy", "stream_job_until_done", "submit_backtest",
    "update_signal_alert", "update_strategy", "validate_indicator_code",
    "wait_for_job", "whoami",
}


def _token(name: str) -> dict:
    return next(t for t in POLICY["tokens"] if t["name"] == name)


# ── 1. 정적 테스트 ────────────────────────────────────────────
def test_policy_tool_list_matches_server() -> None:
    """정책의 all_mcp_tools 가 실제 서버 도구와 정확히 일치해야 한다."""
    declared = set(POLICY["all_mcp_tools"])
    assert declared == ACTUAL_SERVER_TOOLS, {
        "정책에만 있음": sorted(declared - ACTUAL_SERVER_TOOLS),
        "서버에만 있음": sorted(ACTUAL_SERVER_TOOLS - declared),
    }


def test_readonly_allowlist_has_no_write_tools() -> None:
    """voice-readonly 허용 목록에 쓰기 도구가 절대 없어야 한다."""
    allowed = set(_token("voice-readonly")["allowed_tools"])
    write = set(POLICY["write_tools"])
    assert not (allowed & write), f"쓰기 도구 누출: {sorted(allowed & write)}"


def test_readonly_allowlist_tools_exist() -> None:
    allowed = set(_token("voice-readonly")["allowed_tools"])
    assert not (allowed - ACTUAL_SERVER_TOOLS)


def test_readonly_has_no_trading_tools() -> None:
    """거래성 도구는 어떤 경우에도 readonly 에 포함되지 않는다."""
    allowed = set(_token("voice-readonly")["allowed_tools"])
    trading = {
        "place_quick_order", "emergency_stop_trading", "stop_strategy",
        "cancel_open_paper_orders", "submit_backtest", "create_strategy",
    }
    assert not (allowed & trading)


def test_write_tools_list_matches_reality() -> None:
    write = set(POLICY["write_tools"])
    assert write <= ACTUAL_SERVER_TOOLS
    # 대표 거래 도구가 반드시 쓰기로 분류되어야 한다
    for t in ("place_quick_order", "emergency_stop_trading", "submit_backtest"):
        assert t in write


def test_live_token_forbidden_before_phase8() -> None:
    live = _token("voice-live")
    assert live["issued_in_phase"] == 8
    assert live["force_flags"]["requires_risk_engine"] is True
    assert live["force_flags"]["requires_user_approval_per_order"] is True


def test_all_scopes_never_include_withdraw() -> None:
    for t in POLICY["tokens"]:
        for tool in t["allowed_tools"]:
            assert "withdraw" not in tool and "transfer" not in tool


def test_assert_readonly_safe_passes() -> None:
    from integrations.quantdinger.client import assert_readonly_safe

    assert_readonly_safe()


def test_assert_readonly_safe_rejects_write_tools() -> None:
    from integrations.quantdinger.client import assert_readonly_safe

    with pytest.raises(RuntimeError, match="쓰기 도구"):
        assert_readonly_safe(["get_price", "place_quick_order"])


def test_assert_readonly_safe_rejects_unknown() -> None:
    from integrations.quantdinger.client import assert_readonly_safe

    with pytest.raises(RuntimeError, match="존재하지 않는"):
        assert_readonly_safe(["get_price", "get_quote"])  # PHASE 1 placeholder


# ── 2. 통합 테스트 (실제 MCP 서버 필요) ───────────────────────
MCP_URL = os.getenv("QUANTDINGER_MCP_URL", "http://127.0.0.1:7800/mcp")


@pytest.mark.asyncio
async def test_live_readonly_toolset_exposes_only_read_tools() -> None:
    """실제 quantdinger-mcp 서버에 연결해 allowlist 가 강제되는지 확인."""
    from livekit.agents import mcp

    from integrations.quantdinger.client import READONLY_TOOLS, WRITE_TOOLS

    toolset = mcp.MCPToolset(
        id="test-ro",
        mcp_server=mcp.MCPServerHTTP(
            url=MCP_URL,
            transport_type="streamable_http",
            allowed_tools=list(READONLY_TOOLS),
            client_session_timeout_seconds=20,
        ),
    )
    try:
        await toolset.setup()
    except Exception as exc:  # 서버 미기동 시 skip
        pytest.skip(f"MCP 서버 미가동: {exc}")

    try:
        names = {getattr(getattr(t, "info", None), "name", None) for t in toolset.tools}
        assert names <= set(READONLY_TOOLS)
        assert not (names & WRITE_TOOLS), f"쓰기 도구 노출: {sorted(names & WRITE_TOOLS)}"
        # PHASE 2 대표 조회 도구 3종이 반드시 포함
        for required in ("get_price", "get_account_snapshot", "list_account_positions"):
            assert required in names
    finally:
        await toolset.aclose()
