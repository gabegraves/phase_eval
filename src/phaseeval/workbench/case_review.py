"""Owner case review: the owner's accept, correct or exclude decision on one frozen producer
evidence packet, linked to the native fits imported for it. Not blind, not a rubric label, and
no permission to evaluate, train or execute.

- The operator installs a packet (install_packet): the producer's raw evidence_bundle.json and
  the packet's scan, plots, GSAS-II project, context and summary are copied into the store's
  blobs and bound, with the imported root and fit attempts, into one immutable packet record. Its
  digest is the packet's identity. The bundle, the packet context and the root case must name one
  case, and the packet's scan bytes must be the root's pattern. An optional supplemental
  thermodynamics-review.json, made apart from the producer, is frozen beside the untouched bundle
  and must name the same case, bundle hash and proposed label hash. A regenerated bundle is a new packet; the case's current
  version moves to it atomically and the old packet keeps its own decisions. Nothing transfers.
- Every route is the admin owner credential only (labels.is_admin_owner). The owner-rater and
  every label-mode, agent, service or judge credential is refused, because the packet exposes
  the source's reference phases. Opening a packet declares the owner exposed to its root's
  reference (LabelStore.declare_exposure), so the owner's later refits carry that exposure.
- A decision binds the raw bundle bytes (evidence_bundle_sha256), the producer's proposed label
  hash, the exact label it seals (label_sha256), one acknowledgment per check E1 to E9 with the
  status the packet showed, the fit the owner inspected (a registered fit or the owner's own
  completed refit of one) and the review timing. Decisions form an immutable chain per packet
  (first.json, after-<digest>.json). A replay must repeat the whole body, timing included.
- The derived export holds one line per case: the latest decision on its current packet. It is
  rewritten atomically at the operator-configured path after every decision, and a failure is
  answered as a failure so the page can retry. It never replaces a file PhaseEval did not write.

Correction labels follow the sealer (clean-test seal_answers.py, finalize and corrected_label):
identity is the pymatgen reduced formula plus space group, rows sort by it, wt% rounds to 2
places, the 3 wt% required mask is taken on the unrounded amount, and the hash is sha256 over
json.dumps(sort_keys, compact separators, ensure_ascii=False) with no newline. The page enters
fractions; the export carries wt_pct = 100 * fraction, the same floats the label was built from.

Store layout (under the WorkbenchStore root, 0700):

    case-review/packets/<digest>.json                    CaseReviewPacket, published once
    case-review/current/<case_id>.json                   {"case_id", "packet"}, replaced atomically
    case-review/decisions/<packet>/first.json            CaseReviewDecision, published once
    case-review/decisions/<packet>/after-<digest>.json   the decision superseding <digest>
    case-review/config.json                              export path and reviewer name (operator)
    case-review/export-written.json                      hashes of the export bytes last written
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import AwareDatetime, Field, JsonValue, field_validator, model_validator
from pymatgen.core import Composition

from phaseeval.api.routes.attempts import Authenticated, Store

from . import review_sessions, snapshot, native_review
from .labels import LabelStore, is_admin_owner
from .model import BlobDigest, Digest, Record, ReviewTiming, RootAttempt, SafeID, canonical_bytes
from .page_routes import call_workbench, get_own_refits
from .store import MAX_BLOB_BYTES, CustodyError, WorkbenchStore, _atomic_write_bytes, _publish_once, _read_bytes

router = APIRouter(prefix='/api/attempts/case-review', tags=['owner case review'])

BUNDLE_SCHEMA = 'evidence_bundle_v1'
BUNDLE_NAME = 'evidence_bundle.json'
CONTEXT_NAME = 'context.json'
THERMO_NAME = 'thermodynamics-review.json'
THERMO_SCHEMA = 'thermodynamics-review.v1'
CHECK_IDS = tuple(f'E{i}' for i in range(1, 10))
REQUIRED_WT_PCT = 3.0  # sealer G17: phases at or above this are required
SUM_TOL_WT_PCT = 0.5  # sealer: crystalline wt% sums to 100 within this
CORRECTION_BASIS = 'wt% of crystalline phases, reviewer correction'
# What a packet may carry. Any other visible file refuses the install, so nothing unreviewed,
# such as a truth file, enters the store silently.
NAMED_FILES = {BUNDLE_NAME: 'application/json', CONTEXT_NAME: 'application/json', THERMO_NAME: 'application/json',
               'fit_summary.json': 'application/json', 'review_context.md': 'text/markdown'}
SUFFIX_TYPES = {'.xy': 'text/plain', '.png': 'image/png', '.gpx': 'application/octet-stream'}

# ponytail: the local launcher has one server process. Use a process lock before allowing multiple writers.
_LOCK = threading.RLock()


class PacketFit(Record):
    label: Literal['BGMN', 'GSAS-II']
    attempt: Digest
    snapshot: Digest | None = None


class PacketFile(Record):
    name: SafeID
    sha256: Digest
    size_bytes: int = Field(ge=0)
    media_type: Literal['application/json', 'text/markdown', 'text/plain', 'image/png', 'application/octet-stream']


class CaseReviewPacket(Record):
    schema_version: Literal['case-review-packet.v1'] = 'case-review-packet.v1'
    case_id: SafeID
    root: Digest
    fits: tuple[PacketFit, ...] = Field(min_length=1)
    evidence_bundle_sha256: Digest
    proposed_label_sha256: Digest
    files: tuple[PacketFile, ...] = Field(min_length=1)
    # Serialized only when present, so a packet without one keeps its bytes and digest.
    thermodynamics_sha256: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    training_authorized: Literal[False] = False
    execution_authorized: Literal[False] = False

    @model_validator(mode='after')
    def bound(self):
        if self.thermodynamics_sha256 != next((f.sha256 for f in self.files if f.name == THERMO_NAME), None):
            raise ValueError('the thermodynamics hash must name the packet\'s thermodynamics file')
        if len({f.attempt for f in self.fits}) != len(self.fits) or len({f.label for f in self.fits}) != len(self.fits):
            raise ValueError('each fit label and attempt appears once')
        if len({f.name for f in self.files}) != len(self.files):
            raise ValueError('each packet file name appears once')
        if not any(f.name == BUNDLE_NAME and f.sha256 == self.evidence_bundle_sha256 for f in self.files):
            raise ValueError('the packet must carry its evidence bundle')
        return self


class Acknowledgment(Record):
    id: Literal['E1', 'E2', 'E3', 'E4', 'E5', 'E6', 'E7', 'E8', 'E9']
    status: str = Field(min_length=1, max_length=64)  # exactly as the packet showed it
    acknowledgment: Literal['checked', 'not_applicable']
    reason: str | None = Field(default=None, max_length=4000)
    note: str | None = Field(default=None, max_length=8000)

    @model_validator(mode='after')
    def explained(self):
        if self.acknowledgment == 'not_applicable' and not (self.reason or '').strip():
            raise ValueError(f'{self.id}: say why the check does not apply')
        return self


class CorrectedPhase(Record):
    formula: str = Field(min_length=1, max_length=128)
    space_group: int = Field(ge=1, le=230, strict=True)
    fraction: float = Field(gt=0, le=1, allow_inf_nan=False, strict=True)

    @field_validator('formula')
    @classmethod
    def written(cls, value: str) -> str:
        if not value.strip():
            raise ValueError('a formula is required')
        return value.strip()

    @property
    def wt_pct(self) -> float:
        # The one conversion: the exported amount and the sealed label are built from this float.
        return self.fraction * 100.0


Phases = tuple[CorrectedPhase, ...]


class PreviewRequest(Record):
    corrected_phases: Phases = Field(min_length=1, max_length=32)


class DecisionRequest(Record):
    submission_id: SafeID
    supersedes: Digest | None = None
    decision: Literal['accept', 'correct', 'exclude']
    corrected_phases: Phases | None = Field(default=None, max_length=32)
    reason: str | None = Field(default=None, max_length=8000)
    evidence_bundle_sha256: Digest
    proposed_label_sha256: Digest
    label_sha256: Digest | None  # required, null only on exclude
    evidence_acknowledgments: tuple[Acknowledgment, ...]
    timing: ReviewTiming
    reviewed_attempt: Digest

    @model_validator(mode='after')
    def complete(self):
        if sorted(a.id for a in self.evidence_acknowledgments) != list(CHECK_IDS):
            raise ValueError('acknowledge every check E1 to E9 exactly once')
        if (self.decision == 'correct') != bool(self.corrected_phases):
            raise ValueError('corrected phases are given with a correction and only with one')
        if self.decision == 'exclude':
            if not (self.reason or '').strip():
                raise ValueError('say why the case is excluded')
            if self.label_sha256 is not None:
                raise ValueError('an exclusion seals no label')
        elif self.label_sha256 is None:
            raise ValueError('state the hash of the label this decision seals')
        return self


class CaseReviewDecision(DecisionRequest):
    schema_version: Literal['case-review-decision.v1'] = 'case-review-decision.v1'
    packet_sha256: Digest
    case_id: SafeID
    root: Digest
    sealed_label: dict[str, JsonValue] | None
    native_import_sha256: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    native_session: native_review.NativeSession | None = Field(default=None, exclude_if=lambda value: value is None)
    decided_by: SafeID  # the authenticated principal
    created_at_utc: AwareDatetime  # server time
    training_authorized: Literal[False] = False
    execution_authorized: Literal[False] = False


class ExportedPhase(Record):
    formula: str = Field(min_length=1, max_length=128)
    space_group: int = Field(ge=1, le=230)
    wt_pct: float = Field(gt=0, le=100, allow_inf_nan=False)


class CaseReviewExport(Record):
    """Owner-only sealer input. This is not part of the blind eval dataset export."""
    schema_version: Literal['case-review-export-row.v1'] = 'case-review-export-row.v1'
    case_id: SafeID
    decision: Literal['accept', 'correct', 'exclude']
    corrected_phases: tuple[ExportedPhase, ...] | None
    reason: str | None
    reviewer: SafeID
    started_at: AwareDatetime
    ended_at: AwareDatetime
    active_seconds: float = Field(ge=0, allow_inf_nan=False)
    record_id: Digest
    evidence_bundle_sha256: Digest
    proposed_label_sha256: Digest
    label_sha256: Digest | None
    evidence_acknowledgments: tuple[Acknowledgment, ...] = Field(min_length=9, max_length=9)
    decided_by: SafeID
    decided_at: AwareDatetime
    review_id: SafeID
    packet_sha256: Digest
    thermodynamics_sha256: Digest | None
    reviewed_attempt: Digest
    native_import_sha256: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    native_session: native_review.NativeSession | None = Field(default=None, exclude_if=lambda value: value is None)
    training_authorized: Literal[False] = False
    execution_authorized: Literal[False] = False


class ExportConfig(Record):
    schema_version: Literal['case-review-export.v1'] = 'case-review-export.v1'
    path: str
    reviewer: SafeID


class ExportFailed(RuntimeError):
    pass


class StaleEvidence(ValueError):
    """The request was built from evidence, a label or a check status that is no longer current."""


class IdempotencyConflictError(ValueError):
    pass


class InvalidCorrection(ValueError):
    """The corrected phases build no label the sealer would accept."""


# ----- labels -------------------------------------------------------------------------------


def label_sha256(label: Any) -> str:
    """The sealer's label hash: compact sorted JSON, non-ASCII kept, no trailing newline."""
    return hashlib.sha256(json.dumps(label, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _reduced(formula: str) -> str:
    try:
        composition = Composition(formula)
    except Exception:  # pymatgen raises several types on an unreadable formula, as the sealer catches
        composition = None
    if composition is None or composition.num_atoms <= 0 or not composition.valid:
        raise ValueError(f'{formula!r} is not a valid chemical formula')
    return composition.reduced_formula


def corrected_label(case_id: str, phases: Phases) -> dict[str, Any]:
    """The label a correction seals, as the sealer's corrected_label and finalize build it from
    the exported wt_pct. Raises ValueError on an invalid formula, a repeated phase, a sum off 100
    or no required phase."""
    keys = [(_reduced(p.formula), p.space_group) for p in phases]
    if len(set(keys)) != len(keys):
        raise ValueError('a phase (reduced formula and space group) appears twice')
    merged, shown = defaultdict(float), {}
    for key, phase in zip(keys, phases):
        merged[key] += phase.wt_pct
        shown.setdefault(key, phase.formula)
    total = sum(merged.values())
    if abs(total - 100.0) > SUM_TOL_WT_PCT:
        raise ValueError(f'amounts sum to {total / 100:.4f}, not 1')
    rows = [{'formula': shown[k], 'reduced_formula': k[0], 'space_group': k[1], 'wt_pct': round(w, 2),
             'required': w >= REQUIRED_WT_PCT} for k, w in sorted(merged.items())]
    if not any(r['required'] for r in rows):
        raise ValueError(f'no phase reaches the {REQUIRED_WT_PCT:g} wt% required threshold')
    return {'case_id': case_id, 'phases': rows, 'amount_basis': CORRECTION_BASIS, 'required_threshold_wt_pct': REQUIRED_WT_PCT}


def parse_bundle(raw: bytes) -> dict[str, Any]:
    """The producer's bundle, refused when it does not bind its own proposed label or does not
    show exactly the checks E1 to E9."""
    bundle = json.loads(raw)
    if not isinstance(bundle, dict) or bundle.get('schema') != BUNDLE_SCHEMA:
        raise ValueError(f'the evidence bundle is not {BUNDLE_SCHEMA}')
    label = bundle.get('proposed_sealed_label')
    if not isinstance(label, dict) or label.get('case_id') != bundle.get('case_id'):
        raise ValueError('the evidence bundle has no proposed label for its case')
    if label_sha256(label) != bundle.get('proposed_label_sha256'):
        raise ValueError('the proposed label disagrees with its hash')
    checks = bundle.get('checks')
    if not isinstance(checks, list) or sorted(c.get('id') for c in checks if isinstance(c, dict)) != list(CHECK_IDS) \
            or len(checks) != len(CHECK_IDS) or not all(isinstance(c.get('status'), str) for c in checks):
        raise ValueError('the evidence bundle must show checks E1 to E9 once each, with a status')
    details = next(c for c in checks if c['id'] == 'E8').get('details') or {}
    if details.get('proposed_sealed_label', label) != label or details.get('proposed_label_sha256', bundle['proposed_label_sha256']) != bundle['proposed_label_sha256']:
        raise ValueError('E8 shows another proposed label than the bundle')
    return bundle


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('the thermodynamics review holds a non-finite number')
    return value


def _refuse_constant(name: str) -> None:
    raise ValueError(f'the thermodynamics review holds {name}, not a finite number')


THERMO_SHAPE = {'temperature_k': (int, float, type(None)), 'generated_at': (str, type(None)), 'method': (dict,),
                'phases': (list,), 'hull': (dict, type(None)), 'reactions': (list,), 'provenance': (dict,)}


def parse_thermodynamics(raw: bytes, bundle: dict[str, Any], bundle_sha256: str) -> dict[str, Any]:
    """The supplemental review, refused unless it is finite JSON of the expected basic shape bound
    to this exact case, bundle and proposed label. Its numbers stay the deriver's; nothing here
    qualifies them scientifically."""
    try:
        found = json.loads(raw, parse_float=_finite, parse_constant=_refuse_constant)
    except RecursionError as exc:
        raise ValueError('the thermodynamics review is nested too deeply') from exc
    if not isinstance(found, dict) or found.get('schema') != THERMO_SCHEMA:
        raise ValueError(f'the thermodynamics review is not {THERMO_SCHEMA}')
    expected = {'case_id': bundle['case_id'], 'evidence_bundle_sha256': bundle_sha256,
                'proposed_label_sha256': bundle['proposed_label_sha256']}
    for key, value in expected.items():
        if found.get(key) != value:
            raise ValueError(f'the thermodynamics review names another {key}')
    for key, kinds in THERMO_SHAPE.items():
        if key in found and (not isinstance(found[key], kinds) or isinstance(found[key], bool)):
            raise ValueError(f'the thermodynamics review field {key} has the wrong shape')
    for key in ('phases', 'reactions'):
        if not all(isinstance(row, dict) for row in found.get(key, [])):
            raise ValueError(f'each thermodynamics review {key} row is an object')
    return found


def bind_scan(case_id: str, context_raw: bytes | None, files: dict[str, bytes], pattern_sha256: str) -> None:
    """The packet's context names this case and its scan file, whose bytes are the root's pattern."""
    if context_raw is None:
        raise ValueError(f'the packet has no {CONTEXT_NAME} naming its scan')
    context = json.loads(context_raw)
    if not isinstance(context, dict) or context.get('case_id') != case_id:
        raise ValueError('the packet context names another case')
    scan = context.get('pattern_file')
    if not isinstance(scan, str) or scan not in files:
        raise ValueError('the packet context names no scan file in the packet')
    if not (hashlib.sha256(files[scan]).hexdigest() == context.get('pattern_sha256') == pattern_sha256):
        raise ValueError('the packet scan is not the root case pattern')


# ----- packets ------------------------------------------------------------------------------


def _top(store: WorkbenchStore) -> Path:
    return store.root / 'case-review'


def _packet_bytes(store: WorkbenchStore, digest: str) -> CaseReviewPacket:
    path = _top(store) / 'packets' / f'{digest}.json'
    if not os.path.lexists(path):
        raise FileNotFoundError('case review packet not found')
    raw = _read_bytes(path)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise CustodyError('case review packet bytes disagree with their digest')
    return CaseReviewPacket.model_validate_json(raw)


def _current(store: WorkbenchStore, case_id: str) -> str | None:
    path = _top(store) / 'current' / f'{case_id}.json'
    if not os.path.lexists(path):
        return None
    found = json.loads(_read_bytes(path))
    if found.get('case_id') != case_id:
        raise CustodyError('a current packet mapping disagrees with its path')
    return found['packet']


def _evidence(store: WorkbenchStore, packet: CaseReviewPacket) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The frozen bundle and supplemental thermodynamics review (or None), both re-hashed and
    re-validated against the packet on read, and every bound file still present and intact."""
    for file in packet.files:
        if len(store.read_blob(BlobDigest(file.sha256))) != file.size_bytes:
            raise CustodyError('a packet file disagrees with its record')
    bundle = parse_bundle(store.read_blob(BlobDigest(packet.evidence_bundle_sha256)))
    if bundle['case_id'] != packet.case_id or bundle['proposed_label_sha256'] != packet.proposed_label_sha256:
        raise CustodyError('the packet disagrees with its evidence bundle')
    # The install's root binding, re-checked so a packet frozen by an earlier, looser install is refused.
    (_, root), = store._path(packet.root)
    if not isinstance(root, RootAttempt) or root.case.case_id != packet.case_id:
        raise CustodyError('the packet names another case than its root')
    by_name = {f.name: store.read_blob(BlobDigest(f.sha256)) for f in packet.files
               if f.name == CONTEXT_NAME or f.media_type == 'text/plain'}  # the context and the scans
    bind_scan(packet.case_id, by_name.get(CONTEXT_NAME), by_name, root.case.pattern.sha256)
    thermo = None
    if packet.thermodynamics_sha256 is not None:
        thermo = parse_thermodynamics(store.read_blob(BlobDigest(packet.thermodynamics_sha256)), bundle,
                                      packet.evidence_bundle_sha256)
    return bundle, thermo


def _owner(principal) -> None:
    if not is_admin_owner(principal):
        raise PermissionError('Case review requires the owner credential. It shows reference phases and is not blinded.')


EXPOSURE_REASON = 'Owner case review shows the source reference label and evidence bundle.'


def _expose(store: WorkbenchStore, principal, root: str) -> None:
    """Declare the owner exposed to this root's reference before anything of the packet is shown,
    unless the ledger already says so, so the owner's later attempts are stamped exposed."""
    if store._exposure.exposure(principal.principal_id, root) != 'exposed':
        LabelStore(store).declare_exposure(principal, principal.principal_id, root, EXPOSURE_REASON)


def _packet(store: WorkbenchStore, principal, digest: str) -> CaseReviewPacket:
    _owner(principal)
    packet = _packet_bytes(store, digest)
    _expose(store, principal, packet.root)
    return packet


def install_packet(store: WorkbenchStore, packet_dir: Path, root: str, fits: list[dict[str, Any]],
                   export_path: Path, *, reviewer: str = 'gabe') -> str:
    """Operator only, never a route: bind one producer packet folder to its imported root and fit
    attempts, make it its case's current packet and configure the export. Idempotent: the same
    folder and bindings return the same digest. Every directory is chosen by the operator."""
    packet_dir = Path(packet_dir)
    export_path = Path(export_path)
    if not export_path.is_absolute():
        raise ValueError('the export path must be absolute')
    blobs, files = {}, []
    for name in sorted(os.listdir(packet_dir)):
        if name.startswith('.'):
            continue
        media_type = NAMED_FILES.get(name) or SUFFIX_TYPES.get(Path(name).suffix.lower())
        if media_type is None:
            raise ValueError(f'{name} is not a file a review packet may carry')
        data = _read_bytes(packet_dir / name, MAX_BLOB_BYTES)  # refuses symlinks and special files
        sha = hashlib.sha256(data).hexdigest()
        blobs[sha] = data
        files.append(PacketFile(name=name, sha256=sha, size_bytes=len(data), media_type=media_type))
    bundle_sha = next((f.sha256 for f in files if f.name == BUNDLE_NAME), None)
    if bundle_sha is None:
        raise ValueError(f'the packet has no {BUNDLE_NAME}')
    bundle = parse_bundle(blobs[bundle_sha])
    bound = tuple(PacketFit.model_validate(f) for f in fits)
    root_path = store._path(root)
    if len(root_path) != 1 or not isinstance(root_path[0][1], RootAttempt):
        raise ValueError('the packet root must be a root attempt')
    case = root_path[0][1].case
    if case.case_id != bundle['case_id']:
        raise ValueError(f'the evidence bundle names {bundle["case_id"]}, the root case is {case.case_id}')
    by_name = {f.name: blobs[f.sha256] for f in files}
    bind_scan(case.case_id, by_name.get(CONTEXT_NAME), by_name, case.pattern.sha256)
    thermo_sha = next((f.sha256 for f in files if f.name == THERMO_NAME), None)
    if thermo_sha is not None:
        parse_thermodynamics(blobs[thermo_sha], bundle, bundle_sha)
    labels = LabelStore(store)
    for fit in bound:
        path = store._path(fit.attempt)
        if path[0][0] != root or len(path) < 2:
            raise ValueError(f'{fit.label} fit is not an attempt under the packet root')
        if fit.snapshot is not None:
            snap = labels._snapshot(fit.snapshot)
            if (snap.root, snap.origin) != (root, fit.attempt):
                raise ValueError(f'{fit.label} snapshot does not freeze that fit')
    packet = CaseReviewPacket(case_id=bundle['case_id'], root=root, fits=bound, evidence_bundle_sha256=bundle_sha,
                              proposed_label_sha256=bundle['proposed_label_sha256'], files=tuple(files),
                              thermodynamics_sha256=thermo_sha)
    raw = canonical_bytes(packet)
    digest = hashlib.sha256(raw).hexdigest()
    with _LOCK:
        store._put_blobs(blobs)
        path = _top(store) / 'packets' / f'{digest}.json'
        if not _publish_once(path, raw) and _read_bytes(path) != raw:
            raise CustodyError('a different packet already holds this digest')
        _atomic_write_bytes(_top(store) / 'current' / f'{packet.case_id}.json',
                            json.dumps({'case_id': packet.case_id, 'packet': digest}).encode())
        _atomic_write_bytes(_top(store) / 'config.json', canonical_bytes(ExportConfig(path=str(export_path), reviewer=reviewer)))
        write_export(store)
    return digest


def _fit_origins(store: WorkbenchStore, packet: CaseReviewPacket) -> tuple[PacketFit, ...]:
    """Validated native refits are review origins alongside the packet's original fits."""
    digest = hashlib.sha256(canonical_bytes(packet)).hexdigest()
    native = tuple(PacketFit(label='GSAS-II', attempt=point['attempt'])
                   for row in native_review.sessions(store, digest) for point in row['checkpoints']
                   if point['outcome'] == 'refined')
    return packet.fits + native


def _fit_of(store: WorkbenchStore, principal, packet: CaseReviewPacket, attempt: str) -> PacketFit | None:
    """A registered fit, or None for the principal's own completed refit descending from one on
    the packet root (the 'done' rows of /refits). Raises PermissionError for anything else, such
    as a phase edit node, a failed or withheld refit, or another principal's attempt."""
    origins = _fit_origins(store, packet)
    fit = next((f for f in origins if f.attempt == attempt), None)
    if fit is not None:
        return fit
    path = store.lineage(principal, attempt)
    registered = {f.attempt for f in origins}
    node = path[-1][1]
    action, outcome = getattr(node, 'action', None), getattr(node, 'outcome', None)
    result = getattr(outcome, 'result', None)
    completed = (getattr(outcome, 'status', None) == 'completed' and not getattr(outcome, 'contamination', None)
                 and result is not None and getattr(result, 'final', None) is not None)
    if path[0][0] != packet.root or getattr(getattr(node, 'actor', None), 'principal_id', None) != principal.principal_id \
            or getattr(action, 'verb', None) != 'refine' or not completed or not registered & {key for key, _ in path[:-1]}:
        raise PermissionError('the attempt is not a fit of this packet or your own completed refit of one')
    return None


# ----- decisions and export -----------------------------------------------------------------


def history(store: WorkbenchStore, digest: str) -> list[dict[str, Any]]:
    directory = _top(store) / 'decisions' / digest
    rows, seen, name = [], set(), 'first.json'
    while os.path.lexists(directory / name):
        raw = _read_bytes(directory / name)
        record = CaseReviewDecision.model_validate_json(raw)
        sha = hashlib.sha256(raw).hexdigest()
        if sha in seen or record.packet_sha256 != digest or record.supersedes != (rows[-1]['digest'] if rows else None) \
                or (record.sealed_label is not None and label_sha256(record.sealed_label) != record.label_sha256):
            raise CustodyError('invalid case review history')
        seen.add(sha)
        rows.append({'digest': sha, 'record': record.model_dump(mode='json')})
        name = f'after-{sha}.json'
    return rows


def _config(store: WorkbenchStore) -> ExportConfig | None:
    path = _top(store) / 'config.json'
    return ExportConfig.model_validate_json(_read_bytes(path)) if os.path.lexists(path) else None


def _export_row(row: dict[str, Any], reviewer: str, packet: CaseReviewPacket) -> dict[str, Any]:
    record = CaseReviewDecision.model_validate(row['record'])
    timing = row['record']['timing']
    return CaseReviewExport.model_validate({
        'case_id': record.case_id,
        'decision': record.decision,
        'corrected_phases': [{'formula': p.formula, 'space_group': p.space_group, 'wt_pct': p.wt_pct}
                             for p in record.corrected_phases] if record.corrected_phases else None,
        'reason': record.reason,
        'reviewer': reviewer,
        'started_at': timing['started_at_utc'],
        'ended_at': timing['ended_at_utc'],
        'active_seconds': record.timing.active_seconds,
        'record_id': row['digest'],
        'evidence_bundle_sha256': record.evidence_bundle_sha256,
        'proposed_label_sha256': record.proposed_label_sha256,
        'label_sha256': record.label_sha256,
        'evidence_acknowledgments': row['record']['evidence_acknowledgments'],
        'decided_by': record.decided_by,
        'decided_at': row['record']['created_at_utc'],
        'review_id': record.timing.review_id,
        'packet_sha256': record.packet_sha256,
        'thermodynamics_sha256': packet.thermodynamics_sha256,  # supplemental evidence shown, or null
        'reviewed_attempt': record.reviewed_attempt,
        'native_import_sha256': record.native_import_sha256,
        'native_session': record.native_session,
        'training_authorized': False,
        'execution_authorized': False,
    }).model_dump(mode='json')


def export_bytes(store: WorkbenchStore) -> bytes:
    """One line per case, sorted by case_id: the latest decision on the case's current packet.
    A case whose current packet has no decision has no line; older packets' decisions stay in
    the store's history."""
    config = _config(store)
    reviewer = config.reviewer if config else 'owner'
    directory = _top(store) / 'current'
    names = sorted(n for n in os.listdir(directory) if n.endswith('.json') and not n.startswith('.')) if os.path.isdir(directory) else []
    lines = []
    for name in names:
        digest = _current(store, name.removesuffix('.json'))
        rows = history(store, digest)
        if rows:
            row = _export_row(rows[-1], reviewer, _packet_bytes(store, digest))
            lines.append(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
    return ''.join(lines).encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_export(store: WorkbenchStore) -> dict[str, Any]:
    """Rewrite the configured export atomically. Refuses (ExportFailed) to replace a file whose
    bytes PhaseEval did not write, and reports any write failure the same way."""
    with _LOCK:
        config = _config(store)
        if config is None:
            raise ExportFailed('no export path is configured; the operator installs packets with one')
        data = export_bytes(store)
        target, ledger = Path(config.path), _top(store) / 'export-written.json'
        try:
            written = json.loads(_read_bytes(ledger)) if os.path.lexists(ledger) else {}
            found = None
            if os.path.lexists(target):
                found = _sha(_read_bytes(target, MAX_BLOB_BYTES))
                if found not in (_sha(data), *written.get(config.path, ())):
                    raise ExportFailed(f'{target} holds lines PhaseEval did not write; move it aside, then retry')
            # Both hashes stay allowed, so a crash between these two writes still permits the retry.
            _atomic_write_bytes(ledger, json.dumps(written | {config.path: [found, _sha(data)]}).encode())
            _atomic_write_bytes(target, data)
        except (OSError, CustodyError, ValueError) as exc:
            raise ExportFailed(f'export to {target} failed: {exc}') from exc
        return {'path': config.path, 'current': True, 'lines': data.count(b'\n'), 'sha256': _sha(data)}


def export_status(store: WorkbenchStore) -> dict[str, Any]:
    config = _config(store)
    if config is None:
        return {'path': None, 'current': False}
    target = Path(config.path)
    try:
        current = os.path.lexists(target) and _read_bytes(target, MAX_BLOB_BYTES) == export_bytes(store)
    except (OSError, CustodyError):
        current = False
    return {'path': config.path, 'current': current}


def _session(store: WorkbenchStore, principal, digest: str, timing: ReviewTiming):
    if timing.snapshot != digest:
        raise ValueError('review timing names another packet')
    return review_sessions.checkpoint(store.root, 'case_review', principal.principal_id, timing, store._clock())


def timed(store: WorkbenchStore, principal, timing: ReviewTiming, *, root: str) -> bool:
    """For attempts._timed: True after folding an owner's packet timing into its session, when
    the action's root is the packet's root; False when the timing names no case review packet or
    the caller is not the admin owner, so the rater path decides."""
    if not is_admin_owner(principal) or not os.path.lexists(_top(store) / 'packets' / f'{timing.snapshot}.json'):
        return False
    packet = _packet_bytes(store, timing.snapshot)
    if packet.root != root:
        raise ValueError('review timing names a packet of another pattern')
    _expose(store, principal, packet.root)  # before the action stamps its actor's exposure
    _session(store, principal, timing.snapshot, timing)
    return True


def decide(store: WorkbenchStore, principal, digest: str, body: DecisionRequest) -> tuple[dict[str, Any], dict[str, Any] | str]:
    """The saved row, and the export receipt or the export failure's message."""
    packet = _packet(store, principal, digest)
    bundle, _ = _evidence(store, packet)
    if _current(store, packet.case_id) != digest:
        raise StaleEvidence('A newer evidence bundle is installed for this case. Reload before deciding.')
    if (body.evidence_bundle_sha256, body.proposed_label_sha256) != (packet.evidence_bundle_sha256, packet.proposed_label_sha256):
        raise StaleEvidence('The evidence changed since this page loaded. Reload before deciding.')
    shown = {c['id']: c['status'] for c in bundle['checks']}
    for ack in body.evidence_acknowledgments:
        if ack.status != shown[ack.id]:
            raise StaleEvidence(f'{ack.id} now shows {shown[ack.id]!r}, not {ack.status!r}. Reload before deciding.')
    _fit_of(store, principal, packet, body.reviewed_attempt)
    if body.decision == 'accept':
        label = bundle['proposed_sealed_label']
    elif body.decision == 'correct':
        try:
            label = corrected_label(packet.case_id, body.corrected_phases)
        except ValueError as exc:
            raise InvalidCorrection(str(exc)) from exc
    else:
        label = None
    if body.label_sha256 != (label_sha256(label) if label is not None else None):
        raise StaleEvidence('The label this decision would seal differs from the one shown. Reload the preview.')
    if body.timing.snapshot != digest:
        raise ValueError('review timing names another packet')
    with _LOCK:
        rows = history(store, digest)
        content = body.model_dump(mode='json')
        for row in rows:
            if row['record']['submission_id'] == body.submission_id:
                # A replay repeats the frozen request exactly, timing included, and changes nothing.
                prior = {k: row['record'][k] for k in content}
                if row['record']['decided_by'] != principal.principal_id or prior != content:
                    raise IdempotencyConflictError('Submission ID already names another decision')
                return row, _export_result(store)
        if body.supersedes != (rows[-1]['digest'] if rows else None):
            raise IdempotencyConflictError('The decision changed. Reload before saving.')
        # Only a decision about to be saved grows the session; a refused one leaves it as it was.
        _session(store, principal, digest, body.timing)
        reviewed_path = {key for key, _ in store.lineage(principal, body.reviewed_attempt)}
        native_row = next((r for r in native_review.sessions(store, digest)
                           if any(c['attempt'] in reviewed_path for c in r['checkpoints'])), None)
        record = CaseReviewDecision(**body.model_dump(),
                                    native_import_sha256=native_row['sha256'] if native_row else None,
                                    native_session=native_row['session'] if native_row else None, packet_sha256=digest, case_id=packet.case_id, root=packet.root,
                                    sealed_label=label, decided_by=principal.principal_id, created_at_utc=store._clock())
        raw = canonical_bytes(record)
        name = f'after-{body.supersedes}.json' if body.supersedes else 'first.json'
        if not _publish_once(_top(store) / 'decisions' / digest / name, raw):
            raise IdempotencyConflictError('The decision changed. Reload before saving.')
        row = {'digest': hashlib.sha256(raw).hexdigest(), 'record': record.model_dump(mode='json')}
        return row, _export_result(store)


def _export_result(store: WorkbenchStore) -> dict[str, Any] | str:
    try:
        return write_export(store)
    except ExportFailed as exc:
        return str(exc)


# ----- routes -------------------------------------------------------------------------------


def _guard(function, /, *args):
    """call_workbench, with stale evidence and replay conflicts answered as 409."""
    try:
        return function(*args)
    except (StaleEvidence, IdempotencyConflictError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except InvalidCorrection as exc:
        raise HTTPException(422, str(exc)) from exc
    except ExportFailed as exc:
        raise HTTPException(503, str(exc)) from exc


def _queue_row(store: WorkbenchStore, principal, digest: str) -> dict[str, Any]:
    packet = _packet(store, principal, digest)  # the row shows the proposed label's phases
    bundle = parse_bundle(store.read_blob(BlobDigest(packet.evidence_bundle_sha256)))
    rows = history(store, digest)
    latest = rows[-1]['record'] if rows else None
    precursors = next(c for c in bundle['checks'] if c['id'] == 'E1').get('details', {}).get('precursors') or []
    return {'digest': digest, 'case_id': packet.case_id, 'kind': 'case_review',
            'decision': latest['decision'] if latest else None,
            'decided_at': latest['created_at_utc'] if latest else None,
            'record_id': rows[-1]['digest'] if rows else None,
            'precursors': [p['formula'] for p in precursors if isinstance(p, dict) and isinstance(p.get('formula'), str)],
            'phases': [p['formula'] for p in bundle['proposed_sealed_label'].get('phases', []) if isinstance(p, dict)],
            'evidence': [{'id': c['id'], 'status': c['status']} for c in bundle['checks']],
            'thermodynamics_sha256': packet.thermodynamics_sha256,
            'answered': True, 'method_verdict': None, 'outcome_signed': latest is not None,
            'residual_peaks': None, 'residual_max_pct': None}


@router.get('/queue')
def queue(store: Store, principal: Authenticated):
    """The current packet of every case, in case order. Older packets stay readable by digest."""
    call_workbench(_owner, principal)
    directory = _top(store) / 'current'
    names = sorted(n.removesuffix('.json') for n in os.listdir(directory)
                   if n.endswith('.json') and not n.startswith('.')) if os.path.isdir(directory) else []
    return {'items': [call_workbench(_queue_row, store, principal, call_workbench(_current, store, n)) for n in names],
            'export': call_workbench(export_status, store)}


@router.get('/{digest:hex64}/review')
def review(digest: str, store: Store, principal: Authenticated):
    """The default fit's payload in the workbench shape, with the packet's digest and review."""
    packet = call_workbench(_packet, store, principal, digest)
    bundle, thermo = call_workbench(_evidence, store, packet)
    payload = call_workbench(snapshot.attempt_payload, store, principal, packet.fits[0].attempt)
    current = call_workbench(_current, store, packet.case_id)
    native = call_workbench(native_review.sessions, store, digest)
    status = call_workbench(export_status, store)
    return payload | {'digest': digest, 'packet_review': {
        'kind': 'case_review', 'case_id': packet.case_id, 'root': packet.root,
        'evidence_bundle_sha256': packet.evidence_bundle_sha256, 'proposed_label_sha256': packet.proposed_label_sha256,
        'bundle': bundle, 'baseline': packet.fits[0].attempt,
        # Supplemental, apart from the producer: the bundle's own E2 status stays as shown.
        'thermodynamics': thermo, 'thermodynamics_sha256': packet.thermodynamics_sha256,
        'fits': [f.model_dump(mode='json') for f in packet.fits] + [
            {'label': f'Native {c["seq"] + 1} · {r["session"]["trace_id"][-6:]}', 'attempt': c['attempt'], 'snapshot': None}
            for r in native for c in r['checkpoints'] if c['outcome'] == 'refined'],
        'native_sessions': native,
        'files': [{'name': f.name, 'sha256': f.sha256, 'media_type': f.media_type, 'size_bytes': f.size_bytes} for f in packet.files],
        'history': call_workbench(history, store, digest),
        'current': current == digest, 'current_packet': current,
        'export_path': status['path'], 'export': status,
        'training_authorized': False, 'execution_authorized': False}}


class _FitOrigin:
    """page_routes.get_own_refits reads only the root and origin of the snapshot it is handed;
    this hands it one registered fit, so the packet's refit rows keep that route's shape."""

    def __init__(self, root: str, origin: str) -> None:
        self._found = SimpleNamespace(root=root, origin=origin)

    def snapshot(self, principal, digest):
        return self._found


@router.get('/{digest:hex64}/refits')
def refits(digest: str, store: Store, principal: Authenticated):
    packet = call_workbench(_packet, store, principal, digest)
    rows = []
    for fit in call_workbench(_fit_origins, store, packet):
        found = get_own_refits(digest, store, _FitOrigin(packet.root, fit.attempt), principal)['items']
        rows.extend(row | {'baseline': fit.label, 'baseline_attempt': fit.attempt} for row in found)
    return {'items': rows}


@router.get('/{digest:hex64}/fits/{attempt:hex64}')
def fit(digest: str, attempt: str, store: Store, principal: Authenticated):
    packet = call_workbench(_packet, store, principal, digest)
    found = call_workbench(_fit_of, store, principal, packet, attempt)
    payload = call_workbench(snapshot.attempt_payload, store, principal, attempt)
    return payload | {'packet_digest': digest, 'packet_fit': found.model_dump(mode='json') if found else None}


@router.get('/{digest:hex64}/files/{sha:hex64}')
def file(digest: str, sha: str, store: Store, principal: Authenticated):
    packet = call_workbench(_packet, store, principal, digest)
    candidates = list(packet.files)
    for row in call_workbench(native_review.sessions, store, digest):
        candidates.extend(PacketFile.model_validate(f) for f in row['files'])
        candidates.append(PacketFile(name='native-import.json', sha256=row['sha256'], size_bytes=0, media_type='application/json'))
    found = next((f for f in candidates if f.sha256 == sha), None)
    if found is None:
        raise HTTPException(404, 'File is not part of this review packet')
    data = call_workbench(store.read_blob, BlobDigest(sha))
    return Response(data, media_type=found.media_type, headers={
        'Content-Disposition': f'attachment; filename="{found.name}"', 'X-Content-Type-Options': 'nosniff'})


@router.post('/{digest:hex64}/review-session')
def checkpoint_session(digest: str, timing: ReviewTiming, store: Store, principal: Authenticated):
    """The owner's timing checkpoint for this packet, separate from every decision."""
    call_workbench(_packet, store, principal, digest)
    return call_workbench(_session, store, principal, digest, timing).model_dump(mode='json')


@router.get('/{digest:hex64}/review-session')
def own_sessions(digest: str, store: Store, principal: Authenticated):
    call_workbench(_packet, store, principal, digest)
    found = call_workbench(review_sessions.sessions, store.root, 'case_review', principal.principal_id)
    return [s.model_dump(mode='json') for s in found if s.timing.snapshot == digest]


@router.post('/{digest:hex64}/preview-label')
def preview(digest: str, body: PreviewRequest, store: Store, principal: Authenticated):
    """The exact label a correction with these phases seals, and its hash."""
    packet = call_workbench(_packet, store, principal, digest)
    try:
        label = corrected_label(packet.case_id, body.corrected_phases)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {'label': label, 'label_sha256': label_sha256(label),
            'corrected_phases': [{'formula': p.formula, 'space_group': p.space_group, 'wt_pct': p.wt_pct} for p in body.corrected_phases]}


@router.post('/{digest:hex64}/decision', status_code=201)
def decision(digest: str, body: DecisionRequest, store: Store, principal: Authenticated):
    """201 with the saved row and the export receipt. A saved decision whose export failed is 503
    naming the record: retry with the same body (or POST /export) once the cause is fixed."""
    row, export = call_workbench(_guard, decide, store, principal, digest, body)
    if isinstance(export, str):
        raise HTTPException(503, {'message': f'Decision saved as {row["digest"]}, but the export failed: {export}',
                                  'record_id': row['digest'], 'saved': True, 'exported': False})
    return row | {'export': export}


@router.post('/export')
def retry_export(store: Store, principal: Authenticated):
    call_workbench(_owner, principal)
    return call_workbench(_guard, write_export, store)


@router.get('/decisions.jsonl')
def decisions(store: Store, principal: Authenticated):
    call_workbench(_owner, principal)
    return Response(call_workbench(export_bytes, store), media_type='application/x-ndjson',
                    headers={'Content-Disposition': 'attachment; filename="review-decisions.jsonl"'})
