"""PHASE 6 — Alpaca Paper 브로커 연결 관리 CLI.

용도: 관리자가 Alpaca 키를 QuantDinger 에 등록하고 연결을 점검한다.
      AI/음성 에이전트와 무관하며, 키는 입력 즉시 QuantDinger 에 암호화 저장되고
      이 프로세스는 값을 보관하지 않는다.

사용:
  # 1) 연결만 검증 (저장 안 함)
  python -m integrations.brokers.cli test

  # 2) 등록
  python -m integrations.brokers.cli register --name "내 Alpaca Paper"

  # 3) 상태 확인
  python -m integrations.brokers.cli status

환경변수:
  QD_ADMIN_URL      기본 http://127.0.0.1:8888
  QD_ADMIN_USER     기본 quantdinger
  QD_ADMIN_PASSWORD (필수, 또는 프롬프트 입력)
  QD_AGENT_TOKEN    Gateway 조회용 R 토큰 (status 용)
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from integrations.brokers.admin import (  # noqa: E402
    AdminError,
    QuantDingerAdmin,
    alpaca_payload,
)
from integrations.brokers.alpaca import (  # noqa: E402
    BrokerError,
    BrokerRegistry,
    infer_paper,
    validate_alpaca_key_format,
)


def _admin() -> QuantDingerAdmin:
    url = os.getenv("QD_ADMIN_URL", "http://127.0.0.1:8888")
    user = os.getenv("QD_ADMIN_USER", "quantdinger")
    pw = os.getenv("QD_ADMIN_PASSWORD") or getpass.getpass(f"{user} 비밀번호: ")
    a = QuantDingerAdmin(url)
    a.login(user, pw)
    return a


def _read_keys(args: argparse.Namespace) -> tuple[str, str]:
    key = args.api_key or os.getenv("ALPACA_API_KEY") or input("Alpaca API Key (PK...): ").strip()
    secret = (
        args.secret_key
        or os.getenv("ALPACA_SECRET_KEY")
        or getpass.getpass("Alpaca Secret Key: ")
    )
    ok, err = validate_alpaca_key_format(key, secret)
    if not ok:
        print(f"✗ 키 형식 오류: {err}", file=sys.stderr)
        raise SystemExit(2)
    return key.strip(), secret.strip()


def cmd_test(args: argparse.Namespace) -> int:
    key, secret = _read_keys(args)
    print(f"키 접두사: {key[:2]} → {'paper (모의)' if infer_paper(key) else 'LIVE (실거래)'}")
    if not infer_paper(key) and not args.allow_live_key:
        print(
            "✗ AK 로 시작하는 live 키입니다. PHASE 6 은 paper 만 다룹니다.\n"
            "  정말 검증하려면 --allow-live-key 를 붙이세요 (등록은 하지 않습니다).",
            file=sys.stderr,
        )
        return 2

    try:
        with _admin() as a:
            result = a.test_connection(alpaca_payload(name="conn-test", api_key=key, secret_key=secret))
    except (AdminError, BrokerError) as exc:
        print(f"✗ 연결 실패: {exc}", file=sys.stderr)
        return 1
    print("✓ Alpaca 연결 성공")
    for k in ("account_number", "status", "currency", "buying_power", "cash", "equity"):
        if k in result:
            print(f"  {k}: {result[k]}")
    if not result:
        print(f"  (응답에 계좌 정보 없음: {result})")
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    key, secret = _read_keys(args)
    if not infer_paper(key):
        print("✗ live 키는 PHASE 6 에서 등록하지 않습니다 (PHASE 8 별도 승인 필요)", file=sys.stderr)
        return 2

    try:
        with _admin() as a:
            # 등록 전 반드시 연결 검증
            print("연결 검증 중…")
            a.test_connection(alpaca_payload(name="pre-check", api_key=key, secret_key=secret))
            print("✓ 검증 통과")
            data = a.create_credential(
                alpaca_payload(name=args.name, api_key=key, secret_key=secret)
            )
    except (AdminError, BrokerError) as exc:
        print(f"✗ 등록 실패: {exc}", file=sys.stderr)
        return 1

    cid = data.get("id") or data.get("credential_id")
    print(f"✓ Alpaca Paper 자격증명 등록 완료 (credential_id={cid})")
    print("  이제 Gateway 가 이 계좌로 잔고/포지션을 조회할 수 있습니다.")
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    token = os.getenv("QD_AGENT_TOKEN", "")
    if not token:
        print("✗ QD_AGENT_TOKEN (조회용 R 토큰) 이 필요합니다", file=sys.stderr)
        return 2
    base = os.getenv("QD_AGENT_URL", "http://127.0.0.1:8888")
    reg = BrokerRegistry(base, token)
    try:
        accounts = reg.list_accounts()
    except BrokerError as exc:
        print(f"✗ Gateway 조회 실패: {exc}", file=sys.stderr)
        return 1

    if not accounts:
        print("등록된 브로커 계좌가 없습니다.")
        print("  → python -m integrations.brokers.cli register 로 추가하세요")
        return 1

    print(f"등록된 계좌 {len(accounts)}개:")
    for a in accounts:
        mode = "paper" if a.is_paper else "LIVE"
        print(f"  [{a.credential_id}] {a.name} — {a.exchange_id} ({mode})")

    alp = reg.first_alpaca()
    if alp:
        print(f"\nAlpaca 계좌 [{alp.credential_id}] 잔고/포지션 조회 시도…")
        try:
            pos = reg.positions(alp.credential_id)
            print(f"  보유 포지션 {len(pos)}건")
            for p in pos[:5]:
                print(f"    {p.get('symbol')}: {p.get('qty')}주")
        except BrokerError as exc:
            print(f"  ✗ 조회 실패: {exc}")
            return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="PHASE 6 — Alpaca Paper 브로커 연결 관리")
    sub = p.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("test", help="연결만 검증 (저장 안 함)")
    t.add_argument("--api-key")
    t.add_argument("--secret-key")
    t.add_argument("--allow-live-key", action="store_true")
    t.set_defaults(func=cmd_test)

    r = sub.add_parser("register", help="Alpaca Paper 자격증명 등록")
    r.add_argument("--name", default="alpaca-paper")
    r.add_argument("--api-key")
    r.add_argument("--secret-key")
    r.set_defaults(func=cmd_register)

    s = sub.add_parser("status", help="등록 계좌/포지션 확인")
    s.set_defaults(func=cmd_status)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
