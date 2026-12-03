# 운영 매뉴얼 (Runbook) — AI Trading Agent V1.2

**문서 버전**: V1.2 / PHASE 10
**대상 서버**: `185.55.240.110` (`ssh 110`)
**최종 검증**: 2026-12-03

---

## 1. 서비스 지도

| 서비스 | 포트 | 용도 | 재시작 정책 |
|---|---|---|---|
| `stock-agent-api` | 127.0.0.1:8000 | 채팅/모의매매 API | `Restart=always` 5s |
| `stock-risk-engine` | 127.0.0.1:8100 | 독립 Risk Engine | `Restart=always` 5s |
| nginx (7681) | 127.0.0.1:7681 | 정적 UI + `/api` 프록시 | nginx master |
| Charon (Caddy) | :443 | 도메인 라우팅 | docker restart |
| Cloudflare | 외부 | DNS/프록시 | — |

```
사용자 → Cloudflare → Charon(Caddy) → nginx:7681 ─┬─ /      → /var/www/stock.golive.wiki
                                                └─ /api/  → 127.0.0.1:8000
```

---

## 2. 일상 점검 (매일)

```bash
# 종합 헬스체크 (exit 0 정상 / 1 경고 / 2 심각)
ssh 110 'cd /opt/stock-agent && sudo -u stockagent PYTHONPATH=/opt/stock-agent \
  .venv/bin/python -m ops.cli health'

# 서비스 상태
ssh 110 'systemctl status stock-agent-api stock-risk-engine --no-pager | head -20'

# 일일 보고
ssh 110 'cd /opt/stock-agent && sudo -u stockagent PYTHONPATH=/opt/stock-agent \
  .venv/bin/python -m ops.cli report'
```

### 자동 점검 (이미 구성됨)

| 시각 | 작업 | 로그 |
|---|---|---|
| 10분마다 | 헬스체크 | `logger -t stock-agent` (journal) |
| 03:10 | 백업 (7개 보관) | `backups/backup.log` |
| 08:30 | 일일 보고 | `reports/daily.log` |
| 월 09:00 | 감사 CSV 내보내기 | `reports/audit.log` |

```bash
# cron 결과 확인
ssh 110 'journalctl -t stock-agent --since "1 hour ago" | tail -20'
ssh 110 'tail -20 /opt/stock-agent/backups/backup.log'
```

---

## 3. 장애 대응

### 3.1 서비스가 죽었을 때

```bash
ssh 110 'systemctl status stock-agent-api --no-pager -l | tail -20'
ssh 110 'journalctl -u stock-agent-api -n 100 --no-pager'
ssh 110 'systemctl restart stock-agent-api'
```

`Restart=always` 로 5초 내 자동 재기동되지만, 반복 실패하면 `NRestarts` 가 증가한다.

```bash
ssh 110 'systemctl show stock-agent-api -p NRestarts'
```

`NRestarts` 가 계속 증가하면 → 로그 확인 → 설정/코드 문제.

### 3.2 디스크 부족

현재 **86% 사용** (17GB 여유). 85% 초과 시 헬스체크가 **경고**를 낸다.

```bash
ssh 110 'df -h /'
ssh 110 'du -sh /opt/* /var/lib/docker 2>/dev/null | sort -rh | head -10'
ssh 110 'docker system df'          # 이미지/볼륨 정리 후보
ssh 110 'ls -la /opt/stock-agent/backups/'   # 오래된 백업 확인
```

**백업은 디스크 여유 2GB 미만이면 중단된다** (부분 백업 방지).

### 3.3 DB 손상

```bash
# 무결성 확인 (헬스체크에도 포함)
ssh 110 'sqlite3 /opt/stock-agent/risk-engine/risk_engine.db "PRAGMA integrity_check;"'
```

손상 시 → §4 복구.

### 3.4 긴급 정지 (Kill Switch)

```bash
TOK=$(ssh 110 'grep RISK_ENGINE_TOKEN /etc/systemd/system/stock-risk-engine.service | cut -d= -f2')

# 발동
ssh 110 "curl -s -X POST -H 'X-Risk-Token: $TOK' -H 'Content-Type: application/json' \
  -d '{\"active\":true,\"reason\":\"manual\"}' http://127.0.0.1:8100/kill-switch"

# 상태
ssh 110 "curl -s -H 'X-Risk-Token: $TOK' http://127.0.0.1:8100/kill-switch"

# 해제
ssh 110 "curl -s -X POST -H 'X-Risk-Token: $TOK' -H 'Content-Type: application/json' \
  -d '{\"active\":false}' http://127.0.0.1:8100/kill-switch"
```

> Kill Switch 는 DB에 저장되므로 **재시작해도 유지**된다.

---

## 4. 백업 / 복구

### 4.1 수동 백업

```bash
ssh 110 'cd /opt/stock-agent && sudo -u stockagent PYTHONPATH=/opt/stock-agent \
  .venv/bin/python -m ops.cli backup --dest /opt/stock-agent/backups --keep 7'
```

### 4.2 검증

```bash
ssh 110 'cd /opt/stock-agent && ls backups/'
ssh 110 'cd /opt/stock-agent && sudo -u stockagent PYTHONPATH=/opt/stock-agent \
  .venv/bin/python -m ops.cli verify backups/<파일>.tar.gz'
```

### 4.3 복구 (실측 검증 완료)

```bash
# 1) 서비스 중지
ssh 110 'systemctl stop stock-risk-engine stock-agent-api'

# 2) 현재 DB 보존 (안전)
ssh 110 'cp /opt/stock-agent/risk-engine/risk_engine.db \
         /opt/stock-agent/risk-engine/risk_engine.db.pre-restore'

# 3) 복구
ssh 110 'cd /opt/stock-agent && sudo -u stockagent PYTHONPATH=/opt/stock-agent \
  .venv/bin/python -m ops.cli restore backups/<파일>.tar.gz \
  --dest /opt/stock-agent/restored --confirm'

# 4) DB 교체 후 권한 복원
ssh 110 'cp /opt/stock-agent/restored/backup-*/risk_engine.db \
         /opt/stock-agent/risk-engine/risk_engine.db'
ssh 110 'chown stockagent:stockagent /opt/stock-agent/risk-engine/risk_engine.db'
ssh 110 'chmod 600 /opt/stock-agent/risk-engine/risk_engine.db'

# 5) 서비스 재시작 + 검증
ssh 110 'systemctl start stock-risk-engine stock-agent-api'
ssh 110 'curl -s http://127.0.0.1:8100/health'
```

**복구는 `--confirm` 없이는 실행되지 않으며, 검증되지 않은 백업은 거부된다.**

---

## 5. 보안 운영

### 5.1 시크릿 관리

```bash
# 현재 권한 점검 (헬스체크에 포함: 600 아니면 CRIT)
ssh 110 'ls -la /opt/stock-agent/.env'

# 민감 환경변수 암호화 저장
ssh 110 'cd /opt/stock-agent && SECRET_MASTER_KEY=<32자+> \
  .venv/bin/python -m ops.cli seal-env --out /opt/stock-agent/secrets.enc.json'
```

**규칙**
- `.env` 는 반드시 `600`, 소유자 `stockagent`
- `CREDENTIAL_ENCRYPTION_KEY`, `SECRET_MASTER_KEY`, `LIVE_TOKEN_SIGNING_KEY` 는 **고유값**
- 브로커 키는 QuantDinger DB 에 암호화 저장 (AI 프로세스 전달 금지)

### 5.2 감사 로그

```bash
# 최근 기록
ssh 110 'cd /opt/stock-agent && sudo -u stockagent PYTHONPATH=/opt/stock-agent \
  .venv/bin/python -m ops.cli audit --limit 50'

# CSV 내보내기
ssh 110 'cd /opt/stock-agent && sudo -u stockagent PYTHONPATH=/opt/stock-agent \
  .venv/bin/python -m ops.cli audit --limit 1000 --csv /tmp/audit.csv'
```

---

## 6. 배포

### 6.1 UI

```bash
rsync -avz --delete \
  /Users/brianyeon/CodeGPT/autotrading/dashboard/web/stock/ \
  110:/var/www/stock.golive.wiki/
```

### 6.2 백엔드

```bash
rsync -avz --exclude '.venv' --exclude '__pycache__' \
  /Users/brianyeon/CodeGPT/autotrading/voice-agent/ 110:/opt/stock-agent/voice-agent/
rsync -avz --exclude '__pycache__' \
  /Users/brianyeon/CodeGPT/autotrading/risk-engine/ 110:/opt/stock-agent/risk-engine/
rsync -avz --exclude '__pycache__' \
  /Users/brianyeon/CodeGPT/autotrading/ops/ 110:/opt/stock-agent/ops/

ssh 110 'systemctl restart stock-agent-api stock-risk-engine'
ssh 110 'curl -s http://127.0.0.1:8000/health && curl -s http://127.0.0.1:8100/health'
```

> 배포 후 **반드시 헬스체크로 검증**한다. 배포가 성공했다고 가정하지 않는다.

---

## 7. 장애 시나리오별 대응표

| 증상 | 확인 | 조치 |
|---|---|---|
| 502 Bad Gateway | `curl 127.0.0.1:8000/health` | API 재시작 |
| 로그인 창이 계속 뜸 | `/etc/nginx/.htpasswd-stock` | `htpasswd -b` 로 재설정 |
| 주문이 모두 거부됨 | `ops.cli audit` | 거절 사유 확인 |
| 헬스체크 crit | `ops.cli health` JSON | `failed` 항목 조치 |
| 디스크 85%+ | `du -sh /opt/*` | 백업 정리 / docker prune |
| 서비스 반복 재시작 | `journalctl -u <svc> -n 100` | 로그 원인 제거 |

---

## 8. 현재 운영 한계 (정직하게)

| 항목 | 상태 |
|---|---|
| 모의매매/실거래 | **비활성** (`QUANTDINGER_ENABLED=false`, 서버에 QuantDinger 미설치) |
| AI 대화 | **비활성** (`OPENAI_API_KEY` 미설정) |
| 음성 | **비활성** (LiveKit 키 미설정) |
| 외부 모니터링 (Prometheus) | 미구축 — cron 헬스체크로 대체 |
| 원격 알림 (푸시/메일) | 미구축 — journal 기반 |
| 오프사이트 백업 | 미구축 — 서버 로컬만 |

> 위 항목들은 기능이 준비되어 있으나 **자격증명/인프라가 없어 꺼져 있는 상태**다.

---

**문서 종료 / PHASE 10 / docs/runbook.md**
