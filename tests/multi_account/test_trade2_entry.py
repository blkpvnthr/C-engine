"""M10.3 — trade2.py pins account02 and delegates to the shared runtime.

trade2.py must NOT be a subprocess wrapper or a duplicated engine: it sets the
immutable account identity and calls ``trade.main`` directly. It must pin
account02 even when argv or the environment would otherwise select account01.
"""

from __future__ import annotations

import os

from cengine.instance_config import ACCOUNT01, ACCOUNT02, resolve_instance_config


def test_trade2_pins_account02_before_delegating(monkeypatch):
    monkeypatch.delenv("CENGINE_ACCOUNT", raising=False)
    import trade
    import trade2

    captured = {}

    def fake_main(argv=None):
        captured["account"] = os.environ.get("CENGINE_ACCOUNT")
        captured["argv"] = argv
        return 0

    monkeypatch.setattr(trade, "main", fake_main)
    rc = trade2.main(["--validate"])

    assert rc == 0
    assert captured["account"] == "account02"
    assert captured["argv"] == ["--validate"]


def test_trade2_overrides_a_stray_primary_selection(monkeypatch):
    # Even if the environment tries to force account01, trade2 pins account02.
    monkeypatch.setenv("CENGINE_ACCOUNT", "account01")
    import trade
    import trade2

    seen = {}
    monkeypatch.setattr(trade, "main", lambda argv=None: seen.setdefault(
        "account", os.environ.get("CENGINE_ACCOUNT")) or 0)
    trade2.main([])
    assert seen["account"] == "account02"


def test_trade2_delegates_not_subprocess():
    # Contract: trade2.main must be a thin delegation to trade.main, never spawn a
    # subprocess of trade.py. Guard against a regression that shells out.
    import inspect

    import trade2

    src = inspect.getsource(trade2)
    # It must not import or invoke a subprocess (a docstring mentioning the word is
    # fine); it must delegate to trade.main in-process.
    assert "import subprocess" not in src
    assert "subprocess." not in src
    assert "trade.main" in src


def test_both_entry_points_resolve_distinct_accounts():
    # One shared environment; the two entry points resolve to different credential
    # pairs and different persistence namespaces.
    env = {
        "ALPACA_API_KEY": "PKPRIMARY", "ALPACA_SECRET_KEY": "sPRIMARY",
        "ALPACA_API_KEY2": "PKSECOND", "ALPACA_SECRET_KEY2": "sSECOND",
    }
    a1 = resolve_instance_config(ACCOUNT01, env)
    a2 = resolve_instance_config(ACCOUNT02, env)
    assert a1.api_key != a2.api_key
    assert a1.secret_key != a2.secret_key
    assert a1.journal_path != a2.journal_path
    assert a1.mongodb_database != a2.mongodb_database
