"""M10 §2 — negative tests for every identified credential-leakage path.

In an account02 process where the shared .env has ALSO exported the PRIMARY
credentials, selecting account02 must leave NO canonical env name (read by the
venue / stream / scanner / warm-up / admin commands) holding a primary value, and
importing the runtime modules must not initialize any account or construct a client.
"""

from __future__ import annotations

import os

import pytest

import trade
from cengine.instance_config import InstanceConfigError

PRIMARY_KEY = "PKPRIMARY_LEAK_CANARY"
PRIMARY_SEC = "sPRIMARY_LEAK_CANARY"
SECOND_KEY = "PKSECOND_OK"
SECOND_SEC = "sSECOND_OK"

# Every canonical env name a runtime consumer may read for credentials.
_CRED_ENV_NAMES = (
    "ALPACA_API_KEY", "ALPACA_SECRET_KEY",
    "APCA_API_KEY_ID", "APCA_API_SECRET_KEY",
)


def _account02_process(monkeypatch):
    for n in (*_CRED_ENV_NAMES, "CENGINE_ACCOUNT", "ALPACA_API_KEY2",
              "ALPACA_SECRET_KEY2", "ALPACA_TRADING_BASE_URL", "ALPACA_TRADING_BASE_URL2",
              "CENGINE_JOURNAL_PATH", "CENGINE_MARKET_DATA_ROOT",
              "CENGINE_LAKEHOUSE_ROOT", "CENGINE_MONGODB_DATABASE"):
        monkeypatch.delenv(n, raising=False)
    # Shared .env exported the primary creds into the canonical names (danger).
    monkeypatch.setenv("ALPACA_API_KEY", PRIMARY_KEY)
    monkeypatch.setenv("ALPACA_SECRET_KEY", PRIMARY_SEC)
    monkeypatch.setenv("APCA_API_KEY_ID", PRIMARY_KEY)
    monkeypatch.setenv("APCA_API_SECRET_KEY", PRIMARY_SEC)
    monkeypatch.setenv("CENGINE_ACCOUNT", "account02")
    monkeypatch.setenv("ALPACA_API_KEY2", SECOND_KEY)
    monkeypatch.setenv("ALPACA_SECRET_KEY2", SECOND_SEC)


def test_no_canonical_env_name_leaks_primary_after_account02_selection(monkeypatch):
    _account02_process(monkeypatch)
    trade.apply_instance_selection()
    for name in _CRED_ENV_NAMES:
        assert os.environ[name] not in (PRIMARY_KEY, PRIMARY_SEC), (
            f"{name} still holds a primary credential -> leakage path")
    # the canonical names hold account02's credentials
    assert os.environ["ALPACA_API_KEY"] == SECOND_KEY
    assert os.environ["APCA_API_KEY_ID"] == SECOND_KEY


def test_resolve_credentials_returns_secondary_not_primary(monkeypatch):
    _account02_process(monkeypatch)
    trade.apply_instance_selection()
    key, secret = trade.resolve_credentials()
    assert (key, secret) == (SECOND_KEY, SECOND_SEC)
    assert key != PRIMARY_KEY


def test_venue_built_via_loader_never_gets_primary(monkeypatch):
    _account02_process(monkeypatch)
    pytest.importorskip("_cengine_native")
    instance = trade.apply_instance_selection()
    _risk, venue = trade.load_native_adapters(
        "native_adapters",
        credentials=(instance.api_key, instance.secret_key),
        base_url=instance.trading_base_url,
    )
    assert venue.api_key == SECOND_KEY
    assert venue.api_key != PRIMARY_KEY


def test_missing_secondary_credentials_fail_closed_no_primary_use(monkeypatch):
    for n in (*_CRED_ENV_NAMES, "ALPACA_API_KEY2", "ALPACA_SECRET_KEY2"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setenv("ALPACA_API_KEY", PRIMARY_KEY)  # only primary present
    monkeypatch.setenv("ALPACA_SECRET_KEY", PRIMARY_SEC)
    monkeypatch.setenv("CENGINE_ACCOUNT", "account02")
    with pytest.raises(InstanceConfigError):
        trade.apply_instance_selection()
    # primary canonical names are untouched by the failed secondary selection
    assert os.environ["ALPACA_API_KEY"] == PRIMARY_KEY


def test_importing_runtime_modules_does_not_initialize_account():
    # Importing the entry modules must have NO account side effects (no client
    # construction, no CENGINE_ACCOUNT mutation) — selection happens only in main().
    import importlib

    before = os.environ.get("CENGINE_ACCOUNT")
    import trade2

    importlib.reload(trade2)  # re-import is still side-effect-free
    assert os.environ.get("CENGINE_ACCOUNT") == before  # unchanged by import
    # trade2 sets the account only inside main(), never at import time
    import inspect

    src = inspect.getsource(trade2)
    module_level = src.split("def main", 1)[0]
    assert "os.environ[\"CENGINE_ACCOUNT\"]" not in module_level
