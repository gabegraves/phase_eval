"""Owner development packets in the existing workbench. No scientific labels or rewards."""
from __future__ import annotations

import base64
import json
import os
import struct
import subprocess
import tempfile
import zlib
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from phaseeval.api.routes.attempts import Authenticated, Store
from phaseeval.giwaxs import CalibrationAudit, FileRef, MethodPacket
from .model import Digest, ReviewTiming
from . import giwaxs_corrections as corrections
from . import giwaxs_calibration_review as calibration_reviews
from . import review_sessions
from .labels import TrajectoryReviewRequest, is_admin_owner
from .page_routes import call_workbench
from .store import _publish_once
from .giwaxs_remote import GIWAXSRoute

router = APIRouter(prefix='/api/attempts/giwaxs', tags=['owner development review'], route_class=GIWAXSRoute)


def _owner(principal):
    if not is_admin_owner(principal):
        raise HTTPException(403, 'GIWAXS development packets require the owner credential; these packets are not blinded.')


def _packets(store):
    # An operator supplies existing frozen packets. The browser cannot select filesystem paths.
    path = store.root / 'giwaxs-packets.json'
    return json.loads(path.read_text()) if path.is_file() else {}


def _packet(store, principal, digest, validate_sources=True):
    from harness.agent.evidence import checked_bytes
    from harness.giwaxs.review import validate_annotation
    _owner(principal)
    path = _packets(store).get(digest)
    if path is None:
        raise HTTPException(404, 'No assigned GIWAXS packet')
    path = Path(path)
    # Full review and save validate the lineage. Listing packets or opening one file need
    # only its bound digest, not repeated decoding and hashing of every other specimen.
    if validate_sources:
        validate_annotation(path, {'packet_sha256': digest, 'reviewer_source': 'human_unqualified',
            'reviewer_identity': principal.principal_id, 'verdict': 'defer', 'note': 'Integrity check only; not stored.'})
    return path, MethodPacket.model_validate_json(checked_bytes(path.parent, path.name, digest))


def _calibration_audit(store, digest, packet):
    from harness.agent.evidence import checked_bytes
    registry = store.root / 'giwaxs-calibration-audits.json'
    entry = json.loads(registry.read_text()).get(digest) if registry.is_file() else None
    if entry is None:
        return None
    ref = FileRef.model_validate(entry)
    raw = checked_bytes(store.root, ref.file, ref.sha256)
    audit = CalibrationAudit.model_validate_json(raw)
    required = {'evidence:raw', 'evidence:geometry', 'evidence:mask'}
    if audit.packet_sha256 != digest or not required <= audit.inputs.keys():
        raise ValueError('Calibration audit does not bind this packet and its acquisition files')
    for key, sha in audit.inputs.items():
        if key not in packet.bound_files or packet.bound_files[key].sha256 != sha:
            raise ValueError('Calibration audit input differs from this packet')
        bound = packet.bound_files[key]
        checked_bytes(Path(bound.root), bound.file, sha)
    for source in audit.sources.values():
        checked_bytes(store.root, source.file, source.sha256)
    return {'sha256': ref.sha256, 'file': ref.file, 'report': audit.model_dump(mode='json')}


def _history(store, digest, principal):
    from harness.agent.evidence import checked_bytes
    directory = store.root / 'giwaxs-method-reviews' / digest / principal.principal_id
    records, seen, name = [], set(), 'first.json'
    while (directory / name).exists():
        record = json.loads(checked_bytes(directory, name))
        if record['submission_id'] in seen:
            raise ValueError('Review revision cycle')
        seen.add(record['submission_id'])
        records.append(record)
        name = 'after-' + record['submission_id'] + '.json'
    return records


def _timed(store, principal, digest, timing):
    """The owner's review timing names this packet and grows the owner's session of it."""
    if timing is None:
        return None
    if timing.snapshot != digest:
        raise HTTPException(422, 'Review timing names another packet')
    return call_workbench(review_sessions.checkpoint, store.root, 'giwaxs', principal.principal_id, timing, datetime.now(UTC))


def _sessions(store, digest, principal):
    found = call_workbench(review_sessions.sessions, store.root, 'giwaxs', principal.principal_id)
    return [s.model_dump(mode='json') for s in found if s.timing.snapshot == digest]


def _trace(packet):
    turns = []
    for index, step in enumerate(packet.trajectory['steps']):
        events = [e for e in packet.events if e.turn_index == index]
        turns.append({'source': step['source'], 'message': step.get('message') or '',
            'calls': [{'call_index': e.call_index, 'tool': e.function_name,
                       'command': json.dumps(e.arguments, indent=2), 'event_id': e.event_id} for e in events]})
        turns.append({'source': 'tool', 'message': '', 'calls': [
            {'call_index': e.call_index, 'tool': e.function_name, 'command': json.dumps(e.arguments, indent=2),
             'output': e.shown_observation, 'event_id': e.event_id} for e in events if e.shown_observation is not None]})
    return turns


@router.get('/queue')
def queue(store: Store, principal: Authenticated):
    _owner(principal)
    items = []
    for digest in _packets(store):
        _, packet = call_workbench(_packet, store, principal, digest, False)
        history = call_workbench(_history, store, digest, principal)
        items.append({'digest': digest, 'case_id': packet.case_id, 'kind': 'owner development',
                      'method_verdict': history[-1]['verdict'] if history else None})
    return {'items': items}


@router.get('/{digest:hex64}/review')
def review(digest: str, store: Store, principal: Authenticated):
    _, packet = call_workbench(_packet, store, principal, digest)
    return {'digest': digest, 'case_id': packet.case_id, 'kind': 'owner development',
            'case': packet.case.model_dump() if packet.case else None,
            'submission': packet.submission.model_dump() if packet.submission else None,
            'ending': packet.receipt['ending'], 'receipt': packet.receipt,
            'artifacts': {key: value.model_dump() for key, value in packet.artifacts.items()},
            'files': {key: value.model_dump() for key, value in packet.bound_files.items()},
            'calibration_audit': call_workbench(_calibration_audit, store, digest, packet),
            'calibration_reviews': call_workbench(calibration_reviews.history, store, digest, principal),
            'scientific_qualified': False, 'scientific_reward': None}


@router.get('/{digest:hex64}/calibration-review')
def calibration_review_history(digest: str, store: Store, principal: Authenticated):
    _, packet = call_workbench(_packet, store, principal, digest)
    return calibration_reviews.CalibrationReviewExport(packet_sha256=digest,
        audit=call_workbench(_calibration_audit, store, digest, packet),
        items=call_workbench(calibration_reviews.history, store, digest, principal)).model_dump(mode='json')


@router.post('/{digest:hex64}/calibration-review', status_code=201)
def save_calibration_review(digest: str, request: calibration_reviews.CalibrationReviewRequest,
                            store: Store, principal: Authenticated):
    _, packet = call_workbench(_packet, store, principal, digest)
    audit = call_workbench(_calibration_audit, store, digest, packet)
    _timed(store, principal, digest, request.timing)
    return call_workbench(calibration_reviews.save, store, digest, principal, audit, request)


@router.get('/{digest:hex64}/corrections')
def correction_history(digest: str, store: Store, principal: Authenticated):
    call_workbench(_packet, store, principal, digest, False)
    return {'items': call_workbench(corrections.list_records, store, digest, principal)}


@router.post('/{digest:hex64}/corrections', status_code=201)
def correct(digest: str, request: corrections.CorrectionRequest, store: Store, principal: Authenticated):
    _, packet = call_workbench(_packet, store, principal, digest)
    _timed(store, principal, digest, request.timing)
    return call_workbench(corrections.run, store, digest, principal, packet, request)


@router.post('/{digest:hex64}/corrections/{correction:hex64}/judgment', status_code=201)
def judge_correction(digest: str, correction: str, request: corrections.CorrectionJudgmentRequest,
                     store: Store, principal: Authenticated):
    call_workbench(_packet, store, principal, digest)
    _timed(store, principal, digest, request.timing)
    return call_workbench(corrections.judge, store, digest, principal, correction, request)


@router.get('/{digest:hex64}/corrections.json')
def correction_export(digest: str, store: Store, principal: Authenticated):
    _, packet = call_workbench(_packet, store, principal, digest)
    payload = {'schema_version': 'giwaxs-correction-review.v1', 'packet_sha256': digest,
               'original_packet': packet.model_dump(mode='json'),
               'corrections': call_workbench(corrections.export_records, store, digest, principal),
               'method_reviews': call_workbench(_history, store, digest, principal),
               'review_sessions': _sessions(store, digest, principal),
               'training_approved': False, 'scientific_qualified': False, 'scientific_reward': None}
    return Response(json.dumps(payload, indent=2, allow_nan=False), media_type='application/json',
                    headers={'Content-Disposition': f'attachment; filename="giwaxs-review-{digest[:12]}.json"'})


@router.get('/{digest:hex64}/trajectory-review')
def trajectory(digest: str, store: Store, principal: Authenticated):
    _, packet = call_workbench(_packet, store, principal, digest)
    return {'trace': _trace(packet), 'reviews': call_workbench(_history, store, digest, principal),
            'observations_separate': True,
            'limitations': ['Owner development review. Pass/Fail records a method opinion, not qualified scientific ground truth or training approval.',
                           'Actions and observations are separate events. Cite the observation that was available before an error.']}


@router.post('/{digest:hex64}/trajectory-review')
def save(digest: str, request: TrajectoryReviewRequest, store: Store, principal: Authenticated):
    from harness.giwaxs.review import validate_annotation
    path, packet = call_workbench(_packet, store, principal, digest)
    if request.snapshot != digest:
        raise HTTPException(400, 'Packet and review differ')
    _timed(store, principal, digest, request.timing)
    body = request.model_dump(mode='json')
    history = call_workbench(_history, store, digest, principal)
    for record in history:
        if record['submission_id'] == request.submission_id:
            if any(record[k] != v for k, v in body.items()):
                raise HTTPException(409, 'Submission already identifies different content')
            return record
    if request.supersedes != (history[-1]['submission_id'] if history else None):
        raise HTTPException(409, 'Review changed; reload before saving a correction')

    def event_id(ref, observation=False):
        if ref is None:
            return None
        if ref.call_index is None:
            found = [key for key, index in packet.message_events.items() if 2*index == ref.turn_index]
        else:
            if ref.turn_index % 2 != int(observation):
                raise ValueError('Evidence must cite an observation; errors and repairs must cite an action')
            found = [e.event_id for e in packet.events if 2*e.turn_index + int(observation) == ref.turn_index and e.call_index == ref.call_index]
        if len(found) != 1:
            raise ValueError('Reference names no unique recorded event')
        return found[0]

    def validate():
        return validate_annotation(path, {'packet_sha256': digest, 'reviewer_source': 'human_unqualified',
            'reviewer_identity': principal.principal_id, 'verdict': request.verdict, 'note': request.note,
            'evidence': [event_id(ref, True) for ref in request.evidence],
            'earliest_error': event_id(request.earliest_error), 'observed_repair': event_id(request.observed_repair),
            'repair_status': request.repair_status, 'proposed_repair': request.proposed_repair})
    annotation = call_workbench(validate)
    record = body | {'created_at_utc': datetime.now(UTC).isoformat(), 'annotation': annotation.model_dump()}
    directory = store.root / 'giwaxs-method-reviews' / digest / principal.principal_id
    name = 'after-' + request.supersedes + '.json' if request.supersedes else 'first.json'
    if not _publish_once(directory / name, json.dumps(record, allow_nan=False).encode()):
        return save(digest, request, store, principal)  # Existing immutable successor decides retry/conflict.
    return record


@router.post('/{digest:hex64}/review-session')
def checkpoint_session(digest: str, timing: ReviewTiming, store: Store, principal: Authenticated):
    """The owner's review timing checkpoint for this packet, separate from every judgment."""
    call_workbench(_packet, store, principal, digest, False)
    return _timed(store, principal, digest, timing).model_dump(mode='json')


@router.get('/{digest:hex64}/review-session')
def own_sessions(digest: str, store: Store, principal: Authenticated):
    call_workbench(_packet, store, principal, digest, False)
    return _sessions(store, digest, principal)


def _image(value, usable, flip=False, clip=True):
    """Bounded display only. Full numeric evidence remains in the checked source artifact."""
    stride = max(1, int(np.ceil(max(value.shape) / 768)))
    scaled = np.arcsinh(value[::stride, ::stride])
    support = usable[::stride, ::stride]
    measured = value[usable]
    bounds = np.percentile(measured, [1, 99.5]) if clip and measured.size else [value.min(), value.max()]
    lo, hi = np.arcsinh(bounds)
    pixels = np.uint8(np.clip((scaled-lo)/(hi-lo or 1), 0, 1)*255)
    rgba = np.stack([pixels, pixels, pixels, np.uint8(support)*255], axis=-1)
    if flip:
        rgba = rgba[::-1]
    h, w = pixels.shape
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind+data))
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w,h,8,6,0,0,0))
    png += chunk(b'IDAT', zlib.compress(b''.join(b'\0'+row.tobytes() for row in rgba))) + chunk(b'IEND', b'')
    return {'image': 'data:image/png;base64,' + base64.b64encode(png).decode(), 'display_stride': stride,
            'scale': 'asinh(intensity) grayscale; ' + ('display clipped to 1st–99.5th percentiles' if clip else 'full intensity range') + '; uncovered cells transparent',
            'display_intensity_bounds': [float(x) for x in bounds],
            'shape': list(value.shape)}


@router.get('/{digest:hex64}/evidence')
def evidence(digest: str, key: str, store: Store, principal: Authenticated, clip: bool = True,
             download: bool = False, correction: Digest | None = None, audit_sha256: Digest | None = None):
    from harness.agent.evidence import checked_bytes
    from harness.giwaxs.environment import arrays, numeric_summary, validate_runtime, WORKER
    _, packet = call_workbench(_packet, store, principal, digest, False)
    if key == 'review:calibration' or key.startswith('review:calibration:source:'):
        audit = call_workbench(_calibration_audit, store, digest, packet)
        if audit is None:
            raise HTTPException(404, 'No calibration audit is attached to this packet')
        if audit_sha256 is not None and audit_sha256 != audit['sha256']:
            raise HTTPException(409, 'Calibration evidence changed. Reload the report.')
        ref = audit
        if key.startswith('review:calibration:source:'):
            ref = audit['report']['sources'].get(key.removeprefix('review:calibration:source:'))
            if ref is None:
                raise HTTPException(404, 'No source with this name belongs to the calibration report')
            if not download:
                raise HTTPException(422, 'Download the source in its original format')
        raw = call_workbench(checked_bytes, store.root, ref['file'], ref['sha256'])
        if download:
            return Response(raw, media_type='application/octet-stream', headers={
                'Content-Disposition': 'attachment', 'X-Evidence-SHA256': ref['sha256']})
        return {'key': key, 'file': audit['file'], 'sha256': audit['sha256'],
                'calibration_audit': audit, 'text': raw.decode('utf8')}
    branch = call_workbench(corrections.load, store, digest, principal, correction) if correction else None
    refs = {'evidence:' + k:v for k,v in branch.evidence.files.items()} if branch and branch.evidence else {}
    ref = refs.get(key, packet.bound_files.get(key))
    if ref is None:
        raise HTTPException(404, 'No bound evidence with this key')
    raw = call_workbench(checked_bytes, Path(ref.root), ref.file, ref.sha256)
    if download:
        return Response(raw, media_type='application/octet-stream', headers={'Content-Disposition': 'attachment', 'X-Evidence-SHA256': ref.sha256})
    result = {'key': key, 'sha256': ref.sha256, 'file': str(Path(ref.root)/ref.file)}
    artifacts = branch.evidence.artifacts if branch and branch.evidence else packet.artifacts
    artifact = artifacts.get(key.removeprefix('evidence:'))
    kind = 'detector' if packet.case and ref.sha256 in (packet.case.raw.sha256, packet.case.mask.sha256) else ref.kind
    if kind == 'text':
        if artifact and artifact.kind == 'comparison':
            profiles = []
            for handle, sha in artifact.parents.items():
                source = refs.get('evidence:' + handle, packet.bound_files.get('evidence:' + handle))
                data = call_workbench(checked_bytes, Path(source.root), source.file, sha)
                profiles.append({'handle': handle, 'sha256': sha,
                    'profile': {k:v.tolist() for k,v in arrays(data).items()}})
            return result | {'comparison': json.loads(raw), 'profiles': profiles,
                             'coordinate': artifact.coordinate.model_dump()}
        return result | {'text': raw.decode('utf8')}
    if kind == 'detector' and ref.file.endswith('.npz'):
        value = arrays(raw)
    elif kind == 'detector':
        python = os.environ.get('AXA_GIWAXS_PYTHON')
        if not python:
            raise HTTPException(503, 'Pinned GIWAXS decoder is not configured')
        with tempfile.TemporaryDirectory(prefix='phaseeval-view-') as directory:
            output = Path(directory)/'data.npz'
            request = Path(directory)/'request.json'
            request.write_text(json.dumps({'operation':'decode', 'uncompressed_view':True, 'inputs':ref.root, 'output':str(output),
                                           'file':{'file':ref.file,'sha256':ref.sha256}}))
            try:
                process = subprocess.run([python,str(WORKER),str(request)], capture_output=True, text=True, timeout=30, check=True)
            except (OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(503, 'Native detector decode failed') from exc
            receipt = json.loads(process.stdout)
            validate_runtime(receipt['runtime'])
            value = arrays(checked_bytes(output.parent, output.name, receipt['sha256']))
            result['decoder'] = receipt
    else:
        value = arrays(raw)
    coordinate = artifacts[key.removeprefix('evidence:')].coordinate.model_dump() if key.removeprefix('evidence:') in artifacts else None
    result['summary'] = numeric_summary(value, kind, coordinate, mask=key.startswith('evidence:mask:') or packet.case and ref.sha256==packet.case.mask.sha256)
    if kind == 'profile':
        return result | {'profile': {k:v.tolist() for k,v in value.items()}}
    usable = value['count'] > 0 if kind == 'map' else np.ones_like(value['intensity'],dtype=bool)
    return result | _image(value['intensity'], usable, flip=kind=='map', clip=clip)
