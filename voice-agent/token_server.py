"""LiveKit JWT 발급 서버 — 로컬 개발/H5 클라이언트용.

V1.2 명세의 "스마트폰 음성 인터페이스"를 위해, 클라이언트(H5/모바일)가
LiveKit 룸에 입장할 수 있는 단기 토큰을 발급한다.

⚠️ 보안 주의
  - 이 서버는 개발용이다. 운영에서는 사용자 인증(로그인, 디바이스 바인딩) 뒤에 둔다.
  - 토큰 TTL 은 짧게(기본 1시간) 유지한다. (risk-register R-014)
  - 발급 요청은 DEV_TOKEN_SERVER_SECRET 헤더로 보호한다.

PHASE 1 범위: 룸 참가 토큰 발급만. user_id/RBAC 는 PHASE 2 에서 추가.
"""

from __future__ import annotations

import logging
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import configure_logging, load_settings  # noqa: E402

logger = logging.getLogger("token-server")
settings = load_settings()
configure_logging(settings.log_level)

app = FastAPI(title="AI Trading Agent — LiveKit Token Server", version="1.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.chat.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TokenRequest(BaseModel):
    room_name: str | None = None
    identity: str | None = None
    ttl_seconds: int = 3600


class TokenResponse(BaseModel):
    url: str
    room_name: str
    identity: str
    token: str
    expires_in: int


def _issue_token(room_name: str, identity: str, ttl_seconds: int) -> str:
    """LiveKit AccessToken 발급 (livekit-api 1.x)."""
    from livekit import api

    if not settings.livekit.is_configured:
        raise HTTPException(
            status_code=503,
            detail=(
                "LiveKit 이 설정되지 않았습니다. .env 의 LIVEKIT_URL/LIVEKIT_API_KEY/"
                "LIVEKIT_API_SECRET 을 실제 값으로 채우세요. "
                "(console 모드 테스트에는 토큰 서버가 필요 없습니다)"
            ),
        )

    token = (
        api.AccessToken(settings.livekit.api_key, settings.livekit.api_secret)
        .with_identity(identity)
        .with_name(identity)
        # livekit-api 2.x 의 with_ttl() 은 timedelta 를 받는다. 정수를 넘기면
        # to_jwt() 안에서 `datetime + int` 로 터져 500 이 된다.
        .with_ttl(timedelta(seconds=ttl_seconds))
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .to_jwt()
    )
    return token


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "livekit_configured": settings.livekit.is_configured,
        "livekit_url": settings.livekit.url,
        "default_room": settings.livekit.room_name,
        "ts": time.time(),
    }


@app.post("/token", response_model=TokenResponse)
async def create_token(
    req: TokenRequest,
    x_dev_secret: str | None = Header(default=None),
) -> TokenResponse:
    # 개발용 보호. 운영에서는 실제 인증으로 교체.
    if x_dev_secret != settings.chat.dev_secret:
        raise HTTPException(status_code=401, detail="invalid dev secret")

    room_name = req.room_name or settings.livekit.room_name
    identity = req.identity or f"user-{uuid.uuid4().hex[:8]}"
    ttl = max(60, min(req.ttl_seconds, 4 * 3600))

    token = _issue_token(room_name, identity, ttl)
    logger.info("토큰 발급 room=%s identity=%s ttl=%s", room_name, identity, ttl)
    return TokenResponse(
        url=settings.livekit.url,
        room_name=room_name,
        identity=identity,
        token=token,
        expires_in=ttl,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=settings.chat.host, port=settings.chat.port + 1)
