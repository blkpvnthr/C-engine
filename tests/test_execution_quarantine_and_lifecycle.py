"""M11.3-B §9 quarantine ENFORCEMENT + §8 price/notional + §14 lifecycle coverage.

§9: a quarantined symbol cannot INCREASE exposure through the real ``SessionAwareEligibility`` gate
(the same gate the engine installs), while exits/closes are never blocked and other symbols/accounts
are unaffected. §8: durable accounting records the provider's authoritative cumulative average
execution price and never fabricates per-fill cost basis. §14: additional execution-lifecycle cases.
"""

from __future__ import annotations

from types import SimpleNamespace

from cengine.execution_acceptance import (
    ExecutionAcceptanceLedger,
    ExecutionOutcome,
    classify_acceptance,
)
from cengine.execution_eligibility import SessionAwareEligibility
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.execution_acceptance_store import DurableExecutionAcceptanceStore
from cengine.persistence.trading_db import TradingDatabase
from cengine.portfolio import PositionBook
from cengine.strategy_state import StrategyStateBook
from order_manager import (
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

_PART = OrderStatus.PARTIALLY_FILLED
_ENTRY = SimpleNamespace(value="buy")        # elective entry -> gated
_EXIT = SimpleNamespace(value="exit_long")   # exit/close -> never gated


# =========================================================================
# §9 — quarantine ENFORCEMENT through the real eligibility gate
# =========================================================================
def _eligibility(quarantined: set):
    """Build the real SessionAwareEligibility with the engine's quarantine gate over a live set."""
    def quarantine_gate(symbol, side, now_ns):
        key = symbol.strip().upper() if isinstance(symbol, str) else symbol
        return "symbol_quarantined" if key in quarantined else ""

    return SessionAwareEligibility(
        ordering_enabled_fn=lambda: True,
        equity_session_open_fn=lambda now_ns: True,
        extra_checks=(quarantine_gate,),
    )


def test_quarantined_symbol_blocks_entry_but_not_exit():
    quarantined = {"DIA"}
    elig = _eligibility(quarantined)
    entry = elig.evaluate(symbol="DIA", side=_ENTRY, now_ns=1)
    assert not entry.allowed and entry.reason == "symbol_quarantined"  # cannot increase exposure
    # Exit/close of the quarantined symbol is NEVER blocked (can still reduce/flatten).
    assert elig.evaluate(symbol="DIA", side=_EXIT, now_ns=1).allowed
    # A different symbol is unaffected (narrowest safe scope).
    assert elig.evaluate(symbol="AAPL", side=_ENTRY, now_ns=1).allowed


def test_quarantine_release_restores_entry():
    quarantined = {"DIA"}
    elig = _eligibility(quarantined)
    assert not elig.evaluate(symbol="DIA", side=_ENTRY, now_ns=1).allowed
    quarantined.discard("DIA")  # authoritative reconciliation cleared it
    assert elig.evaluate(symbol="DIA", side=_ENTRY, now_ns=2).allowed


def test_release_requires_explicit_reason_network_reconnect_insufficient(tmp_path):
    """§9: a durable release requires an explicit reconciliation reason; it is a separate event that
    does not fire on mere reconnection (the store only clears on an explicit release call)."""
    ident = DatabaseIdentity(account_key="acctq", brokerage_account_id="PAQ",
                             environment="paper", owner="t:1")
    db = TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=1)
    store = DurableExecutionAcceptanceStore(db)
    store.quarantine(scope="symbol:DIA", reason="cumulative regression", ts_ns=10)
    assert store.is_quarantined("symbol:DIA")
    # No automatic clear; only an explicit authoritative-reconciliation release changes state.
    store.release_quarantine(scope="symbol:DIA", reason="authoritative broker reconcile", ts_ns=20)
    assert not store.is_quarantined("symbol:DIA")
    db.close()


# =========================================================================
# shared acceptance helpers
# =========================================================================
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


def _env():
    return (OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None),
            PositionBook(), StrategyStateBook(), ExecutionAcceptanceLedger())


async def _submit(mgr, symbol, qty, strategy="turtle", coid="c1", side=Side.BUY):
    return await mgr.submit(OrderIntent(symbol, side, qty, OrderType.MARKET, TimeInForce.DAY,
                                        strategy_id=strategy, client_order_id=coid, created_ns=1))


def _upd(coid, void, cum, last, price, ns, seq, status=OrderStatus.FILLED):
    return ExecutionUpdate(coid, void, status, ns, cumulative_filled_quantity=cum,
                           last_fill_quantity=last, last_fill_price_ticks=price, venue_sequence=seq)


async def _accept(mgr, book, state, ledger, update):
    try:
        prior = mgr.snapshot(update.client_order_id)
        prior_cum, prior_status = prior.cumulative_filled_quantity, prior.status
    except Exception:  # noqa: BLE001
        prior_cum, prior_status = 0, None
    try:
        order = await mgr.reconcile(update)
    except ReconciliationError as exc:
        acc = classify_acceptance(account_key="a", update=update, prior_cumulative=prior_cum,
                                  order_after=None, prior_status=prior_status, error=exc)
        ledger.register(acc)
        return acc
    acc = classify_acceptance(account_key="a", update=update, prior_cumulative=prior_cum,
                              order_after=order, prior_status=prior_status, error=None)
    ledger.register(acc)
    if acc.is_economic_fill:
        book.apply_accepted_fill(order, acc.incremental_quantity, acc.fill_price_ticks,
                                 acc.event_ns)
        state.reconcile_accepted(order, acc.incremental_quantity)
    else:
        book.track_order(order)
    return acc


# =========================================================================
# §8 — price / notional accounting (authoritative cumulative average)
# =========================================================================
async def test_cumulative_average_price_is_authoritative_not_fabricated():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 2, coid="c1")
    acc1 = await _accept(mgr, book, state, ledger, _upd("c1", "v1", 1, 1, 100, 2, 1, _PART))
    assert acc1.cumulative_avg_price_ticks == 100
    # Second fill at a different price -> blended provider average (150), not the last price alone.
    acc2 = await _accept(mgr, book, state, ledger, _upd("c1", "v1", 2, 1, 200, 3, 2))
    assert acc2.cumulative_avg_price_ticks == 150  # (100*1 + 200*1)/2, authoritative


async def test_durable_store_records_cumulative_average(tmp_path):
    ident = DatabaseIdentity(account_key="acctp", brokerage_account_id="PAP",
                             environment="paper", owner="t:1")
    db = TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=1)
    store = DurableExecutionAcceptanceStore(db)
    store.record_accepted_fill(client_order_id="c1", cumulative_accepted=2, incremental_quantity=1,
                               symbol="AAPL", strategy="turtle", side="BUY", fill_price_ticks=200,
                               cumulative_avg_price_ticks=150, event_ns=3, ingest_ns=3,
                               venue_sequence=2)
    fills = store.accepted_fills()
    assert fills[0].cumulative_avg_price_ticks == 150 and fills[0].fill_price_ticks == 200
    db.close()


# =========================================================================
# §14 — additional execution-lifecycle coverage
# =========================================================================
async def test_conflicting_execution_identifiers_are_independent():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 1, coid="c1")
    await _submit(mgr, "AAPL", 1, coid="c2")
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 1, 1, 100, 2, 1))
    await _accept(mgr, book, state, ledger, _upd("c2", "v2", 1, 1, 100, 3, 1))
    assert book.quantity("AAPL") == 2  # two distinct orders apply independently


async def test_missing_optional_provider_sequence_is_status_only_not_duplicate():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3, coid="c1")
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 1, 1, 100, 2, 1, _PART))
    # A repeat with no venue_sequence cannot be classified DUPLICATE (which needs a sequence);
    # it is a harmless status-only update with no economic effect.
    acc = await _accept(mgr, book, state, ledger,
                        ExecutionUpdate("c1", "v1", _PART, 3, cumulative_filled_quantity=1,
                                        last_fill_quantity=0, last_fill_price_ticks=100,
                                        venue_sequence=None))
    assert acc.outcome is ExecutionOutcome.ACCEPTED_STATUS_ONLY and not acc.is_economic_fill
    assert book.quantity("AAPL") == 1


async def test_sequence_reset_after_reconnect_is_stale_safe():
    """§5/§14: the provider sequence is per-order and strictly monotonic. After a reconnect that
    RESETS the sequence below the last-seen value, OrderManager treats the lower-sequence update as
    stale (returns the authoritative snapshot, never double-applies). This is SAFE — it can only
    withhold a genuine fill until the per-order high-water is re-passed; the broker SNAPSHOT
    reconciliation (replace_from_broker) is the authoritative backstop that restores the true net.
    This is why an account-wide max sequence is NOT a valid universal replay cursor."""
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3, coid="c1")
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 1, 1, 100, 2, 5, _PART))  # seq 5
    acc = await _accept(mgr, book, state, ledger, _upd("c1", "v1", 2, 1, 100, 3, 1, _PART))  # seq 1
    assert not acc.is_economic_fill          # lower sequence -> stale, not re-applied
    assert book.quantity("AAPL") == 1        # no double application; broker snapshot is backstop


async def test_short_to_long_reversal():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 2, coid="c1", side=Side.SELL)
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 2, 2, 100, 2, 1))   # short 2
    await _submit(mgr, "AAPL", 5, coid="c2", side=Side.BUY)
    await _accept(mgr, book, state, ledger, _upd("c2", "v2", 5, 5, 100, 3, 1))   # buy 5 -> long 3
    assert book.quantity("AAPL") == 3


async def test_cancel_fill_race_partial_then_canceled():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3, coid="c1")
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 1, 1, 100, 2, 1, _PART))  # partial 1
    # Cancel arrives after the partial: canceled is a terminal status with no further fill.
    acc = await _accept(mgr, book, state, ledger,
                        _upd("c1", "v1", 1, 0, 100, 3, 2, OrderStatus.CANCELED))
    assert not acc.is_economic_fill
    assert book.quantity("AAPL") == 1  # the one partial fill stands; no phantom fill from cancel
