"""M10 Stage 1 — immutable per-account InstanceConfig + fail-closed resolver.

These tests pin the credential/namespace isolation contract: account01 keeps its
legacy paths and credential names byte-for-byte; account02 resolves ONLY the *2
credentials with zero fallback, uses a dedicated namespace, and never inherits a
live endpoint. Credentials must never appear in repr/str. No network, no env
mutation (the resolver is pure over an injected mapping).
"""

from __future__ import annotations

import dataclasses

import pytest

from cengine.instance_config import (
    ACCOUNT01,
    ACCOUNT02,
    DEFAULT_ACCOUNT,
    InstanceConfigError,
    account_id_from_env,
    resolve_instance_config,
)

PAPER = "https://paper-api.alpaca.markets"
LIVE = "https://api.alpaca.markets"


# --------------------------------------------------------------- account01
def test_account01_resolves_primary_credentials_and_legacy_paths():
    env = {
        "ALPACA_API_KEY": "PKPRIMARY0001",
        "ALPACA_SECRET_KEY": "secretprimaryAAAAAAAA",
        "ALPACA_TRADING_BASE_URL": PAPER,
    }
    cfg = resolve_instance_config(ACCOUNT01, env)
    assert cfg.account_id == "account01"
    assert cfg.api_key == "PKPRIMARY0001"
    assert cfg.secret_key == "secretprimaryAAAAAAAA"
    assert cfg.trading_base_url == PAPER
    # legacy paths preserved byte-for-byte (live account01 must be unaffected)
    assert cfg.journal_path == "./state/audit.jsonl"
    assert cfg.market_data_root == "./state/market_data"
    assert cfg.lakehouse_root == "./data/lakehouse"
    assert cfg.mongodb_database == "cengine"


def test_account01_accepts_apca_equivalents():
    env = {
        "APCA_API_KEY_ID": "PKAPCA00001",
        "APCA_API_SECRET_KEY": "secretapcaBBBBBBBBBB",
    }
    cfg = resolve_instance_config(ACCOUNT01, env)
    assert cfg.api_key == "PKAPCA00001"
    assert cfg.secret_key == "secretapcaBBBBBBBBBB"


def test_account01_honors_explicit_path_and_db_overrides():
    env = {
        "ALPACA_API_KEY": "PKX", "ALPACA_SECRET_KEY": "sX",
        "CENGINE_JOURNAL_PATH": "/tmp/j.jsonl",
        "CENGINE_MONGODB_DATABASE": "cengine_custom",
    }
    cfg = resolve_instance_config(ACCOUNT01, env)
    assert cfg.journal_path == "/tmp/j.jsonl"
    assert cfg.mongodb_database == "cengine_custom"


def test_default_account_is_account01():
    assert DEFAULT_ACCOUNT == ACCOUNT01
    assert account_id_from_env({}) == ACCOUNT01
    assert account_id_from_env({"CENGINE_ACCOUNT": "account02"}) == ACCOUNT02


# --------------------------------------------------------------- account02
def test_account02_resolves_secondary_credentials_and_namespaced_paths():
    env = {
        "ALPACA_API_KEY": "PKPRIMARY", "ALPACA_SECRET_KEY": "sPRIMARY",
        "ALPACA_API_KEY2": "PKSECOND0002", "ALPACA_SECRET_KEY2": "secretsecondCCCCCCCC",
    }
    cfg = resolve_instance_config(ACCOUNT02, env)
    assert cfg.account_id == "account02"
    assert cfg.api_key == "PKSECOND0002"
    assert cfg.secret_key == "secretsecondCCCCCCCC"
    # dedicated namespace
    assert cfg.journal_path == "./state/account02/audit.jsonl"
    assert cfg.market_data_root == "./state/account02/market_data"
    assert cfg.lakehouse_root == "./data/lakehouse/account02"
    assert cfg.mongodb_database == "cengine_account02"
    assert "account02" in cfg.log_dir


def test_account02_missing_secondary_credentials_fail_closed():
    # account01 creds present but *2 absent -> must NOT fall back; must raise.
    env = {"ALPACA_API_KEY": "PKPRIMARY", "ALPACA_SECRET_KEY": "sPRIMARY"}
    with pytest.raises(InstanceConfigError):
        resolve_instance_config(ACCOUNT02, env)


def test_account02_partial_secondary_credentials_fail_closed():
    env = {"ALPACA_API_KEY2": "PKSECOND"}  # secret missing
    with pytest.raises(InstanceConfigError):
        resolve_instance_config(ACCOUNT02, env)


def test_account02_never_uses_primary_api_key():
    # Only primary keys + account02 selector -> error, never silently PKPRIMARY.
    env = {"ALPACA_API_KEY": "PKPRIMARY", "ALPACA_SECRET_KEY": "sPRIMARY"}
    with pytest.raises(InstanceConfigError):
        resolve_instance_config(ACCOUNT02, env)


def test_account02_does_not_inherit_primary_live_endpoint():
    # account01 points live; account02 must default to PAPER, not inherit live.
    env = {
        "ALPACA_API_KEY2": "PKSECOND", "ALPACA_SECRET_KEY2": "sSECOND",
        "ALPACA_TRADING_BASE_URL": LIVE,
    }
    cfg = resolve_instance_config(ACCOUNT02, env)
    assert cfg.trading_base_url == PAPER


def test_account02_honors_explicit_secondary_endpoint():
    env = {
        "ALPACA_API_KEY2": "PKSECOND", "ALPACA_SECRET_KEY2": "sSECOND",
        "ALPACA_TRADING_BASE_URL2": PAPER,
    }
    cfg = resolve_instance_config(ACCOUNT02, env)
    assert cfg.trading_base_url == PAPER


def test_account02_namespace_isolated_from_generic_env():
    # A generic CENGINE_JOURNAL_PATH (meant for account01) must NOT bleed into
    # account02; account02 uses its *2 override or its namespaced default.
    env = {
        "ALPACA_API_KEY2": "PKSECOND", "ALPACA_SECRET_KEY2": "sSECOND",
        "CENGINE_JOURNAL_PATH": "/tmp/account01.jsonl",
        "CENGINE_JOURNAL_PATH2": "/tmp/account02.jsonl",
    }
    cfg = resolve_instance_config(ACCOUNT02, env)
    assert cfg.journal_path == "/tmp/account02.jsonl"


# --------------------------------------------------------------- identity / safety
def test_expected_account_number_is_read_per_account():
    env1 = {"ALPACA_API_KEY": "PKX", "ALPACA_SECRET_KEY": "sX",
            "CENGINE_EXPECTED_ACCOUNT_NUMBER": "PA111"}
    assert resolve_instance_config(ACCOUNT01, env1).expected_account_number == "PA111"
    env2 = {"ALPACA_API_KEY2": "PKY", "ALPACA_SECRET_KEY2": "sY",
            "CENGINE_EXPECTED_ACCOUNT_NUMBER2": "PA222"}
    assert resolve_instance_config(ACCOUNT02, env2).expected_account_number == "PA222"


def test_unknown_account_id_fails_closed():
    with pytest.raises(InstanceConfigError):
        resolve_instance_config("account99", {"ALPACA_API_KEY": "x", "ALPACA_SECRET_KEY": "y"})


def test_config_is_immutable():
    cfg = resolve_instance_config(ACCOUNT01, {"ALPACA_API_KEY": "x", "ALPACA_SECRET_KEY": "y"})
    with pytest.raises((dataclasses.FrozenInstanceError, AttributeError)):
        cfg.api_key = "mutated"  # type: ignore[misc]


def test_credentials_never_appear_in_repr_or_str():
    secret = "TOPSECRETvalue1234567890"
    key = "PKVISIBLE1234567890"
    cfg = resolve_instance_config(ACCOUNT01, {"ALPACA_API_KEY": key, "ALPACA_SECRET_KEY": secret})
    for rendered in (repr(cfg), str(cfg), f"{cfg}"):
        assert secret not in rendered
        assert key not in rendered  # full key masked too
    # masked_key gives a non-secret fingerprint
    assert cfg.masked_key() != key
    assert secret not in cfg.masked_key()


def test_ownership_lock_dir_matches_journal_parent():
    cfg = resolve_instance_config(ACCOUNT02,
                                  {"ALPACA_API_KEY2": "x", "ALPACA_SECRET_KEY2": "y"})
    assert cfg.ownership_lock_dir.rstrip("/").endswith("state/account02")
