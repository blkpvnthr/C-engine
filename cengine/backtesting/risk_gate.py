"""PF10 §1 — simulated-mode gate to the SOLE authoritative native C++ RiskEngine.

Reuses the production ``NativeRiskAdapter`` (native_adapters.py) over a per-order simulated
``RuntimeState`` — it does NOT reconstruct a ``RiskRequest`` or introduce a parallel risk authority.
The native engine is the sole pre-trade RISK evaluator (buying power, exposure, market-data
staleness, quantity/notional/price-collar). Long-only is a STRUCTURAL invariant of the profit-funded
program (also enforced at the ledger), checked here before delegation because the native engine
itself permits shorts. FAIL-CLOSED: if the native authority is unavailable, every order is rejected.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RiskGateDecision:
    accepted: bool
    reason: str
    source: str                 # "native" | "structural_long_only" | "native_unavailable"
    approved_quantity: int | None = None


class SimulatedRiskGate:
    """Per-order gate to the native RiskEngine for historical/paper simulation."""

    def __init__(self) -> None:
        try:
            import _cengine_native  # noqa: F401  (availability probe)

            from native_adapters import NativeRiskAdapter, RuntimeState
            self._NativeRiskAdapter = NativeRiskAdapter
            self._RuntimeState = RuntimeState
            self.available = True
        except Exception:
            self.available = False

    def evaluate(self, *, symbol: str, side: str, quantity_shares: int, mark_price_ticks: int,
                 now_ns: int, cash_ticks: int, buying_power_ticks: int, equity_ticks: int,
                 holdings: dict | None = None, spread_ticks: int = 20,
                 quote_age_ns: int = 0, fractional_quantity=None) -> RiskGateDecision:
        """``holdings`` maps symbol -> (quantity_shares, average_entry_price_ticks).

        ``quote_age_ns`` is how far the quote lags the clock (native rejects stale data).

        ``fractional_quantity`` (a :class:`~cengine.quantity.Quantity`), when supplied, gates a
        FRACTIONAL order whose share count is not a whole number. The native RiskEngine accepts only
        integer-share intents, so the order is gated by its EXACT notional: a single-share intent
        priced at the fractional notional (``quantity * mark_price``). This is sound and conservative
        — buying-power, exposure, staleness and price-collar checks all operate on the true
        fractional notional and the true quote-relative price — and it NEVER reconstructs the risk
        logic; the native engine remains the sole authority. It is a SIMULATION modeling device
        (production fractional order integration is separate, M11.4); the returned decision records
        the real symbol/side while the native evaluation uses the notional-equivalent intent."""
        holdings = holdings or {}
        if not self.available:
            return RiskGateDecision(
                False, "native risk authority unavailable", "native_unavailable")

        # Fractional orders: gate by exact notional via a 1-share notional-equivalent intent.
        if fractional_quantity is not None:
            notional_ticks = fractional_quantity.notional_ticks(mark_price_ticks)
            if notional_ticks <= 0:
                return RiskGateDecision(False, "fractional notional rounds to zero", "native")
            return self.evaluate(
                symbol=symbol, side=side, quantity_shares=1, mark_price_ticks=notional_ticks,
                now_ns=now_ns, cash_ticks=cash_ticks, buying_power_ticks=buying_power_ticks,
                equity_ticks=equity_ticks, holdings=holdings, spread_ticks=spread_ticks,
                quote_age_ns=quote_age_ns)

        from cengine.portfolio import AccountSnapshot, BrokerPosition
        from market_data.alpaca_stream import QuoteEvent
        from order_manager import OrderIntent, OrderType, Side, TimeInForce

        quote_ns = now_ns - quote_age_ns

        def _quote(sym: str, px: int) -> QuoteEvent:
            half = spread_ticks // 2
            return QuoteEvent(symbol=sym, timestamp_ns=quote_ns, bid_price_ticks=px - half,
                              bid_size=100, bid_exchange="SIM", ask_price_ticks=px + half,
                              ask_size=100, ask_exchange="SIM", conditions=(), tape="C",
                              sequence=1, received_ns=quote_ns)

        state = self._RuntimeState()
        state.account.replace_from_broker(AccountSnapshot(
            cash_ticks=cash_ticks, buying_power_ticks=buying_power_ticks, equity_ticks=equity_ticks,
            realized_pnl_ticks=0, updated_ns=now_ns))
        state.quotes[symbol] = _quote(symbol, mark_price_ticks)
        for sym, (_qty, avg) in holdings.items():
            state.quotes.setdefault(sym, _quote(sym, avg or mark_price_ticks))
        broker_positions = tuple(BrokerPosition(sym, qty, avg)
                                 for sym, (qty, avg) in holdings.items() if qty)
        if broker_positions:
            state.positions.replace_from_broker(broker_positions, (), now_ns)

        # long_only=True engages the SHARED structural invariant inside the real adapter (not a
        # simulation-only check), so historical/paper/live enforce it identically.
        adapter = self._NativeRiskAdapter(state, clock=lambda: now_ns, long_only=True)
        decision = adapter.evaluate(OrderIntent(
            symbol=symbol, side=Side.BUY if side == "buy" else Side.SELL, quantity=quantity_shares,
            order_type=OrderType.MARKET, time_in_force=TimeInForce.DAY, created_ns=now_ns,
            client_order_id=f"sim-{symbol}-{side}-{quantity_shares}-{now_ns}", strategy_id=""))
        source = "structural_long_only" if decision.reason.startswith("long-only") else "native"
        return RiskGateDecision(bool(decision.approved), decision.reason, source,
                                decision.approved_quantity)
