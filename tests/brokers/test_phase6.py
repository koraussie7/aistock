"""PHASE 6 — Alpaca Paper 브로커 연결 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests -v

정적 테스트: 키 판별/검증, 페이로드, 계좌 모델
통합 테스트: 실제 QuantDinger (관리자 로그인 + 연결 검증), 없으면 skip
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from integrations.brokers.admin import AdminError, alpaca_payload, QuantDingerAdmin  # noqa: E402
from integrations.brokers.alpaca import (  # noqa: E402
    BrokerAccount,
    BrokerRegistry,
    infer_paper,
    validate_alpaca_key_format,
)

PK = "PK" + "A" * 18
AK = "AK" + "A" * 18
SECRET = "s" * 24


# ── 1. paper/live 판별 (보안 핵심) ───────────────────────────
@pytest.mark.parametrize("key", [PK, "pk" + "a" * 18, " PK" + "A" * 18])
def test_pk_is_paper(key: str) -> None:
    assert infer_paper(key) is True


@pytest.mark.parametrize("key", [AK, "ak" + "a" * 18, "ZZ" + "A" * 18])
def test_ak_or_other_is_not_paper(key: str) -> None:
    assert infer_paper(key) is False


def test_validate_accepts_paper_key() -> None:
    ok, err = validate_alpaca_key_format(PK, SECRET)
    assert ok, err


def test_validate_rejects_bad_prefix() -> None:
    ok, err = validate_alpaca_key_format("XX" + "A" * 18, SECRET)
    assert not ok and "PK" in err


def test_validate_rejects_empty() -> None:
    assert not validate_alpaca_key_format("", SECRET)[0]
    assert not validate_alpaca_key_format(PK, "")[0]


def test_validate_rejects_short() -> None:
    assert not validate_alpaca_key_format("PKABC", "short")[0]


def test_validate_rejects_spaces() -> None:
    ok, err = validate_alpaca_key_format("PK" + "A" * 8 + " " + "A" * 9, SECRET)
    assert not ok


# ── 2. 페이로드 ─────────────────────────────────────────────
def test_payload_flat_schema() -> None:
    """실측 스키마: 중첩 trading_credentials 가 아니라 평평한 필드다."""
    p = alpaca_payload(name="n", api_key=PK, secret_key=SECRET)
    assert p["exchange_id"] == "alpaca"
    assert p["api_key"] == PK
    assert p["secret_key"] == SECRET
    assert "trading_credentials" not in p


def test_payload_paper_flag_from_prefix() -> None:
    assert alpaca_payload(name="n", api_key=PK, secret_key=SECRET)["enable_demo_trading"] is True
    assert alpaca_payload(name="n", api_key=AK, secret_key=SECRET)["enable_demo_trading"] is False


def test_payload_explicit_paper_overrides() -> None:
    p = alpaca_payload(name="n", api_key=AK, secret_key=SECRET, paper=True)
    assert p["enable_demo_trading"] is True


def test_payload_strips_whitespace() -> None:
    p = alpaca_payload(name="n", api_key=f"  {PK}  ", secret_key=f"  {SECRET}  ")
    assert p["api_key"] == PK
    assert p["secret_key"] == SECRET


# ── 3. 계좌 모델 ────────────────────────────────────────────
def test_broker_account_alpaca_flag() -> None:
    assert BrokerAccount(1, "a", "alpaca").is_alpaca
    assert not BrokerAccount(1, "a", "ibkr").is_alpaca


def test_broker_account_defaults_to_paper() -> None:
    assert BrokerAccount(1, "a", "alpaca").is_paper is True


# ── 4. 브로커 레지스트리 (대역) ──────────────────────────────
class _FakeResp:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


def test_registry_parses_accounts(monkeypatch) -> None:
    reg = BrokerRegistry("http://x", "tok")

    def fake_req(method, path, *, json=None):
        return {"data": {"items": [
            {"credential_id": 7, "name": "alpaca-1", "exchange_id": "alpaca", "is_paper": True},
            {"credential_id": 8, "name": "ibkr-1", "exchange_id": "ibkr", "is_paper": False},
        ]}}

    monkeypatch.setattr(reg, "_req", fake_req)
    accts = reg.list_accounts()
    assert len(accts) == 2
    assert reg.first_alpaca().credential_id == 7
    assert accts[1].is_paper is False


def test_registry_skips_malformed(monkeypatch) -> None:
    reg = BrokerRegistry("http://x", "tok")
    monkeypatch.setattr(reg, "_req", lambda *a, **k: {"data": {"items": [
        {"name": "no-id"}, {"credential_id": "not-int"}, {"credential_id": 3, "exchange_id": "alpaca"},
    ]}})
    assert [a.credential_id for a in reg.list_accounts()] == [3]


# ── 5. 통합 테스트 (실제 QuantDinger) ───────────────────────
QD_URL = os.getenv("QD_ADMIN_URL", "http://127.0.0.1:15000")
QD_USER = os.getenv("QD_ADMIN_USER", "quantdinger")
QD_PW = os.getenv("QD_ADMIN_PASSWORD", "")


def test_live_admin_login_and_policy() -> None:
    if not QD_PW:
        pytest.skip("QD_ADMIN_PASSWORD 미설정")
    with QuantDingerAdmin(QD_URL) as a:
        try:
            a.login(QD_USER, QD_PW)
        except AdminError as exc:
            pytest.skip(f"로그인 실패: {exc}")
        policy = a.brokers_policy()
        assert isinstance(policy, dict)
        creds = a.list_credentials()
        assert isinstance(creds, list)


def test_live_fake_key_is_rejected() -> None:
    """가짜 키는 반드시 거부되어야 한다 (실제 Alpaca 호출 증거)."""
    if not QD_PW:
        pytest.skip("QD_ADMIN_PASSWORD 미설정")
    with QuantDingerAdmin(QD_URL) as a:
        try:
            a.login(QD_USER, QD_PW)
        except AdminError as exc:
            pytest.skip(f"로그인 실패: {exc}")
        with pytest.raises(AdminError) as ei:
            a.test_connection(alpaca_payload(name="fake", api_key=PK, secret_key=SECRET))
        assert ei.value.status == 400


def test_live_wrong_password_rejected() -> None:
    with QuantDingerAdmin(QD_URL) as a:
        with pytest.raises(AdminError):
            a.login(QD_USER, "definitely-wrong-password")
