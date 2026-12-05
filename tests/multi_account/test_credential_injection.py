"""M10 Stage 1 — account selection + EXPLICIT credential injection (end-to-end).

Proves the safety-critical property: in an account02 process, even when the shared
.env has exported the PRIMARY credentials into the canonical env names, selecting
account02 overwrites them so no consumer can resolve the primary account; and the
execution venue binds injected credentials explicitly (no env fallback).
"""

from __future__ import annotations

import pytest

import trade
from cengine.instance_config import InstanceConfigError

PAPER = "https://paper-api.alpaca.markets"
LIVE = "https://api.alpaca.markets"


def _clear_account_env(monkeypatch):
    for name in (
        "CENGINE_ACCOUNT",
        "ALPACA_API_KEY", "ALPACA_SECRET_KEY",
        "ALPACA_API_KEY2", "ALPACA_SECRET_KEY2",
        "APCA_API_KEY_ID", "APCA_API_SECRET_KEY",
        "ALPACA_TRADING_BASE_URL", "ALPACA_TRADING_BASE_URL2",
        "CENGINE_JOURNAL_PATH", "CENGINE_MARKET_DATA_ROOT",
        "CENGINE_LAKEHOUSE_ROOT", "CENGINE_MONGODB_DATABASE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_account02_selection_overwrites_primary_credentials(monkeypatch):
    _clear_account_env(monkeypatch)
    # Shared .env has already exported the PRIMARY credentials into the canonical
    # names (the dangerous starting state).
    monkeypatch.setenv("ALPACA_API_KEY", "PKPRIMARY_DANGER")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "sPRIMARY_DANGER")
    monkeypatch.setenv("APCA_API_KEY_ID", "PKPRIMARY_DANGER")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "sPRIMARY_DANGER")
    monkeypatch.setenv("ALPACA_TRADING_BASE_URL", LIVE)  # primary even points live
    # account02 is selected with its own credentials.
    monkeypatch.setenv("CENGINE_ACCOUNT", "account02")
    monkeypatch.setenv("ALPACA_API_KEY2", "PKSECOND_SAFE")
    monkeypatch.setenv("ALPACA_SECRET_KEY2", "sSECOND_SAFE")

    import os

    instance = trade.apply_instance_selection()

    assert instance.account_id == "account02"
    # The canonical names NO LONGER hold the primary credentials.
    assert os.environ["ALPACA_API_KEY"] == "PKSECOND_SAFE"
    assert os.environ["ALPACA_SECRET_KEY"] == "sSECOND_SAFE"
    assert os.environ["APCA_API_KEY_ID"] == "PKSECOND_SAFE"
    assert os.environ["APCA_API_SECRET_KEY"] == "sSECOND_SAFE"
    # account02 never inherits the primary's LIVE endpoint.
    assert os.environ["ALPACA_TRADING_BASE_URL"] == PAPER
    # namespaced persistence.
    assert os.environ["CENGINE_JOURNAL_PATH"] == "./state/account02/audit.jsonl"
    assert os.environ["CENGINE_MONGODB_DATABASE"] == "cengine_account02"
    # resolve_credentials (legacy reader) now returns account02's pair.
    assert trade.resolve_credentials() == ("PKSECOND_SAFE", "sSECOND_SAFE")


def test_account01_selection_is_env_noop(monkeypatch):
    _clear_account_env(monkeypatch)
    monkeypatch.setenv("ALPACA_API_KEY", "PKPRIMARY")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "sPRIMARY")
    # default account (no CENGINE_ACCOUNT) == account01
    instance = trade.apply_instance_selection()
    import os

    assert instance.account_id == "account01"
    assert os.environ["ALPACA_API_KEY"] == "PKPRIMARY"  # untouched
    # legacy paths unchanged (no namespacing env forced)
    assert os.environ.get("CENGINE_JOURNAL_PATH") is None
    assert instance.journal_path == "./state/audit.jsonl"


def test_account02_missing_secondary_credentials_fails_closed(monkeypatch):
    _clear_account_env(monkeypatch)
    # primary present, *2 absent -> must fail closed, never fall back to primary.
    monkeypatch.setenv("ALPACA_API_KEY", "PKPRIMARY")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "sPRIMARY")
    monkeypatch.setenv("CENGINE_ACCOUNT", "account02")
    with pytest.raises(InstanceConfigError):
        trade.apply_instance_selection()


def test_build_execution_venue_binds_explicit_credentials(monkeypatch):
    # No env credentials at all; explicit injection must still succeed and bind.
    _clear_account_env(monkeypatch)
    from native_adapters import build_execution_venue

    venue = build_execution_venue(credentials=("PKINJECTED", "sINJECTED"), base_url=PAPER)
    assert venue.api_key == "PKINJECTED"
    assert venue.secret_key == "sINJECTED"
    assert venue.base_url == PAPER


@pytest.mark.native
def test_load_native_adapters_forwards_credentials(monkeypatch):
    _clear_account_env(monkeypatch)
    pytest.importorskip("_cengine_native")
    risk_engine, venue = trade.load_native_adapters(
        "native_adapters", credentials=("PKVIA_LOADER", "sVIA_LOADER"), base_url=PAPER
    )
    assert venue.api_key == "PKVIA_LOADER"
    assert venue.secret_key == "sVIA_LOADER"
    assert risk_engine is not None
