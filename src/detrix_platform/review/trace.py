"""Trace metadata and bounded file reads, independent of a tool's scientific payload."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, ValidationError

from .records import BlobRef, Digest, Record, SafeID

TRACE_SCHEMA = "axa.trace.v1"


class Absent(Record):
    """A value the tool did not record. The reason is mandatory, so an unknown is never read as
    zero or silently dropped (R11)."""

    absent: Annotated[str, Field(min_length=1, max_length=300)]


Finite = Annotated[float, Field(allow_inf_nan=False)]  # canonical bytes cannot hold NaN
Num = Finite | Absent
Count = int | Absent
Flag = bool | Absent
Text = Annotated[str, Field(max_length=4000)]


class TraceHeader(Record):
    schema_version: Literal["axa.trace.v1"]
    trace_id: SafeID
    root: Digest  # the workbench root the expert named at `start`
    expert: SafeID  # the workbench principal the expert opted in under (R33)
    tool: SafeID  # shown, never branched on: the workbench names no tool
    created_at_utc: AwareDatetime


class LogEntry(Record):
    """One entry of the tool's own log since the previous step, verbatim."""

    channel: SafeID  # e.g. notebook, lst, stdout, rpa
    tag: SafeID | None  # the tool's own event tag
    text: Text


FileKind = Literal["input", "output", "log", "curve", "project_snapshot"]


class CapturedFile(Record):
    name: Annotated[str, Field(min_length=1, max_length=255)]  # display only, never a path
    sha256: BlobRef
    size_bytes: int = Field(ge=0, le=64 * 1024 * 1024)
    kind: FileKind  # project_snapshot is retained as opaque bytes, never unpickled by this reader


class ReadLimits(Record):
    max_steps: int = 10_000
    max_step_bytes: int = 4 * 1024 * 1024
    max_blob_bytes: int = 64 * 1024 * 1024
    max_total_bytes: int = 1024 * 1024 * 1024


class TraceFormatError(ValueError):
    """Not a valid axa.trace.v1 trace. The message names the first violation."""


def read_file(directory_fd: int, name: str, limit: int) -> bytes:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)  # no FIFO hang
    except OSError as exc:
        raise TraceFormatError(f"{name}: {exc.strerror}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise TraceFormatError(f"{name} is not a regular file")
        if info.st_size > limit:
            raise TraceFormatError(f"{name} is larger than {limit} bytes")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(limit + 1)
    finally:
        os.close(fd)
    if len(data) > limit:
        raise TraceFormatError(f"{name} grew past {limit} bytes while read")
    return data


def open_directory(path: Path | str, parent_fd: int | None = None) -> int:
    try:
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    except OSError as exc:
        raise TraceFormatError(f"{path}: {exc.strerror}") from exc


def parse_record[R: Record](kind: type[R], data: bytes, name: str) -> R:
    try:
        return kind.model_validate_json(data)
    except ValidationError as exc:
        raise TraceFormatError(f"{name}: {exc.errors()[0]['loc']} {exc.errors()[0]['msg']}") from exc
