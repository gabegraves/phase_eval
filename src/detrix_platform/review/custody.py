"""Custody file primitives: read the very bytes being checked, write atomically, refuse unsafe paths.

Moved verbatim from phaseeval.workbench.store (base 8e4534e6, "Custody primitives, kept from
attempt_store.py"), which re-imports them so CustodyError keeps one identity.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

MAX_RECORD_BYTES = 32 * 1024 * 1024


class CustodyError(ValueError):
    """Bytes on disk disagree with their digest, or a path is unsafe."""


def read_bytes(path: Path, maximum: int = MAX_RECORD_BYTES) -> bytes:
    """Read the very bytes being checked, refusing symlinks and special files."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            metadata = os.fstat(handle.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > maximum:
                raise CustodyError("custody file is not a bounded regular file")
            data = handle.read(maximum + 1)
    except OSError as exc:
        raise CustodyError("custody file is unavailable") from exc
    if len(data) > maximum:
        raise CustodyError("custody file exceeds byte limit")
    return data


def fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_temporary(directory: Path, name: str, data: bytes) -> Path:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, raw_temporary = tempfile.mkstemp(prefix=f".{name}.", suffix=".partial", dir=directory)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return Path(raw_temporary)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    temporary = write_temporary(path.parent, path.name, data)
    try:
        os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def require_directory(path: Path) -> None:
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise CustodyError("custody directory is unsafe")


class InboxPathError(PermissionError):
    """A path outside the inbox root, absolute, or through a symlink."""


def resolve_inbox_path(inbox: Path, relative: str) -> Path:
    """The only way an ingest or import path becomes a file (R29, AE9). Ingest resolves inside
    the inbox root, the import route inside the import root."""
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise InboxPathError("paths are relative to the inbox root")
    root = inbox.resolve(strict=True)
    current = root
    for part in candidate.parts:
        current = current / part
        if current.is_symlink():
            raise InboxPathError("paths do not pass through symlinks")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise InboxPathError("paths stay inside the inbox root")
    return resolved


def publish_once(path: Path, data: bytes) -> bool:
    """O_EXCL with complete bytes: link a fsynced temporary into place, so a crash never leaves
    a partial file under the final name. False when the name already exists."""
    temporary = write_temporary(path.parent, path.name, data)
    try:
        os.link(temporary, path)
    except FileExistsError:
        return False
    finally:
        temporary.unlink(missing_ok=True)
    fsync_directory(path.parent)
    return True
