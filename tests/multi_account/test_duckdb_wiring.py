"""M10 DuckDB Phase C — composition-root persistence identity wiring (§3).

The runtime's DuckDB identity is derived from the VERIFIED brokerage account number
and is keyed on the same non-secret account_ownership_key as the exclusive-ownership
lease, so database identity and ownership agree. It never contains credentials.
"""

from __future__ import annotations

import trade
from cengine.instance_config import ACCOUNT02, resolve_instance_config
from cengine.runtime_ownership import account_ownership_key

PAPER_V2 = "https://paper-api.alpaca.markets/v2"


def _instance():
    return resolve_instance_config(
        ACCOUNT02, {"ALPACA_API_KEY2": "PKSECRET", "ALPACA_SECRET_KEY2": "sSECRET"})


def test_build_database_identity_from_verified_account_number():
    ident = trade._build_database_identity(_instance(), "PA3VERIFIED", PAPER_V2)
    assert ident.brokerage_account_id == "PA3VERIFIED"
    assert ident.environment == "paper"  # canonicalized from the /v2 alias
    assert ident.account_key == account_ownership_key("PA3VERIFIED", "paper")
    assert "account02" in ident.owner


def test_database_identity_contains_no_credentials():
    ident = trade._build_database_identity(_instance(), "PA3VERIFIED", PAPER_V2)
    blob = f"{ident.account_key}{ident.brokerage_account_id}{ident.environment}{ident.owner}"
    assert "PKSECRET" not in blob
    assert "sSECRET" not in blob


def test_run_engine_and_market_engine_accept_persistence_params():
    import inspect

    for fn in (trade.run_engine, trade.MarketEngine.__init__):
        params = inspect.signature(fn).parameters
        assert "persistence_identity" in params
        assert "persistence_root" in params
        assert "duckdb_persistence" in params
        # safe default: persistence off unless explicitly enabled
        assert params["duckdb_persistence"].default is False
