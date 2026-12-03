"""PHASE 10 — 운영 자동화 테스트.

실행: cd voice-agent && .venv/bin/python -m pytest ../tests/ops -v
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ops.backup import (  # noqa: E402
    BackupError,
    backup_sqlite,
    create_backup,
    restore_backup,
    rotate_backups,
    verify_backup,
)
from ops.crypto import (  # noqa: E402
    SecretBox,
    SecretError,
    load_secure_json,
    mask,
    redact,
    save_secure_json,
)
from ops.health import check_health  # noqa: E402
from ops.report import build_daily_report  # noqa: E402


def _db(path: Path, rows: int = 1) -> Path:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE t(x)")
    c.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    c.commit()
    c.close()
    return path


# ── 1. 시크릿 암호화 ────────────────────────────────────────
def test_encrypt_decrypt_roundtrip() -> None:
    box = SecretBox("k" * 32)
    token = box.encrypt("PKREALKEY123")
    assert token != "PKREALKEY123"
    assert box.decrypt(token) == "PKREALKEY123"


def test_short_master_key_rejected() -> None:
    with pytest.raises(SecretError):
        SecretBox("short")


def test_wrong_key_cannot_decrypt() -> None:
    a, b = SecretBox("a" * 32), SecretBox("b" * 32)
    token = a.encrypt("secret")
    with pytest.raises(SecretError) as ei:
        b.decrypt(token)
    assert "secret" not in str(ei.value)  # 원문 노출 금지


def test_encrypt_mapping_only_sensitive() -> None:
    box = SecretBox("k" * 32)
    enc = box.encrypt_mapping({"api_key": "abc123", "symbol": "TSLA"})
    assert enc["symbol"] == "TSLA"
    assert enc["api_key"] != "abc123"
    assert "abc123" not in json.dumps(enc)


def test_decrypt_mapping_roundtrip() -> None:
    box = SecretBox("k" * 32)
    src = {"api_key": "abc", "secret_key": "def", "symbol": "TSLA"}
    assert box.decrypt_mapping(box.encrypt_mapping(src)) == src


def test_mask_hides_middle() -> None:
    m = mask("PKREALSECRETKEY12345")
    assert m.startswith("PKRE") and m.endswith("2345")
    assert "SECRETKEY" not in m


def test_redact_dict() -> None:
    r = redact({"api_key": "supersecretvalue", "symbol": "TSLA", "n": 1})
    assert r["symbol"] == "TSLA" and r["n"] == 1
    assert "supersecretvalue" not in json.dumps(r)


def test_secure_json_file_permissions(tmp_path) -> None:
    box = SecretBox("k" * 32)
    p = tmp_path / "secrets.json"
    save_secure_json(p, {"api_key": "abc123"}, box)
    mode = oct(p.stat().st_mode)[-3:]
    assert mode == "600", mode
    assert load_secure_json(p, box)["api_key"] == "abc123"


def test_secure_json_rejects_loose_permissions(tmp_path) -> None:
    box = SecretBox("k" * 32)
    p = tmp_path / "secrets.json"
    save_secure_json(p, {"api_key": "abc"}, box)
    os.chmod(p, 0o644)
    with pytest.raises(SecretError):
        load_secure_json(p, box)


def test_rekey_rotation() -> None:
    old, new = SecretBox("a" * 32), SecretBox("b" * 32)
    token = old.encrypt("value")
    token2 = old.reencrypt(token, new)
    assert new.decrypt(token2) == "value"


# ── 2. 백업 / 복구 ─────────────────────────────────────────
def test_backup_creates_archive(tmp_path) -> None:
    db = _db(tmp_path / "r.db")
    r = create_backup(dest_dir=tmp_path / "bk", db_paths=[db])
    assert r.ok and Path(r.path).exists()
    assert r.files == ["r.db"]


def test_backup_archive_permissions(tmp_path) -> None:
    db = _db(tmp_path / "r.db")
    r = create_backup(dest_dir=tmp_path / "bk", db_paths=[db])
    assert oct(Path(r.path).stat().st_mode)[-3:] == "600"


def test_backup_verify_ok(tmp_path) -> None:
    db = _db(tmp_path / "r.db")
    r = create_backup(dest_dir=tmp_path / "bk", db_paths=[db])
    ok, _ = verify_backup(r.path, checksum=r.sha256)
    assert ok


def test_backup_checksum_mismatch_detected(tmp_path) -> None:
    db = _db(tmp_path / "r.db")
    r = create_backup(dest_dir=tmp_path / "bk", db_paths=[db])
    ok, msg = verify_backup(r.path, checksum="0" * 64)
    assert not ok and "체크섬" in msg


def test_backup_corrupt_archive_rejected(tmp_path) -> None:
    bad = tmp_path / "bad.tar.gz"
    bad.write_bytes(b"not a tarball")
    ok, _ = verify_backup(bad)
    assert not ok


def test_restore_requires_confirm(tmp_path) -> None:
    db = _db(tmp_path / "r.db", rows=3)
    r = create_backup(dest_dir=tmp_path / "bk", db_paths=[db])
    with pytest.raises(BackupError, match="confirm"):
        restore_backup(r.path, dest_dir=tmp_path / "out")


def test_restore_recovers_data(tmp_path) -> None:
    db = _db(tmp_path / "r.db", rows=5)
    r = create_backup(dest_dir=tmp_path / "bk", db_paths=[db])
    out = restore_backup(r.path, dest_dir=tmp_path / "out", confirm=True)
    found = list(Path(out).rglob("r.db"))
    assert found
    n = sqlite3.connect(found[0]).execute("SELECT COUNT(*) FROM t").fetchone()[0]
    assert n == 5


def test_restore_rejects_unverified(tmp_path) -> None:
    bad = tmp_path / "bad.tar.gz"
    bad.write_bytes(b"corrupt")
    with pytest.raises(BackupError, match="검증"):
        restore_backup(bad, dest_dir=tmp_path / "o", confirm=True)


def test_backups_do_not_collide(tmp_path) -> None:
    """1초 내 여러 번 백업해도 서로 덮어쓰지 않아야 한다."""
    db = _db(tmp_path / "r.db")
    bk = tmp_path / "bk"
    paths = {create_backup(dest_dir=bk, db_paths=[db]).path for _ in range(4)}
    assert len(paths) == 4


def test_rotate_keeps_n(tmp_path) -> None:
    db = _db(tmp_path / "r.db")
    bk = tmp_path / "bk"
    for _ in range(5):
        create_backup(dest_dir=bk, db_paths=[db])
    removed = rotate_backups(bk, keep=2)
    assert len(list(bk.glob("*.tar.gz"))) == 2
    assert len(removed) == 3


def test_backup_sqlite_is_consistent(tmp_path) -> None:
    src = _db(tmp_path / "src.db", rows=10)
    dst = backup_sqlite(src, tmp_path / "copy.db")
    assert sqlite3.connect(dst).execute("SELECT COUNT(*) FROM t").fetchone()[0] == 10


def test_missing_db_skipped_gracefully(tmp_path) -> None:
    r = create_backup(dest_dir=tmp_path / "bk", db_paths=[tmp_path / "nope.db"])
    assert r.ok and r.files == []


# ── 3. 헬스체크 ────────────────────────────────────────────
def test_health_reports_failures(tmp_path) -> None:
    rep = check_health(api_url="http://127.0.0.1:9", risk_url="http://127.0.0.1:9",
                       db_path=str(tmp_path / "none.db"),
                       env_path=str(tmp_path / "none.env"))
    assert rep.status in ("warn", "crit")
    assert rep.exit_code in (1, 2)
    assert "api" in rep.to_dict()["failed"]


def test_health_db_integrity_ok(tmp_path) -> None:
    db = tmp_path / "r.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE t(x)")
    c.commit()
    c.close()
    rep = check_health(api_url="http://127.0.0.1:9", risk_url="http://127.0.0.1:9",
                       db_path=str(db), env_path=str(tmp_path / "n.env"))
    db_check = next(c for c in rep.checks if c.name == "db")
    assert db_check.status == "ok"


def test_health_detects_loose_env_permissions(tmp_path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=1")
    os.chmod(env, 0o644)
    rep = check_health(api_url="http://127.0.0.1:9", risk_url="http://127.0.0.1:9",
                       db_path=str(tmp_path / "n.db"), env_path=str(env))
    perm = next(c for c in rep.checks if c.name == "secret_perms")
    assert perm.status == "crit"


def test_health_env_600_ok(tmp_path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=1")
    os.chmod(env, 0o600)
    rep = check_health(api_url="http://127.0.0.1:9", risk_url="http://127.0.0.1:9",
                       db_path=str(tmp_path / "n.db"), env_path=str(env))
    perm = next(c for c in rep.checks if c.name == "secret_perms")
    assert perm.status == "ok"


def test_health_disk_check_present(tmp_path) -> None:
    rep = check_health(api_url="http://127.0.0.1:9", risk_url="http://127.0.0.1:9",
                       db_path=str(tmp_path / "n.db"), env_path=str(tmp_path / "n.env"))
    assert any(c.name == "disk" for c in rep.checks)


# ── 4. 감사 / 보고 ─────────────────────────────────────────
def _risk_db(path: Path) -> Path:
    c = sqlite3.connect(path)
    c.executescript("""
      CREATE TABLE risk_decisions (
        audit_id TEXT PRIMARY KEY, request_id TEXT, decided_at REAL, channel TEXT,
        user_id TEXT, market TEXT, symbol TEXT, side TEXT, qty REAL, order_type TEXT,
        approved INTEGER, reasons TEXT, checks TEXT, estimated_price REAL,
        estimated_notional REAL, kill_switch INTEGER, token_scopes TEXT, duration_ms REAL);
    """)
    now = time.time()
    c.execute("INSERT INTO risk_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("a1", "r1", now, "voice-paper", "", "USStock", "TSLA", "buy", 1, "market",
               1, "[]", "{}", 100.0, 100.0, 0, "R,W,B,T", 1.0))
    c.execute("INSERT INTO risk_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("a2", "r2", now, "voice-paper", "", "USStock", "GME", "buy", 1, "market",
               0, json.dumps(["GME 은(는) 허용 종목이 아닙니다"]), "{}", 50.0, 50.0, 0, "R", 1.0))
    c.commit()
    c.close()
    return path


def test_audit_reads_decisions(tmp_path) -> None:
    from ops.audit import read_risk_decisions

    db = _risk_db(tmp_path / "r.db")
    entries = read_risk_decisions(db)
    assert len(entries) == 2
    assert {e.action for e in entries} == {"approved", "denied"}


def test_audit_summary(tmp_path) -> None:
    from ops.audit import read_risk_decisions, summarize

    entries = read_risk_decisions(_risk_db(tmp_path / "r.db"))
    s = summarize(entries)
    assert s["risk_approved"] == 1
    assert s["risk_denied"] == 1
    assert s["denial_reasons"][0]["count"] == 1


def test_audit_export_csv(tmp_path) -> None:
    from ops.audit import export_csv, read_risk_decisions

    entries = read_risk_decisions(_risk_db(tmp_path / "r.db"))
    out = tmp_path / "audit.csv"
    n = export_csv(entries, out)
    assert n == 2
    text = out.read_text(encoding="utf-8")
    assert "request_id" in text and "r1" in text


def test_audit_missing_file_ok(tmp_path) -> None:
    from ops.audit import read_risk_decisions

    assert read_risk_decisions(tmp_path / "nope.db") == []


def test_audit_live_tokens(tmp_path) -> None:
    from ops.audit import read_live_tokens

    p = tmp_path / "tokens.jsonl"
    p.write_text(
        json.dumps({"ts": 1.0, "event": "issued", "jti": "a"}) + "\n"
        + json.dumps({"ts": 2.0, "event": "issue_denied", "reason": "phrase_mismatch"}) + "\n",
        encoding="utf-8",
    )
    entries = read_live_tokens(p)
    assert len(entries) == 2
    assert entries[0].action == "issue_denied"  # 최신순


def test_daily_report_voice_korean() -> None:
    from ops.audit import AuditEntry

    rep = build_daily_report(entries=[], realized_pnl=-10.0)
    ko = rep.to_korean()
    assert "보고입니다" in ko
    assert "투자 조언이 아닙니다" in ko


def test_daily_report_markdown() -> None:
    rep = build_daily_report(entries=[], health=None)
    md = rep.to_markdown()
    assert md.startswith("# 일일 보고")
    assert "미래 수익을 보장하지 않습니다" in md


def test_daily_report_counts() -> None:
    from ops.audit import AuditEntry

    e = [
        AuditEntry(1.0, "risk", "approved", {}),
        AuditEntry(2.0, "risk", "denied", {"reasons": ["한도"]}),
        AuditEntry(3.0, "live_token", "issued", {}),
    ]
    rep = build_daily_report(entries=e)
    assert rep.risk_approved == 1
    assert rep.risk_denied == 1
    assert rep.live_events == 1


def test_daily_report_flags_health_issues(tmp_path) -> None:
    health = check_health(api_url="http://127.0.0.1:9", risk_url="http://127.0.0.1:9",
                          db_path=str(tmp_path / "n.db"), env_path=str(tmp_path / "n.env"))
    rep = build_daily_report(entries=[], health=health)
    assert rep.health_failed
    assert "정상이 아닙니다" in rep.to_korean()
