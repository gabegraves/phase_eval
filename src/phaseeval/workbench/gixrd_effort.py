"""Owner-only GIXRD effort collection. Measurements grant no data-use authority."""
from __future__ import annotations

from datetime import datetime
from collections import defaultdict
import hashlib
import json
from statistics import median
from typing import Annotated, Literal

from detrix_platform.verify.stats import paired_bootstrap_ci
from fastapi import APIRouter
from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from phaseeval.api.routes.attempts import Authenticated, Store
from . import gixrd_review as review, gixrd_tasks as tasks, gixrd_task_runs as runs, review_sessions
from .model import Digest, OptionalTiming, Record, SafeID, canonical_bytes
from .store import CustodyError, _publish_once, _read_bytes

router = APIRouter(tags=['gixrd effort'])
API = review.API + '/effort'
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]
Condition = Literal['assisted', 'unassisted']


class Assignment(Record):
    assignment_id: SafeID
    measurement: Digest
    task_id: SafeID
    task_sha256: Digest
    reviewer: SafeID
    order: tuple[Condition, Condition]

    @model_validator(mode='after')
    def distinct(self):
        if set(self.order) != {'assisted', 'unassisted'}:
            raise ValueError('Each assignment needs both conditions in order')
        return self


class ProtocolRequest(Record):
    title: Text
    full_analysis_scope: Text
    accepted_quality_rule: Text
    normal_tools: tuple[Text, ...] = Field(min_length=1)
    general_assistant: Text
    assisted_tools: tuple[Text, ...] = Field(min_length=1)
    external_work_method: Text
    compute_usage_method: Text
    assignments: tuple[Assignment, ...] = Field(min_length=2, max_length=1000)

    @model_validator(mode='after')
    def counterbalanced(self):
        if len({a.assignment_id for a in self.assignments}) != len(self.assignments):
            raise ValueError('Assignment identities must be unique')
        if len({(a.measurement, a.task_sha256, a.reviewer) for a in self.assignments}) != len(self.assignments):
            raise ValueError('Each matched specimen, task and reviewer has one assignment')
        if {a.order[0] for a in self.assignments} != {'assisted', 'unassisted'}:
            raise ValueError('Counterbalance the condition order across assignments')
        return self


class Protocol(Record):
    schema_version: Literal['gixrd-effort-protocol.v1'] = 'gixrd-effort-protocol.v1'
    protocol_id: SafeID
    proposal: ProtocolRequest
    synthetic: bool
    proposed_by: SafeID
    proposed_at_utc: AwareDatetime
    status: Literal['proposed'] = 'proposed'
    data_use: Literal['none granted'] = 'none granted'


class Start(Record):
    schema_version: Literal['gixrd-effort-start.v1'] = 'gixrd-effort-start.v1'
    protocol_sha256: Digest
    assignment_id: SafeID
    condition: Condition
    reviewer: SafeID
    started_at_utc: AwareDatetime
    checkpoints: tuple[review_sessions.ReviewSession, ...]


class ExternalWork(Record):
    work_id: SafeID
    category: Literal['analysis', 'correction', 'inspection', 'escalation', 'manual_completion']
    started_at_utc: AwareDatetime
    ended_at_utc: AwareDatetime
    active_seconds: Seconds
    tool: Text
    evidence: Text

    @model_validator(mode='after')
    def bounded(self):
        elapsed = (self.ended_at_utc - self.started_at_utc).total_seconds()
        if elapsed < self.active_seconds:
            raise ValueError('External active work must fit inside its recorded interval')
        return self


class ComputeUsage(Record):
    input_tokens: Annotated[int, Field(ge=0, strict=True)] | None
    output_tokens: Annotated[int, Field(ge=0, strict=True)] | None
    gpu_seconds: Seconds | None
    cost: Seconds | None
    currency: Literal['USD'] = 'USD'
    evidence: Text


class CompletionRequest(Record):
    analysis_attempt: Digest
    quality_judgment: Digest | None
    run_id: SafeID | None = None
    browser_correction_seconds: Seconds
    external_work: tuple[ExternalWork, ...] = Field(max_length=1000)
    full_effort_evidence: Text
    compute: ComputeUsage
    manual_completion: Annotated[bool, Field(strict=True)] | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode='after')
    def distinct_external(self):
        if len({w.work_id for w in self.external_work}) != len(self.external_work):
            raise ValueError('External work identities must be unique')
        ordered = sorted(self.external_work, key=lambda w: w.started_at_utc)
        if any(a.ended_at_utc > b.started_at_utc for a, b in zip(ordered, ordered[1:])):
            raise ValueError('External work intervals must not overlap')
        return self


class Completion(Record):
    schema_version: Literal['gixrd-effort-completion.v1', 'gixrd-effort-completion.v2', 'gixrd-effort-completion.v3'] = 'gixrd-effort-completion.v3'
    start_sha256: Digest
    request: CompletionRequest
    ended_at_utc: AwareDatetime
    checkpoints: tuple[review_sessions.ReviewSession, ...]
    # Empty accounting fields must preserve existing v1 record hashes.
    browser_accounting_incomplete: bool = Field(default=False, exclude_if=lambda v: not v)
    excluded_review_ids: tuple[SafeID, ...] = Field(default=(), exclude_if=lambda v: not v)
    browser_active_seconds: Seconds
    external_active_seconds: Seconds
    full_analysis_active_seconds: Seconds
    correction_active_seconds: Seconds
    turnaround_seconds: Seconds
    evidence_links: dict[str, str]
    source_sha256: dict[str, Digest]
    accepted_quality: Literal['pending'] = Field(default='pending', description=(
        'Quality at completion time. This immutable field stays pending. '
        'The summary trial quality_outcome gives the current decision from quality_history.'))
    data_use: Literal['none granted'] = 'none granted'


class QualityRequest(Record):
    timing: OptionalTiming
    decision_id: SafeID
    protocol_sha256: Digest
    completion_sha256: Digest
    result_sha256: Digest
    judgment_evidence: tuple[Digest, ...] = Field(min_length=1, max_length=200)
    outcome: Literal['accepted', 'rejected', 'cannot_assess', 'retracted']
    reason: Text
    supersedes: Digest | None = None
    wrong_definitive: Annotated[bool, Field(strict=True)] | None = Field(default=None, exclude_if=lambda v: v is None)


class QualityDecision(Record):
    schema_version: Literal['gixrd-effort-quality.v1', 'gixrd-effort-quality.v2'] = 'gixrd-effort-quality.v2'
    request: QualityRequest
    reviewer: SafeID
    recorded_at_utc: AwareDatetime
    revision: Annotated[int, Field(ge=1)]
    source_sha256: dict[str, Digest]
    scientific_qualification: Literal['unestablished'] = 'unestablished'
    data_use: Literal['none granted'] = 'none granted'


def _path(store, *parts):
    return review._dir(store, 'effort', *parts)


def _save(path, record):
    raw = canonical_bytes(record)
    envelope = {'sha256': hashlib.sha256(raw).hexdigest(), 'record': record.model_dump(mode='json')}
    data = (json.dumps(envelope, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
    if not _publish_once(path, data) and _read_bytes(path) != data:
        raise FileExistsError('This immutable effort record already has different contents')
    return envelope


def _load(path, model):
    if not path.exists():
        raise LookupError('No effort record with this identity')
    envelope = json.loads(_read_bytes(path))
    record = model.model_validate(envelope['record'])
    if hashlib.sha256(canonical_bytes(record)).hexdigest() != envelope['sha256']:
        raise CustodyError('Effort record digest mismatch')
    return envelope['sha256'], record


def protocol(store, protocol_id):
    return _load(_path(store, 'protocols', protocol_id + '.json'), Protocol)


def register(store, principal, protocol_id, request):
    review._owner(principal)
    with review._LOCK:
        path = _path(store, 'protocols', protocol_id + '.json')
        if path.exists():
            digest, saved = protocol(store, protocol_id)
            if saved.proposal != request:
                raise FileExistsError('The proposed protocol is immutable. Use a new protocol identity')
            return {'sha256': digest, 'record': saved.model_dump(mode='json')}
        synthetic = []
        for a in request.assignments:
            found, _, _ = review.measurement(store, a.measurement, False)
            _, task_sha = tasks.task(store, a.measurement, a.task_id)
            if task_sha != a.task_sha256:
                raise ValueError('The assignment must bind the exact task digest')
            synthetic.append(found.specimen.synthetic)
        if len(set(synthetic)) != 1:
            raise ValueError('Keep synthetic demonstrations separate from human measurements')
        saved = Protocol(protocol_id=protocol_id, proposal=request, synthetic=synthetic[0],
                         proposed_by=principal.principal_id, proposed_at_utc=store._clock())
        return _save(path, saved)


def _assignment(saved, assignment_id):
    found = next((a for a in saved.proposal.assignments if a.assignment_id == assignment_id), None)
    if found is None:
        raise LookupError('No assignment in this protocol')
    return found


def _checkpoints(store, assignment):
    quality_ids = set()
    for path in _path(store, 'trials').glob('*/*/*/quality/*.json'):
        _, decision = _load(path, QualityDecision)
        timing = decision.request.timing
        if decision.reviewer == assignment.reviewer and timing is not None and timing.snapshot == assignment.measurement:
            quality_ids.add(timing.review_id)
    return tuple(s for s in review_sessions.sessions(store.root, 'gixrd', assignment.reviewer)
                 if s.timing.snapshot == assignment.measurement and s.timing.review_id not in quality_ids)


def _trial(store, protocol_id, assignment_id, condition, name):
    return _path(store, 'trials', protocol_id, assignment_id, condition, name + '.json')


def begin(store, principal, protocol_id, assignment_id, condition):
    review._owner(principal)
    with review._LOCK:
        digest, saved = protocol(store, protocol_id)
        a = _assignment(saved, assignment_id)
        if a.reviewer != principal.principal_id:
            raise PermissionError('Only the assigned reviewer can record this measurement')
        path = _trial(store, protocol_id, assignment_id, condition, 'start')
        if path.exists():
            sha, existing = _load(path, Start)
            return {'sha256': sha, 'record': existing.model_dump(mode='json')}
        if condition == a.order[1] and not _trial(store, protocol_id, assignment_id, a.order[0], 'completion').exists():
            raise ValueError('Complete the first assigned condition before the second')
        for other in _path(store, 'trials').glob('*/*/*/start.json'):
            _, started = _load(other, Start)
            if started.reviewer == a.reviewer and not other.with_name('completion.json').exists():
                raise ValueError('Complete the active effort measurement before starting another')
        record = Start(protocol_sha256=digest, assignment_id=assignment_id, condition=condition,
                       reviewer=a.reviewer, started_at_utc=store._clock(), checkpoints=_checkpoints(store, a))
        return _save(path, record)


def _effort(start, checkpoints):
    previous = {(s.principal_id, s.timing.review_id): s.timing.active_seconds for s in start.checkpoints}
    total = 0.0
    excluded = []
    for session in checkpoints:
        t = session.timing
        gained = max(0, t.active_seconds - previous.get((session.principal_id, t.review_id), 0))
        if t.ended_at_utc <= start.started_at_utc:
            continue
        # ponytail: exclude straddling sessions until checkpoints establish activity after trial start.
        if t.started_at_utc < start.started_at_utc and gained > 0:
            excluded.append(t.review_id)
            continue
        total += gained
    return total, tuple(excluded)


def _sources(store, principal, a, condition, request, start, now):
    if (start.assignment_id, start.condition, start.reviewer) != (a.assignment_id, condition, a.reviewer):
        raise CustodyError('Trial identity differs from its assigned condition')
    _, task_sha = tasks.task(store, a.measurement, a.task_id)
    if task_sha != a.task_sha256:
        raise ValueError('The current task differs from the frozen protocol')
    review.measurement(store, a.measurement)
    attempt, _ = review.attempt(store, principal, a.measurement, request.analysis_attempt)
    if not start.started_at_utc <= attempt.created_at_utc <= now:
        raise ValueError('Analysis attempt must be created inside this effort measurement')
    links = {'measurement': review.API + '/' + a.measurement,
             'attempt': review.API + '/' + a.measurement + '/attempts/' + request.analysis_attempt}
    sources = {'measurement': a.measurement, 'task': a.task_sha256, 'analysis_attempt': request.analysis_attempt,
               'analysis_result': attempt.result_sha256}
    if request.quality_judgment is not None:
        judgment = dict(review._judgments(store, a.measurement, a.reviewer)).get(request.quality_judgment)
        if (judgment is None or judgment.attempt != request.analysis_attempt
                or judgment.result_sha256 != attempt.result_sha256):
            raise ValueError('Quality evidence must name a saved expert judgment on this exact result')
        sources['quality_judgment'] = request.quality_judgment
        links['judgments'] = review.API + '/' + a.measurement + '/judgments'
    if condition == 'unassisted' and request.run_id is not None:
        raise ValueError('Unassisted work cannot cite an agent run')
    if request.run_id is not None:
        run = runs.read(store, principal, a.measurement, request.run_id)
        if not start.started_at_utc <= datetime.fromisoformat(run['created_at_utc']) <= now:
            raise ValueError('Run must be created inside this effort measurement')
        if run['status'] not in ('completed', 'failed', 'cancelled', 'interrupted'):
            raise ValueError('Run evidence requires a terminal run')
        if (run['decision_task']['task_sha256'], run['decision_task']['task_id']) != (a.task_sha256, a.task_id) or run.get('original_grade') is None:
            raise ValueError('Run evidence needs this exact task and an immutable original grade')
        run_raw = _read_bytes(review._dir(store, 'task-runs', a.measurement, request.run_id + '.json'))
        grade_raw = _read_bytes(review._dir(store, 'task-grades', a.measurement, request.run_id, 'original.json'))
        sources['run'] = hashlib.sha256(run_raw).hexdigest()
        sources['original_grade'] = hashlib.sha256(grade_raw).hexdigest()
        if run['original_grade']['run_sha256'] != sources['run']:
            raise ValueError('Run evidence differs from its immutable original grade')
        links['run_and_original_grade'] = review.API + '/' + a.measurement + '/task-runs/' + request.run_id
        key, ancestor = request.analysis_attempt, attempt
        seen = set()
        while key not in run['attempts']:
            if key in seen or ancestor.parent is None or ancestor.actor.principal_type != 'user' or ancestor.actor.principal_id != a.reviewer:
                raise ValueError('Final analysis must belong to this run or its executed human correction lineage')
            seen.add(key)
            key = ancestor.parent
            ancestor, _ = review.attempt(store, principal, a.measurement, key)
        if ancestor.actor.principal_type != 'agent' or ancestor.actor.principal_id != run['agent_principal_id']:
            raise ValueError('Run analysis must belong to this run agent')
    ancestor = attempt
    seen = set()
    while True:
        if ancestor.actor.principal_type != 'user':
            if condition == 'unassisted':
                raise ValueError('Unassisted work cannot cite agent-origin analysis')
            if request.run_id is None:
                raise ValueError('Agent-origin analysis requires run_id for this exact task and effort measurement')
            break
        if ancestor.actor.principal_id != a.reviewer or not start.started_at_utc <= ancestor.created_at_utc <= now:
            raise ValueError('Human analysis lineage must belong to the assigned reviewer inside this effort measurement')
        if ancestor.parent is None:
            break
        if ancestor.parent in seen:
            raise ValueError('Analysis lineage contains a cycle')
        seen.add(ancestor.parent)
        ancestor, _ = review.attempt(store, principal, a.measurement, ancestor.parent)
    return links, sources


def complete(store, principal, protocol_id, assignment_id, condition, request):
    review._owner(principal)
    with review._LOCK:
        _, saved = protocol(store, protocol_id)
        a = _assignment(saved, assignment_id)
        if a.reviewer != principal.principal_id:
            raise PermissionError('Only the assigned reviewer can complete this measurement')
        start_sha, start = _load(_trial(store, protocol_id, assignment_id, condition, 'start'), Start)
        path = _trial(store, protocol_id, assignment_id, condition, 'completion')
        if path.exists():
            digest, old = _load(path, Completion)
            if old.request != request:
                raise FileExistsError('The completed effort measurement is immutable')
            return {'sha256': digest, 'record': old.model_dump(mode='json')}
        now = store._clock()
        checkpoints = _checkpoints(store, a)
        if any(s.timing.ended_at_utc > now for s in checkpoints):
            raise ValueError('Save browser timing before completing the effort measurement')
        browser, excluded = _effort(start, checkpoints)
        if request.browser_correction_seconds > browser:
            raise ValueError('Browser correction time cannot exceed browser active time')
        for w in request.external_work:
            if w.started_at_utc < start.started_at_utc or w.ended_at_utc > now:
                raise ValueError('External work must fall inside this effort measurement')
            for s in checkpoints:
                t = s.timing
                if w.started_at_utc < t.ended_at_utc and t.started_at_utc < w.ended_at_utc:
                    raise ValueError('External work must not overlap a browser review-session interval')
        if start.protocol_sha256 != protocol(store, protocol_id)[0]:
            raise ValueError('The trial names another protocol version')
        links, sources = _sources(store, principal, a, condition, request, start, now)
        external = sum(w.active_seconds for w in request.external_work)
        record = Completion(start_sha256=start_sha, request=request, ended_at_utc=now, checkpoints=checkpoints,
            browser_accounting_incomplete=bool(excluded), excluded_review_ids=excluded,
            browser_active_seconds=browser, external_active_seconds=external, full_analysis_active_seconds=browser + external,
            correction_active_seconds=request.browser_correction_seconds + sum(w.active_seconds for w in request.external_work if w.category == 'correction'),
            turnaround_seconds=(now - start.started_at_utc).total_seconds(), evidence_links=links, source_sha256=sources)
        return _save(path, record)


def _quality_history(directory):
    rows = []
    for path in directory.glob('*.json'):
        digest, record = _load(path, QualityDecision)
        if path.stem != record.request.decision_id:
            raise CustodyError('Quality decision identity differs from its path')
        rows.append((digest, record))
    rows.sort(key=lambda row: row[1].revision)
    previous = None
    for index, (digest, record) in enumerate(rows, 1):
        if record.revision != index or record.request.supersedes != previous:
            raise CustodyError('Quality decision history is incomplete or branched')
        previous = digest
    return rows


def _quality_sources(store, principal, protocol_id, assignment_id, condition, request):
    protocol_sha, saved = protocol(store, protocol_id)
    a = _assignment(saved, assignment_id)
    start_sha, start = _load(_trial(store, protocol_id, assignment_id, condition, 'start'), Start)
    end_sha, end = _load(_trial(store, protocol_id, assignment_id, condition, 'completion'), Completion)
    if (request.protocol_sha256, request.completion_sha256, request.result_sha256) != (
            protocol_sha, end_sha, end.source_sha256['analysis_result']):
        raise ValueError('Quality decision must bind the exact protocol, completion and result')
    if start.protocol_sha256 != protocol_sha or end.start_sha256 != start_sha:
        raise CustodyError('Completion differs from its frozen trial')
    if request.timing is not None and request.timing.started_at_utc < end.ended_at_utc:
        raise ValueError('Quality-review sessions must start after analysis completion')
    _, sources = _sources(store, principal, a, condition, end.request, start, end.ended_at_utc)
    if sources != end.source_sha256:
        raise CustodyError('Completion evidence changed after collection')
    judgments = dict(review._judgments(store, a.measurement, a.reviewer))
    for key in request.judgment_evidence:
        found = judgments.get(key)
        if found is None or (found.attempt, found.result_sha256) != (end.request.analysis_attempt, request.result_sha256):
            raise ValueError('Each judgment must describe this exact completed result')
    return sources


def decide_quality(store, principal, protocol_id, assignment_id, condition, request):
    review._owner(principal)
    with review._LOCK:
        _, saved = protocol(store, protocol_id)
        if _assignment(saved, assignment_id).reviewer != principal.principal_id:
            raise PermissionError('Only the assigned reviewer can decide whole-result quality')
        sources = _quality_sources(store, principal, protocol_id, assignment_id, condition, request)
        directory = _trial(store, protocol_id, assignment_id, condition, 'quality').with_suffix('')
        path = directory / (request.decision_id + '.json')
        if path.exists():
            digest, record = _load(path, QualityDecision)
            if record.request != request or record.reviewer != principal.principal_id:
                raise FileExistsError('This quality decision identity already has different contents')
            return {'sha256': digest, 'record': record.model_dump(mode='json')}
        assignment = _assignment(saved, assignment_id)
        for other in _path(store, 'trials').glob('*/*/*/start.json'):
            _, started = _load(other, Start)
            if started.reviewer == assignment.reviewer and not other.with_name('completion.json').exists():
                _, other_protocol = protocol(store, other.parents[2].name)
                if _assignment(other_protocol, started.assignment_id).measurement == assignment.measurement:
                    raise ValueError('Complete the active effort measurement before quality review')
        history = _quality_history(directory)
        if request.outcome == 'retracted' and not history:
            raise ValueError('Retraction requires a previous quality decision')
        if request.supersedes != (history[-1][0] if history else None):
            raise FileExistsError('Supersede the current quality decision before saving a revision')
        if request.timing is None:
            raise ValueError('Quality decisions require snapshot-bound review timing')
        review._timed(store, principal, _assignment(saved, assignment_id).measurement, request.timing)
        record = QualityDecision(request=request, reviewer=principal.principal_id, recorded_at_utc=store._clock(),
                                 revision=len(history) + 1, source_sha256=sources)
        return _save(path, record)


def _assigned_summary(store, saved, trials):
    """Keep every planned case. Missing effort never becomes zero effort."""
    by_trial = {(t['assignment_id'], t['condition']): t for t in trials}
    quality_seconds, quality_complete, seen, last_trial = defaultdict(float), {}, {}, {}
    sessions = {(s.principal_id, s.timing.snapshot, s.timing.review_id): s.timing
                for reviewer in {a.reviewer for a in saved.proposal.assignments}
                for s in review_sessions.sessions(store.root, 'gixrd', reviewer)}
    decisions = []
    for key, trial in by_trial.items():
        quality_complete[key] = True
        if trial['exclusion_reason'] == 'invalid_or_stale_evidence':
            continue
        for h in trial['quality_history']:
            record = h['record']
            timing = record['request'].get('timing')
            if timing is None:
                quality_complete[key] = False
            else:
                decisions.append((record['recorded_at_utc'], record['revision'], key, trial['reviewer'], timing))
    starts, analysed = defaultdict(list), set()
    for path in _path(store, 'trials').glob('*/*/*/start.json') if decisions else ():
        _, started = _load(path, Start)
        _, trial_protocol = protocol(store, path.parents[2].name)
        measurement = _assignment(trial_protocol, started.assignment_id).measurement
        starts[(started.reviewer, measurement)].append(started.started_at_utc)
        # Another protocol can count this session. Ignore checkpoints that added no analysis time.
        try:
            _, end = _load(path.with_name('completion.json'), Completion)
        except (ValueError, LookupError, KeyError, OSError, CustodyError):
            continue
        analysed.update((s.principal_id, s.timing.snapshot, s.timing.review_id)
                        for s in end.checkpoints if _effort(started, (s,))[0] > 0)
    since = {}

    def crosses(session, end):
        # Analysis time and time across a trial start cannot be assigned to one quality review.
        return session in analysed or any(since[session] <= start < end for start in starts[session[:2]])

    # Cumulative checkpoints can occur in several revisions or trials. Count each gain once.
    for _, _, key, reviewer, timing in sorted(decisions):
        session = (reviewer, timing['snapshot'], timing['review_id'])
        previous = seen.get(session, 0)
        since.setdefault(session, datetime.fromisoformat(timing['started_at_utc']))
        end = datetime.fromisoformat(timing['ended_at_utc'])
        if timing['active_seconds'] > previous and crosses(session, end):
            quality_complete[key] = False
        else:
            quality_seconds[key] += max(0, timing['active_seconds'] - previous)
        seen[session] = max(previous, timing['active_seconds'])
        last_trial[session] = key
        latest = sessions.get(session)
        if (latest is None or latest.started_at_utc != datetime.fromisoformat(timing['started_at_utc'])
                or latest.active_seconds < timing['active_seconds']):
            quality_complete[key] = False
    for session, key in last_trial.items():
        latest = sessions.get(session)
        if latest is not None:
            if latest.active_seconds > seen[session] and crosses(session, latest.ended_at_utc):
                quality_complete[key] = False
                continue
            quality_seconds[key] += max(0, latest.active_seconds - seen[session])
    arms, case_minutes = {}, {}
    for condition in ('unassisted', 'assisted'):
        rows = []
        for assignment in saved.proposal.assignments:
            key = (assignment.assignment_id, condition)
            trial = by_trial.get(key, {})
            end = trial.get('completion')
            valid = trial.get('exclusion_reason') != 'invalid_or_stale_evidence'
            accepted = valid and trial.get('quality_outcome') == 'accepted'
            request = end['request'] if end and valid else {}
            manual = request.get('manual_completion')
            if any(w['category'] == 'manual_completion' for w in request.get('external_work', [])):
                manual = True
            history = trial.get('quality_history', []) if valid else []
            wrong = history[-1]['record']['request'].get('wrong_definitive') if history else None
            complete = bool(end and valid and not trial['browser_accounting_incomplete'] and quality_complete[key])
            recorded = ((end['full_analysis_active_seconds'] if end else trial.get('browser_active_seconds', 0))
                        + quality_seconds[key]) / 60 if valid and trial else None
            rows.append({'assignment_id': assignment.assignment_id, 'measurement': assignment.measurement,
                         'accepted': accepted, 'accepted_after_correction': bool(accepted and (
                             end['correction_active_seconds'] > 0 or manual)),
                         'manual_completion': manual, 'unresolved': not accepted, 'wrong_definitive': wrong,
                         'accounting_complete': complete, 'recorded_active_minutes': recorded,
                         'active_minutes': recorded if complete else None,
                         'quality_review_active_minutes': quality_seconds[key] / 60})
        complete = all(r['accounting_complete'] for r in rows)
        minutes = [r['active_minutes'] for r in rows] if complete else None
        total = sum(minutes) if minutes is not None else None
        arms[condition] = {'cases_assigned': len(rows),
            **{name: sum(r[name] is True for r in rows) for name in (
                'accepted', 'accepted_after_correction', 'manual_completion', 'unresolved', 'wrong_definitive')},
            'manual_completion_unknown': sum(r['manual_completion'] is None for r in rows),
            'wrong_definitive_unknown': sum(r['wrong_definitive'] is None for r in rows),
            'cases_with_complete_effort': sum(r['accounting_complete'] for r in rows),
            'recorded_active_minutes': sum(r['recorded_active_minutes'] or 0 for r in rows),
            'total_active_minutes': total,
            'active_minutes_per_assigned_case': total / len(rows) if complete else None,
            'median_active_minutes_per_assigned_case': median(minutes) if complete else None,
            'cases': rows}
        case_minutes[condition] = {r['assignment_id']: r['active_minutes'] for r in rows}
    complete = all(a['total_active_minutes'] is not None for a in arms.values())
    savings = {'active_minutes_per_assigned_case': None, 'relative_reduction': None,
        'ci95_active_minutes_per_assigned_case': None, 'ci95_relative_reduction': None,
        'interval_method': 'paired_measurement_cluster_bootstrap', 'replicates': 2000, 'rng_seed': 1103,
        'measurement_clusters': len({a.measurement for a in saved.proposal.assignments}),
        'status': 'complete' if complete else 'incomplete_effort',
        'matched_accepted_quality': all(a['accepted'] == a['cases_assigned'] for a in arms.values())}
    if complete:
        baseline, assisted = (arms[c]['total_active_minutes'] for c in ('unassisted', 'assisted'))
        savings.update(active_minutes_per_assigned_case=(baseline - assisted) / len(saved.proposal.assignments),
                       relative_reduction=(baseline - assisted) / baseline if baseline else None)
        # ponytail: group by measurement until protocols identify repeated acquisitions of one physical specimen.
        # The intervals come from detrix_platform.verify.stats (detrix_xrd Slice 2B), same resampling and seed.
        pairs = [(case_minutes['unassisted'][a.assignment_id], case_minutes['assisted'][a.assignment_id])
                 for a in saved.proposal.assignments]
        clusters = [a.measurement for a in saved.proposal.assignments]
        if len(set(clusters)) >= 2:
            ci = paired_bootstrap_ci(pairs, clusters, n_boot=2000, seed=1103)
            savings['ci95_active_minutes_per_assigned_case'] = list(ci)
            relative = paired_bootstrap_ci(pairs, clusters, n_boot=2000, seed=1103, statistic='relative_reduction')
            if relative is not None:
                savings['ci95_relative_reduction'] = list(relative)
    return {'arms': arms, 'savings': savings}


def summary(store, principal):
    review._owner(principal)
    items = []
    for path in sorted(_path(store, 'protocols').glob('*.json')):
        digest, saved = protocol(store, path.stem)
        trials, exclusions, pairs = [], [], []
        for a in saved.proposal.assignments:
            matched = {}
            for condition in a.order:
                start_path = _trial(store, saved.protocol_id, a.assignment_id, condition, 'start')
                reason, quality, history = 'not_started', 'pending', []
                if start_path.exists():
                    row = {'assignment_id': a.assignment_id, 'condition': condition, 'reviewer': a.reviewer,
                           'completion': None, 'quality_outcome': 'pending', 'quality_history': []}
                    try:
                        start_sha, start = _load(start_path, Start)
                        end_sha, end = _load(start_path.with_name('completion.json'), Completion) if start_path.with_name('completion.json').exists() else (None, None)
                        browser, excluded = (end.browser_active_seconds, end.excluded_review_ids) if end else _effort(start, _checkpoints(store, a))
                        row.update(start_sha256=start_sha, completion_sha256=end_sha,
                            completion=end.model_dump(mode='json') if end else None, browser_active_seconds=browser,
                            browser_accounting_incomplete=bool(excluded), excluded_review_ids=list(excluded))
                        reason = 'incomplete' if end is None else 'pending'
                        if end:
                            if start.protocol_sha256 != digest or end.start_sha256 != start_sha:
                                raise CustodyError('Completion differs from its frozen trial')
                            _, sources = _sources(store, principal, a, condition, end.request, start, end.ended_at_utc)
                            if sources != end.source_sha256:
                                raise CustodyError('Completion evidence changed after collection')
                            history = _quality_history(start_path.parent / 'quality')
                            row['quality_history'] = [{'sha256': key, 'record': value.model_dump(mode='json')} for key, value in history]
                            if history:
                                _, decision = history[-1]
                                current = _quality_sources(store, principal, saved.protocol_id, a.assignment_id, condition, decision.request)
                                if decision.source_sha256 != current or decision.reviewer != a.reviewer:
                                    raise CustodyError('Quality evidence differs from its reviewed sources')
                                quality = decision.request.outcome
                                reason = quality
                            if end.browser_accounting_incomplete:
                                reason = 'incomplete_accounting'
                            elif quality == 'accepted':
                                reason = None
                                matched[condition] = end
                    except PermissionError:
                        raise
                    except (ValueError, LookupError, KeyError, OSError, CustodyError) as exc:
                        reason = 'invalid_or_stale_evidence'
                        row['exclusion_detail'] = str(exc)
                    row['quality_outcome'] = quality
                    row['exclusion_reason'] = reason
                    trials.append(row)
                if reason:
                    exclusions.append({'assignment_id': a.assignment_id, 'condition': condition, 'reason': reason})
            if set(matched) == {'assisted', 'unassisted'}:
                assisted, baseline = matched['assisted'], matched['unassisted']
                av, bv = assisted.full_analysis_active_seconds, baseline.full_analysis_active_seconds
                pairs.append({'assignment_id': a.assignment_id, 'assisted_active_seconds': av, 'unassisted_active_seconds': bv,
                    'paired_difference_seconds': av - bv, 'savings_seconds': bv - av,
                    'relative_reduction': (bv - av) / bv if bv > 0 else None,
                    'assisted_correction_seconds': assisted.correction_active_seconds, 'unassisted_correction_seconds': baseline.correction_active_seconds,
                    'assisted_turnaround_seconds': assisted.turnaround_seconds, 'unassisted_turnaround_seconds': baseline.turnaround_seconds})
            else:
                exclusions.extend({'assignment_id': a.assignment_id, 'condition': condition, 'reason': 'unmatched_accepted_trial'} for condition in matched)
        assisted_total = sum(p['assisted_active_seconds'] for p in pairs)
        baseline_total = sum(p['unassisted_active_seconds'] for p in pairs)
        items.append({'protocol_sha256': digest, 'protocol': saved.model_dump(mode='json'), 'trials': trials,
            'quality_assessment': 'unblinded self-assessment',
            'baseline_status': 'Baseline measurements in progress' if not saved.synthetic and any(
                t['condition'] == 'unassisted' for t in trials) else 'Baseline pending',
            'per_assigned_case': _assigned_summary(store, saved, trials),
            'accepted_pairs_label': 'Accepted pairs only. Analysis effort before quality review.',
            'matched_pairs': pairs, 'matched_pair_count': len(pairs), 'planned_pair_count': len(saved.proposal.assignments),
            'excluded_trials': exclusions, 'assisted_active_seconds': assisted_total if pairs else None,
            'unassisted_active_seconds': baseline_total if pairs else None,
            'savings_seconds': baseline_total - assisted_total if pairs else None,
            'relative_reduction': (baseline_total - assisted_total) / baseline_total if pairs and baseline_total > 0 else None})
    return {'schema_version': 'gixrd-effort-summary.v4', 'items': items,
            'baseline_status': 'Baseline measurements in progress' if any(i['baseline_status'] == 'Baseline measurements in progress' for i in items) else 'Baseline pending',
            'savings_basis': 'all assigned cases, including quality review',
            'savings_seconds': (items[0]['per_assigned_case']['savings']['active_minutes_per_assigned_case'] * 60
                * items[0]['planned_pair_count']) if len(items) == 1 and not items[0]['protocol']['synthetic']
                and items[0]['per_assigned_case']['savings']['matched_accepted_quality']
                and items[0]['per_assigned_case']['savings']['active_minutes_per_assigned_case'] is not None else None,
            'quality_assessment': 'unblinded self-assessment',
            'claim_blockers': ['Scientific reviewer qualification remains unestablished', 'No public improvement claim is authorized'],
            'data_use': 'none granted', 'evaluation_approved': False, 'training_approved': False}


@router.get(API)
def get_summary(store: Store, principal: Authenticated):
    return review._call(summary, store, principal)


@router.post(API + '/protocols/{protocol_id}', status_code=201)
def create_protocol(protocol_id: SafeID, request: ProtocolRequest, store: Store, principal: Authenticated):
    return review._call(register, store, principal, protocol_id, request)


@router.post(API + '/protocols/{protocol_id}/{assignment_id}/{condition}/start', status_code=201)
def start_measurement(protocol_id: SafeID, assignment_id: SafeID, condition: Condition, store: Store, principal: Authenticated):
    return review._call(begin, store, principal, protocol_id, assignment_id, condition)


@router.post(API + '/protocols/{protocol_id}/{assignment_id}/{condition}/complete', status_code=201)
def complete_measurement(protocol_id: SafeID, assignment_id: SafeID, condition: Condition, request: CompletionRequest, store: Store, principal: Authenticated):
    return review._call(complete, store, principal, protocol_id, assignment_id, condition, request)


@router.post(API + '/protocols/{protocol_id}/{assignment_id}/{condition}/quality', status_code=201)
def quality_decision(protocol_id: SafeID, assignment_id: SafeID, condition: Condition, request: QualityRequest, store: Store, principal: Authenticated):
    return review._call(decide_quality, store, principal, protocol_id, assignment_id, condition, request)
