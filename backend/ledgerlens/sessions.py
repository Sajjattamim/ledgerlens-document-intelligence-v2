"""Existing-account browser sessions; raw bearer secrets never enter the database or logs."""

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, insert, or_, select, text, update
from starlette.responses import JSONResponse, RedirectResponse

from .accounts import account_version, verify_version
from .db import browser_sessions as sessions

COOKIE = "__Host-ledgerlens_session"
TTL = 8 * 3600
IDLE = 30 * 60
MAX_SESSIONS_PER_ACCOUNT = 8
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
SAFE = {"GET", "HEAD", "OPTIONS"}
PRIVATE = {
    "Cache-Control": "private, no-store",
    "Vary": "Cookie, Authorization",
    "X-Content-Type-Options": "nosniff",
}


def unauthorized():
    # Do not issue a Basic challenge to browsers. Explicit API clients may still send Basic auth.
    return HTTPException(401, "Authentication required.", headers=PRIVATE)


def digest(token):
    return hashlib.sha256(b"LedgerLens/session/v1\x00" + token.encode("ascii")).hexdigest()


def csrf(token):
    return hmac.new(token.encode("ascii"), b"LedgerLens/csrf/v1", hashlib.sha256).hexdigest()


def session_token(request):
    candidate = request.cookies.get(COOKIE, "")
    return candidate if isinstance(candidate, str) and TOKEN.fullmatch(candidate) else None


def require_origin(request):
    source = request.headers.get("origin", "")
    expected = os.getenv("LEDGERLENS_ORIGIN") or str(request.base_url).rstrip("/")
    if (
        not source
        or source != expected.rstrip("/")
        or source == "null"
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "Use this workspace’s own sign-in page.", headers=PRIVATE)


def require_csrf(request, token):
    require_origin(request)
    supplied = request.headers.get("x-csrf-token", "")
    if not supplied.isascii() or not hmac.compare_digest(csrf(token), supplied):
        raise HTTPException(403, "The session safety check failed. Refresh and try again.", headers=PRIVATE)


def return_path(uri):
    if not uri or len(uri) > 1024 or not uri.startswith("/") or any(ord(c) < 32 or c in "\\#" for c in uri):
        return "/dashboard"
    parts = urlsplit(uri) if not uri.startswith("//") else None
    if not parts or parts.netloc or parts.scheme:
        return "/dashboard"
    if parts.path not in (
        "/dashboard",
        "/review",
        "/search",
        "/reconciliation",
        "/evaluation",
        "/evaluation/training",
        "/integrations",
    ) and not re.fullmatch(r"/documents/[A-Za-z0-9_-]{1,64}", parts.path):
        return "/dashboard"
    return uri


class Attempts:
    """Bound per-process password work before scrypt, including concurrent requests."""

    def __init__(self):
        self.lock = threading.Lock()
        self.buckets = {}
        self.slots = threading.BoundedSemaphore(4)

    def authenticate(self, cfg, request, username, password):
        now = time.monotonic()
        address = request.client.host if request.client else "unknown"
        pair = ("user", address, hashlib.sha256(username.encode("utf-8", errors="replace")).digest())
        policies = [(pair, 8), (("address", address), 60), (("all",), 300)]
        limited = HTTPException(
            429, "Too many sign-in attempts. Try again later.", headers={**PRIVATE, "Retry-After": "300"}
        )
        with self.lock:
            for key in list(self.buckets):
                q = self.buckets[key]
                while q and now - q[0] >= 300:
                    q.popleft()
                if not q:
                    del self.buckets[key]
            if len(self.buckets) > 4096 or any(len(self.buckets.get(k, ())) >= n for k, n in policies):
                raise limited
            if not self.slots.acquire(blocking=False):
                raise limited
            for k, _ in policies:
                self.buckets.setdefault(k, deque()).append(now)
        try:
            version = verify_version(cfg.users, username, password)
        finally:
            self.slots.release()
        if version:
            with self.lock:
                for k, _ in policies:
                    bucket = self.buckets.get(k)
                    if bucket and now in bucket:
                        bucket.remove(now)
        return version


class BrowserAuth:
    def __init__(self, cfg, db):
        self.cfg = cfg
        self.db = db
        self.attempts = Attempts()

    def create_session(self, user, version, old_token):
        token = secrets.token_urlsafe(32)
        with self.db.begin() as c:
            # No account row to lock: accounts live outside the database. Serialize the
            # whole prune-and-issue transaction, including the first login to an account.
            if c.dialect.name == "postgresql":
                c.execute(
                    text(
                        "SELECT pg_advisory_xact_lock(hashtext('LedgerLens/browser-session/issue'), hashtext(:user))"
                    ),
                    {"user": user},
                )
            elif c.dialect.name == "sqlite":
                c.exec_driver_sql("BEGIN IMMEDIATE")
            now = time.time()
            c.execute(
                delete(sessions).where(or_(sessions.c.expires_at <= now, sessions.c.last_seen <= now - IDLE))
            )
            if old_token:
                c.execute(delete(sessions).where(sessions.c.token_hash == digest(old_token)))
            # Reserve one place before issuing, even when timestamps tie.
            older = (
                select(sessions.c.token_hash)
                .where(sessions.c.username == user)
                .order_by(sessions.c.issued_at.desc(), sessions.c.token_hash.desc())
                .offset(MAX_SESSIONS_PER_ACCOUNT - 1)
            )
            c.execute(delete(sessions).where(sessions.c.token_hash.in_(older)))
            c.execute(
                insert(sessions).values(
                    token_hash=digest(token),
                    username=user,
                    account_version=version,
                    issued_at=now,
                    last_seen=now,
                    expires_at=now + TTL,
                )
            )
        return token

    def session_user(self, token, *, activity=False):
        if not token:
            return None
        key = digest(token)
        lookup = select(sessions).where(sessions.c.token_hash == key)
        with self.db.begin() as c:
            if activity:
                # Serialize only explicit touches with revocation and other touches. Check the
                # deadlines *after* any wait; a queued request must not revive an expired row.
                if c.dialect.name == "sqlite":
                    c.exec_driver_sql("BEGIN IMMEDIATE")
                lookup = lookup.with_for_update()
            row = c.execute(lookup).mappings().first()
            if not row:
                return None
            version = account_version(self.cfg.users, row["username"])
            now = time.time()
            if (
                row["expires_at"] <= now
                or row["last_seen"] <= now - IDLE
                or not version
                or not hmac.compare_digest(row["account_version"], version)
            ):
                # A passive reader may have seen the old idle deadline during a valid touch.
                c.execute(
                    delete(sessions).where(
                        sessions.c.token_hash == key, sessions.c.last_seen == row["last_seen"]
                    )
                )
                return None
            if activity and now - row["last_seen"] >= 60:
                c.execute(update(sessions).where(sessions.c.token_hash == key).values(last_seen=now))
            return row["username"]

    def actor(self, request: Request):
        raw = request.headers.get("authorization", "")
        if raw.lower().startswith("bearer "):
            if COOKIE in request.cookies:
                raise HTTPException(403, "Choose one authentication method.", headers=PRIVATE)
            from .integrations import machine_actor

            return machine_actor(request, self.db, self.cfg, raw[7:])
        if COOKIE in request.cookies:
            token = session_token(request)
            user = self.session_user(token)
            if not user:
                raise unauthorized()
            if request.method not in SAFE:
                require_csrf(request, token)
            request.state.csrf = csrf(token)
            return user
        if not raw.lower().startswith("basic ") or len(raw) > 2048:
            raise unauthorized()
        try:
            user, password = base64.b64decode(raw[6:], validate=True).decode("utf-8").split(":", 1)
        except (UnicodeError, ValueError, binascii.Error):
            raise unauthorized() from None
        if not self.attempts.authenticate(self.cfg, request, user, password):
            raise unauthorized()
        return user

    def router(self):
        api = APIRouter(prefix="/api/v1/auth")

        @api.post(
            "/login",
            openapi_extra={
                "parameters": [
                    {
                        "name": "X-LedgerLens-Request",
                        "in": "header",
                        "required": True,
                        "schema": {"type": "string", "enum": ["browser"]},
                    }
                ],
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["username", "password"],
                                "properties": {
                                    "username": {"type": "string", "minLength": 1, "maxLength": 80},
                                    "password": {
                                        "type": "string",
                                        "format": "password",
                                        "minLength": 1,
                                        "maxLength": 256,
                                        "writeOnly": True,
                                    },
                                },
                            }
                        }
                    },
                },
            },
        )
        async def login(request: Request):
            require_origin(request)
            if request.headers.get("x-ledgerlens-request") != "browser":
                raise HTTPException(403, "Use the browser sign-in form.", headers=PRIVATE)
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                raise HTTPException(415, "Expected JSON.", headers=PRIVATE)
            body = bytearray()
            async for block in request.stream():
                if len(body) + len(block) > 8192:
                    raise HTTPException(413, "Sign-in request too large.", headers=PRIVATE)
                body.extend(block)
            try:
                values = json.loads(body)
                if not isinstance(values, dict) or set(values) != {"username", "password"}:
                    raise ValueError()
                user = values["username"]
                password = values["password"]
                if (
                    not isinstance(user, str)
                    or not isinstance(password, str)
                    or not 1 <= len(user) <= 80
                    or not 1 <= len(password) <= 256
                ):
                    raise ValueError()
            except (ValueError, UnicodeError, TypeError, RecursionError):
                raise HTTPException(400, "Invalid sign-in request.", headers=PRIVATE) from None
            version = await run_in_threadpool(self.attempts.authenticate, self.cfg, request, user, password)
            if not version:
                raise HTTPException(401, "Invalid username or password.", headers=PRIVATE)
            token = await run_in_threadpool(self.create_session, user, version, session_token(request))
            res = JSONResponse(
                {"user": user, "workspace": "LedgerLens", "csrf_token": csrf(token)}, headers=PRIVATE
            )
            res.set_cookie(COOKIE, token, max_age=TTL, path="/", secure=True, httponly=True, samesite="lax")
            return res

        @api.post("/activity", status_code=204, response_class=Response)
        def activity(request: Request):
            """Record reviewer input, not gateway checks, polling, or CSRF-token reads."""
            if "authorization" in request.headers:
                raise HTTPException(403, "Use a browser session to report activity.", headers=PRIVATE)
            token = session_token(request)
            if not token:
                raise unauthorized()
            require_csrf(request, token)
            if not self.session_user(token, activity=True):
                raise unauthorized()
            return Response(status_code=204, headers=PRIVATE)

        @api.post("/logout", status_code=204)
        def logout(request: Request):
            token = session_token(request)
            if not token:
                raise unauthorized()
            self.actor(request)
            with self.db.begin() as c:
                c.execute(delete(sessions).where(sessions.c.token_hash == digest(token)))
            r = Response(status_code=204, headers=PRIVATE)
            r.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
            return r

        @api.get("/gateway", include_in_schema=False)
        def gateway(request: Request):
            # Caddy overwrites this header. It controls only a safe relative redirect, never the auth decision.
            if self.session_user(session_token(request)):
                return Response(status_code=204, headers=PRIVATE)
            dest = return_path(request.headers.get("x-forwarded-uri", ""))
            return RedirectResponse("/login?next=" + quote(dest, safe="/"), status_code=303, headers=PRIVATE)

        return api
