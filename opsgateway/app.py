"""FastAPI application factory for the C-Engine operational gateway.

Builds the authenticated HTTP + WebSocket surface defined in models.py. Every handler
is read-only except the opt-in, default-off manual-order inbox enqueue. All engine
access is via the read-only sources; a failure anywhere degrades to an explicit
``unavailable``/``stale`` state, never a fabricated value and never engine impact.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Optional

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Path as PathParam,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import __version__
from .accounts import AccountResolutionError, AccountRuntime, resolve_account
from .cache import SnapshotCache
from .auth import Principal, _TokenVerifier, build_auth_dependency, dev_anon_principal
from .config import GatewaySettings, load_settings
from .models import (
    AccountInfo,
    AccountsResponse,
    DataState,
    Envelope,
    EngineStatus,
    HostTelemetry,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderRow,
    OrderSubmitRequest,
    OrderSubmitResponse,
    PerfHistory,
    PerfPoint,
    Portfolio,
    PositionRow,
    Watchlist,
)
from .orders import ManualOrderInbox, preview_order
from .redaction import redact
from .sources import (
    BrokerReader,
    HostReader,
    JournalReader,
    JournaldSource,
    LakehouseReader,
    SourceUnavailable,
    SystemdReader,
)

NS_PER_S = 1_000_000_000
_SYMBOL_RE = re.compile(r"\b([A-Z]{1,6})\b")


# ------------------------------------------------------------------- small helpers


def _f(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def classify_severity(message: str, priority: Optional[str]) -> str:
    """Derive a severity for terminal filtering. The engine emits no severity field,
    so combine journald PRIORITY (0-7) with log-level / blocker tokens in the text."""
    try:
        p = int(priority) if priority is not None else 6
    except (TypeError, ValueError):
        p = 6
    if p <= 3:
        return "error"
    if p == 4:
        return "warn"
    upper = message.upper()
    if "ERROR" in upper or "TRACEBACK" in upper or "EXCEPTION" in upper or "KILL" in upper:
        return "error"
    if "WARN" in upper or ">> BLOCKER=" in upper or "DEGRADED" in upper:
        return "warn"
    return "info"


# --------------------------------------------------------------------- app factory


def create_app(
    settings: Optional[GatewaySettings] = None,
    verifier: Optional[_TokenVerifier] = None,
) -> FastAPI:
    settings = settings or load_settings()
    settings.validate()

    app = FastAPI(
        title="C-Engine Operational Gateway",
        version=__version__,
        description="Read-only observability + authorized manual-order relay for the "
        "C-Engine OCI trading instances. Off the trading critical path.",
        docs_url=None,
        redoc_url=None,
        # OpenAPI schema is kept private in production (dev-anon/local only); nginx also
        # never exposes it. Defense in depth against endpoint enumeration.
        openapi_url="/openapi.json" if settings.dev_allow_anon else None,
    )
    app.state.settings = settings
    verifier = verifier or _TokenVerifier(settings)
    cache = SnapshotCache(settings.home)

    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    current_principal = build_auth_dependency(settings, verifier)

    # ---- simple in-memory per-principal rate limiter (fixed 60s window) ----------
    _rl: dict[str, deque] = defaultdict(deque)

    async def rate_limit(request: Request, principal: Principal = Depends(current_principal)) -> Principal:
        key = principal.user_id or (request.client.host if request.client else "anon")
        now = time.monotonic()
        window = _rl[key]
        while window and window[0] < now - 60:
            window.popleft()
        if len(window) >= settings.rate_limit_per_minute:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded")
        window.append(now)
        return principal

    # ---- account resolution + authorization dependency --------------------------
    def account_dep(
        account: str = PathParam(..., pattern=r"^account0[12]$"),
        principal: Principal = Depends(rate_limit),
    ) -> AccountRuntime:
        if account not in settings.accounts:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown account {account!r}")
        if not principal.may_read(account):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"not authorized for {account!r}")
        try:
            return resolve_account(account, home=settings.home)
        except AccountResolutionError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc

    # ---- exception handlers ------------------------------------------------------
    @app.exception_handler(SourceUnavailable)
    async def _source_unavailable(_: Request, exc: SourceUnavailable):
        return JSONResponse(
            status_code=200,
            content=Envelope(
                account="", state=DataState.UNAVAILABLE, detail=redact(str(exc))
            ).model_dump(),
        )

    # ================================ routes =====================================

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "service": "cengine-opsgateway", "version": __version__}

    @app.get("/api/trading/accounts", response_model=AccountsResponse)
    async def accounts(principal: Principal = Depends(rate_limit)) -> AccountsResponse:
        out: list[AccountInfo] = []
        for account_id in settings.accounts:
            if not principal.may_read(account_id):
                continue
            rt = resolve_account(account_id, home=settings.home)
            status_info = await run_in_threadpool(_engine_status, rt, settings)
            broker_ok = False
            masked_num = None
            if rt.configured:
                try:
                    acct = await run_in_threadpool(BrokerReader(rt).account)
                    broker_ok = True
                    num = acct.get("account_number")
                    masked_num = f"****{str(num)[-4:]}" if num else None
                except SourceUnavailable:
                    broker_ok = False
            out.append(AccountInfo(
                account=account_id,
                environment=rt.environment,
                configured=rt.configured,
                engine_running=status_info.running,
                broker_connected=broker_ok,
                masked_account_number=masked_num,
                label=f"{account_id} · {rt.environment.upper()}",
            ))
        return AccountsResponse(accounts=out)

    @app.get("/api/trading/{account}/portfolio", response_model=Envelope)
    async def portfolio(rt: AccountRuntime = Depends(account_dep)) -> Envelope:
        def _build() -> Portfolio:
            acct = BrokerReader(rt).account()
            equity = _f(acct.get("equity"))
            last_equity = _f(acct.get("last_equity"))
            daily = (equity - last_equity) if equity is not None and last_equity else None
            daily_pct = (daily / last_equity * 100.0) if daily is not None and last_equity else None
            lmv = _f(acct.get("long_market_value"))
            smv = _f(acct.get("short_market_value"))
            return Portfolio(
                account=rt.account_id, environment=rt.environment,
                equity=equity, last_equity=last_equity, cash=_f(acct.get("cash")),
                buying_power=_f(acct.get("buying_power")),
                daily_pnl=round(daily, 2) if daily is not None else None,
                daily_pnl_pct=round(daily_pct, 4) if daily_pct is not None else None,
                long_market_value=lmv, short_market_value=smv,
                position_market_value=(abs(lmv or 0) + abs(smv or 0)) if (lmv is not None or smv is not None) else None,
                broker_account_status=acct.get("status"),
                pattern_day_trader=acct.get("pattern_day_trader"),
            )
        try:
            data = await run_in_threadpool(_build)
        except SourceUnavailable as exc:
            # Market closed / broker unreachable / gateway restart: serve the last
            # broker-confirmed snapshot, clearly marked stale with its real capture time.
            cached = await run_in_threadpool(cache.read, rt.account_id, "portfolio")
            if cached:
                payload, as_of = cached
                return Envelope(account=rt.account_id, state=DataState.STALE, source="cache",
                                as_of_ns=as_of or None,
                                detail=f"showing last broker-confirmed snapshot (live unavailable: {redact(str(exc))})",
                                data=payload)
            raise  # no persisted snapshot yet → honest unavailable (global handler)
        payload = data.model_dump()
        await run_in_threadpool(cache.write, rt.account_id, "portfolio", payload)
        return Envelope(account=rt.account_id, state=DataState.OK, source="broker",
                        as_of_ns=time.time_ns(), data=payload)

    @app.get("/api/trading/{account}/portfolio/history", response_model=Envelope)
    async def portfolio_history(
        rt: AccountRuntime = Depends(account_dep),
        timeframe: str = Query("1M"),
    ) -> Envelope:
        period_map = {"1D": ("1D", "5Min"), "1W": ("1W", "15Min"), "1M": ("1M", "1D"),
                      "1Y": ("1A", "1D"), "ALL": ("all", "1D")}
        period, tf = period_map.get(timeframe.upper(), ("1M", "1D"))

        def _build() -> PerfHistory:
            raw = BrokerReader(rt).portfolio_history(period=period, timeframe=tf)
            ts = raw.get("timestamp") or []
            eq = raw.get("equity") or []
            pl = raw.get("profit_loss") or []
            pts = [
                PerfPoint(t=int(ts[i]), equity=float(eq[i]),
                          pnl=float(pl[i]) if i < len(pl) and pl[i] is not None else None)
                for i in range(min(len(ts), len(eq)))
                if eq[i] is not None
            ]
            return PerfHistory(account=rt.account_id, timeframe=timeframe.upper(),
                               base_value=_f(raw.get("base_value")), points=pts, synthetic=False)
        data = await run_in_threadpool(_build)
        state = DataState.OK if data.points else DataState.UNAVAILABLE
        return Envelope(account=rt.account_id, state=state, source="broker",
                        detail=None if data.points else "no portfolio history available",
                        data=data.model_dump())

    @app.get("/api/trading/{account}/positions", response_model=Envelope)
    async def positions(rt: AccountRuntime = Depends(account_dep)) -> Envelope:
        def _build() -> list[dict[str, Any]]:
            rows = []
            for p in BrokerReader(rt).positions():
                qty = _f(p.get("qty")) or 0.0
                rows.append(PositionRow(
                    symbol=p.get("symbol", "?"), asset_class=p.get("asset_class"),
                    side=p.get("side", "long"), qty=qty,
                    avg_entry_price=_f(p.get("avg_entry_price")),
                    current_price=_f(p.get("current_price")),
                    market_value=_f(p.get("market_value")), cost_basis=_f(p.get("cost_basis")),
                    unrealized_pl=_f(p.get("unrealized_pl")),
                    unrealized_plpc=_f(p.get("unrealized_plpc")),
                    unrealized_intraday_pl=_f(p.get("unrealized_intraday_pl")),
                    unrealized_intraday_plpc=_f(p.get("unrealized_intraday_plpc")),
                ).model_dump())
            return rows
        try:
            data = await run_in_threadpool(_build)
        except SourceUnavailable as exc:
            cached = await run_in_threadpool(cache.read, rt.account_id, "positions")
            if cached:
                payload, as_of = cached
                return Envelope(account=rt.account_id, state=DataState.STALE, source="cache",
                                as_of_ns=as_of or None,
                                detail=f"showing last broker-confirmed positions (live unavailable: {redact(str(exc))})",
                                data=payload)
            raise
        await run_in_threadpool(cache.write, rt.account_id, "positions", data)
        return Envelope(account=rt.account_id, state=DataState.OK, source="broker",
                        as_of_ns=time.time_ns(), data=data)

    @app.get("/api/trading/{account}/orders", response_model=Envelope)
    async def orders(
        rt: AccountRuntime = Depends(account_dep),
        status_filter: str = Query("all", alias="status"),
        limit: int = Query(200, ge=1, le=500),
    ) -> Envelope:
        def _build() -> list[dict[str, Any]]:
            rows = []
            for o in BrokerReader(rt).orders(status=status_filter, limit=limit):
                rows.append(OrderRow(
                    id=o.get("id"), client_order_id=o.get("client_order_id"),
                    created_at=o.get("created_at"), submitted_at=o.get("submitted_at"),
                    filled_at=o.get("filled_at"), symbol=o.get("symbol", "?"),
                    side=o.get("side", "?"), type=o.get("type") or o.get("order_type"),
                    time_in_force=o.get("time_in_force"),
                    requested_qty=_f(o.get("qty")) or _f(o.get("notional")),
                    filled_qty=_f(o.get("filled_qty")),
                    limit_price=_f(o.get("limit_price")), stop_price=_f(o.get("stop_price")),
                    avg_fill_price=_f(o.get("filled_avg_price")),
                    status=o.get("status", "unknown"), source="broker",
                ).model_dump())
            return rows
        data = await run_in_threadpool(_build)
        return Envelope(account=rt.account_id, state=DataState.OK, source="broker",
                        as_of_ns=time.time_ns(), data=data)

    @app.get("/api/trading/{account}/runtime/status", response_model=Envelope)
    async def runtime_status(rt: AccountRuntime = Depends(account_dep)) -> Envelope:
        data = await run_in_threadpool(_engine_status, rt, settings)
        state = DataState.OK if data.running else DataState.STALE
        return Envelope(account=rt.account_id, state=state, source="systemd+journal",
                        as_of_ns=data.last_heartbeat_ns, data=data.model_dump(),
                        detail=data.detail)

    @app.get("/api/trading/{account}/runtime/logs", response_model=Envelope)
    async def runtime_logs(
        rt: AccountRuntime = Depends(account_dep),
        lines: int = Query(300, ge=1, le=5000),
        severity: Optional[str] = Query(None),
        q: Optional[str] = Query(None),
    ) -> Envelope:
        def _build() -> list[dict[str, Any]]:
            src = JournaldSource(rt.systemd_unit)
            recs = src.history(lines=lines)
            out = []
            for r in recs:
                sev = classify_severity(r.get("message", ""), r.get("priority"))
                if severity and sev != severity.lower():
                    continue
                if q and q.lower() not in r.get("message", "").lower():
                    continue
                out.append({**r, "severity": sev, "account": rt.account_id})
            return out
        try:
            data = await run_in_threadpool(_build)
        except SourceUnavailable as exc:
            return Envelope(account=rt.account_id, state=DataState.UNAVAILABLE,
                            source="journald", detail=redact(str(exc)), data=[])
        return Envelope(account=rt.account_id, state=DataState.OK, source="journald", data=data)

    @app.get("/api/trading/{account}/strategies", response_model=Envelope)
    async def strategies(rt: AccountRuntime = Depends(account_dep)) -> Envelope:
        return await run_in_threadpool(_lakehouse_rows, rt,
            ("strategy_recommendations", "engine_decisions"),
            "ORDER BY availability_timestamp_ns DESC", 100)

    @app.get("/api/trading/{account}/risk", response_model=Envelope)
    async def risk(rt: AccountRuntime = Depends(account_dep)) -> Envelope:
        return await run_in_threadpool(_lakehouse_rows, rt,
            ("risk_decisions",), "ORDER BY availability_timestamp_ns DESC", 100)

    @app.get("/api/trading/{account}/feeds", response_model=Envelope)
    async def feeds(rt: AccountRuntime = Depends(account_dep)) -> Envelope:
        data = await run_in_threadpool(_feeds_status, rt)
        return Envelope(account=rt.account_id, state=DataState.OK, source="journal+warmup", data=data)

    @app.get("/api/trading/host", response_model=Envelope)
    async def host(principal: Principal = Depends(rate_limit)) -> Envelope:
        data = await run_in_threadpool(_host_telemetry, settings)
        return Envelope(account="host", state=DataState.OK, source="proc+systemd",
                        as_of_ns=time.time_ns(), data=data.model_dump())

    @app.get("/api/trading/assets/search", response_model=Envelope)
    async def assets_search(
        q: str = Query(..., min_length=1, max_length=12),
        principal: Principal = Depends(rate_limit),
    ) -> Envelope:
        # Verify a single symbol against account01's broker (read-only); avoids
        # downloading the full assets list on each keystroke.
        rt = resolve_account(settings.accounts[0], home=settings.home)

        def _build() -> list[dict[str, Any]]:
            try:
                a = BrokerReader(rt).asset(q.upper().strip())
            except SourceUnavailable:
                return []
            if not a or a.get("status") != "active":
                return []
            return [{"symbol": a.get("symbol"), "name": a.get("name"),
                     "exchange": a.get("exchange"), "tradable": a.get("tradable"),
                     "fractionable": a.get("fractionable"), "class": a.get("class")}]
        data = await run_in_threadpool(_build)
        return Envelope(account="assets", state=DataState.OK, source="broker", data=data)

    @app.get("/api/trading/quote", response_model=Envelope)
    async def quote(
        symbols: str = Query(..., min_length=1),
        account: str = Query("account01", pattern=r"^account0[12]$"),
        principal: Principal = Depends(rate_limit),
    ) -> Envelope:
        if account not in settings.accounts or not principal.may_read(account):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"not authorized for {account!r}")
        rt = resolve_account(account, home=settings.home)
        syms = [s for s in symbols.split(",") if s.strip()]
        data = await run_in_threadpool(BrokerReader(rt).snapshots, syms)
        any_stale = any(v.get("stale") for v in data.values()) if data else True
        return Envelope(account=account, state=DataState.STALE if any_stale else DataState.OK,
                        source="broker:data", as_of_ns=time.time_ns(), data=data)

    # ---- watchlist (per-account, gateway-local JSON) ----------------------------
    def _watchlist_path() -> Path:
        return settings.home / "state" / "gateway_watchlists.json"

    @app.get("/api/trading/watchlist", response_model=Watchlist)
    async def get_watchlist(
        account: str = Query("account01", pattern=r"^account0[12]$"),
        principal: Principal = Depends(rate_limit),
    ) -> Watchlist:
        def _read() -> list[str]:
            path = _watchlist_path()
            if not path.exists():
                return ["SPY", "QQQ", "DIA", "IWM"]
            try:
                return json.loads(path.read_text()).get(account, [])
            except (OSError, json.JSONDecodeError):
                return []
        return Watchlist(account=account, symbols=await run_in_threadpool(_read))

    @app.put("/api/trading/watchlist", response_model=Watchlist)
    async def put_watchlist(body: Watchlist, principal: Principal = Depends(rate_limit)) -> Watchlist:
        def _write() -> list[str]:
            path = _watchlist_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            current: dict[str, Any] = {}
            if path.exists():
                try:
                    current = json.loads(path.read_text())
                except (OSError, json.JSONDecodeError):
                    current = {}
            symbols = [s.upper().strip() for s in body.symbols if s.strip()][:100]
            current[body.account] = symbols
            path.write_text(json.dumps(current))
            return symbols
        return Watchlist(account=body.account, symbols=await run_in_threadpool(_write))

    # ---- order preview / submit (inbox) -----------------------------------------
    @app.post("/api/trading/{account}/orders/preview", response_model=OrderPreviewResponse)
    async def orders_preview(
        body: OrderPreviewRequest, rt: AccountRuntime = Depends(account_dep)
    ) -> OrderPreviewResponse:
        return await run_in_threadpool(preview_order, rt, BrokerReader(rt), body)

    @app.post("/api/trading/{account}/orders", response_model=OrderSubmitResponse)
    async def orders_submit(
        body: OrderSubmitRequest, rt: AccountRuntime = Depends(account_dep),
        principal: Principal = Depends(rate_limit),
    ) -> OrderSubmitResponse:
        # Explicit permission tier (fail-closed), independent of the global feature switch.
        if not principal.may_submit_order(rt.account_id, is_live=not rt.is_paper):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "missing order-submission permission")
        if not settings.enable_order_submission:
            return OrderSubmitResponse(account=rt.account_id, accepted=False, status="disabled",
                detail="manual order submission disabled (CENGINE_GATEWAY_ENABLE_ORDER_SUBMISSION)")
        # Re-validate server-side; never trust a client preview.
        pv = await run_in_threadpool(preview_order, rt, BrokerReader(rt), body)
        if not pv.acceptable:
            failed = [c.name for c in pv.checks if not c.ok]
            return OrderSubmitResponse(account=rt.account_id, accepted=False, status="rejected",
                detail=f"validation failed: {', '.join(failed)}")
        if not rt.is_paper:
            if not settings.allow_live_order_submission:
                return OrderSubmitResponse(account=rt.account_id, accepted=False, status="disabled",
                    detail="live manual orders disabled (CENGINE_GATEWAY_ALLOW_LIVE_ORDER_SUBMISSION)")
            if not body.confirm_live:
                return OrderSubmitResponse(account=rt.account_id, accepted=False, status="rejected",
                    detail="live order requires explicit confirm_live=true")
        inbox = ManualOrderInbox(rt)
        request_id, created = await run_in_threadpool(inbox.enqueue, body)
        return OrderSubmitResponse(
            account=rt.account_id, accepted=True, request_id=request_id, status="enqueued",
            detail=("enqueued for the engine to route through its execution pipeline"
                    if created else "duplicate idempotency key; original request returned"))

    @app.post("/api/trading/{account}/orders/{order_id}/cancel", response_model=OrderSubmitResponse)
    async def orders_cancel(
        order_id: str, rt: AccountRuntime = Depends(account_dep),
        principal: Principal = Depends(rate_limit),
    ) -> OrderSubmitResponse:
        # Cancellation is a mutation and must also flow through the lease-owning engine.
        if not principal.may_submit_order(rt.account_id, is_live=not rt.is_paper):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "missing order-submission permission")
        if not settings.enable_order_submission:
            return OrderSubmitResponse(account=rt.account_id, accepted=False, status="disabled",
                detail="order mutation disabled on the gateway")
        inbox = ManualOrderInbox(rt)
        body = OrderSubmitRequest(symbol="CANCEL", side="buy", type="market",
            idempotency_key=f"cancel:{order_id}", qty=0)
        # Encode a cancel as a control record (engine consumer interprets symbol=CANCEL).
        rid, created = await run_in_threadpool(inbox.enqueue, body)
        return OrderSubmitResponse(account=rt.account_id, accepted=True, request_id=rid,
            status="enqueued", detail=f"cancel request for {order_id} enqueued")

    # ================================ websockets =================================

    async def _ws_authorize(
        ws: WebSocket, account: str
    ) -> Optional[tuple[AccountRuntime, Principal]]:
        # Token transport, in order of preference:
        #  1. WebSocket subprotocol ["bearer", <token>] — browsers CAN set this (unlike the
        #     Authorization header) and it keeps the bearer OUT of the URL/query, so it never
        #     lands in an access log or browser history. This is the browser path.
        #  2. ?token= query param / Authorization header — for non-browser (service) clients.
        subprotocols = list(ws.scope.get("subprotocols") or [])
        token = ""
        echo_subprotocol: Optional[str] = None
        if "bearer" in subprotocols:
            idx = subprotocols.index("bearer")
            token = subprotocols[idx + 1] if idx + 1 < len(subprotocols) else ""
            echo_subprotocol = "bearer"
        if not token:
            token = ws.query_params.get("token") or ""
            auth = ws.headers.get("authorization", "")
            if not token and auth.lower().startswith("bearer "):
                token = auth.split(" ", 1)[1]
        # Accept (echoing the offered subprotocol) before any close so rejections are clean.
        await ws.accept(subprotocol=echo_subprotocol)
        if account not in settings.accounts:
            await ws.close(code=4404)
            return None
        if settings.dev_allow_anon:
            principal = dev_anon_principal(settings)
        else:
            try:
                principal = await run_in_threadpool(verifier.verify, token)
            except HTTPException:
                await ws.close(code=4401)
                return None
            if principal.is_anonymous:  # reject anonymous identities on the socket too
                await ws.close(code=4401)
                return None
        if not principal.may_read(account):
            await ws.close(code=4403)
            return None
        return resolve_account(account, home=settings.home), principal

    @app.websocket("/ws/trading/{account}/terminal")
    async def ws_terminal(ws: WebSocket, account: str):
        authed = await _ws_authorize(ws, account)
        if authed is None:
            return
        rt, principal = authed
        src = JournaldSource(rt.systemd_unit)
        if not src.available():
            await ws.send_json({"type": "error", "detail": "journald unavailable"})
            await ws.close(code=1011)
            return
        after_cursor = ws.query_params.get("after_cursor")
        sev_filter = (ws.query_params.get("severity") or "").lower() or None
        sym_filter = (ws.query_params.get("symbol") or "").upper() or None
        search = (ws.query_params.get("q") or "").lower() or None
        cmd = src.follow_command(after_cursor)
        await _stream_subprocess(ws, cmd, rt.account_id, sev_filter, sym_filter, search,
                                 token_exp=principal.token_exp)

    @app.websocket("/ws/trading/{account}/events")
    async def ws_events(ws: WebSocket, account: str):
        authed = await _ws_authorize(ws, account)
        if authed is None:
            return
        rt, principal = authed
        after_seq = int(ws.query_params.get("after_sequence") or 0)
        await _stream_journal_events(ws, rt, after_seq, token_exp=principal.token_exp)

    return app


# ------------------------------------------------------- aggregators (sync, threadpooled)


def _engine_status(rt: AccountRuntime, settings: GatewaySettings) -> EngineStatus:
    host = HostReader(settings.home)
    commit, tag = host.deployed_identity()
    es = EngineStatus(account=rt.account_id, environment=rt.environment,
                      deployed_commit=commit, deployed_tag=tag)
    # systemd
    try:
        sd = SystemdReader().show(rt.systemd_unit)
        es.systemd_state = sd.get("ActiveState")
        es.systemd_sub_state = sd.get("SubState")
        es.restart_count = int(sd.get("NRestarts", "0") or 0)
        pid = int(sd.get("MainPID", "0") or 0)
        if pid > 0 and es.systemd_state == "active":
            es.pid = pid
            es.uptime_seconds = SystemdReader.pid_uptime_seconds(pid)
        es.running = es.systemd_state == "active" and es.systemd_sub_state == "running"
        if not es.running:
            es.detail = f"systemd {es.systemd_state}/{es.systemd_sub_state}"
    except SourceUnavailable as exc:
        es.detail = f"systemd unavailable: {exc}"
    # journal-derived engine state / heartbeat / connectivity / reconciliation
    try:
        jr = JournalReader(rt)
        recs = jr.tail_records(max_lines=400)
        latest = jr.latest_by_kind(recs)
        if recs:
            es.last_heartbeat_ns = max((r.get("timestamp_ns") or 0) for r in recs) or None
            if es.last_heartbeat_ns:
                es.heartbeat_age_seconds = round((time.time_ns() - es.last_heartbeat_ns) / NS_PER_S, 1)
        st = latest.get("engine_state", {}).get("payload", {})
        if isinstance(st, dict):
            es.engine_state = st.get("state") or st.get("to") or st.get("new_state")
        bc = latest.get("broker_connectivity", {}).get("payload", {})
        if isinstance(bc, dict):
            es.broker_connected = bc.get("connected") if "connected" in bc else (
                bc.get("state") in ("connected", "recovered", "healthy", None))
        pm = latest.get("portfolio_metrics", {}).get("payload", {})
        if isinstance(pm, dict):
            es.reconciliation_status = pm.get("reconciliation_status") or pm.get("reconciliation")
    except SourceUnavailable:
        pass
    # feed/session from feeds aggregator (best-effort)
    try:
        feeds = _feeds_status(rt)
        es.active_feed = feeds.get("active_feed")
        es.trading_session = feeds.get("trading_session")
    except SourceUnavailable:
        pass
    return es


def _feeds_status(rt: AccountRuntime) -> dict[str, Any]:
    out: dict[str, Any] = {"account": rt.account_id, "configured_feed": rt.data_feed,
                           "active_feed": None, "trading_session": None, "warmup": None}
    # warmup_progress.json (shared engine-wide; lives at <home>/data/warmup_progress.json)
    warmup_path = rt.lakehouse_root.parent / "warmup_progress.json"
    if warmup_path.exists():
        try:
            wp = json.loads(warmup_path.read_text())
            syms = wp.get("symbols", {})
            warmed = sum(1 for v in syms.values() if v.get("status") == "warmed")
            out["warmup"] = {"warmed": warmed, "total": len(syms),
                             "membership_version": wp.get("membership_version")}
        except (OSError, json.JSONDecodeError):
            pass
    # infer active feed + session from recent journal FEED/portfolio records
    try:
        recs = JournalReader(rt).tail_records(max_lines=300)
        for r in reversed(recs):
            payload = r.get("payload")
            if isinstance(payload, dict):
                feed = payload.get("source_feed") or payload.get("feed") or payload.get("active_feed")
                if feed and not out["active_feed"]:
                    out["active_feed"] = feed
                sess = payload.get("session") or payload.get("trading_session")
                if sess and not out["trading_session"]:
                    out["trading_session"] = sess
            if out["active_feed"] and out["trading_session"]:
                break
    except SourceUnavailable:
        pass
    return out


def _lakehouse_rows(rt: AccountRuntime, views: tuple[str, ...], suffix: str, limit: int) -> Envelope:
    try:
        lh = LakehouseReader(rt)
        view = lh.first_existing(*views)
        if view is None:
            return Envelope(account=rt.account_id, state=DataState.UNAVAILABLE,
                            source="duckdb", detail=f"no view among {views}", data=[])
        rows = lh.query(f"SELECT * FROM {view} {suffix} LIMIT {int(limit)}")
        # JSON-safe: stringify non-serializable values.
        for row in rows:
            for k, v in list(row.items()):
                if hasattr(v, "isoformat"):
                    row[k] = v.isoformat()
                elif isinstance(v, (bytes, bytearray)):
                    row[k] = v.decode("utf-8", "replace")
        return Envelope(account=rt.account_id, state=DataState.OK, source=f"duckdb:{view}", data=rows)
    except SourceUnavailable as exc:
        return Envelope(account=rt.account_id, state=DataState.UNAVAILABLE,
                        source="duckdb", detail=redact(str(exc)), data=[])


def _host_telemetry(settings: GatewaySettings) -> HostTelemetry:
    host = HostReader(settings.home)
    t = HostTelemetry()
    try:
        t.hostname = host.hostname()
        t.uptime_seconds = host.uptime_seconds()
        import os as _os
        t.cpu_count = _os.cpu_count()
        t.cpu_percent = host.cpu_percent()
        l1, l5, l15 = host.loadavg()
        t.load_1, t.load_5, t.load_15 = l1, l5, l15
        mem = host.meminfo()
        t.mem_total_bytes = mem.get("MemTotal")
        t.mem_available_bytes = mem.get("MemAvailable")
        if t.mem_total_bytes and t.mem_available_bytes:
            t.mem_used_percent = round(100.0 * (1 - t.mem_available_bytes / t.mem_total_bytes), 1)
        total, free = host.disk()
        t.disk_total_bytes, t.disk_free_bytes = total, free
        if total:
            t.disk_used_percent = round(100.0 * (1 - free / total), 1)
        t.deployed_commit, t.deployed_tag = host.deployed_identity()
    except SourceUnavailable:
        pass
    return t


# ------------------------------------------------------------- websocket streamers


async def _stream_subprocess(ws: WebSocket, cmd: list[str], account: str,
                             sev_filter, sym_filter, search,
                             token_exp: Optional[int] = None) -> None:
    """Stream a ``journalctl -f`` subprocess to the websocket with bounded backpressure.

    When ``token_exp`` is set, the socket is terminated (4401) once the caller's token
    expires, so an authenticated stream can never outlive its token.
    """
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
    dropped = {"n": 0}

    async def reader():
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            try:
                obj = json.loads(raw.decode("utf-8", "replace"))
                frame = JournaldSource.normalize(obj)
            except (json.JSONDecodeError, ValueError):
                continue
            sev = classify_severity(frame.get("message", ""), frame.get("priority"))
            if sev_filter and sev != sev_filter:
                continue
            msg = frame.get("message", "")
            if search and search not in msg.lower():
                continue
            if sym_filter and sym_filter not in msg.upper():
                continue
            frame.update({"type": "log", "severity": sev, "account": account})
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                dropped["n"] += 1  # backpressure: drop + report, never block the engine's journal

    reader_task = asyncio.create_task(reader())
    try:
        while True:
            if token_exp is not None and time.time() >= token_exp:
                await ws.send_json({"type": "session_expired"})
                await ws.close(code=4401)
                break
            try:
                frame = await asyncio.wait_for(queue.get(), timeout=15)
                await ws.send_json(frame)
            except asyncio.TimeoutError:
                await ws.send_json({"type": "heartbeat", "ts_ns": time.time_ns(),
                                    "dropped": dropped["n"]})
            if reader_task.done() and queue.empty():
                await ws.send_json({"type": "eof"})
                break
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        reader_task.cancel()
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=3)
        except (ProcessLookupError, asyncio.TimeoutError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass


async def _stream_journal_events(ws: WebSocket, rt: AccountRuntime, after_seq: int,
                                 token_exp: Optional[int] = None) -> None:
    """Poll the audit JSONL and push new structured records (sequence-aware recovery).

    Terminates the socket (4401) when the caller's token expires (``token_exp``)."""
    last_seq = after_seq
    try:
        while True:
            if token_exp is not None and time.time() >= token_exp:
                await ws.send_json({"type": "session_expired"})
                await ws.close(code=4401)
                break
            try:
                recs = await run_in_threadpool(JournalReader(rt).tail_records, 500)
            except SourceUnavailable as exc:
                await ws.send_json({"type": "unavailable", "detail": redact(str(exc))})
                await asyncio.sleep(3)
                continue
            new = [r for r in recs if (r.get("sequence") or 0) > last_seq]
            for r in new:
                last_seq = max(last_seq, r.get("sequence") or 0)
                payload = r.get("payload")
                await ws.send_json({
                    "type": "event", "account": rt.account_id,
                    "sequence": r.get("sequence"), "kind": r.get("kind"),
                    "timestamp_ns": r.get("timestamp_ns"),
                    "payload": json.loads(redact(json.dumps(payload, default=str))),
                })
            if not new:
                await ws.send_json({"type": "heartbeat", "last_sequence": last_seq,
                                    "ts_ns": time.time_ns()})
            await asyncio.sleep(1.0)
    except (WebSocketDisconnect, RuntimeError):
        pass
