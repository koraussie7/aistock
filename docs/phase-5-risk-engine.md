# PHASE 5 — 독립 Risk Engine

**문서 버전**: V1.2 / PHASE 5
**작성일**: 2026-12-03
**상태**: 완료 — 12개 검사 + 감사 로그 + 킬스위치, 서버 상주 및 HTTP 검증

---

## 1. 목표 (명세 §5)

> Risk Engine을 우회하는 경로는 **존재하지 않아야 한다.**
> 모든 검사 기록을 보존한다.

PHASE 4에서 발견한 서버 공백(초과 매도 허용, paper 금액 한도 미적용)이
이 독립 서비스를 만들어야 하는 직접적 근거였다.

---

## 2. 12개 검사 항목

| # | 검사 | 위반 시 |
|---|---|---|
| 1 | 계좌 잔고 | 주문 금액 > 잔고 → 거부 |
| 2 | 보유 포지션 | 초과 매도, 종목당 보유 한도 → 거부 |
| 3 | 종목별 투자 한도 | 허용 목록(TSLA/NVDA/AAPL) 밖 → 거부 |
| 4 | 주문 금액 | 1회 한도 초과 → 거부 |
| 5 | 손절/익절 조건 | 신규 매수에 손절 계획 없음 → 거부 |
| 6 | 레버리지 제한 | 한도 초과 → 거부 |
| 7 | 일일 최대 손실 | 손실 한도 도달 → 거부 |
| 8 | 중복 주문 여부 | 같은 request_id 재사용 → 거부 |
| 9 | 시장 데이터 신선도 | 60초 이상 지연 또는 시세 없음 → 거부 |
| 10 | 사용자 승인 여부 | 승인 없음 → 거부 |
| 11 | 브로커/서버 연결 | 연결 이상 → 거부 |
| 12 | Token Scope 적합성 | T 없음, paper/live 토큰 불일치 → 거부 |

추가로 **일일 누적 금액**(daily_notional)을 함께 검사한다 (총 14개 결과 항목).

---

## 3. 설계 원칙

### 3.1 실패는 항상 거부

검사 중 예외가 발생하면 **거부**로 처리한다.
`fail-open`(예외 시 통과)은 절대 하지 않는다.

```python
except Exception as exc:
    logger.exception("검사 %s 예외", name)
    results.append(CheckResult(name, False, f"검사 중 오류: {exc}"))
```

### 3.2 감사 로그 우선

결과를 반환하기 **전에** DB에 기록한다. 기록되지 않은 승인은 존재하지 않는다.

### 3.3 상태 영속화

Kill Switch와 일일 누적은 SQLite에 저장한다.
프로세스가 재시작돼도 긴급 정지가 풀리지 않는다.

→ 테스트: `test_kill_switch_persists_across_instances`

### 3.4 독립 서비스

```
stock-agent-api  (chat/paper)  ──HTTP──▶  stock-risk-engine (127.0.0.1:8100)
                                                  │
                                            risk_engine.db
```

- 별도 systemd 유닛, 별도 사용자, 별도 DB
- `127.0.0.1` 바인딩 + `X-Risk-Token` 헤더 인증

---

## 4. 검증 결과

### 4.1 단위 테스트

```
154 passed, 3 skipped
```

12개 항목 각각의 위반 케이스, 일일 누적, 킬스위치, 감사 로그를 모두 커버한다.

### 4.2 실제 HTTP 호출 (서버 8100)

```
정상 주문: approved=True  checks=14  notional=424.59
종목 위반: approved=False ['GME 은(는) 허용 종목이 아닙니다']
인증 없음: 422 (요청 검증에서 차단)
```

### 4.3 다중 위반 보고

여러 위반이 동시에 있으면 **첫 실패에서 멈추지 않고 전부 사유로 남긴다.**

```
test_multiple_failures_all_reported: 4개 조건 위반 → reasons >= 3
```

---

## 5. 서버 배포 상태

| 서비스 | 포트 | 상태 |
|---|---|---|
| `stock-agent-api` | 127.0.0.1:8000 | active |
| `stock-risk-engine` | 127.0.0.1:8100 | active |

둘 다 `Restart=always`, `stockagent` 비루트 사용자, `ProtectSystem=strict`.

---

## 6. 아직 연결하지 않은 것 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| paper 주문 경로에 Risk Engine 호출 | ⚠️ 미연결 | 실거래·모의매매 자체가 서버에서 비활성(`QUANTDINGER_ENABLED=false`) |
| 일일 손실 자동 산출 | ⚠️ 입력값 의존 | 브로커 손익 데이터가 필요 |
| 사용자 승인 이벤트 연동 | ⚠️ 기본 true | UI 승인 흐름과 연결 예정 |

Risk Engine은 **준비되어 있고 검증됐지만**, 주문이 실제로 나가지 않는 현재 상태에서는
호출 경로에 놓이지 않았다. 실거래(PHASE 8) 이전 반드시 연결한다.

---

## 7. 실행 / 점검

```bash
# 상태
systemctl status stock-risk-engine
curl -s http://127.0.0.1:8100/health

# 평가
curl -s -H "X-Risk-Token: $TOK" -H 'Content-Type: application/json' \
  -d '{"request_id":"manual-1","channel":"voice-paper","symbol":"TSLA",
       "side":"buy","qty":1,"price":424.59,"equity":10000,"token_scopes":"R,W,B,T"}' \
  http://127.0.0.1:8100/evaluate

# 킬스위치
curl -s -X POST -H "X-Risk-Token: $TOK" -H 'Content-Type: application/json' \
  -d '{"active":true,"reason":"manual"}' http://127.0.0.1:8100/kill-switch

# 감사 로그
curl -s -H "X-Risk-Token: $TOK" "http://127.0.0.1:8100/audit?limit=20"
```

---

**문서 종료 / PHASE 5 / docs/phase-5-risk-engine.md**
