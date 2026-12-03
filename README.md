# AI Trading Agent V1.2

개인 전용 AI 음성 트레이딩 플랫폼 — QuantDinger + LiveKit Agents 통합

**프로젝트 버전**: AI Trading Agent V1.2
**현재 단계**: PHASE 10 (안정화·보안·운영 자동화) — **PHASE 0~10 전체 완료**
**운영 URL**: https://stock.golive.wiki (Basic Auth)
**실거래**: 별도 승인 및 위험관리 검증 이전까지 비활성화

---

## 디렉터리 구조

```
autotrading/
├── README.md                 (본 문서)
├── .env.example              환경 변수 템플릿
├── .gitignore
├── docs/
│   ├── phase-0-audit.md
│   ├── reuse-vs-build.md
│   ├── integration-contract.md
│   ├── risk-register.md
│   ├── implementation-roadmap.md
│   ├── phase-1-voice.md      PHASE 1 구현/검증 기록
│   ├── phase-2-mcp.md        PHASE 2 구현/검증 기록
│   ├── phase-3-strategy.md   PHASE 3 구현/검증 기록
│   ├── phase-4-paper.md      PHASE 4 구현/검증 기록
│   ├── phase-5-risk-engine.md PHASE 5 구현/검증 기록
│   ├── phase-6-broker.md     PHASE 6 구현/검증 기록
│   ├── phase-7-execution.md  PHASE 7 구현/검증 기록
│   ├── phase-8-live.md       PHASE 8 구현/검증 기록
│   ├── phase-9-auto.md       PHASE 9 구현/검증 기록
│   ├── phase-10-ops.md       PHASE 10 구현/검증 기록
│   └── runbook.md            운영 매뉴얼
├── voice-agent/              ✅ PHASE 1 구현됨
│   ├── agent.py              LiveKit 음성 에이전트
│   ├── chat_server.py        텍스트 채팅 폴백
│   ├── token_server.py       LiveKit JWT 발급
│   ├── kill_switch.py        한국어 긴급 정지 감지
│   ├── instructions/ko.md    한국어 시스템 지시문
│   └── pyproject.toml
├── config/
│   ├── settings.py           공통 설정 로더
│   └── agent-tokens.yaml     4종 Agent Token 정책
├── dashboard/web/            ✅ test-client.html (H5)
├── docker/                   ✅ compose + Dockerfile.agent / Dockerfile.mcp
├── ops/                      ✅ PHASE 10 — health, crypto, backup, audit, report, cli
├── tests/
│   ├── voice/                ✅ kill switch 테스트 (22)
│   ├── mcp/                  ✅ 조회 scope 테스트 (11)
│   ├── strategy/             ✅ 전략/승인 테스트 (50)
│   ├── paper/                ✅ 모의매매/안전검사 테스트 (44)
│   ├── risk/                 ✅ Risk Engine 테스트 (31)
│   ├── brokers/              ✅ 브로커 연결 테스트 (22)
│   ├── execution/            ✅ 실행/체결대조 테스트 (36)
│   ├── live/                 ✅ 실거래 안전장치 테스트 (45)
│   ├── auto/                 ✅ 자동매매 7조건 테스트 (37)
│   └── ops/                  ✅ 운영 자동화 테스트 (36)
├── strategy-agent/           ✅ PHASE 3 — gateway/workflow/voice_flow/factory
├── strategy_agent/           ✅ 위 디렉터리의 파이썬 패키지 별칭
├── paper_trading/            ✅ PHASE 4 — guards/ledger/flow/factory
├── integrations/
│   ├── quantdinger/          ✅ PHASE 2 — client.py, probe.py
│   └── brokers/              ✅ PHASE 6 — alpaca.py, admin.py, cli.py
├── risk-engine/              ✅ PHASE 5 — checks/ engine.py server.py schema.sql
├── execution/                ✅ PHASE 7~9 — engine.py, broker.py, reconcile.py, live/, auto/
├── personal-memory/          (PHASE 1~) 사용자 선호/전략 이력
└── notifications/            (PHASE 1~) 푸시/웹푸시/음성 알림
```

---

## 핵심 원칙

1. 기존 오픈소스(QuantDinger, LiveKit Agents, `quantdinger-mcp`)를 최대한 재사용한다.
2. 실제 소스/API를 확인한 후 개발한다.
3. 문서상 기능과 실제 작동이 확인된 기능을 구분한다.
4. GPT와 실제 주문 권한을 분리한다.
5. 모든 신규 전략은 백테스트와 모의매매를 우선한다.
6. 실거래는 별도 승인 전까지 비활성화한다.
7. 사용자는 스마트폰 음성 인터페이스를 기본으로 사용한다.
8. 기존 Ubuntu 서버의 서비스에 영향을 주지 않는다.
9. **모든 주문성 행위는 독립 Risk Engine을 반드시 통과한다.** *(V1.2 핵심)*
10. **Agent Token은 용도별로 분리하여 최소 권한 원칙을 적용한다.** *(V1.2 핵심)*

---

## PHASE 진행 상태

- [x] PHASE 0 — 기존 환경 및 소스 코드 분석
- [x] PHASE 1 — LiveKit 음성 대화 구축 (코드 완료 / API 키 실측 대기)
- [x] PHASE 2 — QuantDinger MCP 조회 전용 연결 (실제 시세 조회 검증)
- [x] PHASE 3 — AI 전략 생성 및 백테스트 (실제 백테스트 실행 검증)
- [x] PHASE 4 — Paper Trading 모의매매 (실제 모의 주문 체결 검증)
- [x] PHASE 5 — 독립 Risk Engine 구축 (12개 검사 + HTTP 서비스)
- [x] PHASE 6 — 브로커 테스트 환경 연결 (Alpaca Paper)
- [x] PHASE 7 — 주문 실행 및 체결 검증 (paper 실행 경로)
- [x] PHASE 8 — 제한적 실거래 (안전장치 완료 / 기본 차단)
- [x] PHASE 9 — 제한적 자동매매 및 지속 모니터링 (7조건 게이트)
- [x] PHASE 10 — 안정화, 보안 강화 및 운영 자동화

---

## PHASE 1 즉시 실행

```bash
cd voice-agent
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -e . pytest pytest-asyncio httpx
.venv/bin/python -m pytest ../tests -v        # 22 passed
.venv/bin/python chat_server.py               # 텍스트 폴백
```

자세한 방법: `voice-agent/README.md`, 검증 기록: `docs/phase-1-voice.md`

---

## PHASE 0 사용자 승인 필요 항목

진행 전 다음 정보를 사용자로부터 받아 본 문서 및 `docs/phase-0-audit.md` §4의 필드를 채워야 한다.

- [ ] Ubuntu 서버 SSH 접속 정보 (호스트, 포트, 키 경로)
- [ ] Ubuntu 서버 환경 점검 출력
- [ ] LiveKit Cloud 사용 vs self-host 결정
- [ ] GPT API 키 보유/발급 방식
- [ ] 한국어 STT/TTS 기본 제공자 1차 선택 (Deepgram+Cartesia vs OpenAI Realtime vs 조합)
- [ ] QuantDinger 설치 이력 유무
- [ ] Alpaca / IBKR 브로커 사용 계획

---

**PHASE 0 사용자 승인 전에는 코드 수정 및 실거래를 진행하지 않는다.**
