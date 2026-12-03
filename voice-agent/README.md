# AI Trading Agent V1.2 — PHASE 1 실행 가이드

PHASE 1의 빠른 시작. 상세 내용은 `docs/phase-1-voice.md`.

---

## 즉시 실행 (API 키 없이)

```bash
# 1. 의존성
cd voice-agent
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -e . pytest pytest-asyncio httpx

# 2. 테스트
.venv/bin/python -m pytest ../tests -v      # 22 passed

# 3. 텍스트 채팅 서버 (긴급정지는 API 키 없이 동작)
.venv/bin/python chat_server.py
curl -X POST http://127.0.0.1:8000/chat -H 'Content-Type: application/json' -d '{"text":"긴급 정지"}'

# 4. H5 클라이언트 (다른 터미널)
python3 -m http.server 8137 --directory ../dashboard/web
# → http://127.0.0.1:8137/test-client.html
```

## 음성 실행 (API 키 필요)

```bash
cp ../.env.example ../.env && chmod 600 ../.env
# LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET
# OPENAI_API_KEY / DEEPGRAM_API_KEY / CARTESIA_API_KEY

.venv/bin/python agent.py console   # 터미널에서 로컬 오디오 테스트
```

## Docker 전체 스택

```bash
cd ../docker && docker compose up -d --build
```

---

## 아키텍처 (PHASE 1)

```
[H5 / 스마트폰 브라우저]
   ├── 음성: LiveKit WebRTC ──→ agent.py
   └── 텍스트: HTTP/WS ───────→ chat_server.py
                                    │
                    둘 다 동일한 한국어 지시문 + LLM
                                    │
                          Kill Switch (LLM 이전 차단)
```

**PHASE 1 에는 주문/조회 도구가 없다.** 시세·잔고·주문·백테스트는 PHASE 2~4에서 연결한다.

---

## 주요 파일

| 파일 | 역할 |
|---|---|
| `agent.py` | LiveKit 음성 에이전트 |
| `chat_server.py` | 텍스트 폴백 (FastAPI) |
| `token_server.py` | LiveKit JWT 발급 |
| `kill_switch.py` | 한국어 긴급 정지 감지 |
| `instructions/ko.md` | 한국어 시스템 지시문 |
| `../config/agent-tokens.yaml` | 4종 Agent Token 정책 |
| `../dashboard/web/test-client.html` | H5 테스트 클라이언트 |
