"""Private POSIX volume. Publish complete originals before committing Mongo references."""

import hashlib
import os
from pathlib import Path
import secrets
import stat

from ai_dm.database.models import Scope
from ai_dm.ingestion import Inspection

ROOT = Path("/var/lib/avrae-sourcebooks")


def object_key(scope: Scope, owner: int, digest: str) -> str:
    identity = f"{scope.guild_id}/{scope.channel_id}/{scope.campaign_id}/{owner}/{digest}"
    return hashlib.sha256(identity.encode("ascii")).hexdigest()


def _private(fd: int, mode: int) -> None:
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or info.st_mode != mode:
        raise PermissionError("Unsafe storage")


def _directory(root: Path) -> int:
    if (
        not root.is_absolute()
        or root.resolve(strict=True) != root
        or root.is_relative_to(Path(__file__).resolve().parents[1])
    ):
        raise PermissionError("Unsafe storage path")
    return os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def read(root: Path, scope: Scope, owner: int, digest: str, size: int) -> bytes:
    """Re-derive the basename. Never open a user-supplied path or follow a link."""
    key = object_key(scope, owner, digest)
    directory = _directory(root)
    try:
        _private(directory, stat.S_IFDIR | 0o700)
        fd = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as original:
            _private(fd, stat.S_IFREG | 0o600)
            raw = original.read(size + 1)
            if len(raw) != size or hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("Damaged original")
            return raw
    finally:
        os.close(directory)


def publish(root: Path, scope: Scope, owner: int, raw: bytes, source: Inspection) -> str:
    directory = _directory(root)
    try:
        _private(directory, stat.S_IFDIR | 0o700)
        key = object_key(scope, owner, source.sha256)
        tmp = "." + secrets.token_hex(24)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as out:
                _private(out.fileno(), stat.S_IFREG | 0o600)
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            try:
                os.link(tmp, key, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            except FileExistsError:
                # A concurrent publisher or interrupted attempt may already have installed this object.
                existing = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(existing, "rb") as current:
                    _private(existing, stat.S_IFREG | 0o600)
                    if current.read(source.size + 1) != raw:
                        raise ValueError("Damaged original")
        finally:
            os.unlink(tmp, dir_fd=directory)
        os.fsync(directory)
        return key
    finally:
        os.close(directory)
