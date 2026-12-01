"""The neutral trace format axa.trace.v1 and its only reader.

Target path: src/axa/expert_trace/record.py (public). The lab-side journal (axa/expert_trace/lab/journal.py)
is the only writer; this module owns the shape and is the workbench's one parser boundary for
trace capture. The owner's data shape: one trace is an ordered list of tool-state snapshots,
each with the tool's own log entries and an optional expert comment.

Every byte under a trace directory is untrusted: the expert, a recorder bug, or anyone with write
access to the lab share can change it. `read_trace` is a pure function of those bytes and checks,
never trusts: regular files only, no symlinks, size and count caps, strict JSON, contiguous seq,
the hash chain, every blob's hash. A tool file name is display text and never becomes a path.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from detrix_platform.review.trace import (  # noqa: F401  re-export existing PhaseEval names
    TRACE_SCHEMA,
    Absent,
    CapturedFile,
    Count,
    FileKind,
    Finite,
    Flag,
    LogEntry,
    Num,
    ReadLimits,
    Text,
    TraceFormatError,
    TraceHeader,
)
from detrix_platform.review.trace import (
    open_directory as _open_dir,
)
from detrix_platform.review.trace import (
    parse_record as _parse,
)
from detrix_platform.review.trace import (
    read_file as _read,
)
from phaseeval.workbench.model import BlobDigest, BlobRef, Digest, Record, SafeID

_STEP_NAME = re.compile(r"^(\d{6})\.json$")
_BLOB_NAME = re.compile(r"^[0-9a-f]{64}$")


class DataFile(Record):
    """The measured pattern the tool refined against: the step's content binding to the root."""

    name: Annotated[str, Field(min_length=1, max_length=255)]
    sha256: Digest | Absent


class ToolCell(Record):
    a: Num
    b: Num
    c: Num
    alpha: Num
    beta: Num
    gamma: Num


class ToolPhase(Record):
    name: Annotated[str, Field(min_length=1, max_length=128)]  # as the expert named it in the tool
    weight_percent: Num
    weight_percent_error: Num
    cell: ToolCell
    spacegroup_no: Count


class ToolFit(Record):
    # How the intensities were fit, as the tool states it: GSAS-II doPawley and HAP LeBail flags,
    # BGMN weight-fraction GOALs. A Pawley or Le Bail fit carries no phase amounts.
    method: Literal["rietveld", "pawley", "le_bail"] | Absent
    rwp_percent: Num
    rexp_percent: Num
    gof: Num  # never computed here or downstream when the tool did not print it
    converged: Flag
    iterations: Count
    refined: tuple[Annotated[str, Field(max_length=200)], ...] = Field(max_length=5000)
    curve: BlobRef | None  # csv two_theta,observed,calculated,difference[,background]


class StepRecord(Record):
    schema_version: Literal["axa.trace.v1"]
    trace_id: SafeID
    seq: int = Field(ge=0, le=99_999)
    previous: Digest | None  # sha256 of step seq-1's file bytes; None only at seq 0
    state_sha256: Digest  # what the recorder saw; equal to the head's means no new step
    captured_at_utc: AwareDatetime
    tool_version: Annotated[str, Field(max_length=100)]
    recorder_version: Annotated[str, Field(max_length=100)]
    trigger: Literal["export", "script", "wrapped_run", "history"]
    outcome: Literal["refined", "failed", "no_refinement"]
    data_files: tuple[DataFile, ...] = Field(max_length=16)
    phases: tuple[ToolPhase, ...] = Field(max_length=64)
    fit: ToolFit | None
    log: tuple[LogEntry, ...] = Field(max_length=5000)
    comment: Annotated[str, Field(min_length=1, max_length=20_000)] | None
    files: tuple[CapturedFile, ...] = Field(max_length=256)
    cursor: Annotated[str, Field(max_length=200)] | None  # recorder-owned; the workbench ignores it

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.seq == 0) != (self.previous is None):
            raise ValueError("only step 0 has no previous step")
        if self.fit is not None and self.outcome != "refined":
            raise ValueError("only a refined step carries a fit")
        names = [f.name for f in self.files]
        if len(set(names)) != len(names):
            raise ValueError("captured file names are unique within a step")
        if self.fit is not None and self.fit.curve is not None and self.fit.curve not in {
            f.sha256 for f in self.files if f.kind == "curve"
        }:
            raise ValueError("the fit curve is one of the step's curve files")
        return self


class VerifiedStep(Record):
    record: StepRecord
    step_sha256: Digest  # sha256 of the step file's bytes: the next step's `previous`
    step_bytes: bytes  # imported byte for byte as a receipt
    blobs: dict[BlobDigest, bytes]  # every file, including opaque project_snapshot, hash-verified


class VerifiedTrace(Record):
    header: TraceHeader
    steps: tuple[VerifiedStep, ...]  # by seq, chain verified


def read_trace(trace_dir: Path, limits: ReadLimits = ReadLimits()) -> VerifiedTrace:
    """The only reader of a trace directory. A step file whose blobs are missing, a gap in seq,
    a broken chain or a blob whose bytes do not hash to its name is an error; orphan blobs and
    the journal's temp files are ignored."""
    root_fd = _open_dir(trace_dir)
    try:
        header = _parse(TraceHeader, _read(root_fd, "trace.json", 64 * 1024), "trace.json")
        steps_fd, blobs_fd = _open_dir("steps", root_fd), _open_dir("blobs", root_fd)
    finally:
        os.close(root_fd)
    try:
        names = os.listdir(steps_fd)
        seqs = sorted(int(m[1]) for n in names if (m := _STEP_NAME.match(n)))
        if seqs != list(range(len(seqs))):
            raise TraceFormatError("step files are not numbered 0..n-1 without a gap")
        if len(seqs) > limits.max_steps:
            raise TraceFormatError(f"more than {limits.max_steps} steps")
        steps: list[VerifiedStep] = []
        previous: str | None = None
        total = 0
        for seq in seqs:
            name = f"{seq:06d}.json"
            raw = _read(steps_fd, name, limits.max_step_bytes)
            record = _parse(StepRecord, raw, f"steps/{name}")
            if record.seq != seq or record.trace_id != header.trace_id:
                raise TraceFormatError(f"steps/{name} names another seq or trace")
            if record.previous != previous:
                raise TraceFormatError(f"steps/{name} does not chain to step {seq - 1}")
            blobs: dict[BlobDigest, bytes] = {}
            for captured in record.files:
                if captured.sha256 in blobs:
                    continue
                if not _BLOB_NAME.fullmatch(captured.sha256):
                    raise TraceFormatError(f"steps/{name} names a malformed blob")
                remaining = limits.max_total_bytes - total
                if captured.size_bytes > remaining:
                    raise TraceFormatError(f"the trace is larger than {limits.max_total_bytes} bytes")
                data = _read(blobs_fd, captured.sha256, min(limits.max_blob_bytes, remaining))
                if hashlib.sha256(data).hexdigest() != captured.sha256 or len(data) != captured.size_bytes:
                    raise TraceFormatError(f"blob {captured.sha256[:12]} does not match its name or size")
                total += len(data)
                blobs[BlobDigest(captured.sha256)] = data
            total += len(raw)
            if total > limits.max_total_bytes:
                raise TraceFormatError(f"the trace is larger than {limits.max_total_bytes} bytes")
            previous = hashlib.sha256(raw).hexdigest()
            steps.append(VerifiedStep(record=record, step_sha256=previous, step_bytes=raw, blobs=blobs))
        return VerifiedTrace(header=header, steps=tuple(steps))
    finally:
        os.close(steps_fd)
        os.close(blobs_fd)
