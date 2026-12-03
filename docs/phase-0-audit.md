# PHASE 0 Audit — 기존 환경 및 소스 코드 분석

**문서 버전**: V1.2 / PHASE 0
**작성일**: 2026-12-03
**대상 시스템**: AI Trading Agent V1.2 (QuantDinger + LiveKit Agents 통합)
**원칙**: 문서상 기능과 실제 작동이 확인된 기능을 명확히 구분한다.

---

## 0. 문서 신뢰도 표시 규칙

이 문서의 모든 항목은 다음 3단계 라벨로 표시한다.

| 라벨 | 의미 | 작성 근거 |
|------|------|----------|
| ✅ **VERIFIED** | 공식 저장소/문서를 직접 조회하여 사실임을 확인 | 본 PHASE 0 작업에서 `web_fetch`/`web_search`로 확인 |
| 📄 **DOCS** | 공식 문서에 명시되어 있으나, 본 PHASE에서는 직접 실행/호출 검증을 아직 수행하지 않음 | README, INSTALLATION.md 등 공식 문서 |
| ❓ **REQUIRES INPUT** | 사용자/운영자가 제공해야 하는 정보 | 본 환경에서는 직접 수집 불가 |

---

## 1. 작업 요약

PHASE 0의 목적은 **"무엇이 이미 검증된 사실이고, 무엇이 사용자/운영 환경에서 확인되어야 하는지"** 를 분리하는 것이다.

본 PHASE 0에서 직접 확인한 사실:

- QuantDinger 저장소의 README/INSTALLATION 핵심 구조
- QuantDinger 공식 MCP 서버(`quantdinger-mcp`)의 존재와 보안 모델
- LiveKit Agents 저장소의 핵심 API와 예제 구조
- LiveKit Agents의 MCP 통합 예제 존재
- 본 작업 환경(macOS)에서 GitHub 네트워크 접근과 `git` 사용 가능

본 PHASE 0에서 확인하지 못한 사실 (사용자 제공 필요):

- 기존 Ubuntu 서버의 실제 호스트명/IP/접속 정보
- Ubuntu 서버에 이미 설치된 서비스와 포트 점유 상태
- 기존 QuantDinger 설치/실행 이력
- LiveKit Cloud 가입 여부 및 자격증명
- Alpaca / IBKR 등 브로커 API 키 보유 여부

---

## 2. QuantDinger (OpenByteInc/QuantDinger) 분석

공식 저장소: <https://github.com/OpenByteInc/QuantDinger>

### 2.1 프로젝트 개요 ✅ VERIFIED

> "QuantDinger is an **open-source AI Trading OS** for independent traders, Python strategy authors, and small teams. Its local-first, self-hosted design keeps market data, strategy code, broker credentials, and deployment under the operator's control."
> — [README](https://github.com/OpenByteInc/QuantDinger)

핵심 구성요소:

- Multi-provider AI 시장 분석
- Python indicator / Strategy API V2 개발 환경
- 백테스트, 팩터 디스커버리, 워크플로우
- Paper / Live 멀티자산 실행
- Web, Mobile H5, Human API, **Agent Gateway**, **MCP** 액세스
- PostgreSQL 기반 상태/워커/감사로그, 옵션 모니터링

> "Strategy code, risk settings, credentials, and deployment remain under the operator's control."
> — [README](https://github.com/OpenByteInc/QuantDinger)

→ 본 프로젝트는 "QuantDinger가 자기 책임 하에 self-hosted 되어 있다"는 전제에서, V1.2 음성 에이전트를 그 앞단에 얹는 구조로 통합한다.

### 2.2 설치 / 운영 인터페이스 ✅ VERIFIED

| Surface | 기본 주소 | 목적 | 출처 |
|---|---|---|---|
| Desktop Web | `http://127.0.0.1:8888` | 관리/리서치/백테스트/트레이딩 | [INSTALLATION.md](https://github.com/OpenByteInc/QuantDinger/blob/main/docs/getting-started/INSTALLATION.md) |
| Mobile H5 | `http://127.0.0.1:8889` | 모바일 브라우저 | [INSTALLATION.md](https://github.com/OpenByteInc/QuantDinger/blob/main/docs/getting-started/INSTALLATION.md) |
| Backend health | `http://127.0.0.1:5000/api/health` | 서비스 상태 확인 | [INSTALLATION.md](https://github.com/OpenByteInc/QuantDinger/blob/main/docs/getting-started/INSTALLATION.md) |
| OpenAPI | `http://127.0.0.1:5000/openapi.json` | 기계 판독 API 계약 | [INSTALLATION.md](https://github.com/OpenByteInc/QuantDinger/blob/main/docs/getting-started/INSTALLATION.md) |

설치 경로:

- 권장: `curl -fsSL https://raw.githubusercontent.com/OpenByteInc/QuantDinger/main/install.sh | bash`
- 결과 디렉터리: `~/quantdinger`

### 2.3 v5 아키텍처 변경점 ✅ VERIFIED

README가 명시한 v5 경계:

- HTTP API는 더 이상 장기 트레이딩/스케줄러 루프를 보유하지 않음
- 트레이딩/스케줄링/Celery/마이그레이션은 별도 프로세스
- **신뢰된(trusted) 워커**가 전략 소유권·계좌 검사·주문 제출을 보유
- **신뢰되지 않은(untrusted) Strategy API V2**는 자격증명 없는 샌드박스 자식 프로세스에서 실행
- 캐시 Redis와 작업용(durable) Redis가 별도 인스턴스/축출 정책 사용
- 고위험 API 계약은 OpenAPI로 표현되고 테스트로 보호됨
- JSON 로그, request ID, Prometheus 메트릭, 대시보드, 알람 규칙 옵션 제공
- 운영 overlay는 비루트 사용자, read-only 루트 FS, capability drop, resource limit 적용

→ **V1.2의 "Risk Engine은 독립"** 원칙은 QuantDinger v5의 "trusted worker 분리" 철학과 일치한다. 우리는 그 trusted-worker 경계 앞에 별도 Risk Engine을 두어 이중 방어를 한다.

### 2.4 보안 경계 (QuantDinger가 이미 강제하는 것) ✅ VERIFIED

- `5000`, `5432`, `6379`, `29092` 포트는 **절대 인터넷에 직접 노출 금지**
- `.env`, 브로커 자격증명, 모델 키, 결제 시크릿을 커밋 금지
- PostgreSQL 볼륨을 설치 지름길로 삭제 금지
- 모바일 앱은 단독 백엔드가 아니라 QuantDinger 서버에 도달하는 클라이언트

→ V1.2의 "기존 Ubuntu 서버 서비스에 영향 금지"와 직접적으로 일치. 음성 에이전트는 별도 포트/별도 서비스로 운영한다.

### 2.5 Agent Gateway ✅ VERIFIED

README/문서에서 "Agent Gateway"가 명시적으로 언급됨. 정식 엔드포인트 베이스: **`/api/agent/v1`** (다음 섹션 2.6 MCP 서버 문서에서 직접 확인).

기능:

- AI 에이전트가 QuantDinger 기능을 표준 HTTP로 호출
- Token Scope 기반 접근 제어 (R/W/B/T)
- 전략 행(row) redact, 자격증명 필드 redact

### 2.6 QuantDinger 공식 MCP 서버 ✅ VERIFIED

PyPI: [`quantdinger-mcp`](https://pypi.org/project/quantdinger-mcp/) (Apache-2.0)

본 PHASE 0에서 직접 확인한 보안 모델:

| 항목 | 정책 |
|---|---|
| **Live trading** | **MCP로는 불가.** `quick-trade/*` 엔드포인트는 의도적으로 wrapping하지 않음 |
| Scope gating | 서버에서만 강제. MCP는 토큰을 그대로 전달 |
| 자격증명 보호 | 알려진 credential 필드(`api_key`, `secret`, `passphrase` 등) JSON 응답에서 redact |
| 전략 redact | Gateway가 전략 행을 redact 후 반환 |
| Long job | `stream_job_until_done`이 이벤트 수/지속시간 캡, `wait_for_job`이 폴 시간 캡 |
| LLM 비용 | `submit_ai_optimize`는 `confirm_llm_usage=true` 필수 |
| Payload 한도 | indicator Python 소스 512 KiB (Gateway와 MCP 양쪽에서) |

전송 모드:

- **stdio**: 데스크톱 IDE (Cursor 등)
- **Streamable HTTP / SSE**: 원격 에이전트, 기본 포트 `7800`

필수 환경변수:

```
QUANTDINGER_BASE_URL=http://localhost:8888
QUANTDINGER_AGENT_TOKEN=qd_agent_xxxxx
QUANTDINGER_MCP_TRANSPORT=streamable-http   # 또는 sse, stdio
QUANTDINGER_MCP_HOST=0.0.0.0
QUANTDINGER_MCP_PORT=7800
```

→ **V1.2 통합의 가장 중요한 발견**: 라이브 트레이딩을 제외한 모든 조회/전략/모의매매 작업은 **공식 MCP 서버를 그대로 재사용**할 수 있다. 별도 MCP 어댑터를 만들 필요 없음.

### 2.7 백엔드 surface에서 노출되지 않은, 본 PHASE 0에서 미확인 항목 ❓ REQUIRES INPUT

- Agent Gateway의 구체적 엔드포인트 목록 (README에 명시 없음, OpenAPI/`/api/agent/v1` 별도 확인 필요)
- Strategy API V2의 정확한 함수 시그니처
- 브로커 어댑터가 Alpaca / IBKR를 기본 지원하는지, 아니면 별도 어댑터가 필요한지
- emergency_stop 엔드포인트의 정확한 경로/메서드

→ 본 PHASE 0에서는 README/OpenAPI/INSTALLATION 문서 범위 내에서만 확인. 코드 레벨 확인은 PHASE 2 진입 전에 수행.

---

## 3. LiveKit Agents 분석

공식 저장소: <https://github.com/livekit/agents>
공식 문서: <https://docs.livekit.io/agents/>

### 3.1 핵심 개념 ✅ VERIFIED

| 개념 | 역할 | 출처 |
|---|---|---|
| `Agent` | 정의된 instruction을 가진 LLM 기반 애플리케이션 | [README](https://github.com/livekit/agents) |
| `AgentSession` | 에이전트 컨테이너, 엔드유저 상호작용 관리 | [README](https://github.com/livekit/agents) |
| `entrypoint` | 대화 세션의 시작점 (웹 서버의 request handler와 유사) | [README](https://github.com/livekit/agents) |
| `AgentServer` | 작업 스케줄링/에이전트 세션 실행을 조정 | [README](https://github.com/livekit/agents) |

### 3.2 핵심 통합 ✅ VERIFIED

- STT/LLM/TTS/Realtime API를 자유 조합 (Deepgram, Cartesia, OpenAI 등)
- 내장된 작업 스케줄링 + dispatch API
- WebRTC 클라이언트 SDK 생태계
- Telephony 통합 (SIP)
- RPC, Data API로 클라이언트와 데이터 교환
- **시맨틱 턴 디텍션** (LiveKit 모델 기반)
- **MCP 네이티브 지원** — MCP 서버 도구를 한 줄로 통합
- 내장 테스트 프레임워크 + judge LLM

설치:

```bash
pip install "livekit-agents[openai,deepgram,cartesia]"
```

### 3.3 표준 음성 에이전트 스켈레톤 ✅ VERIFIED

README에서 직접 확인한 패턴:

```python
from livekit.agents import (
    Agent, AgentServer, AgentSession, JobContext,
    RunContext, cli, function_tool, inference,
)

@function_tool
async def lookup_weather(context: RunContext, location: str):
    """Used to look up weather information."""
    return {"weather": "sunny", "temperature": 70}

server = AgentServer()

@server.rtc_session()
async def entrypoint(ctx: JobContext):
    session = AgentSession(
        vad=inference.VAD(),
        stt=inference.STT("deepgram/nova-3", language="multi"),
        llm=inference.LLM("google/gemma-4-31b-it"),
        tts=inference.TTS("cartesia/sonic-3", voice="..."),
    )
    agent = Agent(
        instructions="You are a friendly voice assistant built by LiveKit.",
        tools=[lookup_weather],
    )
    await session.start(agent=agent, room=ctx.room)
```

### 3.4 MCP 통합 예제 존재 ✅ VERIFIED

저장소 안에 `examples/voice_agents/mcp/` 가 있다 (직접 확인한 파일: `mcp-agent.py`, `server.py`). 즉, LiveKit Agents에서 MCP 서버 도구를 그대로 사용할 수 있는 공식 샘플이 존재한다.

→ **V1.2 통합의 두 번째 핵심 발견**: LiveKit Agents → MCP 클라이언트 → `quantdinger-mcp` (stdio 또는 HTTP) 로 직접 연결 가능. 우리 쪽에는 도구 호출 어댑터를 새로 만들 필요가 없다.

### 3.5 GPT-Live (Realtime) 모델 ✅ VERIFIED (README 기준)

- `livekit.plugins.openai.realtime.GPTLiveModel`
- `AgentSession`의 `llm`에 전달하여 사용
- `voice`, `model` 파라미터 제공
- Realtime 모델은 자체 턴 디텍션과 barge-in 처리
- Barge-in에는 VAD가 별도 필요 (Realtime 모드에선 자동 VAD가 비활성화)
- 정확한 단어 스크립트가 필요하면 STT-LLM-TTS 파이프라인을 권장

### 3.6 한국어 음성 I/O 전략 📄 DOCS (코드 미실행)

본 PHASE 0에서는 실제 한국어 TTS 음성 재생까지 실행하지 않았다. 다만 다음 조합은 문서상 모두 지원된다:

- STT: Deepgram `nova-3` + `language="multi"` (다국어)
- TTS: Cartesia `sonic-3` 음성 (한국어 음성 ID는 PHASE 1에서 별도 검증)
- 또는 OpenAI TTS 음성 (`onyx`, `nova`, `shimmer` 등 한국어 화자 검증 필요)

→ 한국어 STT/TTS 음성 ID 검증은 PHASE 1에서 실제 음성 발화로 테스트한다.

### 3.7 LiveKit Agents에서 미확인 항목 ❓ REQUIRES INPUT

- LiveKit Cloud 또는 self-hosted LiveKit 서버 사용 결정
- `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` 발급 경로
- 스마트폰 클라이언트(Android/iOS)에서 LiveKit 토큰을 어떻게 발급할지 (자체 토큰 발급 서버 필요)
- GPT API key 보유 여부 (OpenAI 공식 키 vs Azure OpenAI vs 자체 호환 endpoint)
- 한국어 TTS 제공자 최종 선택 (Cartesia vs OpenAI vs 다른)

---

## 4. 기존 Ubuntu 서버 환경 — 사용자 확인 필요

> 이 섹션은 본 PHASE 0 환경(macOS 개발 머신)에서 직접 SSH로 접속해 수집할 수 없으므로 **사용자가 제공한 출력으로 채워야 한다**.

아래 명령 결과를 텍스트로 붙여 넣어 주면, 본 문서의 "✅ VERIFIED" 영역으로 승격된다.

```bash
# 서버 기본 정보
uname -a
cat /etc/os-release
uptime

# 컨테이너/서비스 상태
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}\t{{.Status}}'
docker compose ls   # (해당되는 경우)
ss -tlnp | head -40  # 또는 netstat -tlnp

# 언어 런타임
python3 --version
node --version 2>/dev/null || echo "node 없음"
which docker docker-compose

# 디스크/메모리
df -h / | head -5
free -h

# 기존에 떠 있는 QuantDinger 관련 컨테이너/디렉터리
ls -la ~/quantdinger 2>/dev/null || echo "없음"
ls -la /opt 2>/dev/null | head -20

# 기존 백그라운드 서비스 (systemd)
systemctl list-units --type=service --state=running | head -30
```

### 4.1 채워야 할 필드

| 항목 | 현재 상태 | 사용자 입력 |
|---|---|---|
| 서버 호스트명/IP | ❓ 미확인 | (입력 필요) |
| OS 버전 | ❓ 미확인 | (입력 필요) |
| Docker / Compose 설치 | ❓ 미확인 | (입력 필요) |
| 기존 QuantDinger 설치 여부 | ❓ 미확인 | (입력 필요) |
| 사용 가능한 포트 | ❓ 미확인 | (입력 필요) |
| Python / Node 버전 | ❓ 미확인 | (입력 필요) |
| 백업 정책 | ❓ 미확인 | (입력 필요) |

---

## 5. 외부 서비스 자격증명 보유 현황

| 서비스 | 용도 | 보유 여부 |
|---|---|---|
| LiveKit Cloud 계정 | 음성 통신 인프라 | ❓ |
| LiveKit 자체 호스팅 | self-host 시 | ❓ |
| OpenAI / GPT API | 대화/분석/전략 생성 | ❓ |
| Alpaca Paper API | 미국 주식 모의매매 | ❓ |
| Alpaca Live API | 미국 주식 실거래 | ❓ |
| Interactive Brokers (IBKR) | 다중자산 실거래 (선택) | ❓ |
| 한국어 TTS/STT 추가 제공자 | 옵션 | ❓ |

→ **PHASE 0에서는 실거래 자격증명이 없어도 된다.** PHASE 6~8까지 도달하기 전에 별도 승인 절차와 함께 발급받는다.

---

## 6. 본 PHASE 0의 발견 요약

### 6.1 재사용 확정 (코드를 새로 만들지 않는 것)

1. **QuantDinger 공식 MCP 서버 (`quantdinger-mcp`)** — 조회/전략/모의매매의 MCP 통합은 이걸 그대로 쓴다.
2. **LiveKit Agents MCP 클라이언트** — `examples/voice_agents/mcp/` 패턴을 그대로 따른다.
3. **LiveKit Agents `function_tool`** — 한국어 음성 명령 → 도구 호출 흐름은 표준 패턴 사용.
4. **QuantDinger OpenAPI (`/openapi.json`)** — 백엔드 API 계약 검증용.

### 6.2 새로 만들어야 하는 것 (V1.2 핵심 신규 컴포넌트)

1. **독립 Risk Engine** — QuantDinger v5의 trusted-worker 경계 앞에 추가되는 이중 방어.
2. **Agent Token 정책 (4종)** — voice-readonly / voice-strategy / voice-paper / voice-live.
3. **텍스트 채팅 폴백** — LiveKit 세션과 동시에 HTTP/WebSocket 텍스트 입력 채널.
4. **Kill Switch 우선 처리 파이프라인** — 일반 대화 흐름을 무시하고 최우선 처리.
5. **Personal Memory** — 사용자 선호/전략 이력 영속 저장.
6. **Notification 어댑터** — 음성/푸시 통합.

### 6.3 아직 검증되지 않은 것

- QuantDinger 백엔드 실제 엔드포인트 (OpenAPI는 PHASE 2 시작 시 확인)
- 한국어 STT/TTS 음성 ID 실측 (PHASE 1)
- LiveKit 모바일 클라이언트 토큰 발급 흐름 (PHASE 1)
- 브로커 어댑터의 Alpaca/IBKR 지원 여부 및 키 형태 (PHASE 6 직전 확인)

---

## 7. 다음 PHASE를 위한 결정 사항

- 본 PHASE 0 산출물 사용자 검토 후, PHASE 1 진입 시 다음 정보를 선확보한다:
  - Ubuntu 서버 SSH 접속 정보
  - LiveKit Cloud 또는 self-host 결정
  - 한국어 TTS/STT 기본 제공자 1개 선택
  - GPT API 키 안전 보관 방식 (서버 `.env` + `chmod 600`, QuantDinger 정책과 동일)

---

**문서 종료 / PHASE 0 / docs/phase-0-audit.md**
