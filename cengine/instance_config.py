"""Immutable, per-account runtime configuration (M10 §2 — account identity + credential isolation).

A single authoritative place that resolves ``CENGINE_ACCOUNT`` into an immutable
:class:`InstanceConfig` carrying the account's credentials, brokerage endpoint,
optional expected brokerage account number, and account-namespaced persistence
roots. It is resolved ONCE at startup, over an explicit environment mapping, and
then injected explicitly into the execution venue, market-data stream, scanner,
warm-up, reconciliation, and runtime-ownership guard.

Hard safety contract
--------------------
* **account01** keeps its legacy credential names and paths byte-for-byte so the
  live primary runtime is unaffected (``ALPACA_API_KEY``/``ALPACA_SECRET_KEY``,
  ``APCA_*`` accepted equivalently; ``./state/audit.jsonl``, ``./state/market_data``,
  ``./data/lakehouse``, Mongo ``cengine``).
* **account02** resolves ONLY ``ALPACA_API_KEY2``/``ALPACA_SECRET_KEY2`` — there is
  **zero fallback** to the primary pair. Missing/partial/ambiguous secondary
  credentials **fail closed** before any authenticated client is constructed.
* account02 uses a dedicated namespace (``state/account02/*``,
  ``data/lakehouse/account02``, Mongo ``cengine_account02``, ``logs/account02``) and
  its own ``*2``-suffixed overrides, so a generic ``CENGINE_*`` meant for account01
  never bleeds into it.
* account02 never inherits a *live* endpoint from account01: its endpoint is
  ``ALPACA_TRADING_BASE_URL2`` or the paper default — never the primary's URL.
* Credentials are **never printed**: ``__repr__``/``__str__`` mask them.

The resolver is a pure function over an injected mapping (defaults to
``os.environ``) so it is deterministic and unit-testable without touching the real
environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Mapping, Optional

ACCOUNT01 = "account01"
ACCOUNT02 = "account02"
VALID_ACCOUNTS = (ACCOUNT01, ACCOUNT02)
DEFAULT_ACCOUNT = ACCOUNT01

# Mirror cengine.execution.PAPER_URL (kept local to avoid an import cycle at config time).
PAPER_URL = "https://paper-api.alpaca.markets"


class InstanceConfigError(RuntimeError):
    """Raised on a missing, ambiguous, or unknown account configuration (fail-closed)."""


def _first(env: Mapping[str, str], *names: str) -> str:
    """Return the first non-blank value among ``names`` (stripped), else ""."""
    for name in names:
        value = env.get(name)
        if value is not None and value.strip():
            return value.strip()
    return ""


def _mask(secret: str) -> str:
    """Non-secret fingerprint of a credential (never reveals the full value)."""
    if not secret:
        return "<unset>"
    if len(secret) <= 8:
        return "****"
    return f"{secret[:4]}…{secret[-4:]}"


@dataclass(frozen=True, slots=True, repr=False)
class InstanceConfig:
    """Immutable per-account runtime identity + credentials + persistence roots."""

    account_id: str
    api_key: str
    secret_key: str
    trading_base_url: str
    expected_account_number: Optional[str]
    data_feed: Optional[str]
    state_dir: str
    journal_path: str
    market_data_root: str
    lakehouse_root: str
    mongodb_database: str
    log_dir: str
    ownership_lock_dir: str

    def masked_key(self) -> str:
        """A non-secret fingerprint of the API key, safe to log."""
        return _mask(self.api_key)

    # Credentials MUST NOT appear in logs, journals, or acceptance reports.
    def __repr__(self) -> str:  # noqa: D105
        return (
            "InstanceConfig("
            f"account_id={self.account_id!r}, "
            f"api_key='{_mask(self.api_key)}', secret_key='<redacted>', "
            f"trading_base_url={self.trading_base_url!r}, "
            f"mongodb_database={self.mongodb_database!r}, "
            f"journal_path={self.journal_path!r})"
        )

    __str__ = __repr__


def account_id_from_env(env: Optional[Mapping[str, str]] = None) -> str:
    """Resolve the active account id from ``CENGINE_ACCOUNT`` (default account01)."""
    env = os.environ if env is None else env
    value = _first(env, "CENGINE_ACCOUNT")
    return value or DEFAULT_ACCOUNT


def resolve_instance_config(
    account_id: str, env: Optional[Mapping[str, str]] = None
) -> InstanceConfig:
    """Resolve an immutable :class:`InstanceConfig` for ``account_id``.

    Fail-closed on unknown accounts and on missing secondary credentials. Never
    falls back from account02 to the primary credential pair.
    """
    env = os.environ if env is None else env
    account_id = (account_id or DEFAULT_ACCOUNT).strip()
    if account_id not in VALID_ACCOUNTS:
        raise InstanceConfigError(
            f"unknown CENGINE_ACCOUNT {account_id!r}; expected one of {VALID_ACCOUNTS}"
        )

    if account_id == ACCOUNT01:
        api_key = _first(env, "ALPACA_API_KEY", "APCA_API_KEY_ID")
        secret_key = _first(env, "ALPACA_SECRET_KEY", "APCA_API_SECRET_KEY")
        trading_base_url = _first(env, "ALPACA_TRADING_BASE_URL") or PAPER_URL
        expected = _first(env, "CENGINE_EXPECTED_ACCOUNT_NUMBER") or None
        data_feed = _first(env, "CENGINE_ALPACA_FEED") or None
        state_dir = _first(env, "CENGINE_STATE_DIR") or "./state"
        journal_path = _first(env, "CENGINE_JOURNAL_PATH") or "./state/audit.jsonl"
        market_data_root = _first(env, "CENGINE_MARKET_DATA_ROOT") or "./state/market_data"
        lakehouse_root = _first(env, "CENGINE_LAKEHOUSE_ROOT") or "./data/lakehouse"
        mongodb_database = _first(env, "CENGINE_MONGODB_DATABASE") or "cengine"
        log_dir = _first(env, "CENGINE_LOG_DIR") or "./logs"
    else:  # ACCOUNT02 — strict, zero fallback to the primary pair.
        api_key = _first(env, "ALPACA_API_KEY2")
        secret_key = _first(env, "ALPACA_SECRET_KEY2")
        if not api_key or not secret_key:
            raise InstanceConfigError(
                "account02 requires both ALPACA_API_KEY2 and ALPACA_SECRET_KEY2; "
                "no fallback to the primary account is permitted (fail-closed)."
            )
        # Endpoint: dedicated *2 override or the paper default. NEVER inherit the
        # primary ALPACA_TRADING_BASE_URL (which could be live).
        trading_base_url = _first(env, "ALPACA_TRADING_BASE_URL2") or PAPER_URL
        expected = _first(env, "CENGINE_EXPECTED_ACCOUNT_NUMBER2") or None
        data_feed = _first(env, "CENGINE_ALPACA_FEED2") or None
        # *2-suffixed overrides only; a generic CENGINE_* (meant for account01) must
        # not bleed into account02.
        state_dir = _first(env, "CENGINE_STATE_DIR2") or "./state/account02"
        journal_path = _first(env, "CENGINE_JOURNAL_PATH2") or "./state/account02/audit.jsonl"
        market_data_root = (
            _first(env, "CENGINE_MARKET_DATA_ROOT2") or "./state/account02/market_data"
        )
        lakehouse_root = _first(env, "CENGINE_LAKEHOUSE_ROOT2") or "./data/lakehouse/account02"
        mongodb_database = _first(env, "CENGINE_MONGODB_DATABASE2") or "cengine_account02"
        log_dir = _first(env, "CENGINE_LOG_DIR2") or "./logs/account02"

    if not api_key or not secret_key:
        # Reachable only for account01 with no credentials at all; keep the explicit
        # paper-credentials error at the composition root, but guard here too.
        raise InstanceConfigError(
            f"{account_id} is missing Alpaca credentials; set the account's API key "
            "and secret before starting a runtime (fail-closed)."
        )

    ownership_lock_dir = str(PurePosixPath(journal_path).parent)

    return InstanceConfig(
        account_id=account_id,
        api_key=api_key,
        secret_key=secret_key,
        trading_base_url=trading_base_url,
        expected_account_number=expected,
        data_feed=data_feed,
        state_dir=state_dir,
        journal_path=journal_path,
        market_data_root=market_data_root,
        lakehouse_root=lakehouse_root,
        mongodb_database=mongodb_database,
        log_dir=log_dir,
        ownership_lock_dir=ownership_lock_dir,
    )
