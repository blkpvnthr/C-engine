"""Gateway runtime settings, resolved once from the environment (fail-closed auth)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional, Sequence

from .accounts import VALID_ACCOUNTS


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _csv(value: Optional[str]) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


@dataclass(frozen=True, slots=True)
class GatewaySettings:
    """Immutable gateway configuration.

    Binds to localhost by default: production public exposure is an explicit,
    authorization-gated step (OCI security-list + TLS + reverse proxy). During
    development the dashboard reaches the gateway over the existing authorized SSH
    tunnel, so no public port is opened.
    """

    host: str = "127.0.0.1"
    port: int = 8793
    home: Path = Path("/opt/cengine")
    accounts: Sequence[str] = field(default_factory=lambda: list(VALID_ACCOUNTS))

    # Auth — Supabase JWT verification (mirrors finance_model/security/supabase_jwt.py).
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_url_2: str = ""        # optional 2nd identity project (GLACIAL)
    supabase_anon_key_2: str = ""
    dev_allow_anon: bool = False  # local-tunnel dev only; fatal to combine with public bind
    token_cache_ttl_s: float = 300.0
    # Verified users whose email is in this set get all configured accounts + READ/ADMIN.
    # Everyone else is fail-closed to their explicit cengine_accounts claim (or nothing).
    owner_emails: frozenset[str] = field(default_factory=frozenset)

    # CORS — locked to the dashboard origin(s). Empty => no CORS middleware (same-origin).
    allowed_origins: Sequence[str] = field(default_factory=list)

    # Safety rails.
    enable_order_submission: bool = False  # manual-order inbox enqueue; default OFF
    allow_live_order_submission: bool = False  # acct02/live manual orders; default OFF
    rate_limit_per_minute: int = 240
    journal_tail_max_lines: int = 2000
    log_history_max_lines: int = 5000

    @property
    def public_bind(self) -> bool:
        return self.host not in {"127.0.0.1", "localhost", "::1"}

    @property
    def identity_projects(self) -> tuple[tuple[str, str], ...]:
        """Ordered Supabase identity projects to verify tokens against (first match wins)."""
        out: list[tuple[str, str]] = []
        if self.supabase_url and self.supabase_anon_key:
            out.append((self.supabase_url, self.supabase_anon_key))
        if self.supabase_url_2 and self.supabase_anon_key_2:
            out.append((self.supabase_url_2, self.supabase_anon_key_2))
        return tuple(out)

    def validate(self) -> None:
        if self.dev_allow_anon and self.public_bind:
            raise RuntimeError(
                "refusing to start: CENGINE_GATEWAY_DEV_ALLOW_ANON=true with a public "
                f"bind host {self.host!r} would expose unauthenticated operational data"
            )
        if not self.dev_allow_anon and not (self.supabase_url and self.supabase_anon_key):
            raise RuntimeError(
                "refusing to start: Supabase auth not configured "
                "(set CENGINE_GATEWAY_SUPABASE_URL + CENGINE_GATEWAY_SUPABASE_ANON_KEY) "
                "and CENGINE_GATEWAY_DEV_ALLOW_ANON is not set"
            )


def load_settings(env: Optional[Mapping[str, str]] = None) -> GatewaySettings:
    env = os.environ if env is None else env
    accounts = _csv(env.get("CENGINE_GATEWAY_ACCOUNTS")) or list(VALID_ACCOUNTS)
    unknown = [a for a in accounts if a not in VALID_ACCOUNTS]
    if unknown:
        raise RuntimeError(f"CENGINE_GATEWAY_ACCOUNTS has unknown account(s): {unknown}")
    return GatewaySettings(
        host=env.get("CENGINE_GATEWAY_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=int(env.get("CENGINE_GATEWAY_PORT", "8793")),
        home=Path(env.get("CENGINE_HOME", "/opt/cengine")),
        accounts=accounts,
        supabase_url=env.get("CENGINE_GATEWAY_SUPABASE_URL", "").strip(),
        supabase_anon_key=env.get("CENGINE_GATEWAY_SUPABASE_ANON_KEY", "").strip(),
        supabase_url_2=env.get("CENGINE_GATEWAY_SUPABASE_URL_2", "").strip(),
        supabase_anon_key_2=env.get("CENGINE_GATEWAY_SUPABASE_ANON_KEY_2", "").strip(),
        dev_allow_anon=_truthy(env.get("CENGINE_GATEWAY_DEV_ALLOW_ANON")),
        token_cache_ttl_s=float(env.get("CENGINE_GATEWAY_TOKEN_TTL_S", "300")),
        allowed_origins=_csv(env.get("CENGINE_GATEWAY_ALLOWED_ORIGINS")),
        enable_order_submission=_truthy(env.get("CENGINE_GATEWAY_ENABLE_ORDER_SUBMISSION")),
        allow_live_order_submission=_truthy(
            env.get("CENGINE_GATEWAY_ALLOW_LIVE_ORDER_SUBMISSION")
        ),
        rate_limit_per_minute=int(env.get("CENGINE_GATEWAY_RATE_LIMIT_PER_MIN", "240")),
        owner_emails=frozenset(
            e.strip().lower() for e in _csv(env.get("CENGINE_GATEWAY_OWNER_EMAILS")) if e.strip()
        ),
    )
