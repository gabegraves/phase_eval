"""Owner correction branches run the agent's GIWAXS tools against hash-bound evidence.

Records are review material only. Neither a successful calculation nor a judgment admits data
to training. The original packet and all branch artifacts remain immutable.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from phaseeval.giwaxs import ACTION_TYPES, EvidenceRegistry
from .model import Digest, OptionalTiming, Record, SafeID, canonical_bytes
from .store import _publish_once

_SLOT = threading.Lock()
REPO = Path(__file__).resolve().parents[3]


class CorrectionRequest(Record):
    idempotency_key: SafeID
    parent: Digest | None = None
    source_event_id: str | None = Field(default=None, max_length=300)
    tool: Literal['transform', 'extract', 'compare']
    arguments: dict
    rationale: str = Field(min_length=1, max_length=4000)
    replay_of: Digest | None = None
    timing: OptionalTiming  # part of the key's request bytes: a retry repeats it

    @model_validator(mode='after')
    def valid_action(self):
        ACTION_TYPES[self.tool].model_validate(self.arguments)
        if not self.rationale.strip():
            raise ValueError('a correction needs its scientific rationale')
        return self


class CorrectionRecord(Record):
    schema_version: Literal['giwaxs-correction.v1'] = 'giwaxs-correction.v1'
    packet_sha256: Digest
    principal_id: SafeID
    reviewer_source: Literal['owner_unqualified'] = 'owner_unqualified'
    context_scope: Literal['retrospective_packet_and_correction_ancestors'] = 'retrospective_packet_and_correction_ancestors'
    request: CorrectionRequest
    created_at_utc: str
    status: Literal['completed', 'failed']
    result: dict | None
    error: str | None
    evidence: EvidenceRegistry | None
    sources: dict[str, Digest]
    replay: dict | None = None
    scientific_qualified: Literal[False] = False
    scientific_reward: None = None
    training_approved: Literal[False] = False


class CorrectionJudgmentRequest(Record):
    submission_id: SafeID
    supersedes: SafeID | None = None
    verdict: Literal['pass', 'fail', 'defer']
    preference: Literal['correction', 'parent', 'unresolved'] = 'unresolved'
    note: str = Field(min_length=1, max_length=4000)
    timing: OptionalTiming


def directory(store, packet_digest, principal):
    return store.root / 'giwaxs-corrections' / packet_digest / principal.principal_id


def load(store, packet_digest, principal, correction):
    from harness.agent.evidence import checked_bytes
    path = directory(store, packet_digest, principal) / 'records'
    record = CorrectionRecord.model_validate_json(checked_bytes(path, correction + '.json', correction))
    if record.packet_sha256 != packet_digest or record.principal_id != principal.principal_id:
        raise ValueError('correction identity differs')
    return record


def history(store, packet_digest, principal, correction):
    from harness.agent.evidence import checked_bytes
    load(store, packet_digest, principal, correction)
    root = directory(store, packet_digest, principal) / 'judgments' / correction
    records, seen, name = [], set(), 'first.json'
    while (root / name).exists():
        row = json.loads(checked_bytes(root, name))
        if row['submission_id'] in seen:
            raise ValueError('judgment revision cycle')
        seen.add(row['submission_id'])
        records.append(row)
        name = 'after-' + row['submission_id'] + '.json'
    return records


def judge(store, packet_digest, principal, correction, request):
    rows = history(store, packet_digest, principal, correction)
    body = request.model_dump(mode='json')
    for row in rows:
        if row['submission_id'] == request.submission_id:
            if any(row[k] != v for k, v in body.items()):
                raise HTTPException(409, 'Judgment key already identifies different content')
            return row
    if request.supersedes != (rows[-1]['submission_id'] if rows else None):
        raise HTTPException(409, 'Judgment changed; reload before saving')
    record = load(store, packet_digest, principal, correction)
    if record.status != 'completed' and request.preference == 'correction':
        raise ValueError('a failed calculation cannot be the preferred scientific result')
    row = body | {'correction_sha256': correction, 'packet_sha256': packet_digest,
        'parent': record.request.parent, 'principal_id': principal.principal_id,
        'created_at_utc': datetime.now(UTC).isoformat(), 'reviewer_source': 'owner_unqualified',
        'scientific_qualified': False, 'scientific_reward': None, 'training_approved': False}
    name = 'after-' + request.supersedes + '.json' if request.supersedes else 'first.json'
    if not _publish_once(directory(store, packet_digest, principal) / 'judgments' / correction / name,
                         json.dumps(row, sort_keys=True, allow_nan=False).encode()):
        return judge(store, packet_digest, principal, correction, request)
    return row


def execute_worker(command):
    result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=240)
    return result.stdout


def state(packet, parent, work, python, execute):
    from harness.agent.evidence import checked_bytes
    from harness.giwaxs.environment import GiwaxsEvidence, probe_runtime
    ref = packet.bound_files.get('input:manifest.json')
    if ref is None or packet.case is None:
        raise ValueError('this packet has no valid native inputs')
    checked_bytes(Path(ref.root), ref.file, ref.sha256)
    engine = GiwaxsEvidence(Path(ref.root), packet.case_id, work / 'output', work,
        python=python, execute=execute, runtime=probe_runtime(python, execute))
    files = parent.evidence.files if parent else {k.removeprefix('evidence:'): v for k,v in packet.bound_files.items() if k.startswith('evidence:')}
    artifacts = parent.evidence.artifacts if parent else packet.artifacts
    if parent and (parent.evidence.inputs != engine.bound_inputs or parent.evidence.case_id != packet.case_id):
        raise ValueError('parent correction belongs to different inputs')
    engine.files.update({k: (Path(v.root), v.file, v.kind, v.sha256) for k,v in files.items()})
    engine.artifacts = {k:v.model_dump() for k,v in artifacts.items()}
    engine.labels = {h.split(':', 1)[1] for h in artifacts}
    # Validate the complete branch, including artifact receipts, before it can be continued.
    for handle in engine.files:
        engine._bytes(handle)
    engine._save_registry()
    return engine


def run(store, packet_digest, principal, packet, request):
    """One durable attempt per key, with no overwrite or automatic replay after interruption."""
    from harness.agent.evidence import checked_bytes
    from harness.giwaxs.environment import SOURCE_FILES, arrays
    parent = load(store, packet_digest, principal, request.parent) if request.parent else None
    if parent and parent.status != 'completed':
        raise ValueError('continue from a completed correction or the original packet')
    if request.source_event_id is not None and request.source_event_id not in {e.event_id for e in packet.events} | set(packet.message_events):
        raise ValueError('source event must exist in the original packet')
    arguments = ACTION_TYPES[request.tool].model_validate(request.arguments).model_dump()
    original = load(store, packet_digest, principal, request.replay_of) if request.replay_of else None
    if original and (original.status != 'completed' or original.request.parent != request.parent
        or original.request.tool != request.tool or ACTION_TYPES[request.tool].model_validate(original.request.arguments).model_dump() != arguments):
        raise ValueError('replay must repeat a completed action from exactly the same parent')
    root = directory(store, packet_digest, principal)
    work = root / 'operations' / request.idempotency_key
    body = canonical_bytes(request)
    if (work / 'request.json').exists():
        if checked_bytes(work, 'request.json') != body:
            raise HTTPException(409, 'Action key already identifies different content')
        if (work / 'result.json').exists():
            key = json.loads(checked_bytes(work, 'result.json'))['digest']
            return {'digest': key, **load(store, packet_digest, principal, key).model_dump(mode='json')}
        raise HTTPException(409, 'Action is running or was interrupted; its original evidence has been retained')
    python = os.environ.get('AXA_GIWAXS_PYTHON')
    if not python:
        raise HTTPException(503, 'Pinned GIWAXS engine is not configured')
    if not _SLOT.acquire(blocking=False):
        raise HTTPException(409, 'Another GIWAXS calculation is running; retry after it finishes')
    try:
        if not _publish_once(work / 'request.json', body):
            raise HTTPException(409, 'Action key was claimed concurrently; reload before retrying')
        sources = {}
        for name in (*SOURCE_FILES, 'src/phaseeval/workbench/giwaxs_corrections.py'):
            raw = (REPO / name).read_bytes()
            sources[name] = hashlib.sha256(raw).hexdigest()
            _publish_once(work / 'sources' / name, raw)
        error, result, replay = None, None, None
        try:
            if original and original.sources != sources:
                raise ValueError('engine source changed; run a new branch instead of claiming an exact replay')
            engine = state(packet, parent, work, python, execute_worker)
            result = engine.call(request.tool, arguments)
            if any(hashlib.sha256((REPO / name).read_bytes()).hexdigest() != sha for name,sha in sources.items()):
                raise RuntimeError('engine source changed during the calculation')
            if original:
                before = original.evidence.files[original.result['handle']]
                after = engine.files[result['handle']]
                a, b = checked_bytes(Path(before.root), before.file, before.sha256), checked_bytes(after[0], after[1], after[3])
                same = a == b
                if before.kind != 'text':
                    av, bv = arrays(a), arrays(b)
                    import numpy as np
                    same = av.keys() == bv.keys() and all(np.array_equal(av[k], bv[k]) for k in av)
                replay = {'of': request.replay_of, 'native_values_equal': same,
                          'artifact_bytes_equal': a == b, 'scientific_validation': False}
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            error = f'{type(exc).__name__}: {exc}'
        registry = EvidenceRegistry.model_validate_json(checked_bytes(work, 'giwaxs-evidence.json')) if (work / 'giwaxs-evidence.json').exists() else None
        record = CorrectionRecord(packet_sha256=packet_digest, principal_id=principal.principal_id,
            request=request, created_at_utc=datetime.now(UTC).isoformat(), status='failed' if error else 'completed',
            result=result, error=error, evidence=registry, sources=sources, replay=replay)
        raw = canonical_bytes(record)
        key = hashlib.sha256(raw).hexdigest()
        _publish_once(root / 'records' / (key + '.json'), raw)
        _publish_once(work / 'result.json', json.dumps({'digest': key}).encode())
        return {'digest': key, **record.model_dump(mode='json')}
    finally:
        _SLOT.release()


def list_records(store, packet_digest, principal):
    root = directory(store, packet_digest, principal) / 'records'
    rows = [{'digest': p.stem, **load(store, packet_digest, principal, p.stem).model_dump(mode='json'),
             'judgments': history(store, packet_digest, principal, p.stem)} for p in root.glob('*.json')]
    return sorted(rows, key=lambda r: r['created_at_utc'])


def export_records(store, packet_digest, principal):
    from harness.agent.evidence import checked_bytes
    rows = list_records(store, packet_digest, principal)
    checked = set()
    for row in rows:
        evidence = row['evidence']
        for ref in (evidence['files'].values() if evidence else ()):
            key = (ref['root'], ref['file'], ref['sha256'])
            if key not in checked:
                checked_bytes(Path(key[0]), key[1], key[2])
                checked.add(key)
        source_root = directory(store, packet_digest, principal) / 'operations' / row['request']['idempotency_key'] / 'sources'
        for name, sha in row['sources'].items():
            checked_bytes(source_root, name, sha)
    return rows
