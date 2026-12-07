"""Supabase JWT authentication for the gateway.

Mirrors ``finance_model/security/supabase_jwt.py``: verify the caller's Supabase
access token by calling ``GET {SUPABASE_URL}/auth/v1/user`` with the bearer token and
the anon ``apikey`` header, caching the result on ``sha256(token)`` with a short TTL.

Failure semantics (deliberate):
* invalid / expired / missing token  -> 401 Unauthenticated
* Supabase (GoTrue) outage/timeout    -> 503 UpstreamUnavailable (NEVER 401; an
  identity-provider outage must not look like a logout to the dashboard)

Authorization is per-account: a verified principal may be further restricted to a set
of accounts via the ``cengine_accounts`` app_metadata claim (if absent, all configured
accounts are allowed — tighten in production via Supabase user metadata).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from threading import RLock
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool

from .config import GatewaySettings


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: str
    email: Optional[str]
    is_anonymous: bool
    allowed_accounts: Optional[frozenset[str]]  # None => all configured accounts

    def may_access(self, account_id: str) -> bool:
        return self.allowed_accounts is None or account_id in self.allowed_accounts


DEV_ANON_PRINCIPAL = Principal(
    user_id="dev-anon", email=None, is_anonymous=True, allowed_accounts=None
)


class _TokenVerifier:
    def __init__(self, settings: GatewaySettings) -> None:
        self._settings = settings
        self._lock = RLock()
        self._cache: dict[str, tuple[float, Principal]] = {}

    def _cache_key(self, token: str) -> str:
        import hashlib

        return hashlib.sha256(token.encode()).hexdigest()

    def verify(self, token: str) -> Principal:
        if not token:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
        key = self._cache_key(token)
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached[0] > now:
                return cached[1]

        principal = self._verify_remote(token)
        with self._lock:
            self._cache[key] = (now + self._settings.token_cache_ttl_s, principal)
        return principal

    def _verify_remote(self, token: str) -> Principal:
        url = self._settings.supabase_url.rstrip("/") + "/auth/v1/user"
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "apikey": self._settings.supabase_anon_key,
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token")
            # Any other HTTP status from GoTrue is an upstream problem, not a logout.
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "identity provider unavailable"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "identity provider unavailable"
            ) from exc

        user_id = body.get("id") or ""
        if not user_id:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token did not resolve to a user")
        app_meta = body.get("app_metadata") or {}
        raw_accounts = app_meta.get("cengine_accounts")
        allowed = (
            frozenset(str(a).strip() for a in raw_accounts if str(a).strip())
            if isinstance(raw_accounts, (list, tuple)) and raw_accounts
            else None
        )
        return Principal(
            user_id=str(user_id),
            email=body.get("email"),
            is_anonymous=bool(body.get("is_anonymous", False)),
            allowed_accounts=allowed,
        )


def build_auth_dependency(settings: GatewaySettings):
    """Return an async FastAPI dependency yielding the authenticated :class:`Principal`."""
    verifier = _TokenVerifier(settings)

    async def current_principal(
        authorization: Optional[str] = Header(default=None),
    ) -> Principal:
        if settings.dev_allow_anon:
            return DEV_ANON_PRINCIPAL
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
        token = authorization.split(" ", 1)[1].strip()
        return await run_in_threadpool(verifier.verify, token)

    return current_principal


def require_account_access(request: Request, principal: Principal, account_id: str) -> None:
    """Authorize ``principal`` for ``account_id`` or raise 403."""
    if not principal.may_access(account_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"not authorized for account {account_id!r}"
        )
