"""Blinded local-model runs on GIXRD decision tasks (gixrd_tasks.py).

A task run asks the local model one decision task of one measurement. It uses the execution loop,
budgets, stop and run record of gixrd_agent.py, with its own tools and instructions.

The model receives the task text and its explicit film_context facts, when supplied.

- get_measurement returns the geometry, the X-ray lines, the axis ranges, the default settings and
  the scope. It leaves out the specimen label and source, the measurement question, the substrate
  record, the public source context, file metadata and the supplied reference ids. Those can name
  the phase.
- No tool returns the measurement's supplied reference positions. analyze takes library structures
  the model chose, or the parent of an attempt of this run. An analysis that would fall back to
  the supplied references is refused.
- The run receives one task. It never reads another task, a key, a decision or a grade.

submit takes the answer of the task's kind and ends the run. The answer is stored with the run.
New runs freeze the task, accepted key, decision, and grader before execution.
The terminal save publishes an immutable original receipt. Explicit regrades create separate receipts.
Historical runs have no original grade identity. A read never grades them.

Every route is owner only. Records live in gixrd/task-runs/<m>/, apart from analysis runs, so the
review queue, routing, judge calibration and exports never read them. A task run is a development
run. It is not an evaluation, a reward or a training record, and it grants no data use.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import ConfigDict, Field, model_validator

from phaseeval import gixrd as g
from phaseeval.api.routes.attempts import Authenticated, Store

from . import gixrd_agent as agent
from . import gixrd_review as review
from . import gixrd_tasks as tasks
from . import gixrd_grading as grading
from .model import Digest, OptionalTiming, Record, SafeID

router = APIRouter(tags=['gixrd task runs'])
API = review.API
HARNESS, HARNESS_VERSION = 'phaseeval.gixrd_task_runs', '3'
SCOPE = ('Development runs of the local model on decision tasks. Not an evaluation, a reward or a training record. '
         'A grade exists only against a key the owner accepted, and it grants no data use.')
READS = ('The task text: title, context and question, plus explicit film_context when supplied', 'This measurement: geometry, X-ray lines, axis ranges and default settings',
         'The native profile rows', 'The server structure library', 'The analysis attempts of this run only')
NEVER_READS = ('The specimen label and source, the measurement question, the substrate record and the public source context',
               'The supplied reference positions of the measurement', 'File names and file metadata',
               'Other tasks, answer keys, key decisions and grades', 'Expert attempts, judgments and review timing',
               'Other runs', 'The endpoint, server paths and credentials')
FORMATS = {
    'film_decision': 'answer: {"kind": "film", "phase_identification": {"kind": "structures", "structures": [library ids]}, '
                     '"process_outcome": {"kind": "choice", "choice": "yes", "no" or "cannot_assess"}}. '
                     'For an undecided phase use {"kind": "structures", "cannot_decide": true}. '
                     'Both decisions concern this same film and measurement. The process outcome asks whether processing produced the intended phase. '
                     'An intended target is an input, not an observed phase. If no target is supplied, use cannot_assess.',
    'candidate_set': 'answer: {"kind": "structures", "structures": [library ids]}, with at most %d ids.',
    'phase_decision': 'answer: {"kind": "structures", "structures": [library ids]}, or {"kind": "structures", "cannot_decide": true} '
                      'when the evidence does not decide.',
    'discriminating_line': 'answer: {"kind": "line", "structure": library id, "hkl": "h k l", "observation": "present" or "absent"}.',
    'process_outcome': 'answer: {"kind": "choice", "choice": "yes", "no" or "cannot_assess"}.',
}


class BlindAnalysis(Record):
    """gixrd_agent.AgentAnalysis without free references: the references are library structures the
    model chose, or those of a parent attempt of this run. The schema the model receives states that rule."""
    model_config = ConfigDict(json_schema_extra={'anyOf': [{'required': ['library']}, {'required': ['parent']}]})
    parent: Digest | None = None
    settings: g.Settings | None = None
    library: review.LibraryReferences | None = None
    rationale: Annotated[str, Field(min_length=1, max_length=2000)] | None = None

    @model_validator(mode='after')
    def references_come_from_the_model(self):
        if self.parent is None and self.library is None:
            raise ValueError('This task supplies no reference positions. Give library.structures from search_structures, or the parent of an attempt of this run')
        return self


class EvidenceCitation(Record):
    criterion_id: SafeID
    tool_call_id: Annotated[str, Field(min_length=1, max_length=200)]


class TaskSubmission(Record):
    answer: tasks.Answer
    reason: Annotated[str, Field(min_length=1, max_length=4000)]  # the evidence the answer rests on
    evidence: tuple[EvidenceCitation, ...] = Field(default=(), max_length=50, exclude_if=lambda v: not v)
    attempt: Digest | None = None  # the attempt of this run the answer rests on, when one exists


def _context(store, found_agent, m, args, run, call):
    found, profile, _ = review.measurement(store, m)
    q = g.q_axis(profile, found.wavelength_angstrom)
    return {'geometry': found.geometry.model_dump(mode='json') if found.geometry else None, 'axis': found.axis, 'wavelength_angstrom': found.wavelength_angstrom,
            'spectrum': found.spectrum.model_dump(mode='json') if found.spectrum else None, 'intensity_unit': found.intensity_unit,
            'points': found.points, 'x_range': list(found.x_range), 'q_range_inv_angstrom': [float(q[0]), float(q[-1])],
            'default_settings': g.default_settings(found, profile).model_dump(mode='json'), 'scope': list(g.SCOPE),
            'note': 'The sample is described by the task only. No reference positions are supplied.'}, None


def _analyze(store, found_agent, m, args: BlindAnalysis, run, call):
    return agent._analyze(store, found_agent, m, agent.AgentAnalysis(**args.model_dump()), run, call)


def _submit(store, found_agent, m, args: TaskSubmission, run, call):
    found, _ = tasks.task(store, m, run['decision_task']['task_id'])
    if args.answer.kind != found.answer_kind:
        raise ValueError(f'This task takes a {found.answer_kind} answer, not {args.answer.kind}')
    if args.attempt is not None:
        review.attempt(store, found_agent, m, args.attempt)  # an attempt of this run, or the call is refused
    run['submission'] = args.model_dump(mode='json') | {
        'kind': 'task_answer', 'tool_call_id': call['tool_call_id'], 'submitted_at_utc': agent._now(),
        'review': 'The owner reads an immutable grade against the frozen accepted key.'}
    return {'submitted': True, 'note': 'The run has ended. This run does not show whether the answer passes.'}, args.attempt


TOOLS = {
    'get_measurement': (agent.NoArguments, 'The measurement without its label: geometry, X-ray lines, axis, the exact x and q ranges, '
                        'the default analysis settings and the scope of the analysis.'),
    'read_profile': (agent.ProfileRead, f'Native profile rows [row, x, q, intensity]. x is in the file axis (2θ in degrees, or q in Å⁻¹); '
                     f'q is in Å⁻¹ from Kα1. Select with inclusive x_min and x_max, then page with start and limit '
                     f'(at most {agent.PROFILE_ROWS} rows). start counts within the selection, from 0. Continue with next_start.'),
    'search_structures': agent.TOOLS['search_structures'],
    'analyze': (BlindAnalysis, 'Run the PhaseEval GIXRD analysis and store it as a new attempt of this run. '
                'library.structures is a list of {id, role} from search_structures, role film_candidate or substrate. Their powder lines are '
                'calculated for this measurement with relative intensities; lines below min_relative_intensity percent are left out. '
                'Without library, parent must be an attempt of this run, and its references are used. Omitted settings come from parent, else the defaults. '
                'Returns the attempt id, peaks, reference matches and resolved values. coverage is the share of the analyzed region within the '
                'match tolerance of any reference position: near 1, a match is weak evidence. strong_lines counts the strong calculated lines '
                'that are matched, absent (no signal above the detection limit) or not assessable.'),
    'compare': agent.TOOLS['compare'],
    'submit': (TaskSubmission, 'Submit the answer to the task. This ends the run. answer has the form the task states. reason cites the evidence: '
               'attempt ids, peak indexes, strong-line counts. attempt, when given, is the attempt of this run the answer rests on. '
               'An answer of another kind is refused and can be corrected. The run does not show whether the answer passes.'),
}
HANDLERS = {'get_measurement': _context, 'read_profile': agent._profile, 'search_structures': agent._structures, 'analyze': _analyze,
            'compare': agent._compare, 'submit': _submit}
MODE = agent.Mode('decision_task', 'task-runs', HARNESS, HARNESS_VERSION, Path(__file__), TOOLS, HANDLERS, READS, NEVER_READS,
                  'Submit your answer to the task.', 'The model submitted an answer. It is graded only against a key the owner accepted.', terminal=grading.terminal)
agent.MODES[MODE.kind] = MODE


def system_prompt(budget: agent.Budget) -> str:
    return '\n'.join((
        'You answer one question about a grazing-incidence X-ray diffraction (GIXRD) profile of a thin film in PhaseEval.',
        'Work only through the tools. The task text and explicit film inputs are all you are told about the sample. The measurement has no label, and no reference positions are supplied.',
        'search_structures lists candidate phases by element. analyze takes them as library references, with calculated intensities, coverage and absent strong lines.',
        'Read the native profile and run the analyses the question needs. Then call submit once with your answer. Submission ends the run.',
        'Scope of the analysis:',
        *(f'- {line}' for line in g.SCOPE),
        'Rules for the answer:',
        '- A reference position within the tolerance supports a hypothesis. It does not identify a phase.',
        '- High coverage makes matches weak evidence. Missing powder lines do not prove phase absence in a textured film.',
        '- When the evidence does not decide, answer so. Do not guess.',
        f'You have at most {budget.max_turns} responses and {budget.max_tool_calls} tool calls in {budget.max_seconds} seconds. '
        'Every tool result states what remains. In the final response only submit is executed.',
        'The answer is checked later against a key an expert accepted. This run does not show the result.'))


def task_text(found: tasks.Task) -> str:
    form = FORMATS[found.stage] % found.max_candidates if found.stage == 'candidate_set' else FORMATS[found.stage]
    context = '' if found.film_context is None else '\nExplicit film inputs, null means not supplied: ' + json.dumps(found.film_context.model_dump(mode='json'), ensure_ascii=False)
    requirements = '' if not found.evidence_requirements else '\nRequired evidence steps: ' + json.dumps([r.model_dump(mode='json') for r in found.evidence_requirements]) + '\nCite each criterion_id with a successful tool_call_id from an earlier response in submit.evidence.'
    return f'Task: {found.title}\n{found.context}{context}\nQuestion: {found.question}\nCall submit with {form}{requirements}'


class RegisteredCell(Record):
    comparison_id: SafeID
    registration_sha256: Digest
    cell_id: Digest


class ActorPacket(Record):
    system: str
    task: str
    tools: tuple[dict, ...]
    budget: agent.Budget


def actor_packet(found: tasks.Task, budget: agent.Budget, actions: tuple[str, ...] | None = None) -> ActorPacket:
    """Pure actor input constructor. Private task fields never enter the packet."""
    names = tuple(TOOLS) if actions is None else actions
    if not names or len(set(names)) != len(names) or 'submit' not in names or set(names) - TOOLS.keys():
        raise ValueError('Actions must be distinct task tools and include submit')
    return ActorPacket(system=system_prompt(budget), task=task_text(found), budget=budget,
                       tools=agent.tool_schemas({name: TOOLS[name] for name in names}))


class StartRequest(Record):
    request_id: SafeID  # the page's retry key: the same id and body, timing aside, return the same run
    budget: agent.Budget = agent.Budget()
    seed: Annotated[int, Field(strict=True, ge=0, le=2**32-1)] | None = None
    registered: RegisteredCell | None = None
    timing: OptionalTiming


def start(store, principal, m: str, task_id: str, request: StartRequest) -> dict:
    review._owner(principal)
    found, task_sha = tasks.task(store, m, task_id)
    bound = {'task_id': task_id, 'task_sha256': task_sha}
    packet = actor_packet(found, request.budget)
    brief = {'system': packet.system, 'task': packet.task, 'task_source': 'decision task', 'identity': {'decision_task': bound},
             'fields': {'kind': MODE.kind, 'decision_task': bound | {'stage': found.stage}, 'purpose_note': SCOPE, 'grade_contract': grading.freeze(store, m, task_id)}}
    if found.stage == 'film_decision':
        measurement, _, _ = review.measurement(store, m, verify=False)
        brief['fields']['review_packet'] = {
            'measurement': m, 'specimen': measurement.specimen.model_dump(mode='json'),
            'task_sha256': task_sha, 'profile_sha256': measurement.profile_sha256,
            'provenance': found.review_provenance.model_dump(mode='json')}
    if request.seed is not None:
        brief['decoding'] = {'seed': request.seed}
        brief['identity']['seed'] = request.seed
    if request.registered is not None:
        from . import gixrd_evaluation as evaluation
        evaluation.prepare_start(store, principal, m, task_id, request, brief)
    return agent.start(store, principal, m, agent.StartRequest(**request.model_dump(exclude={'seed', 'registered'})), MODE, brief)


def _grade(store, principal, m: str, run: dict) -> dict | None:
    saved = grading.original(store, run)
    if saved is not None:
        return saved['grade']
    if run['status'] in agent.ACTIVE:
        return None
    return {'result': 'ungraded', 'key': None, 'reason': ('Original terminal receipt unavailable.' if 'grade_contract' in run
            else 'Original grade identity unavailable. No historical grade was stored.')}


def regrade(store, principal, m: str, run_id: str, receipt_id: str, timing=None) -> dict:
    review._owner(principal)
    run = agent.read(store, principal, m, run_id, MODE)
    if run['status'] in agent.ACTIVE:
        raise ValueError('A regrade requires a terminal run')
    if receipt_id == 'original':
        raise ValueError('The original receipt id is reserved')
    review._timed(store, principal, m, timing)
    contract = grading.freeze(store, m, run['decision_task']['task_id'])
    if contract['task_sha256'] != run['decision_task']['task_sha256']:
        raise ValueError('The current task differs from the task executed by this run')
    return grading.receipt(store, run, contract, receipt_id, original=False)


def runs(store, principal, m: str) -> dict:
    """Every task run of a measurement: its state, its answer and the grade against the key accepted now."""
    rows = []
    for row in agent.runs(store, principal, m, MODE):
        run = agent.read(store, principal, m, row['run_id'], MODE)
        sent = run['submission']
        rows.append(row | {'task_id': run['decision_task']['task_id'], 'stage': run['decision_task']['stage'],
                           'answer': sent and sent['answer'], 'reason': sent and sent['reason'], 'grade': _grade(store, principal, m, run)})
    return {'items': rows, 'scope': SCOPE}


def read(store, principal, m: str, run_id: str) -> dict:
    run = agent.read(store, principal, m, run_id, MODE)
    original = grading.original(store, run)
    return run | {'grade': _grade(store, principal, m, run), 'original_grade': original,
                  'original_grade_identity': 'frozen_before_execution' if original else 'unavailable'}


@router.post(API + '/{digest:hex64}/tasks/{task_id}/runs', status_code=201)
def start_run(digest: str, task_id: tasks.TaskId, request: StartRequest, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    try:
        endpoint = agent.configured()
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    if endpoint is None:
        raise HTTPException(503, f'No local model is configured on this server. Set {agent.BASE_URL_ENV} and {agent.MODEL_ENV} before starting PhaseEval.')
    return review._call(start, store, principal, digest, task_id, request)


@router.get(API + '/{digest:hex64}/task-runs')
def list_runs(digest: str, store: Store, principal: Authenticated):
    return review._call(runs, store, principal, digest)


@router.get(API + '/{digest:hex64}/task-runs/{run_id}')
def get_run(digest: str, run_id: str, store: Store, principal: Authenticated):
    return review._call(read, store, principal, digest, agent._run_id(run_id))


@router.post(API + '/{digest:hex64}/task-runs/{run_id}/stop')
def stop_run(digest: str, run_id: str, store: Store, principal: Authenticated, request: agent.StopRequest | None = None):
    return review._call(agent.stop, store, principal, digest, agent._run_id(run_id), request.timing if request else None, MODE)


class RegradeRequest(Record):
    timing: OptionalTiming


@router.post(API + '/{digest:hex64}/task-runs/{run_id}/regrades/{receipt_id}', status_code=201)
def regrade_run(digest: str, run_id: str, receipt_id: tasks.TaskId, body: RegradeRequest, store: Store, principal: Authenticated):
    return review._call(regrade, store, principal, digest, agent._run_id(run_id), receipt_id, body.timing)
