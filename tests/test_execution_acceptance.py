"""M11.3 — canonical execution acceptance, idempotency and account-scoped identity.

Exercises the REAL economic components — `OrderManager.reconcile` (canonical cumulative-fill
authority), `classify_acceptance`, `ExecutionAcceptanceLedger`, `PositionBook.apply_accepted_fill`
and `StrategyStateBook.reconcile_accepted` — composed exactly as the engine's `reconcile_execution`
chokepoint composes them, so duplicate/stale/status-only/rejected updates cannot double-apply or
corrupt economic state.
"""

from __future__ import annotations

from cengine.execution_acceptance import (
    ExecutionAcceptanceLedger,
    ExecutionOutcome,
    classify_acceptance,
)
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


class _ApproveRisk:
    def evaluate(self, intent):
        return RiskDecision(True, "d", "v", intent.created_ns, approved_quantity=intent.quantity)


class _AckVenue:
    """Minimal venue: acknowledges orders (no auto-fill) so the test controls every fill."""

    def __init__(self) -> None:
        self._n = 0

    async def submit(self, intent):
        self._n += 1
        return ExecutionAck(intent.client_order_id, f"v{self._n}", intent.created_ns or 1)

    async def cancel(self, **k):
        return None


def _env():
    mgr = OrderManager(risk_engine=_ApproveRisk(), venue=_AckVenue(), on_audit=None)
    return mgr, PositionBook(), StrategyStateBook(), ExecutionAcceptanceLedger()


async def _submit(mgr, symbol, qty, strategy="turtle", coid="c1", side=Side.BUY):
    intent = OrderIntent(symbol, side, qty, OrderType.MARKET, TimeInForce.DAY,
                         strategy_id=strategy, client_order_id=coid, created_ns=1)
    return await mgr.submit(intent)


def _upd(coid, void, cum, last, price, ns, seq, status=OrderStatus.FILLED):
    return ExecutionUpdate(coid, void, status, ns, cumulative_filled_quantity=cum,
                           last_fill_quantity=last, last_fill_price_ticks=price, venue_sequence=seq)


_PART = OrderStatus.PARTIALLY_FILLED


async def _accept(mgr, book, state, ledger, update, account_key="account01"):
    """Mirror of MarketEngine.reconcile_execution (the real chokepoint logic)."""
    try:
        prior = mgr.snapshot(update.client_order_id)
    except Exception:  # noqa: BLE001
        prior = None
    prior_cum = prior.cumulative_filled_quantity if prior is not None else 0
    prior_status = prior.status if prior is not None else None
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
        state.reconcile_accepted(order, acc.incremental_quantity)
    else:
        book.track_order(order)
    return acc


# 1/6 initial + final accepted fill ----------------------------------------
async def test_initial_accepted_fill():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3)
    acc = await _accept(mgr, book, state, ledger, _upd("c1", "v1", 3, 3, 100, 2, 1))
    assert acc.outcome is ExecutionOutcome.ACCEPTED_FILL and acc.incremental_quantity == 3
    assert book.quantity("AAPL") == 3 and state.quantity("turtle", "AAPL") == 3


# 2/3 duplicate (repeated identical) does NOT double-apply ------------------
async def test_duplicate_fill_does_not_double_apply():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3)
    u = _upd("c1", "v1", 3, 3, 100, 2, 1)
    await _accept(mgr, book, state, ledger, u)
    acc2 = await _accept(mgr, book, state, ledger, u)                 # exact replay
    assert acc2.outcome is ExecutionOutcome.DUPLICATE
    assert book.quantity("AAPL") == 3 and state.quantity("turtle", "AAPL") == 3   # unchanged
    assert ledger.accepted_cumulative("account01", "c1") == 3


# 4 status-only (no new fill) ----------------------------------------------
async def test_status_only_update_has_no_economic_effect():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3)
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 1, 1, 100, 2, 1, _PART))   # partial 1
    acc = await _accept(mgr, book, state, ledger,
                        _upd("c1", "v1", 1, 0, 100, 3, 2, _PART))   # status only, still open
    assert acc.outcome is ExecutionOutcome.ACCEPTED_STATUS_ONLY and acc.incremental_quantity == 0
    assert book.quantity("AAPL") == 1 and state.quantity("turtle", "AAPL") == 1


# 5/6 multiple partial fills -> canonical incrementals ----------------------
async def test_multiple_partial_fills_sum_to_total():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3)
    for i, (cum, last) in enumerate([(1, 1), (2, 1), (3, 1)], start=1):
        status = OrderStatus.FILLED if cum == 3 else _PART
        acc = await _accept(mgr, book, state, ledger,
                            _upd("c1", "v1", cum, last, 100, i + 1, i, status))
        assert acc.incremental_quantity == 1
    assert book.quantity("AAPL") == 3 and state.quantity("turtle", "AAPL") == 3


# 7/8 stale / out-of-order (lower sequence) is ignored ----------------------
async def test_stale_out_of_order_update_ignored():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3)
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 3, 3, 100, 5, 3))   # full, seq 3
    acc = await _accept(mgr, book, state, ledger, _upd("c1", "v1", 2, 1, 100, 2, 2))  # older seq 2
    assert acc.outcome in (ExecutionOutcome.DUPLICATE, ExecutionOutcome.STALE)
    assert book.quantity("AAPL") == 3    # unchanged


# 9 cumulative regression -> REJECTED + quarantined -------------------------
async def test_cumulative_regression_is_rejected_and_quarantined():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 3)
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 3, 3, 100, 5, 3))
    acc = await _accept(mgr, book, state, ledger, _upd("c1", "v1", 2, 1, 100, 6, 4))  # cum back
    assert acc.outcome is ExecutionOutcome.REJECTED and acc.reason
    assert book.quantity("AAPL") == 3    # prior state unchanged (no economic effect)
    assert ledger.is_quarantined("account01", "c1")


# 13 long-to-short reversal via accepted fills ------------------------------
async def test_reversal_via_accepted_fills():
    mgr, book, state, ledger = _env()
    await _submit(mgr, "AAPL", 2, coid="c1")
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 2, 2, 100, 2, 1))   # long 2
    await _submit(mgr, "AAPL", 5, coid="c2", side=Side.SELL)
    await _accept(mgr, book, state, ledger, _upd("c2", "v2", 5, 5, 100, 3, 1))   # sell 5 -> short 3
    assert book.quantity("AAPL") == -3


# 21 account01/account02 execution identity isolation -----------------------
def test_account_scoped_identity_isolation():
    ledger = ExecutionAcceptanceLedger()

    def _mk(account):
        class _O:
            class intent:
                symbol = "AAPL"
                strategy_id = "turtle"
                side = Side.BUY
            cumulative_filled_quantity = 3
            status = OrderStatus.FILLED
        upd = _upd("c1", "v1", 3, 3, 100, 2, 1)
        return classify_acceptance(account_key=account, update=upd, prior_cumulative=0,
                                   order_after=_O(), prior_status=None, error=None)

    a1 = _mk("account01")
    a2 = _mk("account02")
    ledger.register(a1)
    # Same client_order_id in a DIFFERENT account is independent (not already-applied).
    assert ledger.already_applied("account01", "c1", 3) is True
    assert ledger.already_applied("account02", "c1", 3) is False
    ledger.register(a2)
    assert ledger.accepted_cumulative("account02", "c1") == 3


# 30 original DIA defect still fixed, now through the acceptance path --------
async def test_dia_defect_fixed_through_acceptance_path():
    mgr, book, state, ledger = _env()
    book.replace_from_broker((BrokerPosition("DIA", 2, 100),), (), 1)   # 2 unattributed
    await _submit(mgr, "DIA", 1, coid="c1")
    await _accept(mgr, book, state, ledger, _upd("c1", "v1", 1, 1, 100, 2, 1))  # strategy +1 -> 3
    assert book.quantity("DIA") == 3 and book.quantity("DIA", "turtle") == 1
    book.replace_from_broker((BrokerPosition("DIA", 3, 100),), (), 3)   # reconcile -> no divergence
    assert book.quantity("DIA") == 3 and book.unattributed("DIA") == 2
