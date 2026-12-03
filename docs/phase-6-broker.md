# PHASE 6 — 브로커 테스트 환경 연결 (Alpaca Paper)

**문서 버전**: V1.2 / PHASE 6
**작성일**: 2026-12-03
**상태**: 구현·검증 완료 / 실제 Alpaca 키 등록은 사용자 키 필요

---

## 1. 목표 (명세 §6 PHASE 6)

> 권장 순서: 1. **Alpaca Paper (미국 주식 우선 추천)** 2. Interactive Brokers (필요 시)

---

## 2. 실측으로 확정한 사실

### 2.1 Alpaca 는 네이티브 지원된다 ✅

`/app/app/services/live_trading/factory.py` 직접 확인:

- `exchange_id = "alpaca"`
- **REST stateless** — IBKR 처럼 TWS/게이트웨이 터미널이 필요 없다.
  → 클라우드 서버 운영에 적합 (IBKR 은 데스크톱 환경 필요)
- paper: `https://paper-api.alpaca.markets`, live: `https://api.alpaca.markets`

### 2.2 paper/live 판별 규칙 ✅

우선순위:
1. `exchange_config.paper` 명시값
2. **api_key 가 `PK` 로 시작 → paper**, `AK` → live
3. 그 외 → live

### 2.3 브로커 자격증명은 AI 가 다룰 수 없다 (중요) ✅

```
/api/credentials/*   →  @login_required  (사용자 세션)
/api/agent/v1/*      →  브로커 자격증명 경로 없음
```

Agent Gateway 에는 자격증명 등록 경로가 **존재하지 않는다.**
이것은 의도된 보안 설계이며 V1.2 원칙과 정확히 일치한다:

> "GPT는 분석과 제안만 담당하며, 브로커 비밀키와 주문 권한을 받지 않는다."

### 2.4 자격증명 스키마는 **평평한(flat) 필드** ✅

첫 구현에서 `{"trading_credentials": {"apiKey": ...}}` 중첩 구조를 보냈으나 `400`.
실제 `CredentialCreateRequestSchema`:

```json
{
  "name": "alpaca-paper",
  "exchange_id": "alpaca",
  "api_key": "PK...",
  "secret_key": "...",
  "enable_demo_trading": true
}
```

### 2.5 기본 관리자 계정 ✅

`ADMIN_USER`/`ADMIN_PASSWORD` 환경변수는 **적용되지 않는다.**
초기 계정은 `quantdinger` / `123456` 이며 첫 로그인 시 변경을 강제한다.
→ 운영 배포 시 **반드시 즉시 변경**해야 한다.

---

## 3. 역할 분리 설계

```
[관리자 CLI]  ──로그인 세션──▶  /api/credentials/test, /create
   (1회)                              │
                                      ▼
                          QuantDinger DB (키 암호화 저장)
                                      │
                                      ▼  credential_id 만
[음성 에이전트] ──Agent Token──▶  /api/agent/v1/trading/accounts
   (상시)                          /api/agent/v1/portfolio/positions
```

| 모듈 | 인증 | 용도 | AI 노출 |
|---|---|---|---|
| `integrations/brokers/admin.py` | 관리자 세션 | 키 등록/검증 | ❌ 절대 금지 |
| `integrations/brokers/alpaca.py` | Agent Token | 계좌 조회 (credential_id) | ✅ 허용 |
| `integrations/brokers/cli.py` | 관리자 세션 | 운영자 도구 | ❌ |

키 값은 **등록 순간에만** 메모리에 존재하고 QuantDinger DB 에 암호화 저장된다.
이후 모든 조회는 `credential_id` 만 사용한다.

---

## 4. 검증 결과

### 4.1 단위 테스트 (22개)

| 항목 | 결과 |
|---|---|
| `PK` 접두사 → paper 판별 | ✅ |
| `AK`/기타 → live 판별 | ✅ |
| 키 형식 검증 (빈값/짧음/공백/접두사) | ✅ |
| 페이로드가 평평한 스키마인지 | ✅ |
| `enable_demo_trading` 자동 결정 | ✅ |
| 명시적 paper 플래그 우선 | ✅ |
| 계좌 목록 파싱 / 잘못된 행 무시 | ✅ |

### 4.2 실제 서버 통합 검증

| 시나리오 | 결과 |
|---|---|
| 관리자 로그인 (`quantdinger`) | ✅ 성공 |
| `brokers_policy` 조회 | ✅ |
| 자격증명 목록 조회 | ✅ (빈 목록) |
| **가짜 paper 키 연결 테스트** | ✅ **`400 CREDENTIAL_CONNECTION_FAILED`** |
| 잘못된 비밀번호 | ✅ 거부 |
| **live 키(AK) 등록 시도** | ✅ **CLI 가 차단** (PHASE 8 이전) |

가짜 키가 `CREDENTIAL_CONNECTION_FAILED` 로 거부된 것이 핵심 증거다.
→ 연결 검증이 **실제 Alpaca API 를 호출**하고 있다는 뜻이며,
   페이로드 구조가 올바르다는 것도 함께 증명된다.

### 4.3 전체 테스트

```
174 passed, 5 skipped
```

---

## 5. 사용 방법

### 5.1 Alpaca Paper 키 발급

1. https://app.alpaca.markets 로그인
2. **Paper Trading** 계정 선택
3. API Keys → Generate
4. **`PK...` 로 시작하는 키**를 사용 (paper)

### 5.2 연결 검증 (저장 안 함)

```bash
cd /Users/brianyeon/CodeGPT/autotrading
QD_ADMIN_URL=http://127.0.0.1:15000 \
QD_ADMIN_PASSWORD=<관리자비번> \
voice-agent/.venv/bin/python -m integrations.brokers.cli test
# → Alpaca API Key / Secret 프롬프트
```

성공 시:
```
키 접두사: PK → paper (모의)
✓ Alpaca 연결 성공
  account_number: PA3XXXXXXX
  status: ACTIVE
  buying_power: 100000.00
  equity: 100000.00
```

### 5.3 등록

```bash
QD_ADMIN_URL=http://127.0.0.1:15000 \
QD_ADMIN_PASSWORD=<관리자비번> \
voice-agent/.venv/bin/python -m integrations.brokers.cli register --name "내 Alpaca Paper"
```

### 5.4 상태 확인

```bash
QD_AGENT_URL=http://127.0.0.1:15000 \
QD_AGENT_TOKEN=<R 토큰> \
voice-agent/.venv/bin/python -m integrations.brokers.cli status
```

---

## 6. 서버 배포 시 주의

서버(`185.55.240.110`)에는 현재 **QuantDinger 가 설치되어 있지 않다.**
PHASE 6 을 운영 서버에서 쓰려면:

1. QuantDinger 설치 (`install.sh` 또는 compose)
2. `.env` 에서 `CREDENTIAL_ENCRYPTION_KEY` 를 **반드시 고유값**으로 설정
   (기본값이면 자격증명 암호화가 무의미해진다)
3. 관리자 초기 비밀번호 즉시 변경
4. `ALPACA_BASE_URL_OVERRIDE_NOT_ALLOWED` 유지 (기본값)

---

## 7. PHASE 6 완료 조건 대조

| 명세 완료 조건 | 상태 |
|---|---|
| Alpaca Paper API 키 발급 (거래 전용, 출금 권한 없음) | ⏳ 사용자 키 필요 |
| QuantDinger 브로커 어댑터 Alpaca 설정 | ✅ 네이티브 지원 확인, 등록 도구 완비 |
| Health check endpoint 통합 | ✅ `BrokerRegistry.health()` |
| 통합 테스트 (조회만) | ✅ 가짜 키 거부까지 검증 |

→ **코드·도구·검증 완료.** 남은 것은 **실제 Alpaca 키 입력** 하나다.

---

## 8. 남은 제약 (정직하게)

| 항목 | 상태 | 이유 |
|---|---|---|
| 실제 Alpaca 계좌 잔고/포지션 조회 | ⏳ | 유효한 `PK...` 키 필요 |
| 서버(운영)에서 브로커 연결 | ⏳ | 서버에 QuantDinger 미설치 |
| IBKR | ⏳ | 데스크톱 환경 필요 (클라우드 부적합) |
| 주문 실행 | ⏳ | PHASE 7 |

---

**문서 종료 / PHASE 6 / docs/phase-6-broker.md**
