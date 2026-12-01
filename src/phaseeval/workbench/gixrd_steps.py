"""Deterministic checks of the steps a GIXRD agent run was explicitly told to take.

The requirements come from the run's own recorded system prompt (trace step 0, bound by
config.system_prompt_sha256), never from a rule added later. The prompt, with its budget numbers
normalized, must equal a template this module knows exactly; any other prompt has an unknown
contract and is neither passed nor failed. The known templates say: "Inspect the measurement
context, the native profile and the supplied reference positions.", "Choose the analysis settings and
run the analysis." and "Then call submit once, for the attempt your conclusions describe." So a run
needs the three inspections, a successful analysis bound to a stored attempt of the run, and one
accepted submission bound to its attempt and result. Comparing attempts is optional, and a refused
submit that the agent corrected is not a failure.

Harness 3 also says: "submit is refused until a read_profile call of an earlier response has returned
native rows inside the analyzed region of the submitted attempt." Its runs are checked for that with
the submit gate's own row and region functions (gixrd_agent.rows_received, analyzed_region); runs
of harness 1 and 2 were not told it and are not checked for it.

A requirement is met by evidence the agent actually received: a complete, well-formed tool result
recorded before the response that submitted, whichever tool returned it. A tool name, a refused or
unexecuted call, an empty or malformed result, a clipped result or a mention in the agent's text
meets nothing. These checks say whether recorded steps happened. They are not scientific
acceptance, a reward, a judge verdict or data-use permission.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable
from typing import Annotated, Literal, NamedTuple

from pydantic import Field

from .model import Digest, Record, SafeID

CallKey = Annotated[str, Field(pattern=r'^\d+\.\d+$')]  # "<model response>.<call>", as gixrd_routing names calls
BUDGET_LINE = re.compile(r'^You have at most \d+ responses and \d+ tool calls in \d+ seconds\. ', re.M)
INSPECT = 'Inspect the measurement context, the native profile and the supplied reference positions.'
ANALYZE = ('Choose the analysis settings and run the analysis. Change settings or references when the evidence calls for it, '
           'and compare your own attempts.')
SUBMIT = 'Then call submit once, for the attempt your conclusions describe. Submission ends the run.'
GATE = ('submit is refused until a read_profile call of an earlier response has returned native rows inside the analyzed region '
        'of the submitted attempt.')
SCOPE = 'Recorded-step compliance only. Not scientific acceptance, a judge verdict, a reward or data-use permission.'


class Requirement(Record):
    key: SafeID
    title: str
    instruction: str  # the recorded prompt sentence that asks for it


class StepContract(Record):
    """The requirements of one exact system-prompt template, budget numbers normalized."""
    template_sha256: Digest
    harness_versions: tuple[str, ...]  # the harness versions that sent this template
    requirements: tuple[Requirement, ...]


REQUIREMENTS = (Requirement(key='measurement_context', title='Measurement context', instruction=INSPECT),
                Requirement(key='native_profile', title='Native profile', instruction=INSPECT),
                Requirement(key='supplied_references', title='Supplied reference positions', instruction=INSPECT),
                Requirement(key='analysis', title='Analysis run', instruction=ANALYZE),
                Requirement(key='submission', title='Accepted submission', instruction=SUBMIT))
IN_REGION = Requirement(key='native_profile_in_region', title='Native rows in the analyzed region', instruction=GATE)
# Harness 1 and 2 sent the first template; harness 3 adds the submit-gate sentence; harness 4 adds the
# structure search and the absent-line and coverage scope lines, and asks for the same steps as 3:
# the structure search is offered, not required. A prompt change in gixrd_agent makes a new
# template, which stays unknown until its contract is added here.
CONTRACTS = (StepContract(template_sha256='3d11dc67d6b7a5bba836e4bf122bc58f54c689c0eeaa6165315cc70b78d86321',
                          harness_versions=('1', '2'), requirements=REQUIREMENTS),
             StepContract(template_sha256='e7dae8eb0c608f51dff745c27196ff0fc1290d3731297e0ac7b5a3f6c94a5c0f',
                          harness_versions=('3',), requirements=(*REQUIREMENTS, IN_REGION)),
             StepContract(template_sha256='0fe0e57640dd08e7509b3ba2fe62e3cdefdea6fa822242aa44b48d9b25895f0d',
                          harness_versions=('4',), requirements=(*REQUIREMENTS, IN_REGION)),
             StepContract(template_sha256='f53b4daa4784267b5c841f568dd08e6adff8d3e6a2cc018ef7147baaa613c72a',
                          harness_versions=('4',), requirements=(*REQUIREMENTS, IN_REGION)))


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _text(x) -> bool:
    return isinstance(x, str) and bool(x.strip())


def _context(v: dict) -> bool:
    return isinstance(v.get('specimen'), dict) and _text(v['specimen'].get('label')) and _text(v.get('question')) \
        and 'geometry' in v and (v['geometry'] is None or isinstance(v['geometry'], dict) and bool(v['geometry']))


def _row(r) -> bool:  # [row, x, q, intensity], as read_profile returns them
    return isinstance(r, list) and len(r) == 4 and isinstance(r[0], int) and not isinstance(r[0], bool) and r[0] >= 0 and all(map(_number, r[1:]))


def _profile(v: dict) -> bool:
    return isinstance(v.get('rows'), list) and len(v['rows']) > 0 and all(map(_row, v['rows']))


def _reflection(r) -> bool:
    return isinstance(r, dict) and _number(r.get('d_angstrom')) and r['d_angstrom'] > 0


def _references(v: dict) -> bool:
    phases = v.get('phases')
    return (isinstance(phases, list) and len(phases) > 0 and any(p.get('reflections') for p in phases if isinstance(p, dict))
            and all(isinstance(p, dict) and _text(p.get('id')) and isinstance(p.get('reflections'), list) and all(map(_reflection, p['reflections']))
                    for p in phases))


# What each requirement's evidence is in a complete, parsed result. PRODUCERS name the tools that
# normally return it, so their failed, refused, empty or clipped calls are reported; any other tool
# returning the same complete evidence counts.
def _digest(x) -> bool:
    return isinstance(x, str) and re.fullmatch(r'[0-9a-f]{64}', x) is not None


def _analysis(v: dict) -> bool:  # gixrd_agent._attempt_view: the attempt analyze stored and its result
    return _digest(v.get('attempt')) and _digest(v.get('result_sha256')) and isinstance(v.get('settings'), dict) \
        and isinstance(v.get('peaks'), list) and isinstance(v.get('references'), list)


EVIDENCE = {'measurement_context': _context, 'native_profile': _profile, 'supplied_references': _references, 'analysis': _analysis}
PRODUCERS = {'measurement_context': 'get_measurement', 'native_profile': 'read_profile', 'supplied_references': 'get_references',
             'analysis': 'analyze', 'submission': 'submit', 'native_profile_in_region': 'read_profile'}


class Evidence(NamedTuple):
    """What the store says about this run's attempts, as the harness computed it."""
    region: Callable[[str], set[int]]  # attempt -> the profile rows the analyzer selects (submit's gate)
    result: Callable[[str], str]  # attempt -> its stored result_sha256; LookupError when not a stored attempt of this run
CallState = Literal['received', 'accepted', 'after_submit', 'empty', 'clipped', 'outside_region', 'unbound', 'refused', 'failed', 'not_executed',
                    'unfinished']
STATE_TEXT = {'received': 'received', 'after_submit': 'received only in or after the submitting response', 'empty': 'returned no such evidence',
              'clipped': 'clipped before the result was complete', 'outside_region': 'returned rows outside the analyzed region',
              'accepted': 'accepted', 'unbound': 'not bound to a stored attempt and result of this run',
              'refused': 'refused', 'failed': 'failed', 'not_executed': 'not executed', 'unfinished': 'not finished'}
CLIPPED = '[clipped at '  # gixrd_agent._tool's marker for an observation cut at MAX_OBSERVATION_CHARS


class TriedCall(Record):
    call: CallKey
    function_name: str
    state: CallState


class StepCheck(Record):
    requirement: SafeID
    title: str
    status: Literal['pass', 'fail', 'not_applicable']  # not_applicable: the gate of a run that never submitted
    evidence: tuple[CallKey, ...]  # calls whose received result meets it
    tried: tuple[TriedCall, ...]  # every call that returned or was asked to return this evidence
    summary: str


class StepReport(Record):
    schema_version: Literal['gixrd-step-checks.v1'] = 'gixrd-step-checks.v1'
    status: Literal['pass', 'fail', 'unknown']
    template_sha256: Digest | None
    harness_version: str | None
    instruction: str | None
    submitted_in: CallKey | None  # the submitting call; evidence must come from an earlier response
    checks: tuple[StepCheck, ...]
    reason: str
    scope: Literal[SCOPE] = SCOPE  # type: ignore[valid-type]


def template_sha256(prompt: str) -> str:
    return hashlib.sha256(BUDGET_LINE.sub('<budget> ', prompt).encode()).hexdigest()


def _calls(run: dict) -> list[dict]:
    return [c for s in run['steps'] if s['source'] == 'agent' for c in s['tool_calls']]


def _key(call: dict) -> str:
    return f'{call["turn"]}.{call["index"]}'


def _parsed(observation: str | None) -> dict | None:
    try:
        value = json.loads(observation or '')
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _carries(requirement: str, observation: str | None) -> bool:
    """Only a complete result counts: a clipped or malformed one never supplies evidence."""
    value = _parsed(observation)
    return value is not None and EVIDENCE[requirement](value)


def _state(call: dict, requirement: str, deadline: int | None) -> CallState:
    outcome = call['outcome']
    if outcome is None:
        return 'unfinished'
    if outcome != 'success':
        return {'rejected': 'refused', 'failure': 'failed'}.get(outcome, 'not_executed')
    if not _carries(requirement, call['observation']):
        return 'clipped' if _parsed(call['observation']) is None and CLIPPED in (call['observation'] or '') else 'empty'
    return 'received' if deadline is None or call['turn'] < deadline else 'after_submit'


def _stored_result(evidence: Evidence, attempt: str) -> str | None:
    try:
        return evidence.result(attempt)
    except LookupError:  # not a stored attempt this run's agent made. A custody failure is raised, never charged to the agent.
        return None


def _bound(run: dict, call: dict, attempt, result, evidence: Evidence) -> bool:
    """The call names a stored attempt of this run whose stored result is the one the agent was shown."""
    return call.get('attempt') == attempt and attempt in (run.get('attempts') or ()) and _stored_result(evidence, attempt) == result


def _analysis_check(run: dict, calls: list[dict], deadline: int | None, evidence: Evidence) -> StepCheck:
    req = next(r for r in REQUIREMENTS if r.key == 'analysis')
    tried = []
    for c in calls:
        if c['function_name'] != 'analyze' and not _carries('analysis', c['observation']):
            continue
        state = _state(c, 'analysis', deadline)
        if state in ('received', 'after_submit'):
            view = _parsed(c['observation'])
            if not _bound(run, c, view['attempt'], view['result_sha256'], evidence):
                state = 'unbound'
        tried.append(TriedCall(call=_key(c), function_name=c['function_name'], state=state))
    return _result(req, tried, 'received')


def _submission_check(run: dict, calls: list[dict], submit: dict | None, evidence: Evidence) -> StepCheck:
    """The one accepted submit: run.submission, its successful call and the attempt and result it names."""
    req = next(r for r in REQUIREMENTS if r.key == 'submission')
    submission = run.get('submission') or {}
    tried = []
    for c in calls:
        if c['function_name'] != 'submit':
            continue
        view = _parsed(c['observation'])
        if c['outcome'] is None:
            state = 'unfinished'
        elif c['outcome'] != 'success':
            state = {'rejected': 'refused', 'failure': 'failed'}.get(c['outcome'], 'not_executed')  # a refused submit the agent may correct
        elif view is None:
            state = 'clipped' if CLIPPED in (c['observation'] or '') else 'empty'
        else:  # a successful, complete submit result: accepted only as the run's bound submission
            accepted = (c is submit and view.get('submitted') is True and view.get('attempt') == submission.get('attempt')
                        and run.get('ending') == 'submitted' and _bound(run, c, submission.get('attempt'), submission.get('result_sha256'), evidence))
            state = 'accepted' if accepted else 'unbound'
        tried.append(TriedCall(call=_key(c), function_name=c['function_name'], state=state))
    return _result(req, tried, 'accepted')


def _result(req: Requirement, tried: list[TriedCall], good: str) -> StepCheck:
    evidence = tuple(t.call for t in tried if t.state == good)
    if evidence:
        summary = f'{STATE_TEXT[good].capitalize()} in call {evidence[0]}' + (f' and {len(evidence) - 1} more.' if len(evidence) > 1 else '.')
    elif tried:
        summary = f'Not {STATE_TEXT[good]}: ' + '; '.join(f'{t.function_name} {t.call} {STATE_TEXT[t.state]}' for t in tried) + '.'
    else:
        summary = f'Not {STATE_TEXT[good]}: no {PRODUCERS[req.key]} call or other result carries it.'
    return StepCheck(requirement=req.key, title=req.title, status='pass' if evidence else 'fail', evidence=evidence, tried=tuple(tried), summary=summary)


def _in_region(run: dict, calls: list[dict], deadline: int | None, region: Callable[[str], set[int]]) -> StepCheck:
    """Harness 3's submit gate, from the gate's own functions: rows of earlier, successful, unclipped
    read_profile pages inside the submitted attempt's analyzed region."""
    from . import gixrd_agent as ga  # the harness that defines the gate
    tried = [c for c in calls if c['function_name'] == 'read_profile']
    attempt = (run.get('submission') or {}).get('attempt')
    if deadline is None or attempt is None:
        return StepCheck(requirement=IN_REGION.key, title=IN_REGION.title, status='not_applicable', evidence=(),
                         tried=tuple(TriedCall(call=_key(c), function_name=c['function_name'], state=_state(c, 'native_profile', None)) for c in tried),
                         summary='The run made no submission, so the submit gate does not apply.')
    received = {_key(c) for c in tried if _state(c, 'native_profile', deadline) == 'received'}
    # Validate recorded pages before the harness extractor reads their row numbers.
    validated = run | {'steps': [s | {'tool_calls': [c for c in s['tool_calls'] if _key(c) in received]}
                                if s['source'] == 'agent' else s for s in run['steps']]}
    rows, inside = ga.rows_received(validated, deadline), region(attempt)
    states = []
    for c in tried:
        state = _state(c, 'native_profile', deadline)
        if state == 'received' and not rows.get(_key(c), set()) & inside:
            state = 'outside_region'
        states.append(TriedCall(call=_key(c), function_name=c['function_name'], state=state))
    evidence = tuple(t.call for t in states if t.state == 'received')
    summary = (f'Received in call {evidence[0]}.' if evidence else
               'Not received: ' + ('; '.join(f'{t.function_name} {t.call} {STATE_TEXT[t.state]}' for t in states) or 'no read_profile call') + '.')
    return StepCheck(requirement=IN_REGION.key, title=IN_REGION.title, status='pass' if evidence else 'fail', evidence=evidence,
                     tried=tuple(states), summary=summary)


def _unknown(reason: str, template: str | None, harness: str | None) -> StepReport:
    return StepReport(status='unknown', template_sha256=template, harness_version=harness, instruction=None, submitted_in=None, checks=(),
                      reason=reason + ' Required steps cannot be checked, so they are neither passed nor failed.')


def check(run: dict, evidence: Evidence | None = None) -> StepReport:
    """The step checks of one recorded run: the run record, bound to the store through evidence.
    Without evidence a known contract cannot be checked, so the call is refused."""
    cfg = run.get('config') or {}
    harness = cfg.get('harness_version')
    steps = run.get('steps') or []
    prompt = steps[0].get('message') if steps and steps[0].get('source') == 'system' else None
    if not isinstance(prompt, str):
        return _unknown('The run records no system prompt.', None, harness)
    if hashlib.sha256(prompt.encode()).hexdigest() != cfg.get('system_prompt_sha256'):
        return _unknown('The recorded system prompt differs from the digest in the run configuration.', None, harness)
    template = template_sha256(prompt)
    contract = next((c for c in CONTRACTS if c.template_sha256 == template), None)
    if contract is None:
        return _unknown(f'The system prompt of this run (harness {harness}) is not a template the step policy knows.', template, harness)
    if evidence is None:
        raise ValueError('The stored attempts of the run are needed to check its analysis and submission')
    calls = _calls(run)
    submission = run.get('submission') or {}
    submit = next((c for c in calls if submission and c['tool_call_id'] == submission.get('tool_call_id')), None)
    deadline = submit['turn'] if submit else None
    checks = []
    for req in contract.requirements:
        if req.key == IN_REGION.key:
            checks.append(_in_region(run, calls, deadline, evidence.region))
        elif req.key == 'analysis':
            checks.append(_analysis_check(run, calls, deadline, evidence))
        elif req.key == 'submission':
            checks.append(_submission_check(run, calls, submit, evidence))
        else:
            checks.append(_result(req, [TriedCall(call=_key(c), function_name=c['function_name'], state=_state(c, req.key, deadline))
                                        for c in calls if c['function_name'] == PRODUCERS[req.key] or _carries(req.key, c['observation'])], 'received'))
    failed = {c.requirement for c in checks if c.status == 'fail'}
    inspect = [c.title.lower() for c in checks if c.requirement in failed and c.requirement in ('measurement_context', 'native_profile', 'supplied_references')]
    when = ' before it submitted' if submit else ''
    reason = ' '.join(filter(None, (
        inspect and f'The prompt told the agent to inspect the {", ".join(inspect)}. {"It" if len(inspect) == 1 else "They"} did not reach the agent{when}.',
        'analysis' in failed and f'The prompt told the agent to run the analysis. No successful analysis bound to a stored attempt of this run is recorded{when}.',
        'submission' in failed and 'The prompt told the agent to submit its conclusions. No accepted submission is recorded.',
        IN_REGION.key in failed and 'The prompt required native rows inside the analyzed region of the submitted attempt before submit. None reached the agent.'))) \
        or f'Every step the prompt required is recorded{when}.'
    return StepReport(status='fail' if failed else 'pass', template_sha256=template, harness_version=harness,
                      instruction=' '.join(dict.fromkeys(r.instruction for r in contract.requirements)),
                      submitted_in=_key(submit) if submit else None, checks=tuple(checks), reason=reason)


def flagged(report: StepReport | None) -> tuple[str, ...]:
    """The calls a failed check names, then the submitting call: where the owner looks first."""
    if report is None or report.status != 'fail':
        return ()
    keys = [t.call for c in report.checks if c.status == 'fail' for t in c.tried]
    return tuple(dict.fromkeys(keys + ([report.submitted_in] if report.submitted_in else [])))
