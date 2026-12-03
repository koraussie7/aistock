"""PHASE 8 — 실거래 활성화 CLI.

용도: 실거래 전 점검, 정책 설정, 승인 증표 발급.
      **실제 주문은 이 CLI 에서 실행하지 않는다** (음성/대시보드 흐름으로만).

사용:
  python -m execution.live.cli checklist     # 사전 점검
  python -m execution.live.cli policy        # 현재 정책
  python -m execution.live.cli issue-token   # 승인 증표 발급 (명시 승인 필요)
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from execution.live.approval import LiveApprovalRegistry  # noqa: E402
from execution.live.checklist import run_checklist  # noqa: E402
from execution.live.gate import LiveGate  # noqa: E402
from execution.live.policy import LivePolicy  # noqa: E402
from execution.live.token import ISSUE_PHRASE, LiveTokenError, LiveTokenIssuer  # noqa: E402


def load_policy() -> LivePolicy:
    """환경변수에서 실거래 정책을 읽는다 (모두 명시적으로 설정해야 함)."""
    def _f(name: str, default: float = 0.0) -> float:
        try:
            return float(os.getenv(name, default))
        except ValueError:
            return default

    def _b(name: str) -> bool:
        return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")

    symbols = tuple(
        s.strip().upper() for s in os.getenv("LIVE_ALLOWED_SYMBOLS", "").split(",") if s.strip()
    )
    return LivePolicy(
        live_enabled=_b("LIVE_TRADING_ENABLED"),
        risk_acknowledged=_b("LIVE_RISK_ACKNOWLEDGED"),
        max_order_notional=_f("LIVE_MAX_ORDER_NOTIONAL"),
        max_daily_notional=_f("LIVE_MAX_DAILY_NOTIONAL"),
        max_daily_loss=_f("LIVE_MAX_DAILY_LOSS"),
        allowed_symbols=symbols,
        max_position_qty=_f("LIVE_MAX_POSITION_QTY"),
        auto_trading_enabled=_b("LIVE_AUTO_TRADING_ENABLED"),
    )


def cmd_policy(_: argparse.Namespace) -> int:
    p = load_policy()
    print("실거래 정책:")
    for k, v in p.to_dict().items():
        print(f"  {k:28} {v}")
    print()
    if p.valid:
        print("✓ 정책 유효")
        return 0
    print("✗ 정책 미충족:")
    for e in p.validation_errors():
        print(f"  - {e}")
    return 1


def cmd_checklist(args: argparse.Namespace) -> int:
    p = load_policy()
    gate = LiveGate(
        p,
        LiveApprovalRegistry(),
        kill_switch_active=lambda: False,
        qd_live_enabled=lambda: os.getenv("QD_LIVE_FLAGS_ENABLED", "").lower() == "true",
        broker_is_live=lambda: os.getenv("ALPACA_API_KEY", "").upper().startswith("AK"),
    )
    issuer = LiveTokenIssuer()
    rep = run_checklist(
        gate=gate,
        token_issuer=issuer,
        user_tax_reviewed=args.tax_reviewed,
        user_explicit_approval=args.approved,
    )
    print(rep.to_korean())
    print()
    for item in rep.items:
        mark = "✓" if item.ok else "✗"
        req = "" if item.required else " (선택)"
        print(f"  {mark} {item.title}{req}")
        if not item.ok and item.detail:
            print(f"      → {item.detail}")
    return 0 if rep.passed else 1


def cmd_issue_token(_: argparse.Namespace) -> int:
    p = load_policy()
    if not p.valid:
        print("✗ 실거래 정책이 유효하지 않아 발급할 수 없습니다", file=sys.stderr)
        for e in p.validation_errors():
            print(f"  - {e}", file=sys.stderr)
        return 1

    gate = LiveGate(
        p,
        LiveApprovalRegistry(),
        qd_live_enabled=lambda: os.getenv("QD_LIVE_FLAGS_ENABLED", "").lower() == "true",
        broker_is_live=lambda: os.getenv("ALPACA_API_KEY", "").upper().startswith("AK"),
    )
    readiness = gate.readiness()
    if not readiness.ready:
        print("✗ 실거래 준비 상태가 아닙니다:", file=sys.stderr)
        for b in readiness.blocking:
            print(f"  - {b}", file=sys.stderr)
        return 1

    print(f"실거래 승인 증표를 발급합니다. 계속하려면 '{ISSUE_PHRASE}' 를 입력하세요.")
    phrase = input("> ").strip()
    try:
        token = LiveTokenIssuer().issue(
            policy_dict=p.to_dict(),
            readiness_ready=True,
            readiness_blocking=[],
            user_phrase=phrase,
        )
    except LiveTokenError as exc:
        print(f"✗ 발급 실패: {exc}", file=sys.stderr)
        return 1

    print("✓ 발급 완료")
    for k, v in token.to_dict().items():
        print(f"  {k}: {v}")
    print()
    print("LIVE_APPROVAL_TOKEN=" + token.token)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="PHASE 8 — 제한적 실거래 관리")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("policy", help="현재 정책 확인").set_defaults(func=cmd_policy)

    c = sub.add_parser("checklist", help="실거래 전 사전 점검")
    c.add_argument("--tax-reviewed", action="store_true", help="세무/법률 검토 완료 확인")
    c.add_argument("--approved", action="store_true", help="사용자 명시 승인")
    c.set_defaults(func=cmd_checklist)

    sub.add_parser("issue-token", help="실거래 승인 증표 발급").set_defaults(func=cmd_issue_token)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
