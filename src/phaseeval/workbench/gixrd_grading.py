"""Frozen GIXRD task grading and immutable receipts. No data-use or launch authority."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

from . import gixrd_tasks as tasks
from .store import CustodyError, _publish_once, _read_bytes

VERSION = 'gixrd-film-grade.v1'
REWARD_VERSION = 'appendix-e-proposal.v1'
_SOURCE_HASHES = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                  for name in ('gixrd_grading.py', 'gixrd_tasks.py', 'gixrd_task_runs.py', 'gixrd_agent.py')}


def raw(value) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False) + '\n').encode()


def sha(value) -> str:
    return hashlib.sha256(raw(value)).hexdigest()


def identity() -> dict:
    return {'version': VERSION, 'reward_version': REWARD_VERSION, 'sources': dict(_SOURCE_HASHES)}


def freeze(store, m: str, task_id: str) -> dict:
    found, task_sha = tasks.task(store, m, task_id)
    with tasks.review._LOCK:
        made = tasks.decisions(store, m, task_id)
        decision = made[-1] if made else None
        current = tasks.accepted_key(store, m, task_id)
    key = current[1] if current else None
    if key and key.task_sha256 != task_sha:
        raise ValueError('The accepted key does not bind this task digest')
    sources = {'task': _read_bytes(tasks._dir(store, 'tasks', m, task_id + '.json')).decode()}
    if key:
        sources['accepted_key'] = _read_bytes(tasks._dir(store, 'task-keys', m, task_id, key.key_id + '.json')).decode()
    if decision:
        sources['decision'] = _read_bytes(tasks._dir(store, 'task-decisions', m, task_id, decision[1].decision_id + '.json')).decode()
    grader = identity()
    return {'schema_version': 'gixrd-grade-contract.v1', 'task_sha256': task_sha,
            'task': found.model_dump(mode='json'), 'accepted_key_sha256': current[0] if current else None,
            'accepted_key': key.model_dump(mode='json') if key else None,
            'decision_sha256': decision[0] if decision else None,
            'decision': decision[1].model_dump(mode='json') if decision else None,
            'source_records': sources, 'grader': grader, 'grader_sha256': sha(grader), 'data_use': 'none granted'}


def observation_sha(call: dict) -> str:
    """Hash tool content without budget, call, or attempt identifiers. Keep the full call in the receipt."""
    value = json.loads(call['observation'])
    for field in ('budget', 'tool_call_id', 'attempt', 'parent', 'a', 'b'):
        value.pop(field, None)
    return sha(value)


def _same(a, b) -> bool:
    return a['cannot_decide'] == b['cannot_decide'] and set(a['structures']) == set(b['structures'])


def decision_value(correctness: str, evidence: str) -> int | None:
    if correctness in ('review_pending', 'unavailable'):
        return None
    if correctness == 'accepted_uncertainty':
        return 1
    if correctness in ('no_answer', 'unjustified_abstention'):
        return 0
    if correctness == 'wrong_confident':
        return -1
    if evidence == 'yes':
        return 1
    if evidence in ('no', 'missing'):
        return -1
    return None


def proposed_reward(values, *, eligible: bool, policy: str) -> float | None:
    if not eligible or policy != 'synthetic_fixture' or any(v is None for v in values):
        return None
    return sum(values) / 2


def evaluate(contract: dict, run: dict) -> dict:
    found = tasks.Task.model_validate(contract['task'])
    key_data = contract['accepted_key']
    sent = run.get('submission')
    answer = tasks.GradeRequest(answer=sent['answer']).answer if sent else None
    infra = run['status'] in ('failed', 'interrupted', 'cancelled')
    base = {'schema_version': VERSION, 'result': 'ungraded', 'key': contract['accepted_key_sha256'],
            'phase_correctness': 'unavailable', 'process_correctness': 'unavailable',
            'evidence_support': {'phase': 'missing', 'process': 'missing'}, 'evidence_calls': [],
            'workflow_completion': False, 'operational_status': run['status'], 'ending': run.get('ending'),
            'grading_eligibility': 'review_pending', 'reward': None, 'decision_values': [None, None],
            'reward_version': REWARD_VERSION, 'scientifically_adopted': False, 'data_use': 'none granted',
            'reason': None, 'flexible_model_criteria': 'excluded_no_criterion_specific_calibration'}
    if contract['grader'] != identity():
        return base | {'reason': 'The frozen grader implementation is unavailable.', 'grading_eligibility': 'grader_unavailable'}
    if key_data is None:
        return base | {'reason': 'No accepted key was frozen for this grade.'}
    key = tasks.AnswerKey.model_validate(key_data)
    if found.stage != 'film_decision':
        return base | {'result': ('pass' if tasks.check(found, key, answer) else 'fail') if answer else 'ungraded',
                       'reason': 'Staged answer check only. No scientific reward.', 'grading_eligibility': 'staged_answer_only'}
    alternatives = [a.model_dump(mode='json') for a in key.accepted]
    # ponytail: Support requires exact expert-keyed observations. Flexible criteria need separate calibrated adapters.
    criteria = found.evidence_requirements
    rules = {r.criterion_id: r for r in key.evidence_rules}
    citations = sent.get('evidence', []) if sent else []
    calls = [c for step in run.get('steps', []) for c in step.get('tool_calls', [])]
    submit_index = next((i for i, c in enumerate(calls) if sent and c['tool_call_id'] == sent.get('tool_call_id')
                         and c['function_name'] == 'submit' and c.get('outcome') == 'success'), -1)
    submit_turn = calls[submit_index].get('turn') if submit_index >= 0 else None
    results = []
    for requirement in criteria:
        relevant = [c for c in citations if c['criterion_id'] == requirement.criterion_id]
        observed = []
        for citation in relevant:
            hits = [(i, c) for i, c in enumerate(calls) if c['tool_call_id'] == citation['tool_call_id']]
            if len(hits) != 1:
                continue
            i, call = hits[0]
            if (type(call.get('turn')) is not int or type(submit_turn) is not int or call['turn'] >= submit_turn
                    or i >= submit_index or call['function_name'] != requirement.tool or call.get('outcome') != 'success'
                    or not call.get('ended_at_utc') or not sent.get('submitted_at_utc')
                    or datetime.fromisoformat(call['ended_at_utc']) >= datetime.fromisoformat(sent['submitted_at_utc'])):
                continue
            try:
                digest = observation_sha(call)
            except (ValueError, TypeError, AttributeError):
                observed.append('cannot_assess')
                continue
            rule = rules.get(requirement.criterion_id)
            observed.append('yes' if rule and digest in rule.observation_sha256 else
                            'no' if rule and digest in rule.contradicted_observation_sha256 else 'cannot_assess')
        verdict = next((v for v in ('no', 'yes', 'cannot_assess') if v in observed), 'missing')
        results.append({'criterion_id': requirement.criterion_id, 'decision': requirement.decision, 'call': verdict})
    supports = {}
    for component in ('phase', 'process'):
        values = [r['call'] for r in results if r['decision'] == component]
        supports[component] = ('cannot_assess' if not values else 'yes' if all(v == 'yes' for v in values)
                               else 'no' if 'no' in values else 'missing' if 'missing' in values else 'cannot_assess')
    if infra:
        supports = dict.fromkeys(('phase', 'process'), 'cannot_assess')
    phase, process = 'no_answer', 'no_answer'
    pair, mixed = False, False
    if answer:
        data = answer.model_dump(mode='json')
        pairs = [(_same(a['phase_identification'], data['phase_identification']),
                  a['process_outcome']['choice'] == data['process_outcome']['choice']) for a in alternatives]
        phase_match = any(p[0] for p in pairs)
        process_match = any(p[1] for p in pairs)
        pair = any(all(p) for p in pairs)
        mixed = phase_match and process_match and not pair
        phase = ('accepted_uncertainty' if data['phase_identification']['cannot_decide'] else 'accepted') if phase_match else (
            'unjustified_abstention' if data['phase_identification']['cannot_decide'] else 'wrong_confident')
        process = ('accepted_uncertainty' if data['process_outcome']['choice'] == 'cannot_assess' else 'accepted') if process_match else (
            'unjustified_abstention' if data['process_outcome']['choice'] == 'cannot_assess' else 'wrong_confident')
        known = {s for a in alternatives for s in a['phase_identification']['structures']}
        if (set(data['phase_identification']['structures']) - known
                and set(data['phase_identification']['structures']) & known):
            phase = 'review_pending'
    values = [decision_value(phase, supports['phase']), decision_value(process, supports['process'])]
    eligible = not infra and not mixed and all(v is not None for v in values)
    complete = pair and eligible and all(v == 'yes' for v in supports.values())
    reward = proposed_reward(values, eligible=eligible, policy=key.reward_policy)
    return base | {'result': 'pass' if complete else 'fail' if eligible else 'ungraded',
                   'phase_correctness': phase, 'process_correctness': process, 'evidence_support': supports,
                   'evidence_calls': results, 'workflow_completion': complete, 'combined_alternative_match': pair,
                   'grading_eligibility': 'eligible' if eligible else 'infrastructure_unavailable' if infra else 'review_pending',
                   'decision_values': values, 'reward': reward,
                   'reason': 'Synthetic proposal only.' if key.reward_policy == 'synthetic_fixture' else 'Scientific reward adoption is pending.'}


def _receipt_path(store, run, receipt_id):
    return tasks._dir(store, 'task-grades', run['measurement'], run['run_id'], receipt_id + '.json')


def receipt(store, run: dict, contract: dict, receipt_id: str, *, original: bool) -> dict:
    if original and contract != run.get('grade_contract'):
        raise CustodyError('The original grade contract differs from the run contract')
    path = _receipt_path(store, run, receipt_id)
    evidence = {k: run.get(k) for k in ('measurement', 'run_id', 'status', 'ending', 'steps', 'attempts', 'submission')}
    record = {'schema_version': 'gixrd-grade-receipt.v1', 'receipt_id': receipt_id, 'original': original,
              'original_identity': 'frozen_before_execution' if original else 'explicit_current_regrade',
              'run_id': run['run_id'], 'measurement': run['measurement'], 'contract': contract,
              'contract_sha256': sha(contract), 'run_sha256': hashlib.sha256(_read_bytes(tasks._dir(store, 'task-runs', run['measurement'], run['run_id'] + '.json'))).hexdigest(), 'evidence': evidence, 'evidence_sha256': sha(evidence),
              'grade': evaluate(contract, run), 'created_at_utc': run['ended_at_utc'] if original else store._clock().isoformat(),
              'data_use': 'none granted'}
    with tasks.review._LOCK:
        if not os.path.lexists(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            _publish_once(path, raw(record))
        saved = json.loads(_read_bytes(path))
        if any(saved[k] != record[k] for k in record if k != 'created_at_utc'):
            raise FileExistsError('This receipt id already names a different grade')
        return saved


def terminal(store, run: dict) -> None:
    if 'grade_contract' in run:
        receipt(store, run, run['grade_contract'], 'original', original=True)


def original(store, run: dict) -> dict | None:
    path = _receipt_path(store, run, 'original')
    if not os.path.lexists(path):
        return None
    saved = json.loads(_read_bytes(path))
    if (saved['run_id'] != run['run_id'] or saved['measurement'] != run['measurement'] or not saved['original']
            or saved['contract'] != run.get('grade_contract')
            or saved['contract_sha256'] != sha(saved['contract']) or saved['evidence_sha256'] != sha(saved['evidence'])):
        raise CustodyError('The original grade receipt does not match its identity')
    return saved
