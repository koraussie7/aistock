"""PHASE 8 — 제한적 실거래 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests/live -v

핵심 검증: 기본값이 항상 차단인지, 우회 경로가 없는지.
실제 Alpaca API 호출은 하지 않는다 (대역 사용).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from execution.live.approval import LiveApprovalRegistry  # noqa: E402
from execution.live.checklist import run_checklist  # noqa: E402
from execution.live.gate import LiveGate  # noqa: E402
from execution.live.policy import LIVE_APPROVAL_PHRASE, LivePolicy  # noqa: E402
from execution.live.token import (  # noqa: E402
    ISSUE_PHRASE,
    LiveTokenError,
    LiveTokenIssuer,
)
from execution.status import ExecutionStatus  # noqa: E402


# ── 공통 ────────────────────────────────────────────────────
def _policy(**kw) -> LivePolicy:
    base = dict(
        live_enabled=True, risk_acknowledged=True,
        max_order_notional=200.0, max_daily_notional=500.0, max_daily_loss=50.0,
        allowed_symbols=("TSLA", "NVDA"), max_position_qty=10.0,
    )
    base.update(kw)
    return LivePolicy(**base)


def _gate(**kw) -> LiveGate:
    args = dict(
        kill_switch_active=lambda: False,
        qd_live_enabled=lambda: True,
        broker_is_live=lambda: True,
        daily_used=lambda: 0.0,
    )
    args.update(kw)
    return LiveGate(_policy(), LiveApprovalRegistry(), **args)


# ── 1. 기본값은 항상 차단 ────────────────────────────────────
def test_default_policy_is_invalid() -> None:
    p = LivePolicy()
    assert not p.valid
    assert len(p.validation_errors()) >= 6


def test_default_gate_blocks_everything() -> None:
    gate = LiveGate(LivePolicy(), LiveApprovalRegistry())
    d = gate.check(request_id="r", symbol="TSLA", side="buy", qty=1, notional=100,
                   token_scopes="T", token_paper_only=False)
    assert not d.approved


def test_policy_cannot_disable_per_order_approval() -> None:
    p = _policy(require_per_order_approval=False)
    assert not p.valid
    assert any("건별 승인" in e for e in p.validation_errors())


def test_policy_cannot_change_approval_phrase() -> None:
    p = _policy(approval_phrase="응")
    assert not p.valid


def test_policy_leverage_capped_at_1() -> None:
    assert not _policy(max_leverage=2.0).valid


def test_no_symbols_means_no_trading() -> None:
    assert not _policy(allowed_symbols=()).valid


# ── 2. 게이트 조건 ──────────────────────────────────────────
def test_gate_passes_when_all_conditions_met() -> None:
    gate = _gate()
    d = gate.check(request_id="r", symbol="TSLA", side="buy", qty=1, notional=100,
                   token_scopes="T", token_paper_only=False,
                   approval_consumed=(True, ""))
    assert d.approved, d.reasons


@pytest.mark.parametrize(
    "override",
    [
        {"kill_switch_active": lambda: True},   # 긴급 정지 발동
        {"qd_live_enabled": lambda: False},     # QuantDinger 플래그 꺼짐
        {"broker_is_live": lambda: False},      # live 계좌 아님
    ],
    ids=["kill_switch", "qd_flag", "broker"],
)
def test_each_flag_blocks(override) -> None:
    gate = _gate(**override)
    d = gate.check(request_id="r", symbol="TSLA", side="buy", qty=1, notional=100,
                   token_scopes="T", token_paper_only=False, approval_consumed=(True, ""))
    assert not d.approved


def test_paper_token_blocked_for_live() -> None:
    d = _gate().check(request_id="r", symbol="TSLA", side="buy", qty=1, notional=100,
                      token_scopes="T", token_paper_only=True, approval_consumed=(True, ""))
    assert not d.approved
    assert any("paper_only" in r for r in d.reasons)


def test_missing_t_scope_blocked() -> None:
    d = _gate().check(request_id="r", symbol="TSLA", side="buy", qty=1, notional=100,
                      token_scopes="R,W,B", token_paper_only=False, approval_consumed=(True, ""))
    assert not d.approved


def test_symbol_not_in_live_allowlist() -> None:
    d = _gate().check(request_id="r", symbol="AAPL", side="buy", qty=1, notional=100,
                      token_scopes="T", token_paper_only=False, approval_consumed=(True, ""))
    assert not d.approved


def test_order_notional_cap() -> None:
    d = _gate().check(request_id="r", symbol="TSLA", side="buy", qty=3, notional=300,
                      token_scopes="T", token_paper_only=False, approval_consumed=(True, ""))
    assert not d.approved


def test_daily_notional_cap() -> None:
    gate = _gate(daily_used=lambda: 450.0)
    d = gate.check(request_id="r", symbol="TSLA", side="buy", qty=1, notional=100,
                   token_scopes="T", token_paper_only=False, approval_consumed=(True, ""))
    assert not d.approved


def test_oversell_blocked() -> None:
    d = _gate().check(request_id="r", symbol="TSLA", side="sell", qty=5, notional=500,
                      positions={"TSLA": 1}, token_scopes="T", token_paper_only=False,
                      approval_consumed=(True, ""))
    assert not d.approved


def test_approval_required_by_default() -> None:
    d = _gate().check(request_id="r", symbol="TSLA", side="buy", qty=1, notional=100,
                      token_scopes="T", token_paper_only=False)
    assert not d.approved
    assert any("승인" in r for r in d.reasons)


# ── 3. 승인 절차 ────────────────────────────────────────────
def test_approval_requires_exact_phrase() -> None:
    reg = LiveApprovalRegistry()
    reg.request(request_id="r1", symbol="TSLA", side="buy", qty=1, notional=100)
    for wrong in ("응", "승인", "실거래", "예", "실거래 승인 해줘"):
        ok, _ = reg.approve("r1", wrong, expected_phrase=LIVE_APPROVAL_PHRASE)
        assert not ok, wrong
    ok, msg = reg.approve("r1", LIVE_APPROVAL_PHRASE, expected_phrase=LIVE_APPROVAL_PHRASE)
    assert ok, msg


def test_approval_is_single_use() -> None:
    reg = LiveApprovalRegistry()
    reg.request(request_id="r1", symbol="TSLA", side="buy", qty=1, notional=100)
    reg.approve("r1", LIVE_APPROVAL_PHRASE, expected_phrase=LIVE_APPROVAL_PHRASE)
    ok, _ = reg.consume("r1", symbol="TSLA", side="buy", qty=1)
    assert ok
    ok2, msg = reg.consume("r1", symbol="TSLA", side="buy", qty=1)
    assert not ok2 and "재사용" in msg


def test_approval_bound_to_content() -> None:
    reg = LiveApprovalRegistry()
    reg.request(request_id="r1", symbol="TSLA", side="buy", qty=1, notional=100)
    reg.approve("r1", LIVE_APPROVAL_PHRASE, expected_phrase=LIVE_APPROVAL_PHRASE)
    ok, msg = reg.consume("r1", symbol="TSLA", side="buy", qty=5)
    assert not ok and "다릅니다" in msg


def test_approval_expires() -> None:
    reg = LiveApprovalRegistry(ttl_s=0.05)
    reg.request(request_id="r1", symbol="TSLA", side="buy", qty=1, notional=100)
    time.sleep(0.1)
    ok, msg = reg.approve("r1", LIVE_APPROVAL_PHRASE, expected_phrase=LIVE_APPROVAL_PHRASE)
    assert not ok and "유효시간" in msg


def test_unrequested_approval_fails() -> None:
    reg = LiveApprovalRegistry()
    ok, _ = reg.approve("nope", LIVE_APPROVAL_PHRASE, expected_phrase=LIVE_APPROVAL_PHRASE)
    assert not ok


# ── 4. 토큰 발급 ────────────────────────────────────────────
def test_token_issuer_requires_key() -> None:
    iss = LiveTokenIssuer("")
    assert not iss.configured
    with pytest.raises(LiveTokenError):
        iss.issue(policy_dict=_policy().to_dict(), readiness_ready=True,
                  readiness_blocking=[], user_phrase=ISSUE_PHRASE)


def test_token_issue_and_verify(tmp_path) -> None:
    iss = LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl")
    p = _policy()
    t = iss.issue(policy_dict=p.to_dict(), readiness_ready=True, readiness_blocking=[],
                  user_phrase=ISSUE_PHRASE, ttl_s=60)
    ok, msg = iss.verify(t.token, policy_dict=p.to_dict())
    assert ok, msg


def test_token_denied_when_not_ready(tmp_path) -> None:
    iss = LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl")
    with pytest.raises(LiveTokenError, match="준비 상태"):
        iss.issue(policy_dict=_policy().to_dict(), readiness_ready=False,
                  readiness_blocking=["브로커"], user_phrase=ISSUE_PHRASE)


def test_token_denied_wrong_phrase(tmp_path) -> None:
    iss = LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl")
    with pytest.raises(LiveTokenError, match="확인 문구"):
        iss.issue(policy_dict=_policy().to_dict(), readiness_ready=True,
                  readiness_blocking=[], user_phrase="승인")


def test_token_invalidated_when_policy_changes(tmp_path) -> None:
    iss = LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl")
    p = _policy()
    t = iss.issue(policy_dict=p.to_dict(), readiness_ready=True,
                  readiness_blocking=[], user_phrase=ISSUE_PHRASE)
    p2 = _policy(max_order_notional=999.0)   # 한도 상향 = 정책 변경
    ok, msg = iss.verify(t.token, policy_dict=p2.to_dict())
    assert not ok and "변경" in msg


def test_token_tamper_detected(tmp_path) -> None:
    iss = LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl")
    p = _policy()
    t = iss.issue(policy_dict=p.to_dict(), readiness_ready=True,
                  readiness_blocking=[], user_phrase=ISSUE_PHRASE)
    tampered = t.token[:-4] + "0000"
    ok, _ = iss.verify(tampered, policy_dict=p.to_dict())
    assert not ok


def test_token_wrong_key_rejected(tmp_path) -> None:
    a = LiveTokenIssuer("a" * 40, audit_path=tmp_path / "a.jsonl")
    b = LiveTokenIssuer("b" * 40, audit_path=tmp_path / "b.jsonl")
    p = _policy()
    t = a.issue(policy_dict=p.to_dict(), readiness_ready=True,
                readiness_blocking=[], user_phrase=ISSUE_PHRASE)
    ok, _ = b.verify(t.token, policy_dict=p.to_dict())
    assert not ok


def test_token_expiry(tmp_path, monkeypatch) -> None:
    """만료된 토큰은 거부되어야 한다.

    verify() 는 토큰 내부 payload 의 exp 를 사용하므로,
    발급 시점을 과거로 옮겨 실제 만료를 만들어 검증한다.
    """
    import execution.live.token as tk

    real_time = tk.time.time
    iss = LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl")
    p = _policy()

    # 61초 전에 발급된 것처럼 만든다 (ttl 60 → 이미 만료)
    monkeypatch.setattr(tk.time, "time", lambda: real_time() - 61)
    t = iss.issue(policy_dict=p.to_dict(), readiness_ready=True, readiness_blocking=[],
                  user_phrase=ISSUE_PHRASE, ttl_s=60)
    monkeypatch.undo()

    ok, msg = iss.verify(t.token, policy_dict=p.to_dict())
    assert not ok and "만료" in msg


# ── 5. 사전 점검 ────────────────────────────────────────────
def test_checklist_blocks_by_default() -> None:
    rep = run_checklist(gate=LiveGate(LivePolicy(), LiveApprovalRegistry()),
                        token_issuer=LiveTokenIssuer(""))
    assert not rep.passed
    assert len(rep.blocking) >= 4


def test_checklist_passes_when_everything_ready(tmp_path) -> None:
    rep = run_checklist(
        gate=_gate(),
        token_issuer=LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl"),
        paper_days=lambda: 45,
        backup_verified=lambda: True,
        user_tax_reviewed=True,
        user_explicit_approval=True,
    )
    assert rep.passed, [i.title for i in rep.blocking]


def test_checklist_blocks_short_paper_period(tmp_path) -> None:
    rep = run_checklist(
        gate=_gate(),
        token_issuer=LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl"),
        paper_days=lambda: 3,
        backup_verified=lambda: True,
        user_tax_reviewed=True,
        user_explicit_approval=True,
    )
    assert not rep.passed
    assert any(i.key == "paper_period" for i in rep.blocking)


def test_checklist_requires_explicit_approval(tmp_path) -> None:
    rep = run_checklist(
        gate=_gate(),
        token_issuer=LiveTokenIssuer("k" * 40, audit_path=tmp_path / "a.jsonl"),
        user_tax_reviewed=True, user_explicit_approval=False,
    )
    assert not rep.passed
    assert any(i.key == "explicit_approval" for i in rep.blocking)


def test_checklist_reports_korean() -> None:
    rep = run_checklist(gate=LiveGate(LivePolicy(), LiveApprovalRegistry()),
                        token_issuer=LiveTokenIssuer(""))
    assert "사전 점검" in rep.to_korean()


# ── 6. Alpaca live 클라이언트 ───────────────────────────────
def test_pk_key_forces_paper_endpoint() -> None:
    from execution.live.alpaca_live import AlpacaLiveClient

    c = AlpacaLiveClient("PK" + "X" * 18, "secret")
    assert c.is_paper
    assert "paper-api" in c.base_url


def test_ak_key_uses_live_endpoint() -> None:
    from execution.live.alpaca_live import AlpacaLiveClient

    c = AlpacaLiveClient("AK" + "X" * 18, "secret")
    assert not c.is_paper
    assert c.base_url == AlpacaLiveClient.LIVE


# ── 7. LiveRunner (대역) ───────────────────────────────────
class FakeAlpaca:
    is_paper = False

    def __init__(self, price=100.0, status=ExecutionStatus.FILLED, fail=False):
        self._price = price
        self._status = status
        self.fail = fail
        self.submitted = []

    def latest_price(self, symbol):
        return self._price

    def submit_market_order(self, **kw):
        if self.fail:
            from execution.live.alpaca_live import LiveBrokerError
            raise LiveBrokerError("forbidden")
        self.submitted.append(kw)
        from execution.live.alpaca_live import LiveOrderResult
        return LiveOrderResult(success=True, order_id="ord-1",
                               status=self._status, filled_qty=kw["qty"], avg_price=self._price)

    def order_by_client_id(self, cid):
        from execution.live.alpaca_live import LiveOrderResult
        return LiveOrderResult(success=True, order_id="ord-1",
                               status=self._status, filled_qty=1, avg_price=self._price)


class FakeRisk:
    def __init__(self, approved=True, reasons=None):
        self.approved = approved
        self.reasons = reasons or []

    def evaluate(self, p):
        return {"approved": self.approved, "reasons": self.reasons, "audit_id": "a1"}


def _runner(alpaca=None, risk=None):
    from execution.live.runner import LiveRunner

    return LiveRunner(gate=_gate(), policy=_policy(), risk=risk or FakeRisk(),
                      alpaca=alpaca or FakeAlpaca(), poll_timeout_s=2, poll_interval_s=0.05)


def test_runner_prepare_returns_phrase() -> None:
    r = _runner()
    rid, msg, err = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    assert err is None
    assert LIVE_APPROVAL_PHRASE in msg


def test_runner_prepare_blocked_by_gate() -> None:
    from execution.live.runner import LiveRunner

    r = LiveRunner(gate=LiveGate(LivePolicy(), LiveApprovalRegistry()),
                   policy=LivePolicy(), risk=FakeRisk(), alpaca=FakeAlpaca())
    rid, msg, err = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    assert err is not None and msg == ""


def test_runner_requires_phrase_before_submit() -> None:
    a = FakeAlpaca()
    r = _runner(alpaca=a)
    rid, _, err = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    assert err is None
    res = r.execute_approved(request_id=rid, symbol="TSLA", side="buy", qty=1,
                             user_phrase="응", token_paper_only=False)
    assert a.submitted == [], "잘못된 문구로는 브로커에 전송되면 안 된다"
    assert res.status == ExecutionStatus.ERROR


def test_runner_full_happy_path() -> None:
    a = FakeAlpaca()
    r = _runner(alpaca=a)
    rid, _, err = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    assert err is None
    res = r.execute_approved(request_id=rid, symbol="TSLA", side="buy", qty=1,
                             user_phrase=LIVE_APPROVAL_PHRASE, token_paper_only=False)
    assert res.status == ExecutionStatus.FILLED
    assert len(a.submitted) == 1
    assert a.submitted[0]["client_order_id"] == rid
    assert "[실거래]" in res.to_korean()


def test_runner_risk_denial_prevents_submit() -> None:
    a = FakeAlpaca()
    r = _runner(alpaca=a, risk=FakeRisk(approved=False, reasons=["일일 한도"]))
    rid, _, err = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    assert err is None
    res = r.execute_approved(request_id=rid, symbol="TSLA", side="buy", qty=1,
                             user_phrase=LIVE_APPROVAL_PHRASE, token_paper_only=False)
    assert res.status == ExecutionStatus.REJECTED_BY_RISK
    assert a.submitted == []


def test_runner_approval_not_reusable() -> None:
    a = FakeAlpaca()
    r = _runner(alpaca=a)
    rid, _, _ = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    r.execute_approved(request_id=rid, symbol="TSLA", side="buy", qty=1,
                       user_phrase=LIVE_APPROVAL_PHRASE, token_paper_only=False)
    res2 = r.execute_approved(request_id=rid, symbol="TSLA", side="buy", qty=1,
                              user_phrase=LIVE_APPROVAL_PHRASE, token_paper_only=False)
    assert res2.status == ExecutionStatus.ERROR
    assert len(a.submitted) == 1, "두 번째 주문은 전송되면 안 된다"


def test_runner_submit_error_handled() -> None:
    a = FakeAlpaca(fail=True)
    r = _runner(alpaca=a)
    rid, _, _ = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    res = r.execute_approved(request_id=rid, symbol="TSLA", side="buy", qty=1,
                             user_phrase=LIVE_APPROVAL_PHRASE, token_paper_only=False)
    assert res.status == ExecutionStatus.ERROR


def test_runner_partial_fill_preserved() -> None:
    a = FakeAlpaca(status=ExecutionStatus.PARTIAL)
    r = _runner(alpaca=a)
    rid, _, _ = r.prepare(symbol="TSLA", side="buy", qty=1, token_paper_only=False)
    res = r.execute_approved(request_id=rid, symbol="TSLA", side="buy", qty=1,
                             user_phrase=LIVE_APPROVAL_PHRASE, token_paper_only=False)
    assert res.status == ExecutionStatus.PARTIAL
