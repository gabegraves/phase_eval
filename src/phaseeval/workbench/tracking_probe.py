"""Bounded stdlib reader sent over authenticated SSH. Never exposes the run nonce."""
import json
import math
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def read_json(path):
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_size > 262144:
        raise ValueError('Unexpected tracking file')
    return json.loads(path.read_text())


def tail_rows(path):
    if not path.exists():
        return []
    if path.is_symlink():
        raise ValueError('Unexpected tracking file')
    with path.open('rb') as source:
        source.seek(0, 2)
        offset = max(0, source.tell() - 262144)
        source.seek(offset)
        raw = source.read(262144)
    if offset:
        raw = raw.split(b'\n', 1)[-1]
    return [json.loads(line) for line in raw.split(b'\n')[:-1] if line.strip()][-100:]


def main(cfg):
    run = Path(cfg['run_directory'])
    if run.resolve() != run or run.name != cfg['run_id']:
        raise ValueError('Registered path does not match run identity')
    control = run / 'control'
    if cfg['stop_by']:
        identity = read_json(control / 'run-identity.json') or {}
        if identity.get('run_tag') != cfg['run_id'] or identity.get('run_dir') != str(run):
            raise ValueError('Control identity does not match registration')
        # Repeated requests return the existing record, including after transport timeout.
        if not (control / 'stop-request.json').exists():
            subprocess.run(['python3', cfg['control_script'], 'request', '--run', str(run),
                '--by', cfg['stop_by'], '--reason', cfg['reason']], capture_output=True, timeout=5, check=False)
        if not (control / 'stop-request.json').exists():
            raise ValueError('No stop request was recorded')
    now = time.time()
    state = subprocess.run(['systemctl', '--user', 'is-active', cfg['worker_unit']],
        capture_output=True, text=True, timeout=3).stdout.strip()
    if state not in ('active', 'inactive', 'failed', 'activating', 'deactivating', 'reloading'):
        state = 'unknown'
    result = dict(run_id=cfg['run_id'], checked_at_unix=now, worker_state=state,
        tracker_state='unavailable', metrics={}, attempts=[], events=[], control={},
        mlflow_run_id=None, experiment_id=None, heartbeat_unix=None, source_event_unix=None,
        stage=None, langfuse='unknown', hardware='not_instrumented')
    for name, keys in {
        'stop-request': ('request_id', 'requested_by', 'requested_at', 'reason'),
        'stop-ack': ('request_id', 'acknowledged_by', 'acknowledged_at', 'stage', 'step', 'in_progress'),
        'stopped': ('request_id', 'stopped_by', 'stopped_at', 'stage', 'step', 'last_committed_checkpoint', 'unfinished'),
    }.items():
        row = read_json(control / f'{name}.json')
        if row:
            result['control'][name] = {k: row.get(k) for k in keys}
    req = result['control'].get('stop-request')
    for key in ('stop-ack', 'stopped'):
        if key in result['control'] and (not req or result['control'][key]['request_id'] != req['request_id']):
            raise ValueError('Control records belong to different requests')
    tracking = run / 'tracking'
    record = read_json(tracking / 'mlflow.json') or {}
    run_id = record.get('run_id')
    if isinstance(run_id, str) and re.fullmatch(r'[0-9a-f]{32}', run_id):
        # Never request a URL provided by the producer. Only this rig-local native API.
        try:
            with urllib.request.urlopen('http://127.0.0.1:5055/api/2.0/mlflow/runs/get?run_id=' + run_id, timeout=3) as response:
                raw = response.read(262145)
                if len(raw) > 262144:
                    raise ValueError('Native tracker response too large')
                data = json.loads(raw)['run']
            tags = {t['key']: t['value'] for t in data['data'].get('tags', [])}
            if tags.get('run_tag') != cfg['run_id'] or data['info']['run_id'] != run_id:
                raise ValueError('Native tracker run identity mismatch')
            result['mlflow_run_id'] = run_id
            result['experiment_id'] = data['info']['experiment_id']
            metrics = {m['key']: m['value'] for m in data['data'].get('metrics', [])
                if isinstance(m.get('value'), (int, float)) and math.isfinite(m['value'])}
            result['metrics'] = {k: v for k, v in metrics.items() if k.startswith(('run.', 'grpo.', 'retention.', 'langfuse.'))}
            heartbeat = metrics.get('heartbeat_unix')
            result['heartbeat_unix'] = heartbeat
            result['tracker_state'] = 'live' if heartbeat is not None and 0 <= now - heartbeat <= 45 else 'stale'
            source_time = float(tags.get('last_event_unix', '0'))
            result['source_event_unix'] = source_time if math.isfinite(source_time) else None
            result['stage'] = tags.get('stage')
            result['langfuse'] = tags.get('langfuse', 'unknown')
        except (OSError, ValueError, KeyError, TypeError):
            result['tracker_state'] = 'unavailable'
    links = {}
    for row in tail_rows(tracking / 'episode-links.jsonl'):
        if row.get('run_tag') != cfg['run_id'] or not isinstance(row.get('attempt_id'), str):
            continue
        links[row['attempt_id']] = {k: row.get(k) for k in ('attempt_id', 'batch', 'langfuse_trace_id', 'phaseeval_trial_id')}
    events = {}
    for row in tail_rows(tracking / 'events.jsonl'):
        if row.get('run_tag') != cfg['run_id'] or type(row.get('seq')) is not int:
            raise ValueError('Invalid tracking event identity')
        seq = row['seq']
        safe = {k: row.get(k) for k in ('seq', 'time', 'kind', 'batch', 'attempt_id')}
        payload = row.get('payload')
        trace = payload.get('langfuse_trace_id') if isinstance(payload, dict) else None
        attempt = row.get('attempt_id')
        if (row.get('kind') == 'turn' and isinstance(attempt, str)
                and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', attempt)
                and isinstance(trace, str) and re.fullmatch(r'[0-9a-f]{32}', trace)):
            safe['langfuse_trace_id'] = trace
            # An episode file arrives only at completion. Per-turn links let the
            # owner inspect actions while it is running, without inventing a result.
            links.setdefault(attempt, dict(attempt_id=attempt, batch=row.get('batch'),
                langfuse_trace_id=trace, phaseeval_trial_id=None))
        if seq in events and events[seq] != safe:
            raise ValueError('Conflicting tracking event sequence')
        events[seq] = safe
    ordered = sorted(events)
    result['event_gap'] = any(b != a + 1 for a, b in zip(ordered, ordered[1:]))
    result['events'] = [events[n] for n in ordered][-20:]
    result['attempts'] = list(links.values())[-20:]
    # MLflow chooses the largest metric step. Older trackers reset their elapsed-time
    # step on restart, so its latest heartbeat can lag a newly appended heartbeat event.
    heartbeats = [e['time'] for e in events.values() if e['kind'] == 'heartbeat'
        and isinstance(e['time'], (int, float)) and math.isfinite(e['time'])]
    if heartbeats and result['tracker_state'] != 'unavailable':
        result['heartbeat_unix'] = max([result['heartbeat_unix'] or 0, *heartbeats])
        result['tracker_state'] = 'live' if 0 <= now - result['heartbeat_unix'] <= 45 else 'stale'
    return result


if __name__ == '__main__':
    print(json.dumps(main(json.loads(sys.argv[1])), allow_nan=False))
