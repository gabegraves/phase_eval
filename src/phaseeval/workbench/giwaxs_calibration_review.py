"""Owner acceptance of a source reproduction, never calibration or data-use approval."""
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from phaseeval.giwaxs import CalibrationAudit, FileRef
from .model import Digest, Record, ReviewTiming, SafeID, canonical_bytes
from .store import _publish_once


class CalibrationReviewRequest(Record):
    submission_id: SafeID
    supersedes: SafeID | None = None
    audit_sha256: Digest
    decision: Literal['accept_reproduction', 'request_changes', 'cannot_assess']
    note: str = Field(min_length=1, max_length=4000)
    reviewed_scope: bool = Field(default=False, strict=True)
    timing: ReviewTiming

    @model_validator(mode='after')
    def explicit_scope(self):
        if not self.note.strip():
            raise ValueError('Explain your source-review decision.')
        if self.decision == 'accept_reproduction' and not self.reviewed_scope:
            raise ValueError('Confirm the limited source-reproduction scope before accepting.')
        return self


class CalibrationReview(CalibrationReviewRequest):
    schema_version: Literal['giwaxs-calibration-review.v1'] = 'giwaxs-calibration-review.v1'
    packet_sha256: Digest
    audit_file: str
    principal_id: SafeID
    created_at_utc: datetime
    scope: Literal['deposited_geometry_method_review'] = 'deposited_geometry_method_review'
    calibration_accuracy_approved: Literal[False] = False
    scientific_qualified: Literal[False] = False
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False
    execution_authorized: Literal[False] = False


class CalibrationAuditReference(FileRef):
    report: CalibrationAudit


class CalibrationReviewExport(Record):
    schema_version: Literal['giwaxs-calibration-review-export.v1'] = 'giwaxs-calibration-review-export.v1'
    packet_sha256: Digest
    audit: CalibrationAuditReference | None
    items: list[CalibrationReview]
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False
    execution_authorized: Literal[False] = False


def history(store, digest, principal):
    from harness.agent.evidence import checked_bytes
    root = store.root / 'giwaxs-calibration-reviews' / digest / principal.principal_id
    rows, seen, name = [], set(), 'first.json'
    while (root / name).exists():
        row = CalibrationReview.model_validate_json(checked_bytes(root, name))
        if (row.packet_sha256 != digest or row.principal_id != principal.principal_id
                or row.timing.snapshot != digest or row.submission_id in seen
                or row.supersedes != (rows[-1]['submission_id'] if rows else None)):
            raise ValueError('Invalid source-review history')
        checked_bytes(store.root, row.audit_file, row.audit_sha256)
        seen.add(row.submission_id)
        rows.append(row.model_dump(mode='json'))
        name = 'after-' + row.submission_id + '.json'
    return rows


def save(store, digest, principal, audit, request):
    rows = history(store, digest, principal)
    body = request.model_dump(mode='json')
    # An exact retry returns the original record even if a later audit is installed.
    for row in rows:
        if row['submission_id'] == request.submission_id:
            if any(row[key] != value for key, value in body.items()):
                raise HTTPException(409, 'Submission already identifies a different source review')
            return row
    if audit is None or request.audit_sha256 != audit['sha256']:
        raise HTTPException(409, 'Calibration evidence changed. Reload and review the current report.')
    if request.supersedes != (rows[-1]['submission_id'] if rows else None):
        raise HTTPException(409, 'Source review changed. Reload before saving.')
    row = CalibrationReview(**body, packet_sha256=digest, audit_file=audit['file'],
        principal_id=principal.principal_id, created_at_utc=datetime.now(UTC))
    name = 'after-' + request.supersedes + '.json' if request.supersedes else 'first.json'
    path = store.root / 'giwaxs-calibration-reviews' / digest / principal.principal_id / name
    if not _publish_once(path, canonical_bytes(row)):
        return save(store, digest, principal, audit, request)
    return row.model_dump(mode='json')
