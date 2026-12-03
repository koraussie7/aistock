"""PHASE 10 — 운영 CLI.

사용:
  python -m ops.cli health                 # 헬스체크 (exit 0/1/2)
  python -m ops.cli report [--voice]       # 일일 보고
  python -m ops.cli backup                 # 백업 생성
  python -m ops.cli verify <archive>       # 백업 검증
  python -m ops.cli restore <archive>      # 백업 복구 (--confirm 필요)
  python -m ops.cli audit [--csv PATH]     # 감사 로그
  python -m ops.cli seal-env               # .env 민감값 암호화 저장
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ops.audit import combined, export_csv, read_live_tokens, read_risk_decisions, summarize  # noqa: E402
from ops.backup import (  # noqa: E402
    BackupError,
    create_backup,
    restore_backup,
    rotate_backups,
    verify_backup,
)
from ops.crypto import SecretBox, SecretError, load_secure_json, save_secure_json  # noqa: E402
from ops.health import check_health  # noqa: E402
from ops.report import build_daily_report  # noqa: E402

DEFAULT_DB = os.getenv("RISK_DB_PATH", "/opt/stock-agent/risk-engine/risk_engine.db")
DEFAULT_TOKEN_AUDIT = os.getenv("LIVE_TOKEN_AUDIT", "/opt/stock-agent/live_token_audit.jsonl")
DEFAULT_BACKUP_DIR = os.getenv("STOCK_BACKUP_DIR", "/opt/stock-agent/backups")


def cmd_health(_: argparse.Namespace) -> int:
    rep = check_health(db_path=DEFAULT_DB)
    print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    print(rep.summary_ko(), file=sys.stderr)
    return rep.exit_code


def cmd_report(args: argparse.Namespace) -> int:
    entries = combined(DEFAULT_DB, DEFAULT_TOKEN_AUDIT, limit=500)
    rep = build_daily_report(entries=entries, health=check_health(db_path=DEFAULT_DB))
    if args.voice:
        # TTS 로 읽을 문장 — 파이프라인에서 첫 줄만 쓴다
        print(rep.to_korean())
    elif args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(rep.to_markdown())
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    try:
        r = create_backup(
            dest_dir=args.dest or DEFAULT_BACKUP_DIR,
            db_paths=[DEFAULT_DB],
            extra_files=[DEFAULT_TOKEN_AUDIT],
        )
    except BackupError as exc:
        print(f"✗ 백업 실패: {exc}", file=sys.stderr)
        return 1
    removed = rotate_backups(args.dest or DEFAULT_BACKUP_DIR, keep=args.keep)
    print(f"✓ 백업 완료: {r.path}")
    print(f"  파일: {', '.join(r.files)}  ({r.bytes / 1024:.1f} KB)")
    print(f"  sha256: {r.sha256[:16]}…")
    if removed:
        print(f"  오래된 백업 {len(removed)}개 삭제")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    sha_file = Path(str(args.archive) + ".sha256").with_suffix(".sha256")
    checksum = None
    if sha_file.exists():
        checksum = sha_file.read_text(encoding="utf-8").split()[0]
    ok, msg = verify_backup(args.archive, checksum=checksum)
    print(("✓ " if ok else "✗ ") + msg)
    return 0 if ok else 1


def cmd_restore(args: argparse.Namespace) -> int:
    try:
        out = restore_backup(args.archive, dest_dir=args.dest, confirm=args.confirm)
    except BackupError as exc:
        print(f"✗ 복구 실패: {exc}", file=sys.stderr)
        return 1
    print(f"✓ 복구 완료: {out}")
    print("  서비스를 재시작하세요: systemctl restart stock-risk-engine")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    entries = combined(DEFAULT_DB, DEFAULT_TOKEN_AUDIT, limit=args.limit)
    if args.csv:
        n = export_csv(entries, args.csv)
        print(f"✓ {n}건 내보냄: {args.csv}")
        return 0
    if args.json:
        print(json.dumps([e.to_dict() for e in entries], ensure_ascii=False, indent=2))
        return 0
    s = summarize(entries)
    print(f"감사 로그 {s['total']}건")
    print(f"  위험검사 승인 {s['risk_approved']} / 거절 {s['risk_denied']}")
    print(f"  실거래 토큰 이벤트 {s['live_token_events']}")
    if s["denial_reasons"]:
        print("  주요 거절 사유:")
        for r in s["denial_reasons"]:
            print(f"    - {r['reason']}: {r['count']}회")
    print()
    for e in entries[: args.limit]:
        d = e.to_dict()
        print(f"  {d['time']} [{d['source']}] {d['action']} "
              f"{d.get('symbol', '')} {d.get('request_id', '')}")
    return 0


def cmd_seal_env(args: argparse.Namespace) -> int:
    """민감 환경변수를 암호화된 JSON 으로 저장한다."""
    try:
        box = SecretBox()
    except SecretError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    keys = [
        "OPENAI_API_KEY", "DEEPGRAM_API_KEY", "CARTESIA_API_KEY",
        "ALPACA_API_KEY", "ALPACA_SECRET_KEY",
        "QUANTDINGER_AGENT_TOKEN", "QUANTDINGER_STRATEGY_TOKEN",
        "QUANTDINGER_PAPER_TOKEN", "LIVE_TOKEN_SIGNING_KEY",
    ]
    data = {k: os.getenv(k, "") for k in keys if os.getenv(k)}
    if not data:
        print("암호화할 시크릿이 없습니다 (환경변수 미설정)")
        return 1
    save_secure_json(args.out, data, box)
    print(f"✓ {len(data)}개 시크릿을 암호화 저장: {args.out}")
    print("  읽기: SecretBox().decrypt_mapping(json.load(open(...)))")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="PHASE 10 — 운영 자동화")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", help="종합 헬스체크").set_defaults(func=cmd_health)

    r = sub.add_parser("report", help="일일 보고")
    r.add_argument("--voice", action="store_true", help="TTS 용 한국어 문장만")
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=cmd_report)

    b = sub.add_parser("backup", help="백업 생성")
    b.add_argument("--dest")
    b.add_argument("--keep", type=int, default=7)
    b.set_defaults(func=cmd_backup)

    v = sub.add_parser("verify", help="백업 검증")
    v.add_argument("archive")
    v.set_defaults(func=cmd_verify)

    rs = sub.add_parser("restore", help="백업 복구")
    rs.add_argument("archive")
    rs.add_argument("--dest", required=True)
    rs.add_argument("--confirm", action="store_true")
    rs.set_defaults(func=cmd_restore)

    a = sub.add_parser("audit", help="감사 로그")
    a.add_argument("--limit", type=int, default=30)
    a.add_argument("--csv")
    a.add_argument("--json", action="store_true")
    a.set_defaults(func=cmd_audit)

    s = sub.add_parser("seal-env", help="민감 환경변수 암호화 저장")
    s.add_argument("--out", default="/opt/stock-agent/secrets.enc.json")
    s.set_defaults(func=cmd_seal_env)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
