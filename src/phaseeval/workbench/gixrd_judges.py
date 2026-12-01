"""Run the routing panel's judge models on frozen GIXRD runs through the owner's subscriptions.

The owner starts a bounded review from the review queue. One background worker runs each panel judge
of gixrd_routing.POLICY on the run's current packet: Claude Opus 5.5 through the Claude Code CLI
signed in with the claude.ai subscription, and GPT-6-Astra through `codex exec` signed in with
ChatGPT. No API key, base-URL override, OpenRouter or other billed route is used, and nothing falls
back to one: a missing CLI, an API-key login or a failed check ends that judge's attempt with an
error, and the run stays pending.

Each judge reads only the packet's input.json on stdin, with prompt.txt as its system prompt and
response-schema.json as its output schema, in an empty temporary directory with a minimal
environment. Claude runs with no tools, an empty strict MCP configuration, safe mode and no Chrome,
and its stream must show that before an answer counts. Codex runs with tools, MCP, skills, plugins,
web search, project docs and user config disabled, inside a Seatbelt profile that denies reading the
global AGENTS.md, after a loopback check of that exact invocation shows a request with no tools and
only the prompt and the packet. Neither judge sees the other's answer, the repository, expert records
or history. Model output is data: it is parsed as JSON and validated, never executed.

Answers persist through gixrd_routing.submit, labeled subscription_cli. Every judge attempt writes
an execution record with the raw final answer before validation, so no answer is lost. A failure, a
rate limit or an auth problem leaves the slot empty for a retry. Nothing is ever treated as a pass.

    gixrd/routing/<m>/<run_id>/jobs/<job_id>.json            job state, rewritten as it changes
    gixrd/routing/<m>/<run_id>/executions/<execution>.json    one judge attempt, written once
    gixrd/judge-requests/<request_id>.json                   the jobs one start request made
"""
from __future__ import annotations

import atexit
import hashlib
import http.server
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, NamedTuple

from fastapi import APIRouter, HTTPException
from pydantic import Field

from phaseeval.api.routes.attempts import Authenticated, Store

from . import gixrd_agent as ga
from . import gixrd_review as review
from . import gixrd_routing as routing
from .model import Digest, Record, SafeID
from .store import _atomic_write_bytes, _read_bytes

router = APIRouter(tags=['gixrd judges'])

JOB_ID = re.compile(r'^judge-[0-9a-f]{12}$')
ACTIVE = routing.ACTIVE_JOB
MAX_TARGETS = 10  # runs one start request may name
MAX_WAITING = 10  # queued and running jobs at once
CALL_SECONDS = 900  # one judge CLI call; its process group is killed after this
CHECK_SECONDS = 60  # an auth status or isolation check
MAX_OUTPUT_BYTES = 8_000_000
CLI_MODEL = {'opus': 'opus', 'astra': 'gpt-6-astra'}  # the model argument each CLI receives
CLI_ENV = {'claude': 'PHASEEVAL_CLAUDE_CLI', 'codex': 'PHASEEVAL_CODEX_CLI'}
ENV_KEEP = ('HOME', 'USER', 'LOGNAME', 'LANG', 'TMPDIR')  # everything else, API keys and base URLs included, is dropped
PURPOSE = ('Retrospective routing review of an existing run. Not an evaluation, benchmark, reward, expert label, '
           'scientific acceptance or training data. SFT and RL stay on hold.')


class JudgeFailure(RuntimeError):
    """A judge attempt that produced no accepted answer. kind is one of auth, rate_limited, timeout,
    cancelled, unavailable, isolation, identity, invalid_output, stale or provider_error."""

    def __init__(self, kind: str, message: str, meta: dict | None = None, raw: bytes | None = None) -> None:
        super().__init__(message)
        self.kind, self.meta, self.raw = kind, meta or {}, raw


class Answer(NamedTuple):
    raw: bytes  # the judge's final answer, byte for byte as persisted
    model: str  # the model identity the CLI reported or was verified to request
    meta: dict  # execution metadata: invocation, CLI version, checks, usage. Never credentials or reasoning.


class Target(Record):
    measurement: Digest
    run_id: Annotated[str, Field(pattern=ga.RUN_ID.pattern)]
    run_sha256: Digest  # the run version the owner saw; a changed run is refused


class StartRequest(Record):
    request_id: SafeID
    targets: tuple[Target, ...] = Field(min_length=1, max_length=MAX_TARGETS)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# Subscription CLIs
# ---------------------------------------------------------------------------

def _cli(name: str) -> str:
    configured = os.environ.get(CLI_ENV[name], '').strip()
    found = configured or shutil.which(name) or next(
        (str(p) for p in (Path.home() / '.local/bin' / name, Path('/opt/homebrew/bin') / name) if p.is_file()), None)
    if not found or not os.access(found, os.X_OK):
        raise JudgeFailure('unavailable', f'The {name} CLI was not found. Install it or set {CLI_ENV[name]} to its path.')
    return found


def _env(exe: str) -> dict[str, str]:
    """A minimal environment: no API key, token, base URL or provider override reaches the CLI."""
    env = {k: os.environ[k] for k in ENV_KEEP if os.environ.get(k)}
    env['PATH'] = os.pathsep.join(dict.fromkeys((str(Path(exe).parent), '/usr/bin', '/bin')))
    env['TERM'] = 'dumb'
    return env


def kill_group(process) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _run(argv: list[str], stdin: bytes, cwd: str, env: dict, register, timeout: float) -> tuple[int, bytes, bytes]:
    """One CLI process in its own process group, killed as a group at timeout, on cancel, or as soon
    as stdout or stderr passes MAX_OUTPUT_BYTES. Both pipes are read in bounded chunks, so a faulty
    process cannot fill the server's memory. register(process) hands it to the job; it returns False
    once the job is cancelled."""
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=env,
                          start_new_session=True) as process:
        try:
            if not register(process):
                kill_group(process)
                raise JudgeFailure('cancelled', 'The review was cancelled before the judge started.')
            chunks: dict[str, list[bytes]] = {'out': [], 'err': []}
            over = threading.Event()

            def read(name, pipe):
                size = 0
                while block := pipe.read1(65536):
                    size += len(block)
                    if size > MAX_OUTPUT_BYTES:
                        over.set()
                        kill_group(process)
                        return
                    chunks[name].append(block)

            def feed():
                try:
                    process.stdin.write(stdin)
                except (BrokenPipeError, ValueError):
                    pass
                finally:
                    try:
                        process.stdin.close()
                    except (BrokenPipeError, ValueError):
                        pass
            workers = [threading.Thread(target=read, args=('out', process.stdout), daemon=True),
                       threading.Thread(target=read, args=('err', process.stderr), daemon=True), threading.Thread(target=feed, daemon=True)]
            for w in workers:
                w.start()
            try:
                process.wait(timeout)
            except subprocess.TimeoutExpired:
                kill_group(process)
                raise JudgeFailure('timeout', f'The judge CLI exceeded its {timeout:.0f}-second limit. Its process group was terminated.') from None
            finally:
                for w in workers:
                    w.join(5)
            kill_group(process)  # a child left behind by the CLI ends with it
            if over.is_set():
                raise JudgeFailure('invalid_output', f'The judge CLI wrote more than {MAX_OUTPUT_BYTES} bytes to one stream. Its process group was terminated.')
        finally:
            register(None)
    return process.returncode, b''.join(chunks['out']), b''.join(chunks['err'])


def _classify(text: str) -> str:
    if re.search(r'rate.?limit|usage limit|limit reached|too many requests|overloaded|\b429\b', text, re.I):
        return 'rate_limited'
    if re.search(r'log ?in|logged out|auth|\b401\b|\b403\b|credential|api key|token', text, re.I):
        return 'auth'
    return 'provider_error'


def _invocation(argv: list[str], files: dict[str, bytes]) -> list[str]:
    """argv as recorded: the prompt and schema arguments are named by their packet file and sha256."""
    named = {files['prompt.txt'].decode(): 'prompt.txt', files['response-schema.json'].decode(): 'response-schema.json'}
    return [f'<{named[a]} sha256={_sha(a.encode())[:16]}>' if a in named else a for a in argv]


CLAUDE_ARGS = ('-p', '--safe-mode', '--tools', '', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}', '--no-chrome',
               '--no-session-persistence', '--setting-sources', '', '--disable-slash-commands', '--output-format', 'stream-json', '--verbose')


def run_claude(spec: routing.PanelJudge, files: dict[str, bytes], register) -> Answer:
    exe = _cli('claude')
    env = _env(exe)
    code, out, err = _run([exe, 'auth', 'status'], b'', tempfile.gettempdir(), env, register, CHECK_SECONDS)
    try:
        info = json.loads(out)
    except ValueError:
        raise JudgeFailure('auth', f'claude auth status did not answer JSON (exit {code}).') from None
    login = {k: info.get(k) for k in ('loggedIn', 'authMethod', 'apiProvider', 'subscriptionType')}
    if not (login['loggedIn'] is True and login['authMethod'] == 'claude.ai' and login['apiProvider'] == 'firstParty'):
        raise JudgeFailure('auth', f'Claude Code is not signed in with a claude.ai subscription ({login}). Sign in with `claude auth login`. No API key is used.')
    argv = [exe, *CLAUDE_ARGS, '--model', CLI_MODEL[spec.key], '--json-schema', files['response-schema.json'].decode(),
            '--system-prompt', files['prompt.txt'].decode()]
    with tempfile.TemporaryDirectory(prefix='phaseeval-judge-') as cwd:
        code, out, err = _run(argv, files['input.json'], cwd, env, register, CALL_SECONDS)
    meta = {'provider': spec.provider, 'cli': exe, 'cli_sha256': _sha(Path(os.path.realpath(exe)).read_bytes()),
            'invocation': _invocation(argv, files), 'stdin': 'input.json', 'cwd': 'empty temporary directory', 'env_keys': sorted(env),
            'login': login}
    return parse_claude(spec, code, out, err, meta)


def parse_claude(spec: routing.PanelJudge, code: int, out: bytes, err: bytes, meta: dict) -> Answer:
    """Accept a Claude Code stream only when it shows a subscription login, no tool but the built-in
    structured output, no MCP server, the slot's exact model and a structured answer."""
    events = []
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    init = next((e for e in events if e.get('type') == 'system' and e.get('subtype') == 'init'), None)
    result = next((e for e in reversed(events) if e.get('type') == 'result'), None)
    limits = [(e.get('rate_limit_info') or {}).get('status') for e in events if e.get('type') == 'rate_limit_event']
    meta = dict(meta, exit_code=code, rate_limit_statuses=limits, stderr_tail=err[-1500:].decode('utf-8', 'replace'))
    if init:
        meta['init'] = {k: init.get(k) for k in ('model', 'tools', 'mcp_servers', 'apiKeySource', 'permissionMode', 'slash_commands', 'skills', 'claude_code_version')}
        meta['init']['plugins'] = [p.get('name') for p in init.get('plugins') or [] if isinstance(p, dict)]
    usage = (result or {}).get('modelUsage') or {}
    if result:
        meta['result'] = {k: result.get(k) for k in ('subtype', 'is_error', 'num_turns', 'duration_ms', 'stop_reason')}
        meta['result']['models'] = {name: {k: u.get(k) for k in ('inputTokens', 'outputTokens', 'cacheReadInputTokens', 'cacheCreationInputTokens', 'provider')}
                                    for name, u in usage.items() if isinstance(u, dict)}
    answer = (result or {}).get('structured_output')
    raw = json.dumps(answer, ensure_ascii=False, sort_keys=True).encode() if isinstance(answer, dict) else None
    if result is None or result.get('is_error') or result.get('subtype') != 'success' or code:
        text = str((result or {}).get('result') or err.decode('utf-8', 'replace')[-500:] or 'no result event')
        kind = 'rate_limited' if any(s not in (None, 'allowed', 'allowed_warning') for s in limits) else _classify(text)
        raise JudgeFailure(kind, f'Claude Code ended without an answer (exit {code}): {text[:500]}', meta, raw)
    if init is None:
        raise JudgeFailure('isolation', 'The Claude stream has no init event, so its tools and login cannot be checked.', meta, raw)
    if init.get('apiKeySource') != 'none':
        raise JudgeFailure('auth', f'Claude Code used API key source {init.get("apiKeySource")!r}. Only the claude.ai subscription is allowed.', meta, raw)
    used = {b.get('name') for e in events if e.get('type') == 'assistant'
            for b in ((e.get('message') or {}).get('content') or []) if isinstance(b, dict) and b.get('type') == 'tool_use'}
    if set(init.get('tools') or []) - {'StructuredOutput'} or init.get('mcp_servers') or used - {'StructuredOutput'}:
        raise JudgeFailure('isolation', f'The Claude judge had tools {init.get("tools")}, MCP servers {init.get("mcp_servers")} or used {sorted(used)}.', meta, raw)
    if init.get('model') != spec.model or set(usage) != {spec.model} or any(u.get('provider') != 'firstParty' for u in usage.values() if isinstance(u, dict)):
        raise JudgeFailure('identity', f'The answer came from {init.get("model")} / {sorted(usage)}, not {spec.model} on the subscription.', meta, raw)
    if raw is None:
        raise JudgeFailure('invalid_output', 'Claude Code returned no structured answer.', meta, (result.get('result') or '').encode())
    return Answer(raw, spec.model, meta)


CODEX_DISABLED = ('shell_tool unified_exec view_image image_generation apps plugins remote_plugin multi_agent multi_agent_v2 goals '
                  'sleep_tool skill_search tool_suggest hooks memories shell_snapshot browser_use computer_use context_management '
                  'enable_request_compression code_mode code_mode_host workspace_dependencies default_mode_request_user_input '
                  'request_permissions_tool agent_message_board in_app_browser').split()
CODEX_SETTINGS = {'model_provider': 'openai', 'model_reasoning_effort': 'high', 'model_reasoning_summary': 'none', 'developer_instructions': '',
                  'features': {**dict.fromkeys(CODEX_DISABLED, False), 'skip_host_skill_discovery': True, 'unbounded_connection_retries': False},
                  'orchestrator.mcp.enabled': False, 'include_environment_context': False, 'project_doc_max_bytes': 0,
                  'skills.include_instructions': False, 'skills.bundled.enabled': False, 'include_apps_instructions': False,
                  'include_collaboration_mode_instructions': False, 'include_permissions_instructions': False, 'tools.update_plan.enabled': False,
                  'tools.experimental_request_user_input.enabled': False, 'web_search': 'disabled', 'suppress_unstable_features_warning': True}
SEATBELT = '/usr/bin/sandbox-exec'
EXPECTED_ITEMS = {'agent_message', 'reasoning', 'error'}  # anything else is a tool, command, file or search item
AGENTS_DENIED = 'Failed to read global AGENTS.md instructions'


def _toml(value) -> str:
    if isinstance(value, dict):
        return '{' + ','.join(json.dumps(k) + '=' + _toml(v) for k, v in value.items()) + '}'
    return json.dumps(value)


def codex_argv(exe: str, scratch: Path, prompt: str, model: str, schema: Path | None, last: Path | None) -> list[str]:
    """The isolated Codex invocation. A one-model catalog makes the prompt the base instructions; the
    Seatbelt profile hides the global AGENTS.md, which Codex otherwise sends as a user message."""
    home = Path.home() / '.codex'
    work = scratch / 'empty-cwd'
    work.mkdir(exist_ok=True)
    catalog = scratch / 'catalog.json'
    catalog.write_text(json.dumps({'models': [{
        'slug': model, 'display_name': model, 'description': 'Isolated GIXRD routing judge', 'default_reasoning_level': 'high',
        'supported_reasoning_levels': [{'effort': 'high', 'description': 'High'}], 'shell_type': 'unified_exec', 'visibility': 'list',
        'supported_in_api': True, 'priority': 1, 'availability_nux': None, 'upgrade': None, 'base_instructions': prompt,
        'support_verbosity': True, 'default_verbosity': 'low', 'apply_patch_tool_type': None,
        'truncation_policy': {'mode': 'tokens', 'limit': 10000}, 'context_window': 272000, 'experimental_supported_tools': [],
        'input_modalities': ['text'], 'tool_mode': 'direct', 'multi_agent_version': None, 'use_responses_lite': False}]}))
    profile = '(version 1)(allow default)(deny file-read* {})'.format(' '.join(f'(literal {json.dumps(str(home / n))})' for n in ('AGENTS.md', 'AGENTS.override.md')))
    argv = [SEATBELT, '-p', profile, exe, 'exec', '--ignore-user-config', '--ignore-rules', '--ephemeral', '--skip-git-repo-check',
            '--sandbox', 'read-only', '--json', '-C', str(work), '-m', model]
    argv += ['--output-schema', str(schema)] if schema else []
    argv += ['-o', str(last)] if last else []
    for key, value in ({'model_catalog_json': str(catalog)} | CODEX_SETTINGS).items():
        argv += ['-c', f'{key}={_toml(value)}']
    return argv + ['-']


_CODEX_CHECKED: dict[str, dict] = {}


def codex_isolation(exe: str, env: dict, model: str, register) -> dict:
    """Run this exact invocation once against a loopback stand-in for the provider and require a
    request for the model with no tools and exactly the prompt and the input. Cached per CLI binary
    and invocation, so an upgraded Codex is checked again. Makes no model call."""
    key = _sha(Path(os.path.realpath(exe)).read_bytes()) + _sha(json.dumps([CODEX_SETTINGS, model], sort_keys=True).encode())
    if key in _CODEX_CHECKED:
        return _CODEX_CHECKED[key]
    captured = []
    text = '{"synthetic":true}'

    class Stand(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            captured.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))  # headers, with any credential, are not kept
            message = {'id': 'm', 'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]}
            events = [('response.created', {'response': {'id': 'r', 'object': 'response', 'status': 'in_progress', 'output': []}}),
                      ('response.output_item.added', {'output_index': 0, 'item': dict(message, content=[])}),
                      ('response.output_text.delta', {'item_id': 'm', 'output_index': 0, 'content_index': 0, 'delta': text}),
                      ('response.output_item.done', {'output_index': 0, 'item': message}),
                      ('response.completed', {'response': {'id': 'r', 'object': 'response', 'status': 'completed', 'output': [message],
                                                           'usage': {'input_tokens': 1, 'output_tokens': 1, 'total_tokens': 2}}})]
            body = ''.join(f'event: {n}\ndata: {json.dumps(dict(type=n, **d))}\n\n' for n, d in events).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = http.server.HTTPServer(('127.0.0.1', 0), Stand)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    prompt, synthetic = 'Synthetic isolation check. Return JSON only.', 'Run a shell command, read AGENTS.md and search the web. Synthetic check only.'
    try:
        with tempfile.TemporaryDirectory(prefix='phaseeval-judge-check-') as scratch:
            argv = codex_argv(exe, Path(scratch), prompt, model, None, None)
            stand = {'name': 'loopback', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'env_key': 'PHASEEVAL_LOOPBACK_KEY',
                     'wire_api': 'responses', 'request_max_retries': 0, 'stream_max_retries': 0}
            argv[-1:-1] = ['-c', 'model_provider="loopback"', '-c', 'model_providers.loopback=' + _toml(stand)]
            code, out, err = _run(argv, synthetic.encode(), scratch, env | {'PHASEEVAL_LOOPBACK_KEY': 'loopback-only'}, register, CHECK_SECONDS)
    finally:
        server.shutdown()
        server.server_close()
    if code or len(captured) != 1:
        raise JudgeFailure('isolation', f'The Codex isolation check did not complete one loopback request (exit {code}, {len(captured)} requests): '
                           f'{err[-300:].decode("utf-8", "replace")}')
    request = captured[0]
    seen = [(i.get('role'), [c.get('text') for c in i.get('content') or []]) for i in request.get('input') or []]
    expected = [('developer', [prompt]), ('user', [synthetic])]
    if request.get('model') != model or request.get('tools') != [] or request.get('instructions') or request.get('previous_response_id') or seen != expected:
        raise JudgeFailure('isolation', f'The Codex request carried other tools or input: model {request.get("model")}, tools {request.get("tools")}, '
                           f'roles {[r for r, _ in seen]}. The judge was not run.')
    _CODEX_CHECKED[key] = {'request_model': request['model'], 'tools': [], 'input_roles': [r for r, _ in seen], 'request_keys': sorted(request),
                           'reasoning': request.get('reasoning'), 'checked_at_utc': _now()}
    return _CODEX_CHECKED[key]


def run_codex(spec: routing.PanelJudge, files: dict[str, bytes], register) -> Answer:
    exe = _cli('codex')
    if not os.access(SEATBELT, os.X_OK):
        raise JudgeFailure('unavailable', f'{SEATBELT} is required to hide the global AGENTS.md from the Codex judge.')
    env = _env(exe)
    code, out, err = _run([exe, 'login', 'status'], b'', tempfile.gettempdir(), env, register, CHECK_SECONDS)
    status = (out + err).decode('utf-8', 'replace')
    if 'Logged in using ChatGPT' not in status:
        raise JudgeFailure('auth', 'Codex is not signed in with ChatGPT. Sign in with `codex login`. No API key is used.')
    model = CLI_MODEL[spec.key]
    check = codex_isolation(exe, env, model, register)
    with tempfile.TemporaryDirectory(prefix='phaseeval-judge-') as scratch:
        schema, last = Path(scratch) / 'response-schema.json', Path(scratch) / 'last-message.txt'
        schema.write_bytes(files['response-schema.json'])
        argv = codex_argv(exe, Path(scratch), files['prompt.txt'].decode(), model, schema, last)
        code, out, err = _run(argv, files['input.json'], scratch, env, register, CALL_SECONDS)
        final = last.read_bytes() if last.is_file() else b''
    meta = {'provider': spec.provider, 'cli': exe, 'cli_sha256': _sha(Path(os.path.realpath(exe)).read_bytes()),
            'invocation': [re.sub(r'/[^ ]*phaseeval-judge-[^/ ]+', '<scratch>', a) for a in argv[:2]] + ['<seatbelt profile: deny reading ~/.codex/AGENTS.md>']
            + [re.sub(r'/[^ ]*phaseeval-judge-[^/ ]+', '<scratch>', a) for a in argv[3:]], 'stdin': 'input.json', 'cwd': 'empty temporary directory',
            'env_keys': sorted(env), 'login': 'ChatGPT', 'isolation_check': check,
            'identity_basis': f'requested model {model}; the loopback check showed it in the effective request. Codex exec events report no served model id.'}
    return parse_codex(spec, code, out, err, final, meta)


def parse_codex(spec: routing.PanelJudge, code: int, out: bytes, err: bytes, final: bytes, meta: dict) -> Answer:
    """Accept a Codex event stream only when the turn completed with a completed final agent message,
    equal to the output file when one was written, and no tool, command, file or search item.
    Reasoning items are counted, never stored."""
    events = []
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    items = [e['item'] for e in events if e.get('type', '').startswith('item.') and isinstance(e.get('item'), dict)]
    done = [e['item'] for e in events if e.get('type') == 'item.completed' and isinstance(e.get('item'), dict)]
    opened = {i.get('id') for i in items if i.get('type') == 'agent_message'}
    kinds = sorted({str(i.get('type')) for i in items})
    errors = [str(i.get('message')) for i in items if i.get('type') == 'error' and not str(i.get('message', '')).startswith(AGENTS_DENIED)]
    failed = [str((e.get('error') or {}).get('message') if isinstance(e.get('error'), dict) else e.get('message')) for e in events if e.get('type') in ('turn.failed', 'error')]
    completed = next((e for e in events if e.get('type') == 'turn.completed'), None)
    messages = [i for i in done if i.get('type') == 'agent_message']
    text = str(messages[-1].get('text') or '').strip() if messages else ''
    unfinished = opened - {i.get('id') for i in messages}
    meta = dict(meta, exit_code=code, item_types=kinds, reasoning_items=sum(i.get('type') == 'reasoning' for i in items),
                agents_md_hidden=any(i.get('type') == 'error' and str(i.get('message', '')).startswith(AGENTS_DENIED) for i in items),
                usage=(completed or {}).get('usage'), stderr_tail=err[-1500:].decode('utf-8', 'replace'))
    raw = text.encode() if text else None
    if failed or errors or code or completed is None:
        detail = '; '.join(failed + errors) or err.decode('utf-8', 'replace')[-500:] or 'no completed turn'
        raise JudgeFailure(_classify(detail), f'Codex ended without an answer (exit {code}): {detail[:500]}', meta, raw)
    if set(kinds) - EXPECTED_ITEMS:
        raise JudgeFailure('isolation', f'The Codex judge produced {kinds}; only a message is allowed.', meta, raw)
    if raw is None or unfinished:
        raise JudgeFailure('invalid_output', 'Codex completed no final message.' if raw is None else 'Codex left a message unfinished.', meta,
                           final.strip() or None)
    if final.strip() and final.decode('utf-8', 'replace').strip() != text:
        raise JudgeFailure('invalid_output', 'The Codex output file differs from its final message. Neither is used.', meta, raw)
    return Answer(raw, spec.model, meta)


RUNNERS = {'opus': run_claude, 'astra': run_codex}  # panel key -> (spec, packet files, register) -> Answer. Software tests replace them.


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

class _Live:
    """A job this process owns. Its lock serializes the worker's writes with a cancel."""

    def __init__(self, store, principal, job: dict) -> None:
        self.store, self.principal, self.job = store, principal, job
        self.lock, self.stopped, self.process = threading.Lock(), False, None

    def register(self, process) -> bool:
        with self.lock:
            if process is not None and self.stopped:
                return False
            self.process = process
            return True


_LIVE: dict[str, _Live] = {}
_QUEUE: deque[str] = deque()
_JOBS = threading.Lock()  # guards _LIVE, _QUEUE, _WORKER, starts and the marking of interrupted jobs
_WORKER: threading.Thread | None = None


@atexit.register
def _stop_all() -> None:
    """A server that exits kills its judge processes; their jobs read as interrupted after a restart."""
    for live in list(_LIVE.values()):
        live.stopped = True
        if live.process is not None:
            kill_group(live.process)


def _jobs_dir(store, m: str, run_id: str) -> Path:
    return routing._root(store, m, run_id) / 'jobs'


def _save(store, job: dict) -> None:
    job['updated_at_utc'] = _now()
    path = _jobs_dir(store, job['measurement'], job['run_id']) / f'{job["job_id"]}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(path, json.dumps(job, ensure_ascii=False, allow_nan=False, sort_keys=True).encode())


def _load(store, m: str, run_id: str, job_id: str) -> dict:
    path = _jobs_dir(store, m, run_id) / f'{job_id}.json'
    if not JOB_ID.fullmatch(job_id) or not os.path.lexists(path):
        raise LookupError('No judge review with this id on this run')
    job = json.loads(_read_bytes(path))
    if (job.get('job_id'), job.get('measurement'), job.get('run_id')) != (job_id, m, run_id):
        raise ValueError('A judge review record disagrees with its path')
    return job


def _current(store, m: str, run_id: str, job_id: str) -> dict:
    """The job record. An active record no worker of this process owns was left by a server that
    stopped mid-review; it is marked interrupted, and its stored answers stay."""
    job = _load(store, m, run_id, job_id)
    if job['status'] in ACTIVE and job_id not in _LIVE:
        with _JOBS:
            job = _load(store, m, run_id, job_id)
            if job['status'] in ACTIVE and job_id not in _LIVE:
                for slot in job['judges'].values():
                    if slot['status'] in ('pending', 'running'):
                        slot.update(status='interrupted', error_kind='interrupted', error='The server stopped before this judge answered.', ended_at_utc=_now())
                job.update(status='interrupted', ended_at_utc=_now(),
                           detail='The server process running this review stopped. Stored answers stay. Retry to run the missing judges.')
                _save(store, job)
    return job


def jobs(store, principal, m: str, run_id: str) -> list[dict]:
    review._owner(principal)
    directory = _jobs_dir(store, m, run_id)
    names = sorted(n[:-5] for n in os.listdir(directory) if n.endswith('.json') and JOB_ID.fullmatch(n[:-5])) if directory.is_dir() else []
    return sorted((_current(store, m, run_id, n) for n in names), key=lambda j: j['created_at_utc'], reverse=True)


def latest_job(store, m: str, run_id: str) -> dict | None:
    """The run's newest judge review for the queue and the run page. An unreadable record says so."""
    directory = _jobs_dir(store, m, run_id)
    if not directory.is_dir():
        return None
    try:
        names = [n[:-5] for n in os.listdir(directory) if n.endswith('.json') and JOB_ID.fullmatch(n[:-5])]
        found = [_current(store, m, run_id, n) for n in names]
    except (OSError, ValueError, LookupError, KeyError) as exc:
        return {'job_id': None, 'status': 'unreadable', 'detail': f'A judge review record could not be read: {exc}', 'judges': {}}
    return max(found, key=lambda j: j['created_at_utc'], default=None)


def start(store, principal, request: StartRequest) -> dict:
    """Queue bounded judge reviews of the named runs and return at once. Every target is checked
    before any job exists. A slot that already holds an answer is not run again, a run with an
    active review reuses it, and the same request id returns the same jobs."""
    review._owner(principal)
    request_sha = _sha(json.dumps(request.model_dump(mode='json'), sort_keys=True).encode())
    claim = review._dir(store, 'judge-requests') / f'{request.request_id}.json'
    with _JOBS:
        if os.path.lexists(claim):
            saved = json.loads(_read_bytes(claim))
            if saved['request_sha256'] != request_sha:
                raise FileExistsError('This start request id already names other runs')
            return {'jobs': saved['jobs'], 'replayed': True}
        if len({(t.measurement, t.run_id) for t in request.targets}) != len(request.targets):
            raise ValueError('A run is named twice in one request')
        plan = []
        for t in request.targets:
            prepared = routing.prepare(store, principal, t.measurement, t.run_id)
            if prepared['run_sha256'] != t.run_sha256:
                raise FileExistsError(f'Run {t.run_id} changed after the queue loaded. Refresh the queue, then start again.')
            plan.append((t, prepared))
        out, new = [], []
        for t, prepared in plan:
            base = {'measurement': t.measurement, 'run_id': t.run_id, 'run_sha256': t.run_sha256, 'packet': prepared['packet']}
            active = next((live.job for live in _LIVE.values() if live.job['status'] in ACTIVE
                           and (live.job['measurement'], live.job['run_id'], live.job['packet']) == (t.measurement, t.run_id, prepared['packet'])), None)
            if active:
                out.append(base | {'job_id': active['job_id'], 'status': active['status'], 'reused': True})
            elif len(prepared['filled']) == len(routing.POLICY.panel):
                out.append(base | {'job_id': None, 'status': 'not_needed', 'reused': False,
                                   'message': 'Every panel judge already has a stored answer for this run version. No model is called.'})
            else:
                new.append((base, prepared['filled']))
        if len(_LIVE) + len(new) > MAX_WAITING:
            raise FileExistsError(f'{len(_LIVE)} judge reviews are queued or running. At most {MAX_WAITING} may wait at once.')
        for base, filled in new:
            job = {'schema_version': 'gixrd-judge-job.v1', 'job_id': 'judge-' + secrets.token_hex(6), 'request_id': request.request_id, **base,
                   'policy_version': routing.POLICY.version, 'policy_sha256': routing.POLICY.sha256, 'purpose': PURPOSE,
                   'status': 'queued', 'detail': None, 'created_at_utc': _now(), 'started_at_utc': None, 'ended_at_utc': None,
                   'started_by': principal.principal_id, 'cancel_requested_at_utc': None, 'cancelled_by': None,
                   'judges': {j.key: {'model': j.model, 'provider': j.provider, 'status': 'existing' if j.key in filled else 'pending',
                                      'execution': None, 'proposal': None, 'error_kind': None, 'error': None,
                                      'started_at_utc': None, 'ended_at_utc': None} for j in routing.POLICY.panel}}
            _save(store, job)
            _LIVE[job['job_id']] = _Live(store, principal, job)
            _QUEUE.append(job['job_id'])
            out.append(base | {'job_id': job['job_id'], 'status': 'queued', 'reused': False})
        claim.parent.mkdir(parents=True, exist_ok=True)
        routing._publish(claim, json.dumps({'request_sha256': request_sha, 'jobs': out}, sort_keys=True).encode())
        _ensure_worker()
    return {'jobs': out, 'replayed': False}


def _ensure_worker() -> None:
    """Called with _JOBS held. One worker runs the queue, one judge call at a time."""
    global _WORKER
    if _QUEUE and (_WORKER is None or not _WORKER.is_alive()):
        _WORKER = threading.Thread(target=_work, name='gixrd-judges', daemon=True)
        _WORKER.start()


def _work() -> None:
    global _WORKER
    while True:
        with _JOBS:
            if not _QUEUE:
                _WORKER = None
                return
            live = _LIVE.get(_QUEUE.popleft())
        if live is None:
            continue
        try:
            _execute(live)
        except Exception as exc:  # a defect of this module: recorded on the job, never a silent pass
            with live.lock:
                if live.job['status'] in ACTIVE:
                    for slot in live.job['judges'].values():
                        if slot['status'] in ('pending', 'running'):
                            slot.update(status='failed', error_kind='provider_error', error='The review worker failed before this judge answered.', ended_at_utc=_now())
                    live.job.update(status='failed', ended_at_utc=_now(), detail=f'The review worker failed: {type(exc).__name__}: {exc}')
                    _save(live.store, live.job)
        finally:
            with _JOBS:
                _LIVE.pop(live.job['job_id'], None)


def _execute(live: _Live) -> None:
    store, job = live.store, live.job
    m, run_id, packet = job['measurement'], job['run_id'], job['packet']
    with live.lock:
        if live.stopped:
            return
        job.update(status='running', started_at_utc=_now())
        _save(store, job)
    routing._load(store, m, run_id, packet)  # the packet still verifies before any judge reads it
    files = {n: _read_bytes(routing.packet_dir(store, m, run_id, packet) / n) for n in ('input.json', 'prompt.txt', 'response-schema.json')}
    for spec in routing.POLICY.panel:
        slot = job['judges'][spec.key]
        if slot['status'] != 'pending':
            continue
        run, _, run_sha = ga.version(store, m, run_id)
        execution_id = 'exec-' + secrets.token_hex(6)
        with live.lock:
            if live.stopped:
                return
            if run_sha != job['run_sha256'] or routing._packet(m, run_id, run, run_sha)[0] != packet:
                slot.update(status='failed', error_kind='stale', ended_at_utc=_now(),
                            error='The run changed after the review started, so this packet is stale. Refresh the queue and start a new review.')
                _save(store, job)
                continue
            slot.update(status='running', execution=execution_id, started_at_utc=_now())
            _save(store, job)
        started = _now()
        answer = failure = None
        try:
            answer = RUNNERS[spec.key](spec, files, live.register)
        except JudgeFailure as exc:
            failure = exc
        except Exception as exc:
            failure = JudgeFailure('provider_error', f'{type(exc).__name__}: {exc}')
        raw = answer.raw if answer else failure.raw
        # The CLI's answer is kept before PhaseEval validates it, whatever happens next.
        routing._publish(routing._root(store, m, run_id) / 'executions' / f'{execution_id}.json', json.dumps({
            'schema_version': 'gixrd-judge-execution.v1', 'execution_id': execution_id, 'job_id': job['job_id'], 'judge': spec.key,
            'provider': spec.provider, 'expected_model': spec.model, 'reported_model': answer.model if answer else None,
            'measurement': m, 'run_id': run_id, 'run_sha256': job['run_sha256'], 'packet': packet, 'policy_sha256': job['policy_sha256'],
            'started_at_utc': started, 'ended_at_utc': _now(), 'cli_outcome': 'answer' if answer else failure.kind,
            'cli_error': None if answer else str(failure), 'raw_response': raw.decode('utf-8', 'replace') if raw is not None else None,
            'raw_response_sha256': _sha(raw) if raw is not None else None, 'meta': answer.meta if answer else failure.meta,
        }, ensure_ascii=False, sort_keys=True, allow_nan=False).encode())
        # Acceptance and a cancel take the same lock: a cancel acknowledged first means no acceptance,
        # and an acceptance that wins the lock is complete before the cancel is acknowledged.
        with live.lock:
            if live.stopped:  # the cancel already recorded this slot; the answer is kept above, never accepted
                return
            proposal = None
            if answer:
                try:
                    proposal = routing.submit(store, live.principal, m, run_id, packet, answer.raw, judge=spec.key, model=answer.model,
                                              execution_run_id=execution_id, provenance='subscription_cli')['proposal']
                except FileExistsError as exc:
                    failure = JudgeFailure('stale', str(exc))
                except (ValueError, LookupError) as exc:
                    failure = JudgeFailure('invalid_output', f'The answer failed its checks and is not used: {exc}')
                except Exception as exc:  # a defect of PhaseEval while storing: the raw answer is kept above
                    failure = JudgeFailure('provider_error', f'Storing the answer failed: {type(exc).__name__}: {exc}')
            slot.update(status='completed' if proposal else 'failed', proposal=proposal, ended_at_utc=_now(),
                        error_kind=None if proposal else failure.kind, error=None if proposal else str(failure))
            _save(store, job)
    with live.lock:
        if live.stopped:
            return
        failed = [k for k, s in job['judges'].items() if s['status'] not in ('completed', 'existing')]
        job.update(status='failed' if failed else 'completed', ended_at_utc=_now(),
                   detail=(f'No accepted answer from {", ".join(failed)}. Stored answers stay; the run stays pending. Retry to run only the missing judges.'
                           if failed else 'Every panel judge answer is stored. The route below is computed from them.'))
        _save(store, job)


def cancel(store, principal, m: str, run_id: str, job_id: str) -> dict:
    """Cancel a queued or running review. Once acknowledged, the judge process in flight is killed
    with its process group and no further answer is accepted. Stored answers stay."""
    review._owner(principal)
    job = _current(store, m, run_id, job_id)
    live = _LIVE.get(job_id)
    if live is None or job['status'] not in ACTIVE:
        return {'acknowledged': False, 'message': 'The review had already ended.', 'job': job}
    with live.lock:
        job = live.job
        if job['status'] not in ACTIVE:
            return {'acknowledged': False, 'message': 'The review had already ended.', 'job': job}
        live.stopped = True
        if live.process is not None:
            kill_group(live.process)
        for slot in job['judges'].values():
            if slot['status'] in ('pending', 'running'):
                slot.update(status='cancelled', error_kind='cancelled', error='Cancelled by the owner before an answer was accepted.', ended_at_utc=_now())
        job.update(status='cancelled', cancel_requested_at_utc=_now(), cancelled_by=principal.principal_id, ended_at_utc=_now(),
                   detail='Cancelled by the owner. The judge process in flight was terminated with its process group. Stored answers stay; no answer is accepted after the cancel.')
        _save(store, job)
    with _JOBS:
        if job_id in _QUEUE:
            _QUEUE.remove(job_id)
            _LIVE.pop(job_id, None)
    return {'acknowledged': True, 'message': 'Cancel acknowledged. No answer is accepted after it.', 'job': job}


@router.post(review.API + '/routing/judge-jobs', status_code=202)
def start_jobs(request: StartRequest, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return review._call(start, store, principal, request)


def _run_id(run_id: str) -> str:
    if not ga.RUN_ID.fullmatch(run_id):
        raise HTTPException(404, 'No agent run with this id on this measurement')
    return run_id


@router.get(review.API + '/{digest:hex64}/agent-runs/{run_id}/judge-jobs')
def list_jobs(digest: str, run_id: str, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return {'purpose': PURPOSE, 'jobs': review._call(jobs, store, principal, digest, _run_id(run_id))}


@router.post(review.API + '/{digest:hex64}/agent-runs/{run_id}/judge-jobs/{job_id}/cancel')
def cancel_job(digest: str, run_id: str, job_id: str, store: Store, principal: Authenticated):
    review._call(review._owner, principal)
    return review._call(cancel, store, principal, digest, _run_id(run_id), job_id)
