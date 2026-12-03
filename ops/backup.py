"""PHASE 10 — 백업/복구.

설계 원칙:
  - **백업 파일은 600 권한**, 디렉터리는 700
  - 무결성 검증(sha256) 후 매니페스트 기록
  - 복구는 **검증된 백업만** 허용
  - 디스크가 부족하면 백업을 중단하고 경고 (부분 백업 금지)

대상: Risk Engine DB, 실거래 토큰 감사로그, 설정(.env 는 암호화 저장 권장)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class BackupError(RuntimeError):
    pass


@dataclass
class BackupResult:
    ok: bool
    path: str = ""
    bytes: int = 0
    files: list[str] = field(default_factory=list)
    sha256: str = ""
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok, "path": self.path, "bytes": self.bytes,
            "files": self.files, "sha256": self.sha256, "message": self.message,
        }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 2**30


def backup_sqlite(src: str | Path, dst: str | Path) -> Path:
    """SQLite 를 **온라인 백업 API** 로 안전하게 복사한다 (WAL 안전)."""
    src_p, dst_p = Path(src), Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst_p.with_suffix(dst_p.suffix + ".tmp")
    con = sqlite3.connect(str(src_p), timeout=10)
    try:
        out = sqlite3.connect(str(tmp))
        try:
            con.backup(out)
        finally:
            out.close()
    finally:
        con.close()
    os.chmod(tmp, 0o600)
    tmp.replace(dst_p)
    return dst_p


def create_backup(
    *,
    dest_dir: str | Path,
    db_paths: list[str | Path] | None = None,
    extra_files: list[str | Path] | None = None,
    min_free_gb: float = 2.0,
) -> BackupResult:
    """백업을 생성한다. 디스크 부족 시 중단한다."""
    dest = Path(dest_dir)
    if _free_gb(dest if dest.exists() else dest.parent) < min_free_gb:
        raise BackupError(
            f"디스크 여유가 {min_free_gb}GB 미만입니다. 백업을 중단합니다 (부분 백업 방지)"
        )

    # 초 단위 타임스탬프만 쓰면 1초 내 여러 번 실행 시 서로 덮어쓴다.
    # 밀리초를 붙이고, 그래도 충돌하면 접미사를 증가시킨다.
    base = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    stamp = base
    n = 1
    while (dest / f"backup-{stamp}.tar.gz").exists() or (dest / f"backup-{stamp}").exists():
        n += 1
        stamp = f"{base}-{n}"
    work = dest / f"backup-{stamp}"
    work.mkdir(parents=True, exist_ok=True)
    os.chmod(work, 0o700)

    files: list[str] = []
    for db in db_paths or []:
        p = Path(db)
        if not p.exists():
            logger.warning("백업 대상 없음: %s", p)
            continue
        target = work / f"{p.stem}.db"
        backup_sqlite(p, target)
        files.append(target.name)

    for f in extra_files or []:
        p = Path(f)
        if not p.exists():
            continue
        target = work / p.name
        shutil.copy2(p, target)
        os.chmod(target, 0o600)
        files.append(target.name)

    # 매니페스트
    manifest = {
        "created_at": time.time(),
        "files": {f: _sha256(work / f) for f in files},
    }
    (work / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )

    archive = dest / f"backup-{stamp}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(work, arcname=f"backup-{stamp}")
    os.chmod(archive, 0o600)

    digest = _sha256(archive)
    size = archive.stat().st_size
    shutil.rmtree(work, ignore_errors=True)

    # 체크섬 파일
    (dest / f"backup-{stamp}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    os.chmod(dest / f"backup-{stamp}.sha256", 0o600)

    logger.info("백업 완료: %s (%.1f KB, %d files)", archive, size / 1024, len(files))
    return BackupResult(ok=True, path=str(archive), bytes=size,
                        files=files, sha256=digest, message="백업 완료")


def verify_backup(archive: str | Path, *, checksum: str | None = None) -> tuple[bool, str]:
    """백업 무결성을 검증한다."""
    p = Path(archive)
    if not p.exists():
        return False, "파일이 없습니다"
    if checksum:
        actual = _sha256(p)
        if actual != checksum:
            return False, f"체크섬 불일치 (기대 {checksum[:12]}… 실제 {actual[:12]}…)"
    try:
        with tarfile.open(p, "r:gz") as tar:
            names = tar.getnames()
            if not any(n.endswith("manifest.json") for n in names):
                return False, "매니페스트가 없습니다"
    except tarfile.TarError as exc:
        return False, f"압축 해제 실패: {exc}"
    return True, f"정상 ({len(names)}개 항목)"


def restore_backup(
    archive: str | Path, *, dest_dir: str | Path, confirm: bool = False
) -> Path:
    """백업을 복구한다. confirm=True 없이는 실행하지 않는다."""
    if not confirm:
        raise BackupError("복구는 confirm=True 가 필요합니다 (데이터 덮어쓰기)")
    ok, msg = verify_backup(archive)
    if not ok:
        raise BackupError(f"검증되지 않은 백업은 복구할 수 없습니다: {msg}")

    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        # 경로 탈출 방지
        for member in tar.getmembers():
            target = (dest / member.name).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise BackupError(f"안전하지 않은 경로: {member.name}")
        # Python 3.12+ 는 filter 인자를 권장한다 (3.14 부터 기본값 변경)
        try:
            tar.extractall(dest, filter="data")
        except TypeError:  # 구버전 호환
            tar.extractall(dest)
    logger.warning("백업 복구 완료: %s → %s", archive, dest)
    return dest


def rotate_backups(dest_dir: str | Path, *, keep: int = 7) -> list[str]:
    """오래된 백업을 정리한다. 최근 keep 개만 남긴다."""
    dest = Path(dest_dir)
    archives = sorted(dest.glob("backup-*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed: list[str] = []
    for old in archives[keep:]:
        old.unlink(missing_ok=True)
        (dest / (old.stem + ".sha256")).unlink(missing_ok=True)
        removed.append(old.name)
    return removed
