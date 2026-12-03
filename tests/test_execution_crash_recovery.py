"""M11.3-B — durable cross-restart crash recovery (directive §6/§7/§12/§13).

Uses REAL isolated DuckDB databases and FRESH runtime instances (the "restart" closes the
DuckDB file and rebuilds every in-memory component from the persisted state — a process
restart is never simulated by clearing a Python dict). Includes a subprocess-based abrupt
``os._exit`` termination against an isolated database.

The composed stack is the real one: ``OrderManager`` (canonical cumulative-fill authority),
``classify_acceptance``, a durable-store-backed ``ExecutionAcceptanceLedger``, ``PositionBook``,
``StrategyStateBook`` and the ``reconstruct_projections`` recovery pass — wired exactly as the
engine chokepoint + startup recovery wire them.
"""

from __future__ import annotations

import os
import subprocess
import sys

from cengine.execution_acceptance import (
    ExecutionAcceptanceLedger,
    ExecutionOutcome,
    classify_acceptance,
)
from cengine.execution_acceptance_recovery import reconstruct_projections
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.execution_acceptance_store import (
    PROJECTION_POSITION_BOOK,
    PROJECTION_STRATEGY_STATE,
    DurableExecutionAcceptanceStore,
)
from cengine.persistence.trading_db import TradingDatabase
from cengine.portfolio import BrokerPosition, PositionBook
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

ACCOUNT = "acct_recovery"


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


def _db(tmp_path):
    ident = DatabaseIdentity(account_key=ACCOUNT, brokerage_account_id="PAREC",
                             environment="paper", owner="test:1")
    return TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=1)


def _upd(coid, void, cum, last, price, ns, seq, status=OrderStatus.FILLED):
    return ExecutionUpdate(coid, void, status, ns, cumulative_filled_quantity=cum,
                           last_fill_quantity=last, last_fill_price_ticks=price, venue_sequence=seq)


async def _submit(mgr, symbol, qty, strategy="turtle", coid="c1", side=Side.BUY):
    intent = OrderIntent(symbol, side, qty, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id=strategy, client_order_id=coid, created_ns=1)
    return await mgr.submit(intent)


async def _durable_accept(mgr, book, state, ledger, store, update, account_key=ACCOUNT):
    """Mirror of the durable MarketEngine.reconcile_execution chokepoint.

    prior_cumulative is max(OrderManager-known, durable accepted) so a replay AFTER restart (when
    OrderManager has forgotten the order) is still classified DUPLICATE/STALE and never re-applied.
    """
    try:
        prior = mgr.snapshot(update.client_order_id)
        prior_cum = prior.cumulative_filled_quantity
        prior_status = prior.status
    except Exception:  # noqa: BLE001
        prior_cum, prior_status = 0, None
    prior_cum = max(prior_cum, store.accepted_cumulative(update.client_order_id))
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
    ledger.register(acc)  # durably persists the accepted fact BEFORE projections
    if acc.is_economic_fill:
        book.apply_accepted_fill(order, acc.incremental_quantity, acc.fill_price_ticks,
                                 acc.event_ns)
        store.mark_projection_applied(
            projection=PROJECTION_POSITION_BOOK, client_order_id=acc.client_order_id,
            cumulative_accepted=acc.cumulative_accepted, applied_ns=acc.event_ns)
        state.reconcile_accepted(order, acc.incremental_quantity)
        store.mark_projection_applied(
            projection=PROJECTION_STRATEGY_STATE, client_order_id=acc.client_order_id,
            cumulative_accepted=acc.cumulative_accepted, applied_ns=acc.event_ns)
    else:
        book.track_order(order)
    return acc


# 3/4 durable acceptance persists before projection; reconstruct after restart --------------
async def test_cross_restart_reconstructs_attribution_and_inventory(tmp_path):
    db = _db(tmp_path)
    store = DurableExecutionAcceptanceStore(db)
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    book, state = PositionBook(), StrategyStateBook()
    ledger = ExecutionAcceptanceLedger(store=store)

    await _submit(mgr, "AAPL", 3, strategy="turtle", coid="c1")
    await _durable_accept(mgr, book, state, ledger, store, _upd("c1", "v1", 2, 2, 100, 2, 1,
                                                                OrderStatus.PARTIALLY_FILLED))
    await _durable_accept(mgr, book, state, ledger, store, _upd("c1", "v1", 3, 1, 100, 3, 2))
    assert book.quantity("AAPL") == 3 and book.quantity("AAPL", "turtle") == 3
    assert state.quantity("turtle", "AAPL") == 3
    db.close()  # <-- CRASH: abandon all in-memory state; DuckDB file persists

    # RESTART: brand-new instances rebuilt purely from the persisted database.
    db2 = _db(tmp_path)
    store2 = DurableExecutionAcceptanceStore(db2)
    book2, state2 = PositionBook(), StrategyStateBook()
    ledger2 = ExecutionAcceptanceLedger(store=store2)  # rehydrates idempotency from the DB
    # Broker is authoritative for the net on restart (startup_reconcile -> replace_from_broker).
    book2.replace_from_broker((BrokerPosition("AAPL", 3, 100),), (), 10)
    assert book2.quantity("AAPL", "turtle") == 0  # attribution not yet rebuilt (cold)

    result = reconstruct_projections(store=store2, position_book=book2,
                                     strategy_state=state2, now_ns=20)
    assert result.reattributed_symbols == ("AAPL",)
    assert book2.quantity("AAPL") == 3                 # net unchanged (broker-authoritative)
    assert book2.quantity("AAPL", "turtle") == 3       # attribution rebuilt from durable facts
    assert book2.unattributed("AAPL") == 0
    assert state2.quantity("turtle", "AAPL") == 3      # inventory rebuilt
    assert ledger2.accepted_cumulative(ACCOUNT, "c1") == 3  # idempotency rehydrated
    assert not store2.incomplete_projections((PROJECTION_POSITION_BOOK, PROJECTION_STRATEGY_STATE))
    db2.close()


# 7 repeated provider delivery during recovery does not double-apply -----------------------
async def test_replayed_update_after_restart_does_not_double_apply(tmp_path):
    db = _db(tmp_path)
    store = DurableExecutionAcceptanceStore(db)
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    book, state = PositionBook(), StrategyStateBook()
    ledger = ExecutionAcceptanceLedger(store=store)
    await _submit(mgr, "AAPL", 3, coid="c1")
    await _durable_accept(mgr, book, state, ledger, store, _upd("c1", "v1", 3, 3, 100, 2, 1))
    db.close()

    # RESTART with a FRESH OrderManager (which has forgotten the order) + broker net.
    db2 = _db(tmp_path)
    store2 = DurableExecutionAcceptanceStore(db2)
    mgr2 = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    book2, state2 = PositionBook(), StrategyStateBook()
    ledger2 = ExecutionAcceptanceLedger(store=store2)
    book2.replace_from_broker((BrokerPosition("AAPL", 3, 100),), (), 10)
    reconstruct_projections(store=store2, position_book=book2, strategy_state=state2, now_ns=20)
    assert book2.quantity("AAPL", "turtle") == 3

    # The provider re-delivers the SAME fill after restart. Durable prior_cumulative makes it a
    # no-op: incremental <= 0 -> not an economic fill -> no double application.
    await _submit(mgr2, "AAPL", 3, coid="c1")  # fresh working order to let reconcile proceed
    acc = await _durable_accept(mgr2, book2, state2, ledger2, store2,
                                _upd("c1", "v1", 3, 3, 100, 30, 1))
    assert acc.outcome in (ExecutionOutcome.DUPLICATE, ExecutionOutcome.ACCEPTED_STATUS_ONLY)
    assert not acc.is_economic_fill
    assert book2.quantity("AAPL") == 3 and book2.quantity("AAPL", "turtle") == 3  # unchanged
    assert state2.quantity("turtle", "AAPL") == 3
    db2.close()


# 10 quarantine persists across restart ----------------------------------------------------
async def test_quarantine_survives_restart(tmp_path):
    db = _db(tmp_path)
    store = DurableExecutionAcceptanceStore(db)
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    book, state = PositionBook(), StrategyStateBook()
    ledger = ExecutionAcceptanceLedger(store=store)
    await _submit(mgr, "AAPL", 3, coid="c1")
    await _durable_accept(mgr, book, state, ledger, store, _upd("c1", "v1", 3, 3, 100, 5, 3))
    # Cumulative regression -> ReconciliationError -> REJECTED -> durable quarantine.
    acc = await _durable_accept(mgr, book, state, ledger, store, _upd("c1", "v1", 2, 1, 100, 6, 4))
    assert acc.outcome is ExecutionOutcome.REJECTED
    assert store.is_quarantined("order:c1") is True
    db.close()

    db2 = _db(tmp_path)
    store2 = DurableExecutionAcceptanceStore(db2)
    ledger2 = ExecutionAcceptanceLedger(store=store2)
    assert store2.is_quarantined("order:c1") is True            # persisted
    assert ledger2.is_quarantined(ACCOUNT, "c1") is True        # rehydrated into the cache
    db2.close()


# contradictory attribution -> symbol quarantined, not fabricated --------------------------
async def test_recovery_quarantines_contradictory_attribution(tmp_path):
    db = _db(tmp_path)
    store = DurableExecutionAcceptanceStore(db)
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    book, state = PositionBook(), StrategyStateBook()
    ledger = ExecutionAcceptanceLedger(store=store)
    await _submit(mgr, "AAPL", 5, coid="c1")
    await _durable_accept(mgr, book, state, ledger, store, _upd("c1", "v1", 5, 5, 100, 2, 1))
    db.close()

    # RESTART but the broker now shows only 2 shares (position externally reduced). Durable
    # attribution (5) is NOT contained in the net (2) -> quarantine, do NOT fabricate ownership.
    db2 = _db(tmp_path)
    store2 = DurableExecutionAcceptanceStore(db2)
    book2, state2 = PositionBook(), StrategyStateBook()
    book2.replace_from_broker((BrokerPosition("AAPL", 2, 100),), (), 10)
    result = reconstruct_projections(store=store2, position_book=book2, strategy_state=state2,
                                     now_ns=20)
    assert result.quarantined_symbols == ("AAPL",)
    assert store2.is_quarantined("symbol:AAPL") is True
    assert book2.quantity("AAPL") == 2 and book2.quantity("AAPL", "turtle") == 0  # unattributed
    assert book2.unattributed("AAPL") == 2
    assert state2.quantity("turtle", "AAPL") == 0  # inventory NOT fabricated
    db2.close()


# 1 subprocess abrupt termination against an isolated DB -----------------------------------
_CHILD = """
import asyncio, os, sys
# Replicate conftest.py: make this worktree authoritative over the editable-install finder
# that would otherwise shadow cengine.* with the original checkout (which lacks these modules).
_ROOT = {root!r}
sys.path.insert(0, _ROOT)
sys.meta_path[:] = [f for f in sys.meta_path
                    if not ((type(f).__module__ or "").startswith("_editable_skbc")
                            or "skbuild" in (type(f).__module__ or ""))]
from cengine.execution_acceptance import ExecutionAcceptanceLedger
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.execution_acceptance_store import DurableExecutionAcceptanceStore
from cengine.persistence.trading_db import TradingDatabase
from cengine.portfolio import PositionBook
from cengine.strategy_state import StrategyStateBook
from order_manager import (ExecutionAck, ExecutionUpdate, OrderIntent, OrderManager, OrderStatus,
                           OrderType, RiskDecision, Side, TimeInForce)

class R:
    def evaluate(self, i):
        return RiskDecision(True, "d", "v", i.created_ns, approved_quantity=i.quantity)
class V:
    def __init__(self): self.n=0
    async def submit(self,i):
        self.n+=1; return ExecutionAck(i.client_order_id, "v%d"%self.n, i.created_ns or 1)
    async def cancel(self, **k): return None

async def go():
    ident = DatabaseIdentity(account_key="acct_recovery", brokerage_account_id="PAREC",
                             environment="paper", owner="child:1")
    db = TradingDatabase.open(AccountDatabase(root={tmp!r}, expected=ident), now_ns=1)
    store = DurableExecutionAcceptanceStore(db)
    mgr = OrderManager(risk_engine=R(), venue=V(), on_audit=None)
    ledger = ExecutionAcceptanceLedger(store=store)
    intent = OrderIntent("AAPL", Side.BUY, 4, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id="turtle", client_order_id="c1", created_ns=1)
    await mgr.submit(intent)
    prior = mgr.snapshot("c1")
    from cengine.execution_acceptance import classify_acceptance
    upd = ExecutionUpdate("c1","v1",OrderStatus.FILLED,2,cumulative_filled_quantity=4,
                          last_fill_quantity=4,last_fill_price_ticks=100,venue_sequence=1)
    order = await mgr.reconcile(upd)
    acc = classify_acceptance(account_key="acct_recovery", update=upd, prior_cumulative=0,
                              order_after=order, prior_status=prior.status, error=None)
    ledger.register(acc)  # durable fact written + fsync by DuckDB
    sys.stdout.write("WROTE"); sys.stdout.flush()
    os._exit(9)  # ABRUPT: no close(), no cleanup, no graceful shutdown

asyncio.run(go())
"""


def test_subprocess_abrupt_termination_preserves_durable_facts(tmp_path):
    root = str((os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    script = _CHILD.format(root=root, tmp=str(tmp_path))
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                          timeout=120)
    assert "WROTE" in proc.stdout
    assert proc.returncode == 9  # died via os._exit, not a graceful shutdown

    # Parent reopens the SAME isolated DB: the durable fact survived the abrupt kill.
    ident = DatabaseIdentity(account_key=ACCOUNT, brokerage_account_id="PAREC",
                             environment="paper", owner="parent:1")
    db = TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=100)
    store = DurableExecutionAcceptanceStore(db)
    assert store.accepted_cumulative("c1") == 4
    assert store.already_applied("c1", 4) is True
    book, state = PositionBook(), StrategyStateBook()
    book.replace_from_broker((BrokerPosition("AAPL", 4, 100),), (), 200)
    reconstruct_projections(store=store, position_book=book, strategy_state=state, now_ns=300)
    assert book.quantity("AAPL", "turtle") == 4 and state.quantity("turtle", "AAPL") == 4
    db.close()
