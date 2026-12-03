"""PHASE 5 — Risk Engine HTTP 서비스.

엔드포인트:
  POST /evaluate        주문 위험 평가 (모든 주문성 요청의 필수 통과점)
  GET  /limits          현재 한도 조회
  GET  /kill-switch     상태 조회
  POST /kill-switch     활성/해제
  GET  /audit           최근 감사 로그
  GET  /health          헬스체크

보안: X-Risk-Token 헤더가 RISK_ENGINE_TOKEN 과 일치해야 한다.
      (같은 호스트의 신뢰된 호출자만 접근하도록 127.0.0.1 바인딩 + 토큰)
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))

from checks.base import OrderContext  # noqa: E402
from engine import RiskEngine  # noqa: E402

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
)
logger = logging.getLogger("risk-engine")

DB_PATH = os.getenv("RISK_DB_PATH", str(Path(__file__).resolve().parent / "risk_engine.db"))
API_TOKEN = os.getenv("RISK_ENGINE_TOKEN", "")
if not API_TOKEN:
    logger.warning("RISK_ENGINE_TOKEN 미설정 — 인증 없이 동작합니다 (개발 전용)")

engine = RiskEngine(DB_PATH)
app = FastAPI(title="AI Trading Agent — Risk Engine", version="1.2.0")


def _auth(token: str | None) -> None:
    if API_TOKEN and token != API_TOKEN:
        raise HTTPException(status_code=401, detail="invalid risk token")


class EvaluateRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=128)
    channel: str = Field(pattern="^(voice-paper|voice-live|dashboard)$")
    user_id: str = ""
    market: str = "USStock"
    symbol: str = Field(min_length=1, max_length=20)
    side: str = Field(pattern="^(buy|sell)$")
    qty: float = Field(gt=0)
    order_type: str = "market"
    limit_price: float | None = None
    price: float | None = None
    price_age_ms: int | None = None
    positions: dict[str, float] = Field(default_factory=dict)
    equity: float | None = None
    daily_realized_pnl: float | None = None
    broker_ok: bool = True
    server_ok: bool = True
    user_approved: bool = True
    token_scopes: str = "T"
    token_paper_only: bool = True
    leverage: float = 1.0
    has_stop_loss: bool = True


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "kill_switch": engine.kill_switch_active(),
        "limits": engine.limits(),
    }


@app.post("/evaluate")
async def evaluate(req: EvaluateRequest, x_risk_token: str | None = Header(default=None)) -> dict:
    _auth(x_risk_token)
    ctx = OrderContext(
        request_id=req.request_id, channel=req.channel, user_id=req.user_id,
        market=req.market, symbol=req.symbol, side=req.side, qty=req.qty,
        order_type=req.order_type, limit_price=req.limit_price,
        price=req.price, price_age_ms=req.price_age_ms,
        positions=req.positions, equity=req.equity,
        daily_realized_pnl=req.daily_realized_pnl,
        broker_ok=req.broker_ok, server_ok=req.server_ok,
        user_approved=req.user_approved, token_scopes=req.token_scopes,
        token_paper_only=req.token_paper_only, leverage=req.leverage,
        has_stop_loss=req.has_stop_loss,
    )
    return engine.evaluate(ctx).to_dict()


@app.get("/limits")
async def limits(x_risk_token: str | None = Header(default=None)) -> dict:
    _auth(x_risk_token)
    return {"limits": engine.limits(), "allowlist": sorted(engine.allowlist())}


class KillSwitchRequest(BaseModel):
    active: bool
    scope: str = "global"
    reason: str = ""


@app.get("/kill-switch")
async def kill_status(x_risk_token: str | None = Header(default=None)) -> dict:
    _auth(x_risk_token)
    return {"active": engine.kill_switch_active(), "scope": "global"}


@app.post("/kill-switch")
async def kill_set(
    req: KillSwitchRequest, x_risk_token: str | None = Header(default=None)
) -> dict:
    _auth(x_risk_token)
    engine.set_kill_switch(req.active, scope=req.scope, reason=req.reason)
    return {"active": engine.kill_switch_active(req.scope), "scope": req.scope}


@app.get("/audit")
async def audit(
    limit: int = 50, x_risk_token: str | None = Header(default=None)
) -> dict:
    _auth(x_risk_token)
    return {"items": engine.recent(min(max(limit, 1), 200))}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.getenv("RISK_HOST", "127.0.0.1"),
        port=int(os.getenv("RISK_PORT", "8100")),
    )
