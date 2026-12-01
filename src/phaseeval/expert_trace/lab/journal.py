"""The only writer of a trace directory (format owner and reader: axa/expert_trace/record.py).

Target path: src/axa/expert_trace/lab/journal.py (public, lab side). Runs on the lab's machine inside
the tool's own interpreter, so it is stdlib only: GSAS-II's Python has neither pydantic nor the
axa package. `axa-trace install gsasii` copies this file beside the exporter as
axa_trace_journal.py. A recorder builds a plain-dict step draft and calls `append`.

One trace directory, in the lab's own store (never sent anywhere):

    trace.json            the header, written once with O_EXCL
    steps/000000.json     one step per file, published with link(2), never rewritten
    blobs/<sha256>        content-addressed tool files
    recorder.log          recorder errors; the workbench never reads it

Invariants:
- A published step is never rewritten or deleted: link(2) of a fsynced temp file fails if the
  name exists.
- Blobs are written before the step naming them, so a crash leaves a whole step or orphan blobs,
  never a step naming a missing blob.
- Concurrent appends (a Profex batch runs several wrapped BGMN processes) are ordered by the link
  race: the loser re-reads the head and retries as seq+1. There is no lock file to wedge.
- A draft whose state_sha256 equals the head's writes nothing: re-capture is not a step.
- A recorder never breaks its tool: `guarded` turns any exception into a recorder.log line.
- No pointer file in the project directory means no active trace: recorders pass through. The
  pointer exists only after the expert ran `start_trace`, the capture-side opt-in.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = "axa.trace.v1"
POINTER_NAME = "axa-trace.json"
# The reader's bounds (axa.expert_trace.record: StepRecord fields and ReadLimits). The journal cuts
# every step to them before publishing, so it never writes a step the reader would refuse;
# test_expert_trace drives a maximal draft through read_trace to keep the two in step.
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_STEP_BYTES = 4 * 1024 * 1024
MAX_LOG = 5000
MAX_TEXT = 4000
MAX_COMMENT = 20_000
MAX_PHASES = 64
MAX_DATA_FILES = 16
MAX_FILES = 256
MAX_REFINED = 5000
_STEP_NAME = re.compile(r"^(\d{6})\.json$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_APPEND_TRIES = 64


@dataclass(frozen=True)
class ActiveTrace:
    trace_dir: Path
    trace_id: str


@dataclass(frozen=True)
class Appended:
    seq: int
    step_sha256: str


@dataclass(frozen=True)
class Unchanged:
    head_seq: int


@dataclass(frozen=True)
class Failed:
    detail: str


AppendOutcome = Appended | Unchanged | Failed


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def digest(value: Any) -> str:
    """sha256 of a value's canonical JSON: what a recorder's state_sha256 is taken over."""
    return hashlib.sha256(canonical_json(value)).hexdigest()


def absent(reason: str) -> dict[str, str]:
    """A value the tool did not record, with the reason (record.Absent)."""
    return {"absent": reason}


def read_file(path: Path, max_bytes: int = MAX_FILE_BYTES) -> bytes:
    """A tool file's bytes: a regular file, not followed through a symlink, at most max_bytes."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # a FIFO never blocks the tool
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{path.name} is not a regular file")
        if info.st_size > max_bytes:
            raise ValueError(f"{path.name} is larger than {max_bytes} bytes")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(max_bytes + 1)
    finally:
        os.close(fd)
    if len(data) > max_bytes:
        raise ValueError(f"{path.name} grew past {max_bytes} bytes while read")
    return data


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_temp(directory: Path, data: bytes) -> Path:
    tmp = directory / f".tmp-{os.getpid()}-{secrets.token_hex(8)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return tmp


def start_trace(
    project_dir: Path, traces_dir: Path, *, root: str, expert: str, tool: str, now: Callable[[], str] = utc_now
) -> ActiveTrace:
    """The expert's capture-side opt-in for one project: creates the trace directory and the
    pointer that switches the recorders on. Refuses when the project already has a pointer."""
    if not re.fullmatch(r"[0-9a-f]{64}", root):
        raise ValueError("root is the 64-hex digest of a workbench root")
    for name, value in (("expert", expert), ("tool", tool)):
        if not _SAFE_ID.fullmatch(value):
            raise ValueError(f"{name} must be a safe identifier")
    trace_id = f"{tool}-{secrets.token_hex(6)}"
    trace_dir = traces_dir.resolve() / trace_id
    (trace_dir / "steps").mkdir(parents=True, mode=0o700)
    (trace_dir / "blobs").mkdir(mode=0o700)
    header = {"schema_version": SCHEMA, "trace_id": trace_id, "root": root, "expert": expert,
              "tool": tool, "created_at_utc": now()}
    fd = os.open(trace_dir / "trace.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(canonical_json(header))
    pointer = os.open(Path(project_dir) / POINTER_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(pointer, "wb") as handle:
        handle.write(canonical_json({"trace_dir": str(trace_dir), "trace_id": trace_id}))
    return ActiveTrace(trace_dir, trace_id)


def active_trace(project_dir: Path) -> ActiveTrace | None:
    """The trace this project records into, or None: the expert has not started one here."""
    try:
        pointer = json.loads(read_file(Path(project_dir) / POINTER_NAME, 64 * 1024))
    except FileNotFoundError:
        return None
    trace_dir = Path(pointer["trace_dir"])
    header = json.loads(read_file(trace_dir / "trace.json", 64 * 1024))
    if header["trace_id"] != pointer["trace_id"]:
        raise ValueError("the project pointer and the trace header disagree")
    return ActiveTrace(trace_dir, header["trace_id"])


def _head(trace: ActiveTrace) -> tuple[int, bytes] | None:
    seqs = [int(m[1]) for name in os.listdir(trace.trace_dir / "steps") if (m := _STEP_NAME.match(name))]
    if not seqs:
        return None
    seq = max(seqs)
    return seq, read_file(trace.trace_dir / "steps" / f"{seq:06d}.json", MAX_STEP_BYTES)


def head(trace: ActiveTrace) -> dict[str, Any] | None:
    """The highest published step, or None. Recorders read its `cursor`."""
    found = _head(trace)
    return None if found is None else json.loads(found[1])


def put_blob(trace: ActiveTrace, data: bytes) -> str:
    """Writes blobs/<sha256> unless present. Returns the sha256."""
    sha = hashlib.sha256(data).hexdigest()
    blobs = trace.trace_dir / "blobs"
    target = blobs / sha
    if not target.exists():
        tmp = _write_temp(blobs, data)
        os.replace(tmp, target)
        _fsync_dir(blobs)
    return sha


def bounded(draft: dict[str, Any]) -> dict[str, Any]:
    """The draft cut to the reader's bounds. Every cut is named in the step's own log (channel
    "recorder"), so a trace never holds a step the reader refuses and never loses data silently."""
    notes: list[str] = []
    files = [f for f in draft["files"] if f["size_bytes"] <= MAX_FILE_BYTES]
    notes += [f"{f['name']} ({f['size_bytes']} bytes) is larger than {MAX_FILE_BYTES} bytes and was not kept"
              for f in draft["files"] if f["size_bytes"] > MAX_FILE_BYTES]
    if len(files) > MAX_FILES:
        notes.append(f"{len(files) - MAX_FILES} files beyond {MAX_FILES} were not kept")
        files = files[:MAX_FILES]
    fit = draft["fit"]
    if fit is not None:
        if fit.get("curve") is not None and fit["curve"] not in {f["sha256"] for f in files if f["kind"] == "curve"}:
            fit = fit | {"curve": None}
        if len(fit["refined"]) > MAX_REFINED:
            notes.append(f"{len(fit['refined']) - MAX_REFINED} refined parameter names beyond {MAX_REFINED} were not kept")
            fit = fit | {"refined": fit["refined"][:MAX_REFINED]}
    comment = draft["comment"]
    if comment is not None and len(comment) > MAX_COMMENT:
        notes.append(f"the comment was cut from {len(comment)} to {MAX_COMMENT} characters")
        comment = comment[:MAX_COMMENT]
    phases, data_files = draft["phases"], draft["data_files"]
    if len(phases) > MAX_PHASES:
        notes.append(f"{len(phases) - MAX_PHASES} phases beyond {MAX_PHASES} were not kept")
        phases = phases[:MAX_PHASES]
    if len(data_files) > MAX_DATA_FILES:
        notes.append(f"{len(data_files) - MAX_DATA_FILES} data files beyond {MAX_DATA_FILES} were not kept")
        data_files = data_files[:MAX_DATA_FILES]
    log = [e | {"text": e["text"][:MAX_TEXT]} for e in draft["log"]]
    room = MAX_LOG - len(notes) - 2
    if len(log) > room:
        notes.append(f"{len(log) - room} earlier log entries were not kept")
        log = log[-room:]
    out = draft | {"files": files, "fit": fit, "comment": comment, "phases": phases, "data_files": data_files}

    def with_log(entries: list[dict[str, Any]], extra: list[str]) -> dict[str, Any]:
        return out | {"log": entries + [{"channel": "recorder", "tag": None, "text": n[:MAX_TEXT]} for n in extra]}

    result = with_log(log, notes)
    while len(canonical_json(result)) > MAX_STEP_BYTES - 4096 and log:  # leave room for the journal's fields
        log = log[len(log) // 4 + 1:]
        result = with_log(log, [*notes, "earlier log entries were dropped to keep the step under the size bound"])
    return result


def append(trace: ActiveTrace, draft: dict[str, Any], *, now: Callable[[], str] = utc_now) -> AppendOutcome:
    """Publishes one step built from `draft` (a StepRecord minus trace_id, seq, previous,
    captured_at_utc and schema_version, which the journal owns), cut to the reader's bounds."""
    draft = bounded(draft)
    steps = trace.trace_dir / "steps"
    for _ in range(_APPEND_TRIES):
        found = _head(trace)
        if found is not None and json.loads(found[1])["state_sha256"] == draft["state_sha256"]:
            return Unchanged(found[0])
        seq = 0 if found is None else found[0] + 1
        previous = None if found is None else hashlib.sha256(found[1]).hexdigest()
        body = canonical_json({**draft, "schema_version": SCHEMA, "trace_id": trace.trace_id, "seq": seq,
                               "previous": previous, "captured_at_utc": now()})
        tmp = _write_temp(steps, body)
        try:
            os.link(tmp, steps / f"{seq:06d}.json")
        except FileExistsError:
            continue
        finally:
            tmp.unlink()
        _fsync_dir(steps)
        return Appended(seq, hashlib.sha256(body).hexdigest())
    return Failed("append contention: the head kept moving")


def step(trace: ActiveTrace, seq: int) -> dict[str, Any] | None:
    """Published step `seq`, or None."""
    try:
        return json.loads(read_file(trace.trace_dir / "steps" / f"{seq:06d}.json", MAX_STEP_BYTES))
    except FileNotFoundError:
        return None


def record(project_dir: Path, build: Callable[[ActiveTrace], dict[str, Any]]) -> AppendOutcome | None:
    """A recorder's one entry: find the project's trace and append build(trace). Never raises into
    the tool: an unusable pointer (a moved trace share, a truncated file) is reported on stderr and
    returned as Failed; with no pointer it records nothing and returns None."""
    try:
        trace = active_trace(project_dir)
    except Exception as exc:  # noqa: BLE001 - the tool must keep working
        sys.stderr.write(f"axa-trace: the project's trace pointer is unusable, nothing recorded: {exc}\n")
        return Failed(f"the project's trace pointer is unusable: {type(exc).__name__}: {exc}")
    return guarded(trace, lambda t: append(t, build(t)))


def guarded(trace: ActiveTrace | None, capture: Callable[[ActiveTrace], AppendOutcome]) -> AppendOutcome | None:
    """Runs a capture so it can never break the tool. None when no trace is active."""
    if trace is None:
        return None
    try:
        return capture(trace)
    except Exception as exc:  # noqa: BLE001 - the tool must keep working whatever the recorder does
        with open(trace.trace_dir / "recorder.log", "a", encoding="utf-8") as log:
            log.write(f"{utc_now()} {type(exc).__name__}: {exc}\n{traceback.format_exc()}\n")
        return Failed(f"{type(exc).__name__}: {exc}")
