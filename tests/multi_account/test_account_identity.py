"""M10 Stage 2 — brokerage account-identity capture (read-only, mocked).

The execution venue must capture the verified brokerage account_number so the
runtime can (a) pin the instance to its expected account (fail-closed on mismatch)
and (b) key runtime ownership on the account rather than the API key. No live
network call is made here (that is an operator-authorized step, directive §11) —
the broker request is mocked.
"""

from __future__ import annotations

import asyncio

from cengine.execution import AccountIdentity, AlpacaExecutionVenue

PAPER = "https://paper-api.alpaca.markets"

_ACCOUNT_JSON = {
    "account_number": "PA3VERIFIED",
    "status": "ACTIVE",
    "trading_blocked": False,
    "account_blocked": False,
    "equity": "100000",
    "cash": "50000",
    "buying_power": "200000",
    "last_equity": "99000",
}


def _venue():
    return AlpacaExecutionVenue(api_key="K", secret_key="S", base_url=PAPER)


def _stub_request(payload):
    async def fake_request(method, path, body=None):  # noqa: ANN001
        assert method == "GET" and path == "/v2/account"
        return dict(payload)
    return fake_request


def test_fetch_account_identity_parses_account_number():
    venue = _venue()
    venue._request = _stub_request(_ACCOUNT_JSON)  # type: ignore[assignment]
    ident = asyncio.run(venue.fetch_account_identity())
    assert isinstance(ident, AccountIdentity)
    assert ident.account_number == "PA3VERIFIED"
    assert ident.status == "ACTIVE"
    assert ident.trading_blocked is False


def test_sync_account_captures_account_number():
    venue = _venue()
    assert venue.account_number is None  # unknown before any sync
    venue._request = _stub_request(_ACCOUNT_JSON)  # type: ignore[assignment]
    asyncio.run(venue.sync_account())
    assert venue.account_number == "PA3VERIFIED"


def test_identity_flags_trading_blocked():
    venue = _venue()
    blocked = dict(_ACCOUNT_JSON, trading_blocked=True, status="ACCOUNT_UPDATED")
    venue._request = _stub_request(blocked)  # type: ignore[assignment]
    ident = asyncio.run(venue.fetch_account_identity())
    assert ident.trading_blocked is True
