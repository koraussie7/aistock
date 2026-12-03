# 구현 로드맵 — implementation-roadmap

**문서 버전**: V1.2 / PHASE 0
**작성일**: 2026-12-03
**범위**: PHASE 0 ~ PHASE 10
**원칙**: PHASE 0 사용자 승인 전에는 코드 수정 및 실거래를 진행하지 않는다.

---

## 0. PHASE별 정량 게이트

각 PHASE는 다음을 만족해야 다음으로 진행할 수 있다.

| PHASE | 게이트 |
|---|---|
| 0 | 본 문서 5종 + 사용자 승인 |
| 1 | 스마트폰에서 한국어 음성 + 텍스트로 GPT와 대화 성공 |
| 2 | `voice-readonly` 토큰으로 QuantDinger 조회 3종 이상 호출 성공 |
| 3 | 자연어 → 전략 코드 → 컴파일 → smoke 백테스트 → 음성 보고 → 사용자 승인 흐름 동작 |
| 4 | Paper 주문 → 체결 시뮬레이션 → 포지션/잔고 갱신 확인 |
| 5 | 12개 Risk Engine 검사 단위 테스트 + Kill Switch dry-run 통과 |
| 6 | 브로커 테스트 환경 (Alpaca Paper 우선) 연결 + read-only 호출 성공 |
| 7 | 주문 실행 → 브로커 응답 → 내부 기록 대조까지 동작 |
| 8 | 실거래 1회, 사용자 명시 승인, 한도/허용 종목 강제 동작 |
| 9 | 자동매매 조건 7개 모두 충족 시에만 동작, 사용자 즉시 중단 가능 |
| 10 | 서비스 모니터링 + 자동 재시작 + 백업/복구 + 운영 매뉴얼 완성 |

---

## 1. PHASE 0 — 기존 환경 및 소스 코드 분석  *(현재 단계)*

### 1.1 작업 ✅ COMPLETED

- QuantDinger / LiveKit 공식 저장소 직접 조회
- `quantdinger-mcp` (PyPI) 보안 모델 확인
- LiveKit Agents MCP 통합 예제 확인
- 5종 PHASE 0 산출물 작성

### 1.2 산출물 ✅ COMPLETED

- `docs/phase-0-audit.md`
- `docs/reuse-vs-build.md`
- `docs/integration-contract.md`
- `docs/risk-register.md`
- `docs/implementation-roadmap.md` (본 문서)

### 1.3 사용자 입력 필요 (다음 단계 진행 전)

- [ ] Ubuntu 서버 SSH 접속 정보
- [ ] Ubuntu 서버 환경 점검 출력 (`uname -a`, `docker ps`, `ss -tlnp`, ...)
- [ ] LiveKit Cloud 또는 self-host 결정
- [ ] GPT API 키 보유 및 보관 방식 결정
- [ ] 한국어 STT/TTS 기본 제공자 1차 선택
- [ ] QuantDinger 설치 이력 유무

---

## 2. PHASE 1 — LiveKit 음성 + 텍스트 대화 구축

### 2.1 목표

스마트폰에서 한국어 음성 + 텍스트로 GPT와 자유 대화. 이 단계에서는 주문 기능 없음.

### 2.2 작업

| # | 작업 | 산출물 |
|---|---|---|
| 1.1 | `voice-agent/` 디렉터리 스캐폴딩, `pyproject.toml` | 디렉터리 + 의존성 |
| 1.2 | LiveKit Agents 기본 agent 구현 (STT/LLM/TTS pluggable) | `voice-agent/agent.py` |
| 1.3 | 한국어 시스템 instruction + 페르소나 작성 | `voice-agent/instructions/ko.md` |
| 1.4 | LiveKit 토큰 발급 엔드포인트 (HTTP, 사용자 1명) | `voice-agent/token_server.py` |
| 1.5 | 텍스트 채팅 폴백 WebSocket 엔드포인트 | `voice-agent/chat_server.py` |
| 1.6 | Kill Switch 한국어 트리거 분기 (placeholder, 동작 검증은 PHASE 5) | `voice-agent/kill_switch.py` |
| 1.7 | Docker Compose 스택 (LiveKit Agents + chat 서버) | `docker/docker-compose.yml` |
| 1.8 | 모바일 클라이언트 테스트 페이지 (H5, LiveKit JS SDK) | `dashboard/web/test-client.html` |
| 1.9 | 단위 테스트 (한국어 STT/TTS 라운드트립) | `tests/voice/test_korean_stt_tts.py` |

### 2.3 완료 조건 (게이트)

- [ ] H5에서 한국어 발화 → 한국어 음성 응답 왕복 성공
- [ ] 텍스트 입력 → 텍스트 응답 왕복 성공
- [ ] 두 채널의 대화 이력이 합쳐짐
- [ ] LiveKit 세션 강제 종료 후 재연결 성공
- [ ] Kill Switch 트리거 단어가 placeholder 단계에서 분기됨 (실제 정지는 PHASE 5)

---

## 3. PHASE 2 — QuantDinger MCP 조회 전용 연결

### 3.1 목표

`voice-readonly` 토큰만으로 시장/계좌 조회 가능. 권한 없는 도구 호출은 차단.

### 3.2 작업

| # | 작업 | 산출물 |
|---|---|---|
| 2.1 | Ubuntu 서버에 QuantDinger 설치 (`install.sh` 또는 사전 설치본 확인) | `~/quantdinger` |
| 2.2 | `quantdinger-mcp` 컨테이너 추가 (독립 서비스) | `docker/docker-compose.yml` |
| 2.3 | `voice-readonly` 토큰 발급 (사용자 본인) | `voice-agent/credentials.md` |
| 2.4 | LiveKit Agents에서 MCP 클라이언트 통합 | `voice-agent/mcp_client.py` |
| 2.5 | 한국어 instruction에 MCP 도구 사용 가이드 추가 | `voice-agent/instructions/ko.md` |
| 2.6 | 음성 명령 → 조회 3종 데모 (관심 종목 가격, 잔고, 포지션) | 데모 시나리오 |
| 2.7 | 권한 없는 도구 호출 차단 테스트 | `tests/mcp/test_scope_enforcement.py` |

### 3.3 완료 조건

- [ ] 음성 "테슬라 현재가 알려줘" → 시장 가격 음성 응답
- [ ] 음성 "내 잔고 알려줘" → 계좌 잔고 음성 응답
- [ ] 음성 "내 포지션 알려줘" → 보유 종목 음성 응답
- [ ] `voice-readonly`로 `place_order` 등 호출 시 MCP에서 거부됨을 확인

---

## 4. PHASE 3 — AI 전략 생성 및 백테스트 (V1.2 강화)

### 4.1 목표

자연어 전략 설명 → 코드 생성 → 컴파일 → smoke 백테스트 → 결과 음성 보고 → 사용자 승인.

### 4.2 작업

| # | 작업 | 산출물 |
|---|---|---|
| 3.1 | `strategy-agent/` 디렉터리 | |
| 3.2 | 자연어 → Strategy API V2 코드 변환 프롬프트 | `strategy-agent/prompts/ko.md` |
| 3.3 | `compile_strategy_code` 호출 도구 | MCP 통합 |
| 3.4 | 짧은 기간 smoke 백테스트 도구 | MCP 통합 |
| 3.5 | 결과 음성 보고 템플릿 (수익률, MDD, 승률 + 면책 안내) | `voice-agent/templates/backtest_report.md` |
| 3.6 | 사용자 승인/거절 워크플로우 (음성/Dashboard) | `voice-agent/flows/strategy_approval.py` |
| 3.7 | `voice-strategy` 토큰 발급 (사용자 승인 후) | |
| 3.8 | 단위 테스트 | `tests/strategy/` |

### 4.3 완료 조건

- [ ] 자연어 3개 시나리오에서 코드 생성 → 컴파일 → smoke 백테스트 → 음성 보고 성공
- [ ] 결과 보고에 "이 결과는 미래 수익을 보장하지 않습니다" 음성 안내 포함
- [ ] 사용자 승인 후에만 정식 백테스트가 실행됨

---

## 5. PHASE 4 — Paper Trading 모의매매

### 5.1 작업

| # | 작업 | 산출물 |
|---|---|---|
| 4.1 | `voice-paper` 토큰 발급 | |
| 4.2 | QuantDinger virtual account (paper) 도구 통합 | MCP 통합 |
| 4.3 | 음성/Dashboard UI에 모의매매 모드 명시 | |
| 4.4 | 시뮬레이션된 체결/포지션/잔고 갱신 검증 | |

### 5.2 완료 조건

- [ ] 음성 "테슬라 1주 시장가 매수(모의)" → 모의 주문 → 가상 체결 → 음성 확인
- [ ] 모드 표시가 모든 응답에서 명확

---

## 6. PHASE 5 — 독립 Risk Engine 구축  *(V1.2 핵심)*

### 6.1 작업

| # | 작업 | 산출물 |
|---|---|---|
| 5.1 | `risk-engine/` 디렉터리 + DB 스키마 (감사 로그, 일일 집계) | `risk-engine/schema.sql` |
| 5.2 | 12개 검사 항목 각각 모듈화 | `risk-engine/checks/` |
| 5.3 | 평가 API (`POST /evaluate`) | `risk-engine/server.py` |
| 5.4 | `request_id` 강제 + 중복 방지 | |
| 5.5 | Kill Switch 통합 (in-memory + DB) | `risk-engine/kill_switch.py` |
| 5.6 | Execution Engine은 `approved=true` 외 QuantDinger 호출 불가 | `execution/server.py` |
| 5.7 | 단위 테스트 12개 + 통합 테스트 | `tests/risk-engine/` |

### 6.2 완료 조건

- [ ] 12개 검사 단위 테스트 모두 통과
- [ ] 중복 주문 거부 시나리오 통과
- [ ] Kill Switch dry-run으로 모든 신규 평가 거부 확인
- [ ] Risk Engine 정지 시 Execution Engine이 주문 호출 불가함을 통합 테스트로 확인

---

## 7. PHASE 6 — 브로커 테스트 환경 연결

### 7.1 우선순위

1. Alpaca Paper (미국 주식)
2. Interactive Brokers (필요 시)

### 7.2 작업

| # | 작업 | 산출물 |
|---|---|---|
| 6.1 | Alpaca Paper API 키 발급 (거래 전용, 출금 권한 X) | `.env` (모드 `600`) |
| 6.2 | QuantDinger 브로커 어댑터 Alpaca 설정 (또는 자체 어댑터) | 어댑터 설정 |
| 6.3 | Health check endpoint 통합 | |
| 6.4 | 통합 테스트 (조회만, 주문은 PHASE 7) | |

### 7.3 완료 조건

- [ ] Alpaca Paper 계정 잔고/포지션 조회 성공
- [ ] 브로커 연결 끊김 시뮬레이션 → Risk Engine이 신규 주문 거부

---

## 8. PHASE 7 — 주문 실행 및 체결 검증

### 8.1 작업

| # | 작업 | 산출물 |
|---|---|---|
| 7.1 | Execution Engine → QuantDinger REST 호출 (paper 채널) | |
| 7.2 | 주문 상태 추적 + QuantDinger 내부 기록 대조 | |
| 7.3 | 부분 체결/거부/타임아웃 처리 | |

### 8.2 완료 조건

- [ ] Paper 주문 → 브로커 응답 → 내부 기록까지 왕복 성공
- [ ] 체결 불일치 시 자동 알림

---

## 9. PHASE 8 — 제한적 실거래

### 9.1 게이트 (PHASE 5~7 모두 통과 + 사용자가 위험 관리 검증 별도 승인)

### 9.2 작업

| # | 작업 | 산출물 |
|---|---|---|
| 8.1 | 사용자 명시 승인 + 세무/법률 검토 확인 | 본 문서 §10.7 체크리스트 |
| 8.2 | `voice-live` 토큰 발급 (별도 승인 이벤트) | |
| 8.3 | 실거래 한도/허용 종목 사전 합의 | `.env` + DB |
| 8.4 | 1회 실거래 + 사용자 승인 + 한도 강제 검증 | |

### 9.3 완료 조건

- [ ] 실거래 1회, 한도 초과 시 자동 거부
- [ ] 실거래 후에도 즉시 Kill Switch로 중단 가능

---

## 10. PHASE 9 — 제한적 자동매매 및 지속 모니터링

### 10.1 자동매매 7대 조건 (모두 충족)

1. 사용자가 해당 전략을 승인
2. 자동 실행 범위 설정
3. Risk Engine 허용
4. 시장 데이터 정상
5. 브로커 연결 정상
6. 손실 한도 미도달
7. 긴급 정지 상태 아님

### 10.2 작업

| # | 작업 | 산출물 |
|---|---|---|
| 9.1 | 자동매매 엔진 (조건 평가기 + 스케줄러) | `execution/auto/` |
| 9.2 | 사용자 즉시 중단 채널 (음성/Dashboard) | |
| 9.3 | 지속 모니터링 (조건 변화 알림) | |

### 10.4 완료 조건

- [ ] 조건 7개 중 하나라도 실패 시 자동매매 즉시 중단
- [ ] 사용자 음성 "자동매매 중지"가 1초 이내 반영

---

## 11. PHASE 10 — 안정화, 보안 강화 및 운영 자동화

### 11.1 작업

| # | 작업 | 산출물 |
|---|---|---|
| 10.1 | Prometheus/Grafana 대시보드 | |
| 10.2 | 자동 재시작 (systemd/Docker restart policy) | |
| 10.3 | 백업/복구 절차 실측 | |
| 10.4 | API 키 암호화 (Vault 또는 age 암호화) | |
| 10.5 | 일일/주간 보고 음성 출력 | |
| 10.6 | 운영 매뉴얼 | `docs/runbook.md` |
| 10.7 | 침투 테스트 / 레드팀 (선택) | |

### 11.2 완료 조건

- [ ] 서비스 장애 후 30초 이내 자동 재기동
- [ ] DB 손상 후 백업에서 복구 가능
- [ ] 아침 시장 요약 + 일일 거래 보고 자동 음성 출력

---

## 12. 사용자 승인 체크리스트

각 PHASE 진입 시 아래 확인:

- [ ] 이전 PHASE의 완료 조건 모두 충족
- [ ] 본 PHASE의 위험 항목 재검토
- [ ] 사용자 본인의 명시적 진행 승인 (음성 또는 Dashboard)

---

**문서 종료 / PHASE 0 / docs/implementation-roadmap.md**
