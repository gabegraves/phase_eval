"""Exact retrospective GIXRD correction records. No action-policy targets or trainer admission."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import Response

from pydantic import Field, JsonValue

from . import gixrd_agent as ga, gixrd_data_review as source, gixrd_review as review
from .data_review import GixrdCorrectionPacket, packet, training_approval
from .labels import CORRECTION_PERMISSION_TEXT_VERSION, LabelStore
from .model import Digest, Record, canonical_bytes
from .store import _publish_once, _read_bytes


class CorrectionRecord(Record):
    schema_version: Literal['phaseeval.gixrd-correction-record.v1']
    episode_id: str
    measurement_sha256: Digest
    run_id: str
    run_sha256: Digest
    before_attempt_sha256: Digest
    correction_attempt_sha256: Digest
    judgment_sha256: Digest
    reviewer_id: str
    permission_record_sha256: Digest
    ancestor_attempts: list[Digest]
    evidence_sha256: list[Digest]
    settings: dict[str, JsonValue]
    tool_identity: dict[str, str]
    reason: str
    correction_rationale: str | None
    source_review_sha256: Digest
    context_basis: Literal['retrospective_completed_run_and_correction_ancestors']
    original_call_context: list[dict[str, JsonValue]]
    human_request_receipt_sha256: Digest
    human_request_retained: bool
    human_request_wire_bytes_retained: bool
    expert_prior_visibility: Literal['unknown']
    scientific_acceptance: Literal['unknown']
    synthetic: bool
    action_policy_sft_ready: Literal[False]
    trainer_admission_authorized: Literal[False]


class CorrectionManifest(Record):
    schema_: Literal['gixrd_correction_manifest_v1'] = Field(alias='schema')
    record_format: Literal['phaseeval.gixrd-correction-record.v1']
    use: Literal['sft_correction_records']
    selected_sha256: Digest
    selected: list[CorrectionRecord]
    rejected: list[dict[str, JsonValue]]
    action_policy_sft_ready: Literal[False]
    trainer_admission_authorized: Literal[False]


class SelectionRequest(Record):
    corrections: tuple[Digest, ...] = Field(min_length=1, max_length=100)


class ExportRequest(Record):
    packet_sha256: Digest
    decision_sha256: Digest
    use: str = 'sft_correction_records'


def _json(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _context(run):
    contexts = []
    for call in run['provider_calls']:
        prefix = copy.deepcopy(run)
        stop = next((i for i, step in enumerate(prefix['steps']) if step['source'] == 'agent' and step['turn'] == call['turn']), None)
        if stop is None:
            raise ValueError('Original provider call has no matching agent step')
        prefix['steps'] = prefix['steps'][:stop]
        request = {'model': run['config']['model'], 'messages': ga.messages(prefix),
                   'tools': run['config']['tools'], 'tool_choice': 'auto', **run['config']['decoding']}
        raw = json.dumps(request, ensure_ascii=False, allow_nan=False).encode()
        if _sha(raw) != call['request_sha256']:
            raise ValueError('Original provider request context does not match its recorded hash')
        contexts.append({'turn': call['turn'], 'request_sha256': call['request_sha256'], 'request': request})
    return contexts


def _build(store, principal, m, run_id, corrections):
    review._owner(principal)
    if len(set(corrections)) != len(corrections):
        raise ValueError('Choose each executed correction once')
    native, blobs = source._build(store, principal, m, run_id)
    run = json.loads(blobs[native.run_sha256])
    records = ga.run_review(store, principal, m, run_id)
    latest_pairs = {tuple(sorted((j.attempt, j.compared_with))): review.ExportJudgment(digest=digest, judgment=j)
                    for digest, j in review.judgments(store, principal, m)
                    if j.compared_with is not None and (j.attempt in native.attempts or j.compared_with in native.attempts)}
    contexts = _context(run)
    labels = LabelStore(store)
    permission = labels._permission(principal.principal_id)
    if not (permission and permission.participation_and_storage and permission.training
            and permission.permission_text_version == CORRECTION_PERMISSION_TEXT_VERSION
            and permission.correction_records_and_reasons):
        raise PermissionError('Current consent must explicitly include correction records and reasons for training')
    permission_raw = canonical_bytes(permission)
    permission_sha = _sha(permission_raw)
    blobs[permission_sha] = permission_raw
    selected, extra = [], []
    for key in corrections:
        correction, _ = review.attempt(store, principal, m, key)
        if correction.actor.principal_type != 'user' or correction.actor.principal_id != principal.principal_id:
            raise ValueError('A correction must be an executed attempt by the consenting human reviewer')
        ancestors, cursor = [], correction
        seen = {key}
        while cursor.parent is not None:
            if cursor.parent in seen:
                raise ValueError('Correction ancestry contains a cycle')
            seen.add(cursor.parent)
            ancestors.append(cursor.parent)
            cursor, _ = review.attempt(store, principal, m, cursor.parent)
        comparisons = []
        for pair, judgment in latest_pairs.items():
            j = judgment.judgment
            before = j.compared_with if j.attempt == key else j.attempt
            preferred = {'this_attempt': j.attempt, 'compared_attempt': j.compared_with}.get(j.preference)
            if (key in pair and before in ancestors and before in native.attempts and preferred == key
                    and all(c.call != 'cannot_assess' for c in j.claims)):
                comparisons.append(judgment)
        if not comparisons:
            raise ValueError('An executed correction needs an explicit preferred comparison against its named run ancestor')
        judgment = max(comparisons, key=lambda j: j.judgment.created_at_utc)
        before = judgment.judgment.compared_with if judgment.judgment.attempt == key else judgment.judgment.attempt
        judgment_raw = _read_bytes(review._dir(store, 'judgments', m, principal.principal_id,
                                             judgment.judgment.submission_id + '.json'))
        if _sha(judgment_raw) != judgment.digest:
            raise ValueError('The selected correction judgment changed during preparation')
        blobs[judgment.digest] = judgment_raw
        extra.append(dict(name='judgment-' + judgment.digest[:16] + '.json', title='Exact correction preference judgment',
                          sha256=judgment.digest, media_type='application/json'))
        artifacts = []
        for digest in [key, *ancestors]:
            attempt, _ = review.attempt(store, principal, m, digest)
            blobs[digest] = canonical_bytes(attempt)
            for sha, title in [(digest, 'Executed attempt'), (attempt.result_sha256, 'Analysis result'),
                               (attempt.references_sha256, 'Reference positions')]:
                if sha != digest:
                    store.read_blob(sha)
                artifacts.append(sha)
                extra.append(dict(name='evidence-' + sha[:16] + '.json', title=title,
                                  sha256=sha, media_type='application/json'))
        request_path = review._dir(store, 'requests', m, principal.principal_id, correction.request_id + '.json')
        request_receipt = json.loads(_read_bytes(request_path))
        if request_receipt.get('attempt') != key or request_receipt.get('request_sha256') != correction.request_sha256:
            raise ValueError('The human correction request receipt names another attempt')
        body = request_receipt.get('request_body')
        if body is not None and _sha(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()) != correction.request_sha256:
            raise ValueError('The retained human correction request differs from its hash')
        wire = request_receipt.get('http_request_body_base64')
        wire = base64.b64decode(wire, validate=True) if wire is not None else None
        legacy_wire = request_receipt.get('http_request_body_utf8')
        if legacy_wire is not None:
            if wire is not None and wire != legacy_wire.encode('utf-8'):
                raise ValueError('The retained human request byte formats disagree')
            wire = legacy_wire.encode('utf-8')
        if wire is not None:
            if (_sha(wire) != request_receipt.get('http_request_body_sha256')
                    or review.AnalysisRequest.model_validate(json.loads(wire)).model_dump(mode='json', exclude={'timing'}) != body):
                raise ValueError('The retained raw human correction request differs from its execution')
        request_raw = _json(request_receipt)
        request_sha = _sha(request_raw)
        blobs[request_sha] = request_raw
        extra.append(dict(name='request-' + key[:16] + '.json', title='Human correction request receipt',
                          sha256=request_sha, media_type='application/json'))
        selected.append(dict(schema_version='phaseeval.gixrd-correction-record.v1', episode_id='correction-' + key,
            measurement_sha256=m, run_id=run_id, run_sha256=native.run_sha256, before_attempt_sha256=before,
            correction_attempt_sha256=key, judgment_sha256=judgment.digest, reviewer_id=principal.principal_id,
            permission_record_sha256=permission_sha, ancestor_attempts=ancestors, evidence_sha256=sorted(set(artifacts)),
            settings=correction.settings.model_dump(mode='json'), tool_identity=correction.tool,
            reason=judgment.judgment.reason, correction_rationale=correction.rationale,
            source_review_sha256=native.review_sha256, context_basis='retrospective_completed_run_and_correction_ancestors',
            original_call_context=contexts, human_request_receipt_sha256=request_sha,
            human_request_retained=body is not None, human_request_wire_bytes_retained=wire is not None, expert_prior_visibility='unknown', scientific_acceptance='unknown', synthetic=native.synthetic,
            action_policy_sft_ready=False, trainer_admission_authorized=False))
    selected = [CorrectionRecord.model_validate(row).model_dump(mode='json') for row in selected]
    selected_raw = b''.join(_json(row) for row in selected)
    selected_sha = _sha(selected_raw)
    rejected = [dict(episode_id='attempt-' + a, reasons=['Original run attempt retained as evidence, not a correction target']) for a in native.attempts]
    rejected += [dict(episode_id='correction-' + a, reasons=['Not explicitly selected'])
                 for a in source._compared(records, native.attempts) if a not in corrections]
    rejected += [dict(episode_id='feedback-' + f.digest, reasons=['Suggested correction text is not an executed human attempt'])
                 for f in records.call_feedback if f.feedback.correction]
    manifest = dict(schema='gixrd_correction_manifest_v1', record_format='phaseeval.gixrd-correction-record.v1',
        use='sft_correction_records', selected_sha256=selected_sha, selected=selected, rejected=rejected,
        action_policy_sft_ready=False, trainer_admission_authorized=False)
    manifest_raw = _json(CorrectionManifest.model_validate(manifest).model_dump(mode='json', by_alias=True))
    manifest_sha = _sha(manifest_raw)
    blobs.update({selected_sha: selected_raw, manifest_sha: manifest_raw})
    files = [f.model_dump() for f in native.files] + extra + [
        dict(name='consent.json', title='Exact correction-author consent', sha256=permission_sha, media_type='application/json'),
        dict(name='correction-records.jsonl', title='Retrospective correction records', sha256=selected_sha, media_type='text/plain'),
        dict(name='manifest.json', title='Selection and exclusions', sha256=manifest_sha, media_type='application/json')]
    files = list({f['sha256']: f for f in files}.values())
    found = GixrdCorrectionPacket(dataset_version='gixrd-corrections-' + selected_sha[:16],
        title='Executed GIXRD corrections · ' + native.facts['Specimen'],
        purpose='Review exact executed human corrections and their reasons for later learning-data preparation.',
        approval_scope='Retrospective correction-record export for SFT preparation only. No action-policy targets, trainer admission, evaluation or RL use.',
        facts={'Scientific acceptance': 'Unknown. Preference does not establish scientific acceptance.',
               'Context': 'Retrospective completed run and correction ancestors. Prior expert visibility is unknown.',
               'Training': 'Separate target conversion and trainer admission remain required.'},
        items=[dict(snapshot=row['correction_attempt_sha256'], title='Executed correction', context=row['reason'],
                    candidates='Explicitly preferred human descendant', result='Scientific acceptance unknown') for row in selected],
        checks=[], files=files, source_packet=native, correction_attempts=corrections,
        training_selection=dict(run_id=run_id, use='sft_correction_records', manifest_sha256=manifest_sha,
            selected_sha256=selected_sha, episodes={row['episode_id']: row['correction_attempt_sha256'] for row in selected}))
    return found, blobs


def freeze(store, principal, m, run_id, request):
    found, blobs = _build(store, principal, m, run_id, request.corrections)
    store._put_blobs(blobs)
    verify(store, found)
    raw = canonical_bytes(found)
    digest = _sha(raw)
    created = _publish_once(store.root / 'data-review-packets' / (digest + '.json'), raw)
    return {'digest': digest, 'review_url': '/data-review?packet=' + digest, 'replayed': not created}


def verify(store, found):
    from phaseeval.api.auth import Principal, PrincipalType
    principal = Principal(found.source_packet.created_by, PrincipalType.USER, frozenset({'owner'}))
    expected, blobs = _build(store, principal, found.source_packet.measurement_sha256,
                             found.source_packet.run_id, found.correction_attempts)
    if canonical_bytes(expected) != canonical_bytes(found):
        raise ValueError('Correction evidence, source context, selection or current consent changed. Prepare a new packet.')
    source.verify(store, found.source_packet)
    for f in found.files:
        raw = store.read_blob(f.sha256, maximum=128 * 1024 * 1024)
        if f.sha256 in blobs and raw != blobs[f.sha256]:
            raise ValueError('Frozen correction evidence changed')


def rows(store, found):
    verify(store, found)
    consent = json.loads(store.read_blob(next(f.sha256 for f in found.files if f.name == 'consent.json')))
    selected = [json.loads(line) for line in store.read_blob(found.training_selection.selected_sha256).splitlines()]
    return [dict(kind='gixrd_correction', snapshot=row['correction_attempt_sha256'], judged=True, measurement=found.source_packet.measurement_sha256,
                 consent=consent, **row) for row in selected]


def export(store, principal, request):
    review._owner(principal)
    if request.use != 'sft_correction_records':
        raise HTTPException(403, 'This export permits retrospective SFT correction records only. Evaluation and RL remain held.')
    found = packet(store, request.packet_sha256)
    if not isinstance(found, GixrdCorrectionPacket):
        raise HTTPException(403, 'An exact native GIXRD correction selection is required')
    current = training_approval(request.packet_sha256, store, principal)
    if current['digest'] != request.decision_sha256:
        raise HTTPException(409, 'Approval changed. Review the latest exact decision.')
    raw = _json(dict(schema_version='phaseeval.gixrd-correction-export.v1',
        record_format=found.record_format, packet_sha256=request.packet_sha256,
        decision_sha256=current['digest'], use=request.use, action_policy_sft_ready=False,
        trainer_admission_authorized=False, approval_check_url='/api/attempts/data-review/' + request.packet_sha256 + '/training-approval',
        manifest=json.loads(store.read_blob(found.training_selection.manifest_sha256)),
        evidence_encoding='base64',
        evidence={f.sha256: base64.b64encode(store.read_blob(f.sha256, maximum=128 * 1024 * 1024)).decode('ascii') for f in found.files}))
    if training_approval(request.packet_sha256, store, principal) != current:
        raise HTTPException(409, 'Approval changed during export')
    return Response(raw, media_type='application/json', headers={'Cache-Control': 'no-store'})
