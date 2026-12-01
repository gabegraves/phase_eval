"""Control cohort commitments; expected answers stay outside the review store."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .custody import publish_once, read_bytes
from .records import Digest, Record, SafeID, canonical_bytes

INDEX = Path("review-cohorts/known-truth.v1.json")


class ControlCohort(Record):
    schema_version: Literal["known-truth-cohort.v1"] = "known-truth-cohort.v1"
    expected_labels_sha256: Digest
    reviewer: SafeID
    snapshots: tuple[Digest, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.snapshots)) != len(self.snapshots):
            raise ValueError("Each review control must occur once")
        return self


def read_cohort(store_root: Path) -> ControlCohort | None:
    path = store_root / INDEX
    if not path.exists():
        return None
    return ControlCohort.model_validate_json(read_bytes(path))


def commit_cohort(store_root: Path, record: ControlCohort) -> None:
    """Publish one immutable membership and expected-answer digest, never the answers."""
    path = store_root / INDEX
    data = canonical_bytes(record)
    if not publish_once(path, data) and read_bytes(path) != data:
        raise ValueError("The review control commitment is already fixed")
