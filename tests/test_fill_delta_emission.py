"""P0 regression: fill events must carry the per-fill delta + side.

gold.build_position_outcomes reconstructs realized outcomes (and thus supervised
labels / RL rewards) from each fill's last_fill_quantity + last_fill_price_ticks. The
audit-chain emitter (_emit_fill) previously emitted only cumulative/average, so gold
skipped every fill and produced zero realized labels -> the ML/RL ingestion loop
could never start. The order now carries the delta (set in OrderManager.reconcile)
and the emitter persists it + the order side.
"""

from __future__ import annotations

from cengine.decision_events import DecisionEventType
from cengine.strategy_execution_bridge import _emit_fill
from order_manager import ManagedOrder, OrderIntent, OrderType, Side, TimeInForce


class _CapturingSink:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, event) -> None:
        self.events.append(event)


def _order() -> ManagedOrder:
    intent = OrderIntent(
        symbol="DIA", side=Side.BUY, quantity=3, order_type=OrderType.MARKET,
        time_in_force=TimeInForce.DAY, strategy_id="regime_intelligence",
        correlation_id="c1", created_ns=1)
    o = ManagedOrder(intent=intent, client_order_id="o1")
    o.cumulative_filled_quantity = 3
    o.average_fill_price_ticks = 1_000_000.0
    o.last_fill_quantity = 3
    o.last_fill_price_ticks = 1_000_000
    o.last_event_ns = 42
    return o


def test_emit_fill_carries_per_fill_delta_and_side():
    sink = _CapturingSink()
    _emit_fill(sink, _order(), "decision-1", DecisionEventType.COMPLETE_FILL)

    assert len(sink.events) == 1
    payload = sink.events[0].payload
    assert payload["last_fill_quantity"] == 3
    assert payload["last_fill_price_ticks"] == 1_000_000
    assert payload["side"] == "buy"
    # existing fields preserved
    assert payload["cumulative_filled_quantity"] == 3
    assert payload["average_fill_price_ticks"] == 1_000_000.0
