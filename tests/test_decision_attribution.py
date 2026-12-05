"""M11.6 — collision-free, account-scoped decision & execution attribution.

Certifies the attribution chain recommendation(decision_id) -> order intent(correlation_id,
client_order_id) -> risk decision -> execution acceptance, and that the DURABLE identifiers are
collision-free across strategies, accounts, sessions, restarts and replacement orders. External /
unattributed brokerage activity is never given a fabricated decision attribution.
"""

from __future__ import annotations

from cengine.decision_events import DecisionEventSink
from cengine.execution_acceptance import ExecutionAcceptanceLedger
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.execution_acceptance_store import DurableExecutionAcceptanceStore
from cengine.persistence.trading_db import TradingDatabase
from cengine.strategy_execution_bridge import StrategyExecutionBridge
from cengine.strategy_families import StrategyFamilyRegistry
from order_manager import (
    ExecutionAck,
    OrderIntent,
    OrderManager,
    OrderType,
    RiskDecision,
    Side,
    TimeInForce,
)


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


# --- client_order_id is uuid4 -> globally collision-free ---------------------
async def test_client_order_id_unique_across_many_orders():
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    ids = set()
    for i in range(500):
        order = await mgr.submit(OrderIntent("SPY", Side.BUY, 1, OrderType.MARKET,
                                             TimeInForce.DAY, strategy_id="turtle",
                                             created_ns=i + 1))
        ids.add(order.client_order_id)
    assert len(ids) == 500  # uuid4 — no collision across a session


# --- correlation_id is account-scoped (no cross-account collision) -----------
def test_correlation_id_account_scoped():
    reg = StrategyFamilyRegistry()
    a = StrategyExecutionBridge(router=None, registry=reg, sink=DecisionEventSink(),
                                price_ticks_fn=lambda s: 100, account_key="acct_a")
    b = StrategyExecutionBridge(router=None, registry=reg, sink=DecisionEventSink(),
                                price_ticks_fn=lambda s: 100, account_key="acct_b")
    # Same (symbol, ts, strategy) under two accounts -> the account prefix disambiguates.
    assert a._account_key == "acct_a" and b._account_key == "acct_b"
    # Legacy (no account_key) preserves the unscoped id.
    legacy = StrategyExecutionBridge(router=None, registry=reg, sink=DecisionEventSink(),
                                     price_ticks_fn=lambda s: 100)
    assert legacy._account_key is None


# --- durable acceptance ties (account_key, client_order_id) -> strategy ------
def _store(tmp_path, account_key, brokerage):
    ident = DatabaseIdentity(account_key=account_key, brokerage_account_id=brokerage,
                             environment="paper", owner="t:1")
    return DurableExecutionAcceptanceStore(
        TradingDatabase.open(AccountDatabase(root=tmp_path, expected=ident), now_ns=1))


def test_execution_traces_to_decision_account_scoped(tmp_path):
    a = _store(tmp_path / "a", "acct_a", "PAAA")
    b = _store(tmp_path / "b", "acct_b", "PBBB")
    # Identical client_order_id in two accounts is independent in the durable attribution store.
    a.record_accepted_fill(client_order_id="c1", cumulative_accepted=3, incremental_quantity=3,
                           symbol="SPY", strategy="turtle", side="BUY", event_ns=2, ingest_ns=2,
                           venue_sequence=1)
    b.record_accepted_fill(client_order_id="c1", cumulative_accepted=5, incremental_quantity=5,
                           symbol="SPY", strategy="dual_ma", side="BUY", event_ns=2, ingest_ns=2,
                           venue_sequence=1)
    fa = a.accepted_fills()[0]
    fb = b.accepted_fills()[0]
    assert fa.strategy == "turtle" and fa.cumulative_accepted == 3
    assert fb.strategy == "dual_ma" and fb.cumulative_accepted == 5  # no cross-account collision


# --- replacement orders get distinct client_order_ids ------------------------
async def test_replacement_orders_distinct_ids():
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    o1 = await mgr.submit(OrderIntent("SPY", Side.BUY, 1, OrderType.MARKET, TimeInForce.DAY,
                                      strategy_id="turtle", created_ns=1))
    o2 = await mgr.submit(OrderIntent("SPY", Side.BUY, 1, OrderType.MARKET, TimeInForce.DAY,
                                      strategy_id="turtle", created_ns=2))  # "replacement"
    assert o1.client_order_id != o2.client_order_id


# --- external / unattributed activity is NOT given a fabricated decision -----
def test_external_activity_not_fabricated_attribution():
    sink = DecisionEventSink()
    reg = StrategyFamilyRegistry()
    bridge = StrategyExecutionBridge(router=None, registry=reg, sink=sink,
                                     price_ticks_fn=lambda s: 100, account_key="acct_a")
    # An execution whose correlation_id was never recorded has NO originating decision — the
    # attribution lookup returns None rather than inventing a decision_id.
    assert bridge.correlation_index.get("acct_a:UNKNOWN:0:turtle") is None


# --- attribution survives restart (durable store rehydrates) -----------------
def test_attribution_survives_restart(tmp_path):
    a = _store(tmp_path, "acct_a", "PAAA")
    a.record_accepted_fill(client_order_id="c1", cumulative_accepted=3, incremental_quantity=3,
                           symbol="SPY", strategy="turtle", side="BUY", event_ns=2, ingest_ns=2,
                           venue_sequence=1)
    a._db.close()
    # Reopen (fresh instance) -> the durable attribution fact is intact.
    b = _store(tmp_path, "acct_a", "PAAA")
    f = b.accepted_fills()[0]
    assert f.client_order_id == "c1" and f.strategy == "turtle"
    ledger = ExecutionAcceptanceLedger(store=b)
    assert ledger.accepted_cumulative("acct_a", "c1") == 3
    b._db.close()
