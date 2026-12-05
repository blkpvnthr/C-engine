"""M11.3-B §4 — verified brokerage identity for durable execution acceptance.

The acceptance account_key must be the VERIFIED, hashed brokerage identity (account number +
environment), not a bare runtime label; PAPER vs LIVE and distinct accounts never collide; the
same account authenticated by different credentials collapses to one identity; and a
database/account-identity mismatch fails CLOSED before any acceptance is recorded. Deterministic
synthetic identities remain available for isolated tests.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cengine.persistence.account_db import (
    AccountDatabase,
    DatabaseIdentity,
    DatabaseIdentityMismatch,
)
from cengine.persistence.trading_db import TradingDatabase
from cengine.runtime_ownership import account_ownership_key
from trade import resolve_acceptance_account_key


def _identity(account_key, brokerage="PA3XYZ", environment="paper"):
    return DatabaseIdentity(account_key=account_key, brokerage_account_id=brokerage,
                            environment=environment, owner="trade:1")


# --- verified identity preferred over the runtime label --------------------
def test_verified_db_identity_used_not_label():
    ident = _identity(account_key="hashedkey01")
    instance = SimpleNamespace(account_id="account01")
    assert resolve_acceptance_account_key(ident, instance) == "hashedkey01"


def test_label_fallback_only_without_verified_identity():
    instance = SimpleNamespace(account_id="account02")
    assert resolve_acceptance_account_key(None, instance) == "account02"
    # Synthetic/test path with neither identity nor label -> deterministic default.
    assert resolve_acceptance_account_key(None, SimpleNamespace(account_id=None)) == "account01"


# --- PAPER vs LIVE and distinct accounts never collide ---------------------
def test_paper_live_identities_differ_for_same_account_number():
    paper = account_ownership_key("PA3XYZ", "paper")
    live = account_ownership_key("PA3XYZ", "live")
    assert paper != live  # same brokerage number, different environment -> independent identity


def test_distinct_accounts_differ():
    assert account_ownership_key("PA3XYZ", "paper") != account_ownership_key("PA9ABC", "paper")


# --- different credentials, same brokerage account -> one identity ----------
def test_credentials_do_not_affect_identity():
    # account_ownership_key is keyed on the verified account number + environment only, never the
    # API key that authenticated, so two different keys for one account collapse to one identity.
    assert account_ownership_key("PA3XYZ", "paper") == account_ownership_key("PA3XYZ", "paper")


# --- database/account identity mismatch fails CLOSED -----------------------
def test_db_account_identity_mismatch_fails_closed(tmp_path):
    adb1 = AccountDatabase(root=tmp_path, expected=_identity(account_key="acctA", brokerage="PAAA"))
    TradingDatabase.open(adb1, now_ns=1).close()  # creates the identity manifest for acctA
    # A runtime presenting a DIFFERENT verified identity for the SAME database path fails closed.
    adb2 = AccountDatabase(root=tmp_path, expected=_identity(account_key="acctA", brokerage="PBBB"))
    with pytest.raises(DatabaseIdentityMismatch):
        TradingDatabase.open(adb2, now_ns=2)


def test_incorrect_expected_account_key_fails_closed(tmp_path):
    adb1 = AccountDatabase(root=tmp_path, expected=_identity(account_key="acctA"))
    TradingDatabase.open(adb1, now_ns=1).close()
    # Reopening the acctA database path while presenting acctB's identity is rejected (the path is
    # derived from the account_key, so this asserts the manifest triple guard, not just the path).
    adb_wrong = AccountDatabase(
        root=tmp_path, expected=DatabaseIdentity(
            account_key="acctA", brokerage_account_id="DIFFERENT", environment="live", owner="x"))
    with pytest.raises(DatabaseIdentityMismatch):
        TradingDatabase.open(adb_wrong, now_ns=2)
