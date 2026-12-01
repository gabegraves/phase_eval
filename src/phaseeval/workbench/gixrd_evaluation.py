"""Fixed GIXRD comparisons. Registration and reports grant no data use or launch authority."""
from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import Field, model_validator

from phaseeval import gixrd as g, gixrd_structures as structures
from phaseeval.api.routes.attempts import Authenticated, Store
from . import gixrd_agent as agent, gixrd_grading as grading, gixrd_review as review
from . import gixrd_task_runs as runs, gixrd_tasks as tasks
from .model import Digest, Record, SafeID
from .store import CustodyError, MAX_RECORD_BYTES, _publish_once, _read_bytes

router = APIRouter(tags=['gixrd comparisons'])
API = review.API + '/comparisons'
Seed = Annotated[int, Field(strict=True, ge=0, le=2**32-1)]


class Arm(Record):
    model: Annotated[str, Field(min_length=1, max_length=200)]
    checkpoint: Annotated[str, Field(min_length=1, max_length=500)]
    model_cutoff: str | None
    actions: tuple[str, ...] = tuple(runs.TOOLS)

    @model_validator(mode='after')
    def valid_actions(self):
        if (not self.actions or len(set(self.actions)) != len(self.actions)
                or 'submit' not in self.actions or set(self.actions) - runs.TOOLS.keys()):
            raise ValueError('Actions must be distinct task tools and include submit')
        return self


class Case(Record):
    case_id: SafeID
    measurement: Digest
    task_id: tasks.TaskId
    study: SafeID
    specimen: SafeID
    public_exposure: Literal['exposed', 'unknown', 'not_known_exposed'] = 'unknown'
    runtime_leakage: Literal['detected', 'unknown', 'checked_no_leakage'] = 'unknown'


class Interval(Record):
    method: Literal['paired_cluster_bootstrap'] = 'paired_cluster_bootstrap'
    cluster: Literal['study', 'specimen']
    replicates: int = Field(default=2000, ge=100, le=10000)
    rng_seed: Seed = 1103
    level: Literal[0.95] = 0.95


class RegistrationRequest(Record):
    sampling_profile: Literal['reasoning-v1', 'native-training-v1'] = 'reasoning-v1'
    factor: Literal['identical', 'checkpoint', 'action_space']
    baseline: Arm
    candidate: Arm
    cases: tuple[Case, ...] = Field(min_length=1, max_length=1000)
    seeds: tuple[Seed, ...] = Field(min_length=1, max_length=100)
    repeats: int = Field(default=1, ge=1, le=100)
    budget: agent.Budget = agent.Budget()
    interval: Interval

    @model_validator(mode='after')
    def matched(self):
        b, c = self.baseline.model_dump(), self.candidate.model_dump()
        changed = {k for k in b if b[k] != c[k]}
        allowed = {'identical': set(), 'checkpoint': {'model', 'checkpoint', 'model_cutoff'}, 'action_space': {'actions'}}[self.factor]
        if changed - allowed or (self.factor != 'identical' and not changed):
            raise ValueError('Arms must differ only in the declared factor')
        if self.factor == 'checkpoint' and b['checkpoint'] == c['checkpoint']:
            raise ValueError('A checkpoint comparison requires distinct checkpoint identities')
        if len(set(self.seeds)) != len(self.seeds) or len({c.case_id for c in self.cases}) != len(self.cases):
            raise ValueError('Cases and seeds must be distinct')
        if len({(c.measurement, c.task_id) for c in self.cases}) != len(self.cases):
            raise ValueError('Measurement and task pairs must be distinct. Use repeats for repeated attempts')
        groups, measurements = defaultdict(set), defaultdict(set)
        for case in self.cases:
            groups[case.specimen].add(case.study)
            measurements[case.measurement].add((case.study, case.specimen))
        if any(len(group) != 1 for group in measurements.values()):
            raise ValueError('One measurement cannot have different study or specimen groups')
        if any(len(studies) != 1 for studies in groups.values()):
            raise ValueError('One specimen cannot belong to different studies')
        if len(self.cases) * len(self.seeds) * self.repeats * 2 > 20000:
            raise ValueError('At most 20000 planned cells are supported')
        return self


def _path(store, comparison_id, *parts):
    return review._dir(store, 'comparisons', comparison_id).joinpath(*parts)


def _publish(path, value):
    raw = grading.raw(value)
    # ponytail: use the store record-size limit. Split cohorts or add chunked records for larger comparisons.
    if len(raw) > MAX_RECORD_BYTES:
        raise ValueError('Comparison record exceeds the store record-size limit')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not _publish_once(path, raw) and _read_bytes(path) != raw:
        raise FileExistsError('This immutable comparison record already has different contents')
    return value


def _envelope(body):
    return {'body': body, 'sha256': grading.sha(body)}


def _read(path):
    if not path.exists():
        raise LookupError('No comparison record with this identity')
    saved = json.loads(_read_bytes(path))
    if grading.sha(saved['body']) != saved['sha256']:
        raise CustodyError('Comparison record digest mismatch')
    return saved


def decoding(profile='reasoning-v1'):
    if profile == 'reasoning-v1':
        return dict(agent.DECODING)
    if profile == 'native-training-v1':
        return {'temperature': 1.0, 'top_p': 1.0, 'top_k': -1}
    raise ValueError('Unknown registered sampling profile')


def producer_identity(profile='reasoning-v1'):
    names = ('gixrd_evaluation.py', 'gixrd_task_runs.py', 'gixrd_agent.py', 'gixrd_review.py')
    from phaseeval.source_version import SOURCE_IDENTITY, source_identity
    current = source_identity(Path(__file__).resolve().parents[3])
    if current['source_sha256'] != SOURCE_IDENTITY['source_sha256']:
        raise CustodyError('Loaded PhaseEval source differs from the source on disk')
    return {'environment_source_sha256': current['source_sha256'], 'sources': {name: agent._sha(Path(__file__).with_name(name).read_bytes()) for name in names},
            'analyzer': g.tool_identity(), 'decoding': decoding(profile),
            'tools': agent.tool_schemas(runs.TOOLS),
            'structure_source_sha256': agent._sha(Path(structures.__file__).read_bytes()), 'grader': grading.identity()}


def retrieval_identity():
    library = structures.configured()
    if library is None:
        return {'status': 'unavailable'}
    index = structures.Index.model_validate_json(_read_bytes(library.directory / structures.INDEX))
    files = {e.file: agent._sha(_read_bytes(library.directory / e.file)) for e in index.entries}
    if library.index != index:
        raise CustodyError('Cached structure index differs from registered bytes')
    if any(files[e.file] != e.sha256 for e in index.entries):
        raise CustodyError('Structure library bytes changed')
    return {'index_sha256': agent._sha(_read_bytes(library.directory / structures.INDEX)), 'files': files}


def freeze_case(store, case: Case, request: RegistrationRequest):
    found, task_sha = tasks.task(store, case.measurement, case.task_id)
    measurement, _, _ = review.measurement(store, case.measurement)
    context, _ = runs._context(store, None, case.measurement, None, None, None)
    packets = {arm: runs.actor_packet(found, request.budget, getattr(request, arm).actions).model_dump(mode='json')
               for arm in ('baseline', 'candidate')}
    contract = grading.freeze(store, case.measurement, case.task_id)
    provenance = found.review_provenance.model_dump(mode='json') if found.review_provenance else None
    exposure = case.public_exposure
    if measurement.public_source is not None or (provenance and provenance['exposure_history']):
        exposure = 'exposed'
    return case.model_dump(mode='json') | {'public_exposure': exposure, 'review_provenance': provenance,
        'task_sha256': task_sha, 'measurement_context': context, 'context_sha256': grading.sha(context),
        'profile_sha256': measurement.profile_sha256, 'original_sha256': measurement.original.sha256,
        'measurement_provenance': {'synthetic': measurement.specimen.synthetic,
            'public_source': measurement.public_source.model_dump(mode='json') if measurement.public_source else None},
        'grade_contract': contract, 'grade_contract_sha256': grading.sha(contract),
        'packets': packets, 'packet_sha256': {arm: grading.sha(p) for arm, p in packets.items()},
        'identities': {arm: {'prompt_sha256': grading.sha(p['system']), 'task_text_sha256': grading.sha(p['task']),
                             'tools_sha256': grading.sha(p['tools']), 'action_sha256': grading.sha(getattr(request, arm).actions)}
                       for arm, p in packets.items()}}


def register(store, principal, comparison_id: str, request: RegistrationRequest):
    review._owner(principal)
    path = _path(store, comparison_id, 'registration.json')
    if path.exists():
        saved = _read(path)
        if saved['body']['request'] != request.model_dump(mode='json'):
            raise FileExistsError('This comparison id already has a different registration')
        return saved
    cases = [freeze_case(store, c, request) for c in request.cases]
    cells = []
    for case in cases:
        for seed in request.seeds:
            for repeat in range(request.repeats):
                for arm in ('baseline', 'candidate'):
                    cell = {'case_id': case['case_id'], 'seed': seed, 'repeat': repeat, 'arm': arm}
                    cells.append(cell | {'cell_id': grading.sha(cell)})
    body = {'schema_version': 'gixrd-comparison-registration.v1', 'comparison_id': comparison_id,
            'created_at_utc': agent._now(), 'registered_by': principal.principal_id,
            'request': request.model_dump(mode='json'), 'cases': cases, 'cells': cells,
            'producer': producer_identity(request.sampling_profile), 'retrieval': retrieval_identity(),
            'checkpoint_identity': 'unverified', 'data_use': 'none granted', 'launch_authority': 'none granted'}
    return _publish(path, _envelope(body))


def registration(store, principal, comparison_id):
    review._owner(principal)
    return _read(_path(store, comparison_id, 'registration.json'))


def _case(reg, cell):
    return next(c for c in reg['cases'] if c['case_id'] == cell['case_id'])


def prepare_start(store, principal, m, task_id, request, brief):
    binding = request.registered
    saved = registration(store, principal, binding.comparison_id)
    if saved['sha256'] != binding.registration_sha256:
        raise ValueError('Registration hash mismatch')
    reg = saved['body']
    cell = next((c for c in reg['cells'] if c['cell_id'] == binding.cell_id), None)
    if cell is None:
        raise ValueError('Unscheduled cell')
    case = _case(reg, cell)
    if (m, task_id) != (case['measurement'], case['task_id']):
        raise ValueError('Cell task or measurement mismatch')
    if request.budget.model_dump(mode='json') != reg['request']['budget']:
        raise ValueError('Registered budget mismatch')
    if request.seed is not None and request.seed != cell['seed']:
        raise ValueError('Registered seed mismatch')
    current = freeze_case(store, Case.model_validate({k: case[k] for k in Case.model_fields}),
                          RegistrationRequest.model_validate(reg['request']))
    if current != case or producer_identity(reg['request'].get('sampling_profile', 'reasoning-v1')) != reg['producer'] or retrieval_identity() != reg['retrieval']:
        raise ValueError('Task, context, tools, retrieval, or grader drift after registration')
    packet = case['packets'][cell['arm']]
    brief.update(system=packet['system'], task=packet['task'], tools=packet['tools'], decoding=reg['producer']['decoding'] | {'seed': cell['seed']})
    identity = binding.model_dump(mode='json')
    brief['identity']['registered'] = identity
    brief['fields']['registered'] = identity

    def bind_start(run):
        _verify_config(reg, cell, run)
        claim = {'cell': cell, 'registration_sha256': saved['sha256'], 'run_id': run['run_id'],
                 'measurement': m, 'config': run['config'], 'inputs': run['inputs'],
                 'created_at_utc': run['created_at_utc'], 'checkpoint_identity': 'unverified'}
        _publish(_path(store, binding.comparison_id, 'starts', cell['cell_id'] + '.json'), _envelope(claim))
    brief['bind_start'] = bind_start


def _verify_config(reg, cell, run):
    case, cfg = _case(reg, cell), run['config']
    packet = case['packets'][cell['arm']]
    expected = {'model': reg['request'][cell['arm']]['model'], 'budget': packet['budget'],
                'decoding': reg['producer']['decoding'] | {'max_tokens': packet['budget']['max_output_tokens'], 'seed': cell['seed']},
                'system_prompt': packet['system'], 'task': packet['task'], 'tools': packet['tools'],
                'harness': runs.HARNESS, 'harness_version': runs.HARNESS_VERSION,
                'harness_source_sha256': reg['producer']['sources']['gixrd_task_runs.py'],
                'analyzer': reg['producer']['analyzer'],
                'system_prompt_sha256': agent._sha(packet['system'].encode()),
                'tools_sha256': agent._sha(json.dumps(packet['tools'], sort_keys=True, ensure_ascii=False).encode())}
    if any(cfg.get(k) != v for k, v in expected.items()):
        raise ValueError('Actual producer config differs from registration')
    if (run['decision_task']['task_sha256'] != case['task_sha256']
            or grading.sha(run['grade_contract']) != case['grade_contract_sha256']
            or run['inputs']['measurement_sha256'] != case['measurement']
            or run['inputs']['profile_sha256'] != case['profile_sha256']
            or run['inputs']['original_sha256'] != case['original_sha256']):
        raise ValueError('Producer input or grading contract mismatch')


def _cell_result(store, principal, saved, cell):
    reg = saved['body']
    case = _case(reg, cell)
    row = cell | {'study': case['study'], 'specimen': case['specimen'], 'status': 'missing', 'ending': None,
                  'grade': None, 'grading_status': 'ungraded', 'cost': None, 'run_id': None, 'submitted': False,
                  'receipt': None, 'start_sha256': None, 'problems': []}
    path = _path(store, reg['comparison_id'], 'starts', cell['cell_id'] + '.json')
    if not path.exists():
        return row
    try:
        start = _read(path)
    except (ValueError, CustodyError) as exc:
        return row | {'status': 'invalid_start', 'problems': [str(exc)]}
    row['start_sha256'] = start['sha256']
    claim = start['body']
    if claim['cell'] != cell or claim['registration_sha256'] != saved['sha256'] or claim['measurement'] != case['measurement']:
        return row | {'status': 'invalid_start', 'problems': ['Start receipt identity mismatch']}
    try:
        run = agent.read(store, principal, case['measurement'], claim['run_id'], runs.MODE)
    except LookupError:
        return row | {'status': 'start_record_missing', 'problems': ['Bound producer run is missing']}
    except (ValueError, CustodyError) as exc:
        return row | {'status': 'invalid_run', 'problems': [str(exc)]}
    row.update(run_id=run['run_id'], submitted=run['submission'] is not None, status=run['status'], ending=run['ending'])
    try:
        _verify_config(reg, cell, run)
        config = run['config'] | {'served_model': None}
        if (config != claim['config'] or run['inputs'] != claim['inputs'] or run['created_at_utc'] != claim['created_at_utc']
                or run['registered'] != {'comparison_id': reg['comparison_id'], 'registration_sha256': saved['sha256'], 'cell_id': cell['cell_id']}
                or run['created_at_utc'] < reg['created_at_utc']):
            raise ValueError('Producer start receipt mismatch')
        served = run['config']['served_model']
        if ((served is not None and served['id'] != run['config']['model'])
                or any(c.get('served_model') not in (None, run['config']['model']) for c in run['provider_calls'])):
            raise ValueError('Served model name differs from registered model')
        receipt = grading.original(store, run) if run['status'] not in agent.ACTIVE else None
        if receipt:
            raw_run = _read_bytes(agent._dir(store, case['measurement'], runs.MODE) / (run['run_id'] + '.json'))
            evidence = {k: run.get(k) for k in ('measurement', 'run_id', 'status', 'ending', 'steps', 'attempts', 'submission')}
            if (receipt['run_sha256'] != agent._sha(raw_run) or receipt['contract_sha256'] != case['grade_contract_sha256']
                    or receipt['evidence'] != evidence or receipt['original_identity'] != 'frozen_before_execution'
                    or receipt['grade'] != grading.evaluate(receipt['contract'], run)):
                raise ValueError('Original grade receipt differs from registered producer')
            identity = {k: receipt[k] for k in ('receipt_id', 'original', 'original_identity', 'run_sha256', 'contract_sha256', 'evidence_sha256')}
            row.update(receipt=identity | {'sha256': grading.sha(receipt)}, grade=receipt['grade'],
                       grading_status='graded' if receipt['grade']['result'] != 'ungraded' else 'ungraded')
    except (ValueError, CustodyError) as exc:
        row['problems'].append(str(exc))
    calls = run['provider_calls']
    complete_usage = run['usage']['complete'] and all(isinstance(c.get('usage'), dict)
        and all(type(c['usage'].get(k)) is int for k in ('prompt_tokens', 'completion_tokens')) for c in calls)
    wall = ((datetime.fromisoformat(run['ended_at_utc']) - datetime.fromisoformat(run['started_at_utc'])).total_seconds()
            if run['ended_at_utc'] and run['started_at_utc'] else None)
    row['cost'] = {'usage': run['usage'], 'counts': run['counts'], 'wall_seconds': wall, 'monetary_cost': None,
                   'tokens': sum(run['usage'][k] for k in ('prompt_tokens', 'completion_tokens')) if complete_usage else None,
                   'provider_seconds': sum(c['seconds'] for c in calls) if all(c.get('seconds') is not None for c in calls) else None}
    return row


def _metrics(row):
    grade = row['grade']
    available = not row['problems'] and row['status'] == 'completed' and grade is not None
    metrics = {'answer_coverage': float(row['submitted'])} if row['run_id'] is not None else {}
    mixed = (grade is not None and grade.get('combined_alternative_match') is False
             and all(grade[c + '_correctness'] in ('accepted', 'accepted_uncertainty') for c in ('phase', 'process')))
    if available:
        for component in ('phase', 'process'):
            verdict = grade[component + '_correctness']
            if mixed or verdict in ('review_pending', 'unavailable'):
                continue
            metrics[component + '_correct'] = float(verdict in ('accepted', 'accepted_uncertainty'))
            metrics[component + '_wrong_acceptance'] = float(verdict == 'wrong_confident')
            metrics[component + '_abstention'] = float(verdict in ('accepted_uncertainty', 'unjustified_abstention'))
            metrics[component + '_correct_deferral'] = float(verdict == 'accepted_uncertainty')
            if grade['evidence_support'][component] != 'cannot_assess':
                metrics[component + '_evidence'] = float(grade['evidence_support'][component] == 'yes')
        if grade.get('grading_eligibility') == 'eligible':
            metrics['workflow_complete'] = float(grade['workflow_completion'])
    if row['cost']:
        metrics['tool_calls'] = float(row['cost']['counts']['tool_calls'])
        for name in ('tokens', 'provider_seconds', 'wall_seconds'):
            if row['cost'][name] is not None:
                metrics[name] = float(row['cost'][name])
    return metrics


def summarize(saved, rows, validation_problems=()):
    reg = saved['body']
    problems = list(validation_problems) + [p for row in rows for p in row['problems']]
    pairs = defaultdict(dict)
    for row in rows:
        pairs[(row['case_id'], row['seed'], row['repeat'])][row['arm']] = row
    grouped = defaultdict(lambda: defaultdict(list))
    interval = reg['request']['interval']
    for pair in pairs.values():
        b, c = pair['baseline'], pair['candidate']
        bm, cm = _metrics(b), _metrics(c)
        for metric in bm.keys() & cm.keys():
            grouped[metric][b[interval['cluster']]].append(cm[metric] - bm[metric])
    deltas = {}
    for metric, clusters in sorted(grouped.items()):
        groups = list(clusters.values())
        point = sum(map(sum, groups)) / sum(map(len, groups))
        ci = None
        if len(groups) >= 2:
            rng = random.Random(interval['rng_seed'])
            samples = []
            for _ in range(interval['replicates']):
                draw = rng.choices(groups, k=len(groups))
                samples.append(sum(map(sum, draw)) / sum(map(len, draw)))
            samples.sort()
            ci = [samples[int(.025 * (len(samples)-1))], samples[int(.975 * (len(samples)-1))]]
        deltas[metric] = {'point': point, 'ci95': ci, 'matched_pairs': sum(map(len, groups)),
                          'independent_clusters': len(groups), 'planned_pairs': len(pairs)}
    return {'schema_version': 'gixrd-comparison-report.v1', 'registration': saved, 'cells': rows,
            'valid': not problems, 'problems': problems, 'validation_problems': list(validation_problems), 'interval': interval,
            'attempts_per_arm': len(rows)//2,
            'grading_status_counts': {arm: dict(Counter(r['grading_status'] for r in rows if r['arm'] == arm)) for arm in ('baseline', 'candidate')},
            'status_counts': {arm: dict(Counter(r['status'] for r in rows if r['arm'] == arm)) for arm in ('baseline', 'candidate')},
            'deltas_candidate_minus_baseline': deltas if not problems else None,
            'checkpoint_identity': 'unverified', 'checkpoint_improvement_claim': False,
            'clean_holdout_claim': False,
            'exposure': [{'case_id': c['case_id'], 'public_exposure': c['public_exposure'], 'runtime_leakage': c['runtime_leakage'],
                          'measurement_provenance': c['measurement_provenance'],
                          'evidence_use': 'development' if c['public_exposure'] == 'exposed' else 'holdout_unestablished'} for c in reg['cases']],
            'scope': 'Descriptive matched engineering report. Missing scientific results remain unavailable. No data use or launch authority.'}


def report(store, principal, comparison_id, report_id):
    review._owner(principal)
    path = _path(store, comparison_id, 'reports', report_id + '.json')
    if path.exists():
        return replay(store, principal, comparison_id, report_id)
    saved = registration(store, principal, comparison_id)
    rows = [_cell_result(store, principal, saved, c) for c in saved['body']['cells']]
    problems = []
    try:
        if producer_identity(saved['body']['request'].get('sampling_profile', 'reasoning-v1')) != saved['body']['producer'] or retrieval_identity() != saved['body']['retrieval']:
            problems.append('Producer or retrieval drift after registration')
    except (ValueError, LookupError, CustodyError) as exc:
        problems.append(str(exc))
    return _publish(path, _envelope(summarize(saved, rows, problems)))


def replay(store, principal, comparison_id, report_id):
    review._owner(principal)
    saved = _read(_path(store, comparison_id, 'reports', report_id + '.json'))
    body = saved['body']
    if summarize(body['registration'], body['cells'], body['validation_problems']) != body:
        raise CustodyError('Archived report does not reproduce')
    return saved


@router.post(API + '/{comparison_id}', status_code=201)
def register_route(comparison_id: SafeID, body: RegistrationRequest, store: Store, principal: Authenticated):
    return review._call(register, store, principal, comparison_id, body)


@router.get(API + '/{comparison_id}')
def registration_route(comparison_id: SafeID, store: Store, principal: Authenticated):
    return review._call(registration, store, principal, comparison_id)


@router.post(API + '/{comparison_id}/reports/{report_id}', status_code=201)
def report_route(comparison_id: SafeID, report_id: SafeID, store: Store, principal: Authenticated):
    return review._call(report, store, principal, comparison_id, report_id)


@router.get(API + '/{comparison_id}/reports/{report_id}')
def replay_route(comparison_id: SafeID, report_id: SafeID, store: Store, principal: Authenticated):
    return review._call(replay, store, principal, comparison_id, report_id)
