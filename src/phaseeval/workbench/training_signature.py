"""Owner approval of training (plan decision D3) and of the reward version, as one plain PhaseEval record.

The owner opens /data-review/training-signature?manifest=<sha256> in the signed-in owner session. The page shows
the exact manifest (split, sources, licenses, open findings) and each installed reward configuration (grader
version, reward table version, abstention value). One action approves or rejects. The server writes
d3-approval.v1.json. The reviewer is the session principal, never a request field. Saving starts no run.

The record has no key and no seal (owner decision, 2026-11-19). Only this route writes it, and the route accepts
only the owner session. A process with write access to the store folder can also write the file.

A joined case-set manifest (joined-case-set-v1, env-v2 fix 10 and later; see joined_case_set.py) is installed with
`install-joined`. For it, the record also holds case_sets and draw_schedule_sha256, which the env-v2 training entry
(d3_guard.verify_sets) requires, and the server refuses a decision when the manifest file on disk no longer has the
digest that the page shows. The page offers, and the server accepts, only the one installed reward configuration
whose fields equal the binding file of the current install (W102c). With `--sft-rows`, the page offers a dose with a
supervised seed, and the record holds sft_rows only when the owner chooses it.

One record holds the D3 decision and the reward acceptance: the record must name the grader version, the reward
table version and the abstention value anyway, so a second record would repeat them and need a second action.

Layout under the store root:
  reward-configs/<config sha256>.json                           reward configuration bytes, as installed
  d3-approvals/<manifest sha256>/d3-approval.v1.json            the current decision (the training host reads it)
  d3-approvals/<manifest sha256>/history/<time>-<sha12>.json    each saved decision, written once, never replaced
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import Field

from phaseeval.api.routes.attempts import Authenticated, Store
from . import joined_case_set as joined
from .case_manifest_review import read_packet, recount
from .data_review import owner
from .model import Record
from .page_routes import ASSETS, call_workbench
from .store import _atomic_write_bytes, _publish_once, _read_bytes

router = APIRouter(tags=['owner training approval'])

SCHEMA = 'd3-approval.v1'
RECORD = 'd3-approval.v1.json'
REWARD_FIELDS = ('manifest_sha256', 'grader_version', 'reward_table_version', 'abstain_reward', 'class_rewards')
APPROVALS = 'd3-approvals'
CONFIGS = 'reward-configs'
HEX64 = '^[0-9a-f]{64}$'


class DecisionRequest(Record):
    """What the page sends. The page fills each field from what it shows, so a stale page is refused."""
    decision: Literal['approved', 'rejected']
    packet_sha256: str = Field(pattern=HEX64)
    reward_config_sha256: str = Field(pattern=HEX64)
    abstain_reward: float
    sft_rows_sha256: str | None = Field(default=None, pattern=HEX64)  # set only for a dose with the supervised seed


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reward_configs(store, manifest_sha: str) -> list[dict]:
    found = []
    for path in sorted((store.root / CONFIGS).glob('*.json')):
        raw = _read_bytes(path)
        if _sha(raw) != path.stem:
            raise ValueError(f'Reward configuration {path.stem[:12]} changed after install')
        config = json.loads(raw)
        if config.get('manifest_sha256') == manifest_sha:
            found.append({'reward_config_sha256': path.stem, **{k: config.get(k) for k in REWARD_FIELDS},
                          'notes': {k: v for k, v in config.items() if k not in REWARD_FIELDS}})
    if joined.installed(store, manifest_sha):  # W102c: exactly the one configuration of the current binding file
        bound = joined.bound_reward(store, manifest_sha)
        found = [c for c in found if all(c[k] == bound[k] for k in REWARD_FIELDS)]
        if len(found) != 1:
            raise ValueError(f'{len(found)} installed reward configurations equal the binding file of this joined manifest; '
                             'exactly one must. Nothing can be approved until the operator installs again.')
    return found


def install_reward(store, config_path: Path) -> dict:
    """Store one reward configuration for the approval page. The same bytes again change nothing."""
    return install_reward_bytes(store, config_path.read_bytes())


def install_reward_bytes(store, raw: bytes) -> dict:
    config = json.loads(raw)
    missing = [k for k in REWARD_FIELDS if k not in config]
    if missing:
        raise ValueError(f'The reward configuration needs {", ".join(missing)}')
    if not joined.installed(store, config['manifest_sha256']):
        read_packet(store, config['manifest_sha256'])  # the manifest must be installed
    sha = _sha(raw)
    path = store.root / CONFIGS / f'{sha}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    _publish_once(path, raw)
    return {'reward_config_sha256': sha, 'manifest_sha256': config['manifest_sha256']}


def _sources(rows: list[dict]) -> dict:
    """Counts by source and license of the training rows, from the stored manifest bytes."""
    training = [r for r in rows if r.get('split') == 'training']
    return {'source': dict(Counter(str(r.get('source') or 'not recorded') for r in training).most_common()),
            'license': dict(Counter(str(r.get('license') or 'not recorded') for r in training).most_common())}


def current(store, sha: str) -> dict | None:
    path = store.root / APPROVALS / sha / RECORD
    return json.loads(_read_bytes(path)) if path.exists() else None


def overview(store, sha: str) -> dict:
    if joined.installed(store, sha):
        return {**joined.overview(store, sha), 'reward_configs': reward_configs(store, sha),
                'decision': current(store, sha), 'execution_authorized': False}
    found, packet_sha, raw = read_packet(store, sha)
    return {'manifest_sha256': sha, 'packet_sha256': packet_sha, 'title': found.title,
            'manifest_name': found.manifest_name, 'summary': recount(raw),
            'sources': _sources(json.loads(raw)['rows']),
            'open_findings': [q.model_dump(mode='json') for q in found.questions],
            'reward_configs': reward_configs(store, sha), 'decision': current(store, sha),
            'execution_authorized': False}


def _manifest_fields(store, sha: str, packet_sha256: str, sft_rows_sha256: str | None = None) -> dict:
    """The manifest part of the record. A joined case set (env-v2 fix 10 and later) adds case_sets and
    draw_schedule_sha256, which the training entry requires, and sft_rows when the owner chose the supervised seed;
    a row manifest keeps its counts and sources."""
    if joined.installed(store, sha):
        return joined.record_fields(store, sha, packet_sha256, sft_rows_sha256)
    if sft_rows_sha256 is not None:
        raise ValueError('A supervised seed can be bound only to a joined case-set manifest')
    found, packet_sha, raw = read_packet(store, sha)
    if packet_sha256 != packet_sha:
        raise ValueError('The manifest packet changed after you opened the page. Reload before you decide.')
    summary = recount(raw)
    return {'manifest_name': found.manifest_name, 'packet_sha256': packet_sha,
            'counts': {p: summary['counts'][p]['rows'] for p in ('holdout', 'development', 'training')},
            'sources': _sources(json.loads(raw)['rows']), 'open_findings': len(found.questions)}


def decide(store, sha: str, body: DecisionRequest, principal) -> dict:
    manifest = _manifest_fields(store, sha, body.packet_sha256, body.sft_rows_sha256)
    config = {c['reward_config_sha256']: c for c in reward_configs(store, sha)}.get(body.reward_config_sha256)
    if config is None:
        raise FileNotFoundError('This reward configuration is not installed for this manifest')
    if body.abstain_reward != config['abstain_reward']:
        raise ValueError('The abstention value differs from the reward configuration on the page. Reload.')
    record = {'schema_version': SCHEMA, 'decision': body.decision,
              'reviewer': {'principal_id': principal.principal_id, 'principal_type': principal.principal_type.value,
                           'roles': sorted(principal.roles)},
              **manifest, 'reward_config_sha256': body.reward_config_sha256, **{k: config[k] for k in REWARD_FIELDS},
              'decided_at_utc': store._clock().isoformat(), 'execution_authorized': False}
    data = json.dumps(record, sort_keys=True, indent=1).encode()
    directory = store.root / APPROVALS / sha
    stamp = record['decided_at_utc'].replace(':', '').replace('+', 'p')
    if not _publish_once(directory / 'history' / f'{stamp}-{_sha(data)[:12]}.json', data):
        raise FileExistsError('This decision is already saved.')
    _atomic_write_bytes(directory / RECORD, data)
    return {'path': str((directory / RECORD).relative_to(store.root)), 'record': record}


# --- routes ---------------------------------------------------------------------------------------


@router.get('/data-review/training-signature', include_in_schema=False)
def page():
    return FileResponse(ASSETS / 'training-signature.html', headers={'Cache-Control': 'no-cache'})


@router.get('/api/attempts/training-signature/{sha:hex64}')
def read(sha: str, store: Store, principal: Authenticated):
    owner(principal)
    return call_workbench(overview, store, sha)


@router.get('/api/attempts/training-signature/{sha:hex64}/acceptance-page')
def acceptance_page(sha: str, store: Store, principal: Authenticated):
    """The acceptance page file of a joined case set, read from its path on disk (the store keeps no copy)."""
    owner(principal)
    return PlainTextResponse(call_workbench(joined.acceptance_page_text, store, sha), headers={'Cache-Control': 'no-cache'})


@router.post('/api/attempts/training-signature/{sha:hex64}/decision', status_code=201)
def post_decision(sha: str, body: DecisionRequest, store: Store, principal: Authenticated):
    owner(principal)
    try:
        return decide(store, sha, body, principal)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# --- command line ---------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    from .cli import open_store

    parser = argparse.ArgumentParser(prog='python -m phaseeval.workbench.training_signature',
                                     description='Install a reward configuration for the owner approval page.')
    commands = parser.add_subparsers(dest='command', required=True)
    put = commands.add_parser('install-reward')
    put.add_argument('store', type=Path)
    put.add_argument('config', type=Path)
    both = commands.add_parser('install-joined', help='Install a joined case-set manifest (joined-case-set-v1) with '
                               'its D3 binding file, and the reward configuration of the binding file.')
    both.add_argument('store', type=Path)
    both.add_argument('manifest', type=Path, help='joined-case-set-manifest-*.json, unchanged')
    both.add_argument('binding', type=Path, help='d3-binding-*.json of the frozen env-v2 package')
    both.add_argument('acceptance_page', type=Path, help='OWNER-ACCEPTANCE.md that the page links to')
    both.add_argument('--split-summary', type=Path, help='split summary with the moves between partitions')
    both.add_argument('--sft-rows', type=Path, help='detrix-sft-rows.v1 row manifest that the owner may choose as the '
                      'supervised seed of the dose (optional)')
    both.add_argument('--title')
    args = parser.parse_args(argv)
    store = open_store(args.store, args.store.expanduser().resolve() / 'imports')
    if args.command == 'install-reward':
        print(json.dumps(install_reward(store, args.config), indent=1))
        return 0
    done = joined.install(store, args.manifest, args.binding, args.acceptance_page, args.title, args.split_summary,
                          args.sft_rows)
    config = json.dumps(done.pop('reward_config'), sort_keys=True, indent=1).encode()
    print(json.dumps({**done, **install_reward_bytes(store, config)}, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
