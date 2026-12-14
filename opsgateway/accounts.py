"""Decoupled, fail-closed per-account resolution for the operational gateway.

This intentionally RE-IMPLEMENTS the small, pure credential/path contract of
``cengine/instance_config.py`` rather than importing it, so the gateway stays fully
decoupled from the engine's heavy import graph (``cengine/__init__`` →
``cengine.portfolio`` → ``order_manager`` → native adapters). The resolution rules
here MUST stay byte-for-byte compatible with ``cengine.instance_config`` so the
gateway reads exactly the paths/credentials the engine uses.

Hard safety contract (mirrors instance_config.py):
* account01 → ``ALPACA_API_KEY``/``ALPACA_SECRET_KEY`` (``APCA_*`` accepted);
  paths ``./state``, ``./state/audit.jsonl``, ``./data/lakehouse``.
* account02 → ONLY ``ALPACA_API_KEY2``/``ALPACA_SECRET_KEY2`` (zero fallback,
  fail-closed); dedicated ``./state/account02`` / ``./data/lakehouse/account02``.
* account02 endpoint is ``ALPACA_TRADING_BASE_URL2`` or the paper default — it never
  inherits account01's (possibly live) endpoint.
* Credentials are never rendered (``__repr__`` masks them).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

ACCOUNT01 = "account01"
ACCOUNT02 = "account02"
VALID_ACCOUNTS = (ACCOUNT01, ACCOUNT02)
DEFAULT_ACCOUNT = ACCOUNT01

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"

# account_id -> (journald SyslogIdentifier / systemd unit base). Kept in lockstep
# with deploy/systemd/cengine-accountNN.service (SyslogIdentifier=cengine-accountNN).
_SYSTEMD_UNIT = {ACCOUNT01: "cengine-account01", ACCOUNT02: "cengine-account02"}


class AccountResolutionError(RuntimeError):
    """Raised on a missing, ambiguous, or unknown account configuration (fail-closed)."""


def _first(env: Mapping[str, str], *names: str) -> str:
    for name in names:
        value = env.get(name)
        if value is not None and value.strip():
            return value.strip()
    return ""


def _mask(secret: str) -> str:
    if not secret:
        return "<unset>"
    if len(secret) <= 8:
        return "****"
    return f"{secret[:4]}…{secret[-4:]}"


@dataclass(frozen=True, slots=True, repr=False)
class AccountRuntime:
    """Immutable per-account identity + credentials + resolved absolute paths."""

    account_id: str
    api_key: str
    secret_key: str
    trading_base_url: str
    expected_account_number: Optional[str]
    data_feed: Optional[str]
    state_dir: Path
    journal_path: Path
    lakehouse_root: Path
    log_dir: Path
    systemd_unit: str
    configured: bool  # True if usable credentials resolved; False → account is unconfigured

    @property
    def is_paper(self) -> bool:
        return "paper-api.alpaca.markets" in self.trading_base_url

    @property
    def environment(self) -> str:
        return "paper" if self.is_paper else "live"

    @property
    def duckdb_path(self) -> Path:
        return self.lakehouse_root / "cengine.duckdb"

    @property
    def inbox_path(self) -> Path:
        # Account-scoped manual-order request inbox (see orders.py). Lives beside the
        # account's state so it inherits the same ownership/namespace isolation.
        return self.state_dir / "manual_order_inbox.jsonl"

    def masked_key(self) -> str:
        return _mask(self.api_key)

    def __repr__(self) -> str:  # noqa: D105
        return (
            f"AccountRuntime(account_id={self.account_id!r}, api_key='{_mask(self.api_key)}', "
            f"secret_key='<redacted>', environment={self.environment!r}, "
            f"configured={self.configured}, journal_path={str(self.journal_path)!r})"
        )

    __str__ = __repr__


def _abs(home: Path, p: str) -> Path:
    """Resolve an engine-relative path (``./state/...``) against the engine home."""
    path = Path(p)
    if path.is_absolute():
        return path
    # Engine runs with WorkingDirectory=<home>; strip a leading "./".
    return (home / path).resolve()


def resolve_account(
    account_id: str,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> AccountRuntime:
    """Resolve an :class:`AccountRuntime` for ``account_id`` against ``env``.

    Unlike the engine's resolver this does NOT raise when credentials are absent — an
    unconfigured account is a legitimate, reportable state for an observability
    gateway (``configured=False``). It still fails closed on an *unknown* account id
    and never falls back from account02 to the primary credential pair.
    """
    env = os.environ if env is None else env
    home = home or Path(env.get("CENGINE_HOME", "/opt/cengine"))
    account_id = (account_id or DEFAULT_ACCOUNT).strip()
    if account_id not in VALID_ACCOUNTS:
        raise AccountResolutionError(
            f"unknown account {account_id!r}; expected one of {VALID_ACCOUNTS}"
        )

    if account_id == ACCOUNT01:
        api_key = _first(env, "ALPACA_API_KEY", "APCA_API_KEY_ID")
        secret_key = _first(env, "ALPACA_SECRET_KEY", "APCA_API_SECRET_KEY")
        trading_base_url = _first(env, "ALPACA_TRADING_BASE_URL") or PAPER_URL
        expected = _first(env, "CENGINE_EXPECTED_ACCOUNT_NUMBER") or None
        data_feed = _first(env, "CENGINE_ALPACA_FEED") or None
        state_dir = _first(env, "CENGINE_STATE_DIR") or "./state"
        journal_path = _first(env, "CENGINE_JOURNAL_PATH") or "./state/audit.jsonl"
        lakehouse_root = _first(env, "CENGINE_LAKEHOUSE_ROOT") or "./data/lakehouse"
        log_dir = _first(env, "CENGINE_LOG_DIR") or "./logs"
    else:  # ACCOUNT02 — strict, zero fallback to the primary pair.
        api_key = _first(env, "ALPACA_API_KEY2")
        secret_key = _first(env, "ALPACA_SECRET_KEY2")
        trading_base_url = _first(env, "ALPACA_TRADING_BASE_URL2") or PAPER_URL
        expected = _first(env, "CENGINE_EXPECTED_ACCOUNT_NUMBER2") or None
        data_feed = _first(env, "CENGINE_ALPACA_FEED2") or None
        state_dir = _first(env, "CENGINE_STATE_DIR2") or "./state/account02"
        journal_path = _first(env, "CENGINE_JOURNAL_PATH2") or "./state/account02/audit.jsonl"
        lakehouse_root = _first(env, "CENGINE_LAKEHOUSE_ROOT2") or "./data/lakehouse/account02"
        log_dir = _first(env, "CENGINE_LOG_DIR2") or "./logs/account02"

    configured = bool(api_key and secret_key)

    return AccountRuntime(
        account_id=account_id,
        api_key=api_key,
        secret_key=secret_key,
        trading_base_url=trading_base_url,
        expected_account_number=expected,
        data_feed=data_feed,
        state_dir=_abs(home, state_dir),
        journal_path=_abs(home, journal_path),
        lakehouse_root=_abs(home, lakehouse_root),
        log_dir=_abs(home, log_dir),
        systemd_unit=_SYSTEMD_UNIT[account_id],
        configured=configured,
    )
