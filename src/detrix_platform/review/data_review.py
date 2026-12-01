"""Version-bound data-use records. A decision never authorizes execution."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .records import Digest, Record, SafeID


class PacketFile(Record):
    name: SafeID
    title: str
    sha256: Digest
    media_type: Literal["application/json", "text/plain", "text/markdown"]


class PacketItem(Record):
    snapshot: Digest
    title: str
    context: str
    candidates: str
    result: str


class AuditCheck(Record):
    check_id: SafeID
    title: str
    status: Literal["PASS", "FAIL", "MISSING_EVIDENCE", "NOT_RUN", "NOT_APPLICABLE"]
    evidence: str
    next_step: str


class DataPacket(Record):
    schema_version: Literal["data-review-packet.v1"] = "data-review-packet.v1"
    dataset_version: SafeID
    title: str
    purpose: str
    approval_scope: str
    facts: dict[str, str]
    items: tuple[PacketItem, ...] = Field(min_length=1)
    checks: tuple[AuditCheck, ...]
    files: tuple[PacketFile, ...] = Field(min_length=1)
    training_authorized: Literal[False] = False
    execution_authorized: Literal[False] = False


class DiagnosticPacket(DataPacket):
    """Separate failure review. No decision here can authorize data use."""

    schema_version: Literal["diagnostic-review-packet.v1"] = "diagnostic-review-packet.v1"


class DataDecisionRequest(Record):
    submission_id: SafeID
    supersedes: Digest | None = None
    decision: Literal["hold", "cannot_assess", "request_changes", "approve_evaluation"]
    note: str = Field(max_length=8000)
    reviewed_packet: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def approval_requires_review(self):
        if self.decision == "approve_evaluation" and not self.reviewed_packet:
            raise ValueError("Confirm that you reviewed this exact packet before approving its data use.")
        if self.decision == "request_changes" and not self.note.strip():
            raise ValueError("Describe the changes needed.")
        if self.decision == "cannot_assess" and not self.note.strip():
            raise ValueError("Describe what you cannot assess or what evidence is missing.")
        return self


class DataDecision(DataDecisionRequest):
    schema_version: Literal["data-review-decision.v1"] = "data-review-decision.v1"
    packet_sha256: Digest
    dataset_version: SafeID
    approval_scope: str
    decided_by: SafeID
    created_at_utc: datetime
    training_authorized: Literal[False] = False
    execution_authorized: Literal[False] = False


class TrainingSelection(Record):
    run_id: SafeID
    use: Literal["sft_target", "rl_train", "sft_correction_records"]
    manifest_sha256: Digest
    selected_sha256: Digest
    # Every included episode links to its frozen scientific review, not just a spot check.
    episodes: dict[SafeID, Digest] = Field(min_length=1)
    feedback_sha256: tuple[Digest, ...] = ()


class TrainingPacket(DataPacket):
    schema_version: Literal["data-review-packet.v2"] = "data-review-packet.v2"
    training_selection: TrainingSelection


class TrainingDecisionRequest(DataDecisionRequest):
    decision: Literal["hold", "cannot_assess", "request_changes", "approve_training"]

    @model_validator(mode="after")
    def training_requires_review(self):
        if self.decision == "approve_training" and not self.reviewed_packet:
            raise ValueError("Confirm that you reviewed this exact packet before approving its training use.")
        return self


class TrainingDecision(TrainingDecisionRequest):
    schema_version: Literal["data-review-decision.v2"] = "data-review-decision.v2"
    packet_sha256: Digest
    dataset_version: SafeID
    approval_scope: str
    training_selection: TrainingSelection
    decided_by: SafeID
    created_at_utc: datetime
    training_authorized: bool = Field(strict=True)
    execution_authorized: Literal[False] = False

    @model_validator(mode="after")
    def consistent_permission(self):
        if self.training_authorized != (self.decision == "approve_training"):
            raise ValueError("Training permission must match the recorded decision")
        return self
