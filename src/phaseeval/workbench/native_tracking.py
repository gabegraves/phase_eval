"""Read-only native MLflow UI, behind the existing owner session.

An operator supplies a private Unix socket forwarded by SSH to rig loopback:5055.
No raw TCP forward, target URL, credential or rig command is accepted from a browser.
"""
from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from phaseeval.api.routes.attempts import Authenticated
from .data_review import owner

router = APIRouter(include_in_schema=False)
PREFIX = '/native/mlflow'
MAX_BODY = 1_000_000
MAX_RESPONSE = 32_000_000
READ_ENDPOINTS = frozenset({
    'experiments/get', 'experiments/get-by-name', 'experiments/search',
    'experiments/search-datasets', 'runs/get', 'runs/search', 'artifacts/list',
    'metrics/get-history', 'metrics/get-history-bulk', 'metrics/get-history-bulk-interval',
    'registered-models/get', 'registered-models/list', 'registered-models/search',
    'model-versions/get', 'model-versions/search',
})


def socket_path(destination: str = 'mlflow') -> str:
    configured = os.environ.get({'mlflow': 'PHASEEVAL_MLFLOW_SOCKET', 'langfuse': 'PHASEEVAL_LANGFUSE_SOCKET',
                                 'giwaxs': 'PHASEEVAL_GIWAXS_SOCKET'}[destination], '')
    path = Path(configured)
    try:
        info, directory = path.lstat(), path.parent.stat()
        if (not path.is_absolute() or not stat.S_ISSOCK(info.st_mode)
                or info.st_uid != os.getuid() or info.st_mode & 0o077
                or directory.st_uid != os.getuid() or directory.st_mode & 0o077):
            raise ValueError('unprotected socket')
    except (OSError, ValueError):
        raise HTTPException(503, f'Native {destination} connection is unavailable') from None
    return str(path)


def allowed(method: str, path: str, body: bytes) -> bool:
    if method not in {'GET', 'HEAD', 'POST'} or '\\' in path or '..' in path.split('/'):
        return False
    if method in {'GET', 'HEAD'} and (path in {'', 'health', 'version', 'server-info', 'get-artifact'}
            or re.fullmatch(r'static-files/[A-Za-z0-9_./-]+', path)):
        return True
    # ponytail: only the installed MLflow 3.9 tracking reads are proxied. Add a
    # documented read endpoint when a newer native UI requires it, never a wildcard.
    endpoint = path.removeprefix('ajax-api/2.0/mlflow/')
    if endpoint != path and endpoint in READ_ENDPOINTS:
        return True
    if method == 'POST' and path == 'ajax-api/3.0/mlflow/traces/search':
        return True
    if method in {'GET', 'HEAD'} and (
            path in {'ajax-api/2.0/mlflow/traces', 'ajax-api/2.0/mlflow/get-trace-artifact',
                     'ajax-api/3.0/mlflow/get-trace-artifact'}
            or re.fullmatch(r'ajax-api/2\.0/mlflow/traces/[A-Za-z0-9_-]+/info', path)
            or re.fullmatch(r'ajax-api/3\.0/mlflow/traces/[A-Za-z0-9_-]+', path)):
        return True
    if path == 'graphql' and method == 'POST':
        try:
            query = json.loads(body)['query']
            # The installed schema exposes queries only. Also refuse mutation and
            # subscription documents here so upgrading MLflow cannot enable writes.
            return (isinstance(query, str) and re.match(r'\s*(?:query\b|\{)', query) is not None
                    and re.search(r'\b(?:mutation|subscription)\b', query) is None)
        except (ValueError, KeyError, TypeError):
            return False
    return False


async def fetch(path: str, query: bytes, method: str, body: bytes) -> tuple[int, bytes, str]:
    transport = httpx.AsyncHTTPTransport(uds=socket_path())
    # Never forward the PhaseEval cookie, authorization, Host or arbitrary headers.
    async with httpx.AsyncClient(transport=transport, timeout=20, follow_redirects=False,
                                trust_env=False) as client:
        url = httpx.URL('http://127.0.0.1:5055/' + path, query=query or None)
        try:
            async with client.stream(method, url, content=body,
                                     headers={'Content-Type': 'application/json'}) as response:
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE:
                        raise HTTPException(502, 'Native MLflow response is too large')
                if 300 <= response.status_code < 400:
                    raise HTTPException(502, 'Native MLflow returned an unsupported redirect')
                return response.status_code, bytes(data), response.headers.get('content-type', 'application/octet-stream')
        except httpx.HTTPError:
            raise HTTPException(503, 'Native MLflow connection is unavailable') from None


@router.api_route(PREFIX + '/', methods=['GET', 'HEAD', 'POST'])
@router.api_route(PREFIX + '/{path:path}', methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
async def mlflow(request: Request, principal: Authenticated, path: str = ''):
    owner(principal)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise HTTPException(413, 'Native MLflow request is too large')
    if not allowed(request.method, path, bytes(body)):
        raise HTTPException(403, 'This native MLflow view is read-only')
    headers = {'Cache-Control': 'no-store', 'Vary': 'Cookie, Authorization, X-PhaseEval-Mode',
               'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'SAMEORIGIN',
               'Content-Security-Policy': "frame-ancestors 'self'; object-src 'none'; base-uri 'self'"}
    try:
        status, content, content_type = await fetch(path, request.scope['query_string'], request.method, bytes(body))
    except HTTPException as error:
        if error.status_code == 503 and not path and request.method == 'GET' and 'text/html' in request.headers.get('accept', ''):
            return FileResponse(Path(__file__).parents[1] / 'api/assets/mlflow-unavailable.html',
                                status_code=503, headers=headers)
        raise
    if path in {'get-artifact', 'ajax-api/2.0/mlflow/get-trace-artifact', 'ajax-api/3.0/mlflow/get-trace-artifact'}:
        # A logged HTML/SVG artifact is data, never a same-origin executable page.
        content_type = 'application/octet-stream'
        headers.update({'Content-Disposition': 'attachment; filename="artifact"',
                        'Content-Security-Policy': "sandbox; default-src 'none'"})
    headers['Content-Type'] = content_type
    return Response(content, status_code=status, headers=headers)


# Langfuse's Next.js build uses root-relative routes. These reserved namespaces do
# not overlap PhaseEval. Every one passes owner authorization before reaching it.
LANGFUSE_PATHS = ('/project/', '/organization/', '/auth/', '/_next/', '/api/auth/', '/api/trpc/')
NATIVE_COOKIE = re.compile(r'(?:__Secure-|__Host-)?next-auth\.(?:csrf-token|callback-url|session-token)(?:\.\d+)?')
LANGFUSE_ORIGIN = 'http://localhost:3100'


async def local_browser_session(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    from phaseeval.api.user_session import (
        MODE_HEADER, SIGNED_OUT, SessionRefused, automatic_session, configured_sessions,
    )
    sessions = configured_sessions(request)
    native = request.url.path.startswith((PREFIX + '/', *LANGFUSE_PATHS)) or request.url.path == '/icon.svg'
    if (not native or sessions is None or not sessions.auto_sign_in
            or 'authorization' in request.headers or MODE_HEADER in request.headers):
        return await call_next(request)
    raw = request.cookies.get(sessions.cookie_name)
    try:
        sessions.check_request(request)
    except SessionRefused:
        return await call_next(request)
    if raw != SIGNED_OUT and sessions.resolve(raw) is None:
        renewed = automatic_session(request, sessions, create=False)
        if (renewed is None and request.method == 'GET' and 'text/html' in request.headers.get('accept', '')
                and request.headers.get('sec-fetch-mode') == 'navigate'
                and request.headers.get('sec-fetch-dest') == 'document'):
            return FileResponse(Path(__file__).parents[1] / 'api/assets/native-session.html',
                                headers={'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY'})
    return await call_next(request)


def set_native_cookies(response: Response, values: list[str], prefix: str) -> None:
    from http.cookies import SimpleCookie
    for raw in values:
        cookie = SimpleCookie()
        cookie.load(raw)
        if cookie and all(NATIVE_COOKIE.fullmatch(name) for name in cookie):
            for name, morsel in cookie.items():
                morsel.set(prefix + name, morsel.value, morsel.coded_value)
                morsel['domain'] = ''
                morsel['httponly'] = True
                morsel['samesite'] = 'Strict'
                response.headers.append('Set-Cookie', morsel.OutputString())


def langfuse_location(value: str, origin: str) -> str:
    from urllib.parse import urlsplit, urlunsplit
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        if f'{parts.scheme}://{parts.netloc}' != LANGFUSE_ORIGIN:
            raise HTTPException(502, 'Native Langfuse returned an unsupported redirect')
    elif not value.startswith('/') or value.startswith('//'):
        raise HTTPException(502, 'Native Langfuse returned an unsupported redirect')
    path = parts.path if parts.path != '/' else '/project/default'
    if not path.startswith(LANGFUSE_PATHS):
        raise HTTPException(502, 'Native Langfuse returned an unsupported redirect')
    return origin + urlunsplit(('', '', path, parts.query, parts.fragment))


async def langfuse(request: Request, principal: Authenticated):
    owner(principal)
    path = request.url.path
    if not (path.startswith(LANGFUSE_PATHS) or path == '/icon.svg') or '\\' in path or '..' in path.split('/'):
        raise HTTPException(403, 'This native Langfuse view is read-only')
    if request.method not in {'GET', 'HEAD'}:
        if (request.method != 'POST' or path not in {'/api/auth/callback/credentials', '/api/auth/signout'}
                or request.headers.get('origin') != str(request.base_url).rstrip('/')):
            raise HTTPException(403, 'This native Langfuse view is read-only')
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise HTTPException(413, 'Native Langfuse request is too large')
    headers = {'Content-Type': request.headers.get('content-type', 'application/json')}
    # Only Langfuse's own authenticated cookies reach its native API. The local
    # Connect action below uses its normal sign-in flow, never forged cookies.
    cookie_prefix = f'phaseeval_langfuse_{request.url.port}_'
    native_cookies = {k.removeprefix(cookie_prefix): v for k, v in request.cookies.items()
                      if k.startswith(cookie_prefix) and NATIVE_COOKIE.fullmatch(k.removeprefix(cookie_prefix))}
    if native_cookies:
        from http.cookies import SimpleCookie
        cookies = SimpleCookie()
        for name, value in native_cookies.items():
            cookies[name] = value
        headers['Cookie'] = '; '.join(m.OutputString() for m in cookies.values())
    transport = httpx.AsyncHTTPTransport(uds=socket_path('langfuse'))
    async with httpx.AsyncClient(transport=transport, timeout=20, follow_redirects=False, trust_env=False) as client:
        try:
            url = httpx.URL('http://127.0.0.1:3100' + path, query=request.scope['query_string'] or None)
            async with client.stream(request.method, url, content=bytes(body), headers=headers) as upstream:
                content = bytearray()
                async for chunk in upstream.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE:
                        raise HTTPException(502, 'Native Langfuse response is too large')
                response_headers = {'Content-Type': upstream.headers.get('content-type', 'application/octet-stream'),
                    'Cache-Control': 'no-store', 'Vary': 'Cookie, Authorization, X-PhaseEval-Mode',
                    'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'SAMEORIGIN',
                    'Content-Security-Policy': "frame-ancestors 'self'; object-src 'none'; base-uri 'self'"}
                origin = str(request.base_url).rstrip('/')
                if 'location' in upstream.headers:
                    response_headers['Location'] = langfuse_location(upstream.headers['location'], origin)
                # NextAuth advertises its configured rig origin. Rebase only known
                # authentication URLs so the browser stays behind the owner gate.
                if path.startswith('/api/auth/') and 'application/json' in response_headers['Content-Type']:
                    payload = json.loads(content)
                    def rebase(value):
                        if isinstance(value, dict):
                            return {k: rebase(v) for k, v in value.items()}
                        if isinstance(value, list):
                            return [rebase(v) for v in value]
                        if isinstance(value, str) and value.startswith(LANGFUSE_ORIGIN + '/'):
                            return langfuse_location(value, origin)
                        return value
                    content = json.dumps(rebase(payload)).encode()
                response = Response(bytes(content), status_code=upstream.status_code, headers=response_headers)
                set_native_cookies(response, upstream.headers.get_list('set-cookie'), cookie_prefix)
                return response
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, 'Native Langfuse connection is unavailable') from None


for _prefix in LANGFUSE_PATHS:
    router.add_api_route(_prefix + '{path:path}', langfuse,
                        methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
router.add_api_route('/icon.svg', langfuse, methods=['GET', 'HEAD'])


# Runs on the rig against its existing self-hosted account. Credentials stay in
# rig memory. Only native session cookies travel over SSH to the HTTP response.
LANGFUSE_CONNECT_SCRIPT = r'''
import http.cookiejar
import json
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie

stage, status = 'configuration', None
try:
    configured = subprocess.run(['docker', 'inspect', '--format', '{{json .Config.Env}}',
        'langfuse-langfuse-web-1'], capture_output=True, text=True, timeout=5, check=True)
    environment = dict(line.split('=', 1) for line in json.loads(configured.stdout) if '=' in line)
    email = environment['LANGFUSE_INIT_USER_EMAIL']
    password = environment['LANGFUSE_INIT_USER_PASSWORD']
    if not email or not password:
        raise ValueError('missing configured account')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    cookies = {}
    def request(path, fields=None):
        global stage, status
        stage = path
        body = urllib.parse.urlencode(fields).encode() if fields is not None else None
        req = urllib.request.Request('http://127.0.0.1:3100' + path, data=body,
            headers={'Content-Type': 'application/x-www-form-urlencoded'})
        with opener.open(req, timeout=4) as response:
            status = response.status
            for raw in response.headers.get_all('Set-Cookie', []):
                parsed = SimpleCookie()
                parsed.load(raw)
                for name in parsed:
                    if name.startswith(('next-auth.', '__Secure-next-auth.', '__Host-next-auth.')):
                        cookies[name] = raw
            return json.load(response)
    csrf = request('/api/auth/csrf')['csrfToken']
    login = request('/api/auth/callback/credentials', {'email': email, 'password': password,
        'csrfToken': csrf, 'callbackUrl': 'http://localhost:3100/project/default', 'json': 'true'})
    if 'error' in urllib.parse.parse_qs(urllib.parse.urlsplit(login.get('url', '')).query):
        raise ValueError('native sign-in rejected')
    session = request('/api/auth/session')
    if session.get('user', {}).get('email') != email or not any('.session-token' in key for key in cookies):
        raise ValueError('unexpected native account')
    print(json.dumps({'cookies': list(cookies.values())}))
except Exception as error:
    print(json.dumps({'error': 'native_sign_in_failed', 'stage': stage,
                      'status': error.code if isinstance(error, urllib.error.HTTPError) else status}))
    raise SystemExit(1)
'''



def connect_local_langfuse() -> list[str]:
    """Authenticate normally using existing local bootstrap credentials, never reset them."""
    import subprocess
    try:
        result = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', 'calclaw-rig',
             'python3 -'],
            input=LANGFUSE_CONNECT_SCRIPT, text=True, capture_output=True, timeout=20, check=False)
        if result.returncode or len(result.stdout) > 24_000:
            raise ValueError('native sign-in failed')
        cookies = json.loads(result.stdout)['cookies']
        if not isinstance(cookies, list) or not cookies or any(not isinstance(c, str) for c in cookies):
            raise ValueError('invalid native session')
        from http.cookies import SimpleCookie
        names = []
        for raw in cookies:
            parsed = SimpleCookie()
            parsed.load(raw)
            if not parsed or any(not NATIVE_COOKIE.fullmatch(k) for k in parsed) or '\r' in raw or '\n' in raw:
                raise ValueError('invalid native cookies')
            names.extend(parsed)
        if not any('.session-token' in name for name in names):
            raise ValueError('no native session')
        return cookies
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        # Never include subprocess stdout/stderr or native error bodies in an error.
        raise HTTPException(503, 'Local Langfuse sign-in is unavailable. Sign in through its native page.') from None


@router.post('/api/attempts/native/langfuse/connect')
async def connect_langfuse(request: Request, principal: Authenticated):
    from fastapi.responses import JSONResponse
    from phaseeval.api.user_session import configured_sessions
    from starlette.concurrency import run_in_threadpool
    owner(principal)
    sessions = configured_sessions(request)
    if sessions is None or sessions.resolve(request.cookies.get(sessions.cookie_name)) is None:
        raise HTTPException(403, 'Local Langfuse connection requires the launcher browser session')
    sessions.check_request(request)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 64:
            raise HTTPException(422, 'Local Langfuse connection takes no account or target fields')
    if bytes(body).strip() not in {b'', b'{}'}:
        raise HTTPException(422, 'Local Langfuse connection takes no account or target fields')
    socket_path('langfuse')
    cookies = await run_in_threadpool(connect_local_langfuse)
    response = JSONResponse({'connected': True, 'url': '/project/default'}, headers={'Cache-Control': 'no-store'})
    set_native_cookies(response, cookies, f'phaseeval_langfuse_{request.url.port}_')
    return response
