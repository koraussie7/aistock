"""텍스트 채팅 폴백 서버 — V1.2 PHASE 1 신규 요구사항.

명세: "텍스트 채팅 폴백을 함께 제공한다" (§3.2, §6 PHASE 1)
      "텍스트 채팅 폴백 동시 제공 / 세션 관리 및 대화 기록 / 연결 장애 복구"

설계
  - LiveKit 세션과 별개로 HTTP/WebSocket 텍스트 채널을 제공한다.
  - 같은 LLM/지시문을 사용하므로 음성과 답변 톤이 일치한다.
  - 세션별 대화 이력을 메모리에 보관한다(재시작 시 소실 → PHASE 2 에서 DB 로 이동).
  - 긴급 정지는 음성과 동일하게 LLM 이전에 차단한다.

실행:  python chat_server.py      (기본 127.0.0.1:8000)
문서:  http://127.0.0.1:8000/docs
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from config.settings import configure_logging, load_settings  # noqa: E402
from kill_switch import get_kill_switch  # noqa: E402

logger = logging.getLogger("chat-server")
settings = load_settings()
configure_logging(settings.log_level)

app = FastAPI(title="AI Trading Agent — Text Chat Fallback", version="1.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.chat.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MAX_SESSIONS = 100
MAX_TURNS = 40

# LLM 키 없이도 동작하는 응답.
#
# 키가 없을 때 503 + ".env 의 OPENAI_API_KEY 를 확인하세요" 로 끝내면, 사용자는
# 아무것도 할 수 없는 오류만 보게 된다. 대화 탭은 조회·모의매매와 같은 화면의
# 일부이므로, 키 없이도 무엇이 가능한지 알려주는 응답을 돌려준다.
NO_KEY_REPLY = (
    "AI 대화 기능은 언어 모델 키 없이 실행 중입니다. "
    "조회·모의매매·전략 화면은 정상적으로 사용할 수 있으며, "
    "'긴급 정지'와 '긴급 정지 해제' 명령도 키 없이 동작합니다."
)

# session_id -> list[{"role","content","ts"}]
_sessions: "OrderedDict[str, list[dict]]" = OrderedDict()


def _get_history(session_id: str) -> list[dict]:
    if session_id not in _sessions:
        if len(_sessions) >= MAX_SESSIONS:
            _sessions.popitem(last=False)  # 가장 오래된 세션 제거
        _sessions[session_id] = []
    _sessions.move_to_end(session_id)
    return _sessions[session_id]


class ChatIn(BaseModel):
    session_id: str | None = None
    text: str = Field(min_length=1, max_length=2000)


class ChatOut(BaseModel):
    session_id: str
    reply_text: str
    kill_switch_active: bool
    ts: float


# ─────────────────────────────────────────────────────────────
# LLM 호출 (LiveKit inference 를 단일 턴으로 사용)
# ─────────────────────────────────────────────────────────────
async def generate_reply(history: list[dict], user_text: str) -> str:
    """대화 이력 + 새 발화로 응답 텍스트를 만든다.

    LiveKit 의 에이전트 세션을 쓰지 않고 inference.LLM 을 직접 호출하는 이유:
    텍스트 폴백은 WebRTC 세션과 독립적으로 동작해야 하기 때문이다(연결 장애 복구).
    """
    from livekit.agents import llm as lk_llm

    from agent import load_instructions  # 같은 디렉터리

    messages = [lk_llm.ChatMessage(role="system", content=[load_instructions()])]
    for turn in history[-MAX_TURNS:]:
        messages.append(
            lk_llm.ChatMessage(
                role=turn["role"],
                content=[turn["content"]],
            )
        )
    messages.append(lk_llm.ChatMessage(role="user", content=[user_text]))

    model = settings.models.llm_model
    if model.startswith("openai/"):
        from livekit.plugins import openai as lk_openai  # noqa: PLC0415

        # OPENROUTER_API_KEY / LLM_BASE_URL 이 설정되어 있으면 OpenAI 호환
        # 엔드포인트(OpenRouter 등)로 호출한다. base_url 을 넘기지 않으면 항상
        # api.openai.com 으로 가서 OpenRouter 키가 있어도 인증이 실패한다.
        kwargs = {}
        if settings.models.llm_base_url:
            kwargs["base_url"] = settings.models.llm_base_url
        if settings.models.llm_api_key:
            kwargs["api_key"] = settings.models.llm_api_key
        llm = lk_openai.LLM(model=model.split("/", 1)[-1], **kwargs)
    else:
        from livekit.agents import inference  # noqa: PLC0415

        llm = inference.LLM(model)

    stream = llm.chat(chat_ctx=lk_llm.ChatContext(items=messages))
    parts: list[str] = []
    async for chunk in stream:
        if chunk.delta and chunk.delta.content:
            parts.append(chunk.delta.content)
    await stream.aclose()
    return "".join(parts).strip() or "죄송해요, 응답을 만들지 못했습니다."


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "sessions": len(_sessions),
        "kill_switch_active": get_kill_switch().is_active,
        "llm_model": settings.models.llm_model,
        "ts": time.time(),
    }


@app.post("/chat", response_model=ChatOut)
async def chat(payload: ChatIn) -> ChatOut:
    session_id = payload.session_id or f"sess-{uuid.uuid4().hex[:12]}"
    history = _get_history(session_id)
    text = payload.text.strip()
    ks = get_kill_switch()

    # 1) 해제 명령을 정지 감지보다 먼저 검사한다.
    #    ("긴급 정지 해제" 가 정지 트리거로 오인되는 것을 막는다)
    if ks.is_active and any(k in text for k in ("해제", "풀어", "재개")):
        ks.deactivate(source="text")
        reply = "긴급 정지 상태를 해제했습니다."
        history.append({"role": "user", "content": text, "ts": time.time()})
        history.append({"role": "assistant", "content": reply, "ts": time.time()})
        return ChatOut(
            session_id=session_id, reply_text=reply, kill_switch_active=False, ts=time.time()
        )

    # 2) 긴급 정지 — LLM 이전에 차단 (음성 경로와 동일 규칙)
    if ks.detect(text, source="text"):
        reply = (
            "긴급 정지 명령을 접수했습니다. 신규 주문을 모두 차단했습니다. "
            "해제하려면 '긴급 정지 해제'라고 말씀해 주세요."
        )
        history.append({"role": "user", "content": text, "ts": time.time()})
        history.append({"role": "assistant", "content": reply, "ts": time.time()})
        return ChatOut(
            session_id=session_id, reply_text=reply, kill_switch_active=True, ts=time.time()
        )

    # 3) 일반 대화
    # 키가 설정되지 않았다면 LLM 을 호출하지 않는다. 호출해서 실패시키면 사용자에게는
    # 원인을 알 수 없는 503 만 남는다. 키 없이 도는 것은 이 배포의 정상 상태일 수 있으므로,
    # 무엇이 가능한지 안내하고 200 으로 응답한다.
    if not settings.models.has_openai:
        reply = NO_KEY_REPLY
        history.append({"role": "user", "content": text, "ts": time.time()})
        history.append({"role": "assistant", "content": reply, "ts": time.time()})
        if len(history) > MAX_TURNS * 2:
            del history[: len(history) - MAX_TURNS * 2]
        return ChatOut(
            session_id=session_id,
            reply_text=reply,
            kill_switch_active=ks.is_active,
            ts=time.time(),
        )
    try:
        reply = await asyncio.wait_for(generate_reply(history, text), timeout=45)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="LLM 응답 시간 초과") from None
    except Exception as exc:  # 키는 있으나 호출이 실패한 경우
        logger.exception("LLM 호출 실패")
        raise HTTPException(
            status_code=503,
            detail="AI 응답을 생성하지 못했습니다. 잠시 후 다시 시도해 주세요.",
        ) from exc

    history.append({"role": "user", "content": text, "ts": time.time()})
    history.append({"role": "assistant", "content": reply, "ts": time.time()})
    if len(history) > MAX_TURNS * 2:
        del history[: len(history) - MAX_TURNS * 2]

    return ChatOut(
        session_id=session_id,
        reply_text=reply,
        kill_switch_active=ks.is_active,
        ts=time.time(),
    )


@app.delete("/session/{session_id}")
async def reset_session(session_id: str) -> dict:
    _sessions.pop(session_id, None)
    return {"ok": True, "session_id": session_id}


@app.websocket("/ws/chat")
async def ws_chat(ws: WebSocket) -> None:
    """스트리밍이 필요 없는 초기 버전: 메시지 단위 요청/응답."""
    await ws.accept()
    session_id = f"sess-{uuid.uuid4().hex[:12]}"
    await ws.send_json({"type": "ready", "session_id": session_id})
    try:
        while True:
            data = await ws.receive_json()
            payload = ChatIn(session_id=session_id, text=str(data.get("text", "")))
            out = await chat(payload)
            await ws.send_json({"type": "reply", **out.model_dump()})
    except WebSocketDisconnect:
        logger.info("ws 연결 종료 session=%s", session_id)
    except Exception:
        logger.exception("ws 오류 session=%s", session_id)
        await ws.close()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=settings.chat.host, port=settings.chat.port)
