"""Supabase JWT authentication + fail-closed authorization for the gateway.

Verifies the caller's Supabase access token by calling ``GET {SUPABASE_URL}/auth/v1/user``
with the bearer token and the anon ``apikey`` header, then derives a fail-closed
:class:`Principal`:

* account scope comes ONLY from the ``cengine_accounts`` app_metadata claim (a missing,
  empty, or malformed claim yields NO accounts — never "all"); the owner allowlist
  (``CENGINE_GATEWAY_OWNER_EMAILS``) grants all configured accounts.
* permission tiers (read / paper-order / live-order / admin) come from the
  ``cengine_permissions`` claim; an explicitly-scoped account implies READ.
* anonymous Supabase identities are rejected in production.

Token verifications are cached on ``sha256(token)`` but NEVER beyond the token's own
``exp`` (and never beyond the configured max TTL), so a cache hit can neither outlive a
token nor retain revoked permissions past the policy window. An expired token is
rejected without an upstream call.

Failure semantics (deliberate):
* invalid / expired / missing / anonymous token -> 401 Unauthenticated
* Supabase (GoTrue) outage/timeout               -> 503 UpstreamUnavailable (NEVER 401;
  an identity-provider outage must not look like a logout to the dashboard)
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from threading import RLock
from typing import Callable, Optional

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool

from .config import GatewaySettings
from .permissions import Permission, parse_permissions


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: str
    email: Optional[str]
    is_anonymous: bool
    # Explicit account scope — EMPTY means no access (fail-closed; never "all").
    allowed_accounts: frozenset[str] = field(default_factory=frozenset)
    permissions: frozenset[Permission] = field(default_factory=frozenset)
    token_exp: Optional[int] = None  # unix seconds; None if unknown

    def may_access(self, account_id: str) -> bool:
        """True iff the account is within the principal's explicit scope."""
        return account_id in self.allowed_accounts

    def may_read(self, account_id: str) -> bool:
        return self.may_access(account_id) and Permission.READ in self.permissions

    def may_submit_order(self, account_id: str, *, is_live: bool) -> bool:
        if not self.may_access(account_id):
            return False
        need = Permission.LIVE_ORDER if is_live else Permission.PAPER_ORDER
        return need in self.permissions

    @property
    def is_admin(self) -> bool:
        return Permission.ADMIN in self.permissions


def dev_anon_principal(settings: GatewaySettings) -> Principal:
    """Full-access principal for LOCAL dev-anon only (reachable only on a loopback bind
    with CENGINE_GATEWAY_DEV_ALLOW_ANON=true)."""
    return Principal(
        user_id="dev-anon",
        email=None,
        is_anonymous=True,
        allowed_accounts=frozenset(settings.accounts),
        permissions=frozenset(Permission),
        token_exp=None,
    )


def _b64url_json(segment: str) -> dict:
    pad = "=" * (-len(segment) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(segment + pad).decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _token_exp(token: str) -> Optional[int]:
    """Best-effort read of the JWT ``exp`` (unverified — signature is checked by GoTrue)."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload = _b64url_json(parts[1])
    exp = payload.get("exp")
    return int(exp) if isinstance(exp, (int, float)) else None


class _TokenVerifier:
    def __init__(
        self,
        settings: GatewaySettings,
        fetch_user: Optional[Callable[[str], dict]] = None,
        now: Optional[Callable[[], float]] = None,
    ) -> None:
        self._settings = settings
        self._lock = RLock()
        self._cache: dict[str, tuple[float, Principal]] = {}
        self._fetch_user = fetch_user or self._fetch_user_remote
        self._now = now or time.time

    def _cache_key(self, token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def verify(self, token: str) -> Principal:
        if not token:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")

        now = self._now()
        exp = _token_exp(token)
        if exp is not None and exp <= now:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token expired")

        key = self._cache_key(token)
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached[0] > now:
                return cached[1]

        principal = self._build_principal(token, exp)

        # Cache no longer than the configured TTL AND never past the token's exp.
        expiry = now + self._settings.token_cache_ttl_s
        if exp is not None:
            expiry = min(expiry, float(exp))
        if expiry > now:
            with self._lock:
                self._cache[key] = (expiry, principal)
        return principal

    def _fetch_user_one(self, url: str, anon_key: str, token: str) -> dict:
        """Call one project's /auth/v1/user. 200 -> user body; raises HTTPError(401/403)
        when the token is not this project's; raises URLError/OSError/TimeoutError on outage."""
        req = urllib.request.Request(
            url.rstrip("/") + "/auth/v1/user",
            headers={
                "Authorization": f"Bearer {token}",
                "apikey": anon_key,
                "Accept": "application/json",
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _fetch_user_remote(self, token: str) -> dict:
        outage: Optional[Exception] = None
        for url, anon_key in self._settings.identity_projects:
            try:
                return self._fetch_user_one(url, anon_key, token)
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    continue  # not this project's token — try the next
                outage = exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                outage = exc
        if outage is not None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "identity provider unavailable"
            ) from outage
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token")

    def _build_principal(self, token: str, exp: Optional[int]) -> Principal:
        body = self._fetch_user(token)
        user_id = body.get("id") or ""
        if not user_id:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token did not resolve to a user")

        email = body.get("email")
        is_anonymous = bool(body.get("is_anonymous", False))
        app_meta = body.get("app_metadata") or {}

        owner = bool(email) and email.strip().lower() in self._settings.owner_emails
        if owner:
            allowed = frozenset(self._settings.accounts)
            perms = frozenset({Permission.READ, Permission.ADMIN})
        else:
            raw_accounts = app_meta.get("cengine_accounts")
            allowed = (
                frozenset(str(a).strip() for a in raw_accounts if str(a).strip())
                if isinstance(raw_accounts, (list, tuple)) and raw_accounts
                else frozenset()
            )
            # An explicitly-scoped account implies READ; writes/admin are explicit.
            perms = parse_permissions(app_meta.get("cengine_permissions"))
            if allowed:
                perms = perms | {Permission.READ}

        return Principal(
            user_id=str(user_id),
            email=email,
            is_anonymous=is_anonymous,
            allowed_accounts=allowed,
            permissions=perms,
            token_exp=exp,
        )


def build_auth_dependency(settings: GatewaySettings, verifier: Optional["_TokenVerifier"] = None):
    """Return an async FastAPI dependency yielding the authenticated :class:`Principal`.

    Rejects anonymous Supabase identities in production (dev-anon is loopback-only).
    """
    verifier = verifier or _TokenVerifier(settings)

    async def current_principal(
        authorization: Optional[str] = Header(default=None),
    ) -> Principal:
        if settings.dev_allow_anon:
            return dev_anon_principal(settings)
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
        token = authorization.split(" ", 1)[1].strip()
        principal = await run_in_threadpool(verifier.verify, token)
        if principal.is_anonymous:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "anonymous identities are not permitted")
        return principal

    return current_principal


def require_account_access(request: Request, principal: Principal, account_id: str) -> None:
    """Authorize ``principal`` to READ ``account_id`` or raise 403 (fail-closed)."""
    if not principal.may_read(account_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"not authorized for account {account_id!r}"
        )
