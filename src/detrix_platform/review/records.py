"""Record primitives every review store shares: frozen records, their one canonical byte form, and
the browser's cumulative review timing.

Moved verbatim from phaseeval.workbench.model (base 8e4534e6), which re-imports them so every
record class keeps one identity.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal, NewType, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

HEX64 = r"^[0-9a-f]{64}$"
SafeID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")]
Digest = Annotated[str, Field(pattern=HEX64)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def canonical_bytes(record: BaseModel) -> bytes:
    """The one serialization every digest is taken over (same form as AttemptStore today)."""
    return (
        json.dumps(record.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode("utf-8")


# Float rounding between the browser's millisecond clocks and these checks.
TIMING_TOLERANCE_SECONDS = 0.01


class ReviewTiming(Record):
    """The browser's cumulative activity estimate for one review session of one snapshot (or
    GIWAXS packet), copied onto each expert record saved during it. Cumulative within review_id,
    never a per-record duration, so a summary takes one value per review_id and principal and
    never sums the copies. Client-reported, not verified labor; the record's own created_at_utc
    stays the server's time. Active time counts only while the loaded review is visible and
    focused and the last pointer, key, scroll or focus event is under idle_timeout_seconds old."""

    schema_version: Literal["review-timing.v1"] = "review-timing.v1"
    review_id: SafeID
    snapshot: Digest
    started_at_utc: AwareDatetime
    ended_at_utc: AwareDatetime
    active_seconds: float = Field(ge=0, allow_inf_nan=False)
    method: Literal["foreground-idle-v1"] = "foreground-idle-v1"
    idle_timeout_seconds: Literal[120] = 120

    @model_validator(mode="after")
    def within_its_window(self) -> Self:
        elapsed = (self.ended_at_utc - self.started_at_utc).total_seconds()
        if elapsed < 0:
            raise ValueError("a review session ends after it starts")
        if self.active_seconds > elapsed + TIMING_TOLERANCE_SECONDS:
            raise ValueError("active seconds exceed the session's elapsed time")
        return self


AttemptDigest = NewType("AttemptDigest", str)
BlobDigest = NewType("BlobDigest", str)
AttemptRef = Annotated[AttemptDigest, Field(pattern=HEX64)]
BlobRef = Annotated[BlobDigest, Field(pattern=HEX64)]


def digest_of(record: BaseModel) -> AttemptDigest:
    return AttemptDigest(hashlib.sha256(canonical_bytes(record)).hexdigest())


def _absent(value: object) -> bool:
    return value is None


# Omitted timing retains the original canonical bytes and digest.
OptionalTiming = Annotated[ReviewTiming | None, Field(default=None, exclude_if=_absent)]


__all__ = [
    "HEX64",
    "SafeID",
    "Digest",
    "Record",
    "canonical_bytes",
    "TIMING_TOLERANCE_SECONDS",
    "ReviewTiming",
    "AttemptDigest",
    "BlobDigest",
    "AttemptRef",
    "BlobRef",
    "digest_of",
    "OptionalTiming",
]
