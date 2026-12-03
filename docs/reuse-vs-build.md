# 재사용 vs 신규 구축 — reuse-vs-build

**문서 버전**: V1.2 / PHASE 0
**작성일**: 2026-12-03
**목적**: 모든 기능 단위에 대해 "기존 OSS를 그대로 쓰는가 / 일부 감싸는가 / 새로 만드는가"를 결정한다.

---

## 0. 결정 원칙

1. **QuantDinger와 LiveKit의 공식 인터페이스가 이미 제공하는 기능은 그대로 쓴다.**
2. **신뢰 경계에 위치하는 컴포넌트(Risk Engine, Token 정책, Kill Switch)는 새로 만들어야 한다.**
3. **QuantDinger가 의도적으로 차단한 영역(예: MCP에서의 live trading)은 우회하지 않고 별도 채널(REST + 명시적 T 토큰)로 처리한다.**

각 항목의 신뢰도 라벨은 `phase-0-audit.md`와 동일한 규칙을 따른다.

---

## 1. 기능 단위별 결정 매트릭스

### 1.1 음성 입출력 파이프라인

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| WebRTC 음성 스트림 수신 (스마트폰 ↔ 서버) | **REUSE** — LiveKit Agents / LiveKit Server | ✅ VERIFIED — LiveKit Agents가 기본 제공 |
| 한국어 STT | **REUSE** — Deepgram `nova-3` `language="multi"` (1차), 또는 OpenAI Whisper | 📄 DOCS — LiveKit Agents가 Deepgram/OpenAI 플러그인 제공 |
| 한국어 TTS | **REUSE** — Cartesia `sonic-3` 한국어 음성 (1차), 또는 OpenAI TTS | 📄 DOCS — LiveKit Agents가 Cartesia/OpenAI 플러그인 제공 |
| 시맨틱 턴 디텍션 | **REUSE** — LiveKit 내장 모델 | ✅ VERIFIED — README에 명시 |
| Barge-in | **REUSE** — LiveKit `AgentSession` 기본 동작 (VAD 필요) | ✅ VERIFIED |

### 1.2 대화 및 추론

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| LLM 호출 (한국어 대화/분석/전략 생성) | **REUSE** — OpenAI GPT (또는 호환 endpoint) | ✅ VERIFIED — LiveKit Agents `openai` 플러그인 |
| GPT-Realtime (오디오 직접 처리) | **선택적 REUSE** — `openai.realtime.GPTLiveModel` | 📄 DOCS — 정확 단어 스크립트가 필요한 곳엔 STT-LLM-TTS 권장 |
| 한국어 시스템 프롬프트 / 페르소나 | **BUILD (경량)** — 우리 도메인 전용 instruction | V1.2 신규 — 트레이딩 도메인 전용 톤 |
| 멀티 에이전트 핸드오프 | **REUSE** — LiveKit `Agent` 클래스 확장 | 📄 DOCS — README에 multi-agent handoff 예제 |
| Kill Switch 우선 처리 | **BUILD (신규)** — 일반 대화 흐름을 우회하는 최우선 분기 | V1.2 신규 — LiveKit 기본 기능에 없음 |

### 1.3 QuantDinger 통합

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| 시장 가격 / 종목 조회 | **REUSE via MCP** — `quantdinger-mcp` | ✅ VERIFIED — 공식 MCP 서버 |
| 전략 목록 / 백테스트 실행 | **REUSE via MCP** — `quantdinger-mcp` | ✅ VERIFIED — `quick-trade` 외 도구 노출 |
| 모의매매 (paper) | **REUSE via MCP** — `quantdinger-mcp` (단, `paper_only` 강제) | ✅ VERIFIED |
| Factor Lab / Strategy Evolution | **REUSE via MCP** — `submit_ai_optimize` (단, `confirm_llm_usage=true` 필요) | ✅ VERIFIED |
| **실거래 주문 (live trade)** | **REST 직접 호출 + 명시적 `T` 토큰** — MCP 사용 금지 | ✅ VERIFIED — `quantdinger-mcp`가 `quick-trade/*`를 의도적으로 미노출 |
| Credential 보호 | **REUSE** — MCP/Gateway가 credential 필드 redact | ✅ VERIFIED |
| 전략/지표 소스 검증 | **REUSE** — 512 KiB 캡 (Gateway + MCP 양쪽) | ✅ VERIFIED |

### 1.4 위험관리

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| Risk Engine 검사 12항목 | **BUILD (신규)** — 독립 서비스로 구현 | V1.2 핵심 — QuantDinger가 검사하는 항목과 별개로 이중 방어 |
| 주문별 request_id 발급 | **BUILD (신규)** | V1.2 신규 |
| 중복 주문 방지 (idempotency) | **BUILD (신규)** — 키 기반 dedup | V1.2 신규 |
| 종목별 허용 목록 | **BUILD (신규)** | V1.2 신규 |
| 일일 손실 제한 | **BUILD (신규)** | V1.2 신규 |
| 시장 데이터 신선도 검사 | **BUILD (신규)** — QuantDinger 시세 age 헤더 확인 | V1.2 신규 |
| 브로커 연결 상태 게이트 | **BUILD (신규)** | V1.2 신규 |
| Kill Switch | **BUILD (신규)** — `emergency_stop` QuantDinger 호출 + 자체 DB 기록 | V1.2 신규 |
| 감사 로그 | **BUILD (신규)** — Risk Engine 단계별 결정 기록 (PostgreSQL) | V1.2 신규 |

### 1.5 인증/권한

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| Agent Token 정책 (4종) | **BUILD (신규)** — voice-readonly / voice-strategy / voice-paper / voice-live | V1.2 신규 |
| Token 발급/회수 흐름 | **BUILD (신규)** — 어드민 승인 워크플로우 | V1.2 신규 |
| 모바일 클라이언트 LiveKit JWT 발급 | **BUILD (신규)** — 자체 토큰 서버 | V1.2 신규 — LiveKit 표준 패턴이지만 우리는 사용자 인증과 결합 필요 |
| 사용자 음성 인증 (생체인증 등) | **미정** — PHASE 1에서 결정 | ❓ REQUIRES INPUT |

### 1.6 데이터/메모리

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| 대화 세션 단기 메모리 | **REUSE** — LiveKit `chat_ctx` | ✅ VERIFIED |
| 사용자 선호/전략 이력 (Personal Memory) | **BUILD (신규)** — PostgreSQL 스키마 + ORM | V1.2 신규 |
| 시계열 시장 데이터 | **REUSE** — QuantDinger PostgreSQL | ✅ VERIFIED (QuantDinger 자체 사용) |
| 백테스트 결과 기록 | **REUSE** — QuantDinger PostgreSQL | ✅ VERIFIED |

### 1.7 알림

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| 음성 알림 (LiveKit 세션 안 TTS) | **REUSE** — LiveKit `session.say()` | ✅ VERIFIED |
| 모바일 푸시 (앱이 있을 경우) | **BUILD (신규)** — FCM/APNs 어댑터 | V1.2 신규 — 앱이 없는 단계에선 H5 웹푸시로 대체 가능 |
| 시스템/감사 로그 알림 | **BUILD (신규)** — Prometheus/Grafana 또는 webhook | V1.2 신규 |

### 1.8 운영

| 기능 단위 | 결정 | 근거 |
|---|---|---|
| Docker Compose 오버레이 | **BUILD (신규)** — QuantDinger Compose에 추가하지 않고 별도 스택 | ✅ VERIFIED — QuantDinger 정책: "기존 서비스에 영향 금지" |
| HTTPS / 도메인 | **기존 인프라 활용** — Ubuntu 서버의 기존 리버스 프록시/Caddy/Cloudflare | ❓ REQUIRES INPUT — 기존 설정 확인 필요 |
| 백업 | **기존 인프라 활용 또는 BUILD** — QuantDinger 백업 정책 따름 + 별도 볼륨 | V1.2 신규 결정 |

---

## 2. 우리가 만들 컴포넌트 목록 (요약)

신규 구축 대상을 디렉터리 구조와 매핑한다 (V1.2 §10 권장 디렉터리 기준):

| 디렉터리 | 책임 | 비고 |
|---|---|---|
| `voice-agent/` | LiveKit Agents 앱, 한국어 instruction, MCP 클라이언트 | 표준 패턴 + 한국어 톤 |
| `risk-engine/` | 독립 위험관리 서비스 | **V1.2 핵심 신규**, 모든 주문 경로가 반드시 통과 |
| `execution/` | 승인된 주문 실행 어댑터 (REST 또는 MCP) | Risk Engine 통과 후에만 호출 |
| `integrations/brokers/` | Alpaca Paper 등 브로커 어댑터 (PHASE 6) | QuantDinger 어댑터가 미지원일 때 대비 |
| `personal-memory/` | 사용자 선호/전략 이력 | PostgreSQL |
| `notifications/` | 푸시/웹푸시 어댑터 | |
| `dashboard/` | 전략/거래 현황 관리 UI (H5 또는 web) | |
| `docs/` | 본 문서들 | |
| `tests/` | 단위/통합/E2E | |

---

## 3. 우리가 만들지 **않을** 것 (명시적)

- QuantDinger 백엔드 자체를 다시 구현 ❌
- 브로커 API를 직접 다루는 일반 어댑터 (QuantDinger가 있는 경우 우선 활용) ❌
- WebRTC 미디어 서버 자체 ❌ (LiveKit 서버 활용)
- 한국어 STT 모델 자체 ❌ (Deepgram/OpenAI 활용)
- 한국어 TTS 모델 자체 ❌ (Cartesia/OpenAI 활용)
- MCP 프로토콜 자체의 구현 ❌ (공식 라이브러리 + `quantdinger-mcp` 활용)

---

## 4. 라이선스 / 정책 검토 사항

| 컴포넌트 | 라이선스 | 정책 영향 |
|---|---|---|
| QuantDinger | (저장소 LICENSE 확인 필요) | 본 PHASE 0에서는 미확인. PHASE 1 진입 시 LICENSE 파일 직접 확인 |
| `quantdinger-mcp` | **Apache-2.0** ✅ VERIFIED (PyPI 메타) | 사내 사용/수정/배포 허용 |
| LiveKit Agents | **Apache-2.0** ✅ VERIFIED | 사내 사용/수정/배포 허용 |
| Deepgram / Cartesia / OpenAI | 상용 API, 각 제공자 이용약관 적용 | 키 발급 시 약관 동의 |

→ QuantDinger LICENSE는 본 PHASE 0에서 메타로 확인되지 않았다. PHASE 1 작업 시작 시 GitHub `LICENSE` 파일을 직접 읽고 본 문서를 갱신한다.

---

**문서 종료 / PHASE 0 / docs/reuse-vs-build.md**
