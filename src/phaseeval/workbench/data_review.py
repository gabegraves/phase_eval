"""Owner review of frozen data packets, separate from scientific labels and execution."""
from __future__ import annotations

import hashlib
import json
import math
import os
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import Field, TypeAdapter, model_validator

from detrix_platform.review.data_review import (  # noqa: F401  re-export existing PhaseEval names
    AuditCheck,
    DataDecision,
    DataDecisionRequest,
    DataPacket,
    DiagnosticPacket,
    PacketFile,
    PacketItem,
    TrainingDecision,
    TrainingDecisionRequest,
    TrainingPacket,
    TrainingSelection,
)
from phaseeval.api.routes.attempts import Authenticated, Store
from phaseeval.api.user_session import configured_sessions

from . import snapshot as snapshots
from .labels import ANALYSIS_ITEMS, PHASE_ITEMS, LabelStore, is_admin_owner
from .model import BlobDigest, Digest, HumanActor, MaterialContext, OptionalTiming, Record, SafeID, canonical_bytes
from .page_routes import ASSETS, call_workbench
from .store import _publish_once, _read_bytes
from .training_receipt import ReceiptRequest, sign

router = APIRouter(tags=['owner data review'])


class GrazingTaskDefinition(Record):
    """A proposed task, never an answer key or a scientific qualification."""
    title: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=4000)
    required_output: str = Field(min_length=1, max_length=4000)
    stages: tuple[str, ...] = Field(min_length=1, max_length=12)
    accepted_alternatives: str = Field(min_length=1, max_length=4000)
    unresolved_cases: str = Field(min_length=1, max_length=4000)

    @model_validator(mode='after')
    def nonblank(self):
        values = [self.title, self.question, self.required_output, *self.stages,
                  self.accepted_alternatives, self.unresolved_cases]
        if any(not value.strip() or len(value) > 4000 for value in values):
            raise ValueError('Each task field needs nonblank text of at most 4000 characters')
        return self


class GrazingTaskPacket(DiagnosticPacket):
    schema_version: Literal['grazing-task-review.v1'] = 'grazing-task-review.v1'
    task: GrazingTaskDefinition
    method_packet_sha256: Digest
    correction_review_sha256: Digest
    created_by: SafeID
    input_kind: Literal['giwaxs_detector_image'] = 'giwaxs_detector_image'
    partition: Literal['exposed_development'] = 'exposed_development'


class GrazingTaskRequest(GrazingTaskDefinition):
    timing: OptionalTiming


class GixrdRunPacket(DataPacket):
    """One completed local-model GIXRD run, frozen with its measurement, attempts and the owner's
    review records (gixrd_data_review.freeze). A decision is data-review-decision.v1: evaluation
    use at most. A raw run is not an SFT selection, and RL stays on hold."""
    schema_version: Literal['gixrd-run-review-packet.v1'] = 'gixrd-run-review-packet.v1'
    input_kind: Literal['gixrd_profile'] = 'gixrd_profile'
    measurement_sha256: Digest
    run_id: Annotated[str, Field(pattern=r'^run-[0-9a-f]{12}$')]
    run_sha256: Digest  # the run file's bytes
    attempts: tuple[Digest, ...]
    submitted_attempt: Digest | None
    review_sha256: Digest  # gixrd-run-review.v1: the owner's judgments and tool-call feedback
    synthetic: bool = Field(strict=True)  # a synthetic software example is never approved for data use
    created_by: SafeID


class CalibrationRun(Record):
    measurement: Digest
    run_id: Annotated[str, Field(pattern=r'^run-[0-9a-f]{12}$')]


class GixrdCalibrationSourcePacket(DataPacket):
    """One exact fixed GIXRD judge-calibration cohort with every scientific source byte a reviewer
    sees (gixrd_calibration.prepare_data_review). approve_evaluation permits collecting and storing
    blind expert reviews of these runs only, not comparing them with the judges. A run-level
    GixrdRunPacket decision never stands in for it. Synthetic cohorts make no packet."""
    schema_version: Literal['gixrd-calibration-source-packet.v1'] = 'gixrd-calibration-source-packet.v1'
    input_kind: Literal['gixrd_calibration_cohort'] = 'gixrd_calibration_cohort'
    scope: Literal['collect_expert_reviews'] = 'collect_expert_reviews'
    cohort_sha256: Digest
    runs: tuple[CalibrationRun, ...] = Field(min_length=1)
    run_sha256s: tuple[Digest, ...] = Field(min_length=1)
    synthetic: Literal[False] = False
    created_by: SafeID


class SelectedReview(Record):
    measurement: Digest
    run_id: Annotated[str, Field(pattern=r'^run-[0-9a-f]{12}$')]
    principal_id: SafeID
    digest: Digest


class GixrdCalibrationComparisonPacket(DataPacket):
    """The exact expert review records selected as the reference for one calibration cohort
    (gixrd_calibration.prepare_comparison). approve_evaluation permits comparing exactly these
    records with the cohort's stored judge assessments. A newer review needs a new packet."""
    schema_version: Literal['gixrd-calibration-comparison-packet.v1'] = 'gixrd-calibration-comparison-packet.v1'
    input_kind: Literal['gixrd_calibration_reference'] = 'gixrd_calibration_reference'
    scope: Literal['compare_selected_reviews_with_judges'] = 'compare_selected_reviews_with_judges'
    cohort_sha256: Digest
    source_packet_sha256: Digest
    source_decision_sha256: Digest
    reference_protocol: Literal['gixrd-run-method-v1'] = 'gixrd-run-method-v1'
    reference_rule: Literal['gixrd-calibration-reference-v1'] = 'gixrd-calibration-reference-v1'
    reviews: tuple[SelectedReview, ...] = Field(min_length=1)
    timing: Literal['descriptive_review_time_only'] = 'descriptive_review_time_only'
    synthetic: Literal[False] = False
    created_by: SafeID


CALIBRATION_PACKETS = (GixrdCalibrationSourcePacket, GixrdCalibrationComparisonPacket)


class GixrdCorrectionPacket(TrainingPacket):
    schema_version: Literal['gixrd-correction-review-packet.v1'] = 'gixrd-correction-review-packet.v1'
    source_packet: GixrdRunPacket
    correction_attempts: tuple[Digest, ...] = Field(min_length=1)
    record_format: Literal['phaseeval.gixrd-correction-record.v1'] = 'phaseeval.gixrd-correction-record.v1'
    action_policy_sft_ready: Literal[False] = False
    trainer_admission_authorized: Literal[False] = False


PACKETS = TypeAdapter(Annotated[DataPacket | TrainingPacket | GixrdCorrectionPacket | DiagnosticPacket | GrazingTaskPacket | GixrdRunPacket | GixrdCalibrationSourcePacket | GixrdCalibrationComparisonPacket,
                                Field(discriminator='schema_version')])
DECISIONS = TypeAdapter(Annotated[DataDecision | TrainingDecision, Field(discriminator='schema_version')])


def read_packet_blob(store, found, sha):
    # ponytail: the real F8 selection is 75 MiB. Bound this owner-only aggregate at
    # 128 MiB; larger selections need a streaming reader, not a global blob-limit increase.
    if isinstance(found, TrainingPacket) and sha == found.training_selection.selected_sha256:
        return store.read_blob(BlobDigest(sha), maximum=128 * 1024 * 1024)
    return store.read_blob(BlobDigest(sha))


def owner(principal):
    if not is_admin_owner(principal):
        raise HTTPException(403, 'Data review requires an owner session. This audit is not blinded.')


def packet(store, digest):
    path = store.root / 'data-review-packets' / f'{digest}.json'
    if not path.exists():
        raise FileNotFoundError('Data review packet not found')
    raw = _read_bytes(path)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Data review packet has changed')
    return PACKETS.validate_json(raw)


def verify_packet(store, found, for_approval=False):
    if isinstance(found, GixrdCorrectionPacket):
        from .gixrd_corrections import verify
        verify(store, found)
        return
    if isinstance(found, GrazingTaskPacket):
        from .grazing_task_review import verify
        verify(store, found)
        return
    if isinstance(found, GixrdRunPacket):
        from .gixrd_data_review import verify
        verify(store, found)
        return
    if isinstance(found, CALIBRATION_PACKETS):
        from .gixrd_calibration import verify_packet as verify
        verify(store, found)
        return
    labels = LabelStore(store)
    for item in found.items:
        snap = labels._snapshot(item.snapshot)
        allowed_kinds = ('agent_answer', 'expert_correction') if isinstance(found, TrainingPacket) else ('agent_answer',)
        if snap.kind not in allowed_kinds:
            raise ValueError('Data review links must name analysis snapshots, never reference answers')
    for artifact in found.files:
        read_packet_blob(store, found, artifact.sha256)
    if isinstance(found, TrainingPacket):
        verify_training_selection(store, labels, found, for_approval)


def verify_training_selection(store, labels, found, for_approval):
    selection = found.training_selection
    files = {f.sha256 for f in found.files}
    if not {selection.manifest_sha256, selection.selected_sha256, *selection.feedback_sha256} <= files:
        raise ValueError('The selection, manifest and included feedback must be frozen packet files')
    manifest = json.loads(store.read_blob(BlobDigest(selection.manifest_sha256)))
    selected = [json.loads(line) for line in read_packet_blob(store, found, selection.selected_sha256).splitlines() if line.strip()]
    if not isinstance(manifest, dict) or manifest.get('selected_sha256') != selection.selected_sha256:
        raise ValueError('The manifest must name the exact selected data bytes')
    # ponytail: F8 SFT is the supported producer format. Add an explicit RL manifest contract
    # before accepting RL selections; an SFT data approval never grants RL use.
    if manifest.get('schema') != 'sft_manifest_v2' or selection.use != 'sft_target':
        raise ValueError('Only the F8 SFT selection format is supported by this importer')
    for rows in (selected, manifest.get('selected'), manifest.get('rejected')):
        if not isinstance(rows, list) or any(not isinstance(r, dict) or not isinstance(r.get('episode_id'), str) for r in rows):
            raise ValueError('Selection records need episode IDs')
        if len({r['episode_id'] for r in rows}) != len(rows):
            raise ValueError('Duplicate episode in selection')
    included = {r['episode_id'] for r in selected}
    if included != {r['episode_id'] for r in manifest['selected']} or included != set(selection.episodes):
        raise ValueError('Selected data, manifest and scientific review links disagree')
    if included & {r['episode_id'] for r in manifest['rejected']}:
        raise ValueError('An episode cannot be both selected and excluded')
    if set(selection.episodes.values()) != {i.snapshot for i in found.items}:
        raise ValueError('Every selected episode must link to a packet review snapshot')
    if not for_approval:
        return
    paths = [store._path(labels._snapshot(sha).origin) for sha in selection.episodes.values()]
    attempts = {digest for path in paths for digest, _ in path}
    for path in paths:
        for _, attempt in path:
            actor = getattr(attempt, 'actor', None)
            if isinstance(actor, HumanActor) and not labels.allows(actor.principal_id, 'training'):
                raise ValueError('An included expert correction lacks current training permission')
    # Reuse the existing permission filter. Withdrawal invalidates an approval at consumption.
    allowed = [r for group in labels.export_records('training') for r in group]
    allowed.extend(labels.export_trajectory_reviews('training'))
    by_digest = {hashlib.sha256(canonical_bytes(r)).hexdigest(): r for r in allowed}
    for sha in selection.feedback_sha256:
        record = by_digest.get(sha)
        if record is None or store.read_blob(BlobDigest(sha)) != canonical_bytes(record):
            raise ValueError('Included feedback is unavailable or lacks current training permission')
        if hasattr(record, 'snapshot') and record.snapshot not in selection.episodes.values():
            raise ValueError('Included feedback belongs to another review selection')
        if hasattr(record, 'step') and record.step.attempt not in attempts:
            raise ValueError('Included step feedback belongs to another trajectory')


# Steps a sample summary names. dose, recover and diffract are workflow bookkeeping; the
# specimen text says what was recovered and measured.
PROCESSED = {'mix': 'mixed', 'mill': 'milled', 'press': 'pressed', 'dry': 'dried', 'calcine': 'calcined',
             'anneal': 'annealed', 'sinter': 'sintered', 'react': 'reacted', 'quench': 'quenched',
             'heat': 'heated', 'other': 'processed'}
SPOT_CHECK = ' · Random spot check'  # how install_training_review.py marks a spot check in an item title


def sample_text(material: MaterialContext) -> str:
    """'Al(OH)3 + CaCO3, heated 200 °C for 60 min in a box furnace. Powder recovered after heating.'"""
    precursors = ' + '.join(p.formula.value for p in material.precursors) or 'Precursors not recorded'
    steps = []
    for step in material.processing:
        if step.operation.value not in PROCESSED:
            continue
        parts = [PROCESSED[step.operation.value]]
        if step.temperature_c is not None:
            parts.append(f'{step.temperature_c.value:g} °C')
        if step.duration_min is not None:
            parts.append(f'for {step.duration_min.value:g} min')
        if step.equipment is not None:
            parts.append(f'in a {step.equipment.value}')
        elif step.furnace is not None:
            parts.append(f'in furnace {step.furnace.value}')
        steps.append(' '.join(parts))
    text = f'{precursors}, {", then ".join(steps)}.' if steps else f'{precursors}. No processing recorded.'
    specimen = material.specimen.value.strip() if material.specimen else ''
    return f'{text} {specimen}' if specimen else text


def delegate_id(request: Request) -> str | None:
    """The configured owner-rater delegate, whose records are this owner's scientific review.
    Only the launcher configures one; without it no record counts as this owner's review."""
    sessions = configured_sessions(request)
    return sessions.review_id if sessions else None


def review_status(labels, digest, snap, rater_id):
    """One rater's own latest sign-off, rubric labels and method verdict on a snapshot, read by
    principal id because the caller is the admin owner. With no delegate (rater_id None) the
    row is unreviewed: another rater's sign-off is not this owner's review and must not satisfy
    the approval gate or open the reference. Model judge labels never count."""
    expected = ({(item, p.phase_id) for p in snap.phases for item in PHASE_ITEMS}
                | {(item, None) for item in ANALYSIS_ITEMS})
    if rater_id is None:
        return None, {'signoff': None, 'labels_recorded': 0, 'labels_expected': len(expected),
                      'method_verdict': None, 'rater': None}
    signoffs, marks, reviews = labels.review_records(digest)
    signoff = next((s for s in reversed(signoffs) if s.rater.principal_id == rater_id), None)
    recorded = {(m.item, m.phase_id) for m in marks if m.rater.principal_id == rater_id} & expected
    methods = reviews.get(rater_id, ())
    return signoff, {'signoff': signoff.verdict if signoff else None, 'labels_recorded': len(recorded),
                     'labels_expected': len(expected), 'method_verdict': methods[-1].verdict if methods else None,
                     'rater': rater_id if signoff or recorded or methods else None}


def reference_after_signoff(labels, snap, signoff):
    """None before the rater's sign-off on this snapshot. After it, the custody reference opens
    under the existing reveal rule: the rater signed off every snapshot of the pattern's cohort
    and every assigned rater is done. No custody reference for the case: none_on_file."""
    if signoff is None:
        return None
    reference = snapshots._reference(snap.case_id)
    if reference is None:
        return {'state': 'none_on_file'}
    if not labels._reveal(signoff.rater.principal_id, snap.root).revealed:
        return None
    ids = tuple(p.phase_id for p in snap.phases)
    return {'phases': reference['phases'],
            'match': snapshots._match(ids, reference, 'answer' if snap.answered else 'best_fit')}


def packet_rows(store, found, delegate):
    """One row per packet item, in packet order, from the frozen snapshot, its root's case
    manifest and the delegate's own records. Nothing from the producer manifest."""
    if isinstance(found, GixrdCorrectionPacket):
        from .gixrd_corrections import rows
        return rows(store, found)
    if isinstance(found, GrazingTaskPacket):
        from .grazing_task_review import rows
        return rows(store, found)
    if isinstance(found, GixrdRunPacket):
        from .gixrd_data_review import rows
        return rows(store, found)
    if isinstance(found, CALIBRATION_PACKETS):
        from .gixrd_calibration import packet_rows as rows
        return rows(store, found)
    labels = LabelStore(store)
    episodes = ({s: e for e, s in found.training_selection.episodes.items()}
                if isinstance(found, TrainingPacket) else {})
    samples, rows = {}, []
    for item in found.items:
        snap = labels._snapshot(item.snapshot)
        if snap.root not in samples:
            samples[snap.root] = sample_text(store._path(snap.root)[0][1].case.material)
        signoff, review = review_status(labels, item.snapshot, snap, delegate)
        heights = [p.height_percent for p in snap.residual_peaks if math.isfinite(p.height_percent)]  # as the queue rail
        rows.append({
            'snapshot': item.snapshot, 'title': item.title, 'sample': samples[snap.root],
            'case_id': snap.case_id, 'attempt_id': episodes.get(item.snapshot, snap.origin),
            'spot_check': item.title.endswith(SPOT_CHECK), 'answered': snap.answered,
            'phases': [{'formula': p.formula or p.phase_id, 'space_group': p.space_group,
                        'weight_percent': p.weight_percent, 'weight_percent_error': p.weight_percent_error}
                       for p in snap.phases],
            'fit': None if snap.fit_curve_sha256 is None else {
                'stage': snap.stage, 'rwp_percent': snap.rwp_percent, 'gof': snap.gof,
                'quantification': snap.quantification},
            'checks': [{'code': c.code, 'name': c.name, 'status': c.status, 'detail': c.detail} for c in snap.checks],
            'residual_max_pct': round(max(heights), 2) if heights else None, 'residual_peaks': len(heights),
            'review': review, 'reference': reference_after_signoff(labels, snap, signoff)})
    return rows


def unreviewed_count(store, found, delegate):
    if isinstance(found, GixrdCorrectionPacket):
        return 0
    if isinstance(found, CALIBRATION_PACKETS):
        return 0  # the decision covers expert review collection or an exact review selection; the owner's own judgments are not its input
    if isinstance(found, GixrdRunPacket):
        return sum(not r['judged'] for r in packet_rows(store, found, delegate))
    labels = LabelStore(store)
    return sum(review_status(labels, i.snapshot, labels._snapshot(i.snapshot), delegate)[0] is None
               for i in found.items)


def contradictions(store, found):
    """Titles of packet items whose human raters' latest sign-offs disagree: one would sign and
    another would not. No approval holds while one remains. A rater revises the sign-off, or a new
    packet leaves the item out. unresolved takes no position, so it conflicts with nothing.
    GIXRD and calibration packets keep their reviews outside the label store."""
    if isinstance(found, (GixrdCorrectionPacket, GrazingTaskPacket, GixrdRunPacket, *CALIBRATION_PACKETS)):
        return []
    labels = LabelStore(store)
    titles = []
    for item in found.items:
        latest = {s.rater.principal_id: s.verdict for s in labels.review_records(item.snapshot)[0]}
        if {'would_sign', 'would_not_sign'} <= set(latest.values()):
            titles.append(item.title)
    return titles


def decision_history(store, digest):
    directory = store.root / 'data-review-decisions' / digest
    history, seen, name = [], set(), 'first.json'
    while os.path.lexists(directory / name):
        record = DECISIONS.validate_json(_read_bytes(directory / name))
        sha = hashlib.sha256(canonical_bytes(record)).hexdigest()
        if sha in seen or record.packet_sha256 != digest or record.supersedes != (history[-1]['digest'] if history else None):
            raise ValueError('Invalid data review history')
        seen.add(sha)
        history.append({'digest': sha, 'record': record.model_dump(mode='json')})
        name = f'after-{sha}.json'
    return history


@router.get('/data-review', include_in_schema=False)
def page():
    return FileResponse(ASSETS / 'data-review.html', headers={'Cache-Control': 'no-cache'})


@router.get('/api/attempts/data-review')
def queue(store: Store, principal: Authenticated):
    owner(principal)
    rows = []
    for path in sorted((store.root / 'data-review-packets').glob('*.json')):
        # The operator installs packets. The browser never chooses a filesystem path.
        if len(path.stem) != 64 or any(c not in '0123456789abcdef' for c in path.stem):
            continue
        found = call_workbench(packet, store, path.stem)
        history = call_workbench(decision_history, store, path.stem)
        rows.append({'digest': path.stem, 'title': found.title, 'dataset_version': found.dataset_version,
                     'decision': history[-1]['record']['decision'] if history else 'unreviewed'})
    return {'items': rows}


@router.post('/api/attempts/data-review/from-giwaxs/{digest:hex64}', status_code=201)
def grazing_task(digest: str, body: GrazingTaskRequest, store: Store, principal: Authenticated):
    from .giwaxs_remote import OWNER_FILE, SOCKET
    from .giwaxs_routes import checkpoint_session, correction_export
    from .grazing_task_review import freeze
    owner(principal)
    # ponytail: freeze on the server that owns the evidence. Cross-store publication
    # needs a verified artifact transfer, not a link to a packet in the wrong store.
    if SOCKET in os.environ or OWNER_FILE in os.environ:
        raise HTTPException(503, 'Create the task review on the server that stores the GIWAXS evidence.')
    if body.timing is not None:
        checkpoint_session(digest, body.timing, store, principal)
    frozen = json.loads(correction_export(digest, store, principal).body)
    definition = GrazingTaskDefinition.model_validate(body.model_dump(exclude={'timing'}))
    return call_workbench(freeze, store, principal, digest, definition, frozen)


@router.get('/api/attempts/data-review/{digest:hex64}')
def review(digest: str, store: Store, principal: Authenticated):
    owner(principal)
    found = call_workbench(packet, store, digest)
    call_workbench(verify_packet, store, found)
    return {'digest': digest, 'packet': found.model_dump(mode='json'),
            'history': call_workbench(decision_history, store, digest)}


@router.get('/api/attempts/data-review/{digest:hex64}/rows')
def rows(digest: str, request: Request, store: Store, principal: Authenticated):
    owner(principal)
    found = call_workbench(packet, store, digest)
    call_workbench(verify_packet, store, found)
    return {'items': call_workbench(packet_rows, store, found, delegate_id(request))}


@router.get('/api/attempts/data-review/{digest:hex64}/files/{sha:hex64}')
def file(digest: str, sha: str, store: Store, principal: Authenticated):
    owner(principal)
    found = call_workbench(packet, store, digest)
    artifact = next((f for f in found.files if f.sha256 == sha), None)
    if artifact is None:
        raise HTTPException(404, 'File is not part of this review packet')
    raw = call_workbench(read_packet_blob, store, found, sha)
    return Response(raw, media_type='text/plain', headers={
        'Content-Disposition': f'attachment; filename="{artifact.name}"', 'X-Content-Type-Options': 'nosniff'})


@router.post('/api/attempts/data-review/{digest:hex64}/decision', status_code=201)
def decide(digest: str, body: DataDecisionRequest | TrainingDecisionRequest, request: Request, store: Store,
           principal: Authenticated):
    owner(principal)
    found = call_workbench(packet, store, digest)
    call_workbench(verify_packet, store, found, body.decision == 'approve_training')
    training = isinstance(found, TrainingPacket)
    if isinstance(found, DiagnosticPacket) and body.decision.startswith('approve_'):
        raise HTTPException(422, 'Diagnostic review cannot approve data use')
    synthetic = found.source_packet.synthetic if isinstance(found, GixrdCorrectionPacket) else isinstance(found, GixrdRunPacket) and found.synthetic
    if synthetic and body.decision.startswith('approve_'):
        raise HTTPException(422, 'A synthetic software example cannot be approved for data use')
    if (body.decision == 'approve_training' and not training) or (body.decision == 'approve_evaluation' and training):
        raise HTTPException(422, 'The decision must match this packet\'s stated use')
    history = call_workbench(decision_history, store, digest)
    for row in history:
        prior = row['record']
        if prior['submission_id'] == body.submission_id:
            if prior['decided_by'] == principal.principal_id and all(prior[k] == v for k, v in body.model_dump().items()):
                return row
            raise HTTPException(409, 'Submission ID already names another decision')
    # A new approval needs every attempt signed off by the reviewer, or a note on the rest.
    # An identical retry above returns the saved decision unchanged.
    # A note copied from an earlier decision names nothing about this one, so it counts as no note.
    # A disagreement between raters blocks approval outright. A note does not settle it.
    if body.decision.startswith('approve_') and (conflicts := call_workbench(contradictions, store, found)):
        raise HTTPException(422, f'Raters disagree on {", ".join(conflicts)}. Resolve the disagreement, '
                            'or prepare a new packet without these attempts.')
    prior_notes = {row['record']['note'].strip() for row in history}
    if body.decision.startswith('approve_') and body.note.strip() in {'', *prior_notes}:
        unreviewed = call_workbench(unreviewed_count, store, found, delegate_id(request))
        if unreviewed and isinstance(found, GixrdRunPacket):
            raise HTTPException(422, 'This packet holds no saved judgment of yours on the submitted attempt. Save one in GIXRD review '
                                'and prepare a new packet, or name what is unreviewed and the reason in a new note.')
        if unreviewed:
            raise HTTPException(422, f'{unreviewed} of {len(found.items)} attempts have no sign-off. Sign them off '
                                'in the workbench, or name the unreviewed attempts and the reason in a new note.')
    if body.supersedes != (history[-1]['digest'] if history else None):
        raise HTTPException(409, 'Decision changed. Reload before saving.')
    fields = dict(**body.model_dump(), packet_sha256=digest, dataset_version=found.dataset_version,
        approval_scope=found.approval_scope, decided_by=principal.principal_id, created_at_utc=store._clock())
    record = (TrainingDecision(**fields, training_selection=found.training_selection,
        training_authorized=body.decision == 'approve_training') if training else DataDecision(**fields))
    raw = canonical_bytes(record)
    name = f'after-{body.supersedes}.json' if body.supersedes else 'first.json'
    if not _publish_once(store.root / 'data-review-decisions' / digest / name, raw):
        raise HTTPException(409, 'Decision changed. Reload before saving.')
    return {'digest': hashlib.sha256(raw).hexdigest(), 'record': record.model_dump(mode='json')}


@router.get('/api/attempts/data-review/{digest:hex64}/training-approval')
def training_approval(digest: str, store: Store, principal: Authenticated):
    """Current permission for the exact frozen inputs. This endpoint never launches work or
    writes a producer's GO file. Consumers must authenticate here, not trust a copied tag."""
    owner(principal)
    found = call_workbench(packet, store, digest)
    call_workbench(verify_packet, store, found, True)
    if isinstance(found, GixrdCorrectionPacket) and found.source_packet.synthetic:
        raise HTTPException(422, 'A synthetic software example cannot be approved for data use')
    history = call_workbench(decision_history, store, digest)
    if not isinstance(found, TrainingPacket) or not history or history[-1]['record']['decision'] != 'approve_training':
        raise HTTPException(409, 'This exact training selection has no current approval')
    # Like withdrawn permission, a disagreement recorded after approval stops consumption.
    if conflicts := call_workbench(contradictions, store, found):
        raise HTTPException(409, f'Raters now disagree on {", ".join(conflicts)}. This approval no longer holds.')
    return history[-1]


@router.post('/api/attempts/data-review/{digest:hex64}/training-receipt')
def training_receipt(digest: str, body: ReceiptRequest, store: Store, principal: Authenticated):
    owner(principal)
    if isinstance(call_workbench(packet, store, digest), GixrdCorrectionPacket):
        raise HTTPException(403, 'Retrospective correction export does not issue trainer admission receipts')
    current = training_approval(digest, store, principal)
    if current['digest'] != body.decision_sha256:
        raise HTTPException(409, 'Approval changed. Review the current decision before exporting.')
    try:
        receipt = sign(store, current, store._clock())
    except FileNotFoundError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (ValueError, TimeoutError) as exc:
        raise HTTPException(503, 'The approval could not be signed. No receipt was issued.') from exc
    if training_approval(digest, store, principal) != current:
        raise HTTPException(409, 'Approval changed while exporting. No receipt was issued.')
    return receipt
