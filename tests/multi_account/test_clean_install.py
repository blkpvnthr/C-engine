"""§14 — clean-installation validation.

From an isolated clean root (tmp_path), required runtime resources initialize automatically
(account DB + schema + identity manifest), missing credentials fail closed, account02 cannot
fall back to account01, and no operational artifact is required from Git history.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cengine.instance_config import (
    ACCOUNT01,
    ACCOUNT02,
    InstanceConfigError,
    resolve_instance_config,
)
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.trading_db import TradingDatabase

REPO = Path(__file__).resolve().parents[2]


def test_account_db_initializes_from_clean_root(tmp_path):
    # A clean root with nothing pre-existing -> dirs + manifest + schema are created.
    assert not (tmp_path / "accounts").exists()
    adb = AccountDatabase(root=tmp_path, expected=DatabaseIdentity(
        account_key="acct_02", brokerage_account_id="PA3B", environment="paper", owner="o"))
    db = TradingDatabase.open(adb, now_ns=1)
    assert adb.path.exists()                 # DuckDB file created
    assert adb.manifest_path.exists()        # identity manifest created
    info = db.integrity_check()
    assert info["schema_version"]            # schema initialized
    assert len(info["tables"]) >= 14
    db.close()


def test_missing_credentials_fail_closed():
    with pytest.raises(InstanceConfigError):
        resolve_instance_config(ACCOUNT01, {})           # no creds at all
    with pytest.raises(InstanceConfigError):
        resolve_instance_config(ACCOUNT02, {"ALPACA_API_KEY": "P", "ALPACA_SECRET_KEY": "S"})


def test_account02_cannot_fall_back_to_account01():
    env = {"ALPACA_API_KEY": "PK01", "ALPACA_SECRET_KEY": "s01"}  # only primary present
    with pytest.raises(InstanceConfigError):
        resolve_instance_config(ACCOUNT02, env)
    # and with its own creds it resolves to a DIFFERENT namespace
    env2 = dict(env, ALPACA_API_KEY2="PK02", ALPACA_SECRET_KEY2="s02")
    a2 = resolve_instance_config(ACCOUNT02, env2)
    assert a2.api_key == "PK02"
    assert "account02" in a2.journal_path


def test_no_operational_artifacts_tracked_in_git():
    # A clean checkout must not depend on generated operational artifacts from history.
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    tracked_set = set(tracked)
    # generated universe + runtime-ownership locks + state/ + duckdb must NOT be tracked
    assert "universe.txt" not in tracked_set
    assert not any(t.startswith("state/") for t in tracked_set)
    assert not any("runtime-ownership" in t for t in tracked_set)
    assert not any(t.endswith(".duckdb") for t in tracked_set)
    # the static seed + service template + scripts ARE tracked (required for clean init)
    assert "baseline_universe.txt" in tracked_set
    assert "deploy/launchd/com.cengine.account02.plist.template" in tracked_set
    assert "scripts/account02_service.sh" in tracked_set
    assert "trade2.py" in tracked_set


def test_service_preparation_needs_no_production_resources(tmp_path, monkeypatch):
    # The service template renders with placeholders only; no network/prod resource needed.
    tpl = (REPO / "deploy" / "launchd" / "com.cengine.account02.plist.template").read_text()
    rendered = tpl.replace("__REPO__", str(tmp_path)).replace("__PYTHON__", "/usr/bin/python3")
    assert "__REPO__" not in rendered and "__PYTHON__" not in rendered
    assert "com.cengine.account02" in rendered
