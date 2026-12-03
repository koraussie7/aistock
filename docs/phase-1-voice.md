# PHASE 1 — LiveKit 음성 대화 구축

**문서 버전**: V1.2 / PHASE 1
**작성일**: 2026-12-03
**상태**: 코드 완료, 로컬 검증 완료, LiveKit Cloud/한국어 음성 실측 대기

---

## 1. 목표 (명세 §6 PHASE 1)

> 스마트폰에서 한국어 음성 + 텍스트로 GPT와 대화한다.
> - 텍스트 채팅 폴백 동시 제공 (V1.2 신규)
> - 세션 관리 및 대화 기록
> - 연결 장애 복구
> - 이 단계에서는 주문 기능을 연결하지 않는다.

---

## 2. 구현 결과

### 2.1 디렉터리

```
autotrading/
├── .env.example
├── .gitignore
├── config/
│   ├── settings.py              # 공통 설정 로더 (.env)
│   └── agent-tokens.yaml        # 4종 Agent Token 정책 (PHASE 2+ 사용)
├── voice-agent/
│   ├── pyproject.toml
│   ├── agent.py                 # LiveKit 음성 에이전트
│   ├── chat_server.py           # 텍스트 채팅 폴백 (FastAPI + WebSocket)
│   ├── token_server.py          # LiveKit JWT 발급
│   ├── kill_switch.py           # 한국어 긴급 정지 감지
│   └── instructions/ko.md       # 한국어 시스템 지시문
├── dashboard/web/test-client.html   # H5 테스트 클라이언트
├── docker/
│   ├── Dockerfile.agent
│   └── docker-compose.yml
└── tests/voice/test_kill_switch.py
```

### 2.2 컴포넌트별 역할

| 컴포넌트 | 파일 | 역할 |
|---|---|---|
| 음성 에이전트 | `voice-agent/agent.py` | LiveKit RTC 세션, 한국어 STT→LLM→TTS, Kill Switch 선차단 |
| 텍스트 폴백 | `voice-agent/chat_server.py` | HTTP/WS 채팅, 동일 LLM/지시문, 세션 이력 |
| 토큰 서버 | `voice-agent/token_server.py` | H5/모바일용 LiveKit JWT 발급 |
| Kill Switch | `voice-agent/kill_switch.py` | 한국어 정지 명령 결정적 감지 (LLM 비의존) |
| 테스트 클라이언트 | `dashboard/web/test-client.html` | 스마트폰 브라우저에서 음성/텍스트 테스트 |

---

## 3. 실제 검증한 것 (✅ VERIFIED)

본 PHASE 에서 **실제로 실행해서 확인한** 항목:

| # | 검증 항목 | 방법 | 결과 |
|---|---|---|---|
| 1 | `livekit-agents 1.9.1` API 정합성 | 패키지 설치 후 시그니처 직접 조회 | ✅ `AgentServer`, `AgentSession`, `mcp.*`, `inference.*` 모두 일치 |
| 2 | 에이전트 기동 | `python agent.py console` | ✅ "세션 시작" 로그까지 도달, 모델 3종 로드 |
| 3 | Kill Switch 한국어 감지 | 22개 단위 테스트 | ✅ 22 passed |
| 4 | Kill Switch API | `curl POST /chat` | ✅ 정지 → `true`, 해제 → `false` |
| 5 | 텍스트 폴백 서버 기동 | `python chat_server.py` | ✅ `/health`, `/chat`, `/ws/chat` 동작 |
| 6 | H5 클라이언트 렌더 | headless 브라우저 snapshot | ✅ 요소 5개 정상, 레이아웃 깨짐 없음 |
| 7 | H5 E2E (정지/해제) | 브라우저 자동화 스크립트 | ✅ 정지 배너 1회, 해제 시 배너 제거 |
| 8 | CORS | 브라우저 fetch | ✅ 수정 후 통과 (아래 §5) |
| 9 | 토큰 서버 기동 | import + route 확인 | ✅ `/health`, `/token` 등록 |

### 3.1 실제로 발견하고 고친 버그 3건

브라우저/curl 로 실제 실행했기 때문에 발견된 것들:

1. **"긴급 정지 해제" 가 정지 명령으로 오인됨**
   - 원인: 강한 트리거("긴급 정지")를 먼저 검사해 해제 문장이 걸림
   - 수정: 해제 검사를 정지 감지보다 **먼저** 수행 (agent.py, chat_server.py 양쪽)

2. **H5 CORS 차단**
   - 원인: 기본 `CHAT_CORS_ORIGINS` 가 8080 만 허용, 실제 테스트는 8137
   - 수정: 개발 기본값에 8080/8137/5173 포함 (settings.py, .env.example)

3. **긴급 정지 배너 중복 표시**
   - 원인: 로컬 감지와 서버 응답이 각각 배너 추가
   - 수정: `id="kill-banner"` 로 1회만 표시, 해제 시 제거

---

## 4. 아직 검증하지 못한 것 (❓ REQUIRES INPUT)

| 항목 | 필요한 것 | 막힌 이유 |
|---|---|---|
| 한국어 음성 왕복 (STT→TTS) | `DEEPGRAM_API_KEY`, `CARTESIA_API_KEY` | API 키 없음 |
| GPT 한국어 응답 품질 | `OPENAI_API_KEY` | API 키 없음 |
| 한국어 TTS 음성 ID | 실측 후 `TTS_VOICE_KO` 확정 | 위와 동일 |
| LiveKit Cloud/self-host 연결 | `LIVEKIT_URL/API_KEY/API_SECRET` | 서버 미정 |
| 스마트폰 실기기 접속 | 서버 공인 주소 + HTTPS | 서버 미정 |
| 연결 장애 복구 | 실제 네트워크 단절 시나리오 | LiveKit 서버 필요 |

> 위 6개는 **API 키와 LiveKit 서버 정보만 들어오면 즉시 검증 가능**하도록 코드가 준비되어 있다.

---

## 5. 실행 방법

### 5.1 텍스트만으로 즉시 테스트 (API 키 불필요)

```bash
cd voice-agent
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -e . pytest pytest-asyncio httpx

# 긴급 정지 경로는 API 키 없이 동작한다
.venv/bin/python chat_server.py          # http://127.0.0.1:8000

curl -X POST http://127.0.0.1:8000/chat \
  -H 'Content-Type: application/json' -d '{"text":"긴급 정지"}'
```

### 5.2 H5 클라이언트

```bash
python3 -m http.server 8137 --directory dashboard/web
# 브라우저에서 http://127.0.0.1:8137/test-client.html
```

### 5.3 음성 (LiveKit + API 키 필요)

```bash
cp .env.example .env && chmod 600 .env
# .env 에 LIVEKIT_*, OPENAI_API_KEY, DEEPGRAM_API_KEY, CARTESIA_API_KEY 입력

cd voice-agent
.venv/bin/python agent.py console   # 터미널 로컬 오디오 (LiveKit 서버 불필요)
.venv/bin/python agent.py dev       # LiveKit 서버 연결
```

### 5.4 Docker 전체 스택

```bash
cd docker
docker compose up -d --build
# web: http://127.0.0.1:8080, chat: :8000, token: :8001, livekit: :7880
```

---

## 6. 완료 조건 대조

| 명세 완료 조건 | 상태 |
|---|---|
| 스마트폰에서 한국어로 질문하고 음성/텍스트로 답변 | ⏳ 코드 완료, API 키/서버 필요 |
| 텍스트 채팅 폴백 동시 제공 | ✅ 구현 + 검증 |
| 세션 관리 및 대화 기록 | ✅ 세션 ID + 이력 (메모리) |
| 연결 장애 복구 | ⏳ 텍스트 폴백으로 우회 가능, LiveKit 재연결 실측 필요 |
| 이 단계에서는 주문 기능을 연결하지 않는다 | ✅ 주문 도구 자체가 없음 |

→ **PHASE 1 코드는 완료**. 남은 것은 **자격증명 투입 후 실측**뿐이다.

---

## 7. 다음 PHASE 진입 전 필요한 입력

1. `OPENAI_API_KEY` (GPT)
2. `DEEPGRAM_API_KEY` + `CARTESIA_API_KEY` (한국어 STT/TTS)
3. LiveKit Cloud 프로젝트 URL/키 또는 self-host 결정
4. Ubuntu 서버 SSH 접속 정보 (배포용)

이 4개가 준비되면 PHASE 1 실측 → PHASE 2 (QuantDinger MCP 조회 연결)로 진행한다.

---

**문서 종료 / PHASE 1 / docs/phase-1-voice.md**
