"""Compare the GIXRD judge panel's stored run-level method assessments with blind expert reviews.

What this measures: method and routing agreement. Each judge model gave one overall Assessment of
a frozen run (gixrd_routing); an assigned expert gives the same Assessment of the same run without
seeing the judges' answers or the route. The report counts where the panel approved a run the
expert rejects, missed a failure the expert found, or escalated a run the expert accepts. It is not
phase-identification accuracy and not claim-level calibration: no per-claim judge output exists,
and no historical judge answer or schema changes here. Nothing here calls a model provider, changes
a route or a policy, grants data use, or starts an evaluation or training job.

Who does what:

- The admin owner fixes a cohort: the selected runs, each with its frozen routing record, a declared
  specimen group per measurement, the exposure history, the assigned reviewers and how many
  decisions an item needs. Runs whose route did not rest on a complete current panel stay listed
  as exclusions. Fixing a cohort is selection, not evaluation.
- Two owner decisions in /data-review, on two immutable packets. The source packet
  (gixrd-calibration-source-packet.v1) binds the cohort and every scientific source byte a reviewer
  sees; its approval permits collecting expert reviews only. The comparison packet
  (gixrd-calibration-comparison-packet.v1) binds the exact review records selected as the expert
  reference; its approval permits comparing that exact selection with the judges. A newer review
  or revision stays outside an approved selection until the owner approves a new one. Run-level
  GIXRD packets never stand in for either decision. The latest decision of each packet governs.
- An assigned reviewer (label-mode credential, with a permission record allowing participation
  and internal evaluation) sees the run's recorded trace, the task and the measurement, and saves
  an Assessment. The reviewer's routes never read the routing queue, judge answers, the route,
  owner records or other reviewers' records. Recorded exposure of a reviewer to a frozen run
  carries into every later review of that run, in any cohort.
- Only expert-kind reviews with no recorded exposure and current permission count. Owner-rater
  reviews, including the owner launcher's review mode, are owner rehearsal: shown to the owner apart
  from expert results and never counted.

Store layout, every record published once:

    gixrd/calibration/cohorts/<digest>.json                               CalibrationCohort
    gixrd/calibration/names/<name>.json                                   {cohort, request_sha256}
    gixrd/calibration/drafts/<name>.json                                  CohortDraft: the one mutable record, the owner's unfixed form
    gixrd/calibration/routing/<sha256>.json                               RoutingRecord at freeze
    gixrd/calibration/reviews/<cohort>/<m>/<run_id>/<principal>/first.json, after-<sha>.json
    gixrd/calibration/reports/<cohort>/<digest>.json                      CalibrationReport
    gixrd/calibration/blind/<principal>/keys/<key>.json                   {cohort, measurement, run_id}: a reviewer's blind key
    gixrd/calibration/blind/<principal>/items/<sha256>.json               {key}: the same mapping, looked up by item
    data-review-packets/<digest>.json                                     source and comparison packets
    review-sessions/gixrd/<principal>/<review_id>.json                    timing; its snapshot is the packet digest
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import statistics
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from pydantic import AwareDatetime, Field, model_validator

from phaseeval.api.auth import AuthorizationError
from phaseeval.api.routes.attempts import Authenticated, Store, get_attempt_authenticator
from phaseeval.api.user_session import configured_sessions

from . import gixrd_agent as ga
from . import gixrd_review as review
from . import gixrd_routing as routing
from . import review_sessions
from .assisted_review import Assessment
from .data_review import (AuditCheck, GixrdCalibrationComparisonPacket, GixrdCalibrationSourcePacket, PacketFile, PacketItem,
                          decision_history, packet as stored_packet)
from .labels import LabelStore, Rater, rater_kind_for, validate_judgment_events
from .model import Digest, Record, ReviewTiming, SafeID, canonical_bytes
from .page_routes import ASSETS
from .store import CustodyError, _atomic_write_bytes, _publish_once, _read_bytes

router = APIRouter(tags=['gixrd calibration'])
API = review.API + '/calibration'
SESSION_KIND = 'gixrd'  # the GIXRD session kind; a calibration session's snapshot is the judges' packet, never a measurement
RunId = Annotated[str, Field(pattern=ga.RUN_ID.pattern)]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
PANEL_ROUTES = ('needs_expert', 'audit', 'model_approved')
REFERENCE_RULE = 'gixrd-calibration-reference-v1'  # reference(): mechanical, unresolved, disputed, then accept or reject
CONSTRUCT = ('Method and routing agreement: the panel\'s stored run-level method assessments compared with blind expert '
             'method reviews of the same runs. Not phase-identification accuracy and not claim-level calibration.')
EVIDENCE_ACCESS = ('The judge models read the frozen packet only. The reviewer reads the same recorded trace and task, plus the '
                   'measurement\'s native profile and supplied references. This is meaningful expert review, not an '
                   'identical-information comparison.')
SCOPE = ('Descriptive comparison. It changes no route or policy, grants no data use and starts no evaluation or training job. '
         'SFT and RL stay on hold.')
HELD_OUT = ('Held-out qualification is not established. It needs a fixed split, a recorded tuning history, a sample of '
            'specimen groups never used in development, and a model training-cutoff check for public data.')
PROVENANCE = {'subscription_cli': 'observed subscription run', 'operator_attested_import': 'operator-attested import'}
REASON_NOTE = ('For an escalated reason, "method holds" means the expert found no failure, so that escalation was not needed for '
               'that run. "Method fails" confirms a failure the panel already flagged; it does not show that an expert was needed.')


class GroupDeclaration(Record):
    """The owner's specimen group for one measurement. Every run of the measurement is in it, so
    reruns stay together. basis=unknown keeps the measurement as its own group and is reported as
    a limit: two such measurements may be one specimen."""
    measurement: Digest
    group: SafeID
    basis: Literal['declared', 'unknown']


class RunRef(Record):
    measurement: Digest
    run_id: RunId


class VersionKey(Record):
    """Every version a judge or the agent depended on. A cohort holds one, so no rate pools versions."""
    route_policy_sha256: Digest
    panel_policy_sha256: Digest
    prompt_sha256: Digest
    schema_sha256: Digest
    actor_model: str
    harness_version: str
    harness_source_sha256: Digest
    tools_sha256: Digest
    system_prompt_sha256: Digest


class JudgeCall(Record):
    """One stored panel answer as frozen: slot, the model that answered and how its execution is known."""
    judge: SafeID
    model: str
    provenance: Literal['operator_attested_import', 'subscription_cli']
    proposal: Digest
    verdict: Literal['pass', 'fail', 'defer']
    issue: str


class CohortItem(Record):
    measurement: Digest
    run_id: RunId
    run_sha256: Digest
    group: SafeID
    case_label: str
    routing_sha256: Digest  # the RoutingRecord bytes stored at freeze
    packet: Digest  # the judges' packet; the reviewer sees its trace
    route: Literal['needs_expert', 'audit', 'model_approved']
    reason_code: SafeID
    panel: Literal['approve', 'escalate']  # approve: model_approved or audit
    judges: tuple[JudgeCall, ...] = Field(min_length=1)
    identity_in_trace: bool  # the agent model's name appears in the recorded trace text


class Exclusion(Record):
    measurement: Digest
    run_id: RunId
    run_sha256: Digest | None
    route: str | None
    reason_code: SafeID
    reason: str


class FreezeRequest(Record):
    name: SafeID
    runs: tuple[RunRef, ...] = Field(min_length=1, max_length=500)
    groups: tuple[GroupDeclaration, ...] = Field(min_length=1)
    independence_note: Text  # what the declared groups do and do not make independent
    exposure_history: Text  # what these runs and specimens were already used for: prompts, policies, review
    raters: tuple[SafeID, ...] = Field(min_length=1, max_length=20)
    min_raters: int = Field(ge=1, le=20)

    @model_validator(mode='after')
    def consistent(self):
        if len(set(self.runs)) != len(self.runs):
            raise ValueError('A run is listed twice')
        if len(set(self.raters)) != len(self.raters):
            raise ValueError('A reviewer is listed twice')
        if self.min_raters > len(self.raters):
            raise ValueError('Decisions needed per run cannot exceed the number of assigned reviewers')
        declared = [g.measurement for g in self.groups]
        if len(set(declared)) != len(declared):
            raise ValueError('A measurement has more than one specimen group')
        if set(declared) != {r.measurement for r in self.runs}:
            raise ValueError('Declare one specimen group for each selected measurement, and none for others')
        if any(not t.strip() for t in (self.independence_note, self.exposure_history)):
            raise ValueError('Describe the independence limits and the exposure history')
        return self


class DraftGroup(Record):
    measurement: Digest
    group: str = Field(max_length=128)  # empty until the owner declares it
    basis: Literal['declared', 'unknown']


class DraftRequest(Record):
    """The new-cohort form as the owner left it. Unlike FreezeRequest it may be incomplete:
    reviewers may be unassigned, and a specimen group or a note may be empty."""
    name: SafeID
    runs: tuple[RunRef, ...] = Field(max_length=500)
    groups: tuple[DraftGroup, ...] = Field(max_length=500)
    independence_note: str = Field(max_length=4000)
    exposure_history: str = Field(max_length=4000)
    raters: tuple[SafeID, ...] = Field(max_length=20)
    min_raters: int = Field(ge=1, le=20)


class CohortDraft(DraftRequest):
    schema_version: Literal['gixrd-calibration-draft.v1'] = 'gixrd-calibration-draft.v1'
    saved_by: SafeID
    saved_at_utc: AwareDatetime
    fixed: Literal[False] = False
    data_use: Literal['none granted'] = 'none granted'


class CalibrationCohort(Record):
    schema_version: Literal['gixrd-calibration-cohort.v1'] = 'gixrd-calibration-cohort.v1'
    name: SafeID
    request_sha256: Digest
    measures: Literal['run_level_method_and_routing_agreement'] = 'run_level_method_and_routing_agreement'
    # ponytail: owner-targeted development only. A representative audit needs a seeded draw of
    # specimen groups with known inclusion probabilities, and held-out use needs a fixed split.
    selection: Literal['owner_targeted'] = 'owner_targeted'
    split: Literal['development'] = 'development'
    held_out: Literal['not_established'] = 'not_established'
    versions: VersionKey
    groups: tuple[GroupDeclaration, ...]
    independence_note: str
    exposure_history: str
    selected: int = Field(ge=1)
    items: tuple[CohortItem, ...] = Field(min_length=1)
    excluded: tuple[Exclusion, ...]
    raters: tuple[SafeID, ...] = Field(min_length=1)
    min_raters: int = Field(ge=1)
    synthetic: bool
    frozen_by: SafeID
    created_at_utc: AwareDatetime
    scientific_acceptance: Literal[False] = False
    data_use: Literal['none granted'] = 'none granted'
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False

    @model_validator(mode='after')
    def whole(self):
        keys = [(i.measurement, i.run_id) for i in self.items] + [(e.measurement, e.run_id) for e in self.excluded]
        if len(set(keys)) != len(keys) or len(keys) != self.selected:
            raise ValueError('Every selected run is one item or one exclusion')
        if {g.measurement for g in self.groups} != {m for m, _ in keys}:
            raise ValueError('Every selected measurement has one specimen group')
        if self.min_raters > len(self.raters):
            raise ValueError('min_raters exceeds the assigned reviewers')
        return self


PriorExposure = Literal['judge_answers', 'route', 'this_run', 'owner_records']


class BlindReviewRequest(Record):
    """What a reviewer's page sends. It names the item only by the reviewer's blind key (in the path)
    and the evidence by the view's projection hash; the timing snapshot is that projection hash too.
    The server binds the stored ReviewRequest to the frozen packet."""
    submission_id: SafeID
    supersedes: Digest | None = None
    projection_sha256: Digest
    prior_exposure: tuple[PriorExposure, ...] = Field(max_length=4)
    assessment: Assessment
    timing: ReviewTiming


class ReviewRequest(Record):
    submission_id: SafeID
    supersedes: Digest | None = None
    packet: Digest  # the evidence version on screen
    projection_sha256: Digest  # the reviewer view on screen
    prior_exposure: tuple[PriorExposure, ...] = Field(max_length=4)  # declared, required; empty means none declared
    assessment: Assessment  # the judges' own schema and checks
    timing: ReviewTiming

    @model_validator(mode='after')
    def once(self):
        if len(set(self.prior_exposure)) != len(self.prior_exposure):
            raise ValueError('A prior exposure is listed twice')
        return self


class CalibrationReview(ReviewRequest):
    schema_version: Literal['gixrd-calibration-review.v1'] = 'gixrd-calibration-review.v1'
    protocol_version: Literal['gixrd-run-method-v1'] = 'gixrd-run-method-v1'
    cohort: Digest
    measurement: Digest
    run_id: RunId
    run_sha256: Digest
    rater: Rater  # stamped from the principal, never from the body
    exposure: Literal['blind', 'declared_exposed', 'owner_rehearsal']
    exposure_from: tuple[Digest, ...]  # earlier exposed reviews of this reviewer on this frozen run; any makes this one exposed
    evidence_access: Literal['packet_trace_native_profile_and_supplied_references'] = 'packet_trace_native_profile_and_supplied_references'
    created_at_utc: AwareDatetime
    scientific_acceptance: Literal[False] = False
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False


class PinnedReview(Record):
    measurement: Digest
    run_id: RunId
    principal_id: SafeID
    digest: Digest


class Approvals(Record):
    """The exact owner decisions a report consumed. None for a synthetic cohort, which has none."""
    source_packet: Digest | None
    source_decision: Digest | None
    comparison_packet: Digest | None
    comparison_decision: Digest | None


class CalibrationReport(Record):
    schema_version: Literal['gixrd-calibration-report.v1'] = 'gixrd-calibration-report.v1'
    cohort: Digest
    cut_utc: AwareDatetime
    published_by: SafeID
    approvals: Approvals
    reviews: tuple[PinnedReview, ...]  # the reviews the body read: the approved selection, or the latest for a synthetic cohort
    routing: tuple[Digest, ...]  # the frozen routing records, from the cohort
    body: dict[str, Any]
    calibrated: Literal[False] = False
    policy_change: Literal['none'] = 'none'


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _dir(store, *parts):
    return review._dir(store, 'calibration', *parts)


def _publish(path, data: bytes) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    created = _publish_once(path, data)
    if not created and _read_bytes(path) != data:
        raise CustodyError(f'An immutable calibration record conflicts at {path.name}')
    return created


def cohort(store, digest: str) -> CalibrationCohort:
    path = _dir(store, 'cohorts', f'{routing._digest(digest)}.json')
    if not os.path.lexists(path):
        raise LookupError('No calibration cohort with this digest')
    return review._named(path, CalibrationCohort)


def cohorts(store) -> list[tuple[str, CalibrationCohort]]:
    base = _dir(store, 'cohorts')
    names = sorted(n[:-5] for n in os.listdir(base) if n.endswith('.json') and len(n) == 69) if base.is_dir() else []
    return [(n, cohort(store, n)) for n in names]


def _item(fixed: CalibrationCohort, m: str, run_id: str) -> CohortItem | None:
    return next((i for i in fixed.items if (i.measurement, i.run_id) == (m, run_id)), None)


def _frozen_routing(store, sha: str) -> routing.RoutingRecord:
    raw = _read_bytes(_dir(store, 'routing', f'{sha}.json'))
    record = routing.RoutingRecord.model_validate_json(raw)
    if _sha(raw) != sha or canonical_bytes(record) != raw:
        raise CustodyError('A frozen routing record differs from its digest')
    return record


def source_error(store, m: str) -> str | None:
    """Why the scientific sources a reviewer sees for this measurement fail verification, or None:
    the named measurement record, its original file reparsed to the stored profile, the supplied
    references and every attached source file."""
    try:
        review.measurement(store, m, verify=True)
    except (OSError, ValueError, LookupError, CustodyError) as exc:
        return f'The measurement sources could not be verified: {exc}'
    return None


def staleness(store, item: CohortItem, sources: dict[str, str | None] | None = None) -> str | None:
    """Why the item's frozen evidence no longer matches the store, or None."""
    found = sources[item.measurement] if sources is not None and item.measurement in sources else source_error(store, item.measurement)
    if found:
        return found
    try:
        _, _, sha = ga.version(store, item.measurement, item.run_id)
        if sha != item.run_sha256:
            return 'The run record changed after the cohort was fixed.'
        record = _frozen_routing(store, item.routing_sha256)
        routing.frozen_check(store, record)
        routing._load(store, item.measurement, item.run_id, item.packet)
    except (OSError, ValueError, KeyError, LookupError, CustodyError) as exc:
        return f'The frozen run, routing or judge records could not be verified with the current software: {exc}'
    return None


def _sources(store, fixed: CalibrationCohort) -> dict[str, str | None]:
    return {m: source_error(store, m) for m in dict.fromkeys(i.measurement for i in fixed.items)}


def _identity_in_trace(packet: routing.RoutingPacket) -> bool:
    text = routing._model_key(json.dumps(packet.trace))
    return any(len(routing._model_key(a)) >= 3 and routing._model_key(a) in text for a in packet.actor_aliases)


def _eligible(record: routing.RoutingRecord) -> bool:
    return (record.panel_used and record.route in PANEL_ROUTES and record.steps is not None and record.steps.status == 'pass'
            and not record.missing_judges and record.packet is not None and record.invalid is None)


def _version(record: routing.RoutingRecord, packet: routing.RoutingPacket) -> VersionKey:
    return VersionKey(route_policy_sha256=record.route_policy_sha256, panel_policy_sha256=record.policy_sha256, prompt_sha256=packet.prompt_sha256,
                      schema_sha256=packet.schema_sha256, actor_model=packet.actor_model, harness_version=packet.harness_version,
                      harness_source_sha256=packet.harness_source_sha256, tools_sha256=packet.tools_sha256, system_prompt_sha256=packet.system_prompt_sha256)


def _declared_groups(store) -> dict[str, GroupDeclaration]:
    found = {}
    for _, c in cohorts(store):
        for g in c.groups:
            found.setdefault(g.measurement, g)
    return found


def candidates(store, principal) -> dict:
    """Every agent run with whether it can enter a cohort, its version key and any group declared earlier."""
    review._owner(principal)
    listed = routing.queue(store, principal)['items']
    declared = _declared_groups(store)
    rows = []
    for item in listed:
        m, run_id = item['measurement'], item['run_id']
        row = {'measurement': m, 'run_id': run_id, 'case': item['case'], 'created_at_utc': item['created_at_utc'], 'route': item['route'],
               'reason_code': item['reason_code'], 'reason': item['reason'], 'eligible': False, 'version': None,
               'group': declared[m].model_dump(mode='json') if m in declared else None}
        try:
            run, _, sha = ga.version(store, m, run_id)
            record = routing.route(store, m, run_id, run, sha)
            if _eligible(record):
                packet = routing._load(store, m, run_id, record.packet)
                version = _version(record, packet)
                row |= {'eligible': True, 'version': version.model_dump(mode='json'), 'version_sha256': _sha(canonical_bytes(version))}
        except (OSError, ValueError, KeyError, LookupError, TypeError, CustodyError) as exc:
            row['reason'] = f'The run or its routing could not be read: {exc}'
        rows.append(row)
    return {'items': rows, 'construct': CONSTRUCT, 'scope': SCOPE}


def _check_groups(store, groups: tuple[GroupDeclaration, ...]) -> None:
    declared = _declared_groups(store)
    for g in groups:
        prior = declared.get(g.measurement)
        if prior is not None and (prior.group, prior.basis) != (g.group, g.basis):
            raise ValueError(f'Measurement {g.measurement[:12]} is already in specimen group {prior.group} ({prior.basis}) in another cohort. '
                             'A measurement keeps one group across cohorts.')


def freeze(store, principal, request: FreezeRequest, resolve) -> dict:
    """Fix a cohort. The same name and body return the same cohort; another body under a used name is refused.
    resolve(principal_id) returns the configured principal of an assigned reviewer."""
    review._owner(principal)
    body_sha = _sha(canonical_bytes(request))
    index = _dir(store, 'names', f'{request.name}.json')
    for pid in request.raters:
        try:
            kind = rater_kind_for(resolve(pid))
        except (PermissionError, LookupError) as exc:
            raise ValueError(f'{pid} is not a configured reviewer with a label-mode credential') from exc
        if kind not in ('expert', 'owner'):
            raise ValueError(f'{pid} is a model judge, not a human reviewer')
    _check_groups(store, request.groups)  # early, plain refusal; checked again under the lock
    group_of = {g.measurement: g.group for g in request.groups}
    items, excluded, versions, synthetic, records = [], [], {}, set(), {}
    for ref in request.runs:
        m, run_id = ref.measurement, ref.run_id
        try:
            found, _, _ = review.measurement(store, m, verify=False)
            run, _, sha = ga.version(store, m, run_id)
            record = routing.route(store, m, run_id, run, sha)
        except (OSError, ValueError, KeyError, LookupError, TypeError, CustodyError) as exc:
            excluded.append(Exclusion(measurement=m, run_id=run_id, run_sha256=None, route=None, reason_code='unreadable',
                                      reason=f'The run or its routing could not be read: {exc}'))
            continue
        synthetic.add(found.specimen.synthetic)
        if not _eligible(record):
            excluded.append(Exclusion(measurement=m, run_id=run_id, run_sha256=sha, route=record.route, reason_code=record.reason_code,
                                      reason=record.reason))
            continue
        packet = routing._load(store, m, run_id, record.packet)
        version = _version(record, packet)
        versions[_sha(canonical_bytes(version))] = version
        raw = canonical_bytes(record)
        records[_sha(raw)] = raw
        items.append(CohortItem(
            measurement=m, run_id=run_id, run_sha256=sha, group=group_of[m], case_label=found.specimen.label, routing_sha256=_sha(raw),
            packet=record.packet, route=record.route, reason_code=record.reason_code,
            panel='escalate' if record.route == 'needs_expert' else 'approve',
            judges=tuple(JudgeCall(judge=j.judge, model=j.execution.model, provenance=j.execution.provenance, proposal=j.proposal,
                                   verdict=j.assessment.verdict, issue=j.assessment.issue) for j in record.judges),
            identity_in_trace=_identity_in_trace(packet)))
    if not items:
        raise ValueError('No selected run has a route decided by a complete, current judge panel. Nothing can be compared.')
    if len(versions) > 1:
        raise ValueError(f'The selected runs span {len(versions)} prompt, tool, model or policy versions. A cohort holds one version; '
                         'fix one cohort per version.')
    if len(synthetic) > 1:
        raise ValueError('Synthetic software examples and real measurements cannot share a cohort.')
    fixed = CalibrationCohort(
        name=request.name, request_sha256=body_sha, versions=next(iter(versions.values())), groups=request.groups,
        independence_note=request.independence_note.strip(), exposure_history=request.exposure_history.strip(), selected=len(request.runs),
        items=tuple(items), excluded=tuple(excluded), raters=request.raters, min_raters=request.min_raters, synthetic=synthetic == {True},
        frozen_by=principal.principal_id, created_at_utc=store._clock())
    raw = canonical_bytes(fixed)
    digest = _sha(raw)
    with review._LOCK:  # the name index and every earlier group declaration are read and written under one lock
        if os.path.lexists(index):
            saved = json.loads(_read_bytes(index))
            if saved.get('request_sha256') != body_sha:
                raise FileExistsError(f'A cohort named {request.name} already exists with other contents. Choose another name.')
            return {'cohort': saved['cohort'], 'replayed': True}
        _check_groups(store, request.groups)
        for sha, data in records.items():
            _publish(_dir(store, 'routing', f'{sha}.json'), data)
        _publish(_dir(store, 'cohorts', f'{digest}.json'), raw)
        _publish(index, json.dumps({'cohort': digest, 'request_sha256': body_sha}, sort_keys=True).encode())
    return {'cohort': digest, 'replayed': False}


def save_draft(store, principal, request: DraftRequest) -> dict:
    """Keep the owner's unfixed cohort form under its name; a later save replaces it. A draft resolves
    no reviewer, freezes no run or routing record, prepares no packet and is read by no reviewer
    route. Fixing the cohort still sends the whole form through freeze()."""
    review._owner(principal)
    record = CohortDraft(**request.model_dump(), saved_by=principal.principal_id, saved_at_utc=store._clock())
    with review._LOCK:
        if os.path.lexists(_dir(store, 'names', f'{request.name}.json')):
            raise FileExistsError(f'A cohort named {request.name} is already fixed. Save the draft under another name.')
        _atomic_write_bytes(_dir(store, 'drafts', f'{request.name}.json'), canonical_bytes(record))
    return {'draft': record.model_dump(mode='json')}


def drafts(store) -> list[dict]:
    """Saved drafts, newest first. A draft whose name was fixed since is no longer listed."""
    base = _dir(store, 'drafts')
    names = [n[:-5] for n in os.listdir(base) if n.endswith('.json')] if base.is_dir() else []
    found = [CohortDraft.model_validate_json(_read_bytes(base / f'{n}.json')).model_dump(mode='json')
             for n in names if not os.path.lexists(_dir(store, 'names', f'{n}.json'))]
    return sorted(found, key=lambda d: d['saved_at_utc'], reverse=True)


def _packets(store, kind, digest: str) -> list[tuple[str, Any]]:
    """Every installed packet of this kind that names the cohort."""
    out = []
    for path in sorted((store.root / 'data-review-packets').glob('*.json')):
        if len(path.stem) != 64 or any(c not in '0123456789abcdef' for c in path.stem):
            continue
        try:
            found = stored_packet(store, path.stem)
        except (OSError, ValueError):
            continue
        if isinstance(found, kind) and found.cohort_sha256 == digest:
            out.append((path.stem, found))
    return out


def _latest(store, key: str) -> dict:
    """The packet's latest decision: what it says, its digest and when. Never an earlier approval."""
    history = decision_history(store, key)
    if not history:
        return {'decision': 'unreviewed', 'decision_digest': None, 'decided_at_utc': None}
    last = history[-1]
    return {'decision': last['record']['decision'], 'decision_digest': last['digest'], 'decided_at_utc': last['record']['created_at_utc']}


def _source_files(store, digest: str, fixed: CalibrationCohort) -> tuple[list[PacketFile], dict[str, bytes]]:
    """Every byte a reviewer is shown, plus the frozen run, routing and judge packet of each item."""
    blobs = {digest: canonical_bytes(fixed)}
    files = [PacketFile(name='cohort.json', title='Fixed calibration cohort: runs, specimen groups, exclusions, reviewers', sha256=digest,
                        media_type='application/json')]
    for n, m in enumerate(dict.fromkeys(i.measurement for i in fixed.items), 1):
        found, _, _ = review.measurement(store, m)
        blobs[m] = canonical_bytes(found)
        files += [PacketFile(name=f'measurement-{n}.json', title=f'Measurement {n}: {found.specimen.label}', sha256=m, media_type='application/json'),
                  PacketFile(name=f'measurement-{n}-original', title=f'Measurement {n}: original file {found.original.name}, byte for byte',
                             sha256=found.original.sha256, media_type='text/plain'),
                  PacketFile(name=f'measurement-{n}-profile.json', title=f'Measurement {n}: parsed profile shown to reviewers',
                             sha256=found.profile_sha256, media_type='application/json'),
                  PacketFile(name=f'measurement-{n}-references.json', title=f'Measurement {n}: supplied reference positions shown to reviewers',
                             sha256=found.references_sha256, media_type='application/json')]
        files += [PacketFile(name=f'measurement-{n}-source-{k}', title=f'Measurement {n}: source file {a.name} ({a.role.replace("_", " ")})',
                             sha256=a.sha256, media_type='text/plain') for k, a in enumerate(found.attachments, 1)]
    for n, item in enumerate(fixed.items, 1):
        _, raw, sha = ga.version(store, item.measurement, item.run_id)
        if sha != item.run_sha256:
            raise ValueError(f'The run {item.run_id} changed after the cohort was fixed. Fix a new cohort.')
        blobs[item.run_sha256] = raw
        blobs[item.routing_sha256] = _read_bytes(_dir(store, 'routing', f'{item.routing_sha256}.json'))
        blobs[item.packet] = _read_bytes(routing.packet_dir(store, item.measurement, item.run_id, item.packet) / 'packet.json')
        files += [PacketFile(name=f'run-{n}.json', title=f'Agent run {n}: {item.case_label}', sha256=item.run_sha256, media_type='application/json'),
                  PacketFile(name=f'run-{n}-trace.json', title=f'Agent run {n}: the frozen trace reviewers and judges read', sha256=item.packet,
                             media_type='application/json'),
                  PacketFile(name=f'run-{n}-routing.json', title=f'Agent run {n}: frozen route and judge assessments', sha256=item.routing_sha256,
                             media_type='application/json')]
    unique, seen = [], set()
    for f in files:  # a reused blob is listed once
        if f.sha256 not in seen:
            seen.add(f.sha256)
            unique.append(f)
    return unique, blobs


def _source_packet(store, digest: str, fixed: CalibrationCohort) -> tuple[GixrdCalibrationSourcePacket, dict[str, bytes]]:
    files, blobs = _source_files(store, digest, fixed)
    unknown = sum(g.basis == 'unknown' for g in fixed.groups)
    groups = len({i.group for i in fixed.items})
    checks = [
        AuditCheck(check_id='C1', title='Cohort fixed and bound to exact runs and sources', status='PASS',
                   evidence=f'{len(fixed.items)} runs with frozen judge assessments, {len(fixed.excluded)} selected runs excluded with reasons. '
                            'Measurement records, original files, profiles, supplied references and source files are bound by hash.',
                   next_step='None for this packet.'),
        AuditCheck(check_id='C2', title='Specimen groups', status='MISSING_EVIDENCE' if unknown else 'PASS',
                   evidence=f'{groups} specimen groups. {unknown} measurements have unknown specimen identity. {fixed.independence_note}',
                   next_step='Declare the specimen of each measurement in a new cohort.' if unknown else 'None for this packet.'),
        AuditCheck(check_id='C3', title='Exposure and holdout', status='MISSING_EVIDENCE', evidence=f'Development cohort. {HELD_OUT}',
                   next_step='Keep results descriptive. Compare model training cutoffs with public-data dates before any holdout use.'),
        AuditCheck(check_id='C4', title='Comparison with the judges', status='NOT_RUN',
                   evidence='This packet permits collecting expert reviews only. Comparing them with the judges needs a separate decision on '
                            'the exact review selection.', next_step='After reviews exist, prepare the comparison selection from the cohort page.'),
        AuditCheck(check_id='C5', title='SFT and RL use', status='MISSING_EVIDENCE', evidence='Not covered.', next_step='Keep SFT and RL on hold.')]
    found = GixrdCalibrationSourcePacket(
        dataset_version='gixrd-calibration-source-' + digest[:16], title=f'GIXRD judge calibration cohort {fixed.name}: collect expert reviews',
        purpose='Decide whether the assigned reviewers may review these exact runs and sources blind, and whether their reviews may be stored.',
        approval_scope=('Collection and storage of blind expert method reviews of this exact fixed cohort, as a development cohort. Not comparison '
                        'with the judge models, which needs its own decision on the exact review selection. Not SFT, not RL, not a clean holdout. '
                        'A decision starts no job.'),
        facts={'Cohort': f'{fixed.name} · {digest}', 'Runs': f'{len(fixed.items)} reviewed, {len(fixed.excluded)} excluded, {groups} specimen groups',
               'Construct': CONSTRUCT, 'Reviewers': f'{", ".join(fixed.raters)} · {fixed.min_raters} counted reviews needed per run',
               'Collection protocol': 'gixrd-run-method-v1: one Assessment per run, required prior-exposure declaration, review timing.',
               'Exposure history': fixed.exposure_history, 'Evidence access': EVIDENCE_ACCESS, 'Not covered': 'Judge comparison, SFT, RL and held-out qualification.'},
        items=tuple(PacketItem(snapshot=i.run_sha256, title=f'{i.case_label} · {i.run_id}', context=f'Specimen group {i.group}', candidates='',
                               result='Frozen for blind expert method review. Not a judgment.') for i in fixed.items),
        checks=tuple(checks), files=tuple(files), cohort_sha256=digest,
        runs=tuple({'measurement': i.measurement, 'run_id': i.run_id} for i in fixed.items),
        run_sha256s=tuple(i.run_sha256 for i in fixed.items), created_by=fixed.frozen_by)
    return found, blobs


def _install(store, found, blobs: dict[str, bytes]) -> dict:
    store._put_blobs(blobs)
    raw = canonical_bytes(found)
    key = _sha(raw)
    created = _publish_once(store.root / 'data-review-packets' / f'{key}.json', raw)
    return {'digest': key, 'review_url': f'/data-review?packet={key}', 'replayed': not created}


def prepare_data_review(store, principal, digest: str) -> dict:
    """Freeze the cohort's source packet for /data-review. Starts no job and records no decision."""
    review._owner(principal)
    fixed = cohort(store, digest)
    if fixed.synthetic:
        raise ValueError('A synthetic software cohort cannot be approved for data use. Reviewers can use it for software testing only.')
    bad = {m: e for m, e in _sources(store, fixed).items() if e}
    if bad:
        raise ValueError(next(iter(bad.values())))
    found, blobs = _source_packet(store, digest, fixed)
    return _install(store, found, blobs)


def verify_source_packet(store, found: GixrdCalibrationSourcePacket) -> CalibrationCohort:
    """The packet still names the stored cohort, its exact runs and every source byte. Raises ValueError."""
    fixed = cohort(store, found.cohort_sha256)
    if store.read_blob(found.cohort_sha256) != canonical_bytes(fixed) or found.created_by != fixed.frozen_by:
        raise ValueError('The packet names another cohort')
    if found.run_sha256s != tuple(i.run_sha256 for i in fixed.items) or [(r.measurement, r.run_id) for r in found.runs] != [(i.measurement, i.run_id) for i in fixed.items]:
        raise ValueError('The packet names other runs than its cohort')
    stale = {i.run_id: why for i in fixed.items if (why := staleness(store, i))}
    if stale:
        raise ValueError(f'The stored records of {", ".join(stale)} changed after the cohort was fixed: {next(iter(stale.values()))}')
    files, _ = _source_files(store, found.cohort_sha256, fixed)
    if {f.sha256 for f in found.files} != {f.sha256 for f in files}:
        raise ValueError('The packet files differ from the cohort\'s runs and scientific sources')
    for f in found.files:
        store.read_blob(f.sha256)
    return fixed


def data_use(store, digest: str, fixed: CalibrationCohort, sources: dict[str, str | None] | None = None) -> dict:
    """Source approval: whether reviewers may be served this cohort. Reads only. An approval holds
    only while every frozen run and source of the cohort still verifies: one changed run or source
    stops collection and comparison for the whole cohort, so no approved denominator shrinks."""
    if fixed.synthetic:
        return {'status': 'synthetic', 'serves': True, 'packet': None, 'decision_digest': None, 'review_url': None,
                'text': 'Synthetic software cohort. No data-use approval applies. Results prove the software only.'}
    found = _packets(store, GixrdCalibrationSourcePacket, digest)
    if not found:
        return {'status': 'not_prepared', 'serves': False, 'packet': None, 'decision_digest': None, 'review_url': None,
                'text': 'Review collection pending. Prepare the cohort\'s source packet and decide it in Data review.'}
    key = found[0][0]
    latest = _latest(store, key)
    approved = latest['decision'] == 'approve_evaluation'
    stale = next(((i, why) for i in fixed.items if (why := staleness(store, i, sources))), None) if approved else None
    if stale:
        return {'status': 'stale', 'serves': False, 'packet': key, 'decision_digest': latest['decision_digest'], 'review_url': f'/data-review?packet={key}',
                'text': (f'The approval no longer applies: the frozen records of {stale[0].case_label} ({stale[0].run_id}) changed after the cohort was '
                         f'fixed. {stale[1]} Collection and comparison stop for the whole cohort. Fix a new cohort from the current records.')}
    return {'status': 'approved' if approved else latest['decision'], 'serves': approved, 'packet': key, 'decision_digest': latest['decision_digest'],
            'review_url': f'/data-review?packet={key}',
            'text': ('Collecting expert reviews is approved for this exact cohort. Comparison with the judges needs its own decision.' if approved else
                     f'Review collection pending: the latest decision on the source packet is {latest["decision"].replace("_", " ")}.')}


def _latest_reviews(store, digest: str, fixed: CalibrationCohort, cut: datetime | None = None) -> list[tuple[CohortItem, str, str, CalibrationReview]]:
    out = []
    for item in fixed.items:
        for pid in fixed.raters:
            chain = [(s, r) for s, r in _chain(store, digest, item, pid) if cut is None or r.created_at_utc <= cut]
            if chain:
                out.append((item, pid, *chain[-1]))
    return out


def _event_text(trace: list[dict], ref) -> str:
    if ref is None:
        return 'none'
    keys = routing.call_keys(trace, ref)
    turn = trace[ref.turn_index] if ref.turn_index < len(trace) else {}
    names = {f'{turn.get("response")}.{c["call_index"]}': c['function_name'] for c in turn.get('calls', [])}
    return ', '.join(f'call {k} ({names.get(k, "")})' for k in keys) if keys else f'message of turn {ref.turn_index}'


def prepare_comparison(store, principal, digest: str) -> dict:
    """Freeze the current latest reviews as one exact comparison selection for /data-review. It
    approves nothing: the owner decides it there. Starts no job."""
    review._owner(principal)
    fixed = cohort(store, digest)
    if fixed.synthetic:
        raise ValueError('A synthetic software cohort has no approvals. Its report reads the latest reviews for software checks only.')
    source = data_use(store, digest, fixed)
    if not source['serves']:
        raise ValueError('Approve collecting expert reviews for this cohort in Data review first.')
    selected = _latest_reviews(store, digest, fixed)
    if not selected:
        raise ValueError('No review exists yet. A comparison selection needs at least one saved review.')
    blobs = {digest: canonical_bytes(fixed)}
    files = [PacketFile(name='cohort.json', title='Fixed calibration cohort', sha256=digest, media_type='application/json')]
    for n, (item, pid, sha, _) in enumerate(selected, 1):
        chain = _chain(store, digest, item, pid)
        for k, (s, r) in enumerate(chain[:[x for x, _ in chain].index(sha) + 1], 1):  # the initial record and every revision up to the selected one
            blobs[s] = canonical_bytes(r)
            files.append(PacketFile(name=f'review-{n}-{k}.json', title=f'{item.case_label}: review by {pid}, record {k}{" (selected)" if s == sha else ""}',
                                    sha256=s, media_type='application/json'))
    counted = sum(r.exposure == 'blind' and r.rater.kind == 'expert' for *_, r in selected)
    found = GixrdCalibrationComparisonPacket(
        dataset_version='gixrd-calibration-reference-' + _sha(json.dumps([s for _, _, s, _ in selected]).encode())[:16],
        title=f'GIXRD judge calibration cohort {fixed.name}: expert reference selection',
        purpose='Decide whether these exact expert reviews may be compared with the stored judge-model assessments.',
        approval_scope=('Comparison of exactly these review records with the stored judge-model assessments of this cohort, as a development '
                        'cohort. A newer review or revision needs a new selection and decision. Not SFT, not RL, not a clean holdout. '
                        'A decision starts no job.'),
        facts={'Cohort': f'{fixed.name} · {digest}', 'Source decision': source['decision_digest'] or 'none',
               'Selected reviews': f'{len(selected)} reviews; {counted} blind expert reviews can count, the rest are exposed or owner rehearsal',
               'Reference rule': f'{REFERENCE_RULE}: any operational defect, then any deferral or open question, then disagreement, then holds or fails. '
                                 f'{fixed.min_raters} counted reviews needed per run.',
               'Review time': 'Timing in the selected records is reported descriptively. It is not part of the reference.',
               'Construct': CONSTRUCT, 'Not covered': 'SFT, RL and held-out qualification.'},
        items=tuple(PacketItem(snapshot=sha, title=f'{item.case_label} · {pid}', context=f'Run {item.run_id} · specimen group {item.group}',
                               candidates='', result=f'Reviewer verdict: {r.assessment.verdict}. Not scientific acceptance.')
                    for item, pid, sha, r in selected),
        checks=(AuditCheck(check_id='R1', title='Source collection approved', status='PASS', evidence=source['text'], next_step='None for this packet.'),
                AuditCheck(check_id='R2', title='Exact review records', status='PASS', evidence=f'{len(selected)} selected records, bound by hash, with their earlier revisions.',
                           next_step='None for this packet.'),
                AuditCheck(check_id='R3', title='Exposure and holdout', status='MISSING_EVIDENCE', evidence=f'Development cohort. {HELD_OUT}',
                           next_step='Keep results descriptive.'),
                AuditCheck(check_id='R4', title='SFT and RL use', status='MISSING_EVIDENCE', evidence='Not covered.', next_step='Keep SFT and RL on hold.')),
        files=tuple(files), cohort_sha256=digest, source_packet_sha256=source['packet'], source_decision_sha256=source['decision_digest'],
        reviews=tuple({'measurement': item.measurement, 'run_id': item.run_id, 'principal_id': pid, 'digest': sha} for item, pid, sha, _ in selected),
        created_by=principal.principal_id)
    return _install(store, found, blobs)


def verify_comparison_packet(store, found: GixrdCalibrationComparisonPacket) -> tuple[CalibrationCohort, list[tuple[CohortItem, CalibrationReview]]]:
    """The packet names this cohort's source packet and exact review records that are still stored in their chains."""
    fixed = cohort(store, found.cohort_sha256)
    if store.read_blob(found.cohort_sha256) != canonical_bytes(fixed):
        raise ValueError('The packet names another cohort')
    source = stored_packet(store, found.source_packet_sha256)
    if not isinstance(source, GixrdCalibrationSourcePacket) or source.cohort_sha256 != found.cohort_sha256:
        raise ValueError('The packet names another cohort\'s source packet')
    out = []
    for ref in found.reviews:
        item = _item(fixed, ref.measurement, ref.run_id)
        if item is None or ref.principal_id not in fixed.raters:
            raise ValueError('A selected review is not of this cohort')
        chain = dict(_chain(store, found.cohort_sha256, item, ref.principal_id))
        if ref.digest not in chain or store.read_blob(ref.digest) != canonical_bytes(chain[ref.digest]):
            raise ValueError(f'A selected review of {ref.run_id} by {ref.principal_id} is missing or changed')
        out.append((item, chain[ref.digest]))
    for f in found.files:
        store.read_blob(f.sha256)
    return fixed, out


def verify_packet(store, found) -> None:
    """data_review.verify_packet for both calibration packet kinds."""
    if isinstance(found, GixrdCalibrationComparisonPacket):
        verify_comparison_packet(store, found)
    else:
        verify_source_packet(store, found)


def packet_rows(store, found) -> list[dict]:
    """Readable rows for /data-review: the runs of a source packet, or each selected review with its verdict, note and cited events."""
    if isinstance(found, GixrdCalibrationSourcePacket):
        fixed = verify_source_packet(store, found)
        return [dict(kind='gixrd_calibration_run', snapshot=i.run_sha256, title=f'{i.case_label} · {i.run_id}', sample=i.case_label, case_id=i.run_id,
                     measurement=i.measurement, run_id=i.run_id, group=i.group, judged=True, synthetic=False) for i in fixed.items]
    fixed, selected = verify_comparison_packet(store, found)
    rows = []
    for ref, (item, r) in zip(found.reviews, selected, strict=True):
        trace = list(routing._load(store, item.measurement, item.run_id, item.packet).trace)
        a = r.assessment
        chain = [s for s, _ in _chain(store, found.cohort_sha256, item, ref.principal_id)]
        focus = routing.call_keys(trace, a.earliest_error)[:1] or [k for e in a.evidence for k in routing.call_keys(trace, e)][:1]
        rows.append(dict(kind='gixrd_calibration_review', snapshot=ref.digest, title=item.case_label, sample=item.case_label, case_id=item.run_id,
                         measurement=item.measurement, run_id=item.run_id, group=item.group, reviewer=ref.principal_id, rater_kind=r.rater.kind,
                         exposure=r.exposure, prior_exposure=list(r.prior_exposure), verdict=a.verdict, issue=a.issue, question=a.question, note=a.note,
                         evidence=[_event_text(trace, e) for e in a.evidence], earliest_error=_event_text(trace, a.earliest_error),
                         repair=a.repair_status, revision=chain.index(ref.digest) + 1, revisions=len(chain), created_at_utc=r.created_at_utc.isoformat(),
                         permitted=_permitted(store, ref.principal_id),
                         review_url=f'/gixrd?m={item.measurement}&r={item.run_id}&view=review' + (f'&c={focus[0]}' if focus else ''),
                         judged=True, synthetic=False))
    return rows


def comparison(store, digest: str, fixed: CalibrationCohort) -> dict:
    """The current exact reference selection of a real cohort. Reads only. The current selection is
    the one with the most recent owner decision: it counts only while that decision is an approval.
    A hold on it stops comparison; an older approved selection is never restored without a new
    decision on it. A prepared selection without a decision does not replace the current one."""
    if fixed.synthetic:
        return {'status': 'synthetic', 'serves': True, 'packet': None, 'decision_digest': None, 'review_url': None, 'reviews': [], 'pending_packets': 0,
                'text': 'Synthetic software cohort: the latest reviews are read for software checks only.'}
    found = []
    for key, p in _packets(store, GixrdCalibrationComparisonPacket, digest):
        found.append((key, p, _latest(store, key)))
    decided = sorted((f for f in found if f[2]['decided_at_utc']), key=lambda f: f[2]['decided_at_utc'])
    pending = sum(f[2]['decision'] == 'unreviewed' for f in found)
    waiting = f' {pending} prepared selection awaits your decision in Data review.' if pending else ''
    if not decided:
        return {'status': 'pending' if found else 'not_prepared', 'serves': False, 'packet': None, 'decision_digest': None, 'reviews': [],
                'review_url': f'/data-review?packet={found[-1][0]}' if found else None, 'pending_packets': pending,
                'text': 'No expert reference selection is approved for comparison.' + (waiting or ' Prepare one after reviews exist.')}
    key, p, latest = decided[-1]
    if latest['decision'] != 'approve_evaluation':
        return {'status': latest['decision'], 'serves': False, 'packet': key, 'decision_digest': latest['decision_digest'], 'reviews': [],
                'review_url': f'/data-review?packet={key}', 'pending_packets': pending,
                'text': (f'The current reference selection is on {latest["decision"].replace("_", " ")}. No earlier selection is used in its place; '
                         'approve a selection again to resume comparison.' + waiting)}
    return {'status': 'approved', 'serves': True, 'packet': key, 'decision_digest': latest['decision_digest'], 'review_url': f'/data-review?packet={key}',
            'reviews': [r.model_dump(mode='json') for r in p.reviews], 'pending_packets': pending,
            'text': f'Comparison approved for an exact selection of {len(p.reviews)} reviews.'}


def _reviewer(principal) -> Rater:
    kind = rater_kind_for(principal)  # refuses the admin owner, agents and services
    if kind == 'model_judge':
        raise AuthorizationError('A model judge cannot review calibration items')
    return Rater(principal_id=principal.principal_id, kind=kind)


def _permitted(store, principal_id: str) -> bool:
    return LabelStore(store).allows(principal_id, 'internal_evaluation')


BLIND_KEY = r'^[0-9a-f]{32}$'


def blind_key(store, principal_id: str, digest: str, item: CohortItem) -> str:
    """The reviewer's own random key for one assigned cohort item. The mapping stays on the server, so
    a reviewer's view never carries the run id, run version, cohort or judge packet (AGENTS.md rule 1).
    Created once and published once; the same reviewer and item always get the same key."""
    base = _dir(store, 'blind', principal_id)
    index = base / 'items' / f'{_sha(f"{digest}/{item.measurement}/{item.run_id}".encode())}.json'
    with review._LOCK:
        if not os.path.lexists(index):
            key = secrets.token_hex(16)
            _publish(base / 'keys' / f'{key}.json', json.dumps({'cohort': digest, 'measurement': item.measurement, 'run_id': item.run_id},
                                                                sort_keys=True).encode())
            _publish(index, json.dumps({'key': key}).encode())
        return json.loads(_read_bytes(index))['key']


def _unblind(store, principal_id: str, key: str) -> tuple[str, str, str]:
    """(cohort, measurement, run_id) behind one of this reviewer's keys. Another reviewer's key is unknown here."""
    path = _dir(store, 'blind', principal_id, 'keys', f'{key}.json')
    if re.fullmatch(BLIND_KEY, key) is None or not os.path.lexists(path):
        raise LookupError('No assigned calibration item here')
    found = json.loads(_read_bytes(path))
    index = _dir(store, 'blind', principal_id, 'items', f'{_sha(f"{found["cohort"]}/{found["measurement"]}/{found["run_id"]}".encode())}.json')
    if not os.path.lexists(index) or json.loads(_read_bytes(index)).get('key') != key:
        raise CustodyError('A blind review key disagrees with its item')
    return found['cohort'], found['measurement'], found['run_id']


def _assigned(store, principal, key: str) -> tuple[Rater, str, CalibrationCohort, CohortItem]:
    rater = _reviewer(principal)
    digest, m, run_id = _unblind(store, principal.principal_id, key)
    fixed = cohort(store, digest)
    item = _item(fixed, m, run_id)
    if principal.principal_id not in fixed.raters or item is None:
        raise LookupError('No assigned calibration item here')
    if not _permitted(store, principal.principal_id):
        raise AuthorizationError('Record your participation and internal-evaluation permission before reviewing.')
    use = data_use(store, digest, fixed)
    if not use['serves']:
        raise AuthorizationError('The approval for this review no longer applies: frozen records of its cohort changed. Collection has stopped.'
                                 if use['status'] == 'stale' else 'This cohort is not approved for review yet.')
    if staleness(store, item):
        raise FileExistsError('This run or its sources changed after the cohort was fixed. It cannot be reviewed in this cohort.')
    return rater, digest, fixed, item


def _chain(store, digest: str, item: CohortItem, principal_id: str) -> list[tuple[str, CalibrationReview]]:
    """One reviewer's records on one cohort item, oldest first. A record of another cohort, run,
    run version, evidence version or reviewer, or a broken link, is a custody failure."""
    directory = _dir(store, 'reviews', digest, item.measurement, item.run_id, principal_id)
    out, name = [], 'first.json'
    while os.path.lexists(directory / name):
        raw = _read_bytes(directory / name)
        record = CalibrationReview.model_validate_json(raw)
        sha = _sha(raw)
        if (canonical_bytes(record) != raw or record.supersedes != (out[-1][0] if out else None) or record.rater.principal_id != principal_id
                or (record.cohort, record.measurement, record.run_id, record.run_sha256, record.packet)
                != (digest, item.measurement, item.run_id, item.run_sha256, item.packet)):
            raise CustodyError('A calibration review history is broken or holds a record of another cohort, run or reviewer')
        out.append((sha, record))
        name = f'after-{sha}.json'
    return out


def _exposed_before(store, principal_id: str, item: CohortItem) -> tuple[str, ...]:
    """This reviewer's earlier exposed reviews of the same frozen run, in any cohort and under any judge packet: declared
    exposure, or owner rehearsal through the owner launcher's review mode."""
    out = []
    for digest, fixed in cohorts(store):
        # The same frozen run under any judge packet: a new panel policy makes a new packet, not a new run.
        same = next((i for i in fixed.items if (i.measurement, i.run_id, i.run_sha256) == (item.measurement, item.run_id, item.run_sha256)), None)
        if same is not None and principal_id in fixed.raters:
            out += [s for s, r in _chain(store, digest, same, principal_id) if r.exposure in ('declared_exposed', 'owner_rehearsal')]
    return tuple(out)


def _view(store, item: CohortItem) -> dict:
    """What the reviewer sees: the recorded trace and task the judges read, without the agent's
    identity, and the measurement. No route, judge answer, audit draw or owner record."""
    directory = routing.packet_dir(store, item.measurement, item.run_id, item.packet)
    packet = routing._load(store, item.measurement, item.run_id, item.packet)
    task = json.loads(_read_bytes(directory / 'input.json'))['run']
    task = {k: task[k] for k in ('status', 'ending', 'detail', 'budget', 'tools', 'submission') if k in task}
    found, profile, references = review.measurement(store, item.measurement)
    case = {'label': found.specimen.label, 'source': found.specimen.source, 'synthetic': found.specimen.synthetic, 'question': found.question,
            'geometry': found.geometry.model_dump(mode='json') if found.geometry else None, 'axis': found.axis, 'wavelength_angstrom': found.wavelength_angstrom,
            'instrument': found.instrument, 'substrate': found.substrate.model_dump(mode='json')}
    shown = {'measurement': item.measurement, 'run_id': item.run_id, 'packet': item.packet, 'case': case, 'profile': profile.model_dump(mode='json'),
             'references': references.model_dump(mode='json'), 'task': task, 'trace': list(packet.trace)}
    blind = {k: v for k, v in shown.items() if k not in ('measurement', 'run_id', 'packet')}  # no run identity reaches a reviewer
    return blind | {'projection_sha256': _sha(routing._json_bytes(shown)), 'identity_in_trace': item.identity_in_trace}


def own_record(sha: str, record: CalibrationReview) -> dict:
    """A reviewer's own stored review as the reviewer may read it: the judgment and its history links,
    without the cohort, run, run version, judge packet or timing snapshot the stored record binds."""
    return {'digest': sha, 'record': {'submission_id': record.submission_id, 'supersedes': record.supersedes, 'assessment': record.assessment.model_dump(mode='json'),
                                      'prior_exposure': list(record.prior_exposure), 'exposure': record.exposure, 'exposure_from': list(record.exposure_from),
                                      'rater': {'principal_id': record.rater.principal_id, 'kind': record.rater.kind},
                                      'created_at_utc': record.created_at_utc.isoformat(), 'review_id': record.timing.review_id,
                                      'evaluation_approved': False, 'training_approved': False}}


def _order(digest: str, principal_id: str, item: CohortItem) -> str:
    return _sha(f'{digest}/{principal_id}/{item.measurement}/{item.run_id}'.encode())


def assigned(store, principal) -> dict:
    """The reviewer's own assigned items in a per-reviewer order. Blind: no cohort name, route or judge answer."""
    rater = _reviewer(principal)
    pid = principal.principal_id
    permitted = _permitted(store, pid)
    rows = []
    for digest, fixed in cohorts(store):
        if pid not in fixed.raters:
            continue
        serves = data_use(store, digest, fixed)['serves']
        for item in sorted(fixed.items, key=lambda i: _order(digest, pid, i)):
            chain = _chain(store, digest, item, pid)
            rows.append({'key': blind_key(store, pid, digest, item), 'case_label': item.case_label,
                         'synthetic': fixed.synthetic, 'available': permitted and serves,
                         'saved': chain[-1][1].assessment.verdict if chain else None, 'revisions': len(chain)})
    return {'principal_id': pid, 'kind': rater.kind, 'permitted': permitted, 'items': rows,
            'owner_rehearsal': rater.kind == 'owner',
            'note': ('Owner rehearsal. Your reviews are kept apart from expert results and never counted as expert evidence.'
                     if rater.kind == 'owner' else 'Review each run from its recorded evidence. Your reviews are not shown to other reviewers.')}


def item_view(store, principal, key: str) -> dict:
    rater, digest, fixed, item = _assigned(store, principal, key)
    own = [own_record(sha, r) for sha, r in _chain(store, digest, item, principal.principal_id)]
    return _view(store, item) | {'key': key, 'own': own, 'kind': rater.kind, 'evidence_access': EVIDENCE_ACCESS,
                                 'synthetic': fixed.synthetic, 'scope': SCOPE}


def _bound_timing(timing: ReviewTiming, projection: str, item: CohortItem) -> ReviewTiming:
    """The page names its evidence by the view's projection hash; the stored session names the frozen packet."""
    if timing.snapshot != projection:
        raise ValueError('Review timing names another evidence version')
    return timing.model_copy(update={'snapshot': item.packet})


def submit(store, principal, key: str, sent: BlindReviewRequest, *, launcher_delegate: bool) -> dict:
    """Save or revise the reviewer's own review. launcher_delegate: the principal is the owner
    launcher's review mode, which the owner controls, so the review is owner rehearsal whatever its roles.
    Recorded exposure is monotonic: a review after an exposed review of the same frozen run stays exposed."""
    rater, digest, _, item = _assigned(store, principal, key)
    m, run_id = item.measurement, item.run_id
    shown = _view(store, item)
    if sent.projection_sha256 != shown['projection_sha256']:
        raise FileExistsError('The evidence on this page differs from the stored evidence. Reload before saving.')
    request = ReviewRequest(**sent.model_dump(exclude={'timing'}), packet=item.packet, timing=_bound_timing(sent.timing, sent.projection_sha256, item))
    packet = routing._load(store, m, run_id, item.packet)
    a = request.assessment
    validate_judgment_events(list(packet.trace), evidence=a.evidence, earliest_error=a.earliest_error, observed_repair=a.observed_repair)
    pid = principal.principal_id
    directory = _dir(store, 'reviews', digest, m, run_id, pid)
    with review._LOCK:
        chain = _chain(store, digest, item, pid)
        for sha, prior in chain:
            if prior.submission_id == request.submission_id:
                if ReviewRequest.model_validate(prior.model_dump(include=set(ReviewRequest.model_fields))) == request:
                    return own_record(sha, prior) | {'replayed': True}
                raise FileExistsError('This submission id already names another review')
        if request.supersedes != (chain[-1][0] if chain else None):
            raise FileExistsError('Your review changed in another tab. Reload before saving.')
        earlier = _exposed_before(store, pid, item)
        exposure = ('owner_rehearsal' if rater.kind == 'owner' or launcher_delegate else
                    'declared_exposed' if request.prior_exposure or earlier else 'blind')
        review_sessions.checkpoint(store.root, SESSION_KIND, pid, request.timing, datetime.now(UTC))
        record = CalibrationReview(**request.model_dump(), cohort=digest, measurement=m, run_id=run_id, run_sha256=item.run_sha256,
                                   rater=rater, exposure=exposure, exposure_from=earlier, created_at_utc=store._clock())
        raw = canonical_bytes(record)
        if not _publish(directory / (f'after-{request.supersedes}.json' if request.supersedes else 'first.json'), raw):
            raise FileExistsError('Your review changed in another tab. Reload before saving.')
    return own_record(_sha(raw), record) | {'replayed': False}


def checkpoint(store, principal, key: str, timing: ReviewTiming) -> dict:
    _, _, _, item = _assigned(store, principal, key)
    shown = _view(store, item)
    session = review_sessions.checkpoint(store.root, SESSION_KIND, principal.principal_id, _bound_timing(timing, shown['projection_sha256'], item),
                                         datetime.now(UTC))
    return {'review_id': session.timing.review_id, 'active_seconds': session.timing.active_seconds}


def reference(assessments: list[Assessment], needed: int) -> str:
    """The expert reference of one run from its counted reviews, in the panel's rule order (REFERENCE_RULE)."""
    if not assessments:
        return 'missing'
    if len(assessments) < needed:
        return 'incomplete'
    if any(a.issue == 'mechanical' for a in assessments):
        return 'mechanical'
    if any(a.verdict == 'defer' or a.issue in ('science_question', 'novelty', 'missing_observation') for a in assessments):
        return 'unresolved'
    if len({a.verdict for a in assessments}) > 1:
        return 'disputed'
    return 'accept' if assessments[0].verdict == 'pass' else 'reject'


DECIDED = ('accept', 'reject')
REFERENCES = ('accept', 'reject', 'unresolved', 'disputed', 'mechanical', 'incomplete', 'missing')
NOT_CURRENT = ('stale', 'source_pending', 'comparison_pending')


def _rate(rows: list[dict], denominator, numerator) -> dict:
    """Runs and specimen groups. A group counts in the denominator when one of its runs meets the
    condition, and in the numerator when one such run also meets the event: the group event
    'at least one', not a run-level rate. No interval: an owner-targeted selection is not a random sample."""
    d = [r for r in rows if denominator(r)]
    k = [r for r in d if numerator(r)]
    return {'runs_k': len(k), 'runs_n': len(d), 'groups_k': len({r['group'] for r in k}), 'groups_n': len({r['group'] for r in d}),
            'value': len(k) / len(d) if d else None}


def _classify(store, record: CalibrationReview) -> str:
    """counted, or why a review is excluded from expert results."""
    if record.exposure == 'owner_rehearsal' or record.rater.kind != 'expert':
        return 'owner_rehearsal'
    if record.exposure != 'blind':
        return 'recorded_prior_exposure'
    if not _permitted(store, record.rater.principal_id):
        return 'permission_withdrawn'
    return 'counted'


def _history_sessions(store, digest: str, item: CohortItem, principal_id: str, selected: str) -> set[tuple[str, str]]:
    """The review sessions behind a selected review: every record of its history up to and including
    it, never a later revision outside the selection. One key per reviewer and review_id."""
    chain = _chain(store, digest, item, principal_id)
    upto = [r for _, r in chain[:[s for s, _ in chain].index(selected) + 1]]
    return {(principal_id, r.timing.review_id) for r in upto}


def _minutes(store, keys: set[tuple[str, str]]) -> dict:
    """Active review time, one value per reviewer and review session, never summed copies."""
    values = []
    for pid in sorted({p for p, _ in keys}):
        for s in review_sessions.sessions(store.root, SESSION_KIND, pid):
            if (pid, s.timing.review_id) in keys:
                values.append(s.timing.active_seconds / 60)
    return {'sessions': len(values), 'total_minutes': round(sum(values), 1) if values else None,
            'median_minutes': round(statistics.median(values), 1) if values else None}


def _judge_tables(fixed: CalibrationCohort, scored: list[dict]) -> list[dict]:
    """One table per pinned judge slot, model and execution provenance, from the frozen cohort rows.
    Never the current panel's labels; operator-attested imports stay apart from observed subscription runs."""
    keys = list(dict.fromkeys((j.judge, j.model, j.provenance) for i in fixed.items for j in i.judges))
    out = []
    for slot, model, provenance in keys:
        def verdict(r, key=(slot, model, provenance)):
            return next((j['verdict'] for j in r['judges'] if (j['judge'], j['model'], j['provenance']) == key), None)
        # Only runs this exact slot, model and provenance answered. A run answered under another
        # provenance is outside this subgroup, not a missing answer.
        rows = [r for r in scored if verdict(r) is not None]
        table = {v: {ref: sum(verdict(r) == v and r['status'] == ref for r in rows) for ref in REFERENCES} for v in ('pass', 'fail', 'defer')}
        out.append({'judge': slot, 'model': model, 'provenance': provenance, 'provenance_text': PROVENANCE[provenance],
                    'prompt_sha256': fixed.versions.prompt_sha256, 'schema_sha256': fixed.versions.schema_sha256, 'table': table,
                    'runs': len(rows), 'outside_subgroup': len(scored) - len(rows),
                    'wrong_passes': _rate(rows, lambda r: verdict(r) == 'pass' and r['status'] in DECIDED, lambda r: r['status'] == 'reject'),
                    'missed_failures': _rate(rows, lambda r: r['status'] == 'reject', lambda r: verdict(r) == 'pass'),
                    'defers': sum(verdict(r) == 'defer' for r in rows)})
    return out


def _by_reason(rows: list[dict]) -> list[dict]:
    """Expert outcomes for each pinned routing reason. Counts only; it changes no route."""
    out = []
    for code in dict.fromkeys(r['reason_code'] for r in rows):
        rs = [r for r in rows if r['reason_code'] == code]
        count = lambda *s: sum(r['status'] in s for r in rs)  # noqa: E731
        out.append({'reason_code': code, 'panel': rs[0]['panel'], 'route': rs[0]['route'], 'runs': len(rs), 'groups': len({r['group'] for r in rs}),
                    'accept': count('accept'), 'reject': count('reject'), 'unresolved': count('unresolved'), 'disputed': count('disputed'),
                    'mechanical': count('mechanical'), 'pending': count('incomplete', 'missing'), 'not_current': count(*NOT_CURRENT)})
    return out


def report(store, digest: str, cut: datetime | None = None) -> tuple[dict, list[PinnedReview], Approvals]:
    """The comparison as of cut (now when None), derived from stored records. Reads only.
    A real cohort counts only the reviews of its approved exact selection, while the source and
    comparison approvals are current and every included reviewer still permits internal evaluation."""
    fixed = cohort(store, digest)
    sources = _sources(store, fixed)
    use, cmp = data_use(store, digest, fixed, sources), comparison(store, digest, fixed)
    problems = []
    if not fixed.synthetic:
        if not use['serves']:
            problems.append(use['text'])
        if not cmp['serves']:
            problems.append(cmp['text'])
    selected: dict[tuple[str, str], list[tuple[str, str, CalibrationReview]]] = {}
    if fixed.synthetic:
        for item, pid, sha, record in _latest_reviews(store, digest, fixed, cut):
            selected.setdefault((item.measurement, item.run_id), []).append((pid, sha, record))
    elif cmp['serves']:
        for ref in cmp['reviews']:
            item = _item(fixed, ref['measurement'], ref['run_id'])
            chain = dict(_chain(store, digest, item, ref['principal_id'])) if item else {}
            if ref['digest'] not in chain:
                problems.append(f'A selected review of {ref["run_id"]} by {ref["principal_id"]} is missing.')
                continue
            selected.setdefault((ref['measurement'], ref['run_id']), []).append((ref['principal_id'], ref['digest'], chain[ref['digest']]))
        withdrawn = sorted({pid for picks in selected.values() for pid, _, r in picks if r.rater.kind == 'expert' and not _permitted(store, pid)})
        if withdrawn:
            problems.append(f'Permission withdrawn by {", ".join(withdrawn)}. The approved selection no longer holds as approved; '
                            'its denominators are not recomputed without those reviews.')
    current = not problems
    latest = {(item.measurement, item.run_id, pid): sha for item, pid, sha, _ in ([] if fixed.synthetic else _latest_reviews(store, digest, fixed))}
    newer = sum(1 for key, sha in latest.items() if sha not in {s for picks in selected.values() for _, s, _ in picks})
    rows, pinned, excluded_reviews = [], [], {}
    expert_sessions, owner_sessions = set(), set()
    owner_agree = owner_total = 0
    for item in fixed.items:
        stale = staleness(store, item, sources)
        counted, owner = [], []
        for pid, sha, record in selected.get((item.measurement, item.run_id), []):
            pinned.append(PinnedReview(measurement=item.measurement, run_id=item.run_id, principal_id=pid, digest=sha))
            why = _classify(store, record)
            if why == 'counted':
                counted.append(record)
                expert_sessions |= _history_sessions(store, digest, item, pid, sha)
            else:
                excluded_reviews[why] = excluded_reviews.get(why, 0) + 1
                if why == 'owner_rehearsal':
                    owner.append(record)
                    owner_sessions |= _history_sessions(store, digest, item, pid, sha)
        ref = reference([r.assessment for r in counted], fixed.min_raters)
        status = ('stale' if stale else 'source_pending' if not use['serves'] else 'comparison_pending' if not current else ref)
        for r in owner:
            owner_total += 1
            owner_agree += (r.assessment.verdict == 'pass') == (item.panel == 'approve') and r.assessment.verdict != 'defer'
        rows.append({'measurement': item.measurement, 'run_id': item.run_id, 'case_label': item.case_label, 'group': item.group,
                     'route': item.route, 'reason_code': item.reason_code, 'panel': item.panel,
                     'judges': [j.model_dump(mode='json') for j in item.judges], 'status': status, 'reference': ref, 'stale': stale,
                     'counted': len(counted), 'verdicts': [r.assessment.verdict for r in counted],
                     'owner_rehearsal': [{'principal_id': r.rater.principal_id, 'verdict': r.assessment.verdict, 'issue': r.assessment.issue} for r in owner],
                     'identity_in_trace': item.identity_in_trace})
    scored = [r for r in rows if r['status'] in REFERENCES]
    sci = [r for r in scored if r['status'] in (*DECIDED, 'unresolved')]
    panel = {
        'wrong_approvals': _rate(scored, lambda r: r['panel'] == 'approve' and r['status'] in DECIDED, lambda r: r['status'] == 'reject'),
        'approved_unresolved': _rate(scored, lambda r: r['panel'] == 'approve' and r['status'] in (*DECIDED, 'unresolved'), lambda r: r['status'] == 'unresolved'),
        'missed_failures': _rate(scored, lambda r: r['status'] == 'reject', lambda r: r['panel'] == 'approve'),
        'unnecessary_escalations': _rate(scored, lambda r: r['panel'] == 'escalate' and r['status'] in (*DECIDED, 'unresolved'), lambda r: r['status'] == 'accept'),
        'escalated_among_accepted': _rate(scored, lambda r: r['status'] == 'accept', lambda r: r['panel'] == 'escalate'),
        'expert_agreement': _rate(scored, lambda r: r['counted'] >= 2, lambda r: len(set(r['verdicts'])) == 1),
    }
    selected_rows = [*rows, *({'group': next(g.group for g in fixed.groups if g.measurement == e.measurement)} for e in fixed.excluded)]
    approve = sum(r['panel'] == 'approve' for r in rows)
    coverage = {'runs_k': approve, 'runs_n': fixed.selected, 'value': approve / fixed.selected,
                'groups_n': len({r['group'] for r in selected_rows}),
                'note': 'Panel approvals among every selected run, including runs excluded for an incomplete panel, a missing step, '
                        'an engineering failure, a stop or an unreadable record.'}
    unknown = [g.measurement for g in fixed.groups if g.basis == 'unknown']
    limits = [CONSTRUCT, EVIDENCE_ACCESS, HELD_OUT,
              'Owner-targeted development selection. Rates describe these runs only and are not population estimates or safety bounds.',
              f'Exposure history: {fixed.exposure_history}', f'Independence limits: {fixed.independence_note}']
    if unknown:
        limits.append(f'{len(unknown)} measurements have unknown specimen identity. Group counts may overstate independence.')
    if any(r['identity_in_trace'] for r in rows):
        limits.append(f'The agent model\'s name appears in the recorded trace of {sum(r["identity_in_trace"] for r in rows)} runs. '
                      'Reviewers of those runs were not blind to the agent identity.')
    if fixed.synthetic:
        limits.append('Synthetic software cohort. These numbers prove the software only.')
    approvals = Approvals(source_packet=use.get('packet'), source_decision=use.get('decision_digest'),
                          comparison_packet=cmp.get('packet'), comparison_decision=cmp.get('decision_digest'))
    body = {
        'cohort': digest, 'name': fixed.name, 'evidence': 'software_synthetic' if fixed.synthetic else 'development_targeted',
        'construct': CONSTRUCT, 'scope': SCOPE, 'held_out': HELD_OUT, 'data_use': use, 'comparison': {k: v for k, v in cmp.items() if k != 'reviews'},
        'current': current, 'problems': problems, 'reference_version': {'selected_reviews': len(pinned), 'newer_reviews': newer, 'rule': REFERENCE_RULE},
        'approvals': approvals.model_dump(mode='json'), 'cut_utc': (cut or store._clock()).isoformat(),
        'versions': fixed.versions.model_dump(mode='json'), 'min_raters': fixed.min_raters, 'raters': list(fixed.raters),
        'population': {'selected': fixed.selected, 'compared': len(fixed.items), 'excluded': [e.model_dump(mode='json') for e in fixed.excluded],
                       'groups': len({i.group for i in fixed.items}), 'unknown_groups': len(unknown),
                       **{k: sum(r['status'] == k for r in rows) for k in NOT_CURRENT}},
        'references': {k: sum(r['status'] == k for r in rows) for k in REFERENCES},
        'scientific_runs': len(sci), 'panel': panel, 'coverage': coverage, 'judges': _judge_tables(fixed, scored),
        'by_reason': _by_reason(rows), 'by_reason_note': REASON_NOTE,
        'excluded_reviews': excluded_reviews,
        'review_time': {'expert': _minutes(store, expert_sessions), 'owner_rehearsal': _minutes(store, owner_sessions)},
        'owner_rehearsal': {'reviews': owner_total, 'same_as_panel': owner_agree,
                            'note': 'Exposed owner rehearsal. Never part of expert results.'},
        'rows': rows, 'limits': limits, 'calibrated': False, 'policy_change': 'none'}
    return body, pinned, approvals


def publish(store, principal, digest: str) -> dict:
    """Store the report as of now, pinning every review, routing record and owner decision it read. Starts nothing."""
    review._owner(principal)
    fixed = cohort(store, digest)
    cut = store._clock()
    body, pinned, approvals = report(store, digest, cut)
    record = CalibrationReport(cohort=digest, cut_utc=cut, published_by=principal.principal_id, approvals=approvals, reviews=tuple(pinned),
                               routing=tuple(i.routing_sha256 for i in fixed.items), body=body)
    raw = canonical_bytes(record)
    key = _sha(raw)
    _publish(_dir(store, 'reports', digest, f'{key}.json'), raw)
    return {'report': key}


def saved_reports(store, digest: str) -> list[dict]:
    base = _dir(store, 'reports', digest)
    out = []
    for name in sorted(os.listdir(base)) if base.is_dir() else ():
        if name.endswith('.json') and len(name) == 69:
            r = review._named(base / name, CalibrationReport)
            out.append({'report': name[:-5], 'cut_utc': r.cut_utc.isoformat(), 'published_by': r.published_by})
    return sorted(out, key=lambda r: r['cut_utc'])


def saved_report(store, principal, digest: str, key: str) -> dict:
    """A published report, unchanged, beside its current-use status read now: the latest owner
    decision of each packet it consumed, reviewer permissions, records and sources."""
    review._owner(principal)
    fixed = cohort(store, digest)
    path = _dir(store, 'reports', digest, f'{routing._digest(key)}.json')
    if not os.path.lexists(path):
        raise LookupError('No saved report with this digest')
    found = review._named(path, CalibrationReport)
    now_source, now_cmp = data_use(store, digest, fixed), comparison(store, digest, fixed)

    def decision(packet: str | None) -> dict | None:
        return None if packet is None else {'packet': packet, **_latest(store, packet)}
    withdrawn = sorted({p.principal_id for p in found.reviews if not _permitted(store, p.principal_id)})
    missing = []
    for p in found.reviews:
        item = _item(fixed, p.measurement, p.run_id)
        if item is None or p.digest not in dict(_chain(store, digest, item, p.principal_id)):
            missing.append(f'{p.run_id}/{p.principal_id}')
    stale = [i.run_id for i in fixed.items if staleness(store, i)]
    a = found.approvals
    source_now, cmp_now = decision(a.source_packet), decision(a.comparison_packet)
    approvals_current = fixed.synthetic or (
        source_now is not None and source_now['decision'] == 'approve_evaluation'
        and cmp_now is not None and cmp_now['decision'] == 'approve_evaluation' and now_cmp.get('packet') == a.comparison_packet)
    problems = ([] if approvals_current else ['The owner decisions this report consumed are no longer the current approved source and comparison.'])
    problems += [f'Permission withdrawn: {", ".join(withdrawn)}.'] if withdrawn else []
    problems += [f'Records changed: {", ".join(stale)}.'] if stale else []
    problems += [f'Pinned reviews missing: {len(missing)}.'] if missing else []
    return {'report': key, 'record': found.model_dump(mode='json'),
            'current_use': {'current': found.body.get('current', False) and not problems, 'problems': problems,
                            'source': source_now, 'comparison': cmp_now, 'consumed': a.model_dump(mode='json'),
                            'current_comparison_packet': now_cmp.get('packet'), 'current_source_status': now_source['status']},
            'since': {'permission_withdrawn': withdrawn, 'reviews_missing': missing, 'records_changed': stale,
                      'current': found.body.get('current', False) and not problems}}


def detail(store, principal, digest: str) -> dict:
    review._owner(principal)
    fixed = cohort(store, digest)
    body, _, _ = report(store, digest)
    return {'cohort': digest, 'record': fixed.model_dump(mode='json'), 'report': body, 'saved': saved_reports(store, digest),
            'read_at_utc': datetime.now(UTC).isoformat()}


def listing(store, principal) -> dict:
    review._owner(principal)
    rows = []
    for digest, fixed in cohorts(store):
        body, _, _ = report(store, digest)
        rows.append({'cohort': digest, 'name': fixed.name, 'created_at_utc': fixed.created_at_utc.isoformat(), 'synthetic': fixed.synthetic,
                     'runs': len(fixed.items), 'excluded': len(fixed.excluded), 'groups': body['population']['groups'],
                     'decided': sum(body['references'][k] for k in DECIDED), 'data_use': body['data_use']['status'],
                     'comparison': body['comparison']['status']})
    return {'items': sorted(rows, key=lambda r: r['created_at_utc'], reverse=True), 'drafts': drafts(store), 'construct': CONSTRUCT,
            'scope': SCOPE, 'read_at_utc': datetime.now(UTC).isoformat()}


def _resolver(request: Request):
    authenticator = get_attempt_authenticator(request)

    def resolve(pid: str):
        try:
            return authenticator.principal_by_id(pid)
        except PermissionError as exc:  # AuthenticationError: not configured
            raise LookupError(str(exc)) from exc
    return resolve


def _launcher_delegate(request: Request, principal) -> bool:
    """The owner launcher's review-mode delegate. A reviewer-only launcher's principal is the reviewer, not a delegate."""
    sessions = configured_sessions(request)
    return sessions is not None and not sessions.reviewer_only and principal.principal_id == sessions.review_id


@router.get('/gixrd/calibration', include_in_schema=False)
def page():
    return FileResponse(ASSETS / 'gixrd-calibration.html', media_type='text/html', headers={'Cache-Control': 'no-cache'})


@router.get(API + '/candidates')
def list_candidates(store: Store, principal: Authenticated):
    return review._call(candidates, store, principal)


@router.get(API + '/cohorts')
def list_cohorts(store: Store, principal: Authenticated):
    return review._call(listing, store, principal)


@router.post(API + '/cohorts', status_code=201)
def fix_cohort(body: FreezeRequest, request: Request, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return review._call(freeze, store, principal, body, _resolver(request))


@router.post(API + '/drafts')
def keep_draft(body: DraftRequest, store: Store, principal: Authenticated):
    return review._call(save_draft, store, principal, body)


@router.get(API + '/cohorts/{digest:hex64}')
def get_cohort(digest: str, store: Store, principal: Authenticated):
    return review._call(detail, store, principal, digest)


@router.post(API + '/cohorts/{digest:hex64}/data-review', status_code=201)
def cohort_data_review(digest: str, store: Store, principal: Authenticated):
    return review._call(prepare_data_review, store, principal, digest)


@router.post(API + '/cohorts/{digest:hex64}/comparison', status_code=201)
def cohort_comparison(digest: str, store: Store, principal: Authenticated):
    return review._call(prepare_comparison, store, principal, digest)


@router.post(API + '/cohorts/{digest:hex64}/reports', status_code=201)
def publish_report(digest: str, store: Store, principal: Authenticated):
    return review._call(publish, store, principal, digest)


@router.get(API + '/cohorts/{digest:hex64}/reports/{key:hex64}')
def get_report(digest: str, key: str, store: Store, principal: Authenticated):
    return review._call(saved_report, store, principal, digest, key)


@router.get(API + '/review')
def review_list(store: Store, principal: Authenticated):
    return review._call(assigned, store, principal)


@router.get(API + '/review/{key}')
def review_item(key: str, store: Store, principal: Authenticated):
    return review._call(item_view, store, principal, key)


@router.post(API + '/review/{key}', status_code=201)
def review_save(key: str, body: BlindReviewRequest, request: Request, store: Store, principal: Authenticated):
    delegate = _launcher_delegate(request, principal)
    return review._call(lambda: submit(store, principal, key, body, launcher_delegate=delegate))


@router.post(API + '/review/{key}/session')
def review_session(key: str, timing: ReviewTiming, store: Store, principal: Authenticated):
    return review._call(checkpoint, store, principal, key, timing)
