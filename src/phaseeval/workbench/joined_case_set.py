"""The joined case-set manifest (joined-case-set-v1) that the owner signs for D3, as the env-v2 training entry reads it.

The env-v2 training entry (xrd_train_openlib_v1.d3_guard.verify_sets) accepts one approval record for a training source
that loads more case sets and a draw schedule. The record must hold `case_sets` (each case set with its batch manifest,
training exclusion and proof status sha256) and `draw_schedule_sha256`, and its `manifest_sha256` must be the sha256 of
the canonical JSON of {version, case_sets, draw_schedule_sha256}. The joined manifest file on disk is those canonical
bytes. This module reads that file as it is (no rewrite), so the digest that the page shows is the digest that the
entry computes.

The operator installs the manifest with the D3 binding file of the frozen env-v2 package (`install` below). The binding
file gives the counts by partition and kind, the grader version and the reward table. The optional split summary gives
the moves between partitions. The acceptance page is named by its path and read from disk when the owner opens it:
the store keeps no copy of it.

A dose with a supervised seed also installs a row manifest (detrix-sft-rows.v1, written by the env-v2 builder
xrd_train_openlib_v1/sft_rows.py). The page then lets the owner choose the dose with that seed. Only then does the
record hold `sft_rows` (the sha256 of the row manifest bytes, its row count and its source kind). A record with no
`sft_rows` stays valid for a dose with no supervised arm. Contract: env-v2 fix 14 `d3-record-contract/CONTRACT.md`.

Layout under the store root:
  blobs/<sha256>                                         manifest, binding file and split summary bytes
  joined-case-set-packets/<manifest sha256>.json         joined-case-set-packet.v1 (the current packet)
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import Field

from .model import BlobDigest, Digest, Record, canonical_bytes
from .store import _atomic_write_bytes, _read_bytes

VERSION = 'joined-case-set-v1'
SET_FIELDS = ('case_set', 'manifest_sha256', 'exclusion_sha256', 'proof_status_sha256')
PACKETS = 'joined-case-set-packets'
REWARD_FIELDS = ('manifest_sha256', 'grader_version', 'reward_table_version', 'abstain_reward', 'class_rewards')
MAX_PAGE_BYTES = 1 << 20
MAX_ROWS_BYTES = 1 << 26
SFT_SCHEMA = 'detrix-sft-rows.v1'
SFT_SOURCE_KINDS = ('base-model-own-passing-v1',)  # a teacher source needs its own owner decision first


class JoinedCaseSetPacket(Record):
    schema_version: Literal['joined-case-set-packet.v1'] = 'joined-case-set-packet.v1'
    manifest_sha256: Digest
    manifest_name: str
    manifest_path: str = Field(min_length=1)  # the file on disk that the page and the decision check again
    title: str
    binding_sha256: Digest
    binding_name: str
    split_summary_sha256: Digest | None = None
    split_summary_name: str | None = None
    acceptance_page_path: str = Field(min_length=1)
    acceptance_page_sha256: Digest
    sft_rows_sha256: Digest | None = None  # the supervised row manifest that the owner may choose on the page
    sft_rows_path: str | None = None


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hex64(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def canonical(body: dict) -> bytes:
    """The bytes that d3_guard.joined_manifest hashes."""
    return json.dumps(body, sort_keys=True, separators=(',', ':')).encode()


def parse(raw: bytes) -> dict:
    """The joined manifest, refused unless it is exactly the canonical form that the training entry hashes."""
    try:
        body = json.loads(raw)
    except ValueError as exc:
        raise ValueError('The joined manifest is not JSON') from exc
    if not isinstance(body, dict) or set(body) != {'version', 'case_sets', 'draw_schedule_sha256'}:
        raise ValueError('The joined manifest needs exactly version, case_sets and draw_schedule_sha256')
    if body['version'] != VERSION:
        raise ValueError(f'The joined manifest version must be {VERSION}')
    rows = body['case_sets']
    if not isinstance(rows, list) or not rows or any(
            not isinstance(r, dict) or set(r) != set(SET_FIELDS) or not isinstance(r['case_set'], str) or not r['case_set']
            or not all(_hex64(r[f]) for f in SET_FIELDS[1:]) for r in rows):
        raise ValueError(f'Each case set needs exactly {", ".join(SET_FIELDS)}, with sha256 values')
    names = [r['case_set'] for r in rows]
    if names != sorted(set(names)):
        raise ValueError('The case sets must be unique and sorted by name, as the training entry orders them')
    if not _hex64(body['draw_schedule_sha256']):
        raise ValueError('draw_schedule_sha256 is not a sha256')
    if canonical(body) != raw:
        raise ValueError('The joined manifest is not in canonical form: the training entry would compute another digest')
    return body


def is_joined(raw: bytes) -> bool:
    try:
        return isinstance(body := json.loads(raw), dict) and body.get('version') == VERSION
    except ValueError:
        return False


def packet_path(store, sha: str) -> Path:
    return store.root / PACKETS / f'{sha}.json'


def installed(store, sha: str) -> bool:
    return packet_path(store, sha).exists()


def read_packet(store, sha: str) -> tuple[JoinedCaseSetPacket, str, bytes]:
    path = packet_path(store, sha)
    if not path.exists():
        raise FileNotFoundError('Joined case-set manifest not installed')
    raw = _read_bytes(path)
    found = JoinedCaseSetPacket.model_validate_json(raw)
    if found.manifest_sha256 != sha:
        raise ValueError('The packet names another manifest')
    return found, _sha(raw), store.read_blob(BlobDigest(sha))


def _counts(binding: dict) -> dict:
    counts = binding.get('counts_of_the_case_set_unit') or {}
    pool, parts, kinds = counts.get('pool'), counts.get('by_partition'), counts.get('by_partition_and_kind')
    if not isinstance(pool, int) or not isinstance(parts, dict) or not isinstance(kinds, dict):
        raise ValueError('The binding file needs counts_of_the_case_set_unit with pool, by_partition and by_partition_and_kind')
    if sum(parts.values()) != pool or sum(kinds.values()) != pool:
        raise ValueError('The counts of the binding file do not add up to the pool')
    for key in kinds:
        if key.split('/')[0] not in parts:
            raise ValueError(f'The kind count {key} names an unknown partition')
    for part, n in parts.items():
        if sum(v for k, v in kinds.items() if k.split('/')[0] == part) != n:
            raise ValueError(f'The kind counts of partition {part} do not add up')
    return {'pool': pool, 'by_partition': parts, 'by_partition_and_kind': kinds,
            'proven_pairs_by_partition_and_kind': counts.get('proven_pairs_by_partition_and_kind') or {}}


def _moves(summary: dict, counts: dict) -> dict:
    after = (summary.get('after') or {}).get('cases_by_part')
    if after != counts['by_partition']:
        raise ValueError('The split summary does not describe the split of the binding file (cases by partition differ)')
    return {'before': (summary.get('before') or {}).get('cases_by_part') or {},
            **{k: summary.get(k) or {} for k in ('system_moves', 'case_moves', 'case_moves_by_kind')}}


def sft_rows_view(raw: bytes, sha: str, grader_version: str) -> dict:
    """What the page shows of a row manifest (counts only, no case id), after the checks of what its values mean.
    The training entry checks each row again (partition, model, token limit, a regrade of a sample)."""
    try:
        body = json.loads(raw)
    except ValueError as exc:
        raise ValueError('The supervised row manifest is not JSON') from exc
    if not isinstance(body, dict) or body.get('schema_version') != SFT_SCHEMA:
        raise ValueError(f'The supervised row manifest must have schema_version {SFT_SCHEMA}')
    if body.get('source_kind') not in SFT_SOURCE_KINDS:
        raise ValueError(f'The supervised row source kind must be one of {", ".join(SFT_SOURCE_KINDS)}: '
                         'another source needs its own owner decision first')
    if body.get('joined_manifest_sha256') != sha:
        raise ValueError('The supervised row manifest names another joined manifest')
    if body.get('grader_version') != grader_version:
        raise ValueError('The supervised rows were passed by another grader version than the one on this page')
    rows, counts = body.get('rows'), body.get('counts') or {}
    if not isinstance(rows, list) or not rows or counts.get('rows') != len(rows):
        raise ValueError('The supervised row manifest needs rows, and counts.rows equal to the number of rows')
    if any(not isinstance(r, dict) or r.get('partition') != 'training' or (r.get('grade') or {}).get('status') != 'pass'
           or r.get('case_kind') is None for r in rows):
        raise ValueError('Each supervised row must be a passed attempt on a training-partition case')
    by_kind = dict(sorted(Counter(r['case_kind'] for r in rows).items()))
    if (counts.get('by_case_kind') or by_kind) != by_kind:
        raise ValueError('counts.by_case_kind of the supervised row manifest does not match its rows')
    return {'sha256': _sha(raw), 'row_count': len(rows), 'source_kind': body['source_kind'], 'model': body.get('model'),
            'grader_version': body['grader_version'], 'token_limit': body.get('token_limit'), 'by_case_kind': by_kind,
            'by_case_set': dict(sorted(Counter(r.get('case_set') for r in rows).items()))}


def install(store, manifest: Path, binding: Path, acceptance_page: Path, title: str | None = None,
            split_summary: Path | None = None, sft_rows: Path | None = None) -> dict:
    """Store the joined manifest, its binding file, the split summary and the optional supervised row manifest, write
    the packet, and return the reward configuration (REWARD_FIELDS of the binding file) for
    training_signature.install_reward_bytes."""
    raw = manifest.read_bytes()
    body = parse(raw)
    sha = _sha(raw)
    binding_raw = binding.read_bytes()
    bound = json.loads(binding_raw)
    fields = bound.get('approval_record_fields') or {}
    if bound.get('joined_manifest_sha256') != sha or fields.get('manifest_sha256') != sha:
        raise ValueError('The binding file binds another joined manifest')
    if fields.get('case_sets') != body['case_sets'] or fields.get('draw_schedule_sha256') != body['draw_schedule_sha256']:
        raise ValueError('The case sets or the draw schedule of the binding file differ from the joined manifest')
    missing = [k for k in REWARD_FIELDS if k not in fields]
    if missing:
        raise ValueError(f'The binding file needs approval_record_fields {", ".join(missing)}')
    counts = _counts(bound)
    blobs = {sha: raw, _sha(binding_raw): binding_raw}
    summary_fields: dict = {}
    if split_summary is not None:
        summary_raw = split_summary.read_bytes()
        _moves(json.loads(summary_raw), counts)
        blobs[_sha(summary_raw)] = summary_raw
        summary_fields = {'split_summary_sha256': _sha(summary_raw), 'split_summary_name': split_summary.name}
    if sft_rows is not None:
        rows_raw = _read_bytes(sft_rows.resolve(), MAX_ROWS_BYTES)
        sft_rows_view(rows_raw, sha, fields['grader_version'])
        blobs[_sha(rows_raw)] = rows_raw
        summary_fields |= {'sft_rows_sha256': _sha(rows_raw), 'sft_rows_path': str(sft_rows.resolve())}
    page_raw = _read_bytes(acceptance_page.resolve(), MAX_PAGE_BYTES)
    packet = JoinedCaseSetPacket(manifest_sha256=sha, manifest_name=manifest.name, manifest_path=str(manifest.resolve()),
                                 title=title or f'Joined case set {manifest.name}', binding_sha256=_sha(binding_raw),
                                 binding_name=binding.name, acceptance_page_path=str(acceptance_page.resolve()),
                                 acceptance_page_sha256=_sha(page_raw), **summary_fields)
    data = canonical_bytes(packet)
    store._put_blobs({**blobs, _sha(data): data})  # each packet stays readable by digest after a new install
    path = packet_path(store, sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(path, data)
    return {'manifest_sha256': sha, 'packet_sha256': _sha(data), 'counts': counts['by_partition'],
            'reward_config': {k: fields[k] for k in REWARD_FIELDS}}


def bound_reward(store, sha: str) -> dict:
    """REWARD_FIELDS of the binding file of the current install. For a joined manifest, the page offers and the writer
    accepts only the installed reward configuration with these values (W102c): a configuration of an older install
    stays on disk, because the store is additive, but it cannot be approved."""
    packet, _, _ = read_packet(store, sha)
    fields = json.loads(store.read_blob(BlobDigest(packet.binding_sha256))).get('approval_record_fields') or {}
    return {k: fields.get(k) for k in REWARD_FIELDS}


def _file_state(path: str, expected: str, maximum: int) -> dict:
    """The file at path now: its sha256 and whether it equals the digest that was installed."""
    try:
        now = _sha(_read_bytes(Path(path), maximum))
    except Exception:  # noqa: BLE001  any read failure is shown as a missing file and refuses a decision
        return {'path': path, 'sha256': None, 'matches': False, 'expected_sha256': expected}
    return {'path': path, 'sha256': now, 'matches': now == expected, 'expected_sha256': expected}


def manifest_on_disk(packet: JoinedCaseSetPacket) -> dict:
    return _file_state(packet.manifest_path, packet.manifest_sha256, 1 << 24)


def acceptance_page_on_disk(packet: JoinedCaseSetPacket) -> dict:
    return _file_state(packet.acceptance_page_path, packet.acceptance_page_sha256, MAX_PAGE_BYTES)


def _sft_rows(store, packet: JoinedCaseSetPacket, binding: dict) -> dict | None:
    if not packet.sft_rows_sha256:
        return None
    raw = store.read_blob(BlobDigest(packet.sft_rows_sha256))
    grader = (binding.get('approval_record_fields') or {}).get('grader_version')
    return {**sft_rows_view(raw, packet.manifest_sha256, grader),
            'on_disk': _file_state(packet.sft_rows_path, packet.sft_rows_sha256, MAX_ROWS_BYTES)}


def acceptance_page_text(store, sha: str) -> str:
    packet, _, _ = read_packet(store, sha)
    state = acceptance_page_on_disk(packet)
    if not state['matches']:
        raise ValueError('The acceptance page file changed or is missing since the install. The operator installs again.')
    return _read_bytes(Path(packet.acceptance_page_path), MAX_PAGE_BYTES).decode()


def overview(store, sha: str) -> dict:
    packet, packet_sha, raw = read_packet(store, sha)
    body = parse(raw)
    binding = json.loads(store.read_blob(BlobDigest(packet.binding_sha256)))
    counts = _counts(binding)
    moves = None
    if packet.split_summary_sha256:
        moves = _moves(json.loads(store.read_blob(BlobDigest(packet.split_summary_sha256))), counts)
    grader = binding.get('grader_binding') or {}
    return {'manifest_kind': VERSION, 'manifest_sha256': sha, 'packet_sha256': packet_sha, 'title': packet.title,
            'manifest_name': packet.manifest_name, 'manifest_on_disk': manifest_on_disk(packet),
            'case_sets': body['case_sets'], 'draw_schedule_sha256': body['draw_schedule_sha256'],
            'counts': counts, 'moves': moves, 'binding': {'name': packet.binding_name, 'sha256': packet.binding_sha256,
                                                          'version': binding.get('version'),
                                                          'env_version': grader.get('env_version'),
                                                          'grader_version': grader.get('grader_version')},
            'evaluation_monitors': binding.get('evaluation_monitors') or [],
            'acceptance_page': acceptance_page_on_disk(packet), 'sft_rows': _sft_rows(store, packet, binding)}


def record_fields(store, sha: str, packet_sha256: str, sft_rows_sha256: str | None = None) -> dict:
    """The joined-manifest fields of a decision record, after the checks that refuse a stale or changed manifest.
    `sft_rows` is in the record only when the owner chose the dose with the supervised seed on the page."""
    packet, packet_sha, raw = read_packet(store, sha)
    if packet_sha256 != packet_sha:
        raise ValueError('The manifest packet changed after you opened the page. Reload before you decide.')
    disk = manifest_on_disk(packet)
    if not disk['matches']:
        raise ValueError(f'The manifest file on disk ({packet.manifest_path}) does not match the digest on this page '
                         f'({sha}). No record is written.')
    page = acceptance_page_on_disk(packet)
    if not page['matches']:
        raise ValueError('The acceptance page file changed or is missing since the install. No record is written.')
    body = parse(raw)
    binding = json.loads(store.read_blob(BlobDigest(packet.binding_sha256)))
    counts = _counts(binding)
    seed = {}
    if sft_rows_sha256 is not None:
        rows = _sft_rows(store, packet, binding)
        if rows is None or rows['sha256'] != sft_rows_sha256:
            raise ValueError('The supervised row manifest that you chose is not the one installed for this page. Reload.')
        if not rows['on_disk']['matches']:
            raise ValueError(f'The supervised row manifest on disk ({packet.sft_rows_path}) does not match the digest '
                             'on this page. No record is written.')
        seed = {'sft_rows': {'manifest_sha256': rows['sha256'], 'row_count': rows['row_count'],
                             'source_kind': rows['source_kind']}}
    return {**seed, 'manifest_kind': VERSION, 'manifest_name': packet.manifest_name, 'manifest_path': packet.manifest_path,
            'packet_sha256': packet_sha, 'case_sets': body['case_sets'],
            'draw_schedule_sha256': body['draw_schedule_sha256'], 'binding_sha256': packet.binding_sha256,
            'split_summary_sha256': packet.split_summary_sha256,
            'acceptance_page': {'path': packet.acceptance_page_path, 'sha256': packet.acceptance_page_sha256},
            'counts': {'pool': counts['pool'], 'by_partition': counts['by_partition'],
                       'by_partition_and_kind': counts['by_partition_and_kind']}}
