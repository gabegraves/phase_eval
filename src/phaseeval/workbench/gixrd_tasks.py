"""Staged GIXRD decision tasks: small questions cut from one film analysis, each with a
deterministic pass or fail check against an answer key the owner has accepted.

Stages, and the answer each takes:

- candidate_set: which library structures are candidates for the film. Answer: a set of structure
  ids, no larger than the task allows. Pass: the set holds every structure of the accepted key.
- phase_decision: which library structures the film is, or "cannot decide". Answer: a set of
  structure ids, or cannot_decide. Pass: the answer equals one accepted alternative.
- discriminating_line: one reflection whose presence or absence separates the film phase from a
  rival candidate. Answer: structure id, hkl, present or absent. Pass: one accepted alternative.
- process_outcome: whether the stated target phase is present. Answer: yes, no or cannot_assess.
- film_decision: phase identification and intended-phase outcome with separate evidence checks.

Who does what:

- Every route is owner only. A task, a key or a decision never reaches an agent or a rater.
- A key is a proposal until the owner accepts it. A proposal can come from a depositor statement,
  from software output or from an expert analysis, and it says which. The latest accepted key grades previews. New runs freeze their key before execution. A proposed or rejected key grades nothing: the answer is "ungraded".
- The task text is what a solver is told about the sample. It is written without the answer, and
  a key whose accepted structures are named in the task text is refused.
- Nothing here runs a model, is a reward, grants data use or starts an evaluation or training job.
  Blinded solver runs use gixrd_task_runs.py.

Store layout, every file published once:

    gixrd/tasks/<m>/<task_id>.json                         Task
    gixrd/task-keys/<m>/<task_id>/<key_id>.json            AnswerKey
    gixrd/task-decisions/<m>/<task_id>/<decision_id>.json  KeyDecision
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Path
from pydantic import AwareDatetime, Field, model_validator

from phaseeval import gixrd_structures as structures
from phaseeval.api.routes.attempts import Authenticated, Store

from . import gixrd_review as review
from .model import Digest, OptionalTiming, Record, SafeID, canonical_bytes
from .store import _publish_once, _read_bytes

router = APIRouter(tags=['gixrd tasks'])
API = review.API
Text = Annotated[str, Field(min_length=1, max_length=4000)]
StructureId = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')]
Stage = Literal['candidate_set', 'phase_decision', 'discriminating_line', 'process_outcome', 'film_decision']
KIND = {'candidate_set': 'structures', 'phase_decision': 'structures', 'discriminating_line': 'line', 'process_outcome': 'choice', 'film_decision': 'film'}
SCOPE = ('Decision tasks and answer keys. A key grades only after the owner accepts it. Not an evaluation, a reward or a '
         'training record, and no data use is granted.')


class StructuresAnswer(Record):
    kind: Literal['structures'] = 'structures'
    structures: tuple[StructureId, ...] = Field(default=(), max_length=20)
    cannot_decide: bool = False

    @model_validator(mode='after')
    def one_or_the_other(self):
        if len(set(self.structures)) != len(self.structures):
            raise ValueError('A structure is listed twice')
        if self.cannot_decide == bool(self.structures):
            raise ValueError('Name at least one structure, or set cannot_decide and name none')
        return self


class LineAnswer(Record):
    kind: Literal['line'] = 'line'
    structure: StructureId
    hkl: Annotated[str, Field(pattern=r'^-?\d+( -?\d+){2,3}$')]  # "1 0 4", or four-index "1 0 -1 4"
    observation: Literal['present', 'absent']


class ChoiceAnswer(Record):
    kind: Literal['choice'] = 'choice'
    choice: Literal['yes', 'no', 'cannot_assess']


class FilmAnswer(Record):
    kind: Literal['film'] = 'film'
    phase_identification: StructuresAnswer
    process_outcome: ChoiceAnswer


Answer = Annotated[StructuresAnswer | LineAnswer | ChoiceAnswer | FilmAnswer, Field(discriminator='kind')]


class FilmContext(Record):
    """Explicit input facts. Null means not supplied."""
    chemistry: Text | None
    intended_process_target: Text | None
    substrate_material: Text | None
    substrate_orientation: Text | None


class ReviewProvenance(Record):
    """Review-only source information. No field enters the actor prompt or tools."""
    source_license: Text | None
    study: Text | None
    exposure_history: tuple[Text, ...] | None
    task_version: SafeID
    source_packet_sha256: Digest | None



class EvidenceRequirement(Record):
    criterion_id: SafeID
    decision: Literal['phase', 'process']
    tool: Literal['get_measurement', 'read_profile', 'search_structures', 'analyze', 'compare']
    description: Text


class EvidenceRule(Record):
    criterion_id: SafeID
    observation_sha256: tuple[Digest, ...] = Field(min_length=1, max_length=50)
    contradicted_observation_sha256: tuple[Digest, ...] = Field(default=(), max_length=50, exclude_if=lambda v: not v)
    basis: Text

    @model_validator(mode='after')
    def disjoint(self):
        if set(self.observation_sha256) & set(self.contradicted_observation_sha256):
            raise ValueError('The same evidence cannot support and contradict a criterion')
        return self


class TaskRequest(Record):
    stage: Stage
    title: Annotated[str, Field(min_length=1, max_length=200)]
    question: Text
    context: Text  # what the solver is told about the sample, written without the answer
    max_candidates: Annotated[int, Field(ge=1, le=20)] | None = None  # candidate_set only: the largest set a solver may return

    evidence_requirements: tuple[EvidenceRequirement, ...] = Field(default=(), exclude_if=lambda v: not v)

    film_context: FilmContext | None = Field(default=None, exclude_if=lambda v: v is None)
    review_provenance: ReviewProvenance | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode='after')
    def bounded(self):
        if (self.stage == 'candidate_set') != (self.max_candidates is not None):
            raise ValueError('max_candidates belongs to a candidate_set task, and every candidate_set task has one')
        ids = [r.criterion_id for r in self.evidence_requirements]
        if len(set(ids)) != len(ids):
            raise ValueError('Evidence criterion ids must be unique')
        if self.stage != 'film_decision' and ids:
            raise ValueError('Evidence requirements belong to film_decision only')
        if self.stage == 'film_decision':
            if self.film_context is None or self.review_provenance is None:
                raise ValueError('A film_decision needs explicit film_context and review_provenance')
        elif self.film_context is not None or self.review_provenance is not None:
            raise ValueError('film_context and review_provenance belong to film_decision only')
        return self


class Task(TaskRequest):
    schema_version: Literal['gixrd-task.v1', 'gixrd-task.v2'] = 'gixrd-task.v1'
    measurement: Digest
    task_id: SafeID
    answer_kind: Literal['structures', 'line', 'choice', 'film']
    written_by: SafeID
    created_at_utc: AwareDatetime

    @model_validator(mode='after')
    def contract(self):
        if self.answer_kind != KIND[self.stage]:
            raise ValueError('answer_kind must match the task stage')
        if (self.stage == 'film_decision') != (self.schema_version == 'gixrd-task.v2'):
            raise ValueError('Combined film tasks use gixrd-task.v2. Staged tasks use gixrd-task.v1.')
        return self


class KeyRequest(Record):
    """accepted: the alternatives that pass. For a candidate_set task it is one answer, whose
    structures a passing set must all hold."""
    accepted: tuple[Answer, ...] = Field(min_length=1, max_length=50)
    evidence_rules: tuple[EvidenceRule, ...] = Field(default=(), exclude_if=lambda v: not v)
    reward_policy: Literal['unadopted', 'synthetic_fixture'] = Field(default='unadopted', exclude_if=lambda v: v == 'unadopted')
    basis: Text  # where the key comes from: depositor statement, software output, expert analysis


class AnswerKey(KeyRequest):
    schema_version: Literal['gixrd-task-key.v1', 'gixrd-task-key.v2'] = 'gixrd-task-key.v1'
    measurement: Digest
    task_id: SafeID
    task_sha256: Digest  # the exact task this key answers
    key_id: SafeID
    proposed_by: SafeID
    created_at_utc: AwareDatetime
    expert_accepted: Literal[False] = False  # a key record is a proposal; acceptance is a KeyDecision


class DecisionRequest(Record):
    key: Digest
    decision: Literal['accept', 'reject']
    reason: Text
    timing: OptionalTiming  # the owner's review time on this measurement, as on a judgment


class KeyDecision(DecisionRequest):
    schema_version: Literal['gixrd-task-key-decision.v1'] = 'gixrd-task-key-decision.v1'
    measurement: Digest
    task_id: SafeID
    decision_id: SafeID
    decided_by: SafeID
    created_at_utc: AwareDatetime
    data_use: Literal['none granted'] = 'none granted'
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False


class GradeRequest(Record):
    answer: Answer


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _dir(store, *parts):
    return review._dir(store, *parts)


def _records(directory, model) -> list[tuple[str, object]]:
    """(sha256, record) of every published record in a folder, oldest first."""
    found = []
    for name in sorted(os.listdir(directory)) if directory.is_dir() else ():
        if name.endswith('.json') and not name.startswith('.'):
            raw = _read_bytes(directory / name)
            found.append((_sha(raw), model.model_validate_json(raw)))
    return sorted(found, key=lambda item: item[1].created_at_utc)


def _once(path, record, same) -> tuple[object, bool]:
    """Publish a record under its id. The same id with the same content returns the stored record;
    other content under a used id is refused."""
    with review._LOCK:
        if os.path.lexists(path):
            saved = type(record).model_validate_json(_read_bytes(path))
            if same(saved) != same(record):
                raise FileExistsError(f'{path.stem} already names different content. Choose another id.')
            return saved, True
        path.parent.mkdir(parents=True, exist_ok=True)
        _publish_once(path, canonical_bytes(record))
    return record, False


def task(store, m: str, task_id: str) -> tuple[Task, str]:
    path = _dir(store, 'tasks', m, f'{task_id}.json')
    if not os.path.lexists(path):
        raise LookupError('No task with this id on this measurement')
    raw = _read_bytes(path)
    return Task.model_validate_json(raw), _sha(raw)


def write_task(store, author: str, m: str, task_id: str, request: TaskRequest) -> dict:
    review.measurement(store, m, verify=False)
    record = Task(**request.model_dump(), schema_version='gixrd-task.v2' if request.stage == 'film_decision' else 'gixrd-task.v1',
                  measurement=m, task_id=task_id, answer_kind=KIND[request.stage], written_by=author, created_at_utc=store._clock())
    saved, replayed = _once(_dir(store, 'tasks', m, f'{task_id}.json'), record, lambda t: t.model_dump(include=set(TaskRequest.model_fields)))
    return {'task': saved.model_dump(mode='json'), 'replayed': replayed}


def _named(text: str) -> set[str]:
    """Words of a structure name that identify it: formula-like words such as ZnFe2O4, compared without punctuation."""
    return {re.sub(r'[^a-z0-9]', '', w.lower()) for w in text.split() if any(c.isdigit() for c in w) and any(c.isalpha() for c in w) and len(w) >= 3}


def _leak(found: Task, accepted) -> str | None:
    """The accepted structure the task text names, if any: its id, its whole library name or a
    formula-like word of that name. A guard against an obvious leak, not a proof that none exists."""
    if found.stage not in ('candidate_set', 'phase_decision'):
        return None
    text = f'{found.title} {found.question} {found.context}'.lower()
    squeezed = re.sub(r'[^a-z0-9]', '', text)
    library = structures.configured()
    for answer in accepted:
        for sid in answer.structures:
            name = library.entries[sid].name if library and sid in library.entries else ''
            # The id and the name count as whole words: "bas" is not in "based".
            whole = any(re.search(rf'(?<![a-z0-9]){re.escape(w.lower())}(?![a-z0-9])', text) for w in (sid, name) if w)
            if whole or any(w in squeezed for w in _named(name)):
                return sid
    return None


def propose_key(store, author: str, m: str, task_id: str, key_id: str, request: KeyRequest) -> dict:
    found, task_sha = task(store, m, task_id)
    if found.stage == 'film_decision':
        required = {r.criterion_id for r in found.evidence_requirements}
        rules = [r.criterion_id for r in request.evidence_rules]
        if len(set(rules)) != len(rules) or set(rules) != required:
            raise ValueError('Key evidence rules must match the task-declared criteria exactly')
        if request.reward_policy == 'synthetic_fixture' and found.review_provenance.source_license != 'Synthetic fixture':
            raise ValueError('Synthetic reward requires an explicitly synthetic fixture task')
    elif request.evidence_rules or request.reward_policy != 'unadopted':
        raise ValueError('Evidence rules and reward policy belong to film_decision only')
    for answer in request.accepted:
        if answer.kind != found.answer_kind:
            raise ValueError(f'A {found.stage} task takes {found.answer_kind} answers, not {answer.kind}')
    if found.stage == 'candidate_set':
        only = request.accepted
        if len(only) != 1 or only[0].cannot_decide or len(only[0].structures) > found.max_candidates:
            raise ValueError('A candidate_set key is one set of structures, no larger than the task allows')
    named = _leak(found, request.accepted)
    if named:
        raise ValueError(f'The task text names the accepted structure {named}. Rewrite the task before keying it.')
    record = AnswerKey(**request.model_dump(), schema_version='gixrd-task-key.v2' if found.stage == 'film_decision' else 'gixrd-task-key.v1', measurement=m, task_id=task_id, task_sha256=task_sha, key_id=key_id, proposed_by=author,
                       created_at_utc=store._clock())
    saved, replayed = _once(_dir(store, 'task-keys', m, task_id, f'{key_id}.json'), record,
                            lambda k: k.model_dump(include=set(KeyRequest.model_fields) | {'task_sha256'}))
    return {'key': _sha(canonical_bytes(saved)), 'record': saved.model_dump(mode='json'), 'replayed': replayed}


def keys(store, m: str, task_id: str) -> list[tuple[str, AnswerKey]]:
    return _records(_dir(store, 'task-keys', m, task_id), AnswerKey)


def decisions(store, m: str, task_id: str) -> list[tuple[str, KeyDecision]]:
    return _records(_dir(store, 'task-decisions', m, task_id), KeyDecision)


def decide(store, principal, m: str, task_id: str, decision_id: str, request: DecisionRequest) -> dict:
    """The owner accepts or rejects one proposed key. The latest decision of the task governs."""
    review._owner(principal)
    found, task_sha = task(store, m, task_id)
    key = dict(keys(store, m, task_id)).get(request.key)
    if key is None or key.task_sha256 != task_sha:
        raise LookupError('No proposed key with this digest answers this task')
    review._timed(store, principal, m, request.timing)
    record = KeyDecision(**request.model_dump(), measurement=m, task_id=task_id, decision_id=decision_id, decided_by=principal.principal_id,
                         created_at_utc=store._clock())
    saved, replayed = _once(_dir(store, 'task-decisions', m, task_id, f'{decision_id}.json'), record,
                            lambda d: d.model_dump(include=set(DecisionRequest.model_fields) - {'timing'}))  # a retry can carry newer timing
    return {'decision': saved.model_dump(mode='json'), 'replayed': replayed}


def accepted_key(store, m: str, task_id: str) -> tuple[str, AnswerKey] | None:
    """The key of the latest decision when that decision accepts, else None."""
    made = decisions(store, m, task_id)
    if not made or made[-1][1].decision != 'accept':
        return None
    digest = made[-1][1].key
    return digest, dict(keys(store, m, task_id))[digest]


def _hkl(text: str) -> tuple[int, ...]:
    """Miller indexes as three numbers: a four-index hexagonal form drops its third index."""
    n = tuple(int(v) for v in text.split())
    return (n[0], n[1], n[3]) if len(n) == 4 else n


def check(found: Task, key: AnswerKey, answer) -> bool:
    """Whether the answer passes the key. Deterministic; no model, no tolerance, no partial credit."""
    if answer.kind != found.answer_kind:
        raise ValueError(f'A {found.stage} task takes {found.answer_kind} answers, not {answer.kind}')
    if found.stage == 'film_decision':
        return any(a.phase_identification.cannot_decide == answer.phase_identification.cannot_decide
                   and set(a.phase_identification.structures) == set(answer.phase_identification.structures)
                   and a.process_outcome.choice == answer.process_outcome.choice for a in key.accepted)
    if found.stage == 'candidate_set':
        return (not answer.cannot_decide and len(answer.structures) <= found.max_candidates
                and set(key.accepted[0].structures) <= set(answer.structures))
    if found.stage == 'phase_decision':
        return any(a.cannot_decide == answer.cannot_decide and set(a.structures) == set(answer.structures) for a in key.accepted)
    if found.stage == 'discriminating_line':
        return any((a.structure, _hkl(a.hkl), a.observation) == (answer.structure, _hkl(answer.hkl), answer.observation) for a in key.accepted)
    return any(a.choice == answer.choice for a in key.accepted)


def grade(store, principal, m: str, task_id: str, request: GradeRequest) -> dict:
    review._owner(principal)
    found, _ = task(store, m, task_id)
    if found.stage == 'film_decision':
        if request.answer.kind != found.answer_kind:
            raise ValueError(f'A {found.stage} task takes {found.answer_kind} answers, not {request.answer.kind}')
        from . import gixrd_grading as grading
        contract = grading.freeze(store, m, task_id)
        run = {'status': 'completed', 'ending': 'submitted', 'submission': {'answer': request.answer.model_dump(mode='json')}, 'steps': []}
        return grading.evaluate(contract, run) | {'grade_kind': 'answer_preview', 'result': 'ungraded', 'reward': None,
                                                  'grading_eligibility': 'answer_preview', 'workflow_completion': None,
                                                  'operational_status': 'not_executed', 'ending': None, 'decision_values': [None, None],
                                                  'reason': 'Answer comparison only. No trajectory or workflow was executed.'}
    current = accepted_key(store, m, task_id)
    if current is None:
        if request.answer.kind != found.answer_kind:
            raise ValueError(f'A {found.stage} task takes {found.answer_kind} answers, not {request.answer.kind}')
        return {'result': 'ungraded', 'key': None, 'reason': 'No key of this task is accepted. A proposed key grades nothing.'}
    return {'result': 'pass' if check(found, current[1], request.answer) else 'fail', 'key': current[0], 'reason': None}


def listing(store, principal, m: str) -> dict:
    """Every task of a measurement with its proposed keys, the decisions and the key that grades now."""
    review._owner(principal)
    review.measurement(store, m, verify=False)
    directory = _dir(store, 'tasks', m)
    rows, names = [], {}
    library = structures.configured()
    for _, found in _records(directory, Task):
        proposed, made = keys(store, m, found.task_id), decisions(store, m, found.task_id)
        current = accepted_key(store, m, found.task_id)
        for _, key in proposed:
            for a in key.accepted:
                for sid in ((a.structure,) if a.kind == 'line' else a.structures if a.kind == 'structures' else ()):
                    if library and sid in library.entries:
                        names[sid] = library.entries[sid].name
        last = made[-1][1] if made else None
        rows.append({'task': found.model_dump(mode='json'),
                     'keys': [{'key': digest, 'record': key.model_dump(mode='json')} for digest, key in proposed],
                     'decisions': [d.model_dump(mode='json') for _, d in made],
                     'accepted_key': current[0] if current else None,
                     'status': 'accepted' if current else 'rejected' if last else 'proposed' if proposed else 'no_key'})
    order = list(KIND)
    return {'items': sorted(rows, key=lambda r: (order.index(r['task']['stage']), r['task']['task_id'])), 'structure_names': names, 'scope': SCOPE}


TaskId = Annotated[str, Path(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]


@router.get(API + '/{digest:hex64}/tasks')
def list_tasks(digest: str, store: Store, principal: Authenticated):
    return review._call(listing, store, principal, digest)


@router.post(API + '/{digest:hex64}/tasks/{task_id}', status_code=201)
def create_task(digest: str, task_id: TaskId, body: TaskRequest, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return review._call(write_task, store, principal.principal_id, digest, task_id, body)


@router.post(API + '/{digest:hex64}/tasks/{task_id}/keys/{key_id}', status_code=201)
def create_key(digest: str, task_id: TaskId, key_id: TaskId, body: KeyRequest, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return review._call(propose_key, store, principal.principal_id, digest, task_id, key_id, body)


@router.post(API + '/{digest:hex64}/tasks/{task_id}/decisions/{decision_id}', status_code=201)
def create_decision(digest: str, task_id: TaskId, decision_id: TaskId, body: DecisionRequest, store: Store, principal: Authenticated):
    return review._call(decide, store, principal, digest, task_id, decision_id, body)


@router.post(API + '/{digest:hex64}/tasks/{task_id}/grade')
def grade_answer(digest: str, task_id: TaskId, body: GradeRequest, store: Store, principal: Authenticated):
    return review._call(grade, store, principal, digest, task_id, body)
