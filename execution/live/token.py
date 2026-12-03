"""PHASE 8 — voice-live 토큰 발급 절차.

명세 §5: "실거래 Token은 PHASE 8 이후, 사용자 명시적 승인 후에만 발급한다."

설계 원칙:
  - **분리된 서명키** 사용 (다른 토큰과 키를 공유하지 않는다)
  - 발급은 사용자의 명시적 확인 문구 + 준비 상태 점검을 모두 통과해야 한다
  - 토큰 자체는 **짧은 수명** (기본 30분)
  - 발급/회수는 감사 로그에 남긴다
  - 여기서 만든 토큰은 QuantDinger 토큰이 아니라 **발급 승인 증표**다.
    실제 QuantDinger 토큰(paper_only=false, T scope)은 관리자가 별도로 발급한다.

즉 이 모듈은 "실거래를 할 수 있는 상태인가"를 서명으로 보증한다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ISSUE_PHRASE = "실거래 토큰 발급 승인"
DEFAULT_TTL_S = 1800  # 30분


class LiveTokenError(RuntimeError):
    pass


@dataclass
class LiveToken:
    token: str
    issued_at: float
    expires_at: float
    policy_hash: str
    scopes: list[str] = field(default_factory=lambda: ["T"])
    paper_only: bool = False

    @property
    def expired(self) -> bool:
        return time.time() > self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "token_preview": self.token[:18] + "…",
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "ttl_s": int(self.expires_at - self.issued_at),
            "scopes": self.scopes,
            "paper_only": self.paper_only,
            "policy_hash": self.policy_hash[:16],
        }


def policy_fingerprint(policy_dict: dict[str, Any]) -> str:
    """정책 값이 바뀌면 토큰이 무효가 되도록 지문을 만든다."""
    canon = json.dumps(policy_dict, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canon.encode()).hexdigest()


class LiveTokenIssuer:
    """실거래 승인 증표 발급기.

    서명키는 `LIVE_TOKEN_SIGNING_KEY` 환경변수에서 읽는다.
    없으면 발급을 **거부**한다 (개발 편의를 위한 자동 생성은 하지 않는다 — 실수 방지).
    """

    def __init__(self, signing_key: str | None = None, *, audit_path: str | Path | None = None):
        self._key = (signing_key or os.getenv("LIVE_TOKEN_SIGNING_KEY", "")).encode()
        self._audit_path = Path(
            audit_path or os.getenv("LIVE_TOKEN_AUDIT", "./live_token_audit.jsonl")
        )

    @property
    def configured(self) -> bool:
        return len(self._key) >= 32

    # ── 감사 ─────────────────────────────────────────────
    def _audit(self, event: str, **detail: Any) -> None:
        rec = {"ts": time.time(), "event": event, **detail}
        try:
            self._audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self._audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as exc:  # 감사 실패가 발급을 막지는 않되 기록은 남긴다
            logger.error("실거래 토큰 감사 로그 기록 실패: %s", exc)
        logger.warning("LIVE TOKEN %s %s", event, detail or "")

    # ── 발급 ─────────────────────────────────────────────
    def issue(
        self,
        *,
        policy_dict: dict[str, Any],
        readiness_ready: bool,
        readiness_blocking: list[str],
        user_phrase: str,
        ttl_s: int = DEFAULT_TTL_S,
    ) -> LiveToken:
        """실거래 승인 증표를 발급한다."""
        if not self.configured:
            raise LiveTokenError(
                "LIVE_TOKEN_SIGNING_KEY 가 없습니다 (32자 이상). "
                "발급을 거부합니다 — 개발 자동생성은 허용하지 않습니다."
            )
        if not readiness_ready:
            self._audit("issue_denied", reason="not_ready", blocking=readiness_blocking[:5])
            raise LiveTokenError(
                "실거래 준비 상태가 아닙니다: " + " / ".join(readiness_blocking[:4])
            )
        if user_phrase.strip() != ISSUE_PHRASE:
            self._audit("issue_denied", reason="phrase_mismatch", given=user_phrase[:40])
            raise LiveTokenError(f"확인 문구가 맞지 않습니다. '{ISSUE_PHRASE}' 라고 정확히 말해 주세요")

        now = time.time()
        ttl = max(60, min(int(ttl_s), 7200))
        payload = {
            "iat": int(now),
            "exp": int(now + ttl),
            "jti": secrets.token_hex(8),
            "scopes": ["T"],
            "paper_only": False,
            "policy": policy_fingerprint(policy_dict),
        }
        body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        sig = hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()
        token = f"qdlive_{body}.{sig}"

        self._audit("issued", jti=payload["jti"], ttl_s=ttl,
                    policy_hash=payload["policy"][:16])
        return LiveToken(
            token=token, issued_at=now, expires_at=now + ttl,
            policy_hash=payload["policy"], scopes=["T"], paper_only=False,
        )

    # ── 검증 ─────────────────────────────────────────────
    def verify(self, token: str, *, policy_dict: dict[str, Any]) -> tuple[bool, str]:
        """증표가 유효한지 확인한다."""
        if not self.configured:
            return False, "서명키 미설정"
        if not token.startswith("qdlive_"):
            return False, "형식이 올바르지 않습니다"
        try:
            body, sig = token[len("qdlive_"):].rsplit(".", 1)
        except ValueError:
            return False, "형식이 올바르지 않습니다"

        expected = hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            self._audit("verify_failed", reason="bad_signature")
            return False, "서명이 올바르지 않습니다"

        payload = json.loads(body)
        if time.time() > float(payload.get("exp", 0)):
            self._audit("verify_failed", reason="expired")
            return False, "토큰이 만료되었습니다"
        if payload.get("policy") != policy_fingerprint(policy_dict):
            self._audit("verify_failed", reason="policy_changed")
            return False, "토큰 발급 이후 실거래 정책이 변경되었습니다. 다시 발급받으세요"
        return True, "유효"

    def revoke_all(self, *, reason: str = "") -> None:
        """발급 중단 표시 (감사 로그). 실제 무효화는 정책 변경으로도 가능하다."""
        self._audit("revoked_all", reason=reason)
