# PHASE 8 — 제한적 실거래

**문서 버전**: V1.2 / PHASE 8
**작성일**: 2026-12-03
**상태**: **안전장치·절차 구현 완료 / 실거래는 사용자 승인 대기 (기본 차단)**

---

## 0. 현재 상태 (가장 중요)

```
$ python -m execution.live.cli policy
실거래 정책:
  live_enabled                 False
  risk_acknowledged            False
  max_order_notional           0.0
  allowed_symbols              []
  ...
✗ 정책 미충족:
  - 실거래가 활성화되지 않았습니다
  - 사용자의 위험 승인이 없습니다
  - 건당 주문 한도가 설정되지 않았습니다
  - 일일 누적 한도가 설정되지 않았습니다
  - 일일 손실 한도가 설정되지 않았습니다
  - 실거래 허용 종목이 비어 있습니다
  - 종목당 최대 보유 수량이 설정되지 않았습니다
```

**모든 기본값이 차단이다.** 사용자가 명시적으로 합의하기 전에는 어떤 실주문도 나갈 수 없다.
이것이 PHASE 8 의 설계 의도다.

---

## 1. 목표 (명세 §6 PHASE 8)

> - 소액 한도, 허용 종목 제한, 사용자 승인 필수
> - `voice-live` Token 은 이 단계에서만 발급

---

## 2. 8중 안전 게이트

실거래 주문 1건이 나가려면 **8개 조건을 모두** 통과해야 한다.

| # | 조건 | 기본값 | 통과 방법 |
|---|---|---|---|
| 1 | 정책 유효성 | ❌ | 7개 한도/허용값 명시 설정 |
| 2 | Kill Switch 비활성 | ✅ | 유지 |
| 3 | QuantDinger 실거래 플래그 | ❌ | `LIVE_TRADING_ENABLED`, `AGENT_LIVE_TRADING_ENABLED` |
| 4 | 브로커 live 계정 | ❌ | Alpaca `AK...` 키 |
| 5 | 토큰 T scope + non-paper | ❌ | `voice-live` 토큰 |
| 6 | 허용 종목 | ❌ | `LIVE_ALLOWED_SYMBOLS` |
| 7 | 건당/일일 금액 한도 | ❌ | 명시 설정 |
| 8 | **건별 사용자 승인** | ❌ | 문구 정확히 일치 |

---

## 3. 건별 승인 설계

### 3.1 문구 고정

```python
LIVE_APPROVAL_PHRASE = "실거래 승인"
```

- **"응", "예", "승인", "좋아" 로는 승인되지 않는다.**
- 정책에서 문구를 바꾸는 것도 금지된다 (`validation_errors()` 가 거부).

### 3.2 승인은 1회용 + 내용 바인딩

| 시나리오 | 결과 |
|---|---|
| 승인 후 같은 요청 재사용 | ❌ "이미 사용된 승인입니다" |
| 승인 내용과 다른 수량 제출 | ❌ "승인한 주문 내용과 실제 주문이 다릅니다" |
| 승인 후 120초 경과 | ❌ "유효시간이 지났습니다" |
| 승인 없이 제출 | ❌ 브로커 미호출 |

→ 테스트: `test_approval_is_single_use`, `test_approval_bound_to_content`,
   `test_approval_expires`, `test_runner_requires_phrase_before_submit`

### 3.3 승인은 마지막 관문

`LiveRunner.prepare()` 가 게이트를 **미리** 검사한다.
게이트에서 거부되면 사용자에게 승인을 요구조차 하지 않는다.
→ 승인 낭비와 사용자 피로를 막는다.

---

## 4. voice-live 토큰 (승인 증표)

### 4.1 분리된 서명키 필수

```
LIVE_TOKEN_SIGNING_KEY  (32자 이상)
```

**키가 없으면 발급을 거부한다.** 개발 편의를 위한 자동 생성은 의도적으로 넣지 않았다
(실수로 실거래 토큰이 생기는 것을 막기 위해).

### 4.2 정책 변경 시 자동 무효화

토큰 payload 에 정책 지문(`policy_hash`)을 포함한다.
한도를 바꾸면 기존 토큰은 즉시 무효가 된다.

```python
t = issuer.issue(policy_dict=p1.to_dict(), ...)
issuer.verify(t.token, policy_dict=p2.to_dict())   # → "정책이 변경되었습니다"
```

→ 테스트: `test_token_invalidated_when_policy_changes`

### 4.3 위조 탐지

HMAC-SHA256 서명. 토큰 일부를 바꾸면 서명 불일치로 거부된다.
→ 테스트: `test_token_tamper_detected`, `test_token_wrong_key_rejected`

### 4.4 발급 조건

```python
issuer.issue(
    policy_dict=..., readiness_ready=True,     # 준비 상태 필수
    user_phrase="실거래 토큰 발급 승인",        # 별도 문구
)
```

---

## 5. 실주문 실행 경로

PHASE 7 실측: Quick Trade 는 crypto 전용이고 Alpaca 는 거부된다.
→ Alpaca 실주문은 **Alpaca REST 직접 호출**(`AlpacaLiveClient`)을 사용한다.

```
LiveRunner.prepare()
   ├ 가격 조회 (실패 시 중단)
   └ LiveGate 사전 검사 (실패 시 승인 요구 안 함)
        ↓ 사용자 승인 문구
LiveRunner.execute_approved()
   ├ 1. 승인 문구 확인 (정확 일치)
   ├ 2. 승인 소비 (내용 일치 확인, 1회용)
   ├ 3. LiveGate 재검사 (승인 포함 8개 조건)
   ├ 4. RiskEngine.evaluate() — 12개 항목
   ├ 5. Alpaca 주문 제출 (client_order_id = request_id, 멱등)
   └ 6. client_order_id 로 재조회 → 최종 상태 확정
```

### PK 키는 paper 로 강제

```python
AlpacaLiveClient("PK...")  → paper-api.alpaca.markets  (강제)
AlpacaLiveClient("AK...")  → api.alpaca.markets
```

실수로 paper 키를 live 로 쓰거나 그 반대가 되는 것을 막는다.

---

## 6. 사전 점검 (risk-register §3 자동화)

`run_checklist()` 가 7개 항목을 검사한다.

| 항목 | 필수 |
|---|---|
| 실거래 정책 유효성 | ✅ |
| 실거래 준비 상태 | ✅ |
| 긴급 정지 정상 | ✅ |
| 토큰 서명키 구성 | ✅ |
| 모의매매 30일 경과 | ✅ (제공 시) |
| 백업/복구 검증 | ✅ (제공 시) |
| 세무/법률 검토 (사용자 확인) | ✅ |
| 사용자 명시 승인 | ✅ |

기본값에서는 **4개 이상이 차단**된다.
→ 테스트: `test_checklist_blocks_by_default`

---

## 7. 테스트 결과

```
279 passed (offline 199 + execution 35 + live 45)
```

PHASE 8 테스트 45개 중 핵심:

| 테스트 | 검증 내용 |
|---|---|
| `test_default_policy_is_invalid` | 기본값 6개 이상 위반 |
| `test_default_gate_blocks_everything` | 기본 게이트 전면 차단 |
| `test_policy_cannot_disable_per_order_approval` | 건별 승인 비활성화 불가 |
| `test_policy_cannot_change_approval_phrase` | 승인 문구 변경 불가 |
| `test_approval_requires_exact_phrase` | 5가지 유사 표현 모두 거부 |
| `test_runner_requires_phrase_before_submit` | 잘못된 문구 → 브로커 미호출 |
| `test_runner_risk_denial_prevents_submit` | Risk 거부 → 브로커 미호출 |
| `test_runner_approval_not_reusable` | 재사용 시 2번째 주문 미전송 |

---

## 8. 실거래를 켜는 절차 (사용자 승인 필요)

### 8.1 1단계 — 한도 합의

```bash
# .env
LIVE_TRADING_ENABLED=true
LIVE_RISK_ACKNOWLEDGED=true          # 위험을 이해했음
LIVE_MAX_ORDER_NOTIONAL=100          # 건당 100달러
LIVE_MAX_DAILY_NOTIONAL=300          # 일일 300달러
LIVE_MAX_DAILY_LOSS=50               # 일일 손실 50달러에서 중단
LIVE_ALLOWED_SYMBOLS=TSLA,NVDA,AAPL
LIVE_MAX_POSITION_QTY=5
LIVE_TOKEN_SIGNING_KEY=<openssl rand -hex 32>
```

### 8.2 2단계 — QuantDinger 플래그

```bash
LIVE_TRADING_ENABLED=true
AGENT_LIVE_TRADING_ENABLED=true
```

### 8.3 3단계 — 브로커 live 계정

Alpaca `AK...` 키 등록 (PHASE 6 CLI 사용).

### 8.4 4단계 — 사전 점검

```bash
python -m execution.live.cli checklist --tax-reviewed --approved
```

모든 항목 ✓ 여야 한다.

### 8.5 5단계 — 승인 증표 발급

```bash
python -m execution.live.cli issue-token
# "실거래 토큰 발급 승인" 입력
```

### 8.6 6단계 — 첫 실주문

음성/대시보드에서 주문 → **"실거래 승인"** 이라고 정확히 말해야 실행된다.

---

## 9. 남은 제약 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| 실제 실거래 주문 실행 | ❌ 미실행 | 사용자가 한도 합의 + 승인하지 않음 |
| 음성 UI 연결 | ❌ | LiveKit 음성 스택 키 미설정 |
| 일일 손실 자동 집계 | ⚠️ | 브로커 손익 데이터 연동 필요 |
| 주문 취소 | ❌ | 안전상 보류 |
| 자동매매 | ❌ | PHASE 9 |

> **PHASE 8 은 "실거래를 안전하게 켤 수 있는 상태"를 만든 것이지,
> 실거래를 켠 것이 아니다.** 실제 활성화는 위 8단계를 사용자가 직접 수행해야 한다.

---

**문서 종료 / PHASE 8 / docs/phase-8-live.md**
