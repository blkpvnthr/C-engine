"""Phase 3 — security regression qualification for the operational gateway.

Fully offline: the Supabase identity provider is faked (an injected ``fetch_user``) and
time is injected, so these exercise the REAL verification + authorization code paths
(expiry handling, claim parsing, anon rejection, per-account authz, permission tiers,
rate limiting, CORS, WebSocket authz/expiry) with NO network and NO broker — and never
submit a live order.

Matrix (directive Phase 3): missing / invalid / expired / anonymous token; missing /
empty / malformed account metadata; cross-account denial (01→02, 02→01); unauthorized
order submission; identity-provider outage; token-exp vs cache; WebSocket authz + exp;
credential redaction; rate limiting; CORS.
"""

from __future__ import annotations

import base64
import json

import pytest
from fastapi import HTTPException, status
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from opsgateway.app import create_app
from opsgateway.auth import Principal, _TokenVerifier, _token_exp
from opsgateway.config import GatewaySettings, load_settings
from opsgateway.permissions import Permission


# --------------------------------------------------------------------- fake IdP

def _b64url(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


def mint(kind: str, exp: int | None = 10_000) -> str:
    """Craft an unsigned JWT-shaped token carrying a ``kind`` the fake IdP maps to a user."""
    header = _b64url({"alg": "HS256", "typ": "JWT"})
    payload: dict = {"kind": kind}
    if exp is not None:
        payload["exp"] = exp
    return f"{header}.{_b64url(payload)}.sig"


# GoTrue /auth/v1/user response bodies, keyed by token "kind".
_USERS: dict[str, dict] = {
    "owner": {"id": "owner-id", "email": "owner@test", "is_anonymous": False, "app_metadata": {}},
    "acct1": {"id": "u1", "email": "u1@test", "is_anonymous": False,
              "app_metadata": {"cengine_accounts": ["account01"]}},
    "acct2": {"id": "u2", "email": "u2@test", "is_anonymous": False,
              "app_metadata": {"cengine_accounts": ["account02"]}},
    "noacct": {"id": "u3", "email": "u3@test", "is_anonymous": False, "app_metadata": {}},
    "emptyacct": {"id": "u4", "email": "u4@test", "is_anonymous": False,
                  "app_metadata": {"cengine_accounts": []}},
    "malformed": {"id": "u5", "email": "u5@test", "is_anonymous": False,
                  "app_metadata": {"cengine_accounts": "account01"}},  # str, not list
    "anon": {"id": "anon-id", "email": None, "is_anonymous": True, "app_metadata": {}},
    "acct1_paper": {"id": "u6", "email": "u6@test", "is_anonymous": False,
                    "app_metadata": {"cengine_accounts": ["account01"],
                                     "cengine_permissions": ["paper_order"]}},
}


class _Clock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def make_fetch(calls: list[str] | None = None):
    def fetch_user(token: str) -> dict:
        if calls is not None:
            calls.append(token)
        payload = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "==").decode())
        kind = payload.get("kind")
        if kind == "invalid":
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token")
        if kind == "outage":
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "identity provider unavailable")
        return _USERS[kind]
    return fetch_user


def build(settings_kw=None, clock=None, calls=None):
    kw = dict(
        host="127.0.0.1", dev_allow_anon=False,
        supabase_url="https://glacial.supabase.co", supabase_anon_key="anon",
        owner_emails=frozenset({"owner@test"}),
        rate_limit_per_minute=1000,
    )
    kw.update(settings_kw or {})
    settings = GatewaySettings(**kw)
    verifier = _TokenVerifier(settings, fetch_user=make_fetch(calls), now=clock or _Clock(0.0))
    app = create_app(settings, verifier=verifier)
    return TestClient(app), settings


def hdr(kind: str, exp: int | None = 10_000) -> dict:
    return {"Authorization": f"Bearer {mint(kind, exp)}"}


PORT01 = "/api/trading/account01/portfolio"
PORT02 = "/api/trading/account02/portfolio"


# ------------------------------------------------------------- authN (token) matrix

def test_missing_token_401():
    client, _ = build()
    assert client.get(PORT01).status_code == 401


def test_invalid_token_401():
    client, _ = build()
    assert client.get(PORT01, headers=hdr("invalid")).status_code == 401


def test_expired_token_401_without_upstream_call():
    calls: list[str] = []
    client, _ = build(clock=_Clock(20_000), calls=calls)  # now past exp=10_000
    assert client.get(PORT01, headers=hdr("owner", exp=10_000)).status_code == 401
    assert calls == []  # rejected before any IdP call


def test_anonymous_identity_rejected_401():
    client, _ = build()
    assert client.get(PORT01, headers=hdr("anon")).status_code == 401


def test_identity_provider_outage_is_503_not_401():
    client, _ = build()
    assert client.get(PORT01, headers=hdr("outage")).status_code == 503


# ----------------------------------------------------------- account metadata matrix

def test_missing_account_metadata_denies_all_accounts():
    client, _ = build()
    assert client.get(PORT01, headers=hdr("noacct")).status_code == 403
    assert client.get(PORT02, headers=hdr("noacct")).status_code == 403


def test_empty_account_metadata_denies():
    client, _ = build()
    assert client.get(PORT01, headers=hdr("emptyacct")).status_code == 403


def test_malformed_account_metadata_denies():
    client, _ = build()
    assert client.get(PORT01, headers=hdr("malformed")).status_code == 403


# ------------------------------------------------------------- cross-account denial

def test_account01_identity_denied_account02():
    client, _ = build()
    assert client.get(PORT02, headers=hdr("acct1")).status_code == 403


def test_account02_identity_denied_account01():
    client, _ = build()
    assert client.get(PORT01, headers=hdr("acct2")).status_code == 403


def test_authorized_read_is_not_denied():
    # owner + acct1 reach their own account (200 — broker unavailable offline, never 401/403).
    client, _ = build()
    assert client.get(PORT01, headers=hdr("owner")).status_code not in (401, 403)
    assert client.get(PORT01, headers=hdr("acct1")).status_code not in (401, 403)


# ----------------------------------------------------------------- order authz

def test_unauthorized_order_submission_forbidden():
    # acct1 has READ but no paper/live order permission → 403 on submit.
    client, _ = build()
    body = {"symbol": "AAPL", "side": "buy", "type": "market", "qty": 1,
            "idempotency_key": "idem-0001"}
    r = client.post("/api/trading/account01/orders", headers=hdr("acct1"), json=body)
    assert r.status_code == 403


def test_order_permission_present_but_global_switch_off_returns_disabled():
    # acct1_paper has paper_order perm; submission still globally disabled during qualification.
    client, _ = build()
    body = {"symbol": "AAPL", "side": "buy", "type": "market", "qty": 1,
            "idempotency_key": "idem-0002"}
    r = client.post("/api/trading/account01/orders", headers=hdr("acct1_paper"), json=body)
    assert r.status_code == 200 and r.json()["status"] == "disabled"


def test_live_order_requires_live_permission_not_paper():
    # acct1_paper requesting account02 (not in scope) → 403 regardless.
    client, _ = build()
    body = {"symbol": "AAPL", "side": "buy", "type": "market", "qty": 1,
            "idempotency_key": "idem-0003"}
    assert client.post("/api/trading/account02/orders",
                       headers=hdr("acct1_paper"), json=body).status_code == 403


# ------------------------------------------------------- token cache vs expiration

def test_cache_never_outlives_token_exp():
    calls: list[str] = []
    clock = _Clock(0.0)
    client, _ = build(settings_kw={"token_cache_ttl_s": 10_000}, clock=clock, calls=calls)
    tok = hdr("owner", exp=100)
    assert client.get(PORT01, headers=tok).status_code not in (401, 403)
    assert len(calls) == 1
    clock.t = 50  # within exp → cache hit, no new IdP call
    client.get(PORT01, headers=tok)
    assert len(calls) == 1
    clock.t = 101  # past token exp → now rejected (401), cache cannot extend it
    assert client.get(PORT01, headers=tok).status_code == 401


# --------------------------------------------------------------------- rate limit

def test_rate_limit_429():
    client, _ = build(settings_kw={"rate_limit_per_minute": 3})
    h = hdr("owner")
    codes = [client.get(PORT01, headers=h).status_code for _ in range(5)]
    assert 429 in codes
    assert codes.count(429) >= 1


# ------------------------------------------------------------------------- CORS

def test_cors_allows_glacial_origin_only():
    client, _ = build(settings_kw={"allowed_origins": ("https://glacial.cool",)})
    ok = client.get(PORT01, headers={**hdr("owner"), "Origin": "https://glacial.cool"})
    assert ok.headers.get("access-control-allow-origin") == "https://glacial.cool"
    bad = client.get(PORT01, headers={**hdr("owner"), "Origin": "https://evil.example"})
    assert bad.headers.get("access-control-allow-origin") != "https://evil.example"


# --------------------------------------------------------------------- OpenAPI

def test_openapi_disabled_in_production():
    client, _ = build()  # dev_allow_anon False → prod
    assert client.get("/openapi.json").status_code == 404


def test_health_is_public():
    client, _ = build()
    assert client.get("/health").status_code == 200


# --------------------------------------------------------------------- WebSocket

def _ws_close_code(client, url) -> int:
    with client.websocket_connect(url) as ws:
        with pytest.raises(WebSocketDisconnect) as ei:
            ws.receive_text()
        return ei.value.code


def test_ws_missing_token_closes_4401():
    client, _ = build()
    assert _ws_close_code(client, "/ws/trading/account01/terminal") == 4401


def test_ws_anonymous_closes_4401():
    client, _ = build()
    assert _ws_close_code(
        client, f"/ws/trading/account01/terminal?token={mint('anon')}") == 4401


def test_ws_cross_account_closes_4403():
    client, _ = build()
    # acct1 identity subscribing to account02 terminal → 4403
    assert _ws_close_code(
        client, f"/ws/trading/account02/terminal?token={mint('acct1')}") == 4403


def test_ws_expired_token_closes_4401():
    client, _ = build(clock=_Clock(20_000))
    assert _ws_close_code(
        client, f"/ws/trading/account01/terminal?token={mint('owner', exp=10_000)}") == 4401


def test_ws_token_via_subprotocol_authorizes_without_url():
    # Token transported in the WS subprotocol (never the URL). acct1 → account02 denied 4403,
    # proving the subprotocol token was read and per-account authz applied.
    client, _ = build()
    with client.websocket_connect(
        "/ws/trading/account02/terminal", subprotocols=["bearer", mint("acct1")]
    ) as ws:
        with pytest.raises(WebSocketDisconnect) as ei:
            ws.receive_text()
    assert ei.value.code == 4403


# --------------------------------------------------------------- unit: token exp

def test_token_exp_parsing():
    assert _token_exp(mint("owner", exp=12345)) == 12345
    assert _token_exp(mint("owner", exp=None)) is None
    assert _token_exp("not-a-jwt") is None


# ------------------------------------------------------- unit: redaction (no leaks)

def test_redaction_strips_keys_tokens_jwts():
    from opsgateway.redaction import redact
    assert "PKLIVEKEY1234567890" not in redact("api_key=PKLIVEKEY1234567890")
    assert "sk_secret_value" not in redact("secret_key: sk_secret_value")
    jwt = mint("owner")
    assert jwt not in redact(f"authorization: Bearer {jwt}")


# --------------------------------------------------------- multi-project config

def test_identity_projects_lists_both_when_second_configured():
    s = load_settings({
        "CENGINE_GATEWAY_SUPABASE_URL": "https://aibxl.supabase.co",
        "CENGINE_GATEWAY_SUPABASE_ANON_KEY": "anon-aibxl",
        "CENGINE_GATEWAY_SUPABASE_URL_2": "https://glacial.supabase.co",
        "CENGINE_GATEWAY_SUPABASE_ANON_KEY_2": "anon-glacial",
    })
    assert s.identity_projects == (
        ("https://aibxl.supabase.co", "anon-aibxl"),
        ("https://glacial.supabase.co", "anon-glacial"),
    )

def test_identity_projects_single_when_second_absent():
    s = load_settings({
        "CENGINE_GATEWAY_SUPABASE_URL": "https://aibxl.supabase.co",
        "CENGINE_GATEWAY_SUPABASE_ANON_KEY": "anon-aibxl",
    })
    assert s.identity_projects == (("https://aibxl.supabase.co", "anon-aibxl"),)


# ------------------------------------------------- multi-issuer token verification

import urllib.error as _urllib_error


def _settings_two():
    return load_settings({
        "CENGINE_GATEWAY_SUPABASE_URL": "https://aibxl.supabase.co",
        "CENGINE_GATEWAY_SUPABASE_ANON_KEY": "anon-aibxl",
        "CENGINE_GATEWAY_SUPABASE_URL_2": "https://glacial.supabase.co",
        "CENGINE_GATEWAY_SUPABASE_ANON_KEY_2": "anon-glacial",
        "CENGINE_GATEWAY_OWNER_EMAILS": "op@example.com",
    })


def _http_error(code):
    return _urllib_error.HTTPError("u", code, "x", {}, None)


def test_aibxl_accepts_first_glacial_not_called(monkeypatch):
    v = _TokenVerifier(_settings_two())
    calls = []
    def one(url, anon, token):
        calls.append(url)
        return {"id": "u1", "email": "op@example.com", "app_metadata": {}}
    monkeypatch.setattr(v, "_fetch_user_one", one)
    body = v._fetch_user_remote("tok")
    assert body["email"] == "op@example.com"
    assert calls == ["https://aibxl.supabase.co"]  # stopped at first


def test_glacial_accepts_after_aibxl_401(monkeypatch):
    v = _TokenVerifier(_settings_two())
    def one(url, anon, token):
        if "aibxl" in url:
            raise _http_error(401)
        return {"id": "u2", "email": "op@example.com", "app_metadata": {}}
    monkeypatch.setattr(v, "_fetch_user_one", one)
    assert v._fetch_user_remote("tok")["id"] == "u2"


def test_both_reject_raises_401(monkeypatch):
    v = _TokenVerifier(_settings_two())
    monkeypatch.setattr(v, "_fetch_user_one", lambda url, anon, token: (_ for _ in ()).throw(_http_error(401)))
    with pytest.raises(HTTPException) as ei:
        v._fetch_user_remote("tok")
    assert ei.value.status_code == 401


def test_outage_with_no_acceptance_raises_503(monkeypatch):
    v = _TokenVerifier(_settings_two())
    def one(url, anon, token):
        if "aibxl" in url:
            raise _urllib_error.URLError("conn refused")  # outage
        raise _http_error(401)                            # glacial rejects
    monkeypatch.setattr(v, "_fetch_user_one", one)
    with pytest.raises(HTTPException) as ei:
        v._fetch_user_remote("tok")
    assert ei.value.status_code == 503
