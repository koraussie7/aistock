# PHASE 4 — Paper Trading 모의매매

**문서 버전**: V1.2 / PHASE 4
**작성일**: 2026-12-03
**상태**: 완료 — 실제 QuantDinger에서 모의 주문 체결·포지션 갱신·실거래 차단까지 검증

---

## 1. 목표 (명세 §6 PHASE 4)

> - `voice-paper` Token 사용
> - **모의매매와 실거래 상태를 명확히 구분 표시**

---

## 2. 핵심 발견 — 서버가 막지 않는 것을 우리가 막아야 한다

PHASE 4에서 실제 paper 주문을 넣어보며 **서버의 안전 공백 2건**을 발견했다.
이것이 V1.2가 독립 Risk Engine을 "필수"로 규정한 이유를 실증한다.

### 2.1 초과 매도(oversell)가 통과된다 ❌

```
보유: 1주 (직전 매수 체결분)
요청: TSLA 5주 매도
결과: status=filled   ← 서버가 허용함
```

Gateway의 quick-trade 경로에는 **포지션 검증이 없다**.
보유하지 않은 수량을 팔아도 체결로 기록된다.

### 2.2 주문 금액 상한이 paper 경로에 적용되지 않는다 ❌

`max_order_notional=5000` 토큰으로 **$42,459** 주문이 그대로 `filled` 되었다.

원인을 코드에서 확인:

```python
# /app/app/routes/agent_v1/quick_trade.py
def _reserve_live_notional(...):   # ← 이름 그대로 LIVE 전용
    ...  # max_order_notional / max_daily_notional 검사
```

paper 경로는 이 함수를 **호출하지 않는다**. 상한은 운영자 설정이지만
paper 에서는 사실상 장식이다.

### 2.3 잘 작동하는 것 ✅

| 기능 | 결과 |
|---|---|
| `Idempotency-Key` 헤더 | ✅ 같은 키 재전송 시 **새 주문 없이 같은 order_uid 반환** |
| 잘못된 심볼 | ✅ `status=rejected`, `note` 에 사유 기록 |
| paper 강제 | ✅ 클라이언트가 `paper:false` 를 보내도 서버는 `paper:true` 로 기록 |
| 시세 기반 가상 체결 | ✅ 최신 시세로 즉시 체결, `fill_price` 응답 |

---

## 3. 실거래 차단 4중 게이트 (모두 서버 강제, 실측 확인)

```
1. token.scopes 에 T 포함
2. token.paper_only == false          (운영자가 명시적으로 해제)
3. LIVE_TRADING_ENABLED == true
4. AGENT_LIVE_TRADING_ENABLED == true
```

`paper_only=false` 토큰으로 주문을 시도한 실제 결과:

```
HTTP 501
{"error":"Live agent trading requires LIVE_TRADING_ENABLED and AGENT_LIVE_TRADING_ENABLED"}
```

환경 플래그가 없으면 **live-capable 토큰조차 실행할 수 없다**.

추가로 MCP 계층에서는:
- `confirm_order=true` 필수
- live-capable 토큰이면 `confirm_live_trading=true` **추가** 요구
  (이는 클라이언트 주장이 아니라 **서버 whoami 결과**로 판정)

### 우리 클라이언트의 3번째 방어

`PaperGateway.verify_paper_only()` 가 `whoami` 로 `paper_only` 를 확인하고,
`false` 면 **주문 함수에서 `PermissionError`** 를 던진다.

```
verify_paper_only: False
BLOCKED (client-side): paper_only 토큰이 아닙니다.
```

---

## 4. 안전 검사 구현 (`paper_trading/guards.py`)

서버 공백을 보완하는 10개 검사. PHASE 5 Risk Engine의 선행 구현이다.

| # | 검사 | 서버 | 우리 |
|---|---|---|---|
| 1 | paper_only 토큰 | 부분 | ✅ whoami 검증 |
| 2 | 긴급 정지 | ✗ | ✅ |
| 3 | 중복 request_id | ✅ | ✅ 이중 |
| 4 | 종목 허용 목록 | ✗ | ✅ TSLA/NVDA/AAPL |
| 5 | 수량 > 0 | ✅ | ✅ |
| 6 | 시세 확보 | — | ✅ 실패 시 차단 |
| 7 | **1회 주문 금액 상한** | ✗ (live 전용) | ✅ |
| 8 | **일일 누적 상한** | ✗ (live 전용) | ✅ |
| 9 | **초과 매도 금지** | ✗ | ✅ |
| 10 | 종목당 최대 보유 | ✗ | ✅ |

---

## 5. 장부 계산 (`paper_trading/ledger.py`)

**중요한 구조적 사실**: QuantDinger의 paper 주문(`qd_agent_paper_orders`)과
포지션(`qd_user_positions`)은 **서로 분리된 저장소**다. paper 주문을 넣어도
포지션 테이블은 갱신되지 않는다.

따라서 우리가 주문 이력에서 포지션·평균단가·실현손익을 파생 계산한다.
이 계산이 초과 매도 검사의 근거가 된다.

```
buy : qty 누적, 평균단가 갱신, 수수료 집계
sell: 실현손익 = (체결가 - 평균단가) × qty - 수수료
```

---

## 6. 모의/실거래 명확 구분 (명세 요구)

모든 응답에 `[모의매매]` 태그를 붙이고, 첫 문장에서 실거래가 아님을 밝힌다.

실제 출력:

> **[모의매매]** NVDA 2주 매수를 제안합니다. 현재가 151.72달러 기준 약 303달러 규모입니다.
> 이것은 모의매매이며 실제 주문이 아닙니다. 승인하시겠습니까?

> **[모의매매]** NVDA 2주 매수가 151.72달러에 체결되었습니다. 수수료는 0.00달러입니다.
> 이제 NVDA 2주를 보유합니다. 모의매매는 실제 돈이 오가지 않지만, 투자 판단의 근거가 되지 않습니다.

---

## 7. 실제 실행 결과

### 7.1 paper 주문 체결

| 시도 | 결과 |
|---|---|
| TSLA 1주 매수 | ✅ `filled` @ $424.59 |
| NVDA 2주 매수 | ✅ `filled` @ $151.72 |
| AAPL 1주 매수 (통합 테스트) | ✅ `filled` |
| ZZZZZ 1주 매수 | ❌ `rejected` (심볼 오류) |
| TSLA 5주 매도 (보유 1주) | 🛑 **우리 가드가 차단** |
| TSLA 100주 매수 ($42k) | 🛑 **우리 가드가 차단** |

### 7.2 실거래 차단

| 시도 | 결과 |
|---|---|
| paper 토큰으로 live 우회 (`paper:false`) | 서버가 무시, `paper:true` 로 기록 |
| live-capable 토큰 주문 | `HTTP 501` — 환경 플래그 없음 |
| 우리 클라이언트로 live-capable 토큰 paper 주문 | `PermissionError` |

---

## 8. 파일 구성

| 파일 | 역할 |
|---|---|
| `paper_trading/paper_client.py` | quick-trade REST 클라이언트, paper_only 강제, 필드 매핑 |
| `paper_trading/guards.py` | 10개 안전 검사 |
| `paper_trading/ledger.py` | 주문 이력 → 포지션/손익 |
| `paper_trading/flow.py` | 음성 흐름 + `[모의매매]` 표시 |
| `paper_trading/factory.py` | 설정 → PaperFlow (기동 시 paper_only 검증) |
| `voice-agent/agent.py` | `propose_paper_order`, `respond_paper_order`, `paper_positions` |
| `tests/paper/test_phase4.py` | 44개 테스트 |

### 실제 응답 필드명 (PHASE 4 실측 교정)

첫 구현에서 `filled_price`/`reason` 을 읽었으나 실제 응답은 달랐다:

| 내 기대 | 실제 필드 |
|---|---|
| `filled_price` | **`fill_price`** |
| `price` | **`limit_price`** |
| `reason` | **`note`** |

시세 경로도 `/market/price` 가 아니라 **`/price`** 였다.

---

## 9. 실행 방법

```bash
# 1) QuantDinger
cd ~/quantdinger && docker compose up -d backend

# 2) .env
PAPER_ENABLED=true
QUANTDINGER_PAPER_TOKEN=qd_agent_...   # paper_only=true, scopes 에 T
PAPER_MAX_ORDER_NOTIONAL=5000
PAPER_MAX_DAILY_NOTIONAL=20000

# 3) 테스트
cd voice-agent
.venv/bin/python -m pytest ../tests -v
QD_TEST_PAPER_TOKEN=<paper 토큰> .venv/bin/python -m pytest ../tests/paper -v

# 4) 대화로 실행
.venv/bin/python agent.py console
# "테슬라 1주 사볼래"
```

---

## 10. PHASE 4 완료 조건 대조

| 명세 완료 조건 | 상태 |
|---|---|
| `voice-paper` Token 사용 | ✅ paper_only 토큰만 허용, 기동 시 검증 |
| 음성으로 모의 주문 | ✅ 제안 → 검증 → 승인 → 체결 |
| 가상 체결 → 포지션/잔고 갱신 | ✅ 실제 체결 + 장부 파생 계산 |
| **모의매매와 실거래 상태 명확 구분** | ✅ `[모의매매]` 태그, 전 응답 고지 |

---

## 11. 남은 제약 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| 실시간 현재가 기반 잔고 평가 | ⚠️ 부분 | 포지션 평가액은 시세 조회 시점에만 계산 |
| 일일 손실 집계 | ⚠️ 미구현 | PHASE 5 Risk Engine으로 이전 예정 |
| 지정가/손절 주문 음성 지원 | ⚠️ API는 준비, 대화는 시장가만 | `tp_price`/`sl_price` 필드는 구현됨 |
| TTS 음성 출력 | ⚠️ 문장 생성까지만 | 음성 API 키 필요 |
| `cancel_open_paper_orders` | ⚠️ 구현했으나 미연결 | **테넌트 전체 주문을 취소**하므로 신중한 승인 흐름 필요 |

> `cancel_open_paper_orders` 는 실측 결과 **모든 미체결 주문**을 취소한다.
> 사용자 확인 없이 호출하지 않도록 의도적으로 대화 흐름에서 제외했다.

---

## 12. PHASE 5 로 이어지는 것

PHASE 4의 `guards.py` 가 **독립 Risk Engine의 초안**이다.

- 10개 검사 → PHASE 5의 12개 항목으로 확장
- 메모리 상태 → PostgreSQL 기반 감사 로그
- 단일 프로세스 → 독립 HTTP 서비스 (`POST /evaluate`)
- paper 경로 → paper + live 공통 경로

PHASE 4에서 발견한 "서버 공백"은 PHASE 5 설계의 직접적 근거가 된다.

---

**문서 종료 / PHASE 4 / docs/phase-4-paper.md**
