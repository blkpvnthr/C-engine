"""Pydantic request/response models — the canonical gateway API contract (OpenAPI)."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class DataState(str, Enum):
    """Freshness/availability of a payload. The UI must surface non-OK states."""

    OK = "ok"
    STALE = "stale"
    UNAVAILABLE = "unavailable"


class Envelope(BaseModel):
    """Uniform wrapper so the UI can always render honest state, never fabricate."""

    account: str
    state: DataState = DataState.OK
    as_of_ns: Optional[int] = Field(default=None, description="source event time (ns since epoch)")
    source: str = Field(default="", description="origin: broker|duckdb|journal|systemd|...")
    detail: Optional[str] = Field(default=None, description="why stale/unavailable")
    data: Any = None


class AccountInfo(BaseModel):
    account: str
    environment: str  # paper | live
    configured: bool
    engine_running: bool
    broker_connected: bool
    masked_account_number: Optional[str] = None
    label: str


class AccountsResponse(BaseModel):
    accounts: list[AccountInfo]


class Portfolio(BaseModel):
    account: str
    environment: str
    equity: Optional[float] = None
    last_equity: Optional[float] = None
    cash: Optional[float] = None
    buying_power: Optional[float] = None
    daily_pnl: Optional[float] = None
    daily_pnl_pct: Optional[float] = None
    long_market_value: Optional[float] = None
    short_market_value: Optional[float] = None
    position_market_value: Optional[float] = None
    currency: str = "USD"
    broker_account_status: Optional[str] = None
    pattern_day_trader: Optional[bool] = None


class PositionRow(BaseModel):
    symbol: str
    asset_class: Optional[str] = None
    side: str  # long | short
    qty: float
    avg_entry_price: Optional[float] = None
    current_price: Optional[float] = None
    market_value: Optional[float] = None
    cost_basis: Optional[float] = None
    unrealized_pl: Optional[float] = None
    unrealized_plpc: Optional[float] = None
    unrealized_intraday_pl: Optional[float] = None
    unrealized_intraday_plpc: Optional[float] = None


class OrderRow(BaseModel):
    id: Optional[str] = None
    client_order_id: Optional[str] = None
    created_at: Optional[str] = None
    submitted_at: Optional[str] = None
    filled_at: Optional[str] = None
    symbol: str
    side: str
    type: Optional[str] = None
    time_in_force: Optional[str] = None
    requested_qty: Optional[float] = None
    filled_qty: Optional[float] = None
    limit_price: Optional[float] = None
    stop_price: Optional[float] = None
    avg_fill_price: Optional[float] = None
    status: str
    source: str = "broker"  # broker | manual-gateway


class PerfPoint(BaseModel):
    t: int  # unix seconds
    equity: float
    pnl: Optional[float] = None


class PerfHistory(BaseModel):
    account: str
    timeframe: str
    base_value: Optional[float] = None
    points: list[PerfPoint] = Field(default_factory=list)
    synthetic: bool = False  # ALWAYS false; we never fabricate — flag exists to prove it


class EngineStatus(BaseModel):
    account: str
    environment: str
    systemd_state: Optional[str] = None  # active | activating | failed | inactive
    systemd_sub_state: Optional[str] = None  # running | auto-restart | dead | failed
    engine_state: Optional[str] = None  # EngineStateMachine state from journal/audit
    running: bool = False
    pid: Optional[int] = None
    uptime_seconds: Optional[int] = None
    restart_count: Optional[int] = None
    last_heartbeat_ns: Optional[int] = None
    heartbeat_age_seconds: Optional[float] = None
    broker_connected: Optional[bool] = None
    reconciliation_status: Optional[str] = None
    active_feed: Optional[str] = None
    trading_session: Optional[str] = None
    deployed_commit: Optional[str] = None
    deployed_tag: Optional[str] = None
    detail: Optional[str] = None


class HostTelemetry(BaseModel):
    hostname: Optional[str] = None
    uptime_seconds: Optional[int] = None
    cpu_count: Optional[int] = None
    cpu_percent: Optional[float] = None
    load_1: Optional[float] = None
    load_5: Optional[float] = None
    load_15: Optional[float] = None
    mem_total_bytes: Optional[int] = None
    mem_available_bytes: Optional[int] = None
    mem_used_percent: Optional[float] = None
    disk_total_bytes: Optional[int] = None
    disk_free_bytes: Optional[int] = None
    disk_used_percent: Optional[float] = None
    deployed_commit: Optional[str] = None
    deployed_tag: Optional[str] = None


class OrderPreviewRequest(BaseModel):
    symbol: str
    side: str  # buy | sell
    qty: Optional[float] = None  # share quantity (shares mode)
    notional: Optional[float] = None  # dollar amount (notional mode)
    type: str = "market"  # market | limit | stop | stop_limit
    time_in_force: str = "day"
    limit_price: Optional[float] = None
    stop_price: Optional[float] = None
    extended_hours: bool = False


class PreviewCheck(BaseModel):
    name: str
    ok: bool
    detail: str


class OrderPreviewResponse(BaseModel):
    account: str
    environment: str
    symbol: str
    side: str
    tradable: bool
    fractionable: Optional[bool] = None
    estimated_price: Optional[float] = None
    estimated_value: Optional[float] = None
    buying_power: Optional[float] = None
    checks: list[PreviewCheck] = Field(default_factory=list)
    acceptable: bool  # all hard checks passed → submission allowed
    requires_live_confirmation: bool = False
    warnings: list[str] = Field(default_factory=list)


class OrderSubmitRequest(OrderPreviewRequest):
    idempotency_key: str = Field(..., min_length=8, description="client-generated unique key")
    confirm_live: bool = False  # must be true to enqueue a live (acct02) order


class OrderSubmitResponse(BaseModel):
    account: str
    accepted: bool
    request_id: Optional[str] = None
    status: str  # enqueued | rejected | disabled
    detail: str


class WatchlistItem(BaseModel):
    symbol: str
    note: Optional[str] = None


class Watchlist(BaseModel):
    account: str
    symbols: list[str] = Field(default_factory=list)
