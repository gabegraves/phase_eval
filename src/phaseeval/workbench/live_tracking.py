"""Owner-only links and run control. Native trackers keep the metrics and traces."""
from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import Field, TypeAdapter, field_validator

from phaseeval.api.routes.attempts import Authenticated, Store
from .data_review import owner
from .model import Record, SafeID
from .store import _read_bytes
from .native_tracking import socket_path

router = APIRouter(tags=['owner run tracking'])


class RegisteredRun(Record):
    run_id: SafeID
    run_directory: str
    worker_unit: str
    control_script: str | None = None
    # This flag is operator configuration, never a claim supplied by the tracker.
    langfuse_access_verified: bool = False
    mlflow_browser_origin: str | None = None

    @field_validator('run_directory', 'control_script')
    @classmethod
    def absolute_path(cls, value):
        if value is not None and (not Path(value).is_absolute() or '..' in Path(value).parts):
            raise ValueError('Use an absolute registered rig path')
        return value

    @field_validator('worker_unit')
    @classmethod
    def unit_name(cls, value):
        if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', value):
            raise ValueError('Use a registered systemd service name')
        return value

    @field_validator('mlflow_browser_origin')
    @classmethod
    def authenticated_origin(cls, value):
        # ponytail: no native MLflow browser link until an authenticated destination is
        # deployed. The rig's unauthenticated loopback server is read through SSH only.
        if value is not None:
            raise ValueError('Native MLflow browser access has not been verified')
        return value


class StopRequest(Record):
    reason: str = Field(min_length=1, max_length=1000)

    @field_validator('reason')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Describe why this run should stop')
        return value.strip()


def registered(store, run_id):
    path = store.root / 'private' / 'tracking-runs.json'
    try:
        rows = TypeAdapter(list[RegisteredRun]).validate_json(_read_bytes(path))
    except FileNotFoundError:
        rows = []
    except ValueError as exc:
        raise HTTPException(503, 'Run tracking configuration is invalid') from exc
    if len({r.run_id for r in rows}) != len(rows):
        raise HTTPException(503, 'Run tracking configuration has duplicate identities')
    for row in rows:
        if row.run_id == run_id:
            return row
    raise HTTPException(404, 'This run has no registered tracking connection')


def probe(run, *, stop_by=None, reason=None):
    """No browser-controlled host, path or command reaches SSH."""
    args = run.model_dump() | {'stop_by': stop_by, 'reason': reason}
    script = Path(__file__).with_name('tracking_probe.py').read_text()
    command = shlex.join(['python3', '-', json.dumps(args, separators=(',', ':'))])
    try:
        result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
            'calclaw-rig', command], input=script, text=True, capture_output=True, timeout=12, check=False)
        if result.returncode or len(result.stdout) > 1_000_000:
            raise ValueError('Rig probe failed')
        response = json.loads(result.stdout)
        if not isinstance(response, dict) or response.get('run_id') != run.run_id:
            raise ValueError('Rig response has a different run identity')
        return response
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        # A timeout after Stop may mean it was delivered. Reconcile by reading, never
        # tell the owner that a failed connection proves no request was made.
        message = ('Rig connection unavailable. A stop request may have arrived. Check run status before retrying.'
            if stop_by else 'Rig connection unavailable. Live tracking could not be refreshed.')
        raise HTTPException(503, message) from exc


def view(run, result):
    result['control_enabled'] = run.control_script is not None
    result['native_links'] = {'mlflow': None, 'langfuse': []}
    result['native_access'] = {
        'mlflow': 'Native browser access is withheld until destination authentication is verified.',
        'langfuse': 'Verified destination access.' if run.langfuse_access_verified else 'Destination access has not been verified.',
    }
    available = {}
    for service in ('mlflow', 'langfuse'):
        try:
            socket_path(service)
            available[service] = True
        except HTTPException:
            available[service] = False
    native_id, experiment = result.get('mlflow_run_id'), str(result.get('experiment_id', ''))
    if available['mlflow'] and isinstance(native_id, str) and re.fullmatch(r'[0-9a-f]{32}', native_id) and experiment.isdecimal():
        result['native_links']['mlflow'] = f'/native/mlflow/#/experiments/{experiment}/runs/{native_id}'
        result['native_access']['mlflow'] = 'Read-only native view through your PhaseEval owner session.'
    # Both destinations authorize every request. URLs contain validated identities,
    # never a producer-provided origin or credential.
    if available['langfuse']:
        result['native_access']['langfuse'] = 'Owner access only. Langfuse also requires its own sign-in.'
        for row in result.get('attempts', []):
            trace = row.get('langfuse_trace_id')
            if isinstance(trace, str) and re.fullmatch(r'[0-9a-f]{32}', trace):
                result['native_links']['langfuse'].append({'attempt_id': row['attempt_id'],
                    'url': f'/project/default/traces/{trace}'})
    return result


@router.get('/api/attempts/tracking/{run_id}')
def get_tracking(run_id: SafeID, store: Store, principal: Authenticated):
    owner(principal)
    run = registered(store, run_id)
    return view(run, probe(run))


@router.post('/api/attempts/tracking/{run_id}/stop')
def stop_tracking(run_id: SafeID, request: StopRequest, store: Store, principal: Authenticated):
    owner(principal)
    run = registered(store, run_id)
    if run.control_script is None:
        raise HTTPException(403, 'This run remains under command-center control')
    return view(run, probe(run, stop_by=principal.principal_id, reason=request.reason))
