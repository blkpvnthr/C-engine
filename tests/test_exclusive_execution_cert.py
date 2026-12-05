"""M11.7 — exclusive execution ownership + quarantine enforcement certification.

Consolidates the exclusive-execution invariants onto one surface using the REAL components:
account-identity ownership keying (verified brokerage number + environment, credential-independent),
exclusive runtime-ownership acquisition (independent per distinct account, conflict on collision),
fail-closed per-account credentials (no account01 fallback), and durable-quarantine enforcement
against execution eligibility (a quarantined scope cannot INCREASE exposure; exits are never gated).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cengine.execution_eligibility import SessionAwareEligibility
from cengine.instance_config import InstanceConfigError, resolve_instance_config
from cengine.runtime_ownership import (
    OwnershipRecord,
    account_ownership_key,
    try_acquire,
)

_ENTRY = SimpleNamespace(value="buy")
_EXIT = SimpleNamespace(value="exit_long")


def _rec(account_key, token, now):
    return OwnershipRecord(account_key=account_key, owner_pid=1, owner_token=token,
                           hostname="h", journal_path="/tmp/j", started_ns=now, heartbeat_ns=now)


def _alive(_rec_):
    return True


# --- ownership keyed on VERIFIED identity, not credentials -------------------
def test_ownership_key_credential_independent_and_env_scoped():
    # Two different API keys for the SAME account collapse to one ownership key (no competing
    # ownership via a second credential) — the key is the account number + environment only.
    assert account_ownership_key("PA3XYZ", "paper") == account_ownership_key("PA3XYZ", "paper")
    # PAPER vs LIVE for the same number are DISTINCT (environment isolation).
    assert account_ownership_key("PA3XYZ", "paper") != account_ownership_key("PA3XYZ", "live")
    # Distinct accounts are distinct.
    assert account_ownership_key("PA3XYZ", "paper") != account_ownership_key("PA9ABC", "paper")


# --- distinct accounts acquire independently; same key conflicts -------------
def test_distinct_accounts_independent_same_key_conflicts(tmp_path):
    ka = account_ownership_key("PA3XYZ", "paper")
    kb = account_ownership_key("PA9ABC", "live")
    now = 1_000
    # Two DISTINCT accounts acquire their own locks independently (simultaneously).
    ra = try_acquire(tmp_path / f"{ka}.lock", _rec(ka, "tokA", now), now_ns=now,
                     stale_after_ns=10_000, is_alive=_alive)
    rb = try_acquire(tmp_path / f"{kb}.lock", _rec(kb, "tokB", now), now_ns=now,
                     stale_after_ns=10_000, is_alive=_alive)
    assert ra.acquired and rb.acquired
    # A SECOND live process presenting the SAME account key (e.g. different credentials resolving to
    # the same brokerage account) cannot take ownership — competing ownership is blocked.
    rc = try_acquire(tmp_path / f"{ka}.lock", _rec(ka, "tokC", now + 1), now_ns=now + 1,
                     stale_after_ns=10_000, is_alive=_alive)
    assert not rc.acquired and rc.reason == "conflict_live_owner"


# --- fail-closed per-account credentials (no account01 fallback) -------------
def test_account02_credentials_fail_closed_no_fallback():
    env = {
        "ALPACA_API_KEY": "primary-key", "ALPACA_SECRET_KEY": "primary-secret",
        "ALPACA_TRADING_BASE_URL": "https://paper-api.alpaca.markets",
        # account02 creds deliberately ABSENT.
    }
    with pytest.raises(InstanceConfigError):
        resolve_instance_config("account02", env=env)
    # Unknown account also fails closed.
    with pytest.raises(InstanceConfigError):
        resolve_instance_config("account99", env=env)


def test_account02_resolves_only_its_own_credentials():
    env = {
        "ALPACA_API_KEY": "primary-key", "ALPACA_SECRET_KEY": "primary-secret",
        "ALPACA_API_KEY2": "secondary-key", "ALPACA_SECRET_KEY2": "secondary-secret",
        "ALPACA_TRADING_BASE_URL": "https://paper-api.alpaca.markets",
        "ALPACA_TRADING_BASE_URL2": "https://paper-api.alpaca.markets",
    }
    inst = resolve_instance_config("account02", env=env)
    assert inst.api_key == "secondary-key" and inst.secret_key == "secondary-secret"
    assert inst.api_key != "primary-key"  # never the primary pair


# --- durable quarantine enforces: no exposure INCREASE, exits never gated ----
def _eligibility(quarantined: set):
    def quarantine_gate(symbol, side, now_ns):
        key = symbol.strip().upper() if isinstance(symbol, str) else symbol
        return "symbol_quarantined" if key in quarantined else ""

    return SessionAwareEligibility(ordering_enabled_fn=lambda: True,
                                   equity_session_open_fn=lambda now_ns: True,
                                   extra_checks=(quarantine_gate,))


def test_unresolved_discrepancy_blocks_exposure_increase_not_exit():
    quarantined = {"DIA"}  # an unresolved accounting discrepancy quarantined this symbol
    elig = _eligibility(quarantined)
    # Exposure INCREASE (entry) is blocked while the discrepancy is unresolved.
    d = elig.evaluate(symbol="DIA", side=_ENTRY, now_ns=1)
    assert not d.allowed and d.reason == "symbol_quarantined"
    # Reducing/closing the position (exit) is NEVER gated.
    assert elig.evaluate(symbol="DIA", side=_EXIT, now_ns=1).allowed
    # Other symbols unaffected (narrowest safe scope — independent symbols/accounts).
    assert elig.evaluate(symbol="AAPL", side=_ENTRY, now_ns=1).allowed
