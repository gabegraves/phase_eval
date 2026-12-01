"""Import agent grades and record human exposure. No function calls a model."""
from __future__ import annotations

import argparse
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field, TypeAdapter, model_validator

from phaseeval.api.auth import Principal, PrincipalType
from .labels import AIReview, ExposureLedger, LabelStore, SignOff, SignOffRequest, read_records
from .model import Digest, Record, SafeID, canonical_bytes, digest_of
from .store import CustodyError, _publish_once, _read_bytes
from . import control_reviews

VERSION = "agent-label-flow.v4"
Verdict = Literal["pass", "fail", "cannot_assess"]
TO_SIGNOFF = {"pass": "would_sign", "fail": "would_not_sign", "cannot_assess": "unresolved"}
_digest = TypeAdapter(Digest).validate_python


class AgentRater(Record):
    principal_id: SafeID
    kind: Literal["agent"] = "agent"
    model: str = Field(min_length=1, max_length=200)


class Judgment(Record):
    criterion: SafeID
    target: str = Field(min_length=1, max_length=500)
    verdict: Verdict
    reason: str = Field(min_length=1, max_length=8000)
    phase_id: SafeID | None = None


class AgentGradeInput(Record):
    snapshot: Digest
    rater_id: SafeID
    model: str = Field(min_length=1, max_length=200)
    rubric_version: SafeID
    run_id: SafeID
    created_at_utc: AwareDatetime
    verdict: Verdict
    reason: str = Field(min_length=1, max_length=8000)
    judgments: tuple[Judgment, ...] = ()

    @model_validator(mode="after")
    def nonblank(self):
        if not self.reason.strip() or not self.model.strip() or any(not j.reason.strip() for j in self.judgments):
            raise ValueError("A grade needs a model name and a reason for each judgment")
        return self


class AgentGrade(Record):
    schema_version: Literal["agent-grade.v1"] = "agent-grade.v1"
    snapshot: Digest
    rater: AgentRater
    rubric_version: SafeID
    run_id: SafeID
    created_at_utc: AwareDatetime
    verdict: Verdict
    reason: str
    judgments: tuple[Judgment, ...] = ()
    source_signoff_sha256: Digest | None = None


class AgentImport(Record):
    schema_version: Literal["agent-grade-import.v1"] = "agent-grade-import.v1"
    grades: tuple[AgentGradeInput, ...] = Field(min_length=1)


class GradeExposure(Record):
    schema_version: Literal["agent-grade-exposure.v1"] = "agent-grade-exposure.v1"
    snapshot: Digest
    principal_id: SafeID
    agent_label_id: Digest
    shown_at_utc: datetime


def blind_snapshots() -> frozenset[str]:
    configured = os.environ.get("PHASEEVAL_BLIND_SET")
    if not configured:
        return frozenset()
    path = Path(configured)
    if not path.is_absolute():
        raise ValueError("PHASEEVAL_BLIND_SET must be an absolute file path")
    raw = json.loads(_read_bytes(path))
    values = raw["blind_snapshots"]
    if not isinstance(values, list) or len(set(values)) != len(values):
        raise ValueError("The blind set must list unique snapshot ids")
    return frozenset(_digest(value) for value in values)


def enabled(labels: LabelStore) -> bool:
    return bool(os.environ.get("PHASEEVAL_BLIND_SET")) or (labels._root / "agent-grades").exists()


def blind_reveal_rule() -> str:
    # Hide every blind AI grade until all blind expert labels are saved.
    rule = os.environ.get("PHASEEVAL_BLIND_REVEAL", "all_blind_saved")
    if rule not in ("all_blind_saved", "per_attempt"):
        raise ValueError("PHASEEVAL_BLIND_REVEAL must be all_blind_saved or per_attempt")
    return rule


def blind_hidden(labels: LabelStore, principal: Principal, digest: str) -> bool:
    rule = blind_reveal_rule()
    blind = blind_snapshots()
    if digest not in blind:
        return False
    scope = blind if rule == "all_blind_saved" else {digest}
    return not all(labels.own_signoff(principal, item) is not None for item in scope)


def _human_ids() -> set[str]:
    human = set(os.environ.get("PHASEEVAL_AI_REVIEWERS", "").split(","))
    registry = os.environ.get("AXA_API_PRINCIPALS_FILE")
    if registry:
        raw = json.loads(_read_bytes(Path(registry)))
        human.update(p["principal_id"] for p in raw["principals"] if p["principal_type"] == "user")
    return human


def grades(labels: LabelStore, digest: str) -> tuple[AgentGrade, ...]:
    return read_records(labels._root / "agent-grades" / _digest(digest), AgentGrade)


def import_grades(labels: LabelStore, packet: AgentImport) -> dict:
    """The trusted local import sets the agent kind. Validate all rows before writing."""
    rows = []
    human = _human_ids()
    # Decision D11 (W117, 2026-11-24): a known-truth control gets its AI grade from the same pipeline
    # and on the same terms as a checked attempt, so the grade does not tell the groups apart.
    for item in packet.grades:
        if item.rater_id in human:
            raise ValueError("An agent rater id must not name a configured human")
        found = labels._snapshot(item.snapshot)
        if found.kind != "agent_answer":
            raise ValueError("An agent grade needs an agent-answer snapshot")
        phase_ids = {phase.phase_id for phase in found.phases}
        if any(j.phase_id is not None and j.phase_id not in phase_ids for j in item.judgments):
            raise ValueError("A judgment names an unknown phase")
        row = AgentGrade(**item.model_dump(exclude={"rater_id", "model"}),
                         rater=AgentRater(principal_id=item.rater_id, model=item.model))
        rows.append(row)
    inserted = 0
    for row in rows:
        inserted += _save_grade(labels, row)
    return {"schema_version": VERSION, "imported": inserted, "unchanged": len(rows) - inserted,
            "agent_label_ids": [digest_of(row) for row in rows]}


def _save_grade(labels: LabelStore, row: AgentGrade) -> bool:
    at = row.created_at_utc.astimezone(UTC)
    path = labels._root / "agent-grades" / row.snapshot / f"{at:%Y%m%dT%H%M%S%fZ}-{digest_of(row)}.json"
    data = canonical_bytes(row)
    inserted = _publish_once(path, data)
    if not inserted and _read_bytes(path) != data:
        raise CustodyError("The stored agent grade changed")
    return inserted


def _owner_rater(principal: Principal) -> bool:
    configured = os.environ.get("PHASEEVAL_AI_REVIEWERS", "").split(",")
    return (principal.principal_type is PrincipalType.USER and "owner" not in principal.roles
            and ("owner_rater" in principal.roles or
                 (principal.principal_id in configured and "rater" in principal.roles)))


def exposures(labels: LabelStore, principal: Principal, digest: str) -> tuple[GradeExposure, ...]:
    return read_records(labels._root / "agent-grade-exposures" / _digest(digest) / principal.principal_id, GradeExposure)


def view(labels: LabelStore, principal: Principal, digest: str) -> dict:
    """Return the same empty body for a hidden grade and for an absent grade."""
    labels._rater(principal)
    labels.snapshot(principal, digest)
    if not _owner_rater(principal):
        return {}
    if enabled(labels) and not os.environ.get("PHASEEVAL_BLIND_SET"):
        raise ValueError("Configure PHASEEVAL_BLIND_SET before AI review")
    own = labels.own_signoff(principal, digest)
    body = {"expert_label": own.model_dump(mode="json")} if own else {}
    if blind_hidden(labels, principal, digest):
        return body
    found = grades(labels, digest)
    if not found:
        return body
    checked_id = own.ai_review.agent_label_id if own and own.ai_review else None
    row = next((row for row in found if digest_of(row) == checked_id), None) if checked_id else found[-1]
    if row is None:
        raise CustodyError("The agent grade linked to the expert label is missing")
    label_id = digest_of(row)
    # Do not store human records before participation consent.
    permission = labels._permission(principal.principal_id)
    if not permission or not permission.participation_and_storage:
        return body
    shown = exposures(labels, principal, digest)
    if not shown or shown[-1].agent_label_id != label_id:
        record = GradeExposure(snapshot=digest, principal_id=principal.principal_id,
                               agent_label_id=label_id, shown_at_utc=labels._clock())
        labels._append(labels._root / "agent-grade-exposures" / digest / principal.principal_id,
                       record, record.shown_at_utc)
    return body | {"agent_label_id": label_id, "agent_label": row.model_dump(mode="json"),
                   "newer_agent_grade_available": label_id != digest_of(found[-1])}


def prepare_signoff(labels: LabelStore, principal: Principal, request: SignOffRequest):
    if not _owner_rater(principal) or not enabled(labels):
        if request.confirm_agent_label:
            raise ValueError("No agent grade can be confirmed in this session")
        return None, request
    if not os.environ.get("PHASEEVAL_BLIND_SET"):
        raise ValueError("Configure PHASEEVAL_BLIND_SET before AI review")
    digest = request.snapshot
    blind_reveal_rule()
    blind = digest in blind_snapshots()
    revealed = blind and not blind_hidden(labels, principal, digest)
    shown = exposures(labels, principal, digest)
    rows = grades(labels, digest)
    by_id = {digest_of(row): row for row in rows}
    visible_id = shown[-1].agent_label_id if shown else None
    saw = bool(shown)
    case = labels._snapshot(digest).case_id
    peer_seen = blind and any(
        other != digest and found.case_id == case and exposures(labels, principal, other)
        for other, found in labels._snapshots())
    if request.confirm_agent_label:
        if not saw or request.confirm_agent_label != visible_id:
            raise ValueError("Reload the shown agent grade before confirmation")
        row = by_id[visible_id]
        request = request.model_copy(update={"verdict": TO_SIGNOFF[row.verdict], "comment": row.reason})
    if not request.comment.strip():
        raise ValueError("Enter a reason")
    return AIReview(owner_saw_ai_grade=saw, agent_label_id=visible_id if saw else None,
                    agent_label_existed=None if blind else bool(rows), group="blind" if blind else "checked",
                    after_ai_reveal=blind and (saw or revealed),
                    blind_peer_ai_seen=peer_seen,
                    action="confirm" if request.confirm_agent_label else "correct" if saw else "independent"), request


class CalibrationRow(Record):
    schema_version: Literal["agent-expert-calibration.v1"] = "agent-expert-calibration.v1"
    snapshot: Digest
    group: Literal["blind", "checked"]
    agent_labels: tuple[AgentGrade, ...]
    expert_labels: tuple[SignOff, ...]


def export_rows(labels: LabelStore) -> tuple[CalibrationRow, ...]:
    blind = blind_snapshots()
    rows = []
    controls = control_reviews.snapshots(labels)
    for digest, found in labels._snapshots():
        if digest in controls or found.kind != "agent_answer":
            continue
        signs, _, _ = labels.review_records(digest)
        signs = tuple(s for s in signs if labels.allows(s.rater.principal_id, "internal_evaluation"))
        rows.append(CalibrationRow(snapshot=digest, group="blind" if digest in blind else "checked",
                                   agent_labels=grades(labels, digest), expert_labels=signs))
    return tuple(rows)


def reclassify(labels: LabelStore, source: Path, *, rater_id: str, model: str,
               rubric_version: str, run_id: str, backup: Path) -> dict:
    """Back up the original record. Remove it from human reads only after the agent copy exists."""
    if rater_id in _human_ids():
        raise ValueError("An agent rater id must not name a configured human")
    source = source.resolve(strict=True)
    if not source.is_relative_to(labels._root / "signoffs") or not source.is_file():
        raise ValueError("The source must be a sign-off file in this store")
    data = _read_bytes(source)
    old = SignOff.model_validate_json(data)
    if source.parent.name != old.root or old not in read_records(source.parent, SignOff):
        raise ValueError("The sign-off file does not match its stored record")
    if old.rater.kind not in {"expert", "owner"}:
        raise ValueError("The source must be a human sign-off")
    labels._snapshot(old.snapshot)
    row = AgentGrade(snapshot=old.snapshot, rater=AgentRater(principal_id=rater_id, model=model),
                     rubric_version=rubric_version, run_id=run_id, created_at_utc=old.created_at_utc,
                     verdict={v: k for k, v in TO_SIGNOFF.items()}[old.verdict], reason=old.comment,
                     source_signoff_sha256=digest_of(old))
    if not row.reason.strip():
        raise ValueError("The source sign-off needs a reason")
    backup = backup.resolve()
    if backup.is_relative_to(labels._root):
        raise ValueError("Keep the backup outside the store")
    backup.mkdir(parents=True, exist_ok=False, mode=0o700)
    shutil.copytree(labels._root, backup / "store")
    _save_grade(labels, row)
    archive = labels._root / "reclassified-signoffs" / old.root / source.name
    _publish_once(archive, data)
    source.unlink()
    return {"agent_label_id": digest_of(row), "backup": str(backup), "archived": str(archive)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--blind-set", type=Path, required=True)
    parser.add_argument("--principals-file", type=Path, help="The server principal registry for human-id validation")
    sub = parser.add_subparsers(dest="command", required=True)
    load = sub.add_parser("import")
    load.add_argument("file", type=Path)
    out = sub.add_parser("export")
    out.add_argument("file", type=Path)
    convert = sub.add_parser("reclassify")
    convert.add_argument("file", type=Path)
    for name in ("rater-id", "model", "rubric-version", "run-id", "backup"):
        convert.add_argument("--" + name, required=True)
    args = parser.parse_args()
    if args.principals_file:
        os.environ["AXA_API_PRINCIPALS_FILE"] = str(args.principals_file.resolve(strict=True))
    if args.command in {"import", "reclassify"} and not os.environ.get("AXA_API_PRINCIPALS_FILE"):
        parser.error("Set --principals-file or AXA_API_PRINCIPALS_FILE to check human identities")
    os.environ["PHASEEVAL_BLIND_SET"] = str(args.blind_set.resolve(strict=True))
    blind_snapshots()
    if not args.store.is_dir():
        parser.error("The store does not exist")
    from .store import WorkbenchStore
    from .seams import public_seams
    labels = LabelStore(WorkbenchStore(args.store, lambda *_: None, public_seams(),
                                     lambda: datetime.now(UTC), import_root=args.store / "imports",
                                     exposure=ExposureLedger(args.store)))
    if args.command == "import":
        answer = import_grades(labels, AgentImport.model_validate_json(args.file.read_bytes()))
    elif args.command == "export":
        rows = export_rows(labels)
        # Never replace an existing export.
        with args.file.open("xb") as stream:
            for row in rows:
                stream.write(canonical_bytes(row))
        answer = {"exported": len(rows), "file": str(args.file)}
    else:
        answer = reclassify(labels, args.file, rater_id=args.rater_id, model=args.model,
                            rubric_version=args.rubric_version, run_id=args.run_id, backup=Path(args.backup))
    print(json.dumps(answer, indent=2))


if __name__ == "__main__":
    main()
