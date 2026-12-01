"""Review sessions: the latest cumulative ReviewTiming per principal and review_id.

Moved from phaseeval.workbench.review_sessions (base 8e4534e6). The one change: the session kind is
no longer a closed XRD union. A domain registers its kinds with register_kinds() at import, and a
record or path naming an unregistered kind is refused (the PhaseEval module registers pxrd, giwaxs,
case_review and gixrd).

- The page checkpoints its timing about every 15 seconds of activity, when it is hidden or left,
  and with every expert save. A checkpoint is a client-reported activity estimate: it is not a
  judgment, grants no data use and is not verified labor. Who may write or read one is decided
  by the caller (labels.LabelStore for PXRD raters, giwaxs_routes for the owner's packets,
  case_review for the owner's case review packets, gixrd_review for GIXRD measurements).
- One file per session holds its latest checkpoint. A checkpoint only grows its session: a
  duplicate, late or lagging copy changes nothing and is answered with the saved session, so
  retries and out-of-order arrivals never inflate it, and an idle page writes nothing. The
  session's identity (kind, principal, review_id, snapshot, start, method) never changes.
- A summary takes one session per principal and review_id. Records saved during a session carry
  copies of its cumulative timing, so summing those copies counts the same time repeatedly.
- A PXRD checkpoint can also carry the session's active segments (ReviewSegments, its own file):
  each segment is one interval of counted time, so its start is a resume and its end a pause
  (hidden, blurred, idle limit reached, snapshot left). A later checkpoint keeps each saved segment
  and can only extend the last one or add new ones, so a saved pause or resume never changes. The
  session record and its published schema do not change.

Store layout (under the WorkbenchStore root, 0700):

    review-sessions/<kind>/<principal>/<review_id>.json   ReviewSession, replaced atomically
    review-segments/<kind>/<principal>/<review_id>.json   ReviewSegments, replaced atomically
"""

from __future__ import annotations

import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, AwareDatetime, Field, model_validator

from .custody import CustodyError
from .custody import atomic_write_bytes as _atomic_write_bytes
from .custody import read_bytes as _read_bytes
from .custody import require_directory as _directory
from .records import TIMING_TOLERANCE_SECONDS, Digest, Record, ReviewTiming, SafeID, canonical_bytes

_KINDS: dict[str, None] = {}  # registration order, which the published schema's enum keeps
_KIND_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def register_kinds(*names: str) -> None:
    """A domain names the session kinds its pages write. Registering a kind twice is harmless."""
    for name in names:
        if not _KIND_NAME.fullmatch(name):
            raise ValueError(f"session kind {name!r} is not a lowercase identifier")
    _KINDS.update(dict.fromkeys(names))


def registered_kinds() -> tuple[str, ...]:
    return tuple(_KINDS)


def _known_kind(kind: str) -> str:
    if kind not in _KINDS:
        raise ValueError(f"unknown review session kind {kind!r}: the domain must register it (register_kinds)")
    return kind


def _kinds_enum(schema: dict) -> None:
    schema["enum"] = list(_KINDS)  # read when the schema is generated, after the domain registered its kinds


SessionKind = Annotated[str, AfterValidator(_known_kind), Field(json_schema_extra=_kinds_enum)]
# The page and the server share one computer; a later end is a wrong clock or a forged one.
FUTURE_SKEW_SECONDS = 300
# The page rounds segment bounds to whole milliseconds (start down, end up).
SEGMENT_ROUNDING_SECONDS = 0.002
MAX_SEGMENTS = 2000

# ponytail: the local launcher has one server process. Use a process lock before allowing multiple writers.
_LOCK = threading.Lock()


class ReviewSession(Record):
    schema_version: Literal["review-session.v1"] = "review-session.v1"
    kind: SessionKind
    principal_id: SafeID  # stamped from the authenticated principal
    timing: ReviewTiming  # the latest accepted checkpoint, as the page reported it
    first_received_at_utc: datetime  # server receipt of the session's first checkpoint
    received_at_utc: datetime  # server receipt of the checkpoint that set `timing`


class ActiveSegment(Record):
    """One interval of counted review time: started_at_utc is a resume, ended_at_utc a pause."""

    started_at_utc: AwareDatetime
    ended_at_utc: AwareDatetime

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.ended_at_utc < self.started_at_utc:
            raise ValueError("an active segment ends after it starts")
        return self

    @property
    def seconds(self) -> float:
        return (self.ended_at_utc - self.started_at_utc).total_seconds()


class ReviewSegments(Record):
    """The active segments of one review session, oldest first, as the page last reported them."""

    schema_version: Literal["review-segments.v1"] = "review-segments.v1"
    kind: SessionKind
    principal_id: SafeID
    review_id: SafeID
    snapshot: Digest
    segments: tuple[ActiveSegment, ...] = Field(min_length=1, max_length=MAX_SEGMENTS)


def _check_segments(timing: ReviewTiming, segments: tuple[ActiveSegment, ...]) -> None:
    """Segments are ordered, do not overlap, stay inside the session window and do not add up to
    more than its active time. Their sum can be smaller: time counted before a page sent segments."""
    slack = SEGMENT_ROUNDING_SECONDS
    previous = None
    for segment in segments:
        if (segment.started_at_utc - timing.started_at_utc).total_seconds() < -slack:
            raise ValueError("an active segment starts before its session")
        if (segment.ended_at_utc - timing.ended_at_utc).total_seconds() > slack:
            raise ValueError("an active segment ends after its session")
        if previous is not None and (segment.started_at_utc - previous.ended_at_utc).total_seconds() < -slack:
            raise ValueError("active segments overlap or are out of order")
        previous = segment
    if sum(s.seconds for s in segments) > timing.active_seconds + TIMING_TOLERANCE_SECONDS + slack * len(segments):
        raise ValueError("active segments add up to more than the session's active time")


def _keeps(saved: tuple[ActiveSegment, ...], new: tuple[ActiveSegment, ...]) -> bool:
    """The new list keeps each saved segment. Only the last saved one may end later."""
    if len(new) < len(saved):
        return False
    if not saved:
        return True
    last = len(saved) - 1
    return (new[:last] == saved[:last] and new[last].started_at_utc == saved[last].started_at_utc
            and new[last].ended_at_utc >= saved[last].ended_at_utc)


def _segments_path(root: Path, kind: SessionKind, principal_id: str, review_id: str) -> Path:
    _known_kind(kind)
    return root / "review-segments" / kind / principal_id / f"{review_id}.json"


def segments(root: Path, kind: SessionKind, principal_id: str, review_id: str) -> tuple[ActiveSegment, ...]:
    """The saved segments of one session; empty when the page sent none."""
    path = _segments_path(root, kind, principal_id, review_id)
    if not os.path.lexists(path):
        return ()
    for directory in (path.parent.parent.parent, path.parent.parent, path.parent):
        _directory(directory)
    found = ReviewSegments.model_validate_json(_read_bytes(path))
    if (found.kind, found.principal_id, found.review_id) != (kind, principal_id, review_id):
        raise CustodyError("review segments disagree with their path")
    return found.segments


def _identity(timing: ReviewTiming) -> tuple[object, ...]:
    return (timing.review_id, timing.snapshot, timing.started_at_utc, timing.method, timing.idle_timeout_seconds)


def _directory_of(root: Path, kind: SessionKind, principal_id: str) -> Path:
    _known_kind(kind)
    return root / "review-sessions" / kind / principal_id


def _read(path: Path, kind: SessionKind, principal_id: str) -> ReviewSession | None:
    if not os.path.lexists(path):
        return None
    for directory in (path.parent.parent.parent, path.parent.parent, path.parent):
        _directory(directory)
    session = ReviewSession.model_validate_json(_read_bytes(path))
    if (session.kind, session.principal_id, f"{session.timing.review_id}.json") != (kind, principal_id, path.name):
        raise CustodyError("a review session disagrees with its path")
    return session


def checkpoint(
    root: Path, kind: SessionKind, principal_id: str, timing: ReviewTiming, received: datetime,
    new_segments: tuple[ActiveSegment, ...] | None = None,
) -> ReviewSession:
    """Grow the session to `timing`, or return it unchanged when `timing` adds no active time.
    With `new_segments` (PXRD pages), also replace the session's segments, which must keep each
    saved one; None (a timing copy on a record) leaves them as they are.
    Raises ValueError when review_id names another session, or when the checkpoint ends in the
    future, ends before the saved one or gains more active time than elapsed since it, or when
    the segments are not valid or drop or change a saved segment."""
    if (timing.ended_at_utc - received).total_seconds() > FUTURE_SKEW_SECONDS:
        raise ValueError("a review session cannot end in the future")
    path = _directory_of(root, kind, principal_id) / f"{timing.review_id}.json"
    with _LOCK:
        saved = _read(path, kind, principal_id)
        if saved is not None:
            old = saved.timing
            if _identity(old) != _identity(timing):
                raise ValueError("review_id already names another review session")
            if timing.active_seconds <= old.active_seconds:
                return saved
            gained = timing.active_seconds - old.active_seconds
            elapsed = (timing.ended_at_utc - old.ended_at_utc).total_seconds()
            if elapsed < 0 or gained > elapsed + TIMING_TOLERANCE_SECONDS:
                raise ValueError("a checkpoint gains more active time than elapsed since the saved one")
        if new_segments is not None:
            if len(new_segments) > MAX_SEGMENTS:
                raise ValueError("too many active segments")
            _check_segments(timing, new_segments)
            if not _keeps(segments(root, kind, principal_id, timing.review_id), new_segments):
                raise ValueError("a checkpoint drops or changes a saved active segment")
        session = ReviewSession(
            kind=kind,
            principal_id=principal_id,
            timing=timing,
            first_received_at_utc=saved.first_received_at_utc if saved else received,
            received_at_utc=received,
        )
        if new_segments:
            record = ReviewSegments(kind=kind, principal_id=principal_id, review_id=timing.review_id,
                                    snapshot=timing.snapshot, segments=new_segments)
            _atomic_write_bytes(_segments_path(root, kind, principal_id, timing.review_id), canonical_bytes(record))
        _atomic_write_bytes(path, canonical_bytes(session))
        return session


def sessions(root: Path, kind: SessionKind, principal_id: str) -> tuple[ReviewSession, ...]:
    """This principal's sessions of one kind, ordered by review_id."""
    directory = _directory_of(root, kind, principal_id)
    if not os.path.lexists(directory):
        return ()
    _directory(directory)
    names = sorted(n for n in os.listdir(directory) if n.endswith(".json") and not n.startswith("."))
    found = (_read(directory / name, kind, principal_id) for name in names)
    return tuple(s for s in found if s is not None)


def principals(root: Path, kind: SessionKind) -> tuple[str, ...]:
    """Every principal with a session of this kind, for owner exports."""
    _known_kind(kind)
    directory = root / "review-sessions" / kind
    if not os.path.lexists(directory):
        return ()
    _directory(directory)
    return tuple(sorted(n for n in os.listdir(directory) if not n.startswith(".")))
