"""PHASE 10 — 감사 로그 조회 및 내보내기.

명세 §9: "모든 주문과 전략 변경을 기록한다."

Risk Engine 은 SQLite(risk_decisions)에, 실거래 토큰은 JSONL 에 기록한다.
이 모듈은 둘을 통합 조회하고 안전하게 내보낸다.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass
class AuditEntry:
    ts: float
    source: str          # risk | live_token
    action: str
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.ts)),
            "source": self.source,
            "action": self.action,
            **self.detail,
        }


def read_risk_decisions(db_path: str | Path, *, limit: int = 200,
                        since: float | None = None) -> list[AuditEntry]:
    p = Path(db_path)
    if not p.exists():
        return []
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
    except sqlite3.Error:
        return []
    try:
        sql = "SELECT * FROM risk_decisions"
        params: list[Any] = []
        if since is not None:
            sql += " WHERE decided_at >= ?"
            params.append(since)
        sql += " ORDER BY decided_at DESC LIMIT ?"
        params.append(limit)
        rows = con.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()

    out: list[AuditEntry] = []
    for r in rows:
        d = dict(r)
        out.append(AuditEntry(
            ts=float(d.get("decided_at") or 0),
            source="risk",
            action="approved" if d.get("approved") else "denied",
            detail={
                "request_id": d.get("request_id"),
                "channel": d.get("channel"),
                "symbol": d.get("symbol"),
                "side": d.get("side"),
                "qty": d.get("qty"),
                "notional": d.get("estimated_notional"),
                "reasons": json.loads(d.get("reasons") or "[]"),
                "audit_id": d.get("audit_id"),
                "kill_switch": bool(d.get("kill_switch")),
            },
        ))
    return out


def read_live_tokens(path: str | Path, *, limit: int = 200) -> list[AuditEntry]:
    p = Path(path)
    if not p.exists():
        return []
    entries: list[AuditEntry] = []
    try:
        with p.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = float(rec.pop("ts", 0))
                action = str(rec.pop("event", "unknown"))
                entries.append(AuditEntry(ts=ts, source="live_token",
                                          action=action, detail=rec))
    except OSError:
        return []
    entries.sort(key=lambda e: e.ts, reverse=True)
    return entries[:limit]


def combined(db_path: str | Path, token_path: str | Path, *,
             limit: int = 200) -> list[AuditEntry]:
    merged = read_risk_decisions(db_path, limit=limit) + read_live_tokens(token_path, limit=limit)
    merged.sort(key=lambda e: e.ts, reverse=True)
    return merged[:limit]


def export_csv(entries: Iterable[AuditEntry], path: str | Path) -> int:
    """감사 로그를 CSV 로 내보낸다 (시크릿 없음)."""
    rows = [e.to_dict() for e in entries]
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        p.write_text("", encoding="utf-8")
        return 0
    fieldnames: list[str] = []
    for r in rows:
        for k in r:
            if k not in fieldnames:
                fieldnames.append(k)
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                        for k, v in r.items()})
    return len(rows)


def summarize(entries: list[AuditEntry]) -> dict[str, Any]:
    risk = [e for e in entries if e.source == "risk"]
    approved = [e for e in risk if e.action == "approved"]
    denied = [e for e in risk if e.action == "denied"]
    tokens = [e for e in entries if e.source == "live_token"]
    return {
        "total": len(entries),
        "risk_approved": len(approved),
        "risk_denied": len(denied),
        "live_token_events": len(tokens),
        "denial_reasons": _top_reasons(denied),
    }


def _top_reasons(entries: list[AuditEntry], n: int = 5) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for e in entries:
        for r in e.detail.get("reasons") or []:
            key = str(r).split(":")[0][:60]
            counts[key] = counts.get(key, 0) + 1
    return [{"reason": k, "count": v}
            for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:n]]
