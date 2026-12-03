"""PHASE 8 — Alpaca 실주문 경로.

실측(PHASE 7) 결과 Quick Trade 는 crypto 전용이고 전통 브로커는 거부된다.
Alpaca 실주문의 정식 경로는 **전략 신호 경로**다:

  live_trading/execution.py::place_order_from_signal
    → AlpacaClient.place_market_order / place_limit_order
    → OrderResult(success, order_id, filled, avg_price, status, message, raw)
    → get_order_status(order_id) / get_order_status_by_client_id(client_id)

이 모듈은 두 가지를 지원한다.
  1. AlpacaClient 직접 호출 (alpaca-py 또는 REST)
  2. QuantDinger 전략 신호 경로 (권장 — Reconciliation/positions 가 통합됨)

⚠️ 실거래는 반드시 LiveGate 를 먼저 통과해야 한다.
   이 모듈은 게이트를 호출하지 않는다 — 오케스트레이터(live_runner)가 담당한다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..status import ExecutionStatus, normalize_status

logger = logging.getLogger(__name__)


class LiveBrokerError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class LiveOrderResult:
    success: bool
    order_id: str = ""
    client_order_id: str = ""
    status: ExecutionStatus = ExecutionStatus.PENDING
    raw_status: str = ""
    filled_qty: float = 0.0
    avg_price: float = 0.0
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def notional(self) -> float:
        return float(self.filled_qty) * float(self.avg_price)


def _f(v: Any, d: float = 0.0) -> float:
    try:
        return float(v) if v is not None else d
    except (TypeError, ValueError):
        return d


class AlpacaLiveClient:
    """Alpaca REST 직접 클라이언트 (검증/크로스체크용).

    QuantDinger 를 거치지 않고 Alpaca 계좌를 직접 확인할 때 사용한다.
    주문 제출은 QuantDinger 경로를 권장한다 (내부 기록 통합 때문).
    """

    PAPER = "https://paper-api.alpaca.markets"
    LIVE = "https://api.alpaca.markets"

    def __init__(self, api_key: str, secret_key: str, *, base_url: str | None = None,
                 timeout: float = 20.0):
        self.api_key = api_key.strip()
        self.secret = secret_key.strip()
        # PK 키는 paper 로 강제 (실수 방지)
        self.base_url = base_url or (self.PAPER if self.api_key.upper().startswith("PK") else self.LIVE)
        self._timeout = timeout

    @property
    def is_paper(self) -> bool:
        return self.api_key.upper().startswith("PK")

    def _headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.secret,
            "Content-Type": "application/json",
        }

    def _req(self, method: str, path: str, *, json: Any = None) -> Any:
        try:
            with httpx.Client(timeout=self._timeout) as c:
                r = c.request(method, f"{self.base_url}{path}", json=json, headers=self._headers())
        except httpx.HTTPError as exc:
            raise LiveBrokerError(f"Alpaca 연결 실패: {exc}") from exc
        if r.status_code >= 400:
            try:
                body = r.json()
            except ValueError:
                body = {"raw": r.text[:300]}
            raise LiveBrokerError(
                f"Alpaca {r.status_code}: {body.get('message') or body}",
                status=r.status_code, body=body,
            )
        return r.json() if r.text else {}

    # ── 계좌 ─────────────────────────────────────────────
    def account(self) -> dict[str, Any]:
        return self._req("GET", "/v2/account")

    def positions(self) -> list[dict[str, Any]]:
        return self._req("GET", "/v2/positions")

    def latest_price(self, symbol: str) -> float | None:
        try:
            data = self._req("GET", f"/v2/stocks/{symbol}/trades/latest?feed=iex")
        except LiveBrokerError:
            return None
        try:
            return float(data["trade"]["p"])
        except (KeyError, TypeError, ValueError):
            return None

    # ── 주문 ─────────────────────────────────────────────
    def submit_market_order(
        self, *, symbol: str, side: str, qty: float, client_order_id: str
    ) -> LiveOrderResult:
        payload = {
            "symbol": symbol.upper(),
            "qty": str(qty),
            "side": side.lower(),
            "type": "market",
            "time_in_force": "day",
            "client_order_id": client_order_id,
        }
        data = self._req("POST", "/v2/orders", json=payload)
        return self._to_result(data, client_order_id)

    def order_by_client_id(self, client_order_id: str) -> LiveOrderResult | None:
        """멱등 키로 주문 조회 — 중복 주문 방지의 핵심."""
        try:
            data = self._req(
                "GET",
                f"/v2/orders:by_client_order_id?client_order_id={client_order_id}",
            )
        except LiveBrokerError as exc:
            if exc.status == 404:
                return None
            raise
        return self._to_result(data, client_order_id)

    def _to_result(self, data: dict[str, Any], client_order_id: str) -> LiveOrderResult:
        raw_status = str(data.get("status") or "")
        return LiveOrderResult(
            success=normalize_status(raw_status) not in (
                ExecutionStatus.REJECTED_BY_BROKER, ExecutionStatus.ERROR
            ),
            order_id=str(data.get("id") or ""),
            client_order_id=str(data.get("client_order_id") or client_order_id),
            status=normalize_status(raw_status),
            raw_status=raw_status,
            filled_qty=_f(data.get("filled_qty")),
            avg_price=_f(data.get("filled_avg_price")),
            message=str(data.get("message") or ""),
            raw=data,
        )
