"""PHASE 6 — Alpaca Paper 브로커 연결.

QuantDinger 는 Alpaca 를 **네이티브 지원**한다 (실측: services/live_trading/factory.py).
  - exchange_id = "alpaca"
  - REST stateless (IBKR 처럼 터미널/게이트웨이 불필요) → 클라우드 서버에 적합
  - paper/live 판별:
      1. exchange_config.paper 명시값 (최우선)
      2. api_key 가 "PK" 로 시작하면 paper
      3. 그 외 live
  - paper 는 https://paper-api.alpaca.markets 사용

API 키는 **QuantDinger DB 에 암호화 저장**되고, Gateway 는 credential_id 만 다룬다.
따라서 이 모듈은 키 값을 직접 보관/전송하지 않고, QuantDinger 를 통해 등록/검증한다.

⚠️ V1.2 원칙: 브로커 Secret 은 GPT/음성 에이전트에 절대 전달하지 않는다.
   이 모듈도 등록 후에는 credential_id 만 참조한다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class BrokerError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class BrokerAccount:
    """QuantDinger 가 보여주는 연결된 계좌 1개."""

    credential_id: int
    name: str
    exchange_id: str
    market_type: str = ""
    is_paper: bool = True
    status: str = ""
    raw: dict[str, Any] | None = None

    @property
    def is_alpaca(self) -> bool:
        return self.exchange_id == "alpaca"


def infer_paper(api_key: str) -> bool:
    """Alpaca 키 접두사로 paper 여부를 판별한다 (QuantDinger 와 동일 규칙)."""
    return api_key.strip().upper().startswith("PK")


def validate_alpaca_key_format(api_key: str, secret_key: str) -> tuple[bool, str]:
    """저장 전 로컬 사전 검증 (네트워크 호출 없음).

    Alpaca 키: PK... = paper, AK... = live. 둘 다 20자 내외의 영숫자.
    """
    k = (api_key or "").strip()
    s = (secret_key or "").strip()
    if not k or not s:
        return False, "api_key 와 secret_key 를 모두 입력해야 합니다"
    prefix = k[:2].upper()
    if prefix not in ("PK", "AK"):
        return False, "Alpaca 키는 PK(paper) 또는 AK(live) 로 시작해야 합니다"
    if len(k) < 16 or len(s) < 16:
        return False, "키 길이가 너무 짧습니다. 복사 과정에서 잘렸는지 확인하세요"
    if " " in k or " " in s:
        return False, "키에 공백이 포함되어 있습니다"
    return True, ""


class BrokerRegistry:
    """QuantDinger 에 등록된 브로커 계좌를 조회/등록/검증한다.

    Gateway REST(/api/agent/v1/trading/accounts) 와
    human API(/api/credentials/*) 를 함께 사용한다.
    """

    def __init__(self, base_url: str, agent_token: str, *, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._token = agent_token
        self._timeout = timeout

    # ── 내부 ──────────────────────────────────────────────
    def _req(self, method: str, path: str, *, json: Any = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        try:
            with httpx.Client(timeout=self._timeout) as c:
                r = c.request(method, url, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise BrokerError(f"연결 실패: {exc}") from exc
        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text}
        if r.status_code >= 400:
            raise BrokerError(
                f"{r.status_code}: {body.get('error') or body.get('message') or body}",
                status=r.status_code, body=body,
            )
        if isinstance(body, dict) and body.get("code") not in (None, 0):
            raise BrokerError(
                f"code={body.get('code')}: {body.get('message')}", status=r.status_code, body=body
            )
        return body

    # ── 조회 ─────────────────────────────────────────────
    def list_accounts(self) -> list[BrokerAccount]:
        """등록된 브로커 계좌 목록 (credential_id 확보용)."""
        body = self._req("GET", "/api/agent/v1/trading/accounts")
        data = body.get("data")
        items = data if isinstance(data, list) else (data or {}).get("items", [])
        out: list[BrokerAccount] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                cid = int(it.get("credential_id") or it.get("credentialId") or it.get("id"))
            except (TypeError, ValueError):
                continue
            out.append(
                BrokerAccount(
                    credential_id=cid,
                    name=str(it.get("name") or it.get("credential_name") or f"cred-{cid}"),
                    exchange_id=str(it.get("exchange_id") or it.get("exchangeId") or ""),
                    market_type=str(it.get("market_type") or it.get("marketType") or ""),
                    is_paper=bool(it.get("is_paper", it.get("paper", True))),
                    status=str(it.get("status") or ""),
                    raw=it,
                )
            )
        return out

    def first_alpaca(self) -> BrokerAccount | None:
        for a in self.list_accounts():
            if a.is_alpaca:
                return a
        return None

    def positions(self, credential_id: int) -> list[dict[str, Any]]:
        """브로커 계좌의 보유 포지션 (credential_id 필요)."""
        body = self._req(
            "GET", f"/api/agent/v1/portfolio/positions?credential_id={int(credential_id)}"
        )
        data = body.get("data")
        if isinstance(data, list):
            return data
        return (data or {}).get("items", [])

    def health(self) -> dict[str, Any]:
        """QuantDinger 백엔드 상태."""
        try:
            body = self._req("GET", "/api/agent/v1/check-health")
            return body.get("data") or body
        except BrokerError:
            return {"status": "unreachable"}

    # ── 검증 (저장 전) ────────────────────────────────────
    def test_alpaca_connection(self, api_key: str, secret_key: str) -> dict[str, Any]:
        """저장 **전에** Alpaca 연결을 검증한다.

        키는 이 호출에서만 사용되고 저장되지 않는다.
        """
        ok, err = validate_alpaca_key_format(api_key, secret_key)
        if not ok:
            raise BrokerError(f"키 형식 오류: {err}")

        payload = {
            "exchange_id": "alpaca",
            "trading_credentials": {
                "apiKey": api_key.strip(),
                "secretKey": secret_key.strip(),
                "paper": infer_paper(api_key),
            },
        }
        body = self._req("POST", "/api/credentials/test", json=payload)
        return body.get("data") or body

    def create_alpaca_credential(
        self, *, name: str, api_key: str, secret_key: str
    ) -> dict[str, Any]:
        """Alpaca 자격증명을 QuantDinger 에 저장한다 (DB 에 암호화 보관)."""
        ok, err = validate_alpaca_key_format(api_key, secret_key)
        if not ok:
            raise BrokerError(f"키 형식 오류: {err}")

        payload = {
            "name": name,
            "exchange_id": "alpaca",
            "market_type": "USStock",
            "trading_mode": "paper" if infer_paper(api_key) else "live",
            "enable_demo_trading": infer_paper(api_key),
            "trading_credentials": {
                "apiKey": api_key.strip(),
                "secretKey": secret_key.strip(),
                "paper": infer_paper(api_key),
            },
        }
        body = self._req("POST", "/api/credentials/create", json=payload)
        data = body.get("data") or {}
        logger.info("Alpaca 자격증명 등록: id=%s name=%s paper=%s",
                    data.get("id"), name, infer_paper(api_key))
        return data
