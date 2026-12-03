"""PHASE 4 — QuantDinger quick-trade 클라이언트 (paper 전용).

실측으로 확정한 사실 (PHASE 4):

Gate 계층이 두 개다.
  [1] MCP 계층 (quantdinger-mcp): confirm_order=true 필수.
      토큰이 live-capable 이면 confirm_live_trading=true 추가 요구.
      → 이 플래그들은 MCP 에서만 의미가 있고 Gateway body 로 보내면 무시된다.
  [2] Gateway 계층 (/api/agent/v1/quick-trade/orders): 필드만 받는다.
      market, symbol, side, qty, order_type, price, tp_price, sl_price,
      trailing_stop_pct, comment
      Idempotency-Key 는 **헤더**.

Live 차단은 4중이다 (모두 서버 강제):
  1. token scope 에 T
  2. token.paper_only = false
  3. LIVE_TRADING_ENABLED = true
  4. AGENT_LIVE_TRADING_ENABLED = true

paper 주문은 qd_agent_paper_orders 에 기록되고 최신 시세로 즉시 가상 체결된다.
응답: {data: {order_uid, status, side, qty, price, filled_qty, filled_price,
              fee, reason, paper, ...}}

⚠️ 서버가 강제하지 않는 것 (guards.py 가 보완):
  - paper 경로의 max_order_notional / max_daily_notional (live 전용 로직)
  - 포지션 초과 매도 (보유 1주에 5주 매도가 통과됨)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class PaperOrderError(RuntimeError):
    """주문 요청 자체가 거부됨 (HTTP/API 오류)."""

    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class PaperOrder:
    """paper 주문 한 건."""

    order_uid: str
    status: str            # filled | rejected | pending | ...
    symbol: str
    market: str
    side: str
    qty: float
    price: float | None = None
    filled_qty: float = 0.0
    filled_price: float | None = None
    fee: float = 0.0
    reason: str | None = None
    paper: bool = True
    created_at: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def filled(self) -> bool:
        return self.status == "filled"

    @property
    def rejected(self) -> bool:
        return self.status in ("rejected", "cancelled", "failed")

    @property
    def notional(self) -> float:
        px = self.filled_price or self.price or 0.0
        qty = self.filled_qty or self.qty
        return float(px) * float(qty)


def _to_order(d: dict[str, Any]) -> PaperOrder:
    def f(v, default=0.0):
        try:
            return float(v) if v is not None else default
        except (TypeError, ValueError):
            return default

    return PaperOrder(
        order_uid=str(d.get("order_uid") or d.get("orderUid") or ""),
        status=str(d.get("status") or "unknown"),
        symbol=str(d.get("symbol") or ""),
        market=str(d.get("market") or ""),
        side=str(d.get("side") or ""),
        qty=f(d.get("qty")),
        # 실제 응답 필드명 (PHASE 4 실측): limit_price / fill_price / fill_value / note
        price=f(d.get("limit_price")) or None,
        filled_qty=f(d.get("filled_qty")) or f(d.get("qty")),
        filled_price=f(d.get("fill_price")) or f(d.get("filled_price")) or None,
        fee=f(d.get("fee")),
        reason=d.get("note") or d.get("reason"),
        paper=bool(d.get("paper", True)),
        created_at=str(d.get("created_at") or "") or None,
        raw=d,
    )


class PaperGateway:
    """paper 주문/조회 Gateway 클라이언트.

    원칙: 이 클라이언트는 **paper_only 토큰으로만** 사용한다.
          생성 시 whoami 로 paper_only 를 확인하고, false 면 즉시 거부한다.
    """

    def __init__(self, base_url: str, agent_token: str, *, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._token = agent_token
        self._timeout = timeout
        self._verified_paper_only: bool | None = None

    # ── 내부 ──────────────────────────────────────────────
    def _headers(self, idem: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Idempotency-Key": idem,
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        idem: str = "",
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/api/agent/v1{path}"
        try:
            with httpx.Client(timeout=self._timeout) as c:
                resp = c.request(
                    method,
                    url,
                    json=json,
                    params=params,
                    headers=self._headers(idem) if idem else {
                        "Authorization": f"Bearer {self._token}",
                        "Content-Type": "application/json",
                    },
                )
        except httpx.HTTPError as exc:
            raise PaperOrderError(f"Gateway 연결 실패: {exc}") from exc

        try:
            body = resp.json()
        except ValueError:
            body = {"raw": resp.text}

        if resp.status_code >= 400:
            raise PaperOrderError(
                f"Gateway {resp.status_code}: "
                f"{body.get('error') or body.get('message') or body}",
                status=resp.status_code,
                body=body,
            )
        if isinstance(body, dict) and body.get("code") not in (None, 0):
            raise PaperOrderError(
                f"Gateway 오류 code={body.get('code')}: {body.get('message')}",
                status=resp.status_code,
                body=body,
            )
        return body

    # ── 신원/모드 ─────────────────────────────────────────
    def whoami(self) -> dict[str, Any]:
        return self._request("GET", "/whoami").get("data", {})

    def verify_paper_only(self, *, force: bool = False) -> bool:
        """토큰이 paper_only 인지 확인한다. False 면 주문을 절대 보내지 않는다."""
        if self._verified_paper_only is not None and not force:
            return self._verified_paper_only
        try:
            info = self.whoami()
        except PaperOrderError:
            self._verified_paper_only = None
            raise
        paper_only = info.get("paper_only")
        self._verified_paper_only = bool(paper_only)
        logger.info(
            "paper token 확인: name=%s paper_only=%s scopes=%s",
            info.get("agent_name"),
            paper_only,
            info.get("scopes"),
        )
        return self._verified_paper_only

    # ── 주문 ─────────────────────────────────────────────
    def place_order(
        self,
        *,
        market: str,
        symbol: str,
        side: str,
        qty: float,
        order_type: str = "market",
        price: float | None = None,
        tp_price: float | None = None,
        sl_price: float | None = None,
        trailing_stop_pct: float | None = None,
        comment: str = "",
        idem: str,
    ) -> PaperOrder:
        if self.verify_paper_only() is not True:
            raise PermissionError(
                "paper_only 토큰이 아닙니다. 모의매매에는 paper_only=true 토큰만 사용합니다."
            )

        payload: dict[str, Any] = {
            "market": market,
            "symbol": symbol,
            "side": side,
            "qty": float(qty),
            "order_type": order_type,
        }
        for k, v in (
            ("price", price),
            ("tp_price", tp_price),
            ("sl_price", sl_price),
            ("trailing_stop_pct", trailing_stop_pct),
        ):
            if v is not None:
                payload[k] = float(v)
        if comment:
            payload["comment"] = comment[:200]

        body = self._request("POST", "/quick-trade/orders", json=payload, idem=idem)
        data = body.get("data") or {}
        order = _to_order(data)
        logger.info(
            "paper 주문 %s %s %s x%s -> %s (%s)",
            market, symbol, side, qty, order.status, order.reason or "",
        )
        return order

    # ── 조회 ─────────────────────────────────────────────
    def list_orders(self, *, limit: int = 100) -> list[PaperOrder]:
        body = self._request("GET", "/portfolio/paper-orders", params={"limit": limit})
        data = body.get("data")
        items = data if isinstance(data, list) else (data or {}).get("items", [])
        return [_to_order(o) for o in items if isinstance(o, dict)]

    def list_positions(self) -> list[dict[str, Any]]:
        body = self._request("GET", "/portfolio/positions")
        data = body.get("data")
        if isinstance(data, list):
            return data
        return (data or {}).get("items", [])

    def get_price(self, market: str, symbol: str) -> float | None:
        """최신 시세 (안전 검사에서 주문 금액 추정에 사용)."""
        try:
            body = self._request(
                "GET", "/price", params={"market": market, "symbol": symbol}
            )
        except PaperOrderError:
            return None
        data = body.get("data") or {}
        try:
            return float(data.get("price"))
        except (TypeError, ValueError):
            return None

    def cancel_open_orders(self, *, idem: str) -> dict[str, Any]:
        """미체결 paper 주문 전부 취소.

        ⚠️ 실측 결과 이 동작은 테넌트 전체의 미체결 주문을 취소한다.
           사용자 확인 없이 호출하지 않는다 (flow 에서 명시적 승인 요구).
        """
        if self.verify_paper_only() is not True:
            raise PermissionError("paper_only 토큰이 필요합니다.")
        body = self._request("POST", "/portfolio/paper-orders/cancel-open", json={}, idem=idem)
        return body.get("data") or {}
