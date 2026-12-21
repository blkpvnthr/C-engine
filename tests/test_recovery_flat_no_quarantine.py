"""Recovery must not quarantine cleanly-closed (net-zero, flat) symbols.

Live incident: account02 restarted and quarantined its ENTIRE universe. Cause — protective-exit
closes carry strategy_id='protective_exit' (not the opener), so a fully-closed symbol's durable
fills are {opener:+qty, protective_exit:-qty}: the per-strategy sums don't net to zero, but the
TOTAL nets to zero and the broker is flat. reconstruct_projections called reattribute_within_net,
which returns False when the broker has no position -> quarantine. A symbol that is durably net-zero
AND flat at the broker is cleanly closed, NOT a discrepancy: it must reattribute to flat (no
quarantine). A durable-net != 0 vanishing at the broker is still a real discrepancy -> quarantine.
"""
from __future__ import annotations

from cengine.execution_acceptance_recovery import reconstruct_projections
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.execution_acceptance_store import DurableExecutionAcceptanceStore
from cengine.persistence.trading_db import TradingDatabase
from cengine.portfolio import BrokerPosition, PositionBook
from cengine.strategy_state import StrategyStateBook

ACCOUNT = "acct_flat_recovery"


def _store(tmp_path):
    ident = DatabaseIdentity(account_key=ACCOUNT, brokerage_account_id="PAFLAT",
                             environment="paper", owner="test:1")
    db = TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=1)
    return DurableExecutionAcceptanceStore(db)


def _fill(store, coid, symbol, strategy, side, shares, px, ns):
    store.record_accepted_fill(
        client_order_id=coid, cumulative_accepted=shares, incremental_quantity=shares,
        cumulative_accepted_nanos=shares * 1_000_000_000, incremental_nanos=shares * 1_000_000_000,
        symbol=symbol, strategy=strategy, side=side, fill_price_ticks=px, event_ns=ns, ingest_ns=ns,
        venue_sequence=ns)


def test_cross_strategy_closed_symbol_is_not_quarantined(tmp_path):
    # XLU opened by apo_mean_reversion (+1) and closed by protective_exit (-1): per-strategy sums
    # don't net, but the total nets to zero and the broker is flat -> cleanly closed, no quarantine.
    store = _store(tmp_path)
    _fill(store, "o1", "XLU", "apo_mean_reversion", "BUY", 1, 1_000_000, 2)
    _fill(store, "o2", "XLU", "protective_exit", "SELL", 1, 1_010_000, 3)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((), (), 10)   # broker is FLAT (no positions)
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert "XLU" not in result.quarantined_symbols        # was quarantined before the fix
    assert state.quantity("apo_mean_reversion", "XLU") == 0   # cleanly flat, no fabricated inventory
    assert state.quantity("protective_exit", "XLU") == 0
    assert not store.is_quarantined("symbol:XLU")


def test_durable_position_vanished_at_broker_still_quarantines(tmp_path):
    # Durable net != 0 (an open with no close) but the broker holds nothing -> genuine discrepancy
    # (the position vanished externally) -> still quarantined, not silently flattened.
    store = _store(tmp_path)
    _fill(store, "o1", "SOXL", "turtle", "BUY", 5, 1_000_000, 2)   # +5, never closed
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((), (), 10)   # broker flat -> contradicts the durable +5
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert result.quarantined_symbols == ("SOXL",)
    assert store.is_quarantined("symbol:SOXL")


def test_open_position_matching_broker_reattributes(tmp_path):
    # Durable +5 and the broker holds +5 -> reattribute cleanly (no quarantine).
    store = _store(tmp_path)
    _fill(store, "o1", "AAPL", "turtle", "BUY", 5, 1_000_000, 2)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((BrokerPosition("AAPL", 5, 100),), (), 10)
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert result.quarantined_symbols == ()
    assert "AAPL" in result.reattributed_symbols
    assert book.quantity_nanos("AAPL", "turtle") == 5_000_000_000
