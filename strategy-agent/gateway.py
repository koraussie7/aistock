"""QuantDinger Agent Gateway 클라이언트 (PHASE 3).

MCP 는 도구 호출용이고, 전략 생성 워크플로우는 여러 단계를 순차 실행하며
중간 결과(compile manifest, job id)를 우리가 직접 다뤄야 하므로
여기서는 Gateway REST 를 직접 호출한다.

실측으로 확정한 사실 (PHASE 3):
  - 인증: Authorization: Bearer qd_agent_...
  - 전략 코드 컴파일: POST /api/agent/v1/strategy-sources/compile  {code}
      → code=0, message='compiled', data.manifest
  - 백테스트:        POST /api/agent/v1/backtest/run
      {code, startDate, endDate, initialCapital, params}   ← camelCase!
      Idempotency-Key 는 body 가 아니라 **헤더**
      → data.jobId, data.status
  - 잡 조회:         GET  /api/agent/v1/jobs/{jobId}  → data.status, data.result
  - 전략 저장:       POST /api/agent/v1/strategy-sources  (데이터 소스 등록)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import httpx


class GatewayError(RuntimeError):
    """Gateway 호출 실패."""

    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class CompileResult:
    ok: bool
    message: str
    manifest: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class JobResult:
    job_id: str
    status: str
    result: dict[str, Any] | None = None
    error: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return self.status == "succeeded" and self.result is not None


class QuantDingerGateway:
    """조회 + 전략/백테스트 Gateway 클라이언트."""

    def __init__(self, base_url: str, agent_token: str, *, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self._token = agent_token
        self._timeout = timeout

    # ── 내부 ──────────────────────────────────────────────
    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        if idempotency_key:
            # 실측: Idempotency-Key 는 본문이 아니라 헤더로 전달한다.
            h["Idempotency-Key"] = idempotency_key
        return h

    def _request(
        self, method: str, path: str, *, json: Any = None, idem: str | None = None
    ) -> dict[str, Any]:
        url = f"{self.base_url}/api/agent/v1{path}"
        try:
            with httpx.Client(timeout=self._timeout) as c:
                resp = c.request(method, url, json=json, headers=self._headers(idem))
        except httpx.HTTPError as exc:
            raise GatewayError(f"Gateway 연결 실패: {exc}") from exc

        try:
            body = resp.json()
        except ValueError:
            body = {"raw": resp.text}

        if resp.status_code >= 400:
            raise GatewayError(
                f"Gateway {resp.status_code}: {body.get('error') or body.get('message') or body}",
                status=resp.status_code,
                body=body,
            )
        # QuantDinger 는 HTTP 200 이어도 body.code != 0 이면 실패다.
        if isinstance(body, dict) and body.get("code") not in (None, 0):
            raise GatewayError(
                f"Gateway 오류 code={body.get('code')}: {body.get('message')}",
                status=resp.status_code,
                body=body,
            )
        return body

    # ── 공개 API ─────────────────────────────────────────
    def whoami(self) -> dict[str, Any]:
        return self._request("GET", "/whoami").get("data", {})

    def compile_strategy(self, code: str, *, idem: str | None = None) -> CompileResult:
        body = self._request(
            "POST", "/strategy-sources/compile", json={"code": code}, idem=idem
        )
        data = body.get("data") or {}
        return CompileResult(
            ok=True,
            message=str(body.get("message", "compiled")),
            manifest=data.get("manifest") or {},
            raw=body,
        )

    def run_backtest(
        self,
        code: str,
        *,
        start_date: str,
        end_date: str,
        initial_capital: float = 10_000.0,
        params: dict[str, Any] | None = None,
        idem: str | None = None,
    ) -> str:
        """백테스트를 제출하고 jobId 를 반환한다.

        주의: 필드는 camelCase (startDate/endDate/initialCapital) 다.
        """
        payload = {
            "code": code,
            "startDate": start_date,
            "endDate": end_date,
            "initialCapital": initial_capital,
        }
        if params:
            payload["params"] = params
        body = self._request("POST", "/backtest/run", json=payload, idem=idem)
        data = body.get("data") or {}
        job_id = data.get("jobId") or data.get("job_id")
        if not job_id:
            raise GatewayError(f"jobId 없음: {body}")
        return str(job_id)

    def get_job(self, job_id: str) -> JobResult:
        body = self._request("GET", f"/jobs/{job_id}")
        data = body.get("data") or {}
        return JobResult(
            job_id=job_id,
            status=str(data.get("status", "unknown")),
            result=data.get("result"),
            error=data.get("error"),
            raw=data,
        )

    def wait_for_job(
        self,
        job_id: str,
        *,
        timeout_s: float = 300.0,
        poll_s: float = 2.0,
    ) -> JobResult:
        """잡이 끝날 때까지 폴링한다."""
        deadline = time.time() + timeout_s
        last = JobResult(job_id=job_id, status="pending")
        while time.time() < deadline:
            last = self.get_job(job_id)
            if last.status in ("succeeded", "failed", "cancelled"):
                return last
            time.sleep(poll_s)
        last.error = last.error or f"타임아웃 ({timeout_s:.0f}s)"
        return last

    def save_strategy_source(
        self, *, name: str, code: str, idem: str | None = None
    ) -> dict[str, Any]:
        """전략 소스를 저장한다 (사용자 승인 후에만 호출)."""
        body = self._request(
            "POST", "/strategy-sources", json={"name": name, "code": code}, idem=idem
        )
        return body.get("data") or {}
