"""External GIXRD episodes over frozen task packets. Scientific data use remains held."""
from __future__ import annotations

import fcntl
import hmac
import json
import secrets
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import ConfigDict, Field, JsonValue

from phaseeval import gixrd as g
from phaseeval.source_version import SOURCE_IDENTITY, source_identity
from phaseeval.api.routes.attempts import Authenticated, Store
from . import gixrd_agent as agent, gixrd_evaluation as evaluation
from . import gixrd_grading as grading, gixrd_review as review, gixrd_task_runs as runs, gixrd_tasks as tasks
from .model import Digest, Record, SafeID
from .store import CustodyError, _atomic_write_bytes, _read_bytes

router = APIRouter(tags=['gixrd external episodes'])
API = review.API + '/training'
_SOURCE_ROOT = Path(__file__).resolve().parents[3]
_ENVIRONMENT_SOURCE_SHA256 = SOURCE_IDENTITY['source_sha256']
FIXTURE_BYTES = {'original': 'cf6d9495b700e9a23071d8660e7efc8b33c0341ba2447e0fa2893f894e3aa87e',
                 'profile': '93455519063b723c0f82a474e1b970cba45893cb7ba6d2ce9b2319721374fc2a',
                 'references': '6ea3cb23925fbac1fae0bd7672e9a32fce26cacd244bf2a8dfa2c98ddbf3ff9f'}
FIXTURE_TASK = 'd0d1a6e22bf7050c800908dad6b338a249952548c4798fe1c5c270633d775b1d'
FIXTURE_KEY = '9405b16a7a11b7d3e6e08284596ff0b3d6237a20666bf32bf6e53ebc11fd9046'
FIXTURE_RETRIEVAL = {'index_sha256': 'de2364d5471b6621301fd4530cfd85906ccdacafff0e1beabd2afd057f68fbc4',
    'files': {'cubic-a4.cif': '76a99923d13cc3e2e9a995f03c212b571bb2ed1aaf685f0e5ef366fda2274eca',
              'diamond.cif': '500c336308b47396a910aba7eb2c9b2cb334c0607c048b7d37a04581324d5f2e'}}


class Policy(Record):
    model: Annotated[str, Field(min_length=1, max_length=200)]
    checkpoint_sha256: Digest
    tokenizer_sha256: Digest
    chat_template_sha256: Digest
    sampling_sha256: Digest
    miles_revision: Annotated[str, Field(pattern=r'^[0-9a-f]{40}$')]


class Reset(Record):
    schema_version: Literal['gixrd-episode-reset.v1'] = 'gixrd-episode-reset.v1'
    request_id: SafeID
    registered: runs.RegisteredCell
    packet_sha256: Digest
    permission_receipt_sha256: Digest
    use: Literal['evaluation', 'sft', 'rl']
    policy: Policy
    seed: Annotated[int, Field(strict=True, ge=0, le=2**32-1)]
    limits: agent.Budget
    max_seq_len: Annotated[int, Field(strict=True, ge=512, le=131072)]


class Function(Record):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    arguments: Annotated[str, Field(max_length=100000)]


class ToolCall(Record):
    model_config = ConfigDict(extra='allow')
    id: Annotated[str, Field(min_length=1, max_length=200)]
    type: Literal['function']
    function: Function


class Assistant(Record):
    model_config = ConfigDict(extra='allow')
    role: Literal['assistant']
    content: JsonValue = None
    tool_calls: tuple[ToolCall, ...] | None = Field(default=None, max_length=120)


class SamplerRef(Record):
    session_id: SafeID
    call_id: SafeID
    artifact_sha256: Digest
    weight_version: Annotated[str, Field(min_length=1, max_length=200)]


class Step(Record):
    schema_version: Literal['gixrd-episode-step.v1'] = 'gixrd-episode-step.v1'
    request_id: SafeID
    expected_revision: Annotated[int, Field(strict=True, ge=0)]
    tool_schema_sha256: Digest
    assistant_message: Assistant
    sampler_ref: SamplerRef
    finish_reason: Literal['tool_calls', 'stop', 'length']


class Finish(Record):
    schema_version: Literal['gixrd-episode-finish.v1'] = 'gixrd-episode-finish.v1'
    request_id: SafeID
    expected_revision: Annotated[int, Field(strict=True, ge=0)]
    sampler_artifact_sha256: Digest | None


class Admission(Record):
    finish_receipt_sha256: Digest


def _path(store, *parts):
    return review._dir(store, 'training', *parts)


@contextmanager
def _locked(store, episode_id=None, *, blocking=True):
    path = _path(store, 'episodes', episode_id + '.lock') if episode_id else _path(store, 'episode.lock')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        yield


def _write(store, episode):
    _atomic_write_bytes(_path(store, 'episodes', episode['episode_id'] + '.json'), grading.raw(episode))


def _read(store, episode_id):
    path = _path(store, 'episodes', episode_id + '.json')
    if not path.exists():
        raise LookupError('No episode with this identity')
    episode = json.loads(_read_bytes(path))
    if episode['episode_id'] != episode_id:
        raise CustodyError('Episode identity mismatch')
    return episode


def _frozen(store, binding):
    saved = evaluation._read(evaluation._path(store, binding.comparison_id, 'registration.json'))
    if saved['sha256'] != binding.registration_sha256:
        raise ValueError('Registration digest mismatch')
    reg = saved['body']
    cell = next((c for c in reg['cells'] if c['cell_id'] == binding.cell_id), None)
    if cell is None:
        raise ValueError('Unknown registered cell')
    case = evaluation._case(reg, cell)
    request = evaluation.RegistrationRequest.model_validate(reg['request'])
    current = evaluation.freeze_case(store, evaluation.Case.model_validate({k: case[k] for k in evaluation.Case.model_fields}), request)
    if (current != case or reg['producer'] != evaluation.producer_identity(reg['request'].get('sampling_profile', 'reasoning-v1'))
            or reg['retrieval'] != evaluation.retrieval_identity()):
        raise ValueError('Frozen packet, grader, source, or retrieval changed')
    return reg, case, cell


def qualify(store, principal, binding):
    review._owner(principal)
    reg, case, cell = _frozen(store, binding)
    found, profile, refs = review.measurement(store, case['measurement'])
    expected, expected_profile, original, references = g.parse(g.synthetic_example(), found.imported_by)
    contract = case['grade_contract']
    task, key = contract['task'], contract['accepted_key']
    if ({'original': found.original.sha256, 'profile': found.profile_sha256, 'references': found.references_sha256} != FIXTURE_BYTES
            or found != expected or profile != expected_profile or g.canonical(refs) != references
            or store.read_blob(found.original.sha256) != original
            or grading.sha({k: task[k] for k in tasks.TaskRequest.model_fields if k in task}) != FIXTURE_TASK
            or key is None or grading.sha({k: key[k] for k in tasks.KeyRequest.model_fields if k in key}) != FIXTURE_KEY
            or contract['decision'] is None or contract['decision']['decision'] != 'accept'
            or reg['retrieval'] != FIXTURE_RETRIEVAL):
        raise PermissionError('Only the exact generated software fixture is qualified. Scientific data use remains held.')
    body = {'schema_version': 'gixrd-synthetic-qualification.v1', 'registered': binding.model_dump(mode='json'),
            'packet_sha256': case['packet_sha256'][cell['arm']], 'case_sha256': grading.sha(case),
            'allowed_uses': ['evaluation', 'rl'], 'scope': 'Exact software fixture only. No scientific data permission.',
            'fixture_task_sha256': FIXTURE_TASK, 'fixture_key_sha256': FIXTURE_KEY, 'fixture_bytes': FIXTURE_BYTES}
    result = evaluation._envelope(body)
    evaluation._publish(_path(store, 'qualifications', result['sha256'] + '.json'), result)
    return result


def _permission(store, principal, request):
    path = _path(store, 'qualifications', request.permission_receipt_sha256 + '.json')
    if not path.exists():
        raise PermissionError('Scientific reset remains held. An exact persisted use permission is unavailable.')
    saved = evaluation._read(path)
    if saved['sha256'] != request.permission_receipt_sha256 or saved != qualify(store, principal, request.registered):
        raise PermissionError('The use permission does not bind this exact frozen packet')
    if request.use not in saved['body']['allowed_uses']:
        raise PermissionError('Evaluation, SFT, and RL permissions are separate. This use is not permitted.')
    return saved


def _remaining(episode, run):
    budget = episode['request']['limits']
    elapsed = (datetime.now(UTC) - datetime.fromisoformat(run['started_at_utc'])).total_seconds()
    return {'turns': max(0, budget['max_turns'] - run['counts']['turns']),
            'tool_calls': max(0, budget['max_tool_calls'] - run['counts']['tool_calls']),
            'seconds': max(0, budget['max_seconds'] - elapsed)}


def _retry(episode, request, operation):
    key = operation + ':' + request.request_id
    old = episode['requests'].get(key)
    if old is not None:
        if old['body'] != request.model_dump(mode='json', exclude_unset=True):
            raise FileExistsError('This request id already has a different body')
        if old['result'] is None:
            raise FileExistsError('The earlier request was interrupted. Stop this episode. It cannot execute again.')
        return old['result']
    if operation == 'step' and any(r['result'] is None for r in episode['requests'].values()):
        raise FileExistsError('An earlier request was interrupted. Finish this episode before starting another.')
    if request.expected_revision != episode['revision']:
        raise FileExistsError('Stale episode revision')
    return None


def _environment(episode=None):
    if (source_identity(_SOURCE_ROOT)['source_sha256'] != _ENVIRONMENT_SOURCE_SHA256
            or episode is not None and episode.get('environment_source_sha256') != _ENVIRONMENT_SOURCE_SHA256):
        raise CustodyError('The loaded episode environment differs from the source or episode version')


def _stop_path(store, episode_id):
    return _path(store, 'episodes', episode_id + '.stop.json')


def _apply_stop(store, episode, run):
    path = _stop_path(store, episode['episode_id'])
    if not path.exists():
        return False
    request = json.loads(_read_bytes(path))
    if run['stop_requested_at_utc'] is None:
        run['stop_requested_at_utc'] = request['requested_at_utc']
        run['owner_actions'].append(request['owner_action'])
    if run['status'] in agent.ACTIVE:
        agent._end(run, 'cancelled', 'stopped_by_owner',
                   'Stop acknowledged. The in-flight action resolved. No further tool call can start.')
    return True


def stop(store, principal, run, timing=None):
    episode_id = run['external_episode']
    with _locked(store, episode_id + '.control'):
        current = agent._load(store, run['measurement'], run['run_id'], runs.MODE)
        if current['status'] not in agent.ACTIVE:
            return {'acknowledged': (_stop_path(store, episode_id).exists()
                    and current['stop_requested_at_utc'] is not None and current['ending'] == 'stopped_by_owner'),
                    'message': current['detail'], 'run': agent.summary(current)}
        path = _stop_path(store, episode_id)
        evaluation._publish(path, json.loads(_read_bytes(path)) if path.exists() else {
            'requested_at_utc': agent._now(),
            'owner_action': agent._owner_action('stop', principal, run['measurement'], timing)})
        requested = json.loads(_read_bytes(path))
    try:
        with _locked(store, episode_id, blocking=False):
            episode = _read(store, episode_id)
            current = agent._load(store, run['measurement'], run['run_id'], runs.MODE)
            if current['status'] in agent.ACTIVE:
                _apply_stop(store, episode, current)
                agent._save(store, current)
            return {'acknowledged': (_stop_path(store, episode_id).exists()
                    and current['stop_requested_at_utc'] is not None and current['ending'] == 'stopped_by_owner'),
                    'message': current['detail'], 'run': agent.summary(current)}
    except BlockingIOError:
        current['stop_requested_at_utc'] = requested['requested_at_utc']
        return {'acknowledged': False, 'message': 'Stop recorded. The in-flight action is still running.',
                'run': agent.summary(current)}


def _final_notice(run):
    agent._step(run, 'harness', 'This is your final response. Only submit is executed now. ' + agent.mode_of(run).final)


def reset(store, principal, request):
    review._owner(principal)
    _environment()
    _permission(store, principal, request)
    reg, case, cell = _frozen(store, request.registered)
    packet = case['packets'][cell['arm']]
    arm = reg['request'][cell['arm']]
    decoding = reg['producer']['decoding'] | {'max_tokens': request.limits.max_output_tokens, 'seed': request.seed}
    if (request.policy.model != arm['model'] or request.policy.checkpoint_sha256 != arm['checkpoint']
            or request.policy.sampling_sha256 != grading.sha(decoding)
            or request.limits.max_output_tokens > request.max_seq_len):
        raise ValueError('Model, checkpoint, sampling digest, or sequence limit differs from the registered policy')
    if (request.packet_sha256 != case['packet_sha256'][cell['arm']] or request.seed != cell['seed']
            or request.limits.model_dump(mode='json') != packet['budget']):
        raise ValueError('Packet, seed, or limits differ from the frozen registration')
    with _locked(store):
        claim = _path(store, 'resets', principal.principal_id, request.request_id + '.json')
        body = request.model_dump(mode='json')
        if claim.exists():
            saved = json.loads(_read_bytes(claim))
            if saved['body'] != body or saved['identity'] != request.model_dump(mode='json', exclude_unset=True):
                raise FileExistsError('This reset request id already has a different body')
            _environment(saved['result'])
            _environment(_read(store, saved['result']['episode_id']))
            return saved['result']
        episode_id, run_id = 'episode-' + secrets.token_hex(12), 'run-' + secrets.token_hex(6)
        token = secrets.token_urlsafe(32)
        found, _, _ = review.measurement(store, case['measurement'])
        brief = {'system': packet['system'], 'task': packet['task'], 'tools': packet['tools'], 'task_source': 'decision task',
                 'decoding': decoding, 'fields': {'kind': runs.MODE.kind, 'external_episode': episode_id,
                 'decision_task': {'task_id': case['task_id'], 'task_sha256': case['task_sha256'], 'stage': case['grade_contract']['task']['stage']},
                 'grade_contract': case['grade_contract'], 'purpose_note': 'External software qualification. No scientific data use.'}}
        run = agent.new_run(found, principal, case['measurement'], agent.StartRequest(request_id=request.request_id, budget=request.limits),
                            runs.MODE, brief, request.policy.model, grading.sha(body), run_id)
        run.update(status='running', started_at_utc=agent._now())
        run['usage']['complete'] = False
        run['config']['environment_source_sha256'] = _ENVIRONMENT_SOURCE_SHA256
        run['config']['endpoint'] = 'external native sampler'
        run['config']['reasoning'] = 'Native assistant fields are preserved. The external sampler owns exact training tokens.'
        agent._step(run, 'system', packet['system'])
        agent._step(run, 'user', packet['task'])
        if request.limits.max_turns == 1:
            _final_notice(run)
        agent._save(store, run)
        episode = {'schema_version': 'gixrd-external-episode.v1', 'episode_id': episode_id, 'trainer': principal.principal_id,
                   'actor_token_sha256': agent._sha(token.encode()), 'request': body, 'revision': 0,
                   'environment_source_sha256': _ENVIRONMENT_SOURCE_SHA256,
                   'measurement': case['measurement'], 'run_id': run_id, 'requests': {}}
        result = {'schema_version': 'gixrd-episode-reset-result.v1', 'episode_id': episode_id, 'revision': 0, 'actor_token': token, 'packet_sha256': request.packet_sha256,
                  'tool_schema_sha256': grading.sha(packet['tools']), 'messages': agent.messages(run),
                  'environment_source_sha256': _ENVIRONMENT_SOURCE_SHA256,
                  'tools': packet['tools'], 'decoding': decoding, 'max_seq_len': request.max_seq_len, 'remaining': _remaining(episode, run), 'terminal': False, 'operational_status': 'running'}
        _write(store, episode)
        evaluation._publish(claim, {'body': body, 'identity': request.model_dump(mode='json', exclude_unset=True), 'result': result})
        return result


def _actor(episode, authorization):
    token = authorization.removeprefix('Bearer ') if authorization and authorization.startswith('Bearer ') else ''
    if not token or not hmac.compare_digest(agent._sha(token.encode()), episode['actor_token_sha256']):
        raise PermissionError('This credential has no authority for this episode')


def step(store, episode_id, authorization, request):
    with _locked(store, episode_id):
        episode = _read(store, episode_id)
        _actor(episode, authorization)
        _environment(episode)
        replay = _retry(episode, request, 'step')
        if replay is not None:
            return replay
        run = agent._load(store, episode['measurement'], episode['run_id'], runs.MODE)
        if run['config'].get('environment_source_sha256') != episode['environment_source_sha256']:
            raise CustodyError('Run environment differs from its episode')
        if run['status'] not in agent.ACTIVE:
            raise FileExistsError('The episode has ended')
        bound = Reset.model_validate(episode['request'])
        _frozen(store, bound.registered)
        permission = evaluation._read(_path(store, 'qualifications', bound.permission_receipt_sha256 + '.json'))
        if (permission['sha256'] != bound.permission_receipt_sha256 or bound.use not in permission['body']['allowed_uses']
                or permission['body']['packet_sha256'] != bound.packet_sha256
                or permission['body']['registered'] != bound.registered.model_dump(mode='json')):
            raise PermissionError('The exact episode use permission is unavailable')
        if request.tool_schema_sha256 != grading.sha(run['config']['tools']):
            raise ValueError('Tool schema digest mismatch')
        native = request.assistant_message.model_dump(mode='json', exclude_unset=True)
        if len(grading.raw(native)) > episode['request']['limits']['max_context_chars']:
            raise ValueError('Assistant message exceeds the context limit')
        ids = [c.id for c in request.assistant_message.tool_calls or ()]
        prior_ids = {c['tool_call_id'] for c in agent.calls(run)}
        refs = [s['sampler_ref'] for s in run['steps'] if 'sampler_ref' in s]
        if refs and (request.sampler_ref.session_id != refs[0]['session_id']
                     or request.sampler_ref.call_id in {r['call_id'] for r in refs}):
            raise ValueError('Sampler session must remain fixed and call IDs must be distinct')
        if len(ids) != len(set(ids)) or prior_ids.intersection(ids):
            raise ValueError('Tool call IDs must be unique within an episode')
        pending = {'body': request.model_dump(mode='json', exclude_unset=True), 'result': None}
        episode['requests']['step:' + request.request_id] = pending
        _write(store, episode)
        left = lambda: _remaining(episode, run)
        tool_left = lambda: {'responses_left': left()['turns'], 'tool_calls_left': left()['tool_calls'],
                             'seconds_left': round(left()['seconds'])}
        message_start = len(agent.messages(run))
        final = (run['counts']['turns'] + 1 == episode['request']['limits']['max_turns']
                 or run['counts']['tool_calls'] >= episode['request']['limits']['max_tool_calls'])
        turn = run['counts']['turns'] + 1
        run['counts']['turns'] = turn
        calls = []
        for n, call in enumerate(request.assistant_message.tool_calls or (), 1):
            try:
                args = json.loads(call.function.arguments)
            except ValueError:
                args = None
            calls.append({'index': n, 'turn': turn, 'tool_call_id': call.id, 'function_name': call.function.name,
                          'arguments_raw': call.function.arguments, 'arguments': args if isinstance(args, dict) else None,
                          'started_at_utc': None, 'ended_at_utc': None, 'outcome': None, 'observation': None, 'attempt': None})
        content = request.assistant_message.content
        agent._step(run, 'agent', content if isinstance(content, str) else '', turn=turn, tool_calls=calls,
                    native_assistant_message=native, sampler_ref=request.sampler_ref.model_dump(mode='json'), finish_reason=request.finish_reason)
        exhausted = left()['seconds'] < 1 or turn > episode['request']['limits']['max_turns']
        if len(grading.raw(agent.messages(run))) > episode['request']['limits']['max_context_chars']:
            exhausted = True
        for call in calls:
            with _locked(store, episode_id + '.control'):
                stopped = _apply_stop(store, episode, run)
                if (not stopped and run['submission'] is None and not exhausted
                        and request.finish_reason != 'length' and left()['seconds'] > 0):
                    call['started_at_utc'] = agent._now()
                    agent._save(store, run)
            if stopped:
                call.update(outcome='not_executed', observation='error: owner stop prevents execution.')
                continue
            if run['submission'] is not None or exhausted or request.finish_reason == 'length':
                call.update(outcome='not_executed', observation='error: submission, response limit, or episode budget prevents execution.')
                continue
            if left()['seconds'] <= 0:
                exhausted = True
                call.update(outcome='not_executed', observation='error: episode time budget is exhausted.')
                continue
            tool_exhausted = run['counts']['tool_calls'] >= episode['request']['limits']['max_tool_calls']
            try:
                observation, outcome, attempt = agent._tool(store, agent.agent_principal(run['run_id']), run['measurement'], run, call,
                    final or tool_exhausted, tool_left)
                run['counts']['tool_calls'] += 1
            except Exception as exc:
                observation, outcome, attempt = 'error: tool execution failed. The episode has ended.', 'failure', None
                agent._end(run, 'failed', 'tool_error', type(exc).__name__)
                exhausted = True
            call.update(ended_at_utc=agent._now(), observation=observation, outcome=outcome, attempt=attempt)
            if run['status'] in agent.ACTIVE:
                agent._save(store, run)
            if left()['seconds'] <= 0:
                exhausted = True
        with _locked(store, episode_id + '.control'):
            _apply_stop(store, episode, run)
            if request.finish_reason == 'length' and not exhausted:
                agent._step(run, 'harness', 'Your previous response reached the output token limit and was not executed. Respond more briefly.')
            if run['status'] in agent.ACTIVE:
                if run['submission'] is not None:
                    agent._end(run, 'completed', 'submitted', runs.MODE.submitted)
                elif exhausted or left()['turns'] <= 0:
                    agent._end(run, 'completed', 'budget_exhausted', 'The episode budget is exhausted.')
                elif not calls and request.finish_reason != 'length':
                    agent._end(run, 'completed', 'no_submission', 'The assistant ended without submission.')
            if run['status'] in agent.ACTIVE and (left()['turns'] == 1 or left()['tool_calls'] == 0):
                _final_notice(run)
            agent._save(store, run)
            if run['status'] not in agent.ACTIVE:
                original = grading.original(store, run)
                episode['original_receipt_sha256'] = grading.sha(original) if original is not None else None
            episode['revision'] += 1
            result = {'schema_version': 'gixrd-episode-step-result.v1', 'episode_id': episode_id, 'revision': episode['revision'], 'messages_delta': agent.messages(run)[message_start + 1:],
                      'remaining': left(), 'terminal': run['status'] not in agent.ACTIVE, 'operational_status': run['status']}
            pending['result'] = result
            _write(store, episode)
            return result


def finish(store, principal, episode_id, request):
    review._owner(principal)
    with _locked(store, episode_id):
        episode = _read(store, episode_id)
        if episode['trainer'] != principal.principal_id:
            raise PermissionError('Only the episode trainer can finish it')
        replay = _retry(episode, request, 'finish')
        if replay is not None:
            return replay
        with _locked(store, episode_id + '.control'):
            run = agent._load(store, episode['measurement'], episode['run_id'], runs.MODE)
            stopped = _apply_stop(store, episode, run)
            if run['status'] in agent.ACTIVE:
                agent._end(run, 'cancelled', 'stopped_by_owner', 'The trainer finished the episode.')
                agent._save(store, run)
            elif stopped and grading.original(store, run) is None:
                agent._save(store, run)
        original = grading.original(store, run)
        if original is None:
            raise FileExistsError('Original grade receipt unavailable. No reward can be returned.')
        trace_sha = agent._sha(_read_bytes(agent._dir(store, run['measurement'], runs.MODE) / (run['run_id'] + '.json')))
        evidence = {k: run.get(k) for k in ('measurement', 'run_id', 'status', 'ending', 'steps', 'attempts', 'submission')}
        if (original['run_sha256'] != trace_sha or original['evidence'] != evidence
                or original['original_identity'] != 'frozen_before_execution'
                or original['grade'] != grading.evaluate(original['contract'], run)
                or ('original_receipt_sha256' in episode and episode['original_receipt_sha256'] != grading.sha(original))):
            raise CustodyError('Original grade receipt differs from the frozen episode')
        grade = original['grade']
        scalar = grade['reward']
        reasons = _permission_reasons(store, episode)
        if request.sampler_artifact_sha256 is None:
            episode['sampler_unavailable'] = True
        if episode.get('sampler_unavailable'):
            reasons.append('sampler_artifact_unavailable')
        if grade['grading_eligibility'] != 'eligible' or scalar is None:
            reasons.append(grade['grading_eligibility'])
        eligible = not reasons
        result = {'schema_version': 'gixrd-episode-finish-result.v1', 'episode_id': episode_id, 'revision': episode['revision'], 'run_id': run['run_id'],
                  'measurement': run['measurement'], 'task_id': run['decision_task']['task_id'],
                  'packet_sha256': episode['request']['packet_sha256'], 'trace_sha256': trace_sha,
                  'environment_source_sha256': episode['environment_source_sha256'],
                  'permission_receipt_sha256': episode['request']['permission_receipt_sha256'], 'use': episode['request']['use'],
                  'policy': episode['request']['policy'], 'policy_identity': 'trainer_declared; native sampler verification required',
                  'synthetic_only': True, 'sampler_artifact_sha256': request.sampler_artifact_sha256,
                  'operational_status': run['status'], 'ending': run['ending'], 'original_grade_receipt': original,
                  'reward': {'eligible': eligible, 'scalar': scalar if eligible else None, 'grading_eligibility': grade['grading_eligibility'],
                             'receipt_sha256': grading.sha(original),
                             'ineligible_reasons': reasons},
                  'attempt_refs': [{'attempt_id': key, 'result_sha256': review.attempt(store, agent.agent_principal(run['run_id']), run['measurement'], key)[0].result_sha256} for key in run['attempts']]}
        episode['original_receipt_sha256'] = grading.sha(original)
        episode['requests']['finish:' + request.request_id] = {'body': request.model_dump(mode='json', exclude_unset=True), 'result': result}
        _write(store, episode)
        return result


def _permission_reasons(store, episode):
    request = episode['request']
    path = _path(store, 'qualifications', request['permission_receipt_sha256'] + '.json')
    if path.exists():
        permission = evaluation._read(path)
        if (permission['sha256'] == request['permission_receipt_sha256']
                and permission['body']['packet_sha256'] == request['packet_sha256']
                and permission['body']['registered'] == request['registered']
                and request['use'] in permission['body']['allowed_uses']):
            return []
    return ['use_permission_unavailable']


def admission(store, principal, episode_id, request):
    review._owner(principal)
    with _locked(store, episode_id):
        episode = _read(store, episode_id)
        if episode['trainer'] != principal.principal_id:
            raise PermissionError('Only the episode trainer can request admission')
        receipt = next((r['result'] for key, r in episode['requests'].items()
                        if key.startswith('finish:') and r['result'] is not None
                        and grading.sha(r['result']) == request.finish_receipt_sha256), None)
        if receipt is None:
            raise ValueError('No persisted finish receipt has this digest')
        _environment(episode)
        _frozen(store, Reset.model_validate(episode['request']).registered)
        reasons = list(receipt['reward']['ineligible_reasons'])
        reasons.extend(_permission_reasons(store, episode))
        if episode.get('sampler_unavailable'):
            reasons.append('sampler_artifact_unavailable')
        original = receipt['original_grade_receipt']
        run = agent._load(store, episode['measurement'], episode['run_id'], runs.MODE)
        if (grading.original(store, run) != original
                or grading.sha(original) != episode['original_receipt_sha256']):
            raise CustodyError('Original grade receipt differs from the frozen episode')
        return {'schema_version': 'gixrd-episode-admission.v1', 'episode_id': episode_id,
                'finish_receipt_sha256': request.finish_receipt_sha256,
                'environment_source_sha256': _ENVIRONMENT_SOURCE_SHA256,
                'checked_at_utc': agent._now(), 'eligible': receipt['reward']['eligible'] and not reasons,
                'ineligible_reasons': sorted(set(reasons))}


@router.get(API + '/contract')
def contract_route(principal: Authenticated):
    review._call(review._owner, principal)
    review._call(_environment)
    return {'schema_version': 'gixrd-training-contract.v1',
            'environment_source_sha256': _ENVIRONMENT_SOURCE_SHA256,
            'sampling_profile': 'native-training-v1', 'decoding': evaluation.decoding('native-training-v1')}


@router.post(API + '/qualify-synthetic', status_code=201)
def qualify_route(body: runs.RegisteredCell, store: Store, principal: Authenticated):
    return review._call(qualify, store, principal, body)


@router.post(API + '/reset', status_code=201)
def reset_route(body: Reset, store: Store, principal: Authenticated):
    return review._call(reset, store, principal, body)


@router.post(API + '/{episode_id}/step')
def step_route(episode_id: SafeID, body: Step, store: Store, authorization: Annotated[str | None, Header()] = None):
    return review._call(step, store, episode_id, authorization, body)


@router.post(API + '/{episode_id}/finish')
def finish_route(episode_id: SafeID, body: Finish, store: Store, principal: Authenticated):
    return review._call(finish, store, principal, episode_id, body)


@router.post(API + '/{episode_id}/admission')
def admission_route(episode_id: SafeID, body: Admission, store: Store, principal: Authenticated):
    return review._call(admission, store, principal, episode_id, body)


from .gixrd_corrections import ExportRequest, SelectionRequest
from .labels import LabelStore, PermissionRequest


@router.post(review.API + '/corrections/consent', status_code=201)
def correction_consent(body: PermissionRequest, store: Store, principal: Authenticated):
    return review._call(LabelStore(store).record_correction_permission, principal, body)


@router.post(review.API + '/{m:hex64}/agent-runs/{run_id}/corrections/data-review', status_code=201)
def correction_packet(m: str, run_id: str, body: SelectionRequest, store: Store, principal: Authenticated):
    from .gixrd_corrections import freeze
    return review._call(freeze, store, principal, m, run_id, body)


@router.post(API + '/corrections/export')
def correction_export(store: Store, principal: Authenticated, body: dict | None = None):
    from .gixrd_corrections import export
    review._call(review._owner, principal)
    if not body:
        raise HTTPException(403, 'An exact approved correction selection is required')
    return review._call(export, store, principal, review._call(ExportRequest.model_validate, body))
