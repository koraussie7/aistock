# 참고 분석 — roman-rr/trading-skills

**용도**: 참고(벤치마크) 전용. **우리 코드에 통합하지 않는다.**
**클론 위치**: `~/Reference/trading-skills` (프로젝트 트리 외부)
**분석일**: 2026-12-03

---

## 0. 왜 참고만 하는가

| 이유 | 내용 |
|---|---|
| 라이선스 | **Proprietary**. 파생물 제작·상업적 배포에 유료 계약 필요 (`LICENSE.txt`) |
| 시장 불일치 | Hyperliquid **크립토 무기한 선물** 중심. 우리는 미국 주식(Alpaca) |
| 알고리즘 비공개 | 시그널 생성 로직 없음. 외부 API(`signals.x70.ai`) 클라이언트 + 문서 + 봇 예제 |
| 명세 불일치 | V1.2는 백테스트 우선·독립 Risk Engine 강제. 이 저장소는 외부 신호 신뢰 기반 |

→ 코드를 복사하지 않고, **설계 아이디어만** 검토한다.

---

## 1. 저장소 실체

- 파일 **31개** (문서 + 예제 봇 위주)
- 핵심: `trading-signals/SKILL.md`, `references/SIGNAL-FORMAT.md`, `bots/paper-trader/paper_trader.py`(683줄)
- 시그널 포맷: `BTC-USD:DEAD-CAT-BOUNCE-1473` 같은 **구조화 ID**
- 상태: `unresolved` → `takeProfitHit` / `stopLossHit` / `expired`

---

## 2. 우리 프로젝트에 유용한 설계 (개념만 차용)

### 2.1 `exit_for_price()` — 체결가 보수 규칙 ✅

```python
# long: 손절은 더 나쁜 가격, 목표는 목표가 (더 좋게 잡지 않음)
if price <= stop:   return "stop", min(stop, price)
if price >= target: return "target", target
```

**우리에게 주는 교훈**: PHASE 7 `reconcile.py` 는 체결가를 브로커 값 그대로 받지만,
**시뮬레이션/추정 체결**을 다룰 때는 이 보수 규칙이 필요하다.
손절은 불리하게, 목표는 정확히 — 백테스트 과대평가 방지.

→ 적용 후보: 백테스트/paper 시뮬레이션 체결가 계산

### 2.2 `capped_stop()` — 손절 거리 상한 ✅

```python
# 손절 거리가 목표 거리의 cap 배를 넘으면 조여서 자른다
if s <= cap * t: return stop
return entry ± cap * t
```

**교훈**: 손익비가 비정상인 시그널(손절이 목표보다 훨씬 먼 경우)을 자동 교정.
→ PHASE 5 Risk Engine의 "손절/익절 조건" 검사에 **손익비 상한** 항목을 추가할 근거.

### 2.3 `decide_exit()` — 서버 판정 우선 + 미확인 처리 ✅✅

가장 값진 부분이다.

```
1. 서버 verdict 가 terminal 이면 그 판정을 따른다
   (폴링 간격 사이에 가격이 목표를 지났어도,
    서버가 이미 손절을 기록했다면 손절로 처리)
2. 둘 다 맞았으면 손절 우선 (skipLossHit first)
3. 봇이 관찰하지 못한 구간(unwatched)에서 서버가 목표를 기록했고
   봇의 손절이 더 타이트했다면 → "unverified" 로 처리
```

**우리에게 주는 교훈**: 이것이 PHASE 7에서 우리가 다룬 **"제출 응답 ≠ 최종 상태"** 문제의
더 엄밀한 버전이다. 우리는 `verify_fill()` 로 재조회하지만,
**폴링 공백(gap) 동안 벌어진 일**은 별도 규칙이 필요하다.

→ 적용 후보: `execution/reconcile.py` 의 PRICE_MISMATCH 판정에
   "관찰 공백 구간은 unverified 로 분류" 개념 추가

### 2.4 `ApiError` — 시크릿 마스킹 ✅

```python
if self.key:  # never log the key, even if an error page echoes the request
    body = body.replace(self.key, "***")
```

**교훈**: 에러 응답이 요청을 그대로 되돌려줄 때 키가 로그에 남는 사고를 막는다.
→ 우리 `ops/crypto.py` 의 `mask()` 와 같은 목적. **HTTP 에러 본문에도 적용**해야 한다.

→ 적용 후보: `execution/broker.py`, `integrations/brokers/admin.py` 의 예외 메시지에 키 마스킹

### 2.5 `acquire_lock()` — PID 기반 단일 실행 보장 ✅

```python
# O_EXCL 로 락 생성, PID 기록
# stale 락(죽은 프로세스)은 회수
# 두 번 시도 후 포기
```

**교훈**: 자동매매(PHASE 9)가 **두 번 동시에 돌면 이중 주문**이 된다.
현재 우리 `AutoTradeEngine` 은 단일 프로세스 가정이다.

→ 적용 후보: PHASE 9 스케줄러 도입 시 **반드시** 필요

### 2.6 `is_gated()` — 유료 플랜 대응

```python
# 무료 플랜은 entryPrice 가 null, requiresSubscription=true
```

**교훈**: 외부 API 응답이 **플랜에 따라 불완전**할 수 있음을 명시적으로 처리.
→ 우리 `paper_trading` / `integrations` 의 응답 파싱에 방어적 처리 근거.

---

## 3. 우리 프로젝트에 **적용하지 않을** 것

| 항목 | 이유 |
|---|---|
| 크립토 무기한 선물 로직 | 우리는 미국 주식 현물 |
| 외부 시그널 신뢰 기반 진입 | V1.2는 백테스트 + Risk Engine 우선 |
| `short` 방향 처리 | 우리 Risk Engine은 long_only 기본 |
| 코드 직접 복사 | **Proprietary 라이선스** |
| `signals.x70.ai` MCP 연동 | 사용자가 C안(참고만) 선택 |

---

## 4. 정리 — 우리 프로젝트에 반영할 후속 과제

| # | 과제 | 우선순위 | 대상 파일 |
|---|---|---|---|
| 1 | HTTP 예외 메시지에 API 키 마스킹 | **높음** (보안) | `execution/broker.py`, `integrations/brokers/*` |
| 2 | 자동매매 프로세스 잠금(PID lock) | **높음** (이중주문 방지) | `execution/auto/engine.py` |
| 3 | 손익비 상한 검사 | 중간 | `risk-engine/checks/rules.py` |
| 4 | 관찰 공백 시 unverified 분류 | 중간 | `execution/reconcile.py` |
| 5 | 시뮬레이션 체결가 보수 규칙 | 중간 | 백테스트/paper 시뮬레이션 |

> 1·2번은 **보안·중복주문**과 직결되므로 실제 적용을 권장한다.
> 3~5번은 성격상 개선이며, 실제 매매를 켤 때 반영하면 된다.

---

## 5. 라이선스 고지

이 문서는 상기 저장소의 **아이디어를 요약·평가**한 것이며,
코드를 복제하지 않았다. 저장소 원문 라이선스:

> "PAID LICENSE - NOT FREE SOFTWARE. Any commercial redistribution,
> reselling of signal data, or creation of derivative works requires
> explicit written permission and a paid license agreement."

---

**문서 종료 / docs/reference-trading-skills.md**
