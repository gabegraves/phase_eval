"""Connect existing GIWAXS routes to the rig through the local owner's session."""
from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import Response
from fastapi.routing import APIRoute

from phaseeval.api.routes.attempts import authenticate_principal, get_attempt_authenticator
from .data_review import owner
from .native_tracking import socket_path
from .store import _read_bytes

OWNER_FILE = 'PHASEEVAL_GIWAXS_OWNER_FILE'
SOCKET = 'PHASEEVAL_GIWAXS_SOCKET'
ORIGIN = 'http://127.0.0.1:18813'
MAX_BODY = 1_000_000
MAX_RESPONSE = 64_000_000
TIMEOUT_SECONDS = 500  # Runtime probe and native correction each have a 240-second limit.


def credential(principal) -> str:
    # ponytail: this local launcher maps one owner. Multiple production users need
    # separate upstream credentials bound to their individual account identities.
    path = Path(os.environ.get(OWNER_FILE, ''))
    try:
        info, directory = path.lstat(), path.parent.stat()
        if (not path.is_absolute() or not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid() or info.st_mode & 0o077
                or directory.st_uid != os.getuid() or directory.st_mode & 0o077):
            raise ValueError('unprotected credential')
        value = json.loads(_read_bytes(path, maximum=16384))
        if (set(value) != {'principal_id', 'token'} or value['principal_id'] != principal.principal_id
                or not isinstance(value['token'], str) or not value['token']
                or len(value['token']) > 8192 or any(c.isspace() for c in value['token'])):
            raise ValueError('credential identity differs')
        return value['token']
    except (OSError, ValueError, TypeError, KeyError):
        raise HTTPException(503, 'The GIWAXS owner connection is unavailable') from None


async def exchange(client, method, path, query=b'', body=b'', maximum=MAX_RESPONSE):
    url = httpx.URL(ORIGIN + path, query=query or None)
    async with client.stream(method, url, content=body) as response:
        if 300 <= response.status_code < 400:
            raise HTTPException(502, 'GIWAXS returned an unsupported redirect')
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > maximum:
                raise HTTPException(502, 'GIWAXS returned too much data')
        return response.status_code, bytes(data), response.headers


class GIWAXSRoute(APIRoute):
    """Only routes registered on the GIWAXS router can reach the upstream."""

    def get_route_handler(self):
        local = super().get_route_handler()

        async def route(request: Request):
            # Neither setting means the original local engine. Partial or broken
            # configuration must never silently substitute an empty local queue.
            if SOCKET not in os.environ and OWNER_FILE not in os.environ:
                return await local(request)
            principal = authenticate_principal(request.headers.get('authorization'),
                get_attempt_authenticator(request), request)
            owner(principal)
            if request.method not in {'GET', 'POST'}:
                raise HTTPException(405, 'Unsupported GIWAXS method')
            body = bytearray()
            try:
                async with asyncio.timeout(10):
                    async for chunk in request.stream():
                        body.extend(chunk)
                        if len(body) > MAX_BODY:
                            raise HTTPException(413, 'GIWAXS request is too large')
            except TimeoutError:
                raise HTTPException(408, 'GIWAXS request body timed out') from None
            transport = httpx.AsyncHTTPTransport(uds=socket_path('giwaxs'))
            headers = {'Authorization': 'Bearer ' + credential(principal), 'Content-Type': 'application/json'}
            try:
                async with asyncio.timeout(TIMEOUT_SECONDS), httpx.AsyncClient(transport=transport,
                        headers=headers, timeout=httpx.Timeout(490, connect=5, write=10, pool=5),
                        follow_redirects=False, trust_env=False) as client:
                    status, identity, _ = await exchange(client, 'GET', '/api/attempts/whoami', maximum=8192)
                    expected = {'principal_id': principal.principal_id,
                                'principal_type': principal.principal_type.value, 'roles': sorted(principal.roles)}
                    if status != 200 or json.loads(identity) != expected:
                        raise HTTPException(503, 'The GIWAXS connection does not match the signed-in owner')
                    client.cookies.clear()
                    status, content, upstream = await exchange(client, request.method, request.url.path,
                        request.scope['query_string'], bytes(body), maximum=MAX_RESPONSE)
            except (httpx.HTTPError, TimeoutError, ValueError):
                detail = ('The GIWAXS write could not be confirmed. Reload its history before retrying.'
                          if request.method == 'POST' else 'The GIWAXS connection is unavailable')
                raise HTTPException(503, detail) from None
            content_type = upstream.get('content-type', 'application/octet-stream')
            if content_type.split(';', 1)[0] not in {'application/json', 'application/octet-stream'}:
                raise HTTPException(502, 'GIWAXS returned an unsupported response')
            response_headers = {'Content-Type': content_type, 'Cache-Control': 'no-store',
                'Vary': 'Cookie, Authorization, X-PhaseEval-Mode', 'X-Content-Type-Options': 'nosniff'}
            for name in ('Content-Disposition', 'X-Evidence-SHA256'):
                if name in upstream:
                    response_headers[name] = upstream[name]
            if content_type.split(';', 1)[0] == 'application/octet-stream':
                response_headers.update({'Content-Disposition': 'attachment',
                    'Content-Security-Policy': "sandbox; default-src 'none'"})
            return Response(content, status_code=status, headers=response_headers)

        return route
