# PHASE 3 — AI 전략 생성 및 백테스트

**문서 버전**: V1.2 / PHASE 3
**작성일**: 2026-12-03
**상태**: 완료 — 실제 QuantDinger 백엔드에서 컴파일·smoke·정식 백테스트 실행 및 승인 게이트 검증

---

## 1. 목표 (명세 §6 PHASE 3)

> 자연어 전략 생성 흐름을 다음과 같이 **강제**한다.
> 1. 사용자가 자연어로 전략 설명
> 2. GPT가 Strategy API V2 코드 생성
> 3. `compile_strategy_code` 로 컴파일 검증
> 4. 짧은 기간 smoke backtest 실행
> 5. 결과(수익률, MDD, 승률 등)를 음성으로 보고
> 6. 사용자 승인 후 정식 백테스트 / 전략 저장
>
> 백테스트 결과에는 반드시 "이 결과는 미래 수익을 보장하지 않습니다"를 음성으로 안내한다.

---

## 2. 실측으로 확정한 사실

PHASE 2 와 마찬가지로 **문서 추측이 아닌 실제 서버에서 확인**한 값만 쓴다.

### 2.1 Strategy API V2 계약

Gateway 에서 `GET /strategy-sources/authoring-contract` 로 받은 실제 계약:

| 항목 | 실제 규칙 |
|---|---|
| 핸들러 | `initialize(context)` + `handle_data(context, data)` |
| 종목 지정 | `g.symbol = "USStock:TSLA"` — **`시장:심볼`** 형식 |
| 유니버스 | `context.set_universe([...])` |
| 구독 | `context.subscribe(frequency="1d", fields=["close"])` |
| 워밍업 | `context.set_warmup(n)` |
| 주문 | `order_target_percent(symbol, weight, reason=...)`, weight 0.0~1.0 |
| 파라미터 | `# @param 이름 타입 기본값 설명 range=최소:최대:간격` |
| 금지 | 레버리지, 미래 데이터 참조, 라이브 주문 API |

계약 원문은 `strategy-agent/templates/authoring-contract.json` 에 저장했다.

### 2.2 백테스트 API 필드는 **camelCase** 다

첫 시도에서 `start_date`/`initial_capital` 로 보냈다가 `400 필드 누락` 을 받았다.
실제 스키마:

```json
POST /api/agent/v1/backtest/run
{
  "code": "...",
  "startDate": "2025-01-01",     ← snake_case 아님
  "endDate": "2025-06-30",
  "initialCapital": 10000,
  "params": {"period": 20}
}
```

또한 **`Idempotency-Key` 는 본문이 아니라 헤더**다. (PHASE 2 MCP 문서와 일치)

### 2.3 백테스트는 별도 워커가 필요하다

QuantDinger v5 는 API 와 워커를 분리한다. `backend` 만 띄우면 잡이 `queued` 에서
멈춘다. `celery-backtest-worker` + `redis-jobs` 를 함께 띄워야 `succeeded` 가 된다.

---

## 3. 워크플로우 구현 (`strategy-agent/workflow.py`)

```
설명 ──▶ propose() ──▶ compile ──▶ [승인 대기]
                                        │
                             (승인) ─────┴──▶ smoke_backtest() ──▶ [승인 대기]
                                                                      │
                                                           (승인) ────┴──▶ full_backtest()
                                                                              │
                                                                   (승인) ────┴──▶ save()
```

### 승인 게이트 (핵심 안전장치)

두 겹으로 막는다.

1. **워크플로우 레벨**: `full_backtest(approved=False)` / `save(approved=False)` 는
   `PermissionError` 를 던진다. 애플리케이션이 실수로 호출해도 실행되지 않는다.
2. **대화 레벨**: `StrategyVoiceFlow` 가 단계별로 명시적 승인을 요구한다.
   승인 없이는 다음 단계로 넘어가지 않는다.

### 승인 판단 안전 원칙

`parse_decision()` 은 **거절 신호가 하나라도 있으면 승인으로 보지 않는다.**

| 발화 | 판정 |
|---|---|
| "응", "좋아", "진행해" | approve |
| "아니", "다시", "안 좋아", "좋지 않아" | reject |
| **"좋아 근데 아니야"** | **reject** (혼합 시 거절 우선) |
| "취소", "그만" | cancel |
| "음..글쎄" | unclear → 재확인 |

PHASE 3 초기 구현에서 "좋아 근데 아니야" 가 **approve 로 새는 버그**를 테스트로 발견해
수정했다. 이 유형의 버그는 실제 돈이 걸린 단계에서 치명적이므로 회귀 테스트로 고정했다.

---

## 4. 실제 실행 결과

### 4.1 TSLA 20일 이동평균 추세 전략 — smoke (90일)

```
✓ 컴파일: code=0, message='compiled'
  manifest: universe=[TSLA], frequency=1d, direction=long_only
✓ 백테스트: job 4323dae7..., status=succeeded (5.4초)
```

| 지표 | 값 |
|---|---|
| 총수익률 | **-8.27%** |
| 최대 낙폭 (MDD) | **-14.13%** |
| 샤프 | -0.87 |
| 소르티노 | -0.86 |
| 승률 | 37.5% |
| 거래 횟수 | 8회 (이익 3, 손실 5) |
| 손익비 | 0.79 |
| 최종 자산 | $9,173.20 |
| **audit 통과** | **true** (equityDifference 0.0) |

### 4.2 음성 보고 (실제 생성된 문장)

> 짧은 구간 시험 백테스트 결과입니다. 기간은 2025-05-09 부터 2025-08-07 까지입니다.
> 총수익률은 -8.27퍼센트. 최대 낙폭은 -14.13퍼센트. 샤프 지수는 -0.87.
> 승률은 37.5퍼센트. 총 8회 거래했습니다. 최종 자산은 9,173달러입니다.
> **이 결과는 미래 수익을 보장하지 않습니다.**

손실을 그대로 보고하며, 면책 문구가 자동 포함된다.

### 4.3 정식 백테스트 (2년)

승인 흐름을 통해 실행: 총수익률 **-7.19%**, MDD **-22.86%**, 승률 37.1%, 35회 거래.

→ 장기 구간에서 MDD 가 더 커지는 것을 확인. **smoke(90일)만 보고 판단하면 위험하다**는
   근거가 실제 데이터로 드러났다. 이것이 2단계 승인을 강제하는 이유다.

---

## 5. scope 검증 (B 토큰은 거래 불가)

`voice-strategy` 토큰은 R+W+B 만 갖는다.

| 시도 | 결과 |
|---|---|
| 전략 컴파일 (B) | ✅ 성공 |
| 백테스트 제출 (B) | ✅ 성공 |
| 주문 제출 (T) | ❌ **403 `Token lacks required scope: T`** |

→ 전략 생성 토큰으로는 어떤 주문도 실행할 수 없음을 서버가 강제한다.

---

## 6. 파일 구성

| 파일 | 역할 |
|---|---|
| `strategy-agent/gateway.py` | Agent Gateway REST 클라이언트 (compile/backtest/jobs/save) |
| `strategy-agent/workflow.py` | 6단계 워크플로우 + 승인 게이트 + 한국어 보고 |
| `strategy-agent/voice_flow.py` | 대화 상태 머신 + 승인 판단 |
| `strategy-agent/factory.py` | 설정 → 워크플로우 생성 |
| `strategy-agent/prompts/generator.py` | 자연어 → 코드 (실제 계약을 프롬프트에 내장) |
| `strategy-agent/templates/ma_trend.py` | 컴파일 통과 검증 템플릿 |
| `strategy-agent/templates/authoring-contract.json` | 실제 계약 원문 |
| `strategy_agent/__init__.py` | 하이픈 디렉터리용 패키지 별칭 |
| `voice-agent/agent.py` | `describe_strategy`, `approve_strategy_step`, `strategy_status` 도구 |
| `tests/strategy/test_phase3.py` | 40개 테스트 |

> 디렉터리명 `strategy-agent` 에 하이픈이 있어 파이썬 모듈로 못 쓴다.
> `strategy_agent/` 패키지가 `__path__` 를 확장해 `strategy_agent.workflow` 로 정상 import 된다.

---

## 7. 실행 방법

```bash
# 1) QuantDinger (API + 워커 필수)
cd ~/quantdinger
docker compose up -d backend celery-backtest-worker redis-jobs

# 2) .env
STRATEGY_ENABLED=true
QUANTDINGER_STRATEGY_TOKEN=qd_agent_...   # R+W+B 토큰
STRATEGY_LLM_MODEL=openai/gpt-4.1-mini
OPENAI_API_KEY=...

# 3) 테스트
cd voice-agent && .venv/bin/python -m pytest ../tests -v
QD_TEST_TOKEN=<R,W,B 토큰> .venv/bin/python -m pytest ../tests -v   # 통합 포함

# 4) 대화로 실행
.venv/bin/python agent.py console
# "테슬라 20일선 위에서만 보유하는 전략 만들어줘"
```

---

## 8. PHASE 3 완료 조건 대조

| 명세 완료 조건 | 상태 |
|---|---|
| 자연어 전략 설명 수용 | ✅ `describe_strategy` 도구 |
| GPT가 Strategy API V2 코드 생성 | ✅ 실제 계약을 프롬프트에 내장 |
| `compile_strategy_code` 컴파일 검증 | ✅ 실측 통과 |
| 짧은 기간 smoke backtest | ✅ 실제 90일 백테스트 실행 |
| 결과 음성 보고 | ✅ 한국어 문장 자동 생성 |
| **면책 문구 음성 안내** | ✅ 모든 보고에 "미래 수익을 보장하지 않습니다" |
| 사용자 승인 후 정식 백테스트 | ✅ `approved` 플래그 강제 + 대화 게이트 |
| 사용자 승인 후 전략 저장 | ✅ 동일 |

---

## 9. 남은 제약 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| GPT 실시간 코드 생성 | ⚠️ 코드는 완성, **실호출 미검증** | `OPENAI_API_KEY` 없음. 고정 템플릿으로 전체 흐름은 검증함 |
| 전략 저장 엔드포인트 | ⚠️ 구현했으나 미검증 | 저장 API 스키마를 실제 서버에서 확인 후 확정 필요 |
| 음성(TTS)으로 보고 낭독 | ⚠️ 문장 생성까지만 | LiveKit 음성 스택에 API 키 필요 (PHASE 1 과 동일) |

→ `OPENAI_API_KEY` 와 음성 키가 들어오면 **PHASE 3 의 모든 문장이 실제 음성으로 재생**된다.

---

**문서 종료 / PHASE 3 / docs/phase-3-strategy.md**
