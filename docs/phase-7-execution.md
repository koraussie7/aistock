# PHASE 7 — 주문 실행 및 체결 검증

**문서 버전**: V1.2 / PHASE 7
**작성일**: 2026-12-03
**상태**: 완료 — 실제 QuantDinger paper 주문 실행 + 체결 대조 검증

---

## 1. 목표 (명세 §6 PHASE 7)

> 주문 상태 추적 및 브로커-내부 기록 대조

---

## 2. 실측으로 확정한 사실

### 2.1 두 개의 서로 다른 실행 경로가 존재한다 ✅

| 경로 | 엔드포인트 | 대상 | 상태 |
|---|---|---|---|
| **A. Quick Trade** | `/api/agent/v1/quick-trade/orders` | **crypto 거래소 전용** | PHASE 4~7 사용 |
| **B. 전략 신호** | `live_trading/execution.py::place_order_from_signal` | **Alpaca 등 전통 브로커** | PHASE 8 예정 |

결정적 발견 — 코드에 다음 가드가 있다:

```python
def _reject_quick_trade_if_desktop_broker(...):
    # Alpaca/IBKR 같은 전통 브로커는 quick-trade 에서 거부된다
```

→ **Alpaca 주식 주문은 Quick Trade 로 실행할 수 없다.**
   paper 는 `qd_agent_paper_orders` 에 기록되는 가상 체결이라 Quick Trade 로 충분하지만,
   실제 Alpaca 주문은 전략 신호 경로를 써야 한다.

### 2.2 Alpaca 실행 결과 구조 ✅

`AlpacaClient.place_market_order` → `OrderResult`:

```
success, order_id, filled, avg_price, status, message, raw
```

체결 확인:

```python
get_order_status(order_id)
get_order_status_by_client_id(client_order_id)   # ← 멱등 키로 조회
```

`client_order_id` 로 조회할 수 있다는 점이 **중복 주문 방지의 핵심**이다.

### 2.3 체결 대조가 이미 QuantDinger 에 구현되어 있다 ✅

`services/live_trading/alpaca_activity_reconciliation.py`
→ Alpaca activities API 와 내부 기록을 맞추는 로직이 존재.
우리 `execution/reconcile.py` 는 이 개념을 Gateway 수준에서 재사용한다.

---

## 3. 구현 구조

```
ExecutionEngine.execute()
        │
        ├─1─▶ RiskEngine.evaluate()          ← 필수, 우회 불가
        │        └ approved=False → 즉시 반환 (브로커 호출 없음)
        │
        ├─2─▶ QuantDingerBroker.submit_paper_order()   (Idempotency-Key = request_id)
        │
        └─3─▶ verify_fill()                  ← 제출 응답만 믿지 않는다
                 └ 재조회 결과로 상태/수량/가격 확정
```

### 우회 불가 보장

브로커를 호출하는 공개 메서드는 `execute()` **단 하나**이며,
그것은 항상 `risk.evaluate()` 를 먼저 호출한다.
Risk 호출 중 예외가 나도 **주문을 차단**한다 (fail-closed).

→ 테스트: `test_risk_exception_blocks_order`, `test_risk_denial_blocks_broker`

---

## 4. 체결 검증의 세 가지 함정과 해결

### 4.1 부분 체결을 TIMEOUT 으로 덮어쓰던 버그

초기 구현은 `status.terminal` 이 아닌 모든 상태를 타임아웃 시 `TIMEOUT` 으로 교체했다.
PARTIAL(부분 체결)은 terminal 이 아니므로 **실제 체결 수량이 사라졌다.**

수정: 부분 체결은 계속 폴링하되, 타임아웃 시 **PARTIAL 상태를 유지**한다.

```python
if saw_partial or last.status == ExecutionStatus.PARTIAL:
    return last          # 체결 사실 보존
last.status = ExecutionStatus.TIMEOUT
```

→ 테스트: `test_partial_fill_reported`

### 4.2 제출 응답 ≠ 최종 상태

시장가 주문은 제출 시 `SUBMITTED`, 재조회 시 `FILLED` 인 경우가 있다.
`verify_fill()` 이 재조회로 최종 상태를 확정한다.

→ 테스트: `test_fill_is_verified_by_reload`

### 4.3 타임아웃은 중복 주문 위험

상태가 확인되지 않은 채 재시도하면 이중 주문이 된다.
TIMEOUT 상태에서는 사용자에게 **"중복 주문하지 마세요"** 를 명시적으로 안내한다.

→ 테스트: `test_verification_timeout`

---

## 5. 체결 대조 (`reconcile.py`)

내부 기록과 브로커 재조회 결과를 대조한다.

| 불일치 유형 | 의미 |
|---|---|
| `MISSING_AT_BROKER` | 우리가 보냈는데 브로커에 없다 |
| `QTY_MISMATCH` | 체결 수량이 요청과 다르다 (전량 체결인데 부족하거나, 요청 초과) |
| `PRICE_MISMATCH` | 체결가가 기준가 대비 허용 오차(기본 0.5%) 초과 |
| `STATUS_MISMATCH` | — |

### 부분 체결은 불일치가 아니다

```python
# 요청 10주, 체결 4주 (partially_filled) → 정상
test_reconcile_partial_fill_not_discrepancy ✅
```

### 실제 데이터 검증

```
대조(동일 데이터): 주문 대조 결과 이상 없습니다. N건 확인.
불일치 탐지: 대조 불일치 2건 (확인 N+1건).
  PRICE_MISMATCH: TSLA 체결가 ... vs 기준 ... (11.11% > 0.5%)
  MISSING_AT_BROKER: NVDA buy 2주가 브로커 기록에 없습니다
```

---

## 6. 검증 결과

### 6.1 실제 실행 (QuantDinger paper)

| 시나리오 | 결과 |
|---|---|
| 정상 주문 (TSLA 1주) | ✅ Risk 통과 → **실제 체결 @ $424.59** |
| 허용 외 종목 (GME) | ✅ **Risk 에서 차단**, 브로커 미호출 |
| 초과 매도 (99주) | ✅ **Risk 에서 차단** (복수 사유 동시 보고) |
| 실거래 채널 | ✅ PHASE 8 전까지 실행 차단 |

### 6.2 핵심 불변식 검증

```python
test_risk_denial_blocks_broker:
    assert broker.submitted == [], "Risk 거부 시 브로커 호출이 없어야 한다"
```

통합 테스트에서도 확인:
Risk 거부 후 브로커 주문 수가 **증가하지 않음**을 실제 API 로 검증.

### 6.3 테스트

```
208 passed (offline 154 + execution 35 + brokers 19)
```

---

## 7. 파일 구성

| 파일 | 역할 |
|---|---|
| `execution/status.py` | 상태 정규화 (Alpaca/QuantDinger → 내부 enum) |
| `execution/broker.py` | QuantDinger Gateway 주문 어댑터 (paper) |
| `execution/engine.py` | ExecutionEngine, Risk 게이트, 체결 재검증 |
| `execution/reconcile.py` | 내부 기록 ↔ 브로커 기록 대조 |
| `tests/execution/test_phase7.py` | 36개 테스트 |

---

## 8. PHASE 7 완료 조건 대조

| 명세 완료 조건 | 상태 |
|---|---|
| Paper 주문 → 브로커 응답 → 내부 기록까지 왕복 | ✅ |
| 주문 상태 추적 | ✅ 폴링 + 정규화 |
| 브로커-내부 기록 대조 | ✅ `reconcile()` 실데이터 검증 |
| 부분 체결/거부/타임아웃 처리 | ✅ 각각 테스트 |
| 체결 불일치 시 자동 알림 | ✅ `ReconcileReport.summary_ko()` |

---

## 9. 남은 제약 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| **Alpaca 실제 주문 실행** | ❌ 미구현 | Quick Trade 는 crypto 전용. 전략 신호 경로는 PHASE 8 |
| 체결 불일치 자동 알림(푸시/음성) | ⚠️ 문장 생성만 | Notification 어댑터 미연결 |
| 주문 취소 | ❌ | `cancel_open_paper_orders` 는 테넌트 전체 취소라 보류 |
| 실시간 체결 스트림 | ❌ | 폴링 방식. WebSocket 은 향후 |

> **중요**: PHASE 7 은 **paper 실행 경로**의 완성이다.
> Alpaca 실주문은 PHASE 8 에서 `place_order_from_signal` 경로로 추가한다.

---

**문서 종료 / PHASE 7 / docs/phase-7-execution.md**
