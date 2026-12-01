"""Freeze a completed local-model GIXRD run for the owner's data-use decision in /data-review.

The packet binds exact bytes: the measurement record, its original file, profile and references,
the run file, each attempt of the run with its references and result, the owner's review
records on the run (gixrd-run-review.v1) and its routing (gixrd-run-routing.v3; packets frozen earlier hold v1 or v2 and still verify). Changed or added content makes a new packet, and a
decision names one packet. A decision is data-review-decision.v1, evaluation use at most. A raw run
is not an SFT selection, RL stays on hold, and nothing here starts a job.
"""
from __future__ import annotations

import hashlib
import json
import os
import re

from fastapi import APIRouter

from phaseeval import gixrd as g
from phaseeval.api.routes.attempts import Authenticated, Store

from . import gixrd_agent as ga
from . import gixrd_review as review
from . import gixrd_routing as routing
from . import gixrd_routing_v1 as routing_v1
from . import gixrd_routing_v2 as routing_v2
from .data_review import GixrdRunPacket, decision_history, owner, packet
from .model import OptionalTiming, Record, canonical_bytes
from .store import _publish_once, _read_bytes

router = APIRouter(tags=['owner data review'])

JUDGMENTS = ('acceptable', 'needs_correction', 'cannot_assess')
ROUTING_FILE = 'model-routing.json'  # absent from packets frozen before routing existed
SAFE_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')  # PacketFile.name


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _short(digest: str | None) -> str:
    return digest[:12] if digest else 'none'


def _judged(records: ga.RunReview, submitted: str | None) -> bool:
    """An owner judgment on the submitted attempt, or on any attempt of a run without a submission."""
    return any(j.judgment.attempt == submitted or submitted is None for j in records.judgments)


def _compared(records: ga.RunReview, attempts) -> list[str]:
    """Attempts the frozen judgments were compared with that are not attempts of the run, in order, once each."""
    return list(dict.fromkeys(j.judgment.compared_with for j in records.judgments
                              if j.judgment.compared_with is not None and j.judgment.compared_with not in attempts))


def _latest_feedback(records: ga.RunReview) -> dict[str, str]:
    latest = {}
    for f in records.call_feedback:  # oldest first, so the latest save on a call governs
        latest[f'{f.feedback.turn}.{f.feedback.call_index}'] = f.feedback.judgment
    return latest


def _feedback_counts(run: dict, records: ga.RunReview) -> dict[str, int]:
    latest = _latest_feedback(records)
    total = len(ga.calls(run))
    return {k: sum(v == k for v in latest.values()) for k in JUDGMENTS} | {'none': total - len(latest), 'calls': total}


ROUTE_TITLES = {'needs_expert': 'Needs expert review', 'audit': 'Random audit of a model-approved run', 'pending': 'Model review pending',
                'method_failure': 'Required step missing', 'engineering': 'Engineering', 'stopped': 'Stopped by you',
                'model_approved': 'Model-approved, not audited'}


def _call_check(counts: dict[str, int], latest: dict[str, str], record: routing.RoutingRecord) -> tuple[str, str, str]:
    """G2: feedback on the calls the routing names, each named by its source: the step checks or the
    judge models. Feedback on every call is not required. A run whose route rests on neither a
    complete, current model review nor a failed step check has no routing evidence and stays missing."""
    given = f'{counts["calls"] - counts["none"]} of {counts["calls"]} calls have your feedback.'
    if not counts['none']:
        return 'PASS', given, 'None for this packet.'
    # A v1 or v2 record (a packet frozen before the step checks) has no step calls, and its judges routed it.
    step_calls, panel_used = getattr(record, 'step_calls', ()), getattr(record, 'panel_used', bool(record.judges))
    if record.route == 'pending' or not (panel_used or step_calls):
        return ('MISSING_EVIDENCE', f'{given} No complete model review names the calls to check ({record.reason}). Missing model review is not review.',
                'Run the automated judge review of this run version from the review queue, or give feedback on the calls you consider relevant, then prepare a new packet.')
    judged = tuple(dict.fromkeys(k for j in record.judges for k in (*j.error_calls, *j.repair_calls))) if panel_used else ()
    sources = [f'the step checks name calls {", ".join(step_calls)}' if step_calls else '',
               f'the judge models name calls {", ".join(judged)}' if judged else '']
    named = '; '.join(filter(None, sources)) or 'the judge models name no call'
    named = named[0].upper() + named[1:]
    missing = [k for k in record.flagged_calls if k not in latest]
    if missing:
        return 'MISSING_EVIDENCE', f'{given} {named}; {", ".join(missing)} have no feedback.', 'Give feedback on the named calls, then prepare a new packet.'
    done = f'{named}, and each has your feedback.' if record.flagged_calls else f'{named}.'
    return 'PASS', f'{given} {done} Feedback on other calls is optional. Your judgment on the submitted attempt (G1) is the scientific check.', 'None for this packet.'


def _build(store, principal, m: str, run_id: str) -> tuple[GixrdRunPacket, dict[str, bytes]]:
    """The packet the current run and review records freeze, and the bytes it binds. Writes nothing."""
    review._owner(principal)
    found, _, references = review.measurement(store, m)
    run, run_raw, run_sha = ga.version(store, m, run_id)
    if run['status'] != 'completed':
        raise FileExistsError(f'A data review needs a completed run. This run is {run["status"]}.')
    ga.export(run)  # refused when the record holds anything outside gixrd-agent-run.v1
    records = ga.run_review(store, principal, m, run_id)
    if records.run_sha256 != run_sha:
        raise FileExistsError('The run changed while the packet was prepared. Prepare it again.')
    review_raw = canonical_bytes(records)
    record = routing.route(store, m, run_id, run, run_sha)
    routing_raw = canonical_bytes(record)
    blobs = {m: canonical_bytes(found), run_sha: run_raw, _sha(review_raw): review_raw, _sha(routing_raw): routing_raw}
    files = [('measurement.json', 'Measurement record: specimen, geometry, X-ray lines, source and scope', m, 'application/json'),
             ('original', f'Original file {found.original.name}, byte for byte', found.original.sha256, 'text/plain'),
             ('profile.json', 'Parsed profile', found.profile_sha256, 'application/json'),
             ('references.json', 'Supplied reference positions', found.references_sha256, 'application/json'),
             ('agent-run.json', 'Agent run: configuration, every step, tool call and result', run_sha, 'application/json')]
    # Companion source files, byte for byte. A name PacketFile.name cannot hold gets a generated one;
    # the title keeps the original name.
    files += [(a.name if SAFE_NAME.fullmatch(a.name) else f'source-{n}', f'Source file {a.name} ({a.role.replace("_", " ")}), byte for byte',
               a.sha256, 'text/plain') for n, a in enumerate(found.attachments, 1)]
    for n, key in enumerate(run['attempts'], 1):
        attempt, _ = review.attempt(store, principal, m, key)
        blobs[key] = canonical_bytes(attempt)
        files += [(f'attempt-{n}.json', f'Agent attempt {n}: settings and actor', key, 'application/json'),
                  (f'attempt-{n}-result.json', f'Agent attempt {n}: analysis result', attempt.result_sha256, 'application/json'),
                  (f'attempt-{n}-references.json', f'Agent attempt {n}: reference positions used', attempt.references_sha256, 'application/json')]
    # An attempt a frozen judgment was compared with, often the owner's own rerun, is evidence of that
    # judgment. It is frozen beside the run's attempts and does not join run.attempts.
    for n, key in enumerate(_compared(records, run['attempts']), 1):
        attempt, _ = review.attempt(store, principal, m, key)
        blobs[key] = canonical_bytes(attempt)
        files += [(f'compared-{n}.json', f'Attempt compared in your judgment {n}: settings and actor', key, 'application/json'),
                  (f'compared-{n}-result.json', f'Attempt compared in your judgment {n}: analysis result', attempt.result_sha256, 'application/json'),
                  (f'compared-{n}-references.json', f'Attempt compared in your judgment {n}: reference positions used', attempt.references_sha256, 'application/json')]
    files.append(('owner-review.json', 'Your judgments and tool-call feedback on this run', _sha(review_raw), 'application/json'))
    files.append((ROUTING_FILE, 'Uncalibrated model routing of this run version: route, reason and judge-model assessments', _sha(routing_raw), 'application/json'))
    seen, unique = set(), []
    for name, title, sha, media in files:  # an attempt that used the measurement's references lists them once
        if sha not in seen:
            seen.add(sha)
            unique.append(dict(name=name, title=title, sha256=sha, media_type=media))

    submission, synthetic, public = run['submission'], found.specimen.synthetic, found.public_source
    submitted = submission['attempt'] if submission else None
    counts, judged = _feedback_counts(run, records), _judged(records, submitted)
    cfg = run['config']
    title = f'GIXRD agent run {run_id} · {found.specimen.label}'
    partition = ('Synthetic software example. Not for evaluation, training or scientific claims.' if synthetic else
                 f'Exposed development. Public data ({public.doi}) can be in a model\'s training data, so this is not a clean holdout.'
                 if public else 'Development. Exposure is not checked, so this is not a holdout.')
    facts = {'Specimen': found.specimen.label, 'Source': found.specimen.source, 'Question': found.question,
             **({'Public source': f'DOI {public.doi} · {public.license} · {public.attribution}'} if public else {}),
             'Agent run': f'{run_id} · model {cfg["model"]} · {cfg["harness"]} {cfg["harness_version"]} · commit {cfg["source_commit"]}',
             'Run ending': run['detail'] or run['ending'] or 'not recorded',
             'Tool calls': f'{counts["calls"]} calls in {run["counts"]["turns"]} model responses',
             'Submitted attempt': _short(submitted),
             'Your judgments on run attempts': str(len(records.judgments)),
             'Your tool-call feedback': f'{counts["calls"] - counts["none"]} of {counts["calls"]} calls · {counts["acceptable"]} acceptable · '
                                        f'{counts["needs_correction"]} needs correction · {counts["cannot_assess"]} cannot assess',
             'Model routing': f'{ROUTE_TITLES[record.route]} · {record.reason} Uncalibrated; not scientific acceptance or data-use permission.',
             'Partition': partition,
             'Not covered': 'SFT needs a separate reviewed selection packet. RL is on hold: no GIXRD reward or verifier exists.'}
    checks = [
        ('G1', 'Your judgment on the submitted attempt', 'PASS' if judged else 'MISSING_EVIDENCE',
         f'{len(records.judgments)} saved judgments on this run\'s attempts. A saved judgment is not scientific acceptance.',
         'None for this packet.' if judged else 'Save a judgment in GIXRD review, then prepare a new packet.'),
        ('G2', 'Feedback on the calls the model routing names', *_call_check(counts, _latest_feedback(records), record)),
        ('G3', 'Exposure and holdout', 'NOT_APPLICABLE' if synthetic else 'MISSING_EVIDENCE', partition,
         'None.' if synthetic else 'Compare each model\'s training cutoff with the date the data became public before any evaluation use.'),
        ('G4', 'SFT and RL use', 'MISSING_EVIDENCE', 'This packet covers evaluation use at most.',
         'Keep SFT and RL on hold. SFT needs a reviewed selection and demonstration policy; RL needs a validated reward.'),
        ('G5', 'Model routing record bound to this run version', 'MISSING_EVIDENCE' if record.route == 'pending' else 'PASS',
         f'{ROUTE_TITLES[record.route]}: {record.reason} Policy {record.policy.version}. {routing.SCOPE}',
         'Import both judge-model assessments of this run version, then prepare a new packet.' if record.route == 'pending' else 'None for this packet.')]
    built = GixrdRunPacket(
        dataset_version='gixrd-run-' + _sha(json.dumps(sorted(seen)).encode())[:16], title=title,
        purpose='Decide whether this exact measurement, agent run and your review records may be used for evaluation.',
        approval_scope=('None. A synthetic software example cannot be approved for data use.' if synthetic else
                        'Evaluation use of this exact measurement, agent run and your review records, as a development case. '
                        'Not SFT, not RL, not a clean holdout. A decision starts no job.'),
        facts=facts, measurement_sha256=m, run_id=run_id, run_sha256=run_sha, attempts=tuple(run['attempts']),
        submitted_attempt=submitted, review_sha256=_sha(review_raw), synthetic=synthetic, created_by=principal.principal_id,
        items=[dict(snapshot=run_sha, title=title, context=found.specimen.source,
                    candidates=', '.join(p.id for p in references.phases),
                    result=f'Agent conclusions: {len(submission["claims"])} claims on attempt {_short(submitted)}. Not a judgment.'
                    if submission else 'No agent conclusions submitted.')],
        checks=[dict(check_id=k, title=t, status=s, evidence=e, next_step=n) for k, t, s, e, n in checks], files=unique)
    return built, blobs


def freeze(store, principal, m: str, run_id: str, timing=None) -> dict:
    found, blobs = _build(store, principal, m, run_id)
    review._timed(store, principal, m, timing)
    store._put_blobs(blobs)
    verify(store, found)
    raw = canonical_bytes(found)
    key = _sha(raw)
    created = _publish_once(store.root / 'data-review-packets' / f'{key}.json', raw)
    return {'digest': key, 'review_url': f'/data-review?packet={key}', 'replayed': not created}


def status(store, principal, m: str, run_id: str) -> dict:
    """The packet the current content would freeze, and every prepared packet of this run."""
    review._owner(principal)
    run, _, _ = ga.version(store, m, run_id)
    current = _sha(canonical_bytes(_build(store, principal, m, run_id)[0])) if run['status'] == 'completed' else None
    rows = []
    for path in sorted((store.root / 'data-review-packets').glob('*.json')):
        if len(path.stem) != 64 or any(c not in '0123456789abcdef' for c in path.stem):
            continue
        found = packet(store, path.stem)
        if isinstance(found, GixrdRunPacket) and (found.measurement_sha256, found.run_id) == (m, run_id):
            history = decision_history(store, path.stem)
            rows.append({'digest': path.stem, 'dataset_version': found.dataset_version, 'current': path.stem == current,
                         'decision': history[-1]['record']['decision'] if history else 'unreviewed',
                         'review_url': f'/data-review?packet={path.stem}'})
    return {'run_status': run['status'], 'current': current, 'prepared': any(r['current'] for r in rows),
            'packets': sorted(rows, key=lambda r: not r['current'])}


def verify(store, found: GixrdRunPacket):
    """The frozen bytes agree with each other and with the live store. Raises ValueError."""
    m, run_sha = found.measurement_sha256, found.run_sha256

    def typed(sha, model):
        raw = store.read_blob(sha)  # re-checks the digest
        record = model.model_validate_json(raw)
        if canonical_bytes(record) != raw:
            raise ValueError('A frozen GIXRD record is not in canonical form')
        return record
    measurement = typed(m, g.Measurement)
    run = json.loads(store.read_blob(run_sha))
    ga.export(run)
    if (run['run_id'], run['measurement'], run['status']) != (found.run_id, m, 'completed'):
        raise ValueError('The frozen run is not the completed run this packet names')
    if tuple(run['attempts']) != found.attempts or (run['submission'] or {}).get('attempt') != found.submitted_attempt:
        raise ValueError('The frozen run names other attempts than this packet')
    if run['inputs'] != {'measurement_sha256': m, 'original_sha256': measurement.original.sha256,
                         'profile_sha256': measurement.profile_sha256, 'references_sha256': measurement.references_sha256}:
        raise ValueError('The frozen run names other measurement inputs')
    if found.synthetic != measurement.specimen.synthetic:
        raise ValueError('The packet misstates whether the measurement is synthetic')
    sources = {a.sha256 for a in measurement.attachments}
    expected = {m, measurement.original.sha256, measurement.profile_sha256, measurement.references_sha256, run_sha, found.review_sha256, *sources}
    records = typed(found.review_sha256, ga.RunReview)
    frozen = next((f for f in found.files if f.name == ROUTING_FILE), None)
    if frozen is not None:
        # A packet frozen before the independent panel (v1) or the step checks (v2) is verified as frozen and never routes a run now.
        version = json.loads(store.read_blob(frozen.sha256)).get('schema_version')
        record = typed(frozen.sha256, {'gixrd-run-routing.v1': routing_v1.RoutingRecord, 'gixrd-run-routing.v2': routing_v2.RoutingRecord}.get(version, routing.RoutingRecord))
        if (record.measurement, record.run_id, record.run_sha256) != (m, found.run_id, run_sha):
            raise ValueError('The frozen model routing names another run version')
        routing.frozen_check(store, record)
        expected.add(frozen.sha256)

    def analysis(key):
        """A frozen attempt of this measurement whose frozen result is its own."""
        attempt = typed(key, review.Attempt)
        result = g.Result.model_validate_json(store.read_blob(attempt.result_sha256))
        store.read_blob(attempt.references_sha256)
        if attempt.measurement != m or (result.measurement_sha256, result.settings_sha256, result.references_sha256) != (
                m, g.sha256(g.canonical(attempt.settings)), attempt.references_sha256):
            raise ValueError('A frozen attempt is not an analysis of this measurement')
        expected.update({key, attempt.result_sha256, attempt.references_sha256})
        return attempt
    for key in found.attempts:
        if analysis(key).actor.principal_id != run['agent_principal_id']:
            raise ValueError('A frozen attempt is not this run\'s analysis of this measurement')
    for key in _compared(records, found.attempts):  # any actor the owner may see, usually the owner's rerun
        analysis(key)
    if {f.sha256 for f in found.files} != expected:
        raise ValueError('The packet files differ from the measurement, run, attempts and review records it names')
    for sha in (measurement.original.sha256, measurement.profile_sha256, measurement.references_sha256, *sources):
        store.read_blob(sha)  # a changed or missing source file fails here
    if (records.measurement, records.run_id, records.run_sha256, records.attempts) != (m, found.run_id, run_sha, found.attempts):
        raise ValueError('The frozen review records name another run')
    for j in records.judgments:
        if (j.judgment.measurement, j.judgment.principal_id) != (m, found.created_by) or j.judgment.attempt not in found.attempts:
            raise ValueError('A frozen judgment belongs to another run or reviewer')
    for f in records.call_feedback:
        if (f.feedback.measurement, f.feedback.run_id, f.feedback.run_sha256, f.feedback.principal_id) != (m, found.run_id, run_sha, found.created_by):
            raise ValueError('Frozen tool-call feedback belongs to another run version or reviewer')
    # The live store still holds what was frozen. Records are published once, so a difference is a
    # changed store, not newer review work; newer work makes a new packet.
    live = ga._dir(store, m) / f'{found.run_id}.json'
    if not os.path.lexists(live) or _sha(_read_bytes(live)) != run_sha:
        raise ValueError('The stored run differs from the frozen run. Prepare a new packet from the current run.')
    paths = [(review._dir(store, 'judgments', m, j.judgment.principal_id, f'{j.judgment.submission_id}.json'), j.digest) for j in records.judgments]
    paths += [(ga._feedback_dir(store, m, found.run_id, f.feedback.principal_id) / f'{f.feedback.submission_id}.json', f.digest)
              for f in records.call_feedback]
    if any(not os.path.lexists(path) or _sha(_read_bytes(path)) != digest for path, digest in paths):
        raise ValueError('A frozen review record differs from the stored record')
    return measurement, run, records


def rows(store, found: GixrdRunPacket) -> list[dict]:
    measurement, run, records = verify(store, found)
    counts = _feedback_counts(run, records)
    submission = run['submission']
    return [dict(snapshot=found.run_sha256, title=found.title, kind='gixrd_run', sample=measurement.specimen.label,
                 case_id=found.run_id, attempt_id=found.submitted_attempt or found.run_id, spot_check=False,
                 answered=submission is not None, phases=[], fit=None, checks=[], residual_max_pct=None, residual_peaks=0,
                 reference=None, review=dict(signoff=None, labels_recorded=0, labels_expected=0, method_verdict=None),
                 measurement=found.measurement_sha256, run_id=found.run_id, model=run['config']['model'],
                 claims=len(submission['claims']) if submission else 0, synthetic=found.synthetic,
                 judged=_judged(records, found.submitted_attempt), judgments=len(records.judgments), feedback=counts)]


class PacketRequest(Record):
    timing: OptionalTiming  # the owner's GIXRD review timing, checkpointed; not part of the packet


@router.get('/api/attempts/data-review/from-gixrd/{digest:hex64}/{run_id}')
def run_status(digest: str, run_id: str, store: Store, principal: Authenticated):
    """The packet the current run and review records would freeze, whether it is prepared, and
    every packet of this run with its latest decision. Writes nothing."""
    owner(principal)
    return review._call(status, store, principal, digest, run_id)


@router.post('/api/attempts/data-review/from-gixrd/{digest:hex64}/{run_id}', status_code=201)
def prepare(digest: str, run_id: str, body: PacketRequest, store: Store, principal: Authenticated):
    """Freeze a completed GIXRD run for the owner's data-use decision. Starts no job."""
    owner(principal)
    return review._call(freeze, store, principal, digest, run_id, body.timing)
