"""Local development browser sign-in: one HttpOnly cookie per launcher port, shared by every tab.

Only the launcher turns this on (`app.state.user_sessions`). A server without it, such as a shared
deployment, ignores the cookie and keeps bearer authentication unchanged.

- The launcher can sign in a new local browser automatically through a same-origin session
  check. Other servers keep this disabled. No request field names a principal or a role.
- The cookie holds a random opaque id. The server keeps only its SHA-256, the configured owner,
  the configured owner-rater delegate and an absolute expiry, in a 0600 file in the launcher's
  state dir, so a session survives a server restart. Sign out revokes the presenting browser
  and unconfirmed automatic sign-ins. Automatic local sign-in retains the browser identity
  for a year while authorization expires after 24 hours. Guarded same-origin native requests renew a known
  identity. A new browser signs in through the launcher session check.
- Every cookie-authenticated request must come from a loopback client, name this server's exact
  Host, carry no foreign Origin and no cross-origin Sec-Fetch-Site. A write must carry this
  server's exact Origin. With SameSite=Strict that is the CSRF check: another local app on a
  different port is same-site, so SameSite alone does not stop it.
- The session principal is the configured admin owner. `X-PhaseEval-Mode: review` selects the
  configured owner-rater instead, for the blind review page only. The delegate must hold
  label-mode roles only, so it never reaches owner or reference routes.
- A reviewer-only launcher (`reviewer_only`) signs in one configured independent reviewer: a user
  principal with the `rater` role and no owner or owner-rater role. Its owner and delegate ids are
  that reviewer, so every cookie request, with or without `X-PhaseEval-Mode: review`, is the
  reviewer. Another mode value is refused. It never reaches the owner. Sign out keeps the browser
  signed out; only the reviewer's explicit Sign in (a same-origin POST to REVIEWER_SIGN_IN_PATH)
  replaces it, and only with that reviewer.
- While sessions are on, a browser request (any Origin or Sec-Fetch-* header) without the cookie
  is refused, so a stale bearer kept by an old tab cannot outlive sign out. Tools that send no
  browser headers keep using their bearer tokens.

Production uses individual email/password accounts. That needs an account store, password
hashing, verified recovery and a mail provider, none of which is configured, so it is not built
here and this module never serves it.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .auth import LABEL_MODE_ROLES, AuthenticationError, Principal, PrincipalAuthenticator, PrincipalType

SESSION_TTL = 24 * 3600.0  # authorization lifetime, in seconds
LOCAL_IDENTITY_TTL = 365 * 24 * 3600  # automatic local sign-in survives browser sleep
MAX_SESSIONS = 8  # browsers signed in at once; the oldest is dropped beyond this
SCHEMA = "phaseeval-user-sessions.v1"
SIGNED_OUT = "signed-out"
SESSION_PATH = "/api/launcher/user-session"
LOGOUT_PATH = "/api/launcher/logout"
REVIEWER_SIGN_IN_PATH = "/api/launcher/reviewer-sign-in"  # a reviewer-only launcher's explicit sign-in after sign out
MODE_HEADER = "x-phaseeval-mode"
REVIEW_MODE = "review"
LOOPBACK = frozenset({"127.0.0.1", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD"})
# The pages a sign-in may land on. Anything else, including any URL with a scheme or host, is refused.
NEXT_PAGES = frozenset({"/workbench", "/gixrd", "/gixrd/calibration", "/data-review", "/scorecard", "/dashboard"})
NO_STORE = {"Cache-Control": "no-store"}


class SessionRefused(AuthenticationError):
    """A browser request that the user session does not authenticate."""


@dataclass(frozen=True)
class SessionRecord:
    id_sha256: str
    principal_id: str
    review_principal_id: str
    created_at: float
    expires_at: float
    revoked: bool = False
    pending: bool = False


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class UserSessions:
    """The signed-in browsers of one launcher port. `path` None keeps them in memory only."""

    def __init__(
        self,
        path: Path | None,
        *,
        host: str,
        port: int,
        owner_id: str,
        review_id: str,
        display_name: str,
        auto_sign_in: bool = False,
        reviewer_only: bool = False,
        ttl: float = SESSION_TTL,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if reviewer_only and owner_id != review_id:
            raise ValueError("a reviewer-only launcher signs in one reviewer")
        self.path, self.host, self.port = path, host, port
        self.owner_id, self.review_id, self.display_name = owner_id, review_id, display_name
        self.auto_sign_in = auto_sign_in
        self.reviewer_only = reviewer_only
        self.ttl, self._clock = ttl, clock
        self._lock = threading.Lock()
        self._logout_generation = 0
        self._records = self._load()

    @property
    def cookie_name(self) -> str:
        # Cookies are shared across ports. Distinct names prevent accidental session collisions,
        # not access by another local server. This launcher assumes a trusted development machine.
        return f"phaseeval_session_{self.port}"

    @property
    def origin(self) -> str:
        return f"http://{self.host}:{self.port}"

    def user(self) -> dict[str, str]:
        return {"id": self.owner_id, "display_name": self.display_name}

    # --- the records ---------------------------------------------------------------------------

    def _load(self) -> dict[str, SessionRecord]:
        """Fail closed: a missing, unreadable, foreign or loosely permitted file holds no session."""
        if self.path is None:
            return {}
        try:
            info = self.path.stat()
            if not stat.S_ISREG(info.st_mode):
                return {}
            if os.name != "nt" and (info.st_mode & 0o077 or info.st_uid != os.getuid()):
                return {}
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if payload.get("schema_version") != SCHEMA or payload.get("port") != self.port:
                return {}
            records = [SessionRecord(**row) for row in payload["sessions"]]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return {}
        now = self._clock()
        return {
            r.id_sha256: r
            for r in records
            if (self.auto_sign_in or r.expires_at > now) and r.principal_id == self.owner_id and r.review_principal_id == self.review_id
        }

    def _save(self) -> None:
        if self.path is None:
            return
        data = json.dumps(
            {"schema_version": SCHEMA, "port": self.port, "sessions": [asdict(r) for r in self._records.values()]},
            indent=2,
        )
        staging = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}")
        fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data + "\n")
        os.replace(staging, self.path)

    @property
    def logout_generation(self) -> int:
        with self._lock:
            return self._logout_generation

    def create(self, replacing: str | None = None, *, automatic: bool = False,
               logout_generation: int | None = None) -> str | None:
        """A new session's raw id, for the cookie only. `replacing`, this browser's old cookie,
        is revoked, so signing in again leaves one session per browser."""
        raw = secrets.token_urlsafe(32)
        with self._lock:
            # ponytail: Eight records cannot retain every revoked identity. Unknown cookies
            # need the launcher nonce; automatic recovery would need a durable identity store.
            if automatic and (logout_generation != self._logout_generation or replacing is not None):
                return None
            now = self._clock()
            self._records = {h: r for h, r in self._records.items() if self.auto_sign_in or r.expires_at > now}
            if replacing:
                self._records.pop(_digest(replacing), None)
            record = SessionRecord(_digest(raw), self.owner_id, self.review_id, now, now + self.ttl,
                                   pending=automatic)
            self._records[record.id_sha256] = record
            while len(self._records) > MAX_SESSIONS:
                oldest = min(self._records.values(), key=lambda r: r.created_at)
                del self._records[oldest.id_sha256]
            self._save()
        return raw

    def resolve(self, raw: str | None, *, presented: bool = False) -> SessionRecord | None:
        if not raw or len(raw) > 128:
            return None
        with self._lock:
            record = self._records.get(_digest(raw))
            if record is None or record.revoked:
                return None
            if record.expires_at <= self._clock():
                if not self.auto_sign_in:
                    del self._records[record.id_sha256]
                    self._save()
                return None
            if presented and record.pending:
                record = replace(record, pending=False)
                self._records[record.id_sha256] = record
                self._save()
            return record

    def renew_local(self, raw: str | None) -> str | None:
        """Renew a known local identity in place so concurrent native requests share it."""
        if not self.auto_sign_in or not raw or len(raw) > 128:
            return None
        with self._lock:
            record = self._records.get(_digest(raw))
            if record is None or record.revoked:
                return None
            if record.expires_at <= self._clock():
                self._records[record.id_sha256] = replace(record, expires_at=self._clock() + self.ttl)
                self._save()
            return raw

    def revoke(self, raw: str | None) -> bool:
        with self._lock:
            # A logout also cancels creation and cookies not yet presented by a browser.
            self._logout_generation += 1
            record = self._records.get(_digest(raw)) if raw else None
            revoked = [r for r in self._records.values() if r.pending or r == record]
            for r in revoked:
                self._records[r.id_sha256] = replace(r, revoked=True, pending=False)
            if revoked:
                self._save()
            return record is not None

    # --- the cookie and the request guards -----------------------------------------------------

    def set_cookie(self, response: Response, raw: str) -> None:
        record = self.resolve(raw)
        if record is None:
            return
        response.set_cookie(
            self.cookie_name,
            raw,
            max_age=LOCAL_IDENTITY_TTL if self.auto_sign_in else max(0, int(record.expires_at - self._clock())),
            path="/",
            httponly=True,
            samesite="strict",
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(self.cookie_name, path="/", httponly=True, samesite="strict")

    def check_request(self, request: Request) -> None:
        """Exact loopback client, Host and Origin. Writes need this origin explicitly."""
        client = request.client.host if request.client else ""
        if client not in LOOPBACK:
            raise SessionRefused("browser sign-in answers this computer only")
        if request.headers.get("host") != f"{self.host}:{self.port}":
            raise SessionRefused("browser sign-in needs this server's own address")
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site")
        if request.method in SAFE_METHODS:
            allowed_sites: tuple[str, ...] = ("same-origin", "none")
            origin_ok = origin is None or origin == self.origin
        else:
            allowed_sites = ("same-origin",)
            origin_ok = origin == self.origin
        if not origin_ok or (site is not None and site not in allowed_sites):
            raise SessionRefused("cross-origin request refused")


def configured_sessions(request: Request) -> UserSessions | None:
    sessions = getattr(request.app.state, "user_sessions", None)
    return sessions if isinstance(sessions, UserSessions) else None


def _from_browser(request: Request) -> bool:
    headers = request.headers
    return "origin" in headers or "sec-fetch-site" in headers or "sec-fetch-mode" in headers


def _owner(authenticator: PrincipalAuthenticator, principal_id: str) -> Principal:
    principal = authenticator.principal_by_id(principal_id)
    if principal.principal_type is not PrincipalType.USER or "owner" not in principal.roles or principal.roles & LABEL_MODE_ROLES:
        raise SessionRefused("the configured session owner is not an admin owner")
    return principal


def _reviewer(authenticator: PrincipalAuthenticator, principal_id: str) -> Principal:
    principal = authenticator.principal_by_id(principal_id)
    if principal.principal_type is not PrincipalType.USER or not principal.roles or not principal.roles <= LABEL_MODE_ROLES:
        raise SessionRefused("the configured review delegate is not a label-mode reviewer")
    return principal


def independent_reviewer(authenticator: PrincipalAuthenticator, principal_id: str) -> Principal:
    """The configured principal of a reviewer-only launcher: a user with the rater role and no owner role."""
    principal = authenticator.principal_by_id(principal_id)
    if principal.principal_type is not PrincipalType.USER or "rater" not in principal.roles or principal.roles & {"owner", "owner_rater"}:
        raise SessionRefused("the configured reviewer is not an independent rater")
    return principal


def authenticate_user_session(request: Request, authenticator: PrincipalAuthenticator) -> Principal | None:
    """The browser session's principal, or None when the caller should use its bearer token.

    None: sessions are off on this server, or a tool (no browser headers) sent no cookie.
    Raises AuthenticationError (SessionRefused): a browser request without a live cookie, a
    cookie on a request that fails the origin guards, or an unknown X-PhaseEval-Mode. A refused
    cookie never falls back to a bearer token."""
    sessions = configured_sessions(request)
    if sessions is None:
        return None
    raw = request.cookies.get(sessions.cookie_name)
    if raw is None:
        if _from_browser(request):
            raise SessionRefused("signed out: sign in from the PhaseEval launcher")
        return None
    sessions.check_request(request)
    record = sessions.resolve(raw, presented=True)
    if record is None:
        raise SessionRefused("this sign-in has ended: sign in from the PhaseEval launcher")
    mode = request.headers.get(MODE_HEADER)
    if sessions.reviewer_only:
        if mode not in (None, REVIEW_MODE):
            raise SessionRefused("unknown X-PhaseEval-Mode")
        return independent_reviewer(authenticator, record.principal_id)
    if mode is None:
        return _owner(authenticator, record.principal_id)
    if mode == REVIEW_MODE:
        return _reviewer(authenticator, record.review_principal_id)
    raise SessionRefused("unknown X-PhaseEval-Mode")


def automatic_session(request: Request, sessions: UserSessions, *, create: bool,
                      logout_generation: int | None = None) -> str | None:
    """Use the launcher's guarded automatic sign-in policy, optionally for a new browser."""
    sessions.check_request(request)
    raw = request.cookies.get(sessions.cookie_name)
    if not sessions.auto_sign_in or raw == SIGNED_OUT or request.headers.get("sec-fetch-site") != "same-origin":
        return None
    return sessions.renew_local(raw) or (sessions.create(
        replacing=raw, automatic=True, logout_generation=logout_generation) if create else None)


def safe_next(value: str | None) -> str | None:
    """A local page path with its query, or None. Never a scheme, host, backslash or other page."""
    if not value or len(value) > 2048 or not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value or any(ord(c) < 0x21 or ord(c) == 0x7F for c in value):
        return None
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or parts.path not in NEXT_PAGES:
        return None
    return urlunsplit(("", "", parts.path, parts.query, ""))


def router(sessions: UserSessions) -> APIRouter:
    """GET the signed-in user (no credential in the answer) and POST sign out."""
    routes = APIRouter(include_in_schema=False)

    def guarded(request: Request) -> None:
        try:
            sessions.check_request(request)
        except SessionRefused as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @routes.get(SESSION_PATH)
    def current_user(request: Request) -> JSONResponse:
        logout_generation = sessions.logout_generation
        guarded(request)
        raw = request.cookies.get(sessions.cookie_name)
        record = sessions.resolve(raw, presented=True)
        created = (sessions.auto_sign_in and record is None and raw != SIGNED_OUT
                   and request.headers.get('sec-fetch-site') == 'same-origin')
        if created:
            raw = automatic_session(request, sessions, create=True, logout_generation=logout_generation)
            record = sessions.resolve(raw, presented=raw == request.cookies.get(sessions.cookie_name))
        if record is None:
            response = JSONResponse({"detail": "signed out", "sign_in": "reviewer" if sessions.reviewer_only else "launcher"},
                                    status_code=401, headers=NO_STORE)
            if not sessions.auto_sign_in:
                sessions.clear_cookie(response)
            return response
        expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.expires_at))
        response = JSONResponse({"user": sessions.user(), "expires_at": expires}, headers=NO_STORE)
        if created and raw != request.cookies.get(sessions.cookie_name):
            sessions.set_cookie(response, raw)
        return response

    @routes.post(REVIEWER_SIGN_IN_PATH)
    def reviewer_sign_in(request: Request) -> JSONResponse:
        """The reviewer's own Sign in button on a reviewer-only launcher. Same guards as every
        cookie write (loopback, exact Host and Origin). It signs in the configured reviewer only;
        the owner launcher answers 404, so this never creates an owner session."""
        if not sessions.reviewer_only:
            raise HTTPException(status_code=404, detail="not a reviewer-only launcher")
        guarded(request)
        if request.headers.get("sec-fetch-site") not in (None, "same-origin"):
            raise HTTPException(status_code=403, detail="cross-origin request refused")
        raw = sessions.create(replacing=request.cookies.get(sessions.cookie_name))
        response = JSONResponse({"user": sessions.user()}, headers=NO_STORE)
        sessions.set_cookie(response, raw)
        return response

    @routes.post(LOGOUT_PATH)
    def logout(request: Request) -> JSONResponse:
        guarded(request)
        sessions.revoke(request.cookies.get(sessions.cookie_name))
        response = JSONResponse({"signed_out": True}, headers=NO_STORE)
        if sessions.auto_sign_in:
            # A shared cookie preserves explicit sign out across tabs and server restarts.
            # The launcher nonce exchange replaces it when the user signs in again.
            response.set_cookie(sessions.cookie_name, SIGNED_OUT, max_age=LOCAL_IDENTITY_TTL,
                                path='/', httponly=True, samesite='strict')
        else:
            sessions.clear_cookie(response)
        return response

    return routes
