# stock.golive.wiki — 핸드오프

작성: 2026-12-03 · 저장소: https://github.com/koraussie7/aistock (branch `main`)

이 문서는 **다음 사람이 이어받기 위해 필요한 모든 것**을 담는다. 무엇이 동작하는지,
무엇이 아직 막혀 있는지, 그리고 각 주장의 근거를 구분해서 적었다.

---

## 1. 지금 동작하는 것

| 기능 | 상태 | 근거 |
|---|---|---|
| 대시보드 5개 탭 (개요/관심/모의매매/전략/대화) | ✅ | 브라우저 렌더 확인 |
| 주문 상태 표시 (부분체결 등) | ✅ | 백엔드가 내보내는 `partially_filled` 등 9개 상태 매핑 확인 |
| OpenRouter LLM (채팅 서버) | ✅ | 실제 API 호출 200 응답 |
| 음성 대화 (LiveKit) | ✅ 코드 완성 | 로컬 LiveKit으로 룸 접속·에이전트 오디오 구독까지 검증 |
| **moltis 에이전트 대화** | ✅ | 브라우저에서 한국어 질문 → 에이전트 응답 수신 |

## 2. 아직 막혀 있는 것 (중요)

### 2-1. STT/TTS 키 없음 → 음성은 "반쪽"

음성 파이프라인은 `inference` 게이트웨이 경로를 쓴다. 여기에는 **Deepgram(STT) /
Cartesia(TTS) 키가 필요**하다. LLM은 OpenRouter로 동작하지만, 말을 알아듣고
소리로 답하는 부분은 아직 안 된다.

```
현재: 마이크 → (STT 없음) → LLM ✅ → (TTS 없음) → 스피커 없음
```

**해결책**: `.env`에 `DEEPGRAM_API_KEY`, `CARTESIA_API_KEY` 추가.
또는 별도 작업으로 로컬 Whisper/Piper를 붙인다.

### 2-2. LiveKit URL 미확정

`.env`의 `LIVEKIT_URL`이 `ws://127.0.0.1:7880`(로컬 테스트값)이다.
받은 키(`CA_Mi2akVyJw7Hx` / `f85061…488ce`)는 **LiveKit Cloud 키**이므로
URL을 `wss://<프로젝트>.livekit.cloud`로 바꿔야 실제로 연결된다.
키 쌍 자체는 서명 검증으로 유효함을 확인했다.

### 2-3. stock 사이트에 iframe 임베드 불가

**moltis는 iframe 임베드를 명시적으로 차단한다.**

```
CSP: frame-ancestors 'none'   → 모든 프레임 삽입 거부
```

게다가 CORS는 same-origin만 허용하고, Web UI는 패스키 로그인이 필수다
(`login.html`, `setup-required.html`).

**그래서 택한 방법**: iframe 대신 **GraphQL API로 직접 대화**한다 (`js/agent.js`).
프로덕션에서는 반드시 **같은 오리진 리버스 프록시**가 필요하다 →
[`deploy/nginx-agent.conf`](../deploy/nginx-agent.conf).

---

## 3. 아키텍처

```
브라우저 (stock.golive.wiki)
│
├─ 일반 채팅 ──► chat_server.py :8000 ──► OpenRouter (LLM)
│
├─ 음성 ──────► token_server.py :8001 ──► LiveKit ──► agent.py (worker)
│                                                    ├─ STT: Deepgram  ⚠️ 키 필요
│                                                    ├─ LLM: OpenRouter ✅
│                                                    └─ TTS: Cartesia  ⚠️ 키 필요
│
└─ 에이전트 ──► /agent (리버스 프록시) ──► moltis gateway :52745
                                          ├─ GraphQL POST  /graphql
                                          └─ GraphQL WS    /graphql-ws
```

## 4. moltis 연동의 핵심 (다음 사람이 꼭 알아야 할 것)

조사 과정에서 **문서에 없는 함정**이 있었다. 시간을 아끼길 바란다.

### 4-1. REST로는 대화가 안 된다

| 시도 | 결과 |
|---|---|
| `POST /api/chat` | ❌ 그런 엔드포인트 없음 |
| `chat.send` (GraphQL) | ✅ 접수되지만 **`BoolResult`(ok)만 반환** |
| `chat.history` | ⚠️ **user 메시지만 남는다. assistant 답변은 안 들어있다** |
| `subscription chatEvent` | ✅ **유일하게 답변이 나오는 경로** |

→ 그래서 `js/agent.js`는 **WebSocket 구독 + HTTP send 조합**을 쓴다.

### 4-2. 이벤트 시퀀스

```
user_message → iteration → thinking → delta* → thinking_done
```

- 답변 본문은 **`state:'delta'`의 `text` 조각**으로만 온다.
- 완료 신호가 상태마다 달라서(`thinking_done`/`done`/없음), 클라이언트는
  **2.5초 무음 시 완료**로 판정한다 (`QUIET_MS`).

### 4-3. WebSocket 경로

- ❌ `/ws/chat` — 별개 프로토콜, subscription 불가
- ✅ **`/graphql` 에 graphql-transport-ws 서브프로토콜로 업그레이드**

### 4-4. CORS

moltis는 same-origin만 허용한다. 프록시 없이 다른 오리진에서 호출하면 차단된다.
로컬 개발에서도 `http://127.0.0.1:8794/agent` 같은 **같은 오리진 프록시**가 필요하다.

### 4-5. 부팅이 멈추는 문제

기본 설정으로 `moltis gateway`를 띄우면 **Docker 이미지 빌드(sandbox)와 Chrome pull**
에서 멈춘다. dev에는 아래처럼 끄고 띄운다:

```bash
MOLTIS_SANDBOX__ENABLED=false MOLTIS_BROWSER__ENABLED=false moltis gateway --no-open-browser
```

포트는 `~/.config/moltis/moltis.toml`의 `[server] port` (기본 `52745`).

---

## 5. 배포 절차

### 5-1. nginx

```bash
sudo cp deploy/nginx-agent.conf /etc/nginx/conf.d/agent.conf
sudo nginx -t && sudo systemctl reload nginx
```

핵심 두 블록:
- `/agent/graphql` — HTTP POST (응답이 길 수 있어 `read_timeout 180s`)
- `/agent/graphql-ws` — **WebSocket 업그레이드** (이게 없으면 답변이 화면에 안 나옴)

### 5-2. 프론트

`js/api.js`의 `config.agentBase` 기본값을 배포 환경에 맞춘다.

```js
// 운영
agentBase: localStorage.getItem('agentBase') || '/agent',
```

현재 코드는 localhost에서만 `http://127.0.0.1:52745`, 그 외는 `''`(에이전트 비활성).
운영 배포 시 `'/agent'`로 바꿔야 대화 탭이 에이전트로 간다.

### 5-3. 프로세스

| 서비스 | 포트 |
|---|---|
| 채팅 API (`chat_server:app`) | 8000 |
| 토큰 서버 (`token_server:app`) | 8001 |
| LiveKit 에이전트 (`agent.py dev`) | — |
| moltis gateway | 52745 |

CORS: 배포 도메인을 `CHAT_CORS_ORIGINS`에 넣어야 토큰 요청이 통과한다.

---

## 6. 설치 현황

| 항목 | 맥북 | 110 서버 (185.55.240.110) |
|---|---|---|
| moltis | `20261023.01` (`~/.local/bin`) | `20261023.01` (`/usr/bin`, .deb) |
| getpatter | `0.7.0` (`~/.venvs/patter`, py3.13) | `0.7.0` (`~/.venvs/patter`, py3.12) |

110 서버 주의:
- 기본 `python3`가 **3.10**이라 Patter(3.11+) 불가 → `python3.12` 사용
- 디스크가 **86%**였음. `docker builder prune`으로 정리함. 계속 감시할 것

### Patter에 대해

Patter는 **전화(PSTN) 통화용 SDK**다. 서버에 상주하는 프로그램이 아니라
프로젝트 코드에서 호출하는 라이브러리다. **실제 전화를 걸려면 Patter 계정과
전화번호 구매가 필요**하다. 지금은 임포트만 되는 상태.

```python
from getpatter import Patter   # OK
Patter(api_key=...)            # ← 여기서부터 계정 필요
```

---

## 7. 알려진 함정 / 주의사항

1. **`.env`는 절대 커밋하지 말 것.** `.gitignore`에 있고, 원격에 키가 없음을 확인했다.
2. **`.venv`(601MB) 포함 금지.** 저장소는 1.1MB / 107파일로 유지 중.
3. **주문 상태를 `filled` 외 전부 "거절"로 처리하면 안 된다.** 부분체결을 거절로
   표시하는 금융 사고가 된다. `ORDER_STATUS` 맵을 쓸 것.
4. **채팅 재렌더 시 입력값 보존 로직**을 건드리면 이중 전송이 생길 수 있다.
   `state.chatDirty` 플래그 참고.
5. moltis의 GraphQL은 **인증 없이 열려 있다**(온보딩 전). 공인 IP에 직접 노출하지 말 것.
   반드시 리버스 프록시 + 접근 제한을 둘 것.

---

## 8. 다음 작업 후보

| 우선순위 | 작업 | 비고 |
|---|---|---|
| 높음 | LiveKit Cloud URL 확정 | 받은 키로 실제 연결 검증 |
| 높음 | Deepgram/Cartesia 키 추가 | 음성 완성 |
| 중간 | `agentBase` 운영 기본값 `'/agent'` | 현재 localhost만 활성 |
| 중간 | Patter 전화 연동 | 계정/번호 필요 |
| 낮음 | 110 서버 disk 정리 | 86% |
| 낮음 | moltis sandbox 켜기 | Docker 빌드 필요 |

---

## 9. 커밋

```
9c386f0 feat(voice): make voice conversation work end to end
5ffd758 feat(llm): support OpenRouter / OpenAI-compatible endpoints
95932f8 feat: AI Trading Agent V1.2 dashboard + backend
```

에이전트 연동(`js/agent.js`, `deploy/nginx-agent.conf`)은 이 문서와 함께 커밋된다.
