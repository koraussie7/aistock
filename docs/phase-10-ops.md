# PHASE 10 — 안정화, 보안 강화 및 운영 자동화

**문서 버전**: V1.2 / PHASE 10
**작성일**: 2026-12-03
**상태**: 완료 — 서버에 배포·실행 검증

---

## 1. 목표 (명세 §6 PHASE 10)

> - 서비스 모니터링, 자동 재시작, 백업/복구
> - API 키 암호화, 최소 권한, 감사 로그
> - 아침 시장 요약, 일일 거래 결과 보고, 전략 성과 보고

---

## 2. 현재 서버 상태 (실측)

| 항목 | 값 |
|---|---|
| 디스크 | **86% 사용** (17GB 여유) → 헬스체크가 **경고** |
| 서비스 | `stock-agent-api`, `stock-risk-engine` 모두 active |
| 재시작 정책 | `Restart=always`, 5초 |
| 기존 모니터링 | Prometheus/Grafana **없음** |
| 기존 cron | 10개 이상 (건드리지 않고 `/etc/cron.d/stock-agent-ops` 추가) |

---

## 3. 구현

### 3.1 종합 헬스체크 (`ops/health.py`)

단순 ping 이 아니라 6개 축을 점검한다.

| 점검 | 기준 | 상태 |
|---|---|---|
| API 응답 | HTTP 200 | crit |
| Risk Engine 응답 | HTTP 200 | crit |
| Kill Switch | 활성 여부 | warn (장애 아님) |
| DB 무결성 | `PRAGMA integrity_check` | crit |
| 디스크 | 85% warn / 95% crit | warn/crit |
| 시크릿 권한 | `.env` 가 600 | crit |

종료 코드 0/1/2 → cron·모니터링이 바로 소비 가능.

**실제 동작 확인**: 서버에서 실행해 디스크 86% 경고를 실제로 잡아냈다.

### 3.2 시크릿 암호화 (`ops/crypto.py`)

- Fernet(AES-128-CBC + HMAC) 대칭 암호화
- 민감 키만 선별 암호화 (`api_key`, `secret_key`, `password`, `token` …)
- **복호화 실패 시 원문을 예외에 노출하지 않음**
- `mask()` / `redact()` 로 로그 안전화
- 키 로테이션 (`reencrypt`)
- 파일 저장 시 자동 `600`, 읽을 때 권한 검사

### 3.3 백업/복구 (`ops/backup.py`)

| 기능 | 방식 |
|---|---|
| DB 백업 | SQLite **온라인 백업 API** (WAL 안전) |
| 무결성 | sha256 + 매니페스트 |
| 권한 | 아카이브 `600`, 작업 디렉터리 `700` |
| 복구 | `--confirm` 필수 + **검증된 백업만** |
| 경로 탈출 | `extractall` 전 경로 검사 (Zip Slip 방지) |
| 디스크 부족 | 2GB 미만이면 **중단** (부분 백업 방지) |
| 회전 | 최근 N개 유지 |

**실제 서버 검증**:
```
✓ 백업 완료: backup-20261203-192057-372.tar.gz (risk_engine.db, 2.3 KB)
✓ 정상 (3개 항목)                       ← sha256 검증
✓ 복구 완료
테이블: ['risk_decisions', 'daily_totals', 'kill_switch',
        'symbol_allowlist', 'risk_limits']
감사 기록: 2 건
```

### 3.4 감사 로그 (`ops/audit.py`)

- Risk Engine DB(`risk_decisions`) + 실거래 토큰 JSONL 통합 조회
- 요약: 승인/거절 건수, 주요 거절 사유 Top N
- CSV 내보내기

### 3.5 일일/주간 보고 (`ops/report.py`)

두 형태 동시 생성:
1. **음성용 한국어 문장** (TTS 로 읽기 좋게)
2. **마크다운** (기록/대시보드)

예시 (실제 생성):
> 2026-12-03 보고입니다. 시스템은 정상입니다. 오늘 주문 검사는 2건이었고,
> 승인 1건, 거절 1건입니다. 실현 손익은 13달러 손실입니다.
> 가장 많았던 거절 사유는 GME 은(는) 허용 종목이 아닙니다 입니다.
> 이 보고는 투자 조언이 아닙니다.

### 3.6 운영 CLI (`ops/cli.py`)

```bash
python -m ops.cli health              # 헬스체크 (exit 0/1/2)
python -m ops.cli report --voice      # 일일 보고 (음성용)
python -m ops.cli backup --keep 7     # 백업
python -m ops.cli verify <archive>    # 검증
python -m ops.cli restore <archive> --dest X --confirm
python -m ops.cli audit --limit 50    # 감사 로그
python -m ops.cli seal-env            # 시크릿 암호화 저장
```

---

## 4. 자동화 구성 (서버 `/etc/cron.d/stock-agent-ops`)

```
*/10 * * * *   헬스체크 → 실패 시 journal 기록
10 3 * * *     백업 (7개 보관)
30 8 * * *     일일 보고 (음성 문장)
0 9 * * 1      주간 감사 CSV
```

기존 cron 과 **분리된 파일**로 추가했다 (기존 작업 무영향).

추가: `/etc/logrotate.d/stock-agent` — 보고서/백업 로그 주간 회전, 4개 보관.

---

## 5. 장애 대응

`docs/runbook.md` 에 다음을 정리했다.
- 서비스 사망 / 디스크 부족 / DB 손상 / Kill Switch 조작
- 백업 복구 절차 (실측 검증)
- 배포 절차 + **배포 후 헬스체크 필수**
- 장애 시나리오별 대응표

---

## 6. 테스트

```
36 passed (PHASE 10)
```

| 영역 | 테스트 수 | 핵심 |
|---|---|---|
| 시크릿 암호화 | 10 | 원문 노출 금지, 권한 검사, 로테이션 |
| 백업/복구 | 12 | 체크섬, confirm 필수, **이름 충돌 방지** |
| 헬스체크 | 5 | 권한/디스크/DB 무결성 |
| 감사/보고 | 9 | 집계, CSV, 한국어 문장 |

---

## 7. 작업 중 발견하고 고친 버그

**백업 파일명 충돌**: 초 단위 타임스탬프만 써서 1초 내 여러 번 실행하면
기존 백업을 덮어썼다. 밀리초 + 중복 시 접미사로 해결.
→ 테스트: `test_backups_do_not_collide` (4회 연속 → 4개 고유 파일)

---

## 8. 현재 운영 한계 (정직하게)

| 항목 | 상태 |
|---|---|
| 모의매매/실거래 | ❌ 서버에 QuantDinger 미설치 |
| AI 대화 | ❌ `OPENAI_API_KEY` 미설정 |
| 음성 | ❌ LiveKit 키 미설정 |
| Prometheus/Grafana | ❌ 미구축 (cron 헬스체크로 대체) |
| 원격 알림 (푸시/메일) | ❌ 미구축 (journal 기반) |
| 오프사이트 백업 | ❌ 서버 로컬만 |
| 디스크 | ⚠️ **86%** — 정리 필요 |

---

## 9. 권장 후속 작업

1. **디스크 정리** — 86% 는 백업/로그 증가 시 위험
2. **오프사이트 백업** — S3/R2 등 외부 저장소
3. **원격 알림** — 헬스체크 실패 시 텔레그램/메일
4. **Prometheus exporter** — `/metrics` 노출 후 Grafana 대시보드

---

**문서 종료 / PHASE 10 / docs/phase-10-ops.md**
