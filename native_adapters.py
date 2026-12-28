"""Composition adapters joining Python contracts to native risk and Alpaca paper."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from threading import RLock
from typing import Any

import _cengine_native as native

from cengine.execution import AlpacaExecutionVenue
from cengine.portfolio import AccountState, PositionBook
from cengine.reservations import RiskReservation, RiskReservationBook
from market_data.alpaca_stream import QuoteEvent, TradeEvent
from order_manager import OrderIntent, RiskDecision, Side

_PROTECTIVE_STRATEGY_ID = "protective_exit"


def _is_risk_reducing(side: Side, order_quantity: int, position_quantity: int) -> bool:
    """True if an order shrinks the position toward zero (a close / reduce-only).

    A SELL against a long (qty>0) or a BUY against a short (qty<0) reduces risk and
    must never be blocked by an unrelated position's missing quote.
    """
    if not position_quantity or order_quantity <= 0:
        return False
    order_signed = order_quantity if side is Side.BUY else -order_quantity
    return (position_quantity > 0) != (order_signed > 0)


@dataclass(slots=True)
class RuntimeState:
    account: AccountState = field(default_factory=AccountState)
    positions: PositionBook = field(default_factory=PositionBook)
    quotes: dict[str, QuoteEvent] = field(default_factory=dict)
    trades: dict[str, TradeEvent] = field(default_factory=dict)
    reservations: RiskReservationBook = field(default_factory=RiskReservationBook)

    def on_market_event(self, event: Any) -> None:
        if isinstance(event, QuoteEvent):
            self.quotes[event.symbol] = event
        elif isinstance(event, TradeEvent):
            self.trades[event.symbol] = event

    def price_ticks(self, symbol: str) -> int:
        """Authoritative mark in ticks for ``symbol``.

        A trustworthy mark requires a TWO-SIDED, non-crossed quote: the mid of such a quote. A
        one-sided quote (bid<=0 or ask<=0) or a crossed one (ask<bid) is NOT a usable price —
        ``bid + (ask-bid)//2`` collapses to ~``ask/2`` on a zero bid, a half-price mark that made
        freshly-filled positions look deeply underwater and triggered protective-exit liquidation
        (buy->fake loss->sell churn). Fall back to the last trade price, and raise only when no sane
        price exists, so every consumer (protective-exit, metrics, entries) fails safe rather than
        acting on a corrupted mark."""
        quote = self.quotes.get(symbol)
        if quote is not None:
            bid = quote.bid_price_ticks
            ask = quote.ask_price_ticks
            if bid > 0 and ask > 0 and ask >= bid:
                return bid + (ask - bid) // 2
        trade = self.trades.get(symbol)
        if trade is not None and trade.price_ticks > 0:
            return trade.price_ticks
        raise RuntimeError(f"authoritative quote unavailable for {symbol}")


STATE = RuntimeState()


class NativeRiskAdapter:
    policy_version = "cengine-native-v1"

    def __init__(self, state: RuntimeState = STATE, clock=time.time_ns,
                 long_only: bool = False) -> None:
        self.state = state
        self.engine = native.RiskEngine()
        self._lock = RLock()
        # Account-configurable strictly-long-only invariant (default OFF = production behavior
        # unchanged). When ON, a reservation-aware structural check rejects short/oversell orders
        # BEFORE the native engine — the native engine cannot express that rejection, and C-Engine's
        # profit-funded strategy is long-only. Shared with the backtester (not simulation-only).
        self.long_only = long_only
        # Decision-time source. Default = wall clock (production behavior, unchanged). A backtester
        # injects a SIMULATION clock so the native staleness check runs against the bar's timestamp,
        # not wall time, so historical replay reuses the SAME native RiskEngine.
        self._clock = clock

    def evaluate(self, intent: OrderIntent, *, fractional_quantity=None,
                 position_nanos: int | None = None) -> RiskDecision:
        """Evaluate an order through the native RiskEngine.

        ``fractional_quantity`` (a :class:`~cengine.quantity.Quantity`), when given, submits the
        order through the native FIXED-POINT fractional contract (RiskRequest.quantity_nanos +
        position_nanos + long_only) — the certified fractional path, not the provisional notional-
        equivalent device. Whole-share callers (``fractional_quantity is None``) are byte-identical.
        FAIL-CLOSED: if the installed native extension lacks the fractional contract, a fractional
        order is REJECTED rather than silently downgraded."""
        with self._lock:
            return self._evaluate_locked(intent, fractional_quantity=fractional_quantity,
                                         position_nanos=position_nanos)

    def _evaluate_locked(self, intent: OrderIntent, *, fractional_quantity=None,
                         position_nanos: int | None = None) -> RiskDecision:
        quote = self.state.quotes.get(intent.symbol)
        decided_ns = self._clock()
        if quote is None:
            return RiskDecision(
                False,
                self._decision_id(intent),
                self.policy_version,
                decided_ns,
                "authoritative quote unavailable",
            )
        try:
            account = self.state.account.snapshot()
        except RuntimeError as exc:
            return RiskDecision(
                False, self._decision_id(intent), self.policy_version, decided_ns, str(exc)
            )
        request = native.RiskRequest()
        digest = hashlib.sha256(intent.client_order_id.encode()).digest()[:8]
        request.order_id = int.from_bytes(digest, "big") or 1
        request.symbol = intent.symbol
        request.side = native.Side.BUY if intent.side is Side.BUY else native.Side.SELL
        request.quantity = intent.quantity
        fractional = fractional_quantity is not None
        if fractional and not hasattr(request, "quantity_nanos"):
            # FAIL CLOSED: native extension predates the fractional contract — never downgrade.
            return RiskDecision(
                False, self._decision_id(intent), self.policy_version, decided_ns,
                "native fractional contract unavailable (quantity_nanos) — fractional order "
                "rejected (fail-closed)")
        request.price_ticks = intent.limit_price_ticks or (
            quote.ask_price_ticks if intent.side is Side.BUY else quote.bid_price_ticks
        )
        market = native.RiskMarketState()
        market.symbol = intent.symbol
        market.bid_ticks = quote.bid_price_ticks
        market.ask_ticks = quote.ask_price_ticks
        market.timestamp_ns = quote.timestamp_ns
        trade = self.state.trades.get(intent.symbol)
        if trade is not None:
            market.last_ticks = trade.price_ticks
        request.market = market
        native_account = native.RiskAccountState()
        projected_whole = self.state.reservations.projected_position(
            intent.symbol, self.state.positions.quantity(intent.symbol)
        )
        native_account.position = projected_whole
        if fractional:
            # Exact fixed-point RESERVATION-AWARE projected position in nano-units: authoritative
            # held position (+/- caller override) folded with all pending reservations for the
            # symbol. The native engine then projects and limit-checks in nano-units.
            held_nanos = (position_nanos if position_nanos is not None
                          else self.state.positions.quantity_nanos(intent.symbol))
            native_account.position_nanos = self.state.reservations.projected_position_nanos(
                intent.symbol, held_nanos)
            native_account.position = native_account.position_nanos // 1_000_000_000
            request.quantity = 0
            request.quantity_nanos = int(fractional_quantity.units)
            request.long_only = self.long_only
        native_account.cash_ticks = account.cash_ticks
        native_account.buying_power_ticks = account.buying_power_ticks
        native_account.gross_exposure_ticks = self.state.reservations.gross_notional_ticks()
        # A risk-REDUCING order (a protective close, or any order that shrinks the
        # position toward zero) must NEVER be rejected merely because some UNRELATED
        # held position lacks a fresh quote — that cross-position coupling could
        # suppress a mandatory -0.5% protective exit. For such orders, value an
        # unpriceable position at cost basis so the exposure sum still completes; only
        # risk-INCREASING orders fail closed when the book cannot be valued.
        allow_unpriced = (
            intent.strategy_id == _PROTECTIVE_STRATEGY_ID
            or _is_risk_reducing(
                intent.side, intent.quantity,
                self.state.positions.quantity(intent.symbol))
        )
        for position in self.state.positions.positions():
            position_quote = self.state.quotes.get(position.symbol)
            if position_quote is None and position.quantity:
                if not allow_unpriced:
                    return RiskDecision(
                        False,
                        self._decision_id(intent),
                        self.policy_version,
                        decided_ns,
                        f"authoritative quote unavailable for position {position.symbol}",
                    )
                native_account.gross_exposure_ticks += abs(
                    int(getattr(position, "cost_ticks", 0) or 0))
                continue
            if position_quote is not None:
                midpoint = (
                    position_quote.bid_price_ticks
                    + (position_quote.ask_price_ticks - position_quote.bid_price_ticks) // 2
                )
                native_account.gross_exposure_ticks += abs(position.quantity * midpoint)
        request.account = native_account
        open_state = native.OpenOrderRiskState()
        reservations = self.state.reservations.snapshot()
        open_state.count = len(reservations)
        # nano-aware aggregation (whole-share reservations: nanos == quantity * 1e9, unchanged).
        open_state.total_remaining_quantity = sum(x.nanos // 1_000_000_000 for x in reservations)
        open_state.total_buy_notional_ticks = sum(
            x.notional_ticks for x in reservations if x.side is Side.BUY
        )
        open_state.total_sell_notional_ticks = sum(
            x.notional_ticks for x in reservations if x.side is Side.SELL
        )
        request.open_orders = open_state
        request.now_ns = max(intent.created_ns, quote.received_ns, decided_ns)
        if self.long_only and not fractional:
            # whole-share long-only (shared Python invariant). Fractional orders enforce long-only
            # natively (request.long_only set above) at exact nano-unit granularity.
            from cengine.long_only import long_only_violation
            violation = long_only_violation(
                side_is_buy=intent.side is Side.BUY, quantity=intent.quantity,
                projected_position=native_account.position)
            if violation is not None:
                return RiskDecision(
                    False, self._decision_id(intent), self.policy_version, decided_ns, violation)
        result = self.engine.evaluate(request)
        if fractional and result.accepted:
            # The native fractional contract accepts/rejects at the requested nanos (it never
            # reduces the size), so the approved amount is exactly the requested nanos. Carry
            # the exact nanos AND the whole-share floor (for back-compat projections).
            approved_quantity = fractional_quantity.whole_shares_toward_zero()
            approved_quantity_nanos = int(fractional_quantity.units)
        else:
            approved_quantity = intent.quantity if result.accepted else None
            approved_quantity_nanos = None
        decision = RiskDecision(
            bool(result.accepted),
            self._decision_id(intent),
            self.policy_version,
            decided_ns,
            result.message,
            approved_quantity,
            approved_quantity_nanos=approved_quantity_nanos,
        )
        # Reserve the pending order on the shared book — EXACT nano-units for fractional orders,
        # whole shares otherwise. A truly-empty order (no whole part, no nanos) reserves nothing.
        reserve_nanos = int(fractional_quantity.units) if fractional else 0
        if decision.approved and (intent.quantity > 0 or reserve_nanos > 0):
            self.state.reservations.reserve(
                RiskReservation(
                    intent.client_order_id,
                    intent.symbol,
                    intent.side,
                    intent.quantity,
                    request.price_ticks,
                    quantity_nanos=reserve_nanos,
                )
            )
        return decision

    @staticmethod
    def _decision_id(intent: OrderIntent) -> str:
        return hashlib.sha256((intent.client_order_id + ":risk").encode()).hexdigest()[:24]


def build_risk_engine() -> NativeRiskAdapter:
    return NativeRiskAdapter()


def build_execution_venue(
    credentials: "tuple[str, str] | None" = None,
    base_url: "str | None" = None,
) -> AlpacaExecutionVenue:
    """Build the Alpaca execution venue bound to the shared RuntimeState.

    M10 §2: when ``credentials``/``base_url`` are supplied (by the account-aware
    composition root) they are injected EXPLICITLY so the venue binds the intended
    account rather than silently resolving the process-global ALPACA_* names. When
    omitted (legacy/tests) the venue retains its prior env-based resolution.
    """
    api_key, secret_key = credentials if credentials is not None else (None, None)
    return AlpacaExecutionVenue(
        api_key=api_key,
        secret_key=secret_key,
        base_url=base_url,
        account_state=STATE.account,
        position_book=STATE.positions,
    )
