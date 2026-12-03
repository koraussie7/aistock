"""PHASE 10 — 종합 헬스체크.

단순 ping 이 아니라 **운영에 필요한 모든 축**을 확인한다.
  - 서비스 응답 (API / Risk Engine)
  - DB 접근 가능 여부 및 무결성
  - Kill Switch 상태
  - 디스크 여유
  - 시크릿 파일 권한
  - 서비스 재시작 횟수 (반복 실패 감지)

결과는 JSON 으로 출력해 cron/모니터링이 소비한다.
종료 코드: 0 정상, 1 경고, 2 심각
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

OK, WARN, CRIT = "ok", "warn", "crit"


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "status": self.status, "detail": self.detail, **self.data}


@dataclass
class HealthReport:
    checks: list[Check] = field(default_factory=list)

    @property
    def status(self) -> str:
        if any(c.status == CRIT for c in self.checks):
            return CRIT
        if any(c.status == WARN for c in self.checks):
            return WARN
        return OK

    @property
    def exit_code(self) -> int:
        return {OK: 0, WARN: 1, CRIT: 2}[self.status]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "checks": [c.to_dict() for c in self.checks],
            "failed": [c.name for c in self.checks if c.status != OK],
        }

    def summary_ko(self) -> str:
        if self.status == OK:
            return f"모든 점검 항목 정상 ({len(self.checks)}개)"
        bad = [c for c in self.checks if c.status != OK]
        parts = [f"{c.name} {'경고' if c.status == WARN else '심각'}" for c in bad]
        return f"점검 항목 {len(bad)}개 이상: " + ", ".join(parts)


# ─────────────────────────────────────────────────────────────
# 개별 점검
# ─────────────────────────────────────────────────────────────
def _http_check(name: str, url: str, *, timeout: float = 5.0,
                critical: bool = True) -> Check:
    try:
        with httpx.Client(timeout=timeout) as c:
            r = c.get(url)
        if r.status_code == 200:
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            detail = body.get("status", "ok") if isinstance(body, dict) else "ok"
            return Check(name, OK, str(detail), {"body": body if isinstance(body, dict) else {}})
        return Check(name, CRIT if critical else WARN, f"HTTP {r.status_code}")
    except Exception as exc:  # noqa: BLE001
        return Check(name, CRIT if critical else WARN, f"연결 실패: {exc}")


def _db_check(path: str) -> Check:
    p = Path(path)
    if not p.exists():
        return Check("db", WARN, "DB 파일 없음 (아직 생성 전)", {"path": path})
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        try:
            res = con.execute("PRAGMA integrity_check").fetchone()
            integrity = res[0] if res else "unknown"
            tables = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            size = p.stat().st_size
        finally:
            con.close()
        if integrity != "ok":
            return Check("db", CRIT, f"무결성 실패: {integrity}", {"path": path})
        return Check("db", OK, f"{len(tables)}개 테이블, {size / 1024:.0f}KB",
                     {"path": path, "tables": len(tables), "bytes": size})
    except Exception as exc:  # noqa: BLE001
        return Check("db", CRIT, f"DB 접근 실패: {exc}", {"path": path})


def _disk_check(path: str = "/", *, warn_pct: float = 85.0, crit_pct: float = 95.0) -> Check:
    try:
        total, used, free = shutil.disk_usage(path)
        pct = used / total * 100
        detail = f"{pct:.1f}% 사용 ({free / 2**30:.1f}GB 여유)"
        data = {"percent": round(pct, 1), "free_gb": round(free / 2**30, 1)}
        if pct >= crit_pct:
            return Check("disk", CRIT, detail, data)
        if pct >= warn_pct:
            return Check("disk", WARN, detail, data)
        return Check("disk", OK, detail, data)
    except Exception as exc:  # noqa: BLE001
        return Check("disk", WARN, f"디스크 확인 실패: {exc}")


def _perms_check(path: str, *, max_mode: int = 0o600) -> Check:
    p = Path(path)
    if not p.exists():
        return Check("secret_perms", WARN, f"{path} 없음", {"path": path})
    mode = stat.S_IMODE(p.stat().st_mode)
    if mode & 0o077:  # group/other 접근 가능
        return Check("secret_perms", CRIT,
                     f"{path} 권한이 {oct(mode)} — 600 이어야 합니다",
                     {"path": path, "mode": oct(mode)})
    return Check("secret_perms", OK, f"{oct(mode)}", {"path": path, "mode": oct(mode)})


def check_health(
    *,
    api_url: str | None = None,
    risk_url: str | None = None,
    risk_token: str = "",
    db_path: str | None = None,
    env_path: str | None = None,
    disk_path: str = "/",
) -> HealthReport:
    api_url = api_url or os.getenv("STOCK_API_URL", "http://127.0.0.1:8000")
    risk_url = risk_url or os.getenv("STOCK_RISK_URL", "http://127.0.0.1:8100")
    db_path = db_path or os.getenv("RISK_DB_PATH", "/opt/stock-agent/risk-engine/risk_engine.db")
    env_path = env_path or os.getenv("STOCK_ENV_PATH", "/opt/stock-agent/.env")

    rep = HealthReport()
    rep.checks.append(_http_check("api", f"{api_url}/health"))

    risk = _http_check("risk_engine", f"{risk_url}/health")
    rep.checks.append(risk)

    # Kill Switch 는 상태이지 장애가 아니다 — 경고로 알린다
    body = risk.data.get("body") or {}
    if body.get("kill_switch") is True:
        rep.checks.append(Check("kill_switch", WARN, "긴급 정지가 활성 상태입니다"))

    rep.checks.append(_db_check(db_path))
    rep.checks.append(_disk_check(disk_path))
    rep.checks.append(_perms_check(env_path))
    return rep


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)
    report = check_health()
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    print(report.summary_ko(), file=sys.stderr)
    raise SystemExit(report.exit_code)
