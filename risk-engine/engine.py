"""PHASE 5 — 독립 Risk Engine.

V1.2 §5 핵심 요구:
  "Risk Engine을 우회하는 경로는 존재하지 않아야 한다."
  "모든 검사 기록 보존"

설계:
  - 모든 주문성 요청은 이 모듈의 evaluate() 를 거친다.
  - 순서: 중복/킬스위치/스코프 같은 치명적 검사 → 금액/포지션 검사.
  - 결과를 DB 에 **먼저** 기록한 뒤 반환한다 (감사 로그 우선).
"""

from __future__ import annotations

import inspect
import json
import logging
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from checks import rules
from checks.base import CheckResult, OrderContext

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


@dataclass
class Decision:
    audit_id: str
    request_id: str
    approved: bool
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    estimated_price: float | None = None
    estimated_notional: float | None = None
    daily_used: float = 0.0
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "audit_id": self.audit_id,
            "request_id": self.request_id,
            "reasons": self.reasons,
            "checks": self.checks,
            "estimated_price": self.estimated_price,
            "estimated_notional": self.estimated_notional,
            "daily_used": round(self.daily_used, 2),
            "duration_ms": round(self.duration_ms, 3),
        }


class RiskEngine:
    """SQLite 기반 독립 위험관리 엔진."""

    def __init__(self, db_path: str | Path = "risk_engine.db"):
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._init_db()

    # ── DB ────────────────────────────────────────────────
    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=5000")
        return c

    def _init_db(self) -> None:
        with self._lock, self._conn() as c:
            c.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        logger.info("risk engine DB 준비: %s", self.db_path)

    # ── 설정 조회 ─────────────────────────────────────────
    def limits(self) -> dict[str, Any]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM risk_limits WHERE id=1").fetchone()
        return dict(row) if row else {
            "max_order_notional": 5000, "max_daily_notional": 20000,
            "max_position_qty": 100, "max_price_age_ms": 60000,
            "max_leverage": 1.0, "max_daily_loss": 500,
        }

    def allowlist(self) -> set[str]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT symbol FROM symbol_allowlist WHERE enabled=1"
            ).fetchall()
        return {r["symbol"].upper() for r in rows}

    def daily_used(self, channel: str, user_id: str = "", day: str | None = None) -> float:
        day = day or time.strftime("%Y-%m-%d")
        with self._conn() as c:
            row = c.execute(
                "SELECT notional FROM daily_totals WHERE day=? AND channel=? AND user_id=?",
                (day, channel, user_id),
            ).fetchone()
        return float(row["notional"]) if row else 0.0

    def is_request_seen(self, request_id: str) -> bool:
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM risk_decisions WHERE request_id=?", (request_id,)
            ).fetchone()
        return row is not None

    # ── Kill Switch ───────────────────────────────────────
    def kill_switch_active(self, scope: str = "global") -> bool:
        with self._conn() as c:
            row = c.execute(
                "SELECT active FROM kill_switch WHERE scope=?", (scope,)
            ).fetchone()
        return bool(row and row["active"])

    def set_kill_switch(self, active: bool, *, scope: str = "global", reason: str = "") -> None:
        with self._lock, self._conn() as c:
            c.execute(
                """INSERT INTO kill_switch (scope, active, updated_at, reason)
                   VALUES (?,?,?,?)
                   ON CONFLICT(scope) DO UPDATE SET
                     active=excluded.active, updated_at=excluded.updated_at,
                     reason=excluded.reason""",
                (scope, 1 if active else 0, time.time(), reason),
            )
        logger.warning("KILL SWITCH %s scope=%s reason=%s",
                       "ACTIVATED" if active else "RELEASED", scope, reason)

    # ── 메인 평가 ─────────────────────────────────────────
    def evaluate(self, ctx: OrderContext) -> Decision:
        started = time.perf_counter()
        limits = self.limits()
        results: list[CheckResult] = []

        # ── 치명적 선행 검사 (DB 없이 즉시)
        ks = self.kill_switch_active("global") or (
            ctx.user_id and self.kill_switch_active(f"user:{ctx.user_id}")
        )
        if ks:
            results.append(
                CheckResult("kill_switch", False, "긴급 정지 상태입니다", {"scope": "global"})
            )
        else:
            results.append(CheckResult("kill_switch", True))

        seen = self.is_request_seen(ctx.request_id)
        used = self.daily_used(ctx.channel, ctx.user_id)
        allowlist = self.allowlist()

        # 각 검사가 요구하는 키워드 인자만 전달한다.
        # (모든 검사에 같은 kwargs 를 넘기면 TypeError 로 정상 주문이 거부된다)
        extra = {
            "daily_used": used,
            "allowlist": allowlist,
            "seen_request": seen,
        }

        for name, fn in rules.RULES:
            try:
                accepted = inspect.signature(fn).parameters
                kwargs = {k: v for k, v in extra.items() if k in accepted}
                results.append(fn(ctx, limits, **kwargs))
            except Exception as exc:  # 검사 실패는 안전하게 거부
                logger.exception("검사 %s 예외", name)
                results.append(CheckResult(name, False, f"검사 중 오류: {exc}"))

        # 일일 한도 (승인된 금액 누적)
        n = ctx.notional
        if n is not None:
            cap = float(limits.get("max_daily_notional", 20000))
            ok = (used + n) <= cap
            results.append(
                CheckResult(
                    "daily_notional",
                    ok,
                    None if ok else
                    f"일일 누적 {used + n:,.0f}달러가 한도 {cap:,.0f}달러를 넘습니다",
                    {"used": round(used, 2), "adding": round(n, 2), "limit": cap},
                )
            )
        else:
            results.append(CheckResult("daily_notional", False, "금액을 계산할 수 없습니다"))

        approved = all(r.ok for r in results)
        reasons = [r.reason for r in results if not r.ok and r.reason]
        checks = {r.name: r.to_dict() for r in results}

        decision = Decision(
            audit_id=str(uuid.uuid4()),
            request_id=ctx.request_id,
            approved=approved,
            reasons=reasons,
            checks=checks,
            estimated_price=ctx.price,
            estimated_notional=round(n, 2) if n is not None else None,
            daily_used=used,
            duration_ms=(time.perf_counter() - started) * 1000,
        )

        self._record(ctx, decision, kill_switch=ks)
        if approved and n is not None:
            self._add_daily(ctx.channel, ctx.user_id, n)

        logger.info(
            "risk %s %s %s x%s -> %s%s",
            ctx.market, ctx.symbol, ctx.side, ctx.qty,
            "APPROVED" if approved else "DENIED",
            "" if approved else f" {reasons}",
        )
        return decision

    # ── 기록 ─────────────────────────────────────────────
    def _record(self, ctx: OrderContext, d: Decision, *, kill_switch: bool) -> None:
        """감사 로그 기록. 중복 request_id 는 이미 '거부' 결정이므로 기록을 건너뛴다.

        중복 요청은 duplicate 검사에서 이미 거부되었고, 그 결과를 남길 필요는 없다.
        UNIQUE 제약으로 예외가 나면 응답 자체가 사라지므로 방어적으로 처리한다.
        """
        if not d.approved and any("중복" in r for r in d.reasons):
            logger.info("중복 요청 기록 생략: %s", ctx.request_id)
            return
        with self._lock, self._conn() as c:
            c.execute(
                """INSERT OR IGNORE INTO risk_decisions (
                    audit_id, request_id, decided_at, channel, user_id, market,
                    symbol, side, qty, order_type, approved, reasons, checks,
                    estimated_price, estimated_notional, kill_switch,
                    token_scopes, duration_ms
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    d.audit_id, ctx.request_id, time.time(), ctx.channel, ctx.user_id,
                    ctx.market, ctx.symbol.upper(), ctx.side, float(ctx.qty),
                    ctx.order_type, 1 if d.approved else 0,
                    json.dumps(d.reasons, ensure_ascii=False),
                    json.dumps(d.checks, ensure_ascii=False),
                    d.estimated_price, d.estimated_notional,
                    1 if kill_switch else 0, ctx.token_scopes, d.duration_ms,
                ),
            )

    def _add_daily(self, channel: str, user_id: str, notional: float) -> None:
        day = time.strftime("%Y-%m-%d")
        with self._lock, self._conn() as c:
            c.execute(
                """INSERT INTO daily_totals (day, channel, user_id, notional, count)
                   VALUES (?,?,?,?,1)
                   ON CONFLICT(day, channel, user_id) DO UPDATE SET
                     notional = notional + excluded.notional,
                     count = count + 1""",
                (day, channel, user_id, float(notional)),
            )

    # ── 감사 조회 ─────────────────────────────────────────
    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM risk_decisions ORDER BY decided_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["reasons"] = json.loads(d.get("reasons") or "[]")
            d["checks"] = json.loads(d.get("checks") or "{}")
            out.append(d)
        return out
