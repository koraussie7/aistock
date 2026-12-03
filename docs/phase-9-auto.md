# PHASE 9 — 제한적 자동매매 및 지속 모니터링

**문서 버전**: V1.2 / PHASE 9
**작성일**: 2026-12-03
**상태**: **안전장치 구현 완료 / 자동매매는 기본 비활성**

---

## 1. 목표 (명세 §6 PHASE 9)

> 자동매매는 다음 조건을 **모두** 만족해야 한다.
> 1. 사용자가 해당 전략을 승인
> 2. 자동 실행 범위 설정
> 3. Risk Engine 허용
> 4. 시장 데이터 정상
> 5. 브로커 연결 정상
> 6. 손실 한도 미도달
> 7. 긴급 정지 상태 아님

---

## 2. 핵심 설계 원칙

### 2.1 조건은 "매 주문 직전" 재검사한다

자동매매의 주된 위험은 **한 번 조건을 통과한 뒤 계속 주문하는 것**이다.
따라서 `execute_once()` 는 주문마다 7조건을 다시 평가한다.

```
execute_once()
  ├ Risk Engine (12개 항목)
  ├ 7조건 재평가
  └ 모두 통과 시에만 실행
```

### 2.2 조건 위반 = 즉시 정지, 자동 재개 없음

```python
def halt(self, *, reason: str) -> None:
    self._set_state(AutoTradeState.HALTED, ...)
```

`HALTED` 상태에서는 어떤 주문도 나가지 않으며,
재개는 **사용자 확인(`user_confirmed=True`)이 있어야만** 가능하다.

→ 테스트: `test_resume_requires_user_confirmation`, `test_halted_blocks_further_orders`

### 2.3 Fail-closed

| 상황 | 동작 |
|---|---|
| Risk Engine 결과 없음 | 거부 (미확인 ≠ 통과) |
| Risk Engine 예외 | 거부 + 정지 |
| 시세 없음 | 거부 |
| 실행기 미구성 | 거부 + 정지 |
| 브로커 오류 | 정지 |

→ 테스트: `test_condition3_missing_risk_result_fails_closed`

---

## 3. 위임(Mandate) — 기본값은 불허

`StrategyMandate` 의 모든 필드는 사용자가 명시해야 한다.

```
max_orders_per_day     0   → 자동매매 불가
max_order_notional     0   → 자동매매 불가
max_daily_notional     0   → 자동매매 불가
symbols                ()  → 자동매매 불가
expires_at             0   → 자동매매 불가
user_approved       False  → 자동매매 불가
```

추가 장치:
- `user_blacklisted`: "이 전략은 다시 제안하지 마" 같은 사용자 거부 반영
- `expires_at`: 위임 기간 만료 → 자동 비활성화
- `allowed_sides`: 매수만 / 매도만 제한 가능

→ 테스트: `test_empty_mandate_invalid`, `test_expired_mandate_blocks`,
   `test_engine_does_not_start_when_blacklisted`

---

## 4. 7개 조건 구현 대응표

| # | 명세 조건 | 구현 key | 차단 예시 |
|---|---|---|---|
| 1 | 사용자가 전략 승인 | `strategy_approved` | 미승인/만료/거부 |
| 2 | 자동 실행 범위 설정 | `execution_scope` | 범위 밖 종목, 횟수 초과, 금액 초과 |
| 3 | Risk Engine 허용 | `risk_engine` | Risk 거부 또는 결과 없음 |
| 4 | 시장 데이터 정상 | `market_data` | 시세 없음, 60초 이상 지연 |
| 5 | 브로커 연결 정상 | `broker` | health 실패 |
| 6 | 손실 한도 미도달 | `daily_loss` | 일일 실현손익 ≤ -한도 |
| 7 | 긴급 정지 아님 | `kill_switch` | Kill Switch 활성 |

각 조건은 **독립적으로** 자동매매를 멈춘다.
→ 테스트: `test_condition1_*` ~ `test_condition7_*` (각 1개 이상)

---

## 5. 지속 모니터링

### 5.1 tick() — 주문 없이 조건만 검사

주문 사이에도 `tick()` 을 주기적으로 호출하면 **선제적으로** 정지한다.

```python
engine.tick()   # Kill Switch / 일일 손실 등 변하면 즉시 HALTED
```

→ 테스트: `test_tick_halts_on_kill_switch`, `test_tick_halts_on_daily_loss`,
   `test_tick_does_not_order`

### 5.2 사건 기록

모든 상태 변화가 `AutoTradeEvent` 로 남는다.

```
start | running | order | halt | stop | tick | error
```

→ 테스트: `test_events_recorded`

---

## 6. 상태 기계

```
      start()
IDLE ──────────▶ RUNNING ──── 조건 위반/오류 ────▶ HALTED
                    │                                  │
                    │ stop()                           │ resume(user_confirmed=True)
                    ▼                                  │
                 STOPPED ◀─────────────────────────────┘
```

- `HALTED` → 자동 재개 없음
- `RUNNING` 에서는 재개 대상 없음

---

## 7. 테스트 결과

```
271 passed, 4 skipped (PHASE 9: 37개)
```

PHASE 9 테스트 37개 중 핵심:

| 테스트 | 검증 |
|---|---|
| `test_all_seven_conditions_present` | 7조건 키 정확히 일치 |
| `test_condition2_daily_order_count` | 일일 횟수 한도 |
| `test_condition3_missing_risk_result_fails_closed` | Risk 미확인 → 거부 |
| `test_execute_halts_on_condition_breach` | 조건 위반 → **주문 0건** + 정지 |
| `test_execute_halts_on_risk_denial` | Risk 거부 → **주문 0건** + 정지 |
| `test_resume_requires_user_confirmation` | HALTED → 확인 없이 재개 불가 |
| `test_tick_halts_on_kill_switch` | 주문 없이 선제 정지 |

---

## 8. 사용 절차

### 8.1 전제 조건

PHASE 8 의 실거래가 활성화되어 있어야 한다.
자동매매는 실거래 위에 얹히는 계층이다.

### 8.2 위임 생성

```python
from execution.auto import StrategyMandate

mandate = StrategyMandate(
    strategy_id="strat-tsla-ma20",
    strategy_name="TSLA 20일선 추세",
    user_approved=True,                    # 명세 조건 1
    symbols=("TSLA",),                     # 명세 조건 2
    max_orders_per_day=3,
    max_order_notional=100.0,
    max_daily_notional=300.0,
    granted_at=time.time(),
    expires_at=time.time() + 7 * 86400,    # 7일 후 자동 만료
)
```

### 8.3 엔진 구성

```python
guard = AutoTradeGuard(
    mandate,
    kill_switch_active=lambda: ks.is_active,
    broker_healthy=lambda: broker.health()["ok"],
    price_age_ms=lambda s: price_age(s),
    daily_loss_limit=50.0,
)
engine = AutoTradeEngine(
    guard, mandate=mandate, risk=risk_client,
    executor=live_runner.execute_approved,
    price_lookup=alpaca.latest_price,
    position_lookup=alpaca.positions,
)
```

### 8.4 실행

```python
ok, msg = engine.start()
if ok:
    engine.execute_once(symbol="TSLA", side="buy", qty=1)
```

### 8.5 사용자 즉시 중단

```python
engine.stop(reason="음성 명령: 자동매매 중지")
```

---

## 9. 남은 제약 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| 실제 자동매매 실행 | ❌ | PHASE 8 실거래 미활성 |
| 스케줄러 (주기 실행) | ⚠️ 미연결 | `tick()`/`execute_once()` 는 준비됨, cron/worker 미구성 |
| 전략 신호 생성 연동 | ⚠️ 미연결 | 신호→주문 변환기 필요 |
| 실시간 푸시 알림 | ❌ | Notification 어댑터 미연결 |
| 일일 손실 자동 집계 | ⚠️ 입력값 | 브로커 손익 연동 필요 |
| 음성/웹 UI 연결 | ❌ | 상태 API 미노출 |

> **PHASE 9 는 "자동매매를 안전하게 켤 수 있는 상태"를 만든 것이지,
> 자동매매를 켠 것이 아니다.** 위임과 실거래 활성화는 사용자가 직접 수행해야 한다.

---

## 10. V1.2 안전 원칙 준수 확인

| 원칙 | 구현 |
|---|---|
| 모든 주문성 행위는 Risk Engine 통과 | ✅ `execute_once()` 가 매번 호출 |
| 사용자 승인 기반 | ✅ 위임 + 확인 재개 |
| 검증된 범위에서만 | ✅ 종목/횟수/금액/방향 제한 |
| 사용자가 언제든 중단 | ✅ `stop()` 즉시 반영 |
| 긴급 정지 | ✅ 7번째 조건 + tick 선제 검사 |

---

**문서 종료 / PHASE 9 / docs/phase-9-auto.md**
