"""PHASE 10 — API 키 암호화 및 시크릿 관리.

명세 §9: "API 키는 서버에서 안전하게 관리한다."

설계:
  - Fernet(AES-128-CBC + HMAC) 대칭 암호화
  - 마스터 키는 **환경변수 또는 600 권한 파일**에서만 읽는다
  - 복호화 결과는 로그/예외에 절대 남기지 않는다 (masked 만 노출)
  - 키 로테이션 지원 (이전 키로 복호화 → 새 키로 재암호화)
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import stat
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SENSITIVE_KEYS = frozenset({
    "api_key", "apikey", "secret_key", "secretkey", "api_secret", "apisecret",
    "password", "passphrase", "token", "access_token", "refresh_token",
    "private_key", "client_secret", "webhook_secret",
})


class SecretError(RuntimeError):
    pass


def _fernet(key_bytes: bytes):
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:  # pragma: no cover
        raise SecretError(
            "cryptography 패키지가 필요합니다: uv pip install cryptography"
        ) from exc
    # 32바이트 키를 Fernet 형식(base64 urlsafe)으로 변환
    raw = hashlib.sha256(key_bytes).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


class SecretBox:
    """시크릿 암복호화 + 안전한 마스킹."""

    def __init__(self, master_key: str | bytes | None = None, *, key_file: str | Path | None = None):
        if master_key is not None:
            kb = master_key.encode() if isinstance(master_key, str) else master_key
        elif key_file and Path(key_file).exists():
            p = Path(key_file)
            mode = stat.S_IMODE(p.stat().st_mode)
            if mode & 0o077:
                raise SecretError(f"키 파일 권한이 {oct(mode)} 입니다. 600 으로 변경하세요")
            kb = p.read_bytes().strip()
        else:
            kb = os.getenv("SECRET_MASTER_KEY", "").encode()

        if len(kb) < 16:
            raise SecretError(
                "SECRET_MASTER_KEY 가 없거나 너무 짧습니다 (16자 이상). "
                "생성: openssl rand -hex 32"
            )
        self._f = _fernet(kb)

    # ── 암복호화 ──────────────────────────────────────────
    def encrypt(self, value: str) -> str:
        if not value:
            return ""
        return self._f.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str:
        if not token:
            return ""
        try:
            return self._f.decrypt(token.encode()).decode()
        except Exception as exc:  # noqa: BLE001
            # 원문을 절대 예외 메시지에 넣지 않는다
            raise SecretError("복호화 실패 (키가 다르거나 손상됨)") from exc

    def encrypt_mapping(self, data: dict[str, Any]) -> dict[str, Any]:
        """민감 키만 선별 암호화한다."""
        out: dict[str, Any] = {}
        for k, v in data.items():
            if k.lower() in SENSITIVE_KEYS and isinstance(v, str) and v:
                out[k] = self.encrypt(v)
            elif isinstance(v, dict):
                out[k] = self.encrypt_mapping(v)
            else:
                out[k] = v
        return out

    def decrypt_mapping(self, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in data.items():
            if k.lower() in SENSITIVE_KEYS and isinstance(v, str) and v:
                out[k] = self.decrypt(v)
            elif isinstance(v, dict):
                out[k] = self.decrypt_mapping(v)
            else:
                out[k] = v
        return out

    def reencrypt(self, token: str, new_box: "SecretBox") -> str:
        """키 로테이션: 이전 키로 복호화 후 새 키로 암호화."""
        return new_box.encrypt(self.decrypt(token))


# ─────────────────────────────────────────────────────────────
# 로그/응답 안전화
# ─────────────────────────────────────────────────────────────
def mask(value: str, *, keep: int = 4) -> str:
    """비밀값을 로그에 남길 때 사용."""
    if not value:
        return ""
    if len(value) <= keep * 2:
        return "*" * len(value)
    return f"{value[:keep]}{'*' * (len(value) - keep * 2)}{value[-keep:]}"


def redact(data: dict[str, Any]) -> dict[str, Any]:
    """dict 에서 민감 필드를 마스킹한 사본을 만든다."""
    out: dict[str, Any] = {}
    for k, v in data.items():
        if k.lower() in SENSITIVE_KEYS and isinstance(v, str):
            out[k] = mask(v)
        elif isinstance(v, dict):
            out[k] = redact(v)
        else:
            out[k] = v
    return out


def load_secure_json(path: str | Path, box: SecretBox) -> dict[str, Any]:
    """암호화된 JSON 설정 파일을 읽어 복호화한다."""
    p = Path(path)
    if not p.exists():
        return {}
    mode = stat.S_IMODE(p.stat().st_mode)
    if mode & 0o077:
        raise SecretError(f"{path} 권한이 {oct(mode)} 입니다. 600 으로 변경하세요")
    raw = json.loads(p.read_text(encoding="utf-8"))
    return box.decrypt_mapping(raw)


def save_secure_json(path: str | Path, data: dict[str, Any], box: SecretBox) -> None:
    """민감 값을 암호화해 600 권한으로 저장한다."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    enc = box.encrypt_mapping(data)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(enc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(p)
    logger.info("보안 설정 저장: %s", p)
