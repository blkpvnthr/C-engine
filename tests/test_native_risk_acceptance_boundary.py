"""M11.3-B §11 — direct Python <-> native C++ RiskEngine boundary under the acceptance contract.

Exercises the REAL ``_cengine_native.RiskEngine`` (not a stub), both through the production
``NativeRiskAdapter`` and directly, to prove that native exposure — a fresh projection of the
fill-updated ``PositionBook`` on every ``evaluate`` — reflects an accepted fill once and is NOT
double-counted by a duplicate / status-only / rejected update. Covers accepted fill, duplicate,
status-only, partial fills, reversal, rejected update and restart-reconstruction exposure.
"""

from __future__ import annotations

import time

import pytest

_cengine_native = pytest.importorskip("_cengine_native")

from cengine.execution_acceptance import (  # noqa: E402
    ExecutionAcceptanceLedger,
    ExecutionOutcome,
    classify_acceptance,
)
from cengine.execution_acceptance_recovery import reconstruct_projections  # noqa: E402
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity  # noqa: E402
from cengine.persistence.execution_acceptance_store import (  # noqa: E402
    DurableExecutionAcceptanceStore,
)
from cengine.persistence.trading_db import TradingDatabase  # noqa: E402
from cengine.portfolio import AccountSnapshot, AccountState, BrokerPosition  # noqa: E402
from cengine.strategy_state import StrategyStateBook  # noqa: E402
from market_data.alpaca_stream import QuoteEvent  # noqa: E402
from native_adapters import NativeRiskAdapter, RuntimeState  # noqa: E402
from order_manager import (  # noqa: E402
    ExecutionAck,
    ExecutionUpdate,
    OrderIntent,
    OrderManager,
    OrderStatus,
    OrderType,
    ReconciliationError,
    RiskDecision,
    Side,
    TimeInForce,
)

PRICE = 1_000_000  # $100.00 at scale 10_000
_PART = OrderStatus.PARTIALLY_FILLED


class _ApproveRisk:
    def evaluate(self, intent):
        return RiskDecision(True, "d", "v", intent.created_ns, approved_quantity=intent.quantity)


class _AckVenue:
    def __init__(self):
        self._n = 0

    async def submit(self, intent):
        self._n += 1
        return ExecutionAck(intent.client_order_id, f"v{self._n}", intent.created_ns or 1)

    async def cancel(self, **k):
        return None


def _quote(sym, ns):
    return QuoteEvent(symbol=sym, timestamp_ns=ns, bid_price_ticks=PRICE - 100, bid_size=500,
                      bid_exchange="V", ask_price_ticks=PRICE + 100, ask_size=500, ask_exchange="V",
                      conditions=(), tape="C", sequence=1, received_ns=ns)


def _state(symbols=("AAPL",)):
    ns = time.time_ns()
    st = RuntimeState()
    st.account = AccountState()
    st.account.replace_from_broker(AccountSnapshot(
        cash_ticks=10_000_000_000, buying_power_ticks=10_000_000_000,
        equity_ticks=10_000_000_000, realized_pnl_ticks=0, updated_ns=1))
    for sym in symbols:
        st.quotes[sym] = _quote(sym, ns)
    return st, ns


def _upd(coid, void, cum, last, price, ns, seq, status=OrderStatus.FILLED):
    return ExecutionUpdate(coid, void, status, ns, cumulative_filled_quantity=cum,
                           last_fill_quantity=last, last_fill_price_ticks=price, venue_sequence=seq)


async def _submit(mgr, symbol, qty, strategy="turtle", coid="c1", side=Side.BUY):
    intent = OrderIntent(symbol, side, qty, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id=strategy, client_order_id=coid, created_ns=1)
    return await mgr.submit(intent)


async def _accept(mgr, book, ledger, update, account_key="account01"):
    """In-memory acceptance chokepoint feeding the shared PositionBook (= state.positions)."""
    try:
        prior = mgr.snapshot(update.client_order_id)
        prior_cum, prior_status = prior.cumulative_filled_quantity, prior.status
    except Exception:  # noqa: BLE001
        prior_cum, prior_status = 0, None
    try:
        order = await mgr.reconcile(update)
    except ReconciliationError as exc:
        acc = classify_acceptance(account_key=account_key, update=update,
                                  prior_cumulative=prior_cum, order_after=None,
                                  prior_status=prior_status, error=exc)
        ledger.register(acc)
        return acc
    acc = classify_acceptance(account_key=account_key, update=update, prior_cumulative=prior_cum,
                              order_after=order, prior_status=prior_status, error=None)
    ledger.register(acc)
    if acc.is_economic_fill:
        book.apply_accepted_fill(order, acc.incremental_quantity, acc.fill_price_ticks,
                                 acc.event_ns)
    else:
        book.track_order(order)
    return acc


def _native_projected_position(state, symbol, side, qty, ns):
    """Drive the RAW native RiskEngine with exposure sourced from the fill-updated PositionBook and
    return its projected_position — the authoritative native view of the position."""
    engine = _cengine_native.RiskEngine()
    req = _cengine_native.RiskRequest()
    req.order_id = int(ns % 2_000_000_000) + 1
    req.symbol = symbol
    req.side = _cengine_native.Side.BUY if side is Side.BUY else _cengine_native.Side.SELL
    req.quantity = qty
    req.price_ticks = PRICE
    m = _cengine_native.RiskMarketState()
    m.symbol = symbol
    m.bid_ticks = PRICE - 100
    m.ask_ticks = PRICE + 100
    m.timestamp_ns = ns
    req.market = m
    acct = _cengine_native.RiskAccountState()
    acct.position = state.positions.quantity(symbol)  # <-- fill-derived exposure
    acct.cash_ticks = 10_000_000_000
    acct.buying_power_ticks = 10_000_000_000
    acct.gross_exposure_ticks = 0
    req.account = acct
    req.open_orders = _cengine_native.OpenOrderRiskState()
    req.now_ns = ns
    return engine.evaluate(req).projected_position


def _native_position(state, symbol, ns):
    """The native-visible CURRENT position, derived from a valid BUY-1 probe (the native engine
    rejects a zero-quantity order, so a 0 probe cannot read the position)."""
    return _native_projected_position(state, symbol, Side.BUY, 1, ns) - 1


# --- accepted fill reaches native exposure; duplicate does NOT double it ----
async def test_native_exposure_reflects_fill_once(tmp_path):
    st, ns = _state()
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    ledger = ExecutionAcceptanceLedger()
    await _submit(mgr, "AAPL", 5, coid="c1")
    await _accept(mgr, st.positions, ledger, _upd("c1", "v1", 5, 5, PRICE, ns + 1, 1))
    assert st.positions.quantity("AAPL") == 5
    # Raw native engine: a further BUY 1 projects 5 + 1 = 6 (exposure reflects the fill once).
    assert _native_projected_position(st, "AAPL", Side.BUY, 1, ns + 2) == 6

    # DUPLICATE delivery -> PositionBook unchanged -> native projection unchanged (no double count).
    acc = await _accept(mgr, st.positions, ledger, _upd("c1", "v1", 5, 5, PRICE, ns + 3, 1))
    assert acc.outcome is ExecutionOutcome.DUPLICATE
    assert st.positions.quantity("AAPL") == 5
    assert _native_projected_position(st, "AAPL", Side.BUY, 1, ns + 4) == 6


# --- full production NativeRiskAdapter accepts against fill-derived exposure --
async def test_native_adapter_boundary_after_fill(tmp_path):
    st, ns = _state()
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    ledger = ExecutionAcceptanceLedger()
    await _submit(mgr, "AAPL", 5, coid="c1")
    await _accept(mgr, st.positions, ledger, _upd("c1", "v1", 5, 5, PRICE, ns + 1, 1))
    risk = NativeRiskAdapter(state=st)
    decision = risk.evaluate(OrderIntent("AAPL", Side.BUY, 1, OrderType.MARKET, TimeInForce.DAY,
                                         client_order_id="c2", created_ns=ns + 2))
    assert isinstance(decision, RiskDecision) and decision.approved  # real native engine accepted


# --- status-only + partial fills reflected exactly once --------------------
async def test_native_exposure_partial_fills_and_status_only(tmp_path):
    st, ns = _state()
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    ledger = ExecutionAcceptanceLedger()
    await _submit(mgr, "AAPL", 3, coid="c1")
    await _accept(mgr, st.positions, ledger, _upd("c1", "v1", 1, 1, PRICE, ns + 1, 1, _PART))
    assert _native_position(st, "AAPL", ns + 2) == 1
    # Status-only (same cumulative) -> no economic change.
    acc = await _accept(mgr, st.positions, ledger, _upd("c1", "v1", 1, 0, PRICE, ns + 3, 2, _PART))
    assert not acc.is_economic_fill
    assert _native_position(st, "AAPL", ns + 4) == 1
    # Final partial -> 3.
    await _accept(mgr, st.positions, ledger, _upd("c1", "v1", 3, 2, PRICE, ns + 5, 3))
    assert _native_position(st, "AAPL", ns + 6) == 3


# --- reversal + rejected update at the native boundary ---------------------
async def test_native_exposure_reversal_and_rejection(tmp_path):
    st, ns = _state()
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    ledger = ExecutionAcceptanceLedger()
    await _submit(mgr, "AAPL", 2, coid="c1")
    await _accept(mgr, st.positions, ledger, _upd("c1", "v1", 2, 2, PRICE, ns + 1, 1))
    await _submit(mgr, "AAPL", 5, coid="c2", side=Side.SELL)
    await _accept(mgr, st.positions, ledger, _upd("c2", "v2", 5, 5, PRICE, ns + 2, 1))
    assert st.positions.quantity("AAPL") == -3
    assert _native_position(st, "AAPL", ns + 3) == -3

    # A cumulative regression on c2 is REJECTED; native exposure stays at -3 (no corruption).
    acc = await _accept(mgr, st.positions, ledger, _upd("c2", "v2", 4, 1, PRICE, ns + 4, 2))
    assert acc.outcome is ExecutionOutcome.REJECTED
    assert _native_position(st, "AAPL", ns + 5) == -3


# --- restart reconstruction yields the same native exposure ----------------
def test_native_exposure_after_restart_reconstruction(tmp_path):
    ident = DatabaseIdentity(account_key="acct_nat", brokerage_account_id="PANAT",
                             environment="paper", owner="t:1")
    db = TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=1)
    store = DurableExecutionAcceptanceStore(db)
    store.record_accepted_fill(client_order_id="c1", cumulative_accepted=4, incremental_quantity=4,
                               symbol="AAPL", strategy="turtle", side="BUY", fill_price_ticks=PRICE,
                               cumulative_avg_price_ticks=PRICE, event_ns=2, ingest_ns=2,
                               venue_sequence=1)
    # Fresh runtime: broker net restored, then attribution reconstructed from durable facts.
    st, ns = _state()
    st.positions.replace_from_broker((BrokerPosition("AAPL", 4, PRICE),), (), 10)
    reconstruct_projections(store=store, position_book=st.positions,
                            strategy_state=StrategyStateBook(), now_ns=ns)
    assert st.positions.quantity("AAPL") == 4
    # Native exposure projects the reconstructed position (a further BUY 1 -> 5).
    assert _native_projected_position(st, "AAPL", Side.BUY, 1, ns + 1) == 5
    db.close()
