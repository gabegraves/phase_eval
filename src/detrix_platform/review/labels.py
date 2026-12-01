"""Rater identity and exposure records shared by review applications."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self

from pydantic import Field, model_validator

from .records import AttemptRef, Digest, Record, SafeID

RaterKind = Literal["expert", "owner", "model_judge"]
Exposure = Literal["blind", "revealed"]


class JudgeIdentity(Record):
    """Present only on model_judge records: which model answered under which frozen prompt.
    Each judge label comes from a fresh tool-less invocation whose whole input is the frozen
    prompt plus one snapshot; `input_sha256` is the sha256 of that exact input payload, and the
    judge script refuses a payload carrying any custody field (PI security directive)."""

    model: str = Field(min_length=1, max_length=200)
    prompt_sha256: Digest
    input_sha256: Digest
    run_id: SafeID
    judge_is_actor_model: bool  # the judge's model produced the episode it judges (KTD11)


class Rater(Record):
    """Stamped by the LabelStore from the authenticated principal, never from the request: the
    kind derives from the principal type and roles (rater_kind_for). No request type has a
    rater or rater_kind field, and extra="forbid" rejects a body that supplies one."""

    principal_id: SafeID
    kind: RaterKind
    judge: JudgeIdentity | None = None

    @model_validator(mode="after")
    def judge_iff_model(self) -> Self:
        if (self.kind == "model_judge") != (self.judge is not None):
            raise ValueError("a model_judge rater names its judge identity, and only it does")
        return self


class AIReview(Record):
    """Server records of AI grade exposure when a person saves a decision."""

    owner_saw_ai_grade: bool
    agent_label_id: Digest | None
    agent_label_existed: bool | None
    group: Literal["blind", "checked"]
    after_ai_reveal: bool
    blind_peer_ai_seen: bool = False
    action: Literal["independent", "confirm", "correct"]


class Assignment(Record):
    """Which human raters review which agent answers of a pattern (root). Written by the admin
    owner. The snapshots are the review cohort the reveal waits on; a snapshot frozen later
    (export, refit, judge) never joins it (Build D12)."""

    schema_version: Literal["assignment.v1"] = "assignment.v1"
    root: AttemptRef
    raters: tuple[SafeID, ...] = Field(min_length=1)
    snapshots: tuple[Digest, ...] = Field(min_length=1)  # agent_answer snapshots of this root
    assigned_by: SafeID
    created_at_utc: datetime


class RevealState(Record):
    root: AttemptRef
    principal_id: SafeID
    signed_off: bool  # this rater signed off every snapshot of the latest assignment's cohort
    pending_raters: tuple[SafeID, ...]  # assigned raters who have not signed off yet
    revealed: bool  # reference and other raters' labels visible to this rater


class RevealOpened(Record):
    """The first time the store saw this rater's reveal condition hold for the root (W2 labels)."""

    root: AttemptRef
    principal_id: SafeID
    opened_at_utc: datetime


class ExposureDeclaration(Record):
    """An owner's statement that a principal has seen a root's reference outside the workbench
    (the hackathon owner has seen every demo reference). Append-only under
    exposure-declarations/<root>/, latest governs. Written by LabelStore.declare_exposure."""

    schema_version: Literal["exposure-declaration.v1"] = "exposure-declaration.v1"
    principal_id: SafeID
    root: AttemptRef
    exposed: Literal[True] = True
    reason: str = Field(min_length=1, max_length=2000)
    declared_by: SafeID
    created_at_utc: datetime
