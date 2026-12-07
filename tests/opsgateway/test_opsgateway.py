"""Offline tests for the operational gateway.

These NEVER touch the network or a real broker and NEVER place live orders: broker
access is stubbed. They assert the safety-critical contracts — account isolation,
fail-closed config, secret redaction, order-preview validation, and inbox idempotency.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from opsgateway.accounts import (
    AccountResolutionError,
    resolve_account,
)
from opsgateway.config import GatewaySettings, load_settings
from opsgateway.models import OrderPreviewRequest, OrderSubmitRequest
from opsgateway.orders import ManualOrderInbox, preview_order
from opsgateway.redaction import redact


# --------------------------------------------------------------- account isolation

ACCT1_ENV = {
    "CENGINE_HOME": "/opt/cengine",
    "ALPACA_API_KEY": "PKACCT1KEY0001",
    "ALPACA_SECRET_KEY": "acct1secret",
    "ALPACA_TRADING_BASE_URL": "https://api.alpaca.markets",  # (pretend live)
}
ACCT2_ENV = {
    **ACCT1_ENV,
    "ALPACA_API_KEY2": "PKACCT2KEY0002",
    "ALPACA_SECRET_KEY2": "acct2secret",
    # intentionally NO ALPACA_TRADING_BASE_URL2 → must default to paper, NOT inherit acct1
}


def test_account01_resolves_primary_creds_and_paths():
    rt = resolve_account("account01", env=ACCT1_ENV, home=Path("/opt/cengine"))
    assert rt.api_key == "PKACCT1KEY0001"
    assert rt.configured is True
    assert rt.journal_path == Path("/opt/cengine/state/audit.jsonl")
    assert rt.duckdb_path == Path("/opt/cengine/data/lakehouse/cengine.duckdb")
    assert rt.systemd_unit == "cengine-account01"


def test_account02_strict_isolation_no_fallback():
    # account02 with ONLY primary creds present must NOT borrow them.
    rt = resolve_account("account02", env=ACCT1_ENV, home=Path("/opt/cengine"))
    assert rt.configured is False
    assert rt.api_key == ""  # zero fallback to the primary pair
    assert rt.journal_path == Path("/opt/cengine/state/account02/audit.jsonl")
    assert rt.systemd_unit == "cengine-account02"


def test_account02_never_inherits_live_endpoint():
    rt = resolve_account("account02", env=ACCT2_ENV, home=Path("/opt/cengine"))
    assert rt.configured is True
    assert rt.api_key == "PKACCT2KEY0002"
    # acct1 is live in this env; acct2 must default to paper, never inherit the live URL.
    assert rt.trading_base_url == "https://paper-api.alpaca.markets"
    assert rt.is_paper is True
    assert rt.environment == "paper"


def test_unknown_account_fails_closed():
    with pytest.raises(AccountResolutionError):
        resolve_account("account99", env=ACCT1_ENV)


def test_repr_masks_credentials():
    rt = resolve_account("account01", env=ACCT1_ENV)
    text = repr(rt)
    assert "acct1secret" not in text
    assert "<redacted>" in text


# ------------------------------------------------------------------------ config

def test_config_rejects_anon_on_public_bind():
    s = GatewaySettings(host="0.0.0.0", dev_allow_anon=True)
    with pytest.raises(RuntimeError):
        s.validate()


def test_config_requires_auth_when_not_anon():
    s = GatewaySettings(host="127.0.0.1", dev_allow_anon=False, supabase_url="", supabase_anon_key="")
    with pytest.raises(RuntimeError):
        s.validate()


def test_config_dev_anon_localhost_ok():
    GatewaySettings(host="127.0.0.1", dev_allow_anon=True).validate()  # no raise


def test_load_settings_rejects_unknown_account():
    with pytest.raises(RuntimeError):
        load_settings({"CENGINE_GATEWAY_ACCOUNTS": "account01,account42"})


# --------------------------------------------------------------------- redaction

@pytest.mark.parametrize("secret", [
    "PKABCDEFGH123456",
    "api_key=PKABCDEFGH123456",
    "ALPACA_SECRET_KEY: supersecretvalue123",
    "Authorization: Bearer eyJhbGciOi.payloadpart.signaturepart",
    "token=eyJabc123.def456ghi.jkl789mno",
])
def test_redaction_hides_secrets(secret):
    out = redact(secret)
    assert "supersecretvalue123" not in out
    assert "PKABCDEFGH123456" not in out
    assert "«redacted»" in out


def test_redaction_preserves_ordinary_text():
    line = "16:06:48 PORTFOLIO equity=$9,811.72 avail_cash=$9,013.72 gross_exp=$797.50"
    assert redact(line) == line


# ----------------------------------------------------------------- order preview

class _FakeBroker:
    def __init__(self, *, buying_power=10000.0, tradable=True, fractionable=True,
                 price=100.0, positions=None):
        self._bp = buying_power
        self._tradable = tradable
        self._fractionable = fractionable
        self._price = price
        self._positions = positions or []

    def account(self):
        return {"buying_power": str(self._bp), "equity": "10000", "cash": "5000"}

    def positions(self):
        return self._positions

    def asset(self, symbol):
        return {"symbol": symbol, "tradable": self._tradable,
                "fractionable": self._fractionable, "status": "active"}

    def latest_trade_price(self, symbol):
        return self._price


def _rt():
    return resolve_account("account01", env=ACCT1_ENV)


def test_preview_market_buy_ok():
    r = preview_order(_rt(), _FakeBroker(price=50.0),
                      OrderPreviewRequest(symbol="SPY", side="buy", qty=10, type="market"))
    assert r.acceptable is True
    assert r.estimated_value == 500.0
    assert r.tradable is True


def test_preview_rejects_insufficient_buying_power():
    r = preview_order(_rt(), _FakeBroker(buying_power=100.0, price=50.0),
                      OrderPreviewRequest(symbol="SPY", side="buy", qty=10, type="market"))
    assert r.acceptable is False
    assert any(c.name == "buying_power" and not c.ok for c in r.checks)


def test_preview_rejects_non_tradable():
    r = preview_order(_rt(), _FakeBroker(tradable=False),
                      OrderPreviewRequest(symbol="XXX", side="buy", qty=1, type="market"))
    assert r.acceptable is False
    assert any(c.name == "tradable" and not c.ok for c in r.checks)


def test_preview_rejects_fractional_on_non_fractionable():
    r = preview_order(_rt(), _FakeBroker(fractionable=False),
                      OrderPreviewRequest(symbol="BRK.A", side="buy", qty=0.5, type="market"))
    assert r.acceptable is False
    assert any(c.name == "fractionable" and not c.ok for c in r.checks)


def test_preview_rejects_limit_without_price():
    r = preview_order(_rt(), _FakeBroker(),
                      OrderPreviewRequest(symbol="SPY", side="buy", qty=1, type="limit"))
    assert r.acceptable is False
    assert any(c.name == "limit_price" and not c.ok for c in r.checks)


def test_preview_rejects_oversized_sell():
    positions = [{"symbol": "SPY", "qty": "5", "side": "long"}]
    r = preview_order(_rt(), _FakeBroker(positions=positions),
                      OrderPreviewRequest(symbol="SPY", side="sell", qty=10, type="market"))
    assert r.acceptable is False
    assert any(c.name == "position_available" and not c.ok for c in r.checks)


def test_preview_requires_live_confirmation_for_live_account():
    rt = resolve_account("account02", env={**ACCT2_ENV,
        "ALPACA_TRADING_BASE_URL2": "https://api.alpaca.markets"})
    r = preview_order(rt, _FakeBroker(), OrderPreviewRequest(symbol="SPY", side="buy", qty=1))
    assert r.requires_live_confirmation is True


# ---------------------------------------------------------------------- inbox

def test_inbox_idempotency(tmp_path, monkeypatch):
    rt = resolve_account("account01", env={**ACCT1_ENV, "CENGINE_STATE_DIR": str(tmp_path)},
                         home=tmp_path)
    inbox = ManualOrderInbox(rt)
    req = OrderSubmitRequest(symbol="SPY", side="buy", qty=1, type="market",
                             idempotency_key="abc12345")
    rid1, created1 = inbox.enqueue(req)
    rid2, created2 = inbox.enqueue(req)
    assert rid1 == rid2
    assert created1 is True and created2 is False
    assert len(inbox.recent()) == 1


def test_inbox_writes_fsynced_jsonl(tmp_path):
    rt = resolve_account("account01", env={**ACCT1_ENV, "CENGINE_STATE_DIR": str(tmp_path)},
                         home=tmp_path)
    inbox = ManualOrderInbox(rt)
    inbox.enqueue(OrderSubmitRequest(symbol="QQQ", side="buy", notional=500, type="market",
                                     idempotency_key="key98765"))
    assert inbox.path.exists()
    rec = inbox.recent()[0]
    assert rec["account"] == "account01"
    assert rec["order"]["symbol"] == "QQQ"
    assert rec["status"] == "enqueued"


# ---------------------------------------------- fastapi-gated app smoke (runs on OCI)

def test_snapshot_cache_roundtrip(tmp_path):
    from opsgateway.cache import SnapshotCache
    c = SnapshotCache(tmp_path)
    assert c.read("account01", "portfolio") is None
    c.write("account01", "portfolio", {"equity": 100.0})
    result = c.read("account01", "portfolio")
    assert result is not None
    payload, as_of = result
    assert payload == {"equity": 100.0}
    assert as_of > 0
    # account isolation: account02 does not see account01's snapshot
    assert c.read("account02", "portfolio") is None


def test_portfolio_serves_cached_snapshot_when_broker_unavailable(tmp_path):
    # Market closed / broker unreachable: the last broker-confirmed snapshot is served
    # back marked STALE with its capture time — persistence without fabrication.
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from opsgateway.app import create_app
    from opsgateway.cache import SnapshotCache

    cache = SnapshotCache(tmp_path)
    cache.write("account01", "portfolio",
                {"account": "account01", "environment": "paper", "equity": 9811.72, "cash": 9013.72})

    settings = GatewaySettings(host="127.0.0.1", dev_allow_anon=True, home=tmp_path)
    client = TestClient(create_app(settings))
    r = client.get("/api/trading/account01/portfolio")  # no network → broker unavailable
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "stale"
    assert body["source"] == "cache"
    assert body["data"]["equity"] == 9811.72
    assert body["as_of_ns"] and body["as_of_ns"] > 0


def test_portfolio_unavailable_when_no_cache(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from opsgateway.app import create_app

    settings = GatewaySettings(host="127.0.0.1", dev_allow_anon=True, home=tmp_path)
    client = TestClient(create_app(settings))
    r = client.get("/api/trading/account02/portfolio")  # no creds, no cache
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "unavailable"  # honest — never fabricated


def test_app_health_and_accounts_with_dev_anon():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from opsgateway.app import create_app

    settings = GatewaySettings(host="127.0.0.1", dev_allow_anon=True,
                               home=Path("/nonexistent-home-for-test"))
    app = create_app(settings)
    client = TestClient(app)

    h = client.get("/health")
    assert h.status_code == 200 and h.json()["status"] == "ok"

    # accounts route resolves even when broker/engine are unreachable (explicit states).
    a = client.get("/api/trading/accounts")
    assert a.status_code == 200
    body = a.json()
    assert {acc["account"] for acc in body["accounts"]} <= {"account01", "account02"}
    for acc in body["accounts"]:
        assert acc["broker_connected"] is False  # no network in test → honest false
