# 위험 등록부 — risk-register

**문서 버전**: V1.2 / PHASE 0
**작성일**: 2026-12-03
**목적**: 본 프로젝트에서 인지된 위험을 식별·평가·완화한다.

---

## 0. 위험 평가 매트릭스

- **발생 가능성**: 1(매우 낮음) ~ 5(매우 높음)
- **영향도**: 1(미미) ~ 5(심각 — 금전 손실, 보안 사고, 규제 이슈)
- **위험 점수** = 가능성 × 영향도
- **등급**:
  - 1~4: 낮음 (Low)
  - 5~9: 중간 (Medium)
  - 10~15: 높음 (High)
  - 16~25: 치명 (Critical)

---

## 1. 위험 등록 테이블

| ID | 카테고리 | 위험 | 영향 | 가능성 | 점수 | 등급 | 완화 전략 | 잔여 위험 | Owner |
|---|---|---|---|---|---|---|---|---|---|
| R-001 | 보안 | GPT/음성 에이전트가 브로커 API Secret을 알게 됨 | 5 | 1 | 5 | M | (a) Secret은 서버 vault에만, (b) 시스템 프롬프트에 명시적 금지 + 로그 모니터링, (c) `voice-readonly` 토큰 기본 | 1×1=1 | Backend |
| R-002 | 보안 | 실거래 자격증명이 `.env` 평문으로 노출 | 5 | 2 | 10 | H | QuantDinger 정책 그대로: `chmod 600`, UID `10001` 소유, read-only 마운트 (production overlay). API 키는 거래 권한만, 출금 권한 제거 | 5 | Backend |
| R-003 | 금융 | AI가 사용자 승인 없이 주문을 실행 | 5 | 3 | 15 | H | (a) Risk Engine 강제 통과, (b) 사용자 명시 승인 이벤트 필수, (c) `voice-live` 토큰은 PHASE 8 이후 별도 승인 시에만 발급 | 5 | Risk Engine |
| R-004 | 금융 | Risk Engine을 우회하여 직접 주문 실행 | 5 | 2 | 10 | H | (a) Execution Engine은 `decision.approved=true` 외에는 QuantDinger 호출 불가, (b) QuantDinger trusted-worker 경계가 이중 방어, (c) 정기적 침투 테스트 | 4 | Architecture |
| R-005 | 금융 | 동일 주문이 중복 실행됨 (네트워크 재시도 등) | 4 | 3 | 12 | H | (a) `request_id` 강제, (b) Risk Engine 인덱스 기반 dedup, (c) QuantDinger 측 멱등 키 | 4 | Risk Engine |
| R-006 | 금융 | 시장 데이터가 오래되어 손실 주문 발생 | 4 | 3 | 12 | H | (a) Risk Engine `market_data_age_ms` 검사, (b) PHASE 9 자동매매 조건에 시장 데이터 정상 명시 | 4 | Risk Engine |
| R-007 | 금융 | 일일 손실 한도 미준수로 누적 손실 | 4 | 2 | 8 | M | (a) 일일 손실 집계 + 강제 정지, (b) Kill Switch 자동 트리거 | 4 | Risk Engine |
| R-008 | 금융 | 허용되지 않은 종목 매매 (사용자 의도와 다름) | 4 | 2 | 8 | M | (a) 종목 allowlist, (b) 주문 확정 시 음성 재확인, (c) "이 전략은 다시 제안하지 마" 같은 피드백 저장 | 2 | Strategy |
| R-009 | 금융 | 브로커 API 장애 시 주문 실패/부분 체결 | 3 | 3 | 9 | M | (a) Health check 게이트, (b) 주문 상태 추적 + QuantDinger 대조, (c) 재시도 정책(신중하게) | 3 | Execution |
| R-010 | 운영 | 기존 Ubuntu 서버의 다른 서비스에 영향 | 4 | 2 | 8 | M | (a) 독립 디렉터리/독립 컨테이너 스택, (b) QuantDinger가 기존 점유 포트(5000/5432/6379/29092) 재사용 안 함, (c) 도커 네트워크 분리 | 2 | DevOps |
| R-011 | 운영 | LiveKit 세션이 불안정하여 음성 끊김 | 3 | 3 | 9 | M | (a) 텍스트 폴백 동시 제공, (b) 재연결 자동화, (c) LiveKit token TTL 관리 | 3 | Voice Agent |
| R-012 | UX | 한국어 음성 인식 정확도 부족 (숫자/티커) | 3 | 4 | 12 | H | (a) STT 후보 결과 재확인, (b) 주문/주요 액션은 화면 확인 병행, (c) 티커는 알파벳 발음 학습 | 4 | Voice Agent |
| R-013 | UX | TTS 발음이 부자연스러움 | 2 | 3 | 6 | M | 한국어 음성 ID 후보 비교 + 사용자 설정 옵션화 | 2 | Voice Agent |
| R-014 | 보안 | LiveKit JWT가 스마트폰 외부로 유출 | 4 | 2 | 8 | M | (a) 토큰 TTL 짧게, (b) 사용자/디바이스 바인딩, (c) 발급 서버는 화이트리스트 | 4 | Auth |
| R-015 | 보안 | Prompt injection으로 시스템 정책 우회 | 4 | 3 | 12 | H | (a) 시스템 프롬프트는 도구 호출 정책 명시, (b) 주문성 도구는 Risk Engine이 재검증, (c) 이상 패턴 로그 + 차단 | 6 | Voice Agent |
| R-016 | 금융 | 백테스트 결과를 미래 수익 보장으로 오해 | 3 | 4 | 12 | H | (a) 결과 보고 시 명시 안내 음성 + 화면, (b) UI disclaimer, (c) 모의매매 강제 경과 | 3 | UX |
| R-017 | 운영 | .env 시크릿 백업 없이 손실 | 4 | 2 | 8 | M | QuantDinger 권장 백업 절차 + 외부 vault 동기화 | 4 | DevOps |
| R-018 | 규제 | 미국 주식 실거래에 대한 규정/세무 미준수 | 5 | 2 | 10 | H | (a) 실거래는 별도 승인 시에만, (b) 사용자에게 책임 명시 안내, (c) PHASE 8 진입 전 사용자가 세무/법률 검토했음을 확인 | 5 | Compliance |
| R-019 | 운영 | QuantDinger v5 변경/업데이트로 인터페이스 변경 | 3 | 3 | 9 | M | (a) `quantdinger-mcp`가 안정 래퍼 역할, (b) 버전 핀 고정, (c) 업그레이드 전 통합 테스트 | 3 | Architecture |
| R-020 | 운영 | LiveKit Agents 변경/업데이트로 인터페이스 변경 | 3 | 3 | 9 | M | (a) 버전 핀 고정, (b) 업그레이드 전 회귀 테스트, (c) 한국어 음성 ID 변경 모니터링 | 3 | Architecture |
| R-021 | 운영 | QuantDinger 백엔드 OpenAPI가 의도 없이 변경됨 | 3 | 2 | 6 | M | (a) OpenAPI 스냅샷 저장, (b) 통합 테스트로 자동 감지 | 2 | Architecture |
| R-022 | 금융 | 모의매매 결과를 실거래로 오해 | 3 | 3 | 9 | M | (a) UI 모드 표기, (b) 음성 알림 모드 명시, (c) 실거래 토큰 별도 | 3 | UX |
| R-023 | 보안 | Kill Switch가 우회되어 실행됨 | 5 | 1 | 5 | M | (a) in-memory flag + DB 이중, (b) Risk Engine이 매 평가마다 확인, (c) 정기 drills | 2 | Risk Engine |
| R-024 | 데이터 | Personal Memory가 사용자 동의 없이 외부 유출 | 4 | 1 | 4 | L | (a) 로컬 PostgreSQL only, (b) 백업 암호화, (c) 사용자 삭제 요청 즉시 반영 | 1 | Privacy |

---

## 2. 등급별 요약

| 등급 | 개수 | 우선 대응 |
|---|---|---|
| Critical | 0 | — |
| High | 7 | R-003, R-005, R-006, R-012, R-015, R-016, R-018 |
| Medium | 12 | R-001, R-007, R-008, R-009, R-010, R-011, R-013, R-014, R-017, R-019, R-020, R-022, R-023 |
| Low | 1 | R-024 |

→ 본 PHASE 0 단계에서 **High 위험 7개 모두에 대해 기본 완화 전략이 정의**되어 있다. PHASE별 진입 시 다시 검토한다.

---

## 3. 실거래 활성화 전 필수 점검 (PHASE 8 게이트)

다음이 **모두** 충족되어야 PHASE 8 (제한적 실거래)에 진입할 수 있다.

1. R-003, R-005, R-006, R-015 완화책이 코드 + 테스트로 검증됨
2. Kill Switch dry-run 성공
3. 모의매매에서 동일 전략이 최소 30일간 무결절 작동
4. 백업/복구 절차 실측 성공
5. 사용자 본인이 세무/법률 검토를 완료했음을 명시 확인
6. `voice-live` 토큰 발급을 사용자 본인이 음성/Dashboard에서 명시 승인
7. 실거래 한도(일 최대 주문 금액, 허용 종목 수, 일일 손실 한도) 사전 합의

---

## 4. 정기 점검 일정

| 주기 | 활동 |
|---|---|
| 매주 | High 위험 항목 상태 점검, 새 위험 식별 |
| 매월 | OpenAPI/플러그인 버전 드리프트 확인, 백업 복구 dry-run |
| 분기 | 종합 위험 재평가, 사용자 정책 재확인 |
| 즉각 | 사고 발생 시 사후 검토, 등록부 갱신 |

---

**문서 종료 / PHASE 0 / docs/risk-register.md**
