"""Recovery honors the broker API as authoritative for the net: a symbol the broker reports as flat
is flat — it is reconciled to flat (no quarantine), never blocked from trading.

Live incident: account02 restarted and quarantined its ENTIRE universe. Two durable shapes both led
to quarantine against a flat broker:
  * cross-strategy close — opened by apo_mean_reversion (+1), closed by protective_exit (-1): the
    per-strategy nets don't cancel but the TOTAL nets to zero (a recorded close);
  * unrecorded close — opened (+5) and later flattened via the broker-snapshot reconcile path, which
    writes no execution-acceptance, so the durable net stays +5 even though the broker is flat.
Both are flat at the broker = zero exposure. reconstruct_projections called reattribute_within_net,
which returns False when the broker holds no position -> quarantine. The broker (the API) is
authoritative: flat at the broker means flat. Only a NON-ZERO broker net whose durable attribution is
not contained within it (opposite direction, or attribution exceeding the net) is a genuine
contradiction that could mis-size an order -> quarantine. A resolved symbol that a prior pass had
durably quarantined has that stale quarantine released.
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


# ── broker flat -> reconcile to flat (never quarantine) ──────────────────────────────────────

def test_cross_strategy_closed_symbol_reconciles_to_flat(tmp_path):
    # XLU opened by apo_mean_reversion (+1) and closed by protective_exit (-1): per-strategy sums
    # don't net, but the total nets to zero and the broker is flat -> reconciled to flat, no quarantine.
    store = _store(tmp_path)
    _fill(store, "o1", "XLU", "apo_mean_reversion", "BUY", 1, 1_000_000, 2)
    _fill(store, "o2", "XLU", "protective_exit", "SELL", 1, 1_010_000, 3)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((), (), 10)   # broker is FLAT (no positions)
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert "XLU" not in result.quarantined_symbols
    assert "XLU" in result.reconciled_flat_symbols
    assert state.quantity("apo_mean_reversion", "XLU") == 0   # flat, no fabricated inventory
    assert state.quantity("protective_exit", "XLU") == 0
    assert not store.is_quarantined("symbol:XLU")


def test_unrecorded_close_broker_flat_reconciles_to_flat(tmp_path):
    # SOXL opened +5 and never closed in the durable store (closed via the broker-snapshot path, no
    # acceptance written), but the broker holds nothing. The API is authoritative: flat = zero
    # exposure -> reconcile to flat, no quarantine, no fabricated inventory (not even the +5 leg).
    store = _store(tmp_path)
    _fill(store, "o1", "SOXL", "turtle", "BUY", 5, 1_000_000, 2)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((), (), 10)   # broker flat
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert "SOXL" not in result.quarantined_symbols
    assert "SOXL" in result.reconciled_flat_symbols
    assert state.quantity("turtle", "SOXL") == 0
    assert not store.is_quarantined("symbol:SOXL")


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


def test_attribution_exceeding_nonzero_broker_net_still_quarantines(tmp_path):
    # Durable attribution +5 but the broker holds only +2: the attribution is NOT contained in the
    # non-zero broker net (3 shares vanished via an untracked path). This CAN mis-size an order ->
    # genuine contradiction -> quarantine. The broker net is non-zero, so this is not a flat symbol.
    store = _store(tmp_path)
    _fill(store, "o1", "TSLL", "turtle", "BUY", 5, 1_000_000, 2)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((BrokerPosition("TSLL", 2, 100),), (), 10)   # broker holds only +2
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert result.quarantined_symbols == ("TSLL",)
    assert "TSLL" not in result.reconciled_flat_symbols
    assert store.is_quarantined("symbol:TSLL")


# ── self-healing: a stale durable quarantine from a prior buggy pass is released ─────────────

def test_stale_quarantine_on_flat_symbol_is_released(tmp_path):
    # NVDL was durably quarantined by the pre-fix recovery pass (unrecorded close, broker flat). The
    # fixed recovery reconciles it to flat AND releases the stale quarantine so it is tradable again.
    store = _store(tmp_path)
    store.quarantine(scope="symbol:NVDL", reason="pre-fix wrongful quarantine", ts_ns=1)
    assert store.is_quarantined("symbol:NVDL")
    _fill(store, "o1", "NVDL", "turtle", "BUY", 3, 1_000_000, 2)   # open, no recorded close
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((), (), 10)   # broker flat
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert not store.is_quarantined("symbol:NVDL")          # stale quarantine cleared
    assert "NVDL" in result.released_quarantines
    assert "NVDL" not in result.quarantined_symbols


def test_stale_quarantine_on_reattributed_symbol_is_released(tmp_path):
    # A held position that reattributes cleanly within the broker net is demonstrably consistent;
    # any stale quarantine on it is released too.
    store = _store(tmp_path)
    store.quarantine(scope="symbol:AAPL", reason="pre-fix wrongful quarantine", ts_ns=1)
    _fill(store, "o1", "AAPL", "turtle", "BUY", 5, 1_000_000, 2)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((BrokerPosition("AAPL", 5, 100),), (), 10)
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert not store.is_quarantined("symbol:AAPL")
    assert "AAPL" in result.released_quarantines


def test_genuine_contradiction_quarantine_is_not_released(tmp_path):
    # TSLL is durably quarantined AND durable +5 is not contained in the broker's +2 -> a real,
    # unresolved contradiction. It must STAY quarantined (not released) — self-healing never clears
    # an unresolved contradiction.
    store = _store(tmp_path)
    store.quarantine(scope="symbol:TSLL", reason="prior contradiction", ts_ns=1)
    _fill(store, "o1", "TSLL", "turtle", "BUY", 5, 1_000_000, 2)
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((BrokerPosition("TSLL", 2, 100),), (), 10)
    result = reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=20)
    assert store.is_quarantined("symbol:TSLL")
    assert "TSLL" not in result.released_quarantines
    assert result.quarantined_symbols == ("TSLL",)
