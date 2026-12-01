"""Opt-in GSAS-II checkpoints, reusing AgentXRD's ovn/trace-capture journal.

Operator CLI only. GPX extraction runs with the existing Linux sandbox; the Mac imports
hash-bound JSON and opaque native bytes. Captures preserve saved states, not every GUI click.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from phaseeval.expert_trace import record
from phaseeval.expert_trace.lab import gsasii as recorder, journal
from . import cli
from .importers import external, gsasii
from .model import BlobDigest, Digest, Record, RecordedToolCall, SafeID, Incomplete, canonical_bytes
from .store import MAX_BLOB_BYTES, CustodyError, _publish_once, _read_bytes


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class NativeSession(Record):
    schema_version: Literal['native-review-session.v1'] = 'native-review-session.v1'
    packet: Digest
    root: Digest
    baseline_attempt: Digest
    baseline_project_sha256: Digest
    trace_id: SafeID
    reviewer: SafeID
    purpose: Literal['developer_demonstration', 'expert_review']
    identity_basis: Literal['operator_declared'] = 'operator_declared'
    started_at_utc: AwareDatetime
    ended_at_utc: AwareDatetime | None = None
    time_basis: Literal['explicit-native-session-wall-v1'] = 'explicit-native-session-wall-v1'
    active_seconds: None = None
    aggregation: Literal['separate_from_browser_not_additive'] = 'separate_from_browser_not_additive'

    @model_validator(mode='after')
    def ordered(self):
        if self.ended_at_utc is not None and self.ended_at_utc < self.started_at_utc:
            raise ValueError('native session ends before it starts')
        return self


class NativeCheckpoint(Record):
    seq: int = Field(ge=0)
    attempt: Digest
    parent_attempt: Digest
    step_sha256: Digest
    project_sha256: Digest
    analysis_sha256: Digest
    captured_at_utc: AwareDatetime
    comment: str | None
    outcome: str


class NativeImport(Record):
    schema_version: Literal['native-review-import.v1'] = 'native-review-import.v1'
    session: NativeSession
    trace_sha256: Digest
    checkpoints: tuple[NativeCheckpoint, ...] = Field(min_length=1)
    files: tuple[dict, ...]
    replay_basis: Literal['saved_native_state_not_action_reexecution'] = 'saved_native_state_not_action_reexecution'
    training_authorized: Literal[False] = False
    execution_authorized: Literal[False] = False


def _put(path: Path, raw: bytes):
    if not _publish_once(path, raw) and _read_bytes(path) != raw:
        raise CustodyError(f'{path.name} already contains different data')


def prepare(store, packet_digest: str, destination: Path, reviewer: str, purpose: str) -> Path:
    from . import case_review
    packet = case_review._packet(store, cli.OWNER, packet_digest)
    baseline = next((f for f in packet.fits if f.label == 'GSAS-II'), None)
    if baseline is None:
        raise ValueError('this packet has no GSAS-II baseline')
    native = next((f for f in packet.files if f.name.endswith('.gpx')), None)
    if native is None:
        raise ValueError('this packet has no native project')
    source = store.lineage(cli.OWNER, baseline.attempt)[-1][1].action
    if source.external_source != 'gsasii_project' or source.harbor.task_sha256 != native.sha256:
        raise ValueError('the native file is not the registered GSAS-II fit')
    case = store.lineage(cli.OWNER, packet.root)[0][1].case
    destination.mkdir(parents=True, exist_ok=False)
    project = destination / 'review.gpx'
    project.write_bytes(store.read_blob(BlobDigest(native.sha256)))
    # Keep the original scan name too: the recorder binds the native histogram's data file.
    for f in packet.files:
        if f.name.endswith('.xy'):
            (destination / f.name).write_bytes(store.read_blob(BlobDigest(f.sha256)))
    (destination / 'pattern.xy').write_bytes(store.read_blob(case.pattern.sha256))
    started = datetime.now(UTC)
    trace = journal.start_trace(destination, destination / 'traces', root=packet.root,
                                expert=reviewer, tool='gsasii', now=lambda: started.isoformat())
    session = NativeSession(packet=packet_digest, root=packet.root, baseline_attempt=baseline.attempt,
                            baseline_project_sha256=native.sha256, trace_id=trace.trace_id,
                            reviewer=reviewer, purpose=purpose, started_at_utc=started)
    _put(trace.trace_dir / 'session-start.json', canonical_bytes(session))
    return trace.trace_dir


def finish(trace_dir: Path) -> NativeSession:
    path = trace_dir / 'session.json'
    if path.exists():
        return NativeSession.model_validate_json(journal.read_file(path))
    start = NativeSession.model_validate_json(journal.read_file(trace_dir / 'session-start.json'))
    session = start.model_copy(update={'ended_at_utc': datetime.now(UTC)})
    _put(path, canonical_bytes(session))
    return session


def _closed_trace(trace_dir: Path):
    session = NativeSession.model_validate_json(journal.read_file(trace_dir / 'session.json'))
    trace = record.read_trace(trace_dir)
    h = trace.header
    if session.ended_at_utc is None or h.created_at_utc != session.started_at_utc or \
            (h.trace_id, h.root, h.expert) != (session.trace_id, session.root, session.reviewer):
        raise ValueError('session is not closed or trace identity differs')
    if not trace.steps:
        raise ValueError('capture a native checkpoint before finishing')
    for step in trace.steps:
        if not session.started_at_utc <= step.record.captured_at_utc <= session.ended_at_utc:
            raise ValueError('checkpoint lies outside the native session')
    return session, trace


def inspect(trace_dir: Path) -> None:
    """Run on Linux. No network, model, refinement or in-process pickle fallback."""
    _, trace = _closed_trace(trace_dir)
    for step in trace.steps:
        projects = [f for f in step.record.files if f.kind == 'project_snapshot']
        if len(projects) != 1:
            raise ValueError('each checkpoint must preserve exactly one native project')
        project = projects[0]
        analysis = gsasii.read_gpx(trace_dir / 'blobs' / project.sha256)
        if analysis.source_sha256 != project.sha256:
            raise ValueError('sandbox read different project bytes')
        _put(trace_dir / 'analysis' / f'{project.sha256}.json', canonical_bytes(analysis))


def _phase_map(store, case, names):
    """Reuse the producer importer's frozen CIF catalog, matching by bytes, not list order."""
    source = next((s for s in case.ingest.sources if s.original_name == 'source-cifs.json'), None)
    if source is None:
        return {}
    mapping = {}
    for row in json.loads(store.read_blob(source.blob.sha256)):
        if row['label'] not in names:
            continue
        matches = [c.candidate_id for c in case.candidates if c.cif.sha256 == row['sha256']
                   and c.source_library_id == row['source_library_id']]
        if len(matches) != 1 or row['label'] in mapping:
            raise ValueError('the frozen source-CIF catalog has an ambiguous phase binding')
        mapping[row['label']] = matches[0]
    return mapping


def import_trace(store, trace_dir: Path) -> NativeImport:
    from . import case_review
    session, trace = _closed_trace(trace_dir)
    packet = case_review._packet(store, cli.OWNER, session.packet)
    baseline = next((f for f in packet.fits if f.attempt == session.baseline_attempt and f.label == 'GSAS-II'), None)
    baseline_node = store.lineage(cli.OWNER, session.baseline_attempt)[-1][1]
    if packet.root != session.root or baseline is None or baseline_node.action.harbor.task_sha256 != session.baseline_project_sha256:
        raise ValueError('trace baseline differs from this packet')
    case = store.lineage(cli.OWNER, packet.root)[0][1].case
    pattern = store.read_blob(case.pattern.sha256)
    artifacts = {}
    files = []
    def keep(name, data, media='application/json'):
        if len(data) > MAX_BLOB_BYTES:
            raise ValueError(f'{name} exceeds the 64 MiB stored-artifact limit; use a shorter session')
        digest = sha(data)
        artifacts[BlobDigest(digest)] = data
        if not any(f['sha256'] == digest for f in files):
            files.append({'name': re.sub(r'[^A-Za-z0-9_.-]', '_', name)[:128], 'sha256': digest, 'size_bytes': len(data), 'media_type': media})
        return digest
    keep('native-session.json', canonical_bytes(session))
    header_sha = keep('trace.json', journal.read_file(trace_dir / 'trace.json'))
    checkpoints, calls, pending = [], [], []
    parent = session.baseline_attempt
    # Validate every input before writing any attempt. Analysis is operator-produced via inspect,
    # not accepted by an HTTP upload route. Source hash and exact scan/candidate binding still apply.
    for step in trace.steps:
        projects = [f for f in step.record.files if f.kind == 'project_snapshot']
        if len(projects) != 1:
            raise ValueError('each checkpoint must preserve exactly one native project')
        project = projects[0]
        project_bytes = step.blobs[BlobDigest(project.sha256)]
        analysis_bytes = journal.read_file(trace_dir / 'analysis' / f'{project.sha256}.json')
        analysis = gsasii.GpxAnalysis.model_validate_json(analysis_bytes)
        if analysis.source_sha256 != project.sha256:
            raise ValueError('analysis does not name this saved project')
        histogram = external._histogram(analysis, case, pattern)
        mapping = _phase_map(store, case, {p.name for p in analysis.phases if p.name in histogram.mass_fractions})
        action, result, blobs = external.from_gpx(analysis, project_bytes, case, pattern, mapping)
        keep(f'step-{step.record.seq:03d}.json', step.step_bytes)
        analysis_sha = keep(f'analysis-{step.record.seq:03d}.json', analysis_bytes)
        for f in step.record.files:
            keep(f'step-{step.record.seq:03d}-{f.name}', step.blobs[BlobDigest(f.sha256)], 'application/octet-stream')
        calls.append(RecordedToolCall(index=step.record.seq, tool='GSAS-II saved checkpoint',
                     arguments_sha256=step.step_sha256,
                     summary=f'{step.record.trigger}: {step.record.outcome}. {step.record.comment or "No Notebook comment recorded."}'[:500],
                     files=tuple(f.sha256 for f in step.record.files)))
        result = result.model_copy(update={'trajectory': tuple(calls)})
        if step.record.outcome != 'refined':
            # A saved parameter edit can retain the previous covariance/curve. Preserve
            # that native evidence without attaching stale fit statistics to the new state.
            answer = result.end.answer.model_copy(update={'reported_weight_percent': {}, 'reported_weight_unit': None})
            result = result.model_copy(update={'basis_fit': None,
                'end': result.end.model_copy(update={'answer': answer}),
                'completeness': Incomplete(missing=('No new refinement at this checkpoint; the native file may contain an earlier fit.',))})
        harbor = action.harbor.model_copy(update={'trial_id': f'native-{session.trace_id}-{step.record.seq:06d}'})
        action = action.model_copy(update={'harbor': harbor})
        pending.append((step, project, analysis_sha, action, result, blobs))
    # A portable copy of the same verified inputs. It restores saved native states and can
    # be inspected/imported again without inventing a script for GUI actions we did not observe.
    archive = io.BytesIO()
    def packed(name):
        info = zipfile.ZipInfo(name)  # fixed timestamp makes repeat imports byte-identical
        info.compress_type = zipfile.ZIP_DEFLATED
        return info
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(packed('trace.json'), journal.read_file(trace_dir / 'trace.json'))
        z.writestr(packed('session.json'), canonical_bytes(session))
        for step, project, _, _, _, _ in pending:
            z.writestr(packed(f'steps/{step.record.seq:06d}.json'), step.step_bytes)
        for digest, data in artifacts.items():
            z.writestr(packed(f'blobs/{digest}'), data)
        for project_sha in sorted({p.sha256 for _, p, _, _, _, _ in pending}):
            z.writestr(packed(f'analysis/{project_sha}.json'), journal.read_file(trace_dir / 'analysis' / f'{project_sha}.json'))
    keep(f'{session.trace_id}.zip', archive.getvalue(), 'application/octet-stream')
    for step, project, analysis_sha, action, result, blobs in pending:
        attempt = store.import_run(cli.IMPORTER, packet.root, action, result, dict(blobs) | artifacts)
        checkpoints.append(NativeCheckpoint(seq=step.record.seq, attempt=attempt, parent_attempt=parent,
                step_sha256=step.step_sha256, project_sha256=project.sha256, analysis_sha256=analysis_sha,
                captured_at_utc=step.record.captured_at_utc, comment=step.record.comment, outcome=step.record.outcome))
        parent = attempt
    imported = NativeImport(session=session, trace_sha256=header_sha, checkpoints=tuple(checkpoints), files=tuple(files))
    raw = canonical_bytes(imported)
    store._put_blobs(artifacts | {BlobDigest(sha(raw)): raw})
    _put(store.root / 'case-review' / 'native' / session.packet / f'{session.trace_id}.json', raw)
    return imported


def sessions(store, packet: str) -> list[dict]:
    rows = []
    for path in sorted((store.root / 'case-review' / 'native' / packet).glob('*.json')):
        raw = _read_bytes(path)
        row = NativeImport.model_validate_json(raw)
        if row.session.packet != packet or row.session.trace_id != path.stem:
            raise CustodyError('native receipt binding differs')
        from . import case_review
        frozen = case_review._packet_bytes(store, packet)
        if row.session.root != frozen.root or row.session.baseline_attempt not in {f.attempt for f in frozen.fits}:
            raise CustodyError('native session names a foreign packet or baseline')
        if store.read_blob(BlobDigest(sha(raw))) != raw:
            raise CustodyError('native receipt differs from its stored bytes')
        parent = row.session.baseline_attempt
        for point in row.checkpoints:
            path_to_fit = store.lineage(cli.OWNER, point.attempt)
            node = path_to_fit[-1][1]
            if point.parent_attempt != parent or path_to_fit[0][0] != frozen.root or \
                    getattr(node.action, 'external_source', None) != 'gsasii_project' or \
                    getattr(node.outcome, 'status', None) != 'completed' or getattr(node.outcome, 'contamination', None) or \
                    node.action.harbor.task_sha256 != point.project_sha256:
                raise CustodyError('native checkpoint lineage differs')
            parent = point.attempt
        for item in row.files:
            case_review.PacketFile.model_validate(item)
        rows.append(row.model_dump(mode='json') | {'sha256': sha(raw)})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', type=Path)
    sub = parser.add_subparsers(dest='command', required=True)
    install = sub.add_parser('install-recorder'); install.add_argument('--home', type=Path, default=Path.home())
    start = sub.add_parser('prepare'); start.add_argument('--packet', required=True); start.add_argument('--out', required=True, type=Path)
    start.add_argument('--reviewer', required=True); start.add_argument('--purpose', choices=('developer_demonstration', 'expert_review'), default='developer_demonstration')
    for command in ('finish', 'inspect', 'import'):
        sub.add_parser(command).add_argument('trace', type=Path)
    args = parser.parse_args()
    if args.command == 'install-recorder': print(recorder.install(args.home)); return
    if args.command == 'finish': print(finish(args.trace).model_dump_json()); return
    if args.command == 'inspect': inspect(args.trace); print('Saved sandbox analyses.'); return
    store = cli.open_store(args.store or cli.launcher_store(), Path.cwd())
    if args.command == 'prepare': print(prepare(store, args.packet, args.out, args.reviewer, args.purpose))
    if args.command == 'import': print(import_trace(store, args.trace).model_dump_json())


if __name__ == '__main__':
    main()
