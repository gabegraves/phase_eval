"""GIXRD profile review: import, analysis attempts, comparison, expert judgments and export.

One callable path for the expert's page and for agents: POST /api/attempts/gixrd/{m}/attempts
runs phaseeval.gixrd.analyze and stores the attempt. Who may call what:

- The admin owner (labels.is_admin_owner) imports measurements, analyzes, judges, checkpoints
  review timing and exports. These pages are not blinded, so every label-mode credential
  (rater, owner_rater) is refused, as for GIWAXS development packets.
- An agent principal with the `gixrd_analyst` role reads measurements and the tool schemas,
  analyzes, and reads only its own attempts. It never reads the expert's attempts, rationales or
  judgments, so they cannot leak into its context.
- A judgment is a scientific judgment only. It grants no evaluation, training or other data use.
  The owner's scoped data-use decision stays in /data-review.

Store layout (under the WorkbenchStore root, 0700). Every file is published once:

    gixrd/measurements/<m>.json                          gixrd.Measurement, named by its sha256
    gixrd/attempts/<m>/<a>.json                          Attempt, named by its sha256
    gixrd/requests/<m>/<principal>/<request_id>.json     {request_sha256, attempt}: idempotent retry
    gixrd/judgments/<m>/<principal>/<submission_id>.json Judgment
    blobs/<sha256>                                       original file, profile, references, results
    review-sessions/gixrd/<principal>/<review_id>.json   review_sessions.ReviewSession
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import AwareDatetime, Field, model_validator
from starlette.concurrency import run_in_threadpool

from phaseeval import gixrd as g
from phaseeval import gixrd_structures as structures
from phaseeval.api.auth import LABEL_MODE_ROLES, PrincipalType
from phaseeval.api.routes.attempts import Authenticated, Store

from . import review_sessions
from .labels import is_admin_owner
from .model import Digest, OptionalTiming, Record, ReviewTiming, SafeID, canonical_bytes
from .page_routes import ASSETS
from .store import CustodyError, _publish_once, _read_bytes

router = APIRouter(tags=['gixrd review'])
API = '/api/attempts/gixrd'
AGENT_ROLE = 'gixrd_analyst'
SCOPE_NOTE = 'Scientific judgment only. Grants no evaluation, training or other data use.'

# ponytail: the local launcher has one server process. Use a process lock before allowing multiple writers.
_LOCK = threading.RLock()


class Actor(Record):
    principal_id: SafeID
    principal_type: Literal['user', 'agent']


class StructureChoice(Record):
    id: Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')]  # a structure library entry (GET .../structures)
    role: Literal['film_candidate', 'substrate'] = 'film_candidate'


class LibraryReferences(Record):
    """The reference set of an attempt, calculated from structure library entries for this
    measurement: positions and powder intensities inside the measured range."""
    structures: tuple[StructureChoice, ...] = Field(min_length=1, max_length=20)
    min_relative_intensity: Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)] = 1.0  # percent of each structure's strongest line

    @model_validator(mode='after')
    def unique(self):
        if len({c.id for c in self.structures}) != len(self.structures):
            raise ValueError('Each structure is chosen once')
        return self


class AnalysisRequest(Record):
    """One analysis. Omitted settings start from the parent attempt's, else from the defaults.
    Omitted references use the parent attempt's, else the measurement's. library builds the
    reference set from structure library entries instead."""
    request_id: SafeID  # the caller's retry key: the same id and body return the same attempt
    parent: Digest | None = None
    settings: g.Settings | None = None
    references: g.References | None = None
    # Serialized only when set, so the retry key of every earlier request keeps its hash.
    library: LibraryReferences | None = Field(default=None, exclude_if=lambda v: v is None)
    rationale: Annotated[str, Field(min_length=1, max_length=2000)] | None = None
    timing: OptionalTiming

    @model_validator(mode='after')
    def one_reference_source(self):
        if self.references is not None and self.library is not None:
            raise ValueError('Give references or library, not both')
        return self


class Attempt(Record):
    schema_version: Literal['gixrd-attempt.v1'] = 'gixrd-attempt.v1'
    measurement: Digest
    parent: Digest | None
    request_id: SafeID
    request_sha256: Digest
    actor: Actor
    settings: g.Settings  # resolved, every default filled in
    references_sha256: Digest
    result_sha256: Digest
    tool: dict[str, str]
    rationale: str | None
    created_at_utc: AwareDatetime
    timing: OptionalTiming


PHASE_CALLS = ('supported', 'not_supported', 'cannot_assess')
PEAK_CALLS = ('assigned', 'unresolved', 'not_a_reflection', 'cannot_assess')
PHASE_ID, PEAK_INDEX = r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', r'[1-9][0-9]{0,4}'


class Claim(Record):
    target: Annotated[str, Field(pattern=rf'^(phase:{PHASE_ID}|peak:{PEAK_INDEX})$')]
    call: Literal['supported', 'not_supported', 'assigned', 'unresolved', 'not_a_reflection', 'cannot_assess']
    assigned_to: Annotated[str, Field(pattern=rf'^{PHASE_ID}$')] | None = None
    reason: Annotated[str, Field(min_length=1, max_length=4000)]

    @model_validator(mode='after')
    def fits_target(self):
        kind = self.target.split(':', 1)[0]
        if self.call not in (PHASE_CALLS if kind == 'phase' else PEAK_CALLS):
            raise ValueError(f'"{self.call}" is not a call for a {kind}')
        if (self.call == 'assigned') != (self.assigned_to is not None):
            raise ValueError('An assigned peak names its reference, and only an assigned peak does')
        return self

    @classmethod
    def actor_schema(cls) -> dict:
        """fits_target as JSON Schema alternatives, for the schema an agent receives: a phase call,
        an assigned peak that names its reference, or another peak call that names none. anyOf
        without conditionals, so OpenAI-compatible tool parsers and guided decoding read it. The
        exported record schemas keep the plain form; the validator above stays the rule."""
        fields = cls.model_json_schema()['properties']

        def variant(title, text, kind, pattern, calls, assigned):
            return {'title': title, 'description': text, 'type': 'object', 'additionalProperties': False,
                    'properties': {'target': {'type': 'string', 'pattern': rf'^{kind}:{pattern}$'}, 'call': {'enum': list(calls)},
                                   'assigned_to': {'type': 'string', 'pattern': rf'^{PHASE_ID}$'} if assigned else {'type': 'null'},
                                   'reason': fields['reason']},
                    'required': ['target', 'call', *(['assigned_to'] if assigned else []), 'reason']}
        return {'anyOf': [
            variant('Phase claim', 'A reference hypothesis. supported needs a peak of the attempt that this reference explains.',
                    'phase', PHASE_ID, PHASE_CALLS, False),
            variant('Assigned peak', 'A peak attributed to one reference. assigned_to names a reference in explained_by of this peak.',
                    'peak', PEAK_INDEX, ('assigned',), True),
            variant('Other peak claim', 'No assigned_to. Use unresolved when the evidence does not separate the candidates.',
                    'peak', PEAK_INDEX, [c for c in PEAK_CALLS if c != 'assigned'], False)]}


class JudgmentRequest(Record):
    submission_id: SafeID
    attempt: Digest
    result_sha256: Digest  # the result on screen; a different stored result is a stale page
    compared_with: Digest | None = None
    preference: Literal['this_attempt', 'compared_attempt', 'neither', 'no_preference'] | None = None
    claims: tuple[Claim, ...] = Field(min_length=1, max_length=200)
    reason: Annotated[str, Field(min_length=1, max_length=4000)]
    timing: OptionalTiming

    @model_validator(mode='after')
    def consistent(self):
        if (self.compared_with is None) != (self.preference is None):
            raise ValueError('A preference needs the compared attempt, and a compared attempt needs a preference')
        if self.compared_with == self.attempt:
            raise ValueError('Compare with a different attempt')
        if len({c.target for c in self.claims}) != len(self.claims):
            raise ValueError('Each target has one call')
        return self


class Judgment(Record):
    schema_version: Literal['gixrd-judgment.v1'] = 'gixrd-judgment.v1'
    kind: Literal['scientific_judgment'] = 'scientific_judgment'
    submission_id: SafeID
    measurement: Digest
    attempt: Digest
    result_sha256: Digest
    settings_sha256: Digest
    references_sha256: Digest
    compared_with: Digest | None
    preference: Literal['this_attempt', 'compared_attempt', 'neither', 'no_preference'] | None
    claims: tuple[Claim, ...]
    reason: str
    principal_id: SafeID
    created_at_utc: AwareDatetime
    timing: OptionalTiming
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False


class ExportAttempt(Record):
    digest: Digest
    attempt: Attempt
    references: g.References  # the exact set the attempt ran with; canonical sha256 = attempt.references_sha256
    result: g.Result


class ExportJudgment(Record):
    digest: Digest
    judgment: Judgment


class ReviewExport(Record):
    schema_version: Literal['gixrd-review-export.v1'] = 'gixrd-review-export.v1'
    measurement_sha256: Digest
    measurement: g.Measurement
    original_text: str  # the imported file, byte for byte as UTF-8
    references: g.References
    attempts: tuple[ExportAttempt, ...]
    judgments: tuple[ExportJudgment, ...]
    review_sessions: tuple[review_sessions.ReviewSession, ...]
    data_use: Literal['none granted'] = 'none granted'
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------

def _owner(principal) -> None:
    if not is_admin_owner(principal):
        raise PermissionError('GIXRD review requires the owner credential. These pages are not blinded.')


def _analyst(principal) -> None:
    if is_admin_owner(principal):
        return
    if (principal.principal_type is PrincipalType.AGENT and AGENT_ROLE in principal.roles
            and not principal.roles & LABEL_MODE_ROLES):
        return
    raise PermissionError(f'GIXRD analysis requires the owner credential or an agent with the {AGENT_ROLE} role')


def _sees(principal, attempt: Attempt) -> bool:
    return is_admin_owner(principal) or attempt.actor.principal_id == principal.principal_id


# ---------------------------------------------------------------------------
# Custody
# ---------------------------------------------------------------------------

def _dir(store, *parts) -> Path:
    return store.root.joinpath('gixrd', *parts)


def _named(path: Path, model):
    """A record whose file name is the sha256 of its bytes."""
    raw = _read_bytes(path)
    if hashlib.sha256(raw).hexdigest() != path.stem:
        raise CustodyError('A GIXRD record differs from its digest')
    record = model.model_validate_json(raw)
    if canonical_bytes(record) != raw:
        raise CustodyError('A GIXRD record is not in canonical form')
    return record


def _put(store, raw: bytes) -> str:
    digest = hashlib.sha256(raw).hexdigest()
    store._put_blobs({digest: raw})
    return digest


def measurement(store, digest: str, verify: bool = True):
    path = _dir(store, 'measurements', f'{digest}.json')
    if not os.path.lexists(path):
        raise LookupError('No GIXRD measurement with this digest')
    found = _named(path, g.Measurement)
    references = g.References.model_validate_json(store.read_blob(found.references_sha256))
    profile = g.Profile.model_validate_json(store.read_blob(found.profile_sha256))
    if verify:
        original = store.read_blob(found.original.sha256)
        if g.reparse(found, original, store.read_blob(found.references_sha256)) != profile:
            raise CustodyError('The stored profile differs from its original file')
        for attached in found.attachments:
            store.read_blob(attached.sha256)
    return found, profile, references


def store_measurement(store, imported_by: str, request: g.ImportRequest, attachments=()) -> str:
    """Parse, then publish the original bytes, profile, references, companion files and the
    measurement record. attachments: (name, role, bytes, note) kept byte for byte."""
    found, profile, raw, references = g.parse(request, imported_by)
    with _LOCK:
        files = tuple(g.SourceFile(name=name, role=role, sha256=_put(store, data), size_bytes=len(data), note=note)
                      for name, role, data, note in attachments)
        found = g.Measurement.model_validate(found.model_dump() | {'attachments': files})
        _put(store, raw)
        _put(store, g.canonical(profile))
        _put(store, references)
        data = canonical_bytes(found)
        digest = hashlib.sha256(data).hexdigest()
        _publish_once(_dir(store, 'measurements', f'{digest}.json'), data)
    return digest


def install(store, principal, request: g.ImportRequest) -> str:
    _owner(principal)
    return store_measurement(store, principal.principal_id, request)


def measurements(store, principal) -> list[dict]:
    _analyst(principal)
    directory = _dir(store, 'measurements')
    rows = []
    for name in sorted(os.listdir(directory)) if directory.is_dir() else ():
        if not name.endswith('.json') or name.startswith('.'):
            continue
        found = _named(directory / name, g.Measurement)
        rows.append({'digest': name[:-5], 'specimen': found.specimen.model_dump(), 'axis': found.axis,
                     'points': found.points, 'original': found.original.name})
    # Synthetic software examples list after real measurements.
    return sorted(rows, key=lambda r: (r['specimen']['synthetic'], r['specimen']['label']))


def attempts(store, principal, digest: str) -> list[tuple[str, Attempt]]:
    directory = _dir(store, 'attempts', digest)
    found = []
    for name in sorted(os.listdir(directory)) if directory.is_dir() else ():
        if name.endswith('.json') and not name.startswith('.'):
            attempt = _named(directory / name, Attempt)
            if attempt.measurement != digest:
                raise CustodyError('A GIXRD attempt names another measurement')
            if _sees(principal, attempt):
                found.append((name[:-5], attempt))
    return sorted(found, key=lambda item: item[1].created_at_utc)


def attempt(store, principal, digest: str, key: str) -> tuple[Attempt, g.Result]:
    path = _dir(store, 'attempts', digest, f'{key}.json')
    if not os.path.lexists(path):
        raise LookupError('No GIXRD attempt with this digest')
    found = _named(path, Attempt)
    if found.measurement != digest:
        raise CustodyError('A GIXRD attempt names another measurement')
    if not _sees(principal, found):
        raise LookupError('No GIXRD attempt with this digest')  # another actor's attempt is not disclosed
    result = g.Result.model_validate_json(store.read_blob(found.result_sha256))
    if (result.measurement_sha256, result.settings_sha256, result.references_sha256) != (
            digest, g.sha256(g.canonical(found.settings)), found.references_sha256):
        raise CustodyError('A GIXRD result differs from its attempt')
    return found, result


def _timed(store, principal, digest: str, timing: ReviewTiming | None):
    if timing is None:
        return None
    _owner(principal)  # review timing is the expert's; an agent's request carries none
    if timing.snapshot != digest:
        raise ValueError('Review timing names another measurement')
    return review_sessions.checkpoint(store.root, 'gixrd', principal.principal_id, timing, datetime.now(UTC))


def analyze(store, principal, digest: str, request: AnalysisRequest, raw_request: bytes | None = None) -> dict:
    _analyst(principal)
    found, profile, references = measurement(store, digest)
    _timed(store, principal, digest, request.timing)
    body = request.model_dump(mode='json', exclude={'timing'})
    request_sha = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    claim = _dir(store, 'requests', digest, principal.principal_id, f'{request.request_id}.json')
    with _LOCK:
        if os.path.lexists(claim):
            saved = json.loads(_read_bytes(claim))
            if saved['request_sha256'] != request_sha:
                raise FileExistsError('This request id already names a different analysis')
            return {'digest': saved['attempt'], 'replayed': True}
        parent = None
        if request.parent is not None:
            parent, _ = attempt(store, principal, digest, request.parent)
            references = g.References.model_validate_json(store.read_blob(parent.references_sha256))
        references = request.references or references
        if request.library is not None:
            try:
                references = structures.references(found, profile, [(c.id, c.role) for c in request.library.structures],
                                                   request.library.min_relative_intensity)
            except LookupError as exc:  # no library, or an id it does not hold: a refused request, answered with its reason
                raise ValueError(str(exc)) from exc
        settings = request.settings or (parent.settings if parent else g.default_settings(found, profile))
        result = g.analyze(found, profile, references, settings, digest)
        record = Attempt(measurement=digest, parent=request.parent, request_id=request.request_id,
                         request_sha256=request_sha,
                         actor=Actor(principal_id=principal.principal_id, principal_type=principal.principal_type.value),
                         settings=settings, references_sha256=_put(store, g.canonical(references)),
                         result_sha256=_put(store, g.canonical(result)), tool=result.tool,
                         rationale=request.rationale, created_at_utc=datetime.now(UTC), timing=request.timing)
        data = canonical_bytes(record)
        key = hashlib.sha256(data).hexdigest()
        receipt = {'request_sha256': request_sha, 'attempt': key}
        if principal.principal_type is PrincipalType.USER:
            receipt.update(request_body=body, visibility_basis='retrospective_completed_attempt_and_ancestors',
                           prior_expert_visibility='unknown')
            if raw_request is not None:
                receipt.update(http_request_body_base64=base64.b64encode(raw_request).decode('ascii'),
                               http_request_body_sha256=hashlib.sha256(raw_request).hexdigest())
        _publish_once(_dir(store, 'attempts', digest, f'{key}.json'), data)
        _publish_once(claim, json.dumps(receipt).encode())
    return {'digest': key, 'replayed': False}


def check_claims(claims, references: g.References, result: g.Result) -> None:
    """Every claim names a reference or a peak of the attempt it describes. Shared by the
    expert's judgment and an agent's submitted conclusions."""
    ids = {p.id for p in references.phases}
    for claim in claims:
        kind, name = claim.target.split(':', 1)
        if kind == 'phase' and name not in ids:
            raise ValueError(f'Reference {name} is not in this attempt')
        if kind == 'peak' and not 1 <= int(name) <= len(result.peaks):
            raise ValueError(f'Peak {name} is not in this attempt, which found {len(result.peaks)} peaks')
        if claim.assigned_to is not None and claim.assigned_to not in ids:
            raise ValueError(f'Peak {name} is assigned to {claim.assigned_to}, which is not in this attempt')


def check_consistency(claims, result: g.Result) -> None:
    """Agent conclusions agree with the attempt they describe: an assigned peak names a reference the
    analysis lists for that peak (a Kα1 or Kα2 position within the attempt's own match tolerance),
    and a supported reference explains at least one peak. Agreement with the analysis, not physical
    truth, and no new threshold. unresolved, not_a_reflection, cannot_assess, not_supported and a
    choice among several candidates stay open. Run after check_claims. Expert judgments do not use
    it, so an expert can assign or support against the analysis."""
    peaks = {p.index: p for p in result.peaks}
    explaining = {e.phase for p in result.peaks for e in p.explained_by}
    for claim in claims:
        kind, name = claim.target.split(':', 1)
        if claim.call == 'assigned':
            candidates = sorted({e.phase for e in peaks[int(name)].explained_by})
            if claim.assigned_to not in candidates:
                raise ValueError(f'Peak {name} is assigned to {claim.assigned_to}, but this attempt lists no {claim.assigned_to} position '
                                 f'within its match tolerance of peak {name}. Its candidates: {", ".join(candidates) or "none"}. '
                                 'Assign a candidate, or call the peak unresolved, not_a_reflection or cannot_assess.')
        elif kind == 'phase' and claim.call == 'supported' and name not in explaining:
            raise ValueError(f'Reference {name} is called supported, but it explains no peak of this attempt. '
                             'Call it not_supported or cannot_assess, or submit for an attempt whose analysis matches it.')


def judge(store, principal, digest: str, request: JudgmentRequest) -> dict:
    _owner(principal)
    measurement(store, digest, verify=False)
    target, result = attempt(store, principal, digest, request.attempt)
    if request.result_sha256 != target.result_sha256:
        raise FileExistsError('The analysis on screen differs from the stored attempt. Reload it before saving.')
    if request.compared_with is not None:
        attempt(store, principal, digest, request.compared_with)
    check_claims(request.claims, g.References.model_validate_json(store.read_blob(target.references_sha256)), result)
    _timed(store, principal, digest, request.timing)
    path = _dir(store, 'judgments', digest, principal.principal_id, f'{request.submission_id}.json')
    fields = request.model_dump(exclude={'timing'})
    with _LOCK:
        if os.path.lexists(path):
            saved = Judgment.model_validate_json(_read_bytes(path))
            if saved.model_dump(include=set(fields)) != fields:
                raise FileExistsError('This submission id already names a different judgment')
            return {'digest': hashlib.sha256(canonical_bytes(saved)).hexdigest(), 'judgment': saved.model_dump(mode='json')}
        record = Judgment(**fields, measurement=digest, settings_sha256=g.sha256(g.canonical(target.settings)),
                          references_sha256=target.references_sha256, principal_id=principal.principal_id,
                          created_at_utc=datetime.now(UTC), timing=request.timing)
        data = canonical_bytes(record)
        _publish_once(path, data)
    return {'digest': hashlib.sha256(data).hexdigest(), 'judgment': record.model_dump(mode='json')}


def judgments(store, principal, digest: str) -> list[tuple[str, Judgment]]:
    _owner(principal)
    return _judgments(store, digest, principal.principal_id)


def _judgments(store, digest: str, reviewer: str) -> list[tuple[str, Judgment]]:
    directory = _dir(store, 'judgments', digest, reviewer)
    found = []
    for name in sorted(os.listdir(directory)) if directory.is_dir() else ():
        if name.endswith('.json') and not name.startswith('.'):
            raw = _read_bytes(directory / name)
            record = Judgment.model_validate_json(raw)
            if record.measurement != digest or f'{record.submission_id}.json' != name or record.principal_id != reviewer:
                raise CustodyError('A GIXRD judgment disagrees with its path')
            found.append((hashlib.sha256(raw).hexdigest(), record))
    return sorted(found, key=lambda item: item[1].created_at_utc)


def export(store, principal, digest: str) -> ReviewExport:
    _owner(principal)
    found, _, references = measurement(store, digest)
    rows = []
    for key, a in attempts(store, principal, digest):
        used = g.References.model_validate_json(store.read_blob(a.references_sha256))
        if g.sha256(g.canonical(used)) != a.references_sha256:
            raise CustodyError('An attempt\'s references differ from their recorded hash')
        rows.append(ExportAttempt(digest=key, attempt=a, references=used, result=attempt(store, principal, digest, key)[1]))
    sessions = tuple(s for s in review_sessions.sessions(store.root, 'gixrd', principal.principal_id) if s.timing.snapshot == digest)
    return ReviewExport(measurement_sha256=digest, measurement=found,
                        original_text=store.read_blob(found.original.sha256).decode('utf-8'), references=references,
                        attempts=tuple(rows), judgments=tuple(ExportJudgment(digest=k, judgment=j) for k, j in judgments(store, principal, digest)),
                        review_sessions=sessions)


def _summary(key: str, a: Attempt, result: g.Result) -> dict:
    return {'digest': key, 'parent': a.parent, 'actor': a.actor.model_dump(), 'created_at_utc': a.created_at_utc.isoformat(),
            'rationale': a.rationale, 'peaks': len(result.peaks), 'unexplained': len(result.unexplained_peaks),
            'result_sha256': a.result_sha256}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _call(function, *args):
    """Plain errors: what was refused and why. Stored-evidence failures say so."""
    try:
        return function(*args)
    except PermissionError as exc:
        raise HTTPException(403, str(exc) or 'Refused') from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc) or 'Not found') from exc
    except FileExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except CustodyError as exc:
        raise HTTPException(400, f'Stored GIXRD evidence failed its integrity check: {exc}') from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get('/gixrd', include_in_schema=False)
def page():
    return FileResponse(ASSETS / 'gixrd.html', media_type='text/html', headers={'Cache-Control': 'no-cache'})


@router.get(API + '/tools')
def tools(principal: Authenticated):
    """The actor-visible tool contract. These schemas are the ones the server validates with."""
    _call(_analyst, principal)
    return {'schema_version': 'gixrd-tools.v1', 'scope': list(g.SCOPE),
            'tools': {'import_measurement': {'method': 'POST', 'path': API + '/measurements', 'owner_only': True,
                                             'parameters': g.ImportRequest.model_json_schema()},
                      'analyze': {'method': 'POST', 'path': API + '/{measurement}/attempts',
                                  'parameters': AnalysisRequest.model_json_schema()},
                      'compare': {'method': 'GET', 'path': API + '/{measurement}/compare?a={attempt}&b={attempt}'},
                      'judge': {'method': 'POST', 'path': API + '/{measurement}/judgments', 'owner_only': True,
                                'parameters': JudgmentRequest.model_json_schema()}}}


@router.get(API + '/structures')
def search_structures(principal: Authenticated, elements: str = ''):
    """Structure library entries whose elements all belong to the comma-separated elements. No
    reflections: an attempt's library references calculate them for its measurement."""
    _call(_analyst, principal)
    if structures.configured() is None:
        return {'configured': False, 'items': [], 'note': f'No structure library is configured on this server ({structures.STRUCTURES_ENV}).'}
    wanted = [e.strip() for e in elements.split(',') if e.strip()]
    if any(not e.isalpha() or len(e) > 2 for e in wanted):
        raise HTTPException(400, 'elements is a comma-separated list of element symbols, for example Ba,Zr,S')
    return {'configured': True} | _call(structures.search, [e.capitalize() for e in wanted])


@router.get(API + '/measurements')
def list_measurements(store: Store, principal: Authenticated):
    return {'items': _call(measurements, store, principal)}


@router.post(API + '/measurements', status_code=201)
def import_measurement(request: g.ImportRequest, store: Store, principal: Authenticated):
    return {'digest': _call(install, store, principal, request)}


@router.post(API + '/synthetic-example', status_code=201)
def install_example(store: Store, principal: Authenticated):
    """The labeled synthetic software example. Installing it twice gives the same measurement."""
    return {'digest': _call(install, store, principal, g.synthetic_example())}


@router.get(API + '/{digest:hex64}')
def get_measurement(digest: str, store: Store, principal: Authenticated):
    _call(_analyst, principal)
    found, profile, references = _call(measurement, store, digest)
    return {'digest': digest, 'measurement': found.model_dump(mode='json'), 'references': references.model_dump(mode='json'),
            'profile': profile.model_dump(mode='json'), 'defaults': g.default_settings(found, profile).model_dump(mode='json'),
            'scope': list(g.SCOPE)}


@router.get(API + '/{digest:hex64}/original')
def original(digest: str, store: Store, principal: Authenticated):
    _call(_analyst, principal)
    found, _, _ = _call(measurement, store, digest, False)
    raw = _call(store.read_blob, found.original.sha256)
    return Response(raw, media_type='application/octet-stream', headers={
        'Content-Disposition': 'attachment', 'X-Evidence-SHA256': found.original.sha256})


@router.get(API + '/{digest:hex64}/files/{sha:hex64}')
def source_file(digest: str, sha: str, store: Store, principal: Authenticated):
    """A companion source file of this measurement, byte for byte."""
    _call(_analyst, principal)
    found, _, _ = _call(measurement, store, digest, False)
    attached = next((f for f in found.attachments if f.sha256 == sha), None)
    if attached is None:
        raise HTTPException(404, 'No source file with this hash belongs to the measurement')
    return Response(_call(store.read_blob, sha), media_type='application/octet-stream', headers={
        'Content-Disposition': 'attachment; filename="{}"'.format(attached.name.encode('ascii', 'replace').decode().replace('"', '_')), 'X-Evidence-SHA256': sha})


@router.get(API + '/{digest:hex64}/attempts')
def list_attempts(digest: str, store: Store, principal: Authenticated):
    _call(_analyst, principal)
    _call(measurement, store, digest, False)
    rows = []
    for key, a in _call(attempts, store, principal, digest):
        rows.append(_summary(key, a, _call(attempt, store, principal, digest, key)[1]))
    return {'items': rows}


@router.post(API + '/{digest:hex64}/attempts', status_code=201)
async def create_attempt(digest: str, request: AnalysisRequest, http_request: Request, store: Store, principal: Authenticated):
    raw = await http_request.body()
    return await run_in_threadpool(_call, analyze, store, principal, digest, request, raw)


@router.get(API + '/{digest:hex64}/attempts/{key:hex64}')
def get_attempt(digest: str, key: str, store: Store, principal: Authenticated):
    _call(_analyst, principal)
    found, result = _call(attempt, store, principal, digest, key)
    return {'digest': key, 'attempt': found.model_dump(mode='json'), 'result': result.model_dump(mode='json'),
            'references': g.References.model_validate_json(_call(store.read_blob, found.references_sha256)).model_dump(mode='json')}


@router.get(API + '/{digest:hex64}/compare')
def compare(digest: str, a: Digest, b: Digest, store: Store, principal: Authenticated):
    _call(_analyst, principal)
    first, first_result = _call(attempt, store, principal, digest, a)
    second, second_result = _call(attempt, store, principal, digest, b)
    return {'a': a, 'b': b} | g.compare(first.settings, first_result, second.settings, second_result)


@router.get(API + '/{digest:hex64}/judgments')
def list_judgments(digest: str, store: Store, principal: Authenticated):
    _call(_owner, principal)
    return {'items': [{'digest': k, 'judgment': j.model_dump(mode='json')} for k, j in _call(judgments, store, principal, digest)],
            'scope': SCOPE_NOTE}


@router.post(API + '/{digest:hex64}/judgments', status_code=201)
def save_judgment(digest: str, request: JudgmentRequest, store: Store, principal: Authenticated):
    return _call(judge, store, principal, digest, request)


@router.post(API + '/{digest:hex64}/review-session')
def checkpoint(digest: str, timing: ReviewTiming, store: Store, principal: Authenticated):
    _call(_owner, principal)
    _call(measurement, store, digest, False)
    return _call(_timed, store, principal, digest, timing).model_dump(mode='json')


@router.get(API + '/{digest:hex64}/review-session')
def own_sessions(digest: str, store: Store, principal: Authenticated):
    _call(_owner, principal)
    found = _call(review_sessions.sessions, store.root, 'gixrd', principal.principal_id)
    return [s.model_dump(mode='json') for s in found if s.timing.snapshot == digest]


@router.get(API + '/{digest:hex64}/export.json')
def export_json(digest: str, store: Store, principal: Authenticated):
    payload = _call(export, store, principal, digest)
    return Response(json.dumps(payload.model_dump(mode='json'), indent=1, allow_nan=False), media_type='application/json',
                    headers={'Content-Disposition': f'attachment; filename="gixrd-review-{digest[:12]}.json"'})
