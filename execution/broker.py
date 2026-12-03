"""PHASE 7 — 브로커 주문 어댑터 (실행 계층).

실측으로 확정한 사실 (PHASE 7):

  [A] Quick Trade (`/api/agent/v1/quick-trade/orders`)
      - **crypto 거래소 전용**이다. 코드에 `_reject_quick_trade_if_desktop_broker`
        가 있고, Alpaca/IBKR 같은 전통 브로커는 거부된다.
      - paper 주문은 `qd_agent_paper_orders` 에 기록되고 최신 시세로 즉시 가상 체결.
      → 우리는 **paper 전용 실행 경로**로만 사용한다 (PHASE 4~7).

  [B] 전략 신호 경로 (`live_trading/execution.py::place_order_from_signal`)
      - Alpaca 등 전통 브로커의 **정식 실행 경로**.
      - `AlpacaClient.place_market_order` → `OrderResult(success, order_id,
        filled, avg_price, status, message, raw)`
      - `get_order_status(order_id)` / `get_order_status_by_client_id(client_id)`
        로 체결 확인 및 대조.
      → **실거래(PHASE 8) 전용**이며 이 단계에서는 활성화하지 않는다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from .status import ExecutionStatus, normalize_status

logger = logging.getLogger(__name__)


class BrokerExecutionError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class BrokerOrderResult:
    """어댑터 실행 결과 (Alpaca OrderResult 와 호환되는 형태)."""

    success: bool
    order_id: str = ""
    client_order_id: str = ""
    status: ExecutionStatus = ExecutionStatus.PENDING
    raw_status: str = ""
    filled_qty: float = 0.0
    avg_price: float = 0.0
    message: str = ""
    paper: bool = True
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def notional(self) -> float:
        return float(self.filled_qty) * float(self.avg_price)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v) if v is not None else default
    except (TypeError, ValueError):
        return default


class QuantDingerBroker:
    """QuantDinger Gateway 주문 어댑터.

    paper 경로만 구현한다. 실거래는 PHASE 8 에서 전략 신호 경로로 추가한다.
    """

    def __init__(self, base_url: str, agent_token: str, *, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._token = agent_token
        self._timeout = timeout

    def _req(
        self, method: str, path: str, *, json: Any = None, idem: str | None = None
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        if idem:
            headers["Idempotency-Key"] = idem
        try:
            with httpx.Client(timeout=self._timeout) as c:
                r = c.request(method, f"{self.base_url}{path}", json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise BrokerExecutionError(f"Gateway 연결 실패: {exc}") from exc

        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text[:500]}

        if r.status_code >= 400:
            raise BrokerExecutionError(
                f"{r.status_code}: {body.get('error') or body.get('message') or body}",
                status=r.status_code, body=body,
            )
        if isinstance(body, dict) and body.get("code") not in (None, 0):
            raise BrokerExecutionError(
                f"code={body.get('code')}: {body.get('message')}",
                status=r.status_code, body=body,
            )
        return body

    # ── paper 주문 제출 ───────────────────────────────────
    def submit_paper_order(
        self,
        *,
        market: str,
        symbol: str,
        side: str,
        qty: float,
        order_type: str = "market",
        limit_price: float | None = None,
        idempotency_key: str,
    ) -> BrokerOrderResult:
        payload: dict[str, Any] = {
            "market": market,
            "symbol": symbol.upper(),
            "side": side.lower(),
            "qty": float(qty),
            "order_type": order_type,
        }
        if limit_price is not None:
            payload["price"] = float(limit_price)

        body = self._req(
            "POST", "/api/agent/v1/quick-trade/orders", json=payload, idem=idempotency_key
        )
        data = body.get("data") or {}
        raw_status = str(data.get("status") or "")
        status = normalize_status(raw_status)
        success = status not in (
            ExecutionStatus.REJECTED_BY_BROKER, ExecutionStatus.ERROR
        )
        return BrokerOrderResult(
            success=success,
            order_id=str(data.get("order_uid") or data.get("orderUid") or ""),
            client_order_id=idempotency_key,
            status=status,
            raw_status=raw_status,
            filled_qty=_f(data.get("filled_qty") or data.get("qty")),
            avg_price=_f(data.get("fill_price") or data.get("filled_price")),
            message=str(data.get("note") or data.get("reason") or ""),
            paper=bool(data.get("paper", True)),
            raw=data,
        )

    # ── 상태 조회 (체결 검증) ─────────────────────────────
    def get_order(self, order_id: str) -> BrokerOrderResult | None:
        """주문 상태를 조회한다. 없으면 None.

        비교적 최근 주문 목록에서 찾는다 (QuantDinger 는 단건 조회 경로를
        Agent Gateway 에 노출하지 않는다).
        """
        orders = self.list_paper_orders(limit=200)
        for o in orders:
            if str(o.get("order_uid") or "") == str(order_id):
                raw_status = str(o.get("status") or "")
                return BrokerOrderResult(
                    success=True,
                    order_id=str(o.get("order_uid") or ""),
                    status=normalize_status(raw_status),
                    raw_status=raw_status,
                    filled_qty=_f(o.get("filled_qty") or o.get("qty")),
                    avg_price=_f(o.get("fill_price") or o.get("filled_price")),
                    message=str(o.get("note") or ""),
                    paper=bool(o.get("paper", True)),
                    raw=o,
                )
        return None

    def list_paper_orders(self, *, limit: int = 100) -> list[dict[str, Any]]:
        body = self._req("GET", f"/api/agent/v1/portfolio/paper-orders?limit={int(limit)}")
        data = body.get("data")
        if isinstance(data, list):
            return data
        return (data or {}).get("items", [])

    def get_price(self, market: str, symbol: str) -> float | None:
        try:
            body = self._req(
                "GET", f"/api/agent/v1/price?market={market}&symbol={symbol}"
            )
        except BrokerExecutionError:
            return None
        try:
            return float((body.get("data") or {}).get("price"))
        except (TypeError, ValueError):
            return None
