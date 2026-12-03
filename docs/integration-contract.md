# 통합 인터페이스 계약 — integration-contract

**문서 버전**: V1.2 / PHASE 0
**작성일**: 2026-12-03
**목적**: V1.2 아키텍처의 컴포넌트 간 인터페이스(API, Token, 데이터 포맷)를 명확히 정의한다.

---

## 1. 전체 데이터 흐름 (V1.2)

```
[스마트폰 앱 / H5 / 텍스트 폴백]
        │ (LiveKit WebRTC, JWT)
        ▼
[LiveKit Server]  ◄── self-host or LiveKit Cloud
        │
        ▼
[LiveKit Agents 프로세스 — voice-agent/]
   ├── STT (Deepgram/OpenAI) → 한국어 텍스트
   ├── LLM (OpenAI GPT) → 한국어 응답 + 도구 호출
   ├── TTS (Cartesia/OpenAI) → 한국어 음성
   ├── Kill Switch 분기 (한국어 명령 감지 시 최우선)
   └── MCP 클라이언트 (stdio 또는 streamable-http)
        │
        ▼
[quantdinger-mcp 프로세스]   ← QUANTDINGER_BASE_URL, QUANTDINGER_AGENT_TOKEN
        │ (HTTP, Agent Gateway /api/agent/v1)
        ▼
[QuantDinger Backend]
        │
        ▼
[Trusted Worker] → [PostgreSQL / 브로커 어댑터]

        ▲
        │ (주문성 요청은 다음을 반드시 거침)
        │
[독립 Risk Engine — risk-engine/]
   • 12개 검사 항목을 모두 통과해야만 Execution Engine 호출 허용
        │
        ▼
[Execution Engine — execution/]
        │
        ▼
[브로커 어댑터 — integrations/brokers/]
```

핵심 불변식(invariant):

> **음성 에이전트는 절대 직접 주문을 실행하지 않는다. 주문성 모든 요청은 Risk Engine을 반드시 통과한다.**

---

## 2. Token 정책 (V1.2 §5 반영)

### 2.1 4종 Agent Token

| Token | Scope | 발급 시점 | 사용처 | 보관 위치 |
|---|---|---|---|---|
| `voice-readonly` | R | 사용자 가입 즉시 (기본) | 시장 조회, 계좌 조회, 뉴스 요약, 포지션 조회 | 사용자 디바이스 + 서버 vault |
| `voice-strategy` | R + W + B | 사용자 승인 후 (PHASE 3) | 전략 생성/수정, 백테스트, smoke test | 서버 vault |
| `voice-paper` | R + W + B + 제한 T | 사용자 승인 후 (PHASE 4) | 모의매매, virtual accounts (paper_only 강제) | 서버 vault |
| `voice-live` | 매우 제한된 T | PHASE 8, 사용자 **명시적 재승인** 후에만 | 실거래 (소액 한도, 허용 종목 제한) | 서버 vault, 별도 감사 로그 |

약어:

- R: Read
- W: Write (전략, 설정)
- B: Backtest (백테스트 실행)
- T: Trade (주문성 도구 호출)

### 2.2 일상 대화 기본 토큰

- 모든 세션은 **`voice-readonly`** 로 시작한다.
- 필요 시 토큰을 escalator 프롬프트(사용자 명시 승인)를 통해 상위 토큰으로 일시 승격한다.
- 승격은 **세션 단위 + 작업 단위 + 시간 제한** 으로만 허용한다.

### 2.3 Token 발급/회수 흐름

1. 어드민 UI에서 토큰 발급 요청
2. 본인이 본인 확인 (음성 인증 또는 디바이스 생체)
3. 사용자 명시 승인 (예: "voice-paper 토큰을 발급한다" 음성 명령 + 화면 확인)
4. 서버 vault에 저장, 감사 로그 기록
5. 회수: 사용자 음성 명령 "토큰 회수" 또는 어드민 UI

---

## 3. LiveKit Agents ↔ QuantDinger MCP 인터페이스

### 3.1 환경변수 (서버 측)

```bash
# LiveKit
LIVEKIT_URL=...
LIVEKIT_API_KEY=...
LIVEKIT_API_SECRET=...

# OpenAI / 호환 LLM
OPENAI_API_KEY=...

# 한국어 STT/TTS
DEEPGRAM_API_KEY=...
CARTESIA_API_KEY=...
CARTESIA_VOICE_KO=...   # PHASE 1에서 실측 후 확정

# QuantDinger MCP
QUANTDINGER_BASE_URL=http://localhost:8888
QUANTDINGER_AGENT_TOKEN=${TOKEN_VOICE_READONLY_OR_HIGHER}
QUANTDINGER_MCP_TRANSPORT=streamable-http
QUANTDINGER_MCP_PORT=7800
```

### 3.2 MCP 클라이언트 초기화 (LiveKit Agents)

LiveKit 공식 MCP 예제 패턴을 따른다:

```python
# 출처: https://github.com/livekit/agents/blob/main/examples/voice_agents/mcp/
# 본 프로젝트에선 quantdinger-mcp를 stdio로 띄우거나, 별도 프로세스로 streamable-http로 띄운다.

from livekit.agents import AgentServer, AgentSession, JobContext, cli
from livekit.agents.voice import RunContext
from livekit.plugins import mcp  # (혹은 LiveKit MCP 통합)

# 방식 1: stdio
qd_mcp = mcp.MCPServerStdio(
    command="quantdinger-mcp",
    env={
        "QUANTDINGER_BASE_URL": "http://localhost:8888",
        "QUANTDINGER_AGENT_TOKEN": "${TOKEN_VOICE_READONLY}",
    },
)

# 방식 2: streamable-http (별도 컨테이너)
qd_mcp = mcp.MCPServerStreamableHttp(url="http://quantdinger-mcp:7800/")
```

본 프로젝트 초기 권장: **streamable-http** (독립 컨테이너로 띄워 LiveKit Agents 프로세스와 격리).

### 3.3 호출 가능한 도구 범위 (Token Scope에 따라 자동 제한)

`quantdinger-mcp`가 노출하는 도구는 다음 카테고리로 그룹핑된다. QuantDinger Agent Gateway가 Scope별로 allowlist를 적용한다.

| 카테고리 | 예시 도구 | 필요 Scope |
|---|---|---|
| 시장 조회 | `get_quote`, `list_symbols`, `market_summary` | R |
| 계좌/포지션 조회 | `get_account`, `get_positions`, `list_orders` | R |
| 전략 조회 | `list_strategies`, `get_strategy` | R |
| 전략 작성 | `create_strategy`, `update_strategy`, `compile_strategy_code` | R+W (+B for smoke) |
| 백테스트 | `run_backtest`, `get_backtest_result` | R+W+B |
| 팩터 디스커버리 | `submit_ai_optimize` (`confirm_llm_usage=true` 필요) | R+W+B |
| 모의매매 | `paper_place_order`, `paper_cancel_order` | R+W+B+제한 T (paper_only 강제) |
| **실거래** | **MCP로 노출되지 않음** → REST + `voice-live` 토큰 | T (별도 채널) |

### 3.4 실거래 호출 채널 (MCP 외)

LiveKit Agents의 `function_tool` 안에서 `httpx`/`requests`로 QuantDinger Agent Gateway의 live 전용 엔드포인트를 직접 호출한다. **이 경로는 Risk Engine을 반드시 거친 후에만 활성화된다.**

```python
@function_tool
async def place_live_order(
    context: RunContext,
    symbol: str,
    side: str,
    qty: int,
    order_type: str,
    limit_price: float | None = None,
    request_id: str | None = None,   # 클라이언트가 생성, 멱등 키
):
    """Used to submit a live order after user approval and Risk Engine pass."""
    # 1) request_id 보장
    if not request_id:
        raise ValueError("request_id is required for live orders")
    # 2) Risk Engine 호출
    decision = await risk_engine.evaluate({
        "request_id": request_id,
        "channel": "voice-live",
        "symbol": symbol, "side": side, "qty": qty,
        "order_type": order_type, "limit_price": limit_price,
    })
    if not decision.approved:
        return {"approved": False, "reasons": decision.reasons}
    # 3) QuantDinger Agent Gateway에 실거래 호출
    resp = await qd_gateway.post(
        f"{QUANTDINGER_BASE_URL}/api/agent/v1/quick-trade/orders",
        headers={"Authorization": f"Bearer ${TOKEN_VOICE_LIVE}"},
        json={...}
    )
    return {"approved": True, "order": resp.json()}
```

→ 본 함수는 **PHASE 8에서만** 활성화된다. 그 전까지는 등록되지 않는다.

---

## 4. Risk Engine ↔ Execution Engine 인터페이스

### 4.1 평가 요청

```json
{
  "request_id": "uuid-v4 (clamped by server)",
  "channel": "voice-live | voice-paper",
  "user_id": "...",
  "symbol": "TSLA",
  "side": "buy | sell",
  "qty": 10,
  "order_type": "market | limit",
  "limit_price": 250.00,
  "ts": "ISO8601",
  "market_data_age_ms": 1200,
  "broker_status": "ok | degraded | down",
  "kill_switch_state": "off | on"
}
```

### 4.2 평가 응답

```json
{
  "approved": true | false,
  "reasons": ["string", ...],
  "checks": {
    "balance": {"ok": true, "value": ...},
    "position_limit": {"ok": true, "value": ...},
    "symbol_allowlist": {"ok": true, "value": ...},
    "order_amount_cap": {"ok": true, "value": ...},
    "daily_loss_limit": {"ok": true, "value": ...},
    "duplicate_order": {"ok": true, "value": ...},
    "market_data_freshness": {"ok": true, "value": ...},
    "broker_connectivity": {"ok": true, "value": ...},
    "user_approval": {"ok": true, "value": ...},
    "token_scope_fit": {"ok": true, "value": ...},
    "leverage": {"ok": true, "value": ...},
    "stop_take_profit": {"ok": true, "value": ...}
  },
  "decision_ts": "ISO8601",
  "audit_id": "uuid-v4"
}
```

### 4.3 호출 규약

- 모든 평가는 동기 + idempotent.
- `request_id` 중복 시 즉시 거부 (중복 주문 방지).
- Risk Engine은 **DB에 감사 로그를 먼저 쓰고** 그 결과를 반환한다.
- Execution Engine은 `approved=true`인 경우에만 QuantDinger/Broker에 실제 호출한다.

### 4.4 12개 검사 항목 (V1.2 §5 + §5 §5)

| # | 검사 | 데이터 소스 |
|---|---|---|
| 1 | 계좌 잔고 | QuantDinger `get_account` |
| 2 | 보유 포지션 | QuantDinger `get_positions` |
| 3 | 종목별 투자 한도 | Risk Engine DB (사전 정의 allowlist/cap) |
| 4 | 주문 금액 | 계산 (qty × price) |
| 5 | 손절/익절 조건 | 전략 메타데이터 |
| 6 | 레버리지 제한 | 브로커 어댑터 + Risk Engine 설정 |
| 7 | 일일 최대 손실 | Risk Engine 일일 집계 DB |
| 8 | 중복 주문 | request_id 인덱스 |
| 9 | 시장 데이터 신선도 | 시세 age 헤더 |
| 10 | 사용자 승인 | 음성/Dashboard 승인 이벤트 |
| 11 | 브로커/서버 연결 | health endpoint + ping |
| 12 | Token Scope 적합성 | 현재 세션 Token 메타 |

---

## 5. Kill Switch 인터페이스

### 5.1 트리거

- 한국어 발화: "긴급 정지", "모든 거래 멈춰", "Kill Switch", "정지", "전부 중지" 등 (정확한 표현 목록은 PHASE 1에서 검증)
- Dashboard의 Emergency Stop 버튼
- 자동 트리거 (예: 일일 손실 한도 초과)

### 5.2 동작

```
1. 세션 컨텍스트에 kill_switch_state = "on" 즉시 마킹 (in-memory flag + DB)
2. Risk Engine의 모든 신규 평가는 즉시 거부
3. 진행 중 모의매매 전략에 stop 신호 전송
4. QuantDinger Agent Gateway의 emergency_stop 호출 (REST)
5. 사용자에게 음성으로 "긴급 정지가 활성화되었습니다" 안내
6. 감사 로그 기록 (사용자, 시각, 트리거 종류)
```

### 5.3 해제

- 사용자 명시 음성 명령 "긴급 정지 해제" 또는 Dashboard 버튼
- 해제 전까지 모든 주문성 작업 거부
- 해제 시점도 감사 로그 기록

---

## 6. 텍스트 채팅 폴백 (V1.2 신규)

### 6.1 용도

LiveKit 세션이 불안정하거나 사용자가 텍스트를 선호할 때 동일 에이전트와 텍스트로 대화.

### 6.2 인터페이스

- WebSocket 또는 HTTP POST endpoint: `wss://.../chat`
- 요청: `{ "session_id": "...", "text": "...", "ts": "..." }`
- 응답: `{ "reply_text": "...", "tool_calls": [...], "ts": "..." }`
- 동일 세션은 동일 Token Scope를 사용한다.

### 6.3 음성/텍스트 동기화

- 세션 단위로 대화 이력(`chat_ctx`)을 공유한다.
- 텍스트 폴백에서 들어온 메시지도 동일 LLM 컨텍스트에 합류한다.
- 음성 알림(세션 안 TTS)과 텍스트 폴백 알림은 모두 동일 Notification 어댑터 경유.

---

## 7. Personal Memory 스키마 (요약)

PostgreSQL 테이블:

```sql
users
  id, created_at, display_name, risk_profile

watchlist
  user_id, symbol, reason, added_at, active

strategies_user
  id, user_id, source, language, code_ref, created_at, approved_at, retired_at

strategy_performance
  strategy_id, period_start, period_end, return_pct, mdd_pct, win_rate, ...

preferences
  user_id, key, value_json   -- 예: 이동평균 기간, 손절 비율, 보고 형식

feedback_blacklist
  user_id, pattern, reason   -- "이 전략은 다시 제안하지 마" 류

audit_log
  id, ts, user_id, action, payload_json
```

→ 상세 DDL은 PHASE 1 시작 시 결정.

---

## 8. 디렉터리 ↔ 인터페이스 매핑

| 컴포넌트 | 디렉터리 | 노출 인터페이스 |
|---|---|---|
| LiveKit 음성 에이전트 | `voice-agent/` | LiveKit RTC, MCP client, REST chat (텍스트 폴백) |
| MCP 어댑터 (외부 프로세스) | (QuantDinger 제공) `quantdinger-mcp` | MCP over HTTP / stdio |
| Risk Engine | `risk-engine/` | HTTP `POST /evaluate`, 내부적으로 DB |
| Execution Engine | `execution/` | HTTP, QuantDinger REST 호출 |
| 브로커 어댑터 | `integrations/brokers/` | 내부 인터페이스 (Risk Engine과 Execution 사이) |
| Personal Memory | `personal-memory/` | HTTP, PostgreSQL |
| Notification | `notifications/` | Push, Webhook, LiveKit `session.say()` |
| Dashboard | `dashboard/` | H5 웹앱, 어드민 기능 |

---

**문서 종료 / PHASE 0 / docs/integration-contract.md**
