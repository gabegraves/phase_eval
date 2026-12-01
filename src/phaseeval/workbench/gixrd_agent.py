"""Local-model agent runs on the GIXRD workflow, for development review before any SFT or RL.

The owner starts a run on one measurement from /gixrd. A thread in this server process calls the
OpenAI-compatible endpoint the server is configured with: PHASEEVAL_GIXRD_AGENT_BASE_URL, a
loopback http URL such as an SSH tunnel to the rig, and PHASEEVAL_GIXRD_AGENT_MODEL, the served
model id. The browser never supplies an endpoint, and the model never sees one.

The model's tool calls execute through gixrd_review, the functions the expert's page calls, as a
principal that exists for one run only (gixrd-agent-<run id>, role gixrd_analyst). It has no
credential outside this process. It reads the measurement, its declared source context, its
reference positions and only its own attempts. It never reads expert attempts, rationales,
judgments, review timing or data-use decisions. No tool takes a URL, a file path or a command.

Each run is one record, rewritten atomically after every event, so the page shows each call and
result while the run is active and after a reload or a server restart:

    gixrd/agent-runs/<m>/<run_id>.json                 the run: configuration, steps, status
    gixrd/agent-runs/<m>/requests/<request_id>.json    {request_sha256, run_id}: idempotent start

The record keeps every visible model message, the exact tool arguments and observations,
timestamps, the input, settings, reference and result hashes, the system prompt, the tool schemas,
the model, decoding and budget. Each model request is rebuilt from the recorded steps and its
sha256 is recorded. Private reasoning the server returns is neither stored nor sent back to the
model; the record keeps its length only. Completion is not scientific acceptance, and a run grants
no evaluation, training or other data use.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import AwareDatetime, Field, JsonValue, ValidationError, model_validator

from phaseeval import gixrd as g
from phaseeval import gixrd_structures as structures
from phaseeval.api.auth import Principal, PrincipalType
from phaseeval.api.routes.attempts import Authenticated, Store

from . import gixrd_review as review
from .model import Digest, OptionalTiming, Record, ReviewTiming, SafeID, canonical_bytes
from .store import CustodyError, _atomic_write_bytes, _publish_once, _read_bytes

router = APIRouter(tags=['gixrd agent'])
API = review.API
# Version 2: read_profile states that start counts within the selection and explains an empty page;
# submit's schema states the assigned_to rule. Version 3: range bounds the model can execute are
# exact; submit requires profile rows from the attempt's region and claims that agree with the
# attempt. Runs of different versions are not one cohort.
HARNESS, HARNESS_VERSION = 'phaseeval.gixrd_agent', '4'
BASE_URL_ENV, MODEL_ENV = 'PHASEEVAL_GIXRD_AGENT_BASE_URL', 'PHASEEVAL_GIXRD_AGENT_MODEL'
ENDPOINT_LABEL = 'local OpenAI-compatible endpoint (server configuration)'
PURPOSE = ('Development run. Not an evaluation, benchmark, reward or training run. '
           'Completion is not scientific acceptance, and the run grants no data use.')
MODEL_READS = ('This measurement: specimen, question, geometry, X-ray lines, substrate, declared source context and what was not supplied',
               'The native profile rows', 'The supplied reference positions', 'The analysis attempts of this run only')
MODEL_NEVER_READS = ('Expert attempts and their rationales', 'Judgments, tool-call feedback and review timing', 'Data-use decisions',
                     'Other agent runs', 'The endpoint, server paths and credentials')
RUN_ID = re.compile(r'^run-[0-9a-f]{12}$')
ACTIVE = ('queued', 'running')
# ponytail: one local server process serves one model; add a queue only when runs must wait.
MAX_ACTIVE = 1
MAX_RESPONSE_BYTES = 4_000_000
MAX_OBSERVATION_CHARS = 24_000
PROFILE_ROWS = 300
DECODING = {'temperature': 0.6, 'top_p': 0.95}  # Qwen's suggested sampling for its reasoning mode, stated explicitly

_clock = time.monotonic  # run deadlines; software tests advance it
_SOURCE = Path(__file__)
_RUNS = threading.Lock()  # guards _LIVE, starts and the marking of interrupted runs


class ProviderError(RuntimeError):
    """The model endpoint failed or answered outside the OpenAI chat-completions shape."""


# ---------------------------------------------------------------------------
# Requests and tool arguments. The tool schemas the model receives are generated from these
# models, and the same models validate the model's arguments.
# ---------------------------------------------------------------------------

class Budget(Record):
    """Bounds of one run. Defaults are software starting values, not tuned limits."""
    max_turns: int = Field(default=16, ge=1, le=40)  # model responses
    max_tool_calls: int = Field(default=40, ge=1, le=120)
    max_seconds: int = Field(default=1200, ge=60, le=3600)  # whole run, wall time
    request_timeout_seconds: int = Field(default=300, ge=10, le=900)  # one model request
    max_output_tokens: int = Field(default=6144, ge=256, le=16384)  # per response, reasoning included
    max_context_chars: int = Field(default=160_000, ge=10_000, le=400_000)  # messages sent in one request


class StartRequest(Record):
    request_id: SafeID  # the page's retry key: the same id and body, timing aside, return the same run
    task: Annotated[str, Field(min_length=1, max_length=4000)] | None = None  # None: the measurement's question
    budget: Budget = Budget()
    timing: OptionalTiming  # the owner's cumulative review time; checkpointed, never part of the request identity


class StopRequest(Record):
    timing: OptionalTiming


class NoArguments(Record):
    pass


class ProfileRead(Record):
    """Rows of the native profile in its file axis. Bounds are inclusive."""
    x_min: Annotated[float, Field(allow_inf_nan=False)] | None = Field(default=None, description='Lowest x to select, inclusive, in the file axis. Omit for no lower bound.')
    x_max: Annotated[float, Field(allow_inf_nan=False)] | None = Field(default=None, description='Highest x to select, inclusive, in the file axis. Omit for no upper bound.')
    start: int = Field(default=0, ge=0, description='Offset within the selected rows: 0 is the first selected row. It is not the row column. '
                       'To continue, send the next_start of the previous page with the same x_min and x_max.')
    limit: int = Field(default=200, ge=1, le=PROFILE_ROWS, description=f'Rows to return, at most {PROFILE_ROWS}.')


class StructureSearch(Record):
    elements: tuple[Annotated[str, Field(pattern=r'^[A-Z][a-z]?$')], ...] = Field(
        min_length=1, max_length=8, description='Element symbols, for example ["Ba", "Zr", "S", "O"]. Entries made only of these elements are returned.')


class AgentAnalysis(Record):
    """gixrd_review.AnalysisRequest without the retry key and review timing, which the harness owns."""
    parent: Digest | None = None
    settings: g.Settings | None = None
    references: g.References | None = None
    library: review.LibraryReferences | None = None
    rationale: Annotated[str, Field(min_length=1, max_length=2000)] | None = None

    @model_validator(mode='after')
    def one_reference_source(self):
        if self.references is not None and self.library is not None:
            raise ValueError('Give references or library, not both')
        return self


class Comparison(Record):
    a: Digest
    b: Digest


class Submission(Record):
    attempt: Digest  # the attempt of this run the claims describe
    claims: tuple[review.Claim, ...] = Field(min_length=1, max_length=200)
    summary: Annotated[str, Field(min_length=1, max_length=4000)]
    unresolved: tuple[Annotated[str, Field(min_length=1, max_length=1000)], ...] = Field(default=(), max_length=50)

    @model_validator(mode='after')
    def one_call_per_target(self):
        if len({c.target for c in self.claims}) != len(self.claims):
            raise ValueError('Each target has one call')
        return self


TOOLS = {
    'get_measurement': (NoArguments, 'The measurement context: specimen, question, geometry, X-ray lines, substrate, '
                        'declared public source context, what was not supplied, the scope of the analysis and the default settings. '
                        'x_range and q_range_inv_angstrom are the exact values of the first and last rows.'),
    'read_profile': (ProfileRead, f'Native profile rows [row, x, q, intensity]. row numbers the rows of the whole file. x is in the file axis '
                     f'(2θ in degrees, or q in Å⁻¹); q is in Å⁻¹ from Kα1. x and q are exact, so a row\'s q can bound an analysis region. '
                     f'Select with inclusive x_min and x_max, then page with start and limit '
                     f'(at most {PROFILE_ROWS} rows). start counts within the selection, from 0. Continue with next_start. '
                     'submit counts the rows of successful pages that an earlier response requested, because you have received them. '
                     'A page requested in the same response as submit, and empty, refused and clipped pages, count for nothing.'),
    'get_references': (NoArguments, 'The supplied reference positions: each phase id, name, role and source, and each reflection with d (Å), '
                       'hkl, q (Å⁻¹, Kα1), the Kα2 position in the same q axis and 2θ. A selection, not every reflection.'),
    'search_structures': (StructureSearch, 'Candidate phases from the server structure library: entries made only of the given elements, with '
                          'id, name, formula, space group and source. A candidate list, not an answer, and not every known phase. '
                          'Pass chosen ids to analyze as library.structures.'),
    'analyze': (AgentAnalysis, 'Run the PhaseEval GIXRD analysis, the same operation the expert runs, and store it as a new attempt of this run. '
                'Omitted settings come from parent, else the defaults. Omitted references come from parent, else the measurement. '
                'library replaces the reference set with structure library entries: structures is a list of {id, role}, role film_candidate '
                'or substrate, and their powder lines are calculated for this measurement with relative intensities; lines below '
                'min_relative_intensity percent are left out. '
                'parent must be an attempt of this run. Returns the attempt id, peaks, reference matches and resolved values. '
                'coverage is the share of the analyzed region within the match tolerance of any reference position: near 1, a match is weak evidence. '
                'For references with calculated intensities, strong_lines counts their strong lines that are matched, absent '
                '(no signal above the detection limit) or not assessable.'),
    'compare': (Comparison, 'What differs between two attempts of this run: settings, references, paired peaks, per-reference match counts '
                'and unexplained peaks. It does not say which attempt is correct.'),
    'submit': (Submission, 'Submit conclusions for one attempt of this run. This ends the run. One claim per target. '
               'target phase:<reference id>: call supported, not_supported or cannot_assess. '
               'target peak:<index>: call assigned with assigned_to, one reference id, only when you attribute the peak to that reference. '
               'When several references lie within tolerance and the evidence does not separate them, call the peak unresolved, '
               'give no assigned_to and name the candidates in the reason. Other peak calls: not_a_reflection, cannot_assess. '
               'Every claim gives a reason that cites the evidence. List unresolved limits. '
               'submit is refused, and can be corrected, unless: (1) a read_profile call of an earlier response in this run has returned '
               'at least one row inside the analyzed region of this attempt; a read in the same response as submit does not count; (2) assigned_to is a reference the attempt lists in explained_by of that peak; '
               '(3) a phase called supported explains at least one peak of the attempt. These checks compare claims with the attempt '
               'only. They do not test physical truth. unresolved, not_a_reflection, cannot_assess and not_supported are not checked against the attempt.'),
}


# Definitions whose runtime rules the plain JSON Schema leaves out. The model receives the rule;
# the runtime model still validates.
ACTOR_DEFINITIONS = {'Claim': review.Claim.actor_schema}


def _inline(schema: dict) -> dict:
    """The model's JSON Schema with local $refs resolved, so a tool-call parser sees one object."""
    definitions = {k: ACTOR_DEFINITIONS[k]() if k in ACTOR_DEFINITIONS else v for k, v in schema.get('$defs', {}).items()}

    def walk(node):
        if isinstance(node, dict):
            if '$ref' in node:
                return walk(definitions[node['$ref'].rsplit('/', 1)[1]]) | {k: walk(v) for k, v in node.items() if k != '$ref'}
            return {k: walk(v) for k, v in node.items() if k != '$defs'}
        return [walk(v) for v in node] if isinstance(node, list) else node
    return walk(schema)


def tool_schemas(tools: dict | None = None) -> list[dict]:
    return [{'type': 'function', 'function': {'name': name, 'description': text, 'parameters': _inline(model.model_json_schema())}}
            for name, (model, text) in (TOOLS if tools is None else tools).items()]


def system_prompt(budget: Budget) -> str:
    return '\n'.join((
        'You analyze one grazing-incidence X-ray diffraction (GIXRD) profile of a thin film in PhaseEval.',
        'Work only through the tools. Inspect the measurement context, the native profile and the supplied reference positions.',
        'submit is refused until a read_profile call of an earlier response has returned native rows inside the analyzed region of the submitted attempt.',
        'Choose the analysis settings and run the analysis. Change settings or references when the evidence calls for it, and compare your own attempts.',
        'search_structures lists candidate phases by element. analyze can take them as library references, which carry calculated intensities.',
        'Then call submit once, for the attempt your conclusions describe. Submission ends the run.',
        'Scope of the analysis. Your conclusions must stay inside it:',
        *(f'- {line}' for line in g.SCOPE),
        'Rules for conclusions:',
        '- A reference position within the tolerance supports a hypothesis. It does not identify a phase.',
        '- When coverage is high, many references would match any peak. Say so, and weigh absent strong lines.',
        '- Cite peak indexes, Δq values and the settings that produced them. Do not invent phases, positions or quantities.',
        '- State what remains unresolved and what evidence would resolve it.',
        f'You have at most {budget.max_turns} responses and {budget.max_tool_calls} tool calls in {budget.max_seconds} seconds. '
        'Every tool result states what remains. In the final response only submit is executed.',
        'An expert reviews your attempts and conclusions. This run does not assess scientific validity.'))


# ---------------------------------------------------------------------------
# Server configuration and the model endpoint
# ---------------------------------------------------------------------------

def configured() -> tuple[str, str] | None:
    """(base URL, model id) from the server environment, or None when no model is configured."""
    url, model = os.environ.get(BASE_URL_ENV, '').strip(), os.environ.get(MODEL_ENV, '').strip()
    if not url and not model:
        return None
    if not url or not model:
        raise ValueError(f'Set both {BASE_URL_ENV} and {MODEL_ENV}')
    parts = urlsplit(url)
    if (parts.scheme != 'http' or parts.hostname not in ('127.0.0.1', 'localhost', '::1') or parts.username
            or parts.password or parts.query or parts.fragment):
        raise ValueError(f'{BASE_URL_ENV} must be a loopback http URL without credentials, for example http://127.0.0.1:18942/v1')
    return url.rstrip('/'), model


# One fixed stdlib worker process per request, as in harness/agent/run_agent.py. Its total time is
# bounded by communicate(timeout), unlike a socket timeout, which bounds each read only. Stop kills
# it. It uses no proxy and refuses redirects, so a prompt cannot follow a redirect off loopback.
HTTP_WORKER = r"""
import json, sys, urllib.error, urllib.request
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
r = json.load(sys.stdin)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
body = r['body'].encode() if r['body'] is not None else None
request = urllib.request.Request(r['url'], data=body, method=r['method'], headers={'Content-Type': 'application/json'} if body else {})
try:
    with opener.open(request, timeout=r['timeout']) as response:
        raw = response.read(r['limit'] + 1)
    out = {'error': 'The response is larger than %d bytes' % r['limit']} if len(raw) > r['limit'] else {'body': raw.decode('utf-8', 'replace')}
except urllib.error.HTTPError as exc:
    out = {'error': 'HTTP %d: redirects are refused' % exc.code if 300 <= exc.code < 400 else 'HTTP %d: %s' % (exc.code, exc.read(600).decode('utf-8', 'replace'))}
except Exception as exc:
    out = {'error': '%s: %s' % (type(exc).__name__, getattr(exc, 'reason', exc))}
json.dump(out, sys.stdout)
"""


def _http(method: str, url: str, body: bytes | None, timeout: float, register) -> dict:
    """One request in a worker process killed at timeout seconds in total. register(process)
    hands the worker to the run so a stop can kill it; it returns False when the run already stopped."""
    request = json.dumps({'method': method, 'url': url, 'body': body.decode() if body is not None else None,
                          'timeout': timeout, 'limit': MAX_RESPONSE_BYTES})
    with subprocess.Popen([sys.executable, '-I', '-c', HTTP_WORKER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as process:
        try:
            if not register(process):
                process.kill()
                process.communicate()
                raise ProviderError('The run was stopped before the request was sent')
            try:
                stdout, stderr = process.communicate(request, timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise ProviderError(f'The request exceeded its {timeout:.0f}-second limit. The local request worker was terminated.') from None
        finally:
            register(None)
    if process.returncode:
        raise ProviderError(f'The local request worker ended with code {process.returncode}: {stderr[-300:]}')
    try:
        out = json.loads(stdout)
        if 'error' in out:
            raise ProviderError(out['error'])
        value = json.loads(out['body'])
    except (ValueError, KeyError, TypeError):
        raise ProviderError('The response is not JSON') from None
    if not isinstance(value, dict):
        raise ProviderError('The response is not a JSON object')
    return value


TRANSPORT = _http  # (method, url, body, timeout, register) -> dict. Software tests replace it with a fake endpoint.


def _probe(url: str, model: str, timeout: float, register) -> dict:
    """The served model's identity, from the endpoint's own model list."""
    rows = TRANSPORT('GET', url + '/models', None, timeout, register).get('data')
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    found = next((r for r in rows if r.get('id') == model), None)
    if found is None:
        raise ProviderError(f'The endpoint does not serve model {model}. It serves: {", ".join(str(r.get("id")) for r in rows) or "nothing"}')
    root = found.get('root')
    return {'id': model, 'root_name': Path(root).name if isinstance(root, str) else None,
            'max_model_len': found.get('max_model_len') if type(found.get('max_model_len')) is int else None,
            'owned_by': found.get('owned_by') if isinstance(found.get('owned_by'), str) else None}


# ---------------------------------------------------------------------------
# Tools. Each runs as the run's own principal through gixrd_review.
# ---------------------------------------------------------------------------

def _r(value):
    """6 significant digits, for values the model reads. Range bounds the model can execute are never rounded."""
    return None if value is None else float(f'{value:.6g}')


def _context(store, agent, m, args, run, call):
    found, profile, references = review.measurement(store, m)
    q = g.q_axis(profile, found.wavelength_angstrom)
    p = found.public_source
    return {'measurement': m, 'specimen': found.specimen.model_dump(mode='json'), 'question': found.question,
            'geometry': found.geometry.model_dump(mode='json') if found.geometry else None, 'axis': found.axis, 'wavelength_angstrom': found.wavelength_angstrom,
            'spectrum': found.spectrum.model_dump(mode='json') if found.spectrum else None, 'instrument': found.instrument,
            'substrate': found.substrate.model_dump(mode='json', exclude_none=True), 'intensity_unit': found.intensity_unit,
            'points': found.points, 'x_range': list(found.x_range), 'q_range_inv_angstrom': [float(q[0]), float(q[-1])],
            'not_supplied': list(found.not_supplied), 'conversion': found.conversion, 'source_metadata': found.source_metadata,
            'public_source': None if p is None else {k: getattr(p, k) for k in ('url', 'doi', 'license', 'attribution', 'publication', 'context')},
            'reference_phases': [ph.id for ph in references.phases],
            'default_settings': g.default_settings(found, profile).model_dump(mode='json'), 'scope': list(g.SCOPE)}, None


def _profile(store, agent, m, args: ProfileRead, run, call):
    found, profile, _ = review.measurement(store, m)
    x, y = np.asarray(profile.x), np.asarray(profile.intensity)
    q = g.q_axis(profile, found.wavelength_angstrom)
    rows = np.flatnonzero((x >= (args.x_min if args.x_min is not None else -np.inf)) & (x <= (args.x_max if args.x_max is not None else np.inf)))
    page = rows[args.start:args.start + args.limit]
    end = args.start + len(page)
    out = {'axis': found.axis, 'columns': ['row', 'x', 'q_inv_angstrom', 'intensity'], 'selected_rows': int(len(rows)),
           'start': args.start, 'returned_rows': int(len(page)), 'rows': [[int(i), float(x[i]), float(q[i]), float(y[i])] for i in page],
           'next_start': end if end < len(rows) else None}
    if not len(page):
        out['message'] = (f'No rows returned. start {args.start} is at or past the {len(rows)} selected rows. start counts within '
                          f'the selection, from 0 to {len(rows) - 1}. It is not the row column.' if len(rows) else
                          f'No row lies between x_min and x_max. The file axis spans {float(x.min())!r} to {float(x.max())!r}.')
    return out, None


def _references(store, agent, m, args, run, call):
    found, _, references = review.measurement(store, m, verify=False)
    s = found.spectrum
    scale = s.kalpha2_angstrom / s.kalpha1_angstrom if s else None
    return {'phases': [{'id': p.id, 'name': p.name, 'role': p.role, 'source': p.source, 'reflections': [
        {'hkl': r.hkl, 'd_angstrom': r.d_angstrom, 'q': _r(2 * np.pi / r.d_angstrom),
         'q_kalpha2': _r(2 * np.pi / r.d_angstrom * scale) if scale else None,
         'two_theta_deg': _r(g.two_theta(2 * np.pi / r.d_angstrom, found.wavelength_angstrom))}
        | ({} if r.relative_intensity is None else {'relative_intensity': _r(r.relative_intensity)}) for r in p.reflections]}
        for p in references.phases],
        'note': 'Reference positions are a supplied selection, not every possible reflection.'}, None


def _structures(store, agent, m, args: StructureSearch, run, call):
    return structures.search(args.elements), None


UNMATCHED_SHOWN = 20  # per reference; a low-symmetry structure has hundreds of weak lines


def _unmatched(c: g.PhaseComparison) -> dict:
    """The reference positions without a peak that the model is shown: every one for a reference without
    intensities, the strongest UNMATCHED_SHOWN for one with them, and the total either way."""
    rows = [r for r in c.reflections if r.in_region and r.peak is None]
    scored = any(r.relative_intensity is not None for r in rows)
    shown = sorted(rows, key=lambda r: -(r.relative_intensity or 0))[:UNMATCHED_SHOWN] if scored else rows
    return {'positions_without_peak_total': len(rows),
            'positions_without_peak': [{'hkl': r.hkl, 'd_angstrom': r.d_angstrom, 'q': _r(r.q)}
                                       | ({} if r.relative_intensity is None else {'relative_intensity': _r(r.relative_intensity)})
                                       | ({} if r.strong is None else {'strong': r.strong, 'excess_sigma': _r(r.excess_sigma)})
                                       for r in sorted(shown, key=lambda r: r.q)]}


def _attempt_view(key: str, a: review.Attempt, result: g.Result) -> dict:
    """What the model is shown of one attempt. Values are rounded to 6 significant digits; the stored result keeps full precision."""
    return {'attempt': key, 'parent': a.parent, 'settings': a.settings.model_dump(mode='json'), 'references_sha256': a.references_sha256,
            'result_sha256': a.result_sha256, 'resolved': result.resolved,
            'peaks': [{'index': p.index, 'q': _r(p.q), 'd_angstrom': _r(p.d_angstrom), 'two_theta_deg': _r(p.two_theta_deg),
                       'net_height': _r(p.net_height), 'prominence': _r(p.prominence), 'fwhm_q': _r(p.fwhm_q), 'status': p.status,
                       'explained_by': [{'phase': e.phase, 'hkl': e.hkl, 'delta_q': _r(e.delta_q), 'line': e.line} for e in p.explained_by]}
                      for p in result.peaks],
            'coverage': _r(result.coverage),
            'references': [{'id': c.id, 'role': c.role, 'in_region': c.in_region, 'matched': c.matched, 'outside_region': c.outside_region,
                            'coverage': _r(c.coverage), 'strong_lines': None if c.strong is None else c.strong.model_dump()}
                           | _unmatched(c) for c in result.phases],
            'unexplained_peaks': list(result.unexplained_peaks)}


def _analyze(store, agent, m, args: AgentAnalysis, run, call):
    request = review.AnalysisRequest(request_id=f'{run["run_id"]}-t{call["turn"]}-c{call["index"]}', parent=args.parent,
                                     settings=args.settings, references=args.references, library=args.library, rationale=args.rationale)
    key = review.analyze(store, agent, m, request)['digest']
    found, result = review.attempt(store, agent, m, key)
    run['attempts'].append(key)
    return _attempt_view(key, found, result), key


def _compare(store, agent, m, args: Comparison, run, call):
    first, first_result = review.attempt(store, agent, m, args.a)
    second, second_result = review.attempt(store, agent, m, args.b)
    return {'a': args.a, 'b': args.b} | g.compare(first.settings, first_result, second.settings, second_result), None


def _profile_pages(run, before_turn: int):
    """(call, row numbers) of the profile pages the model received before the response of before_turn:
    read_profile calls of earlier responses that succeeded and whose observation was not clipped. Each
    such observation is in every later request (messages()). A call of the same response ran, but the
    model had not seen its result when it wrote that response. Empty, refused and failed reads add none."""
    for c in calls(run):
        if c['function_name'] == 'read_profile' and c['outcome'] == 'success' and c['turn'] < before_turn:
            try:
                yield c, {row[0] for row in json.loads(c['observation'])['rows']}
            except ValueError:  # clipped: the model did not receive the whole page
                pass


def _rows_read(run, before_turn: int) -> set[int]:
    return set().union(*(rows for _, rows in _profile_pages(run, before_turn)))


def rows_received(run, before_turn: int) -> dict[str, set[int]]:
    """The same pages by call "<turn>.<index>", for the recorded-step checks (gixrd_steps.py)."""
    return {f'{c["turn"]}.{c["index"]}': rows for c, rows in _profile_pages(run, before_turn)}


def analyzed_region(found, profile, settings) -> np.ndarray:
    """The profile rows the analyzer selects for these settings: submit's gate region."""
    q = g.q_axis(profile, found.wavelength_angstrom)
    return np.flatnonzero((q >= settings.q_min) & (q <= settings.q_max))


def _submit(store, agent, m, args: Submission, run, call):
    target, result = review.attempt(store, agent, m, args.attempt)
    found, profile, _ = review.measurement(store, m)
    region = analyzed_region(found, profile, target.settings)  # the analyzer's own selection
    read = len(_rows_read(run, call['turn']).intersection(region.tolist()))
    if not read:
        raise ValueError(f'submit requires native profile rows from the analyzed region of this attempt. read_profile has returned none of '
                         f'its {len(region)} rows (x {float(profile.x[region[0]])!r} to {float(profile.x[region[-1]])!r} in the file axis). '
                         'Pages requested in this same response, and empty, refused and clipped pages, do not count. '
                         'Read rows in that range, then submit again in a later response.')
    review.check_claims(args.claims, g.References.model_validate_json(store.read_blob(target.references_sha256)), result)
    review.check_consistency(args.claims, result)
    run['submission'] = args.model_dump(mode='json') | {
        'kind': 'agent_conclusions', 'result_sha256': target.result_sha256, 'tool_call_id': call['tool_call_id'],
        'submitted_at_utc': _now(), 'review': 'Not reviewed. Agent conclusions are not an expert judgment.'}
    return {'submitted': True, 'attempt': args.attempt, 'claims': len(args.claims), 'region_rows': len(region), 'region_rows_read': read,
            'note': 'The run has ended. An expert reviews these conclusions.'}, args.attempt


HANDLERS = {'get_measurement': _context, 'read_profile': _profile, 'get_references': _references, 'search_structures': _structures,
            'analyze': _analyze, 'compare': _compare, 'submit': _submit}


@dataclass(frozen=True)
class Mode:
    """What distinguishes one kind of run: where its records live, which tools the model has and
    what it is told at the end. The execution loop, budgets, stop and run record are shared. The
    tool that ends a run is named submit in every mode, and its handler sets run['submission']."""
    kind: str
    directory: str  # below gixrd/ in the store
    harness: str
    version: str
    source: Path
    tools: dict
    handlers: dict
    reads: tuple[str, ...]
    never_reads: tuple[str, ...]
    final: str  # the last sentence of the final-response notice
    submitted: str  # the run's detail after a submission
    terminal: Callable | None = None  # optional receipt writer for modes that freeze grading identity


ANALYSIS = Mode('analysis', 'agent-runs', HARNESS, HARNESS_VERSION, _SOURCE, TOOLS, HANDLERS, MODEL_READS, MODEL_NEVER_READS,
                'Submit supported conclusions and unresolved limits for an existing attempt.',
                'The model submitted conclusions. They are not reviewed.')
MODES = {ANALYSIS.kind: ANALYSIS}  # a run record without 'kind' is an analysis run


def mode_of(run: dict) -> Mode:
    return MODES[run.get('kind', ANALYSIS.kind)]


def _errors(exc: ValidationError) -> str:
    return '; '.join(f'{".".join(map(str, e["loc"])) or "arguments"}: {e["msg"]}' for e in exc.errors(include_url=False)[:6])


def _tool(store, agent, m, run, call, final: bool, left) -> tuple[str, str, str | None]:
    """(observation shown to the model, outcome, attempt digest). A refused call is a known outcome
    the model can correct. Failed custody of stored evidence ends the run."""
    name, mode = call['function_name'], mode_of(run)
    allowed = [t['function']['name'] for t in run['config']['tools']]
    if name not in mode.tools or name not in allowed:
        return f'error: unknown tool {name!r}. The tools are {", ".join(allowed)}.', 'rejected', None
    if final and name != 'submit':
        return 'error: this is the final response or the tool-call budget is used. Only submit is executed now.', 'rejected', None
    if not isinstance(call['arguments'], dict):
        return 'error: the arguments are not a JSON object', 'rejected', None
    model = mode.tools[name][0]
    try:
        args = model.model_validate(call['arguments'])
        result, attempt = mode.handlers[name](store, agent, m, args, run, call)
    except ValidationError as exc:
        return 'error: ' + _errors(exc), 'rejected', None
    except CustodyError:
        raise
    except (LookupError, FileExistsError, ValueError) as exc:
        return f'error: {exc}', 'rejected', None
    text = json.dumps({'tool_call_id': call['tool_call_id']} | result | {'budget': left()}, ensure_ascii=False, allow_nan=False)
    if len(text) > MAX_OBSERVATION_CHARS:
        text = text[:MAX_OBSERVATION_CHARS] + f'\n[clipped at {MAX_OBSERVATION_CHARS} characters; request a narrower selection]'
    return text, 'success', attempt


# ---------------------------------------------------------------------------
# Run records
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(UTC).isoformat()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _dir(store, m: str, mode: Mode = ANALYSIS) -> Path:
    return review._dir(store, mode.directory, m)


def _save(store, run: dict) -> None:
    run['updated_at_utc'] = _now()
    _atomic_write_bytes(_dir(store, run['measurement'], mode_of(run)) / f'{run["run_id"]}.json',
                        json.dumps(run, ensure_ascii=False, allow_nan=False).encode())
    mode = mode_of(run)
    if run['status'] not in ACTIVE and mode.terminal is not None:
        try:
            mode.terminal(store, run)
        except FileExistsError:
            raise
        except OSError:
            pass  # The terminal run is durable. Reads report the unavailable receipt.


def _load(store, m: str, run_id: str, mode: Mode = ANALYSIS) -> dict:
    path = _dir(store, m, mode) / f'{run_id}.json'
    if not RUN_ID.fullmatch(run_id) or not os.path.lexists(path):
        raise LookupError('No agent run with this id on this measurement')
    run = json.loads(_read_bytes(path))
    if run.get('run_id') != run_id or run.get('measurement') != m or mode_of(run) is not mode:
        raise CustodyError('An agent run record disagrees with its path')
    return run


def _end(run: dict, status: str, ending: str, detail: str) -> None:
    run.update(status=status, ending=ending, detail=detail, ended_at_utc=_now())


def _step(run: dict, source: str, message: str, **extra) -> dict:
    step = {'step_id': len(run['steps']) + 1, 'source': source, 'timestamp': _now(), 'message': message} | extra
    run['steps'].append(step)
    return step


def messages(run: dict) -> list[dict]:
    """The chat messages a model request sends, rebuilt from the recorded steps only."""
    out = []
    for step in run['steps']:
        if step['source'] in ('system', 'user'):
            out.append({'role': step['source'], 'content': step['message']})
        elif step['source'] == 'harness':
            out.append({'role': 'user', 'content': 'Harness notice: ' + step['message']})
        elif step['source'] == 'agent':
            message = step.get('native_assistant_message', {'role': 'assistant', 'content': step['message']}).copy()
            if step['tool_calls'] and 'native_assistant_message' not in step:
                message['tool_calls'] = [{'id': c['tool_call_id'], 'type': 'function',
                                          'function': {'name': c['function_name'], 'arguments': c['arguments_raw']}} for c in step['tool_calls']]
            out.append(message)
            out += [{'role': 'tool', 'tool_call_id': c['tool_call_id'], 'content': c['observation'] or 'error: not executed'}
                    for c in step['tool_calls']]
    return out


class _Live:
    """A run this process is executing. Its lock serializes the runner's writes with a stop."""

    def __init__(self, run: dict) -> None:
        self.run, self.lock, self.stopped, self.thread, self.process = run, threading.Lock(), False, None, None

    def register(self, process) -> bool:
        """The transport's request worker, so a stop can kill it. False once the run is stopped."""
        with self.lock:
            if process is not None and self.stopped:
                return False
            self.process = process
            return True


_LIVE: dict[str, _Live] = {}


def _current(store, m: str, run_id: str, mode: Mode = ANALYSIS) -> dict:
    """Read a run. Mark abandoned internal model runs interrupted. External episodes retain their own lifecycle."""
    run = _load(store, m, run_id, mode)
    if run['status'] in ACTIVE and run_id not in _LIVE and not run.get('external_episode'):
        with _RUNS:
            run = _load(store, m, run_id, mode)
            if run['status'] in ACTIVE and run_id not in _LIVE:
                _end(run, 'interrupted', 'interrupted',
                     'The server process running this agent stopped before the run ended. Recorded steps are kept. Start a new run to continue.')
                _save(store, run)
    if run.get('external_episode') and run['status'] in ACTIVE:
        from . import gixrd_training
        path = gixrd_training._stop_path(store, run['external_episode'])
        if path.exists():
            run['stop_requested_at_utc'] = json.loads(_read_bytes(path))['requested_at_utc']
    return run


def agent_principal(run_id: str) -> Principal:
    return Principal(f'gixrd-agent-{run_id}', PrincipalType.AGENT, frozenset({review.AGENT_ROLE}))


def _owner_action(action: str, principal, m: str, timing) -> dict:
    """The owner's start or stop, with the review timing it carried. Owner review time only: it is
    not the run's elapsed time and never reaches the model."""
    return {'action': action, 'at_utc': _now(), 'principal_id': principal.principal_id, 'measurement': m,
            'review_id': timing.review_id if timing else None, 'timing': timing.model_dump(mode='json') if timing else None}


def new_run(found, principal, m: str, request: StartRequest, mode: Mode, brief: dict | None,
            model: str, request_sha: str, run_id: str) -> dict:
    budget = request.budget
    tools = brief.get('tools', tool_schemas(mode.tools)) if brief else tool_schemas(mode.tools)
    system = brief['system'] if brief else system_prompt(budget)
    task = brief['task'] if brief else request.task or found.question
    source = brief['task_source'] if brief else 'measurement question' if task == found.question else 'owner edit'
    identity = g.tool_identity()
    now = _now()
    run = {'schema_version': 'gixrd-agent-run.v1', 'run_id': run_id, 'measurement': m, 'request_id': request.request_id,
           'request_sha256': request_sha, 'purpose': 'development', 'purpose_note': PURPOSE,
           'status': 'queued', 'ending': None, 'detail': None, 'created_at_utc': now, 'started_at_utc': None,
           'ended_at_utc': None, 'updated_at_utc': now, 'stop_requested_at_utc': None,
           'started_by': principal.principal_id, 'agent_principal_id': agent_principal(run_id).principal_id,
           'config': {'harness': mode.harness, 'harness_version': mode.version, 'harness_source_sha256': _sha(mode.source.read_bytes()),
                      'source_commit': identity['source_commit'], 'analyzer': identity, 'model': model,
                      'endpoint': ENDPOINT_LABEL, 'served_model': None,
                      'decoding': DECODING | {'max_tokens': budget.max_output_tokens} | (brief.get('decoding', {}) if brief else {}), 'budget': budget.model_dump(),
                      'task': task, 'task_source': source,
                      'system_prompt': system, 'system_prompt_sha256': _sha(system.encode()), 'tools': tools,
                      'tools_sha256': _sha(json.dumps(tools, sort_keys=True, ensure_ascii=False).encode()),
                      'reasoning': 'Private reasoning the server returns is not stored and not sent back to the model. Its length is recorded.',
                      'native_tracking': 'Not sent to Langfuse or MLflow. This record in the PhaseEval store is the trace.'},
           'inputs': {'measurement_sha256': m, 'original_sha256': found.original.sha256, 'profile_sha256': found.profile_sha256,
                      'references_sha256': found.references_sha256},
           'model_reads': list(mode.reads), 'model_never_reads': list(mode.never_reads),
           'owner_actions': [_owner_action('start', principal, m, request.timing)],
           'steps': [], 'provider_calls': [], 'attempts': [], 'submission': None,
           'counts': {'turns': 0, 'tool_calls': 0},
           'usage': {'prompt_tokens': 0, 'completion_tokens': 0, 'complete': True}} | (brief['fields'] if brief else {})
    return run


def start(store, principal, m: str, request: StartRequest, mode: Mode = ANALYSIS, brief: dict | None = None) -> dict:
    """brief, for a mode that writes its own instructions: system (prompt), task (first user
    message), task_source, identity (joins the request identity) and fields (join the run record)."""
    review._owner(principal)
    endpoint = configured()
    if endpoint is None:
        raise LookupError(f'No local model is configured on this server. Set {BASE_URL_ENV} and {MODEL_ENV}.')
    found, profile, references = review.measurement(store, m)
    # Timing for another measurement or an invalid checkpoint is refused before any run exists.
    # A retry checkpoints its newer cumulative timing and returns the same run.
    review._timed(store, principal, m, request.timing)
    request_sha = _sha(json.dumps(request.model_dump(mode='json', exclude={'timing'}) | (brief['identity'] if brief else {}),
                                  sort_keys=True, separators=(',', ':')).encode())
    claim = _dir(store, m, mode) / 'requests' / f'{request.request_id}.json'
    with _RUNS:
        if os.path.lexists(claim):
            saved = json.loads(_read_bytes(claim))
            if saved['request_sha256'] != request_sha:
                raise FileExistsError('This start request id already names a different run')
            return {'run_id': saved['run_id'], 'replayed': True}
        # A run counts until its thread ends, which a stop makes prompt by killing the request worker.
        # A page reloaded before a start was answered sends a new id; this refusal keeps it from a second run.
        busy = [live.run for live in _LIVE.values()]
        if len(busy) >= MAX_ACTIVE:
            raise FileExistsError(f'Agent run {busy[0]["run_id"]} is active. Stop it or wait until it ends.')
        run_id = 'run-' + secrets.token_hex(6)
        run = new_run(found, principal, m, request, mode, brief, endpoint[1], request_sha, run_id)
        if brief and brief.get('bind_start'):
            brief['bind_start'](run)
        _step(run, 'system', run['config']['system_prompt'])
        _step(run, 'user', run['config']['task'])
        _save(store, run)
        _publish_once(claim, json.dumps({'request_sha256': request_sha, 'run_id': run_id}).encode())
        live = _LIVE[run_id] = _Live(run)
        live.thread = threading.Thread(target=_execute, args=(store, m, live, endpoint), name=f'gixrd-agent-{run_id}', daemon=True)
        live.thread.start()
    return {'run_id': run_id, 'replayed': False}


def stop(store, principal, m: str, run_id: str, timing=None, mode: Mode = ANALYSIS) -> dict:
    review._owner(principal)
    run = _current(store, m, run_id, mode)
    review._timed(store, principal, m, timing)  # refused timing leaves the run running
    if run.get('external_episode'):
        from . import gixrd_training
        return gixrd_training.stop(store, principal, run, timing)
    live = _LIVE.get(run_id)
    if live is None or run['status'] not in ACTIVE:
        return {'acknowledged': False, 'message': 'The run had already ended.', 'run': summary(run)}
    with live.lock:
        if live.run['status'] not in ACTIVE:
            return {'acknowledged': False, 'message': 'The run had already ended.', 'run': summary(live.run)}
        live.stopped = True
        if live.process is not None:
            live.process.kill()
        run = live.run
        run['stop_requested_at_utc'] = _now()
        run.setdefault('owner_actions', []).append(_owner_action('stop', principal, m, timing))
        pending = run['provider_calls'][-1] if run['provider_calls'] and run['provider_calls'][-1]['ended_at_utc'] is None else None
        if pending:
            pending['error'] = 'Abandoned at the stop. The local request worker was terminated, and no answer is recorded.'
        _end(run, 'cancelled', 'stopped_by_owner', 'Stopped by the owner. No tool runs after the stop.'
             + (' The local request worker for the model request in flight was terminated. The model server may finish that'
                ' generation on its own. No answer is recorded.' if pending else ''))
        _save(store, run)
    if live.thread is not None:
        live.thread.join(5)  # the killed worker lets the thread end; it writes nothing after the stop
    return {'acknowledged': True, 'message': 'Stop acknowledged. No tool runs after the stop.', 'run': summary(run)}


def _execute(store, m: str, live: _Live, endpoint: tuple[str, str]) -> None:
    url, model = endpoint
    run = live.run
    agent = agent_principal(run['run_id'])
    budget = Budget.model_validate(run['config']['budget'])
    deadline = _clock() + budget.max_seconds
    turn = 0

    def left():
        return {'responses_left': budget.max_turns - turn, 'tool_calls_left': max(0, budget.max_tool_calls - run['counts']['tool_calls']),
                'seconds_left': max(0, round(deadline - _clock()))}
    try:
        with live.lock:
            if live.stopped:
                return
            run.update(status='running', started_at_utc=_now())
            _save(store, run)
        served = _probe(url, model, min(30, budget.request_timeout_seconds, deadline - _clock()), live.register)
        with live.lock:
            if live.stopped:
                return
            run['config']['served_model'] = served
            _save(store, run)
        ending = None
        while ending is None:
            remaining = deadline - _clock()
            if remaining < 1:
                ending = ('completed', 'budget_exhausted', 'The run reached its time budget before a submission.')
                break
            if turn >= budget.max_turns:
                ending = ('completed', 'budget_exhausted', 'The run used every model response without a submission.')
                break
            turn += 1
            final = turn == budget.max_turns or run['counts']['tool_calls'] >= budget.max_tool_calls
            with live.lock:
                if live.stopped:
                    return
                if final:
                    _step(run, 'harness', 'This is your final response. Only submit is executed now. ' + mode_of(run).final)
                sent = messages(run)
                if len(json.dumps(sent, ensure_ascii=False)) > budget.max_context_chars:
                    ending = ('completed', 'budget_exhausted', f'The messages exceed the context budget of {budget.max_context_chars} characters.')
                    _save(store, run)
                    break
                body = json.dumps({'model': model, 'messages': sent, 'tools': run['config']['tools'], 'tool_choice': 'auto',
                                   **run['config']['decoding']}, ensure_ascii=False, allow_nan=False).encode()
                call = {'turn': turn, 'request_sha256': _sha(body), 'messages': len(sent), 'started_at_utc': _now(),
                        'ended_at_utc': None, 'seconds': None, 'finish_reason': None, 'response_id': None, 'served_model': None,
                        'usage': None, 'reasoning_chars_not_stored': None, 'error': None}
                run['provider_calls'].append(call)
                run['counts']['turns'] = turn
                _save(store, run)
            began = _clock()
            try:
                response = TRANSPORT('POST', url + '/chat/completions', body,
                                     min(budget.request_timeout_seconds, deadline - _clock()), live.register)
                choices = response.get('choices')
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) or not isinstance(choices[0].get('message'), dict):
                    raise ProviderError('The response has no message')
            except ProviderError as exc:
                with live.lock:
                    if live.stopped:
                        return
                    call.update(ended_at_utc=_now(), seconds=round(_clock() - began, 3), error=str(exc).replace(url, '<endpoint>'))
                    if _clock() >= deadline:
                        _end(run, 'completed', 'budget_exhausted', f'The run reached its time budget during model request {turn}. '
                                                                   'The local request worker was terminated.')
                    else:
                        _end(run, 'failed', 'provider_error', f'Model request {turn} failed: {call["error"]}')
                    _save(store, run)
                return
            with live.lock:
                if live.stopped:
                    return
                late = _clock() >= deadline  # an answer that arrived after the deadline is kept, not executed
                choice, message = choices[0], choices[0]['message']
                reasoning = message.get('reasoning_content') or message.get('reasoning') or ''
                usage = response.get('usage') if isinstance(response.get('usage'), dict) else {}
                call.update(ended_at_utc=_now(), seconds=round(_clock() - began, 3), finish_reason=choice.get('finish_reason'),
                            response_id=response.get('id'), served_model=response.get('model'),
                            usage={k: usage.get(k) for k in ('prompt_tokens', 'completion_tokens')},
                            reasoning_chars_not_stored=len(reasoning) if isinstance(reasoning, str) else None)
                for key in ('prompt_tokens', 'completion_tokens'):
                    if type(usage.get(key)) is int:
                        run['usage'][key] += usage[key]
                    else:
                        run['usage']['complete'] = False
                calls = []
                for n, raw in enumerate(message.get('tool_calls') or [], 1):
                    function = raw.get('function') if isinstance(raw, dict) and isinstance(raw.get('function'), dict) else {}
                    text = function.get('arguments')
                    text = text if isinstance(text, str) else json.dumps(text if text is not None else {}, ensure_ascii=False)
                    try:
                        parsed = json.loads(text)
                    except ValueError:
                        parsed = None
                    calls.append({'index': n, 'turn': turn, 'tool_call_id': (raw.get('id') if isinstance(raw, dict) and isinstance(raw.get('id'), str) and raw['id'] else f'call-{turn}-{n}'),
                                  'function_name': str(function.get('name') or ''), 'arguments_raw': text,
                                  'arguments': parsed if isinstance(parsed, dict) else None,
                                  'started_at_utc': None, 'ended_at_utc': None, 'outcome': None, 'observation': None, 'attempt': None})
                content = message.get('content')
                step = _step(run, 'agent', content if isinstance(content, str) else '', turn=turn, tool_calls=calls)
                if late:
                    for c in calls:
                        c.update(outcome='not_executed', observation='error: the run reached its time budget. This call was not executed.')
                    ending = ('completed', 'budget_exhausted', 'The run reached its time budget. The last model answer is recorded and its tool calls were not executed.')
                elif choice.get('finish_reason') == 'length':
                    for c in calls:
                        c.update(outcome='not_executed', observation='error: this response reached the output token limit. Its tool calls were not executed.')
                    _step(run, 'harness', 'Your previous response reached the output token limit and was not executed. Respond more briefly.')
                elif not calls:
                    ending = ('completed', 'no_submission', 'The model answered without a tool call and without a submission.')
                _save(store, run)
            if choice.get('finish_reason') == 'length' or ending:
                continue
            for c in step['tool_calls']:
                with live.lock:
                    if live.stopped:
                        return
                    if run['submission'] is not None or ending:
                        c.update(outcome='not_executed', observation='error: the run already ended with submit.' if not ending
                                 else 'error: the run reached its time budget. This call was not executed.')
                        _save(store, run)
                        continue
                    if _clock() >= deadline:  # checked after the lock is held, so a wait for it counts
                        ending = ('completed', 'budget_exhausted', 'The run reached its time budget between tool calls.')
                        c.update(outcome='not_executed', observation='error: the run reached its time budget. This call was not executed.')
                        _save(store, run)
                        continue
                    c['started_at_utc'] = _now()
                    _save(store, run)  # the page shows the call as running
                    exhausted = run['counts']['tool_calls'] >= budget.max_tool_calls
                    observation, outcome, attempt = _tool(store, agent, m, run, c, final or exhausted, left)
                    run['counts']['tool_calls'] += 1
                    c.update(ended_at_utc=_now(), outcome=outcome, observation=observation, attempt=attempt)
                    _save(store, run)
            if run['submission'] is not None:
                ending = ('completed', 'submitted', mode_of(run).submitted)
        with live.lock:
            if not live.stopped:
                _end(run, *ending)
                _save(store, run)
    except Exception as exc:  # the record says what failed; nothing is retried silently
        with live.lock:
            if not live.stopped and not (mode_of(run).terminal is not None and run['status'] not in ACTIVE):
                for c in (run['steps'][-1].get('tool_calls') or []) if run['steps'] else []:
                    if c['started_at_utc'] and c['outcome'] is None:
                        c.update(ended_at_utc=_now(), outcome='failure', observation=f'error: {type(exc).__name__}')
                kind = 'provider_error' if isinstance(exc, ProviderError) else 'tool_error' if isinstance(exc, CustodyError) else 'harness_error'
                _end(run, 'failed', kind, f'{type(exc).__name__}: {str(exc).replace(url, "<endpoint>")}')
                try:
                    _save(store, run)
                except OSError:
                    pass
    finally:
        with _RUNS:
            _LIVE.pop(run['run_id'], None)


def summary(run: dict) -> dict:
    return {k: run[k] for k in ('run_id', 'status', 'ending', 'detail', 'created_at_utc', 'started_at_utc', 'ended_at_utc',
                                'updated_at_utc', 'stop_requested_at_utc', 'attempts')} | {
        'model': run['config']['model'], 'turns': run['counts']['turns'], 'tool_calls': run['counts']['tool_calls'],
        'max_turns': run['config']['budget']['max_turns'], 'submitted': run['submission'] is not None}


def runs(store, principal, m: str, mode: Mode = ANALYSIS) -> list[dict]:
    review._owner(principal)
    review.measurement(store, m, verify=False)
    directory = _dir(store, m, mode)
    names = sorted(n[:-5] for n in os.listdir(directory) if RUN_ID.fullmatch(n[:-5]) and n.endswith('.json')) if directory.is_dir() else []
    return sorted((summary(_current(store, m, name, mode)) for name in names), key=lambda r: r['created_at_utc'])


def read(store, principal, m: str, run_id: str, mode: Mode = ANALYSIS) -> dict:
    review._owner(principal)
    return _current(store, m, run_id, mode)


def config_view() -> dict:
    try:
        endpoint, problem = configured(), None
    except ValueError as exc:
        endpoint, problem = None, str(exc)
    schema = Budget.model_json_schema()['properties']
    return {'configured': endpoint is not None, 'problem': problem, 'model': endpoint[1] if endpoint else None,
            'endpoint': ENDPOINT_LABEL if endpoint else None, 'purpose': PURPOSE,
            'budget': {k: {'default': v['default'], 'minimum': v['minimum'], 'maximum': v['maximum']} for k, v in schema.items()},
            'tools': [{'name': name, 'description': text} for name, (_, text) in TOOLS.items()],
            'model_reads': list(MODEL_READS), 'model_never_reads': list(MODEL_NEVER_READS)}


# ---------------------------------------------------------------------------
# The downloaded run (schemas/gixrd-agent-run.v1.json). The run record is a plain dict while the
# run is live; the download validates it against these types and must dump back to the same JSON,
# so a field the types do not hold refuses the download rather than being dropped. Tool arguments,
# tool schemas and values copied from provider responses keep their variable JSON shapes.
# ---------------------------------------------------------------------------

UtcText = Annotated[str, Field(pattern=r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00$')]  # _now(), kept byte for byte


class ServedModel(Record):
    id: str
    root_name: str | None
    max_model_len: int | None
    owned_by: str | None


class Decoding(Record):
    temperature: float
    top_p: float
    max_tokens: int


class RunConfig(Record):
    harness: Literal['phaseeval.gixrd_agent']
    harness_version: str
    harness_source_sha256: Digest
    source_commit: str
    analyzer: dict[str, str]  # gixrd.tool_identity()
    model: str
    endpoint: str  # a label; the URL is never recorded
    served_model: ServedModel | None  # None until the endpoint's model list was read
    decoding: Decoding
    budget: Budget
    task: str
    task_source: Literal['measurement question', 'owner edit']
    system_prompt: str
    system_prompt_sha256: Digest
    tools: tuple[dict[str, JsonValue], ...]  # the OpenAI tool definitions sent, exactly
    tools_sha256: Digest
    reasoning: str
    native_tracking: str


class RunInputs(Record):
    measurement_sha256: Digest
    original_sha256: Digest
    profile_sha256: Digest
    references_sha256: Digest


class OwnerAction(Record):
    """The owner's start or stop with the review timing it carried (absent on runs recorded before timing)."""
    action: Literal['start', 'stop']
    at_utc: UtcText
    principal_id: SafeID
    measurement: Digest
    review_id: SafeID | None
    timing: ReviewTiming | None


class MessageStep(Record):
    step_id: int = Field(ge=1)
    source: Literal['system', 'user', 'harness']
    timestamp: UtcText
    message: str


class ToolCall(Record):
    index: int = Field(ge=1)
    turn: int = Field(ge=1)
    tool_call_id: str
    function_name: str  # as the model named it, including unknown names
    arguments_raw: str  # exactly as the model sent it
    arguments: dict[str, JsonValue] | None  # None when arguments_raw is not a JSON object
    started_at_utc: UtcText | None
    ended_at_utc: UtcText | None
    outcome: Literal['success', 'rejected', 'failure', 'not_executed'] | None  # None: not finished
    observation: str | None  # exactly what the model was shown
    attempt: Digest | None


class AgentStep(Record):
    step_id: int = Field(ge=1)
    source: Literal['agent']
    timestamp: UtcText
    message: str  # visible text only; private reasoning is not stored
    turn: int = Field(ge=1)
    tool_calls: tuple[ToolCall, ...]


class ProviderCall(Record):
    turn: int = Field(ge=1)
    request_sha256: Digest
    messages: int = Field(ge=0)
    started_at_utc: UtcText
    ended_at_utc: UtcText | None  # None: abandoned or in flight
    seconds: float | None
    finish_reason: JsonValue  # copied from the provider response
    response_id: JsonValue
    served_model: JsonValue
    usage: dict[str, JsonValue] | None
    reasoning_chars_not_stored: int | None
    error: str | None


class AgentConclusions(Submission):
    kind: Literal['agent_conclusions']
    result_sha256: Digest
    tool_call_id: str
    submitted_at_utc: UtcText
    review: str


class RunCounts(Record):
    turns: int = Field(ge=0)
    tool_calls: int = Field(ge=0)


class RunUsage(Record):
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    complete: bool  # False when a response did not report usage


class AgentRunExport(Record):
    """One local-model agent run as downloaded: development use only, grants no data use."""
    schema_version: Literal['gixrd-agent-run.v1']
    run_id: Annotated[str, Field(pattern=RUN_ID.pattern)]
    measurement: Digest
    request_id: SafeID
    request_sha256: Digest
    purpose: Literal['development']
    purpose_note: str
    status: Literal['queued', 'running', 'completed', 'failed', 'cancelled', 'interrupted']
    ending: Literal['submitted', 'no_submission', 'budget_exhausted', 'provider_error', 'tool_error', 'harness_error',
                    'stopped_by_owner', 'interrupted'] | None
    detail: str | None
    created_at_utc: UtcText
    started_at_utc: UtcText | None
    ended_at_utc: UtcText | None
    updated_at_utc: UtcText
    stop_requested_at_utc: UtcText | None
    started_by: SafeID
    agent_principal_id: SafeID
    config: RunConfig
    inputs: RunInputs
    model_reads: tuple[str, ...]
    model_never_reads: tuple[str, ...]
    owner_actions: tuple[OwnerAction, ...] | None = Field(default=None, exclude_if=lambda v: v is None)
    steps: tuple[Annotated[MessageStep | AgentStep, Field(discriminator='source')], ...]
    provider_calls: tuple[ProviderCall, ...]
    attempts: tuple[Digest, ...]
    submission: AgentConclusions | None
    counts: RunCounts
    usage: RunUsage


def export(run: dict) -> AgentRunExport:
    """The typed download of a run record. Refused, not trimmed, when the record holds anything else."""
    try:
        typed = AgentRunExport.model_validate(run)
    except ValidationError as exc:
        raise CustodyError(f'The agent run record does not match gixrd-agent-run.v1: {_errors(exc)}') from None
    if typed.model_dump(mode='json') != run:
        raise CustodyError('The agent run record does not round-trip through gixrd-agent-run.v1')
    return typed


def version(store, m: str, run_id: str) -> tuple[dict, bytes, str]:
    """(run, its file bytes, their sha256): the exact run version that feedback and data review name."""
    _current(store, m, run_id)  # a record left active by a stopped server is marked interrupted first
    raw = _read_bytes(_dir(store, m) / f'{run_id}.json')
    run = json.loads(raw)
    if run.get('run_id') != run_id or run.get('measurement') != m:
        raise CustodyError('An agent run record disagrees with its path')
    return run, raw, _sha(raw)


# ---------------------------------------------------------------------------
# The owner's feedback on each tool call of an ended run. Method feedback only: it is not a
# scientific judgment and grants no data use. Each save is one record, published once:
#
#     gixrd/agent-runs/<m>/feedback/<run_id>/<principal>/<submission_id>.json   CallFeedback
#
# The latest record on a call governs. It names the record it replaces, so the earlier ones stay
# as its history and a save from a page that missed a newer one is refused. The page names only
# the run version, the turn and the call; the server copies the call's identity, the hashes of its
# arguments and result and the model request that produced it from the run file. No model tool
# reads these records.
# ---------------------------------------------------------------------------

FEEDBACK_SCOPE = 'Method feedback on tool calls. Not a scientific judgment. Grants no evaluation, training or other data use.'


class CallFeedbackRequest(Record):
    submission_id: SafeID  # the page's retry key: the same id and body return the saved record
    run_sha256: Digest  # the run version on screen; another stored version is a stale page
    turn: int = Field(ge=1)
    call_index: int = Field(ge=1)
    supersedes: Digest | None = None  # the latest feedback on this call the page showed
    judgment: Literal['acceptable', 'needs_correction', 'cannot_assess']
    reason: Annotated[str, Field(min_length=1, max_length=4000)]
    correction: Annotated[str, Field(min_length=1, max_length=4000)] | None = None  # the call that should have been made
    timing: OptionalTiming

    @model_validator(mode='after')
    def nonblank(self):
        if not self.reason.strip() or (self.correction is not None and not self.correction.strip()):
            raise ValueError('Give a reason, and leave the correction out rather than blank')
        return self


class CallFeedback(Record):
    schema_version: Literal['gixrd-call-feedback.v1'] = 'gixrd-call-feedback.v1'
    kind: Literal['method_feedback'] = 'method_feedback'
    submission_id: SafeID
    measurement: Digest
    run_id: Annotated[str, Field(pattern=RUN_ID.pattern)]
    run_sha256: Digest
    turn: int = Field(ge=1)
    call_index: int = Field(ge=1)
    tool_call_id: str
    function_name: str
    outcome: Literal['success', 'rejected', 'failure', 'not_executed'] | None
    arguments_sha256: Digest  # of arguments_raw, UTF-8, as the model sent it
    observation_sha256: Digest | None  # of the result text the model received; None when it received none
    attempt: Digest | None
    # The model request whose answer made this call: every message, tool result and setting the
    # model had when it decided. Rebuilt from the run's steps (messages()).
    request_sha256: Digest
    supersedes: Digest | None
    judgment: Literal['acceptable', 'needs_correction', 'cannot_assess']
    reason: str
    correction: str | None
    principal_id: SafeID
    created_at_utc: AwareDatetime
    timing: OptionalTiming
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False


class ExportFeedback(Record):
    digest: Digest
    feedback: CallFeedback


class RunReview(Record):
    """The owner's review records on one run: scientific judgments on its attempts and method
    feedback on its tool calls, every save oldest first. Grants no data use."""
    schema_version: Literal['gixrd-run-review.v1'] = 'gixrd-run-review.v1'
    measurement: Digest
    run_id: Annotated[str, Field(pattern=RUN_ID.pattern)]
    run_sha256: Digest
    attempts: tuple[Digest, ...]
    judgments: tuple[review.ExportJudgment, ...]
    call_feedback: tuple[ExportFeedback, ...]
    data_use: Literal['none granted'] = 'none granted'
    evaluation_approved: Literal[False] = False
    training_approved: Literal[False] = False


def calls(run: dict) -> list[dict]:
    return [c for s in run['steps'] if s['source'] == 'agent' for c in s['tool_calls']]


def _feedback_dir(store, m: str, run_id: str, principal_id: str) -> Path:
    return _dir(store, m) / 'feedback' / run_id / principal_id


def feedback(store, principal, m: str, run_id: str) -> list[tuple[str, CallFeedback]]:
    review._owner(principal)
    directory = _feedback_dir(store, m, run_id, principal.principal_id)
    found = []
    for name in sorted(os.listdir(directory)) if directory.is_dir() else ():
        if name.endswith('.json') and not name.startswith('.'):
            raw = _read_bytes(directory / name)
            record = CallFeedback.model_validate_json(raw)
            if ((record.measurement, record.run_id, record.principal_id, f'{record.submission_id}.json') != (m, run_id, principal.principal_id, name)
                    or canonical_bytes(record) != raw):
                raise CustodyError('A tool-call feedback record disagrees with its path')
            found.append((_sha(raw), record))
    return sorted(found, key=lambda item: item[1].created_at_utc)


def give_feedback(store, principal, m: str, run_id: str, request: CallFeedbackRequest) -> dict:
    review._owner(principal)
    review.measurement(store, m, verify=False)
    run, _, run_sha = version(store, m, run_id)
    if run['status'] in ACTIVE:
        raise FileExistsError('Feedback opens when the run has ended. Stop the run or wait until it ends.')
    if request.run_sha256 != run_sha:
        raise FileExistsError('The run on screen differs from the stored run. Reload it before saving.')
    call = next((c for c in calls(run) if (c['turn'], c['index']) == (request.turn, request.call_index)), None)
    if call is None:
        raise LookupError(f'This run has no tool call {request.call_index} in model response {request.turn}')
    provider = next((p for p in run['provider_calls'] if p['turn'] == request.turn), None)
    if provider is None:
        raise CustodyError('The run records no model request for this tool call')
    review._timed(store, principal, m, request.timing)
    path = _feedback_dir(store, m, run_id, principal.principal_id) / f'{request.submission_id}.json'
    fields = request.model_dump(exclude={'timing'})
    with review._LOCK:
        if os.path.lexists(path):
            raw = _read_bytes(path)
            saved = CallFeedback.model_validate_json(raw)
            if saved.model_dump(include=set(fields)) != fields:
                raise FileExistsError('This submission id already names different feedback')
            return {'digest': _sha(raw), 'feedback': saved.model_dump(mode='json')}
        same = [k for k, f in feedback(store, principal, m, run_id) if (f.turn, f.call_index) == (request.turn, request.call_index)]
        if request.supersedes != (same[-1] if same else None):
            raise FileExistsError('Feedback on this call changed since the page loaded. Reload before saving.')
        record = CallFeedback(**fields, measurement=m, run_id=run_id, tool_call_id=call['tool_call_id'], function_name=call['function_name'],
                              outcome=call['outcome'], arguments_sha256=_sha(call['arguments_raw'].encode()),
                              observation_sha256=None if call['observation'] is None else _sha(call['observation'].encode()),
                              attempt=call['attempt'], request_sha256=provider['request_sha256'], principal_id=principal.principal_id,
                              created_at_utc=datetime.now(UTC), timing=request.timing)
        data = canonical_bytes(record)
        _publish_once(path, data)
    return {'digest': _sha(data), 'feedback': record.model_dump(mode='json')}


def run_review(store, principal, m: str, run_id: str) -> RunReview:
    review._owner(principal)
    run, _, run_sha = version(store, m, run_id)
    attempts = tuple(run['attempts'])
    return RunReview(measurement=m, run_id=run_id, run_sha256=run_sha, attempts=attempts,
                     judgments=tuple(review.ExportJudgment(digest=k, judgment=j) for k, j in review.judgments(store, principal, m)
                                     if j.attempt in attempts),
                     call_feedback=tuple(ExportFeedback(digest=k, feedback=f) for k, f in feedback(store, principal, m, run_id)))


# ---------------------------------------------------------------------------
# Routes. The owner only: the run's own principal has no credential, and no rater, judge or
# other agent reads or starts a run.
# ---------------------------------------------------------------------------

def _run_id(run_id: str) -> str:
    if not RUN_ID.fullmatch(run_id):
        raise HTTPException(404, 'No agent run with this id on this measurement')
    return run_id


@router.get(API + '/agent-config')
def agent_config(principal: Authenticated):
    review._call(review._owner, principal)
    return config_view()


@router.post(API + '/{digest:hex64}/agent-runs', status_code=201)
def start_run(digest: str, request: StartRequest, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    try:
        endpoint = configured()
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    if endpoint is None:
        raise HTTPException(503, f'No local model is configured on this server. Set {BASE_URL_ENV} and {MODEL_ENV} before starting PhaseEval.')
    return review._call(start, store, principal, digest, request)


@router.get(API + '/{digest:hex64}/agent-runs')
def list_runs(digest: str, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return {'items': review._call(runs, store, principal, digest)}


@router.get(API + '/{digest:hex64}/agent-runs/{run_id}')
def get_run(digest: str, run_id: str, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return review._call(read, store, principal, digest, _run_id(run_id))


@router.post(API + '/{digest:hex64}/agent-runs/{run_id}/stop')
def stop_run(digest: str, run_id: str, store: Store, principal: Authenticated, request: StopRequest | None = None):
    review._call(review._owner, principal)
    return review._call(stop, store, principal, digest, _run_id(run_id), request.timing if request else None)


@router.get(API + '/{digest:hex64}/agent-runs/{run_id}/trace.json')
def download_trace(digest: str, run_id: str, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    run = review._call(export, review._call(read, store, principal, digest, _run_id(run_id)))
    return Response(json.dumps(run.model_dump(mode='json'), ensure_ascii=False, indent=1, allow_nan=False), media_type='application/json',
                    headers={'Content-Disposition': f'attachment; filename="gixrd-agent-{run_id}.json"'})


@router.get(API + '/{digest:hex64}/agent-runs/{run_id}/feedback')
def list_feedback(digest: str, run_id: str, store: Store, principal: Authenticated):
    """The run version feedback binds to, each call's identity, and every saved record, oldest first."""
    review._call(review._owner, principal)
    run, _, run_sha = review._call(version, store, digest, _run_id(run_id))
    from .gixrd_routing import view  # the run version's uncalibrated model route, beside the feedback that binds to it
    return {'run_sha256': run_sha, 'status': run['status'], 'scope': FEEDBACK_SCOPE, 'routing': view(store, digest, run_id, run, run_sha),
            'calls': [{k: c[k] for k in ('turn', 'index', 'tool_call_id', 'function_name', 'outcome')} for c in calls(run)],
            'items': [{'digest': k, 'feedback': f.model_dump(mode='json')} for k, f in review._call(feedback, store, principal, digest, run_id)]}


@router.post(API + '/{digest:hex64}/agent-runs/{run_id}/feedback', status_code=201)
def save_feedback(digest: str, run_id: str, request: CallFeedbackRequest, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return review._call(give_feedback, store, principal, digest, _run_id(run_id), request)


@router.get(API + '/{digest:hex64}/agent-runs/{run_id}/review.json')
def download_review(digest: str, run_id: str, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    found = review._call(run_review, store, principal, digest, _run_id(run_id))
    return Response(json.dumps(found.model_dump(mode='json'), ensure_ascii=False, indent=1, allow_nan=False), media_type='application/json',
                    headers={'Content-Disposition': f'attachment; filename="gixrd-review-{run_id}.json"'})
