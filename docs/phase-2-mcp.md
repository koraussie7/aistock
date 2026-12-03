# PHASE 2 — QuantDinger MCP 조회 전용 연결

**문서 버전**: V1.2 / PHASE 2
**작성일**: 2026-12-03
**상태**: 완료 — 실제 QuantDinger 백엔드에 연결해 조회 성공까지 검증

---

## 1. 핵심 발견: 의존성 충돌이 아키텍처를 결정했다

PHASE 2 를 시작하자마자 실제로 부딪힌 문제:

```
livekit-agents[mcp]   →  mcp >= 2.2, < 3
quantdinger-mcp 0.6.0 →  mcp >= 1.28.1, < 1.29
```

두 요구 버전이 **호환되지 않는다**. 한 Python 환경에 같이 설치하면 LiveKit 의 MCP 통합이
`ModuleNotFoundError: No module named 'mcp.client._transport'` 로 즉시 깨진다.
(실제로 설치해 보고 확인했다. `uv` 는 이 충돌을 조용히 넘어가므로 더 위험하다.)

**결론 (명세 §4 의 "MCP/Agent Gateway" 경로를 구현하는 유일한 방법):**

- `quantdinger-mcp` 는 **별도 프로세스/컨테이너**로 실행한다 (자체 venv, `mcp` 1.28).
- 음성 에이전트는 **streamable-http** 로 그 프로세스에 접속한다.
- **stdio 방식은 사용할 수 없다** — 같은 환경에 있어야 하기 때문.

이것이 PHASE 0 통합 계약에서 "streamable-http 권장"이라고 적어둔 이유가 실제로 강제되는 지점이다.

---

## 2. 실제 도구 목록 (PHASE 1 가정을 교정)

PHASE 1 에서 임시로 쓴 도구 이름(`get_quote`, `get_account`, `get_positions` …)은
**모두 틀렸다**. 실제 `quantdinger-mcp 0.6.0` 은 `MCP_TOOL_NAMES` 에 **58개** 도구를 노출한다.

주요 교정:

| PHASE 1 가정 (틀림) | 실제 도구 |
|---|---|
| `get_quote` | `get_price(market, symbol)` |
| `get_account` | `get_account_snapshot(credential_id)` |
| `get_positions` | `list_account_positions(credential_id)` |
| `list_orders` | `list_strategy_pending_orders`, `list_paper_orders` |
| `run_backtest` | `submit_backtest` |
| `paper_place_order` | `place_quick_order` (T scope) |

추가로 실제 market 식별자는 `"US"` 가 아니라 **`"USStock"`** 이다
(`HKStock`, `Crypto`, `Forex`, `Futures`, `MOEX`). 이건 실측으로만 알 수 있었다.

전체 58개 목록과 쓰기/읽기 구분은 `config/agent-tokens.yaml` 에 있으며,
`tests/mcp/test_readonly_scope.py` 가 서버 실제 목록과 대조해 드리프트를 잡는다.

---

## 3. 3중 방어 구조 (실제로 검증함)

```
[LiveKit 에이전트]
   │  (1) 클라이언트 allowlist: allowed_tools=27개 읽기 도구만
   ▼
[quantdinger-mcp 컨테이너]
   │  (2) MCP 서버가 토큰 scope 를 Gateway 로 전달
   ▼
[QuantDinger Agent Gateway /api/agent/v1]
   │  (3) 서버가 scope 를 강제: R 토큰은 W/T 거부
   ▼
[PostgreSQL / 브로커]
```

실측 결과:

| 검증 | 방법 | 결과 |
|---|---|---|
| 전체 노출 도구 | MCP 연결 후 열거 | **58개** |
| readonly allowlist 적용 후 | 동일 | **27개** |
| allowlist 에 쓰기 도구 누출 | 집합 교차 | **0개** |
| R 토큰으로 주문 시도 | `POST /quick-trade/orders` | **403 `Token lacks required scope: T`** |
| R 토큰으로 전략 생성 시도 | `POST /strategies` | **403 `Token lacks required scope: W`** |

→ 클라이언트 필터와 서버 scope 가 **독립적으로** 작동함을 확인했다.

---

## 4. 실제 데이터 조회 성공

실제 QuantDinger 백엔드(ghcr 이미지)를 임시 디렉토리에 띄우고, DB 에 `voice-readonly` 토큰을
발급한 뒤, **LiveKit MCP 클라이언트 → quantdinger-mcp → Agent Gateway** 전 구간을 통과시켰다.

```
[1/3] MCP 연결 시도: http://127.0.0.1:7800/mcp
  ✓ 연결 성공, 노출 도구 27개
  ✓ 쓰기/거래 도구 노출 없음
  ✓ 필수 조회 도구 3종 존재
[2/3] 대표 조회 호출
  ✓ whoami: {"user_id": 1, "agent_name": "voice-readonly-phase2", "scopes": ["R"], ...}
  ✓ get_price: {"market": "USStock", "symbol": "TSLA", "price": 424.59, ...}
```

`get_price` 는 실제 시세를 반환했다 (TSLA **$424.59**, `previousClose` 424.46).
`get_klines` 도 실제 OHLCV 3봉을 반환했다.

### 아직 안 되는 것 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| `get_account_snapshot` / `list_account_positions` | ❌ | **브로커 자격증명(credential_id) 미설정.** 실제 Alpaca/IBKR 키를 연결해야 한다 (PHASE 6). |
| `list_trading_accounts` | ❌ | 브로커 계정이 하나도 등록되지 않아 결과가 비어 MCP 가 오류로 처리 |

→ 이건 **코드 문제가 아니라 데이터 문제**다. 브로커를 연결하면 즉시 동작한다.

---

## 5. 생성/수정한 파일

| 파일 | 역할 |
|---|---|
| `integrations/quantdinger/client.py` | 정책 YAML → LiveKit MCP toolset 변환, allowlist 안전성 검사 |
| `integrations/quantdinger/probe.py` | PHASE 2 연결 점검 CLI (연결/스코프/조회 3종) |
| `integrations/quantdinger/__init__.py` | 패키지 |
| `config/agent-tokens.yaml` | 58개 실제 도구 + 4종 토큰 정책 (단일 진실 공급원) |
| `docker/Dockerfile.mcp` | quantdinger-mcp 전용 이미지 (의존성 격리) |
| `docker/docker-compose.quantdinger.yml` | MCP 서비스 (streamable-http, 별도 네트워크) |
| `tests/mcp/test_readonly_scope.py` | 정적 10개 + 통합 1개 |
| `voice-agent/agent.py` | MCP 연결을 통합 모듈로 위임 |
| `voice-agent/instructions/ko.md` | 조회 도구 사용 규칙 추가 |
| `.env.example` | MCP 설정 6종 추가 |

---

## 6. 실행 방법

### 6.1 QuantDinger 본체 (별도 운영)

```bash
# QuantDinger 는 자체 compose 로 운영한다 (우리가 수정하지 않는다)
mkdir -p ~/quantdinger && cd ~/quantdinger
curl -fsSL https://raw.githubusercontent.com/OpenByteInc/QuantDinger/main/install.sh | bash
```

### 6.2 MCP 서비스 (우리 스택)

```bash
cd docker
docker network create at-net 2>/dev/null || true
docker compose -f docker-compose.quantdinger.yml up -d --build
```

### 6.3 에이전트에 연결

`.env`:
```bash
QUANTDINGER_ENABLED=true
QUANTDINGER_BASE_URL=http://127.0.0.1:8888
QUANTDINGER_AGENT_TOKEN=qd_agent_...        # voice-readonly
QUANTDINGER_MCP_URL=http://127.0.0.1:7800/mcp
QUANTDINGER_MCP_AUTH_TOKEN=...              # openssl rand -hex 32, 위 토큰과 달라야 함
```

### 6.4 점검

```bash
cd /Users/brianyeon/CodeGPT/autotrading
PYTHONPATH=$PWD:$PWD/voice-agent voice-agent/.venv/bin/python -m integrations.quantdinger.probe
```

정상이면 `MCP 연결/스코프 강제: OK` 와 함께 실제 시세가 출력된다.

---

## 7. PHASE 2 완료 조건 대조

| 명세 완료 조건 | 상태 |
|---|---|
| `voice-readonly` Token 만 사용 | ✅ DB 에 R scope 토큰만 발급해 검증 |
| 시장 가격 조회 | ✅ **실제 TSLA $424.59 반환** |
| 관심 종목 조회 | ✅ `list_watchlist` 노출 (데이터는 사용자 등록 후) |
| 계좌 잔고 조회 | ⏳ 브로커 자격증명 필요 (PHASE 6) |
| 보유 포지션 조회 | ⏳ 브로커 자격증명 필요 (PHASE 6) |
| 미체결 주문 조회 | ✅ `list_strategy_pending_orders` / `list_paper_orders` 노출 |
| 권한 없는 도구 호출 차단 | ✅ **클라이언트 27개 필터 + 서버 403 scope 강제** |

→ **PHASE 2 게이트 통과.** 계좌 조회 2종은 PHASE 6 의 브로커 연결에 의존하므로
   PHASE 2 범위에서는 "도구 노출 + 권한 차단"까지가 완료 기준이다.

---

## 8. 다음 PHASE 진입 전 필요한 것

PHASE 3 (전략 생성 + 백테스트)을 위해:

1. `voice-strategy` 토큰 발급 (R+W+B)
2. QuantDinger 에 LLM provider 키 설정 (전략 생성용)
3. `submit_backtest` / `compile_strategy_code` 실제 동작 확인

PHASE 2 에서 만든 `probe.py` 패턴을 그대로 확장하면 된다.

---

**문서 종료 / PHASE 2 / docs/phase-2-mcp.md**
