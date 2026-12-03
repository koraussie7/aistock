"""PHASE 6 — 브로커 자격증명 **관리자 등록** 클라이언트.

## 중요한 아키텍처 사실 (실측)

QuantDinger 의 브로커 자격증명 등록/테스트는 **사용자 로그인 세션**(`@login_required`)이
필요한 Human API 다. Agent Gateway 에는 브로커 자격증명 경로가 **존재하지 않는다.**

이는 의도된 보안 설계이며 V1.2 원칙과 정확히 일치한다:
  "GPT는 분석과 제안만 담당하며, 브로커 비밀키와 주문 권한을 받지 않는다."

따라서 역할을 둘로 나눈다.

  1. **등록 (이 모듈)** — 관리자 세션으로 1회 수행. AI 가 관여하지 않는다.
  2. **사용 (Gateway)** — `credential_id` 만 다룬다. 키를 볼 수 없다.

이 모듈은 **CLI/관리 도구 전용**이며, 음성 에이전트에 절대 노출하지 않는다.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class AdminError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


class QuantDingerAdmin:
    """관리자 세션 클라이언트 (로그인 → 자격증명 등록/조회)."""

    def __init__(self, base_url: str, *, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._token: str | None = None
        self._client = httpx.Client(timeout=timeout, follow_redirects=True)

    # ── 세션 ─────────────────────────────────────────────
    def login(self, username: str, password: str) -> dict[str, Any]:
        """관리자 로그인. Bearer 토큰을 보관한다."""
        r = self._client.post(
            f"{self.base_url}/api/auth/login",
            json={"username": username, "password": password},
        )
        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text[:300]}
        if r.status_code >= 400:
            raise AdminError(
                f"로그인 실패 {r.status_code}: {body.get('msg') or body.get('message') or body}",
                status=r.status_code, body=body,
            )
        data = body.get("data") or body
        token = data.get("token") or data.get("access_token")
        if not token:
            raise AdminError(f"로그인 응답에 토큰이 없습니다: {body}", body=body)
        self._token = token
        logger.info("관리자 로그인 성공: %s", username)
        return data.get("userinfo") or data

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "QuantDingerAdmin":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ── 내부 ─────────────────────────────────────────────
    def _headers(self) -> dict[str, str]:
        if not self._token:
            raise AdminError("로그인이 필요합니다")
        return {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}

    def _req(self, method: str, path: str, *, json: Any = None) -> dict[str, Any]:
        r = self._client.request(method, f"{self.base_url}{path}", json=json, headers=self._headers())
        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text[:300]}
        if r.status_code >= 400:
            raise AdminError(
                f"{r.status_code}: {body.get('msg') or body.get('message') or body}",
                status=r.status_code, body=body,
            )
        return body

    # ── 브로커 정책 ───────────────────────────────────────
    def brokers_policy(self) -> dict[str, Any]:
        """이 배포에서 로컬 데스크톱 브로커(IBKR 등) 허용 여부."""
        return self._req("GET", "/api/credentials/desktop-brokers-policy").get("data") or {}

    # ── 자격증명 ──────────────────────────────────────────
    def list_credentials(self) -> list[dict[str, Any]]:
        """등록된 자격증명 목록 (api_key_hint 만 노출, 원본 키는 없음)."""
        body = self._req("GET", "/api/credentials/list")
        data = body.get("data")
        return data if isinstance(data, list) else (data or {}).get("items", [])

    def test_connection(self, payload: dict[str, Any]) -> dict[str, Any]:
        """저장 전 연결 검증. 키는 저장되지 않는다."""
        return self._req("POST", "/api/credentials/test", json=payload).get("data") or {}

    def create_credential(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._req("POST", "/api/credentials/create", json=payload).get("data") or {}

    def delete_credential(self, credential_id: int) -> dict[str, Any]:
        return self._req("DELETE", f"/api/credentials/{int(credential_id)}")


# ─────────────────────────────────────────────────────────────
# Alpaca 페이로드 빌더
# ─────────────────────────────────────────────────────────────
def alpaca_payload(
    *, name: str, api_key: str, secret_key: str, paper: bool | None = None
) -> dict[str, Any]:
    """Alpaca 자격증명 생성 페이로드.

    실측 스키마 (CredentialCreateRequestSchema, high_risk.py):
      **평평한(flat) 필드**다. `trading_credentials` 같은 중첩 객체는 없다.
        exchange_id (필수), api_key/apiKey, secret_key/secretKey,
        enable_demo_trading, name ...

    paper 판별: 명시값 > PK 접두사 > False
    """
    k = api_key.strip()
    is_paper = paper if paper is not None else k.upper().startswith("PK")
    return {
        "name": name,
        "exchange_id": "alpaca",
        "api_key": k,
        "secret_key": secret_key.strip(),
        # Alpaca paper API(paper-api.alpaca.markets) 사용 여부
        "enable_demo_trading": is_paper,
        "market_scope": "",
    }
