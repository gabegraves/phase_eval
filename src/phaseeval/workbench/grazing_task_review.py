"""Freeze an existing GI analysis and its corrections for task-definition review.

This is the development intake boundary. It deliberately has no training export or
evaluation approval: retrospective owner corrections are not qualified demonstrations.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from phaseeval.giwaxs import MethodPacket
from .data_review import GrazingTaskPacket
from .model import BlobDigest, canonical_bytes
from .store import _publish_once


def freeze(store, principal, digest, definition, review):
    packet = MethodPacket.model_validate(review['original_packet'])
    if packet.case is None:
        raise ValueError('A task needs a case with bound measurement inputs')
    raw = json.dumps(review, sort_keys=True, allow_nan=False).encode()
    review_sha = hashlib.sha256(raw).hexdigest()
    revision = hashlib.sha256(canonical_bytes(definition) + raw).hexdigest()
    store._put_blobs({review_sha: raw})
    source = packet.case.source
    found = GrazingTaskPacket(
        dataset_version='grazing-task-' + revision[:16], title=definition.title,
        purpose=definition.question, task=definition, method_packet_sha256=digest,
        correction_review_sha256=review_sha, created_by=principal.principal_id,
        approval_scope='Task definition and development feedback only. No evaluation, SFT, RL, or execution permission.',
        facts={'Input': 'GIWAXS detector image, supplied geometry, and mask',
               'Study': source.doi, 'Specimen': packet.case_id,
               'Attribution': source.attribution, 'License': source.license,
               'Partition': 'Exposed development. Keep this specimen and study out of an independent final test.',
               'Correction context': 'Retrospective packet and correction ancestors. Not actor-visible step context.'},
        items=[dict(snapshot=digest, title=definition.title, context=source.doi,
                    candidates=definition.accepted_alternatives, result='Independent scientific review pending')],
        checks=[dict(check_id=key, title=title, status='MISSING_EVIDENCE', evidence=evidence, next_step=next_step)
                for key, title, evidence, next_step in [
                    ('G1', 'Scientific task acceptance', 'Task criteria are proposed, not expert accepted.',
                     'Have an independent qualified scientist execute and accept the task and valid alternatives.'),
                    ('G2', 'Training examples', 'Owner corrections are unqualified and retrospective.',
                     'Record qualified corrections, consent, and the evidence available at each trained decision.'),
                    ('G3', 'Independent evaluation', 'This packet is exposed development data.',
                     'Select separate specimens and studies. Check model cutoffs and public exposure before data approval.')]],
        files=[dict(name='correction-review.json', title='Frozen analysis, corrections, and judgments',
                    sha256=review_sha, media_type='application/json')])
    verify(store, found)
    raw = canonical_bytes(found)
    key = hashlib.sha256(raw).hexdigest()
    _publish_once(store.root / 'data-review-packets' / f'{key}.json', raw)
    return {'digest': key, 'review_url': f'/data-review?packet={key}'}


def verify(store, found):
    from harness.agent.evidence import checked_bytes
    from harness.giwaxs.review import validate_annotation
    from .giwaxs_corrections import CorrectionRecord

    if [item.snapshot for item in found.items] != [found.method_packet_sha256]:
        raise ValueError('Task review must link its exact original method packet')
    if {f.sha256 for f in found.files} != {found.correction_review_sha256}:
        raise ValueError('Task review must bind its frozen correction export')
    review = json.loads(store.read_blob(BlobDigest(found.correction_review_sha256)))
    if review['packet_sha256'] != found.method_packet_sha256 or review['training_approved'] is not False:
        raise ValueError('Task review names another analysis or grants training use')
    registry = json.loads((store.root / 'giwaxs-packets.json').read_text())
    path = Path(registry[found.method_packet_sha256])
    packet = MethodPacket.model_validate_json(checked_bytes(path.parent, path.name, found.method_packet_sha256))
    if packet.case is None or packet.model_dump(mode='json') != review['original_packet']:
        raise ValueError('Frozen analysis differs from the registered method packet')
    validate_annotation(path, {'packet_sha256': found.method_packet_sha256, 'reviewer_source': 'human_unqualified',
        'reviewer_identity': found.created_by, 'verdict': 'defer', 'note': 'Integrity check only; not stored.'})
    for row in review['corrections']:
        record = CorrectionRecord.model_validate({k: v for k, v in row.items() if k not in {'digest', 'judgments'}})
        if (hashlib.sha256(canonical_bytes(record)).hexdigest() != row['digest']
            or record.packet_sha256 != found.method_packet_sha256 or record.principal_id != found.created_by):
            raise ValueError('Frozen correction identity differs')
        for ref in (record.evidence.files.values() if record.evidence else ()):
            checked_bytes(Path(ref.root), ref.file, ref.sha256)
        source_root = (store.root / 'giwaxs-corrections' / found.method_packet_sha256 / found.created_by
                       / 'operations' / record.request.idempotency_key / 'sources')
        for name, sha in record.sources.items():
            checked_bytes(source_root, name, sha)
    return review


def rows(store, found):
    review = verify(store, found)
    packet = review['original_packet']
    return [dict(snapshot=found.method_packet_sha256, title=found.title,
        sample=packet['case']['context'].get('sample', packet['case_id']),
        case_id=packet['case_id'], attempt_id=found.method_packet_sha256, spot_check=False,
        kind='grazing_task', answered=packet['submission'] is not None, phases=[], fit=None,
        checks=[], residual_max_pct=None, residual_peaks=0, reference=None,
        correction_count=len(review['corrections']),
        review=dict(signoff=None, labels_recorded=0, labels_expected=0, method_verdict=None))]
