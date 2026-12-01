"""Owner sign-off of a case manifest (plan decision D3): which rows may serve the holdout evaluation,
development work and training-task building. A data decision never starts a run.

The operator installs a manifest file with its open questions (`install` below). The page
/data-review/case-manifest shows the counts and rule checks recounted from the stored manifest bytes,
the holdout rows by sample name (never their reference phases) and the open questions. The owner
approves or rejects each use, with one note for each. The decision binds the manifest sha256 and the
packet sha256. A decision for one manifest never counts for another.

Layout under the store root:
  blobs/<manifest sha256>                         the manifest bytes
  case-manifest-packets/<manifest sha256>.json    case-manifest-packet.v1
  case-manifest-decisions/<manifest sha256>/first.json, after-<decision sha256>.json   case-manifest-decision.v2

Integrity. The decisions of one manifest form a hash chain: each record names the digest of the one it
supersedes and its place (`sequence`). The signer is the authenticated session principal at signing time,
bound into the record and so into its digest. A decision is committed when the server writes the chain head
(manifest sha256, sequence, digest of the last record) with an HMAC-SHA256 seal to the seal directory, which
is outside the store (PHASEEVAL_DECISION_SEAL_DIR; the launcher sets <state_dir>/decision-seal):
  case-manifest-seal.key                          the server's random seal key (0600)
  case-manifest-heads/<manifest sha256>.json      the sealed head of the committed chain
One seal directory serves one store.
Each read walks the chain from first.json to the sealed head. A removed, changed or replaced record, a
changed head, a missing key, or a record after the head fails closed: no approval, never an older one.
Limit: a user who can read the key (the seal directory or the server process) and write the store can still
make a record. To stop that, the owner must sign each decision with a key that this computer does not hold.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import Field, model_validator

from phaseeval.api.routes.attempts import Authenticated, Store
from .data_review import owner
from .model import BlobDigest, Digest, Record, SafeID, canonical_bytes
from .page_routes import ASSETS, call_workbench
from .store import _atomic_write_bytes, _publish_once, _read_bytes

router = APIRouter(tags=['owner case-manifest sign-off'])

MANIFEST_SCHEMA = 'detrix.u1_manifest/v2'
SEAL_ENVIRONMENT = 'PHASEEVAL_DECISION_SEAL_DIR'
SEAL_KEY = 'case-manifest-seal.key'
HEADS = 'case-manifest-heads'
PARTS = ('holdout', 'development', 'training')
# Each use, the manifest part it covers and what an approval permits. No use authorizes a launch.
USES = {
    'holdout_evaluation': ('holdout', 'Reported evaluation on the holdout rows. The rows are never screened '
                           'and never used for training. No launch authorization.'),
    'development': ('development', 'Development and validation work on the development rows. '
                    'No launch authorization.'),
    'training': ('training', 'Building training tasks from the training rows. No training run and no '
                 'launch authorization.'),
}


class OpenQuestion(Record):
    question_id: SafeID
    text: str = Field(min_length=1, max_length=4000)


class CaseManifestPacket(Record):
    schema_version: Literal['case-manifest-packet.v1'] = 'case-manifest-packet.v1'
    manifest_sha256: Digest
    manifest_name: str = Field(min_length=1, max_length=200)
    manifest_schema: Literal['detrix.u1_manifest/v2'] = MANIFEST_SCHEMA
    title: str = Field(min_length=1, max_length=200)
    questions: tuple[OpenQuestion, ...] = ()
    questions_source: str = Field(default='', max_length=500)
    questions_sha256: Digest | None = None
    execution_authorized: Literal[False] = False


class UseDecision(Record):
    decision: Literal['approve', 'reject']
    note: str = Field(default='', max_length=4000)


class CaseManifestDecisionRequest(Record):
    submission_id: SafeID
    supersedes: Digest | None = None
    reviewed_manifest: bool = Field(default=False, strict=True)
    holdout_evaluation: UseDecision
    development: UseDecision
    training: UseDecision

    @model_validator(mode='after')
    def reviewed_and_explained(self):
        for use in USES:
            chosen = getattr(self, use)
            if chosen.decision == 'approve' and not self.reviewed_manifest:
                raise ValueError('Confirm that you reviewed this exact manifest before you approve a use.')
            if chosen.decision == 'reject' and not chosen.note.strip():
                raise ValueError(f'Give the reason to reject the {use.replace("_", " ")} use.')
        return self


class CaseManifestDecision(CaseManifestDecisionRequest):
    schema_version: Literal['case-manifest-decision.v2'] = 'case-manifest-decision.v2'
    manifest_sha256: Digest
    packet_sha256: Digest
    sequence: int = Field(ge=0)
    scopes: dict[str, str]
    # The authenticated session principal at signing time. The request body cannot set these fields.
    decided_by: SafeID
    principal_type: str
    roles: tuple[str, ...]
    created_at_utc: datetime
    execution_authorized: Literal[False] = False


class DecisionHead(Record):
    """The committed end of one manifest's decision chain, sealed with the server key."""
    schema_version: Literal['case-manifest-decision-head.v1'] = 'case-manifest-decision-head.v1'
    manifest_sha256: Digest
    sequence: int = Field(ge=0)
    digest: Digest
    seal: Digest


# --- the manifest: read and recount ---------------------------------------------------------------


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _text(value) -> str:
    return '' if value is None else str(value)


def _rows(raw: bytes) -> tuple[dict, list[dict], dict]:
    try:
        manifest = json.loads(raw)
    except ValueError as exc:
        raise ValueError('The manifest is not JSON') from exc
    if not isinstance(manifest, dict) or manifest.get('schema') != MANIFEST_SCHEMA:
        raise ValueError(f'The manifest schema must be {MANIFEST_SCHEMA}')
    rows, parts = manifest.get('rows'), manifest.get('parts')
    # A row outside the three parts (for example "not used") may have no chemical system.
    if not isinstance(rows, list) or not all(
            isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k] for k in ('case_id', 'split'))
            and isinstance(r.get('chemical_system'), str) and (r['chemical_system'] or r['split'] not in PARTS)
            for r in rows):
        raise ValueError('Each manifest row needs a case_id and a split, and each row in a part a chemical_system')
    if not isinstance(parts, dict) or not all(
            isinstance(parts.get(p), list) and all(isinstance(c, str) for c in parts[p]) for p in PARTS):
        raise ValueError('The manifest needs a list of case IDs for each part')
    ids = [r['case_id'] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError('The manifest repeats a case ID')
    return manifest, rows, parts


def system(row: dict) -> frozenset[str]:
    """The row's chemical system as an element set (the manifest column, which leaves out H, C and N)."""
    return frozenset(e for e in row['chemical_system'].split('-') if e)


def uses_for(raw: bytes) -> dict:
    """Bind the generated training scope to the reviewed manifest bytes."""
    manifest, _, _ = _rows(raw)
    uses = dict(USES)
    if manifest.get('generated_only'):
        scope = manifest.get('training_scope_proposal')
        if manifest.get('approval_scope_version') != 'generated-training-data-use-v2' or not scope:
            raise ValueError('The generated manifest needs its exact training data scope')
        uses['training'] = ('training', scope)
    return uses


def generated_row(row: dict) -> dict:
    """Owner-only review fields. Truth contents stay in custody."""
    return {'case_id': row['case_id'], 'sample': sample_name(row), 'split': row['split'],
            **{k: row.get(k) for k in ('chemical_system', 'parent_chemical_system', 'category', 'seed',
                 'generator_version', 'generator_builder', 'generator_code_sha256', 'clean_builder_sha256',
                 'instrument_effects', 'specimen_effects', 'sample_displacement_um', 'background_coefficients',
                 'scan_sha256', 'source_structures', 'truth', 'key', 'grid_and_calibration_source')}}


def sample_name(row: dict) -> str:
    """'Ag2O + Co3O4, fired at 200 °C', from the synthesis context columns."""
    precursors = row.get('context_precursors') or row.get('precursors') or ''
    names = ' + '.join(p.strip() for p in str(precursors).split('+') if p.strip()) or 'Precursors not recorded'
    temperature = row.get('context_firing_temperature_c')
    if temperature is None:
        temperature = row.get('heating_temperature_c')
    if isinstance(temperature, (int, float)) and not isinstance(temperature, bool):
        return f'{names}, fired at {temperature:g} °C'
    return f'{names}, firing temperature not recorded'


def _check(check_id: str, title: str, found: list[str]) -> dict:
    return {'check_id': check_id, 'title': title, 'status': 'FAIL' if found else 'PASS',
            'count': len(found), 'examples': found[:10]}


def recount(raw: bytes) -> dict:
    """Counts and rule checks from the manifest bytes alone. The stored summary of the producer is not read."""
    manifest, rows, parts = _rows(raw)
    by_part = {p: [r for r in rows if r['split'] == p] for p in PARTS}
    listed = {p: set(parts[p]) for p in PARTS}
    systems = {p: {system(r) for r in by_part[p]} for p in PARTS}
    pairs = [(a, b) for i, a in enumerate(PARTS) for b in PARTS[i + 1:]]
    mismatched = sorted(set().union(*({r['case_id'] for r in by_part[p]} ^ listed[p] for p in PARTS)))
    in_two = sorted(set().union(*(listed[a] & listed[b] for a, b in pairs)))
    shared = sorted(f'{a} and {b}: {"-".join(sorted(s))}' for a, b in pairs for s in systems[a] & systems[b])
    holdout_systems = systems['holdout']
    contains = sorted(r['case_id'] for p in ('development', 'training') for r in by_part[p]
                      if any(h <= system(r) for h in holdout_systems))
    holdout = by_part['holdout']
    weak = sorted(r['case_id'] for r in holdout if not (r.get('human_quality_score') == 1 and r.get('is_accepted') is True))
    checks = [
        _check('split_matches_part_lists', 'The split column of each row agrees with the part lists', mismatched),
        _check('no_case_in_two_parts', 'No case is in two parts', in_two),
        _check('no_chemical_system_in_two_parts', 'No chemical system is in two parts', shared),
        _check('no_row_contains_a_holdout_system',
               'No development or training row contains a holdout chemical system', contains),
        _check('one_holdout_row_per_system', 'Each holdout row has its own chemical system',
               [] if len(holdout_systems) == len(holdout) else [f'{len(holdout)} rows, {len(holdout_systems)} systems']),
        _check('holdout_reference_accepted_score_1', 'Each holdout reference is accepted, with human score 1', weak),
    ]
    if manifest.get('generated_only'):
        reserved = set(manifest.get('panel_exclusion', {}).get('excluded_training_systems', []))
        bad = [r['case_id'] for r in rows if r.get('data_kind') != 'generated'
               or r.get('measured_specimen') is not False or r.get('partner_data') is not False]
        checks.append(_check('generated_rows_only', 'Each row contains generated data only', bad))
        bad = [r['case_id'] for r in by_part['training'] if not r.get('parent_chemical_system')
               or r['parent_chemical_system'] in reserved or r['chemical_system'] != r['parent_chemical_system']]
        checks.append(_check('no_reserved_panel_system', 'No training case uses a reserved panel system', bad))
        if len(reserved) != 10 or by_part['holdout'] or by_part['development']:
            raise ValueError('The generated manifest needs ten reserved systems and training use only')
        uses_for(raw)
    tally = lambda part, key: dict(Counter(_text(r.get(key)) or 'not recorded' for r in by_part[part]).most_common())
    counts = {p: {'rows': len(by_part[p]), 'listed': len(listed[p]), 'chemical_systems': len(systems[p]),
                  **{key: tally(p, key) for key in ('category', 'key_kind', 'license', 'context_only_gives_answer')}}
              for p in PARTS}
    other = dict(Counter(r['split'] for r in rows if r['split'] not in PARTS).most_common())
    return {'schema': manifest['schema'], 'status': _text(manifest.get('status')),
            'created_utc': _text(manifest.get('created_utc')),
            'notes': {k: _text(manifest.get(k)) for k in ('holdout_note', 'development_note') if manifest.get(k)},
            'model_release_days': {_text(k): _text(v) for k, v in (manifest.get('models_release_days') or {}).items()},
            'rows': len(rows), 'counts': counts, 'other_splits': other, 'checks': checks,
            'generated': [generated_row(r) for r in rows if r.get('data_kind') == 'generated'],
            'holdout': [holdout_row(r) for r in sorted(holdout, key=lambda r: r['case_id'])]}


def holdout_row(row: dict) -> dict:
    """The fields the owner reviews, from a fixed list. Reference phases, phase joins and quantities stay out."""
    exposure: dict[str, list[str]] = {}
    for key, value in row.items():
        if key.startswith('vs_'):
            exposure.setdefault(_text(value), []).append(key[3:])
    return {'case_id': row['case_id'], 'sample': sample_name(row), 'chemical_system': row['chemical_system'],
            'category': _text(row.get('category')), 'key_kind': _text(row.get('key_kind')),
            'score': row.get('human_quality_score'), 'license': _text(row.get('license')),
            'source': _text(row.get('source')), 'public_date': _text(row.get('effective_public_date')),
            'early_public_exposure': _text(row.get('early_public_exposure')), 'model_exposure': exposure,
            'prior_uses': ', '.join(x for x in (_text(row.get('uses_hard')), _text(row.get('uses_lists'))) if x)}


# --- the store ------------------------------------------------------------------------------------


def packet_path(store, sha: str) -> Path:
    return store.root / 'case-manifest-packets' / f'{sha}.json'


def read_packet(store, sha: str) -> tuple[CaseManifestPacket, str, bytes]:
    """The installed packet, its sha256 and the manifest bytes, each checked against its digest."""
    path = packet_path(store, sha)
    if not path.exists():
        raise FileNotFoundError('Case manifest not installed')
    raw = _read_bytes(path)
    found = CaseManifestPacket.model_validate_json(raw)
    if found.manifest_sha256 != sha:
        raise ValueError('The packet names another manifest')
    return found, _sha(raw), store.read_blob(BlobDigest(sha))


class Seal:
    """The seal key and the sealed chain heads, in a directory outside the store."""

    def __init__(self, directory: Path, key: bytes | None):
        self.directory, self._key = directory, key

    def _mac(self, sha: str, sequence: int, digest: str) -> str:
        if self._key is None:
            raise ValueError('The decision seal key is missing, so no decision can be verified')
        message = f'case-manifest-decision-head.v1\n{sha}\n{sequence}\n{digest}'.encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def head(self, sha: str) -> DecisionHead | None:
        path = self.directory / HEADS / f'{sha}.json'
        if not os.path.lexists(path):
            return None
        found = DecisionHead.model_validate_json(_read_bytes(path))
        if found.manifest_sha256 != sha or not hmac.compare_digest(found.seal, self._mac(sha, found.sequence, found.digest)):
            raise ValueError('The decision chain head does not carry the seal of this server: the history was changed')
        return found

    def commit(self, sha: str, sequence: int, digest: str) -> None:
        head = DecisionHead(manifest_sha256=sha, sequence=sequence, digest=digest, seal=self._mac(sha, sequence, digest))
        _atomic_write_bytes(self.directory / HEADS / f'{sha}.json', canonical_bytes(head))


def seal_directory(store, configured: Path | str | None = None) -> Path:
    """The seal directory: the argument, else PHASEEVAL_DECISION_SEAL_DIR. It must be absolute and outside the store."""
    configured = configured or os.environ.get(SEAL_ENVIRONMENT)
    if not configured:
        raise ValueError(f'No decision seal directory is configured ({SEAL_ENVIRONMENT})')
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise ValueError('The decision seal directory must be an absolute path')
    if path.resolve().is_relative_to(store.root.resolve()):
        raise ValueError('The decision seal directory must be outside the store')
    return path


@contextmanager
def sealed(store, *, write: bool, directory: Path | str | None = None) -> Iterator[Seal]:
    """The seal, with the chain heads locked: shared to read, exclusive to write. Only a writer makes a key,
    and only when no sealed head exists, so a lost key never becomes a new key over an old history."""
    path = seal_directory(store, directory)
    key = path / SEAL_KEY
    if write and not os.path.lexists(key):
        if any((path / HEADS).glob('*.json')):
            raise ValueError('The decision seal key is missing while sealed heads exist')
        _publish_once(key, secrets.token_hex(32).encode())  # 0600 in a 0700 directory
    try:
        descriptor = os.open(key, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        descriptor = None
    except OSError as exc:
        raise ValueError('The decision seal key is unreadable') from exc
    if descriptor is None:  # no key: no decision was ever committed with this seal directory
        yield Seal(path, None)
        return
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        try:
            secret = bytes.fromhex(os.read(descriptor, 256).decode().strip())
        except ValueError as exc:
            raise ValueError('The decision seal key is not valid') from exc
        if len(secret) != 32:
            raise ValueError('The decision seal key is not valid')
        yield Seal(path, secret)
    finally:
        os.close(descriptor)  # also releases the lock


def _walk(store, sha: str, head: DecisionHead | None) -> tuple[list[dict], Path]:
    """The committed chain from first.json to the sealed head, checked link by link, and the path of the
    next free name. Raises when a committed record is missing or differs from the chain."""
    directory = store.root / 'case-manifest-decisions' / sha
    rows: list[dict] = []
    path = directory / 'first.json'
    while head is not None:
        if not os.path.lexists(path):
            raise ValueError(f'Decision {len(rows)} of {head.sequence + 1} is missing: the history was changed')
        record = CaseManifestDecision.model_validate_json(_read_bytes(path))
        digest = _sha(canonical_bytes(record))
        if (record.manifest_sha256 != sha or record.sequence != len(rows)
                or record.supersedes != (rows[-1]['digest'] if rows else None)):
            raise ValueError('Invalid case manifest decision history')
        rows.append({'digest': digest, 'record': record.model_dump(mode='json')})
        path = directory / f'after-{digest}.json'
        if record.sequence == head.sequence:
            if digest != head.digest:
                raise ValueError('A stored decision differs from the sealed chain head: the history was changed')
            break
    return rows, path


def history(store, sha: str, directory: Path | str | None = None) -> list[dict]:
    """The committed decisions, oldest first. Fails closed on any change to the chain or its head."""
    with sealed(store, write=False, directory=directory) as seal:
        rows, after = _walk(store, sha, seal.head(sha))
        if os.path.lexists(after) and not rows:
            raise ValueError('Decision files exist, but this seal directory holds no sealed head for them')
        if os.path.lexists(after):
            raise ValueError('A decision file follows the sealed chain head (not committed, or not written by '
                             'this server). The next decision moves it aside.')
    return rows


def current_approval(store, sha: str, use: str, directory: Path | str | None = None) -> dict | None:
    """The current decision when it approves the use for this exact manifest and packet, else None."""
    if use not in USES:
        raise ValueError(f'Unknown use. Choose one of {", ".join(USES)}.')
    _, packet_sha, manifest_raw = read_packet(store, sha)
    rows = history(store, sha, directory)
    last = rows[-1] if rows else None
    if last is None or last['record'][use]['decision'] != 'approve' or last['record']['packet_sha256'] != packet_sha or last['record']['scopes'] != {u: s for u, (_, s) in uses_for(manifest_raw).items()}:
        return None
    return last


def install(store, manifest: Path, questions: Path | None = None, title: str | None = None) -> dict:
    """Store the manifest bytes and one packet for them. The same inputs again change nothing."""
    raw = manifest.read_bytes()
    summary = recount(raw)
    sha = _sha(raw)
    fields: dict = {}
    if questions is not None:
        source = questions.read_bytes()
        listed = json.loads(source)
        fields = {'questions': tuple(OpenQuestion.model_validate(q) for q in listed['questions']),
                  'questions_source': _text(listed.get('source')) or questions.name, 'questions_sha256': _sha(source)}
        store._put_blobs({fields['questions_sha256']: source})
    packet = CaseManifestPacket(manifest_sha256=sha, manifest_name=manifest.name,
                                title=title or f'Case manifest {manifest.name}', **fields)
    store._put_blobs({sha: raw})
    data = canonical_bytes(packet)
    path = packet_path(store, sha)
    if not _publish_once(path, data) and _read_bytes(path) != data:
        raise ValueError('Another packet for this manifest is installed. Keep it, or install into another store.')
    return {'manifest_sha256': sha, 'packet_sha256': _sha(data), 'rows': summary['rows'],
            'counts': {p: summary['counts'][p]['rows'] for p in PARTS},
            'checks': {c['check_id']: c['status'] for c in summary['checks']}}


# --- routes ---------------------------------------------------------------------------------------


@router.get('/data-review/case-manifest', include_in_schema=False)
def page():
    return FileResponse(ASSETS / 'case-manifest.html', headers={'Cache-Control': 'no-cache'})


@router.get('/api/attempts/case-manifest')
def listing(store: Store, principal: Authenticated):
    owner(principal)
    items = []
    for path in sorted((store.root / 'case-manifest-packets').glob('*.json')):
        if len(path.stem) != 64 or any(c not in '0123456789abcdef' for c in path.stem):
            continue
        found, _, _ = call_workbench(read_packet, store, path.stem)
        rows = call_workbench(history, store, path.stem)
        items.append({'manifest_sha256': path.stem, 'title': found.title, 'manifest_name': found.manifest_name,
                      'decided': bool(rows), 'decided_at_utc': rows[-1]['record']['created_at_utc'] if rows else None})
    return {'items': items}


@router.get('/api/attempts/case-manifest/{sha:hex64}')
def review(sha: str, store: Store, principal: Authenticated):
    owner(principal)
    found, packet_sha, raw = call_workbench(read_packet, store, sha)
    return {'manifest_sha256': sha, 'packet_sha256': packet_sha, 'packet': found.model_dump(mode='json'),
            'summary': call_workbench(recount, raw),
            'uses': {use: {'part': part, 'scope': scope} for use, (part, scope) in uses_for(raw).items()},
            'history': call_workbench(history, store, sha)}


@router.post('/api/attempts/case-manifest/{sha:hex64}/decision', status_code=201)
def decide(sha: str, body: CaseManifestDecisionRequest, store: Store, principal: Authenticated):
    owner(principal)
    _, packet_sha, raw = call_workbench(read_packet, store, sha)
    call_workbench(recount, raw)
    try:
        return _decide(sha, body, store, principal, packet_sha)
    except ValueError as exc:  # a changed or unverifiable history (CustodyError is a ValueError)
        raise HTTPException(400, str(exc)) from exc


def _decide(sha: str, body: CaseManifestDecisionRequest, store, principal, packet_sha: str) -> dict:
    _, actual_packet_sha, raw = read_packet(store, sha)
    if actual_packet_sha != packet_sha:
        raise ValueError('The packet changed')
    summary = recount(raw)
    if any(c['status'] != 'PASS' for c in summary['checks']):
        raise ValueError('The manifest has a failed rule check')
    if json.loads(raw).get('generated_only') and any(getattr(body, u).decision == 'approve'
                                                   for u in ('holdout_evaluation', 'development')):
        raise ValueError('This manifest permits generated training data use only')
    scopes = {use: scope for use, (_, scope) in uses_for(raw).items()}
    with sealed(store, write=True) as seal:
        rows, after = _walk(store, sha, seal.head(sha))
        for row in rows:
            prior = row['record']
            if prior['submission_id'] == body.submission_id:
                if prior['decided_by'] == principal.principal_id and all(
                        prior[k] == v for k, v in body.model_dump(mode='json').items()):
                    return row
                raise HTTPException(409, 'Submission ID already names another decision')
        if body.supersedes != (rows[-1]['digest'] if rows else None):
            raise HTTPException(409, 'Decision changed. Reload before saving.')
        record = CaseManifestDecision(**body.model_dump(), manifest_sha256=sha, packet_sha256=packet_sha,
                                      sequence=len(rows), scopes=scopes,
                                      decided_by=principal.principal_id, principal_type=principal.principal_type.value,
                                      roles=tuple(sorted(principal.roles)), created_at_utc=store._clock())
        data = canonical_bytes(record)
        if os.path.lexists(after):  # not committed (a write stopped before its head) or not written by this server
            os.rename(after, after.with_name(f'uncommitted-{store._clock():%Y%m%dT%H%M%S%fZ}-{after.name}'))
        if not _publish_once(after, data):
            raise HTTPException(409, 'Decision changed. Reload before saving.')
        seal.commit(sha, record.sequence, _sha(data))  # the commit point
    return {'digest': _sha(data), 'record': record.model_dump(mode='json')}


@router.get('/api/attempts/case-manifest/{sha:hex64}/approval/{use}')
def approval(sha: str, use: str, store: Store, principal: Authenticated):
    """200 with the current decision when it approves this use of this exact manifest, else 409.
    The answer is a permission record. It never starts a run."""
    owner(principal)
    found = call_workbench(current_approval, store, sha, use)
    if found is None:
        raise HTTPException(409, f'This exact manifest has no current approval for {use}')
    return found


# --- command line ---------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    from .cli import open_store

    parser = argparse.ArgumentParser(prog='python -m phaseeval.workbench.case_manifest_review',
                                     description='Install a case manifest for the owner sign-off, or read its approval.')
    commands = parser.add_subparsers(dest='command', required=True)
    put = commands.add_parser('install', help='store a manifest and its open questions for the sign-off page')
    put.add_argument('store', type=Path)
    put.add_argument('manifest', type=Path)
    put.add_argument('--questions', type=Path, help='JSON: {"source": ..., "questions": [{"question_id", "text"}]}')
    put.add_argument('--title')
    ask = commands.add_parser('approved', help='exit 0 when the current, intact decision of this principal approves the '
                              'use, 1 when not, 2 on a missing, changed or unverifiable record')
    ask.add_argument('store', type=Path)
    ask.add_argument('manifest_sha256')
    ask.add_argument('use', choices=tuple(USES))
    ask.add_argument('--decided-by', required=True, help='the principal who must have made the current decision')
    ask.add_argument('--seal-dir', help=f'the server seal directory (default: ${SEAL_ENVIRONMENT})')
    args = parser.parse_args(argv)
    store = open_store(args.store, args.store.expanduser().resolve() / 'imports')
    if args.command == 'install':
        print(json.dumps(install(store, args.manifest, args.questions, args.title), indent=1))
        return 0
    try:
        found = current_approval(store, args.manifest_sha256, args.use, args.seal_dir)
    except (OSError, ValueError) as exc:  # a missing or changed manifest or decision record is no approval
        print(f'No approval: {exc}', file=sys.stderr)
        return 2
    if found is None or found['record']['decided_by'] != args.decided_by:
        return 1
    record = found['record']
    print(json.dumps({'decision_sha256': found['digest'], 'decided_by': record['decided_by'],
                      'created_at_utc': record['created_at_utc'], 'manifest_sha256': record['manifest_sha256'],
                      'use': args.use, 'note': record[args.use]['note']}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
