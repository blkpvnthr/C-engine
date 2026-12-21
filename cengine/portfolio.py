"""Authoritative account, position, fill, and open-order state."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from threading import RLock
from typing import Optional

from order_manager import ExecutionUpdate, ManagedOrder, OrderStatus, Side

# Fixed-point quantity scale (nano-units per share), mirror of cengine.quantity.QUANTITY_SCALE.
# Defined locally rather than imported to avoid the cengine/__init__ -> portfolio import cycle.
_QUANTITY_SCALE = 1_000_000_000


@dataclass(frozen=True, slots=True)
class Fill:
    client_order_id: str
    venue_order_id: str
    strategy_id: str
    symbol: str
    side: Side
    quantity: int
    price_ticks: int
    event_ns: int
    quantity_nanos: int = 0  # exact fill magnitude (nano-units); quantity is its whole floor


@dataclass(slots=True)
class Position:
    symbol: str
    quantity: int = 0
    cost_ticks: int = 0
    # Strategy-attributed quantities, derived SOLELY from accepted execution evidence (fills).
    strategy_quantities: dict[str, int] = field(default_factory=dict)
    # M11.1: exposure NOT attributable to any strategy — established through documented broker
    # imports / verified reconciliation events (pre-existing holdings, external trades, corporate
    # actions). The accounting invariant is: quantity == sum(strategy_quantities) + unattributed.
    unattributed: int = 0
    # M11.4 EXACT fixed-point ledger (nano-units, scale 1e9) — the authoritative position when
    # fractional fills occur. The int fields above are the toward-zero FLOOR views DERIVED from
    # these after each fill, so every existing whole-share consumer is byte-identical while the
    # native RiskEngine + exits read the exact amount. For whole-share-only activity nanos ==
    # int*1e9 so the floor is exact.
    quantity_nanos: int = 0
    strategy_quantities_nanos: dict[str, int] = field(default_factory=dict)
    unattributed_nanos: int = 0


def _sign(x: int) -> int:
    return (x > 0) - (x < 0)


def _whole_toward_zero(nanos: int) -> int:
    """The whole-share count of a nano quantity, truncated toward zero (exact for whole shares:
    shares*1e9 -> shares). The single floor used wherever a nano ledger is reduced to an int view."""
    return _sign(nanos) * (abs(nanos) // _QUANTITY_SCALE)


def _reduce_toward_zero(value: int, remaining: int) -> tuple[int, int]:
    """Reduce ``value`` toward 0 using opposite-signed ``remaining``; returns (new_value,
    new_remaining). No-op unless value and remaining have opposite signs."""
    if value == 0 or remaining == 0 or _sign(value) == _sign(remaining):
        return value, remaining
    amount = min(abs(value), abs(remaining))
    return value - _sign(value) * amount, remaining + _sign(value) * amount


def _allocate_fill(position: "Position", strategy: str, signed: int) -> None:
    """Attribute a signed fill to economic ownership (M11.5), separating EXECUTION ROUTING identity
    from economic ownership. A fill that EXTENDS the net position (same direction, or opening from
    flat) is attributed to the routing strategy. A fill that REDUCES the net position reduces the
    EXISTING exposure — the routing strategy's own holding first, then unattributed, then others —
    instead of creating artificial opposite-signed ownership under the routing identity (e.g. a
    protective exit closing an unattributed holding must zero the unattributed, not book
    protective_exit = -N). Preserves quantity == sum(strategy_quantities) + unattributed; call it
    BEFORE updating position.quantity_nanos (it reads the pre-fill net). Operates on the EXACT
    nano-unit ledger; the logic is scale-agnostic (``signed`` is nano-units)."""
    sq = position.strategy_quantities_nanos
    remaining = signed
    if remaining != 0 and position.quantity_nanos != 0 and _sign(remaining) != _sign(position.quantity_nanos):
        # Reduction: routing strategy's own holding first.
        new_own, remaining = _reduce_toward_zero(sq.get(strategy, 0), remaining)
        if strategy in sq or new_own != 0:
            sq[strategy] = new_own
            if sq[strategy] == 0:
                sq.pop(strategy, None)
        # Then unattributed exposure.
        position.unattributed_nanos, remaining = _reduce_toward_zero(position.unattributed_nanos, remaining)
        # Then other strategies (stable order).
        for other in list(sq.keys()):
            if remaining == 0:
                break
            if other == strategy:
                continue
            new_o, remaining = _reduce_toward_zero(sq[other], remaining)
            sq[other] = new_o
            if sq[other] == 0:
                sq.pop(other, None)
    # Extension (or residual opening from flat) -> attribute to the routing strategy.
    if remaining != 0:
        sq[strategy] = sq.get(strategy, 0) + remaining
        if sq[strategy] == 0:
            sq.pop(strategy, None)


def _derive_int_views(position: "Position") -> None:
    """Recompute the whole-share int views as the toward-zero FLOOR of the exact nano ledger,
    after every fill. Byte-identical to the prior int accounting for whole-share activity (nanos
    == int*1e9). Single source of truth: the nano ledger; the ints never diverge because they are
    always re-derived here rather than summed independently."""
    def floor(nanos: int) -> int:
        q, r = divmod(abs(nanos), _QUANTITY_SCALE)
        return _sign(nanos) * q
    position.quantity = floor(position.quantity_nanos)
    position.unattributed = floor(position.unattributed_nanos)
    position.strategy_quantities = {
        s: floor(n) for s, n in position.strategy_quantities_nanos.items() if floor(n) != 0
    }


def _attributed_contained(attributed: int, broker_quantity: int) -> bool:
    """True iff the strategy-attributed exposure is contained within the broker total in the SAME
    direction (M11.1). Strategy attribution is hard fill evidence; if the broker holds less than, or
    opposite to, the attributed exposure, the strategies claim exposure the broker does not hold —
    an UNEXPLAINED discrepancy that must fail rather than be absorbed into negative unattributed."""
    if attributed == 0:
        return True
    if broker_quantity == 0:
        return False
    if (attributed > 0) != (broker_quantity > 0):
        return False
    return abs(attributed) <= abs(broker_quantity)


@dataclass(frozen=True, slots=True)
class BrokerPosition:
    symbol: str
    quantity: int
    average_entry_price_ticks: int
    # Exact fractional broker quantity in nano-units (scale 1e9). 0 (the default, and every
    # whole-share caller) means "use ``quantity`` * 1e9" — byte-identical. When the broker reports a
    # fractional position (Alpaca ``qty`` like "2.5") this carries the exact size so reconciliation
    # is not silently truncated to whole shares. M11.4.
    quantity_nanos: int = 0

    def effective_nanos(self) -> int:
        return self.quantity_nanos if self.quantity_nanos else self.quantity * _QUANTITY_SCALE


@dataclass(frozen=True, slots=True)
class BrokerOrder:
    client_order_id: str
    venue_order_id: str
    symbol: str
    side: Side
    quantity: int
    filled_quantity: int
    status: str


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    cash_ticks: int
    buying_power_ticks: int
    equity_ticks: int
    realized_pnl_ticks: int
    updated_ns: int
    # Intraday P/L = equity - last_equity (prior session close), from the broker API.
    intraday_pnl_ticks: int = 0


class AccountState:
    def __init__(self) -> None:
        self._snapshot: Optional[AccountSnapshot] = None
        self._lock = RLock()

    def replace_from_broker(self, snapshot: AccountSnapshot) -> None:
        if snapshot.updated_ns <= 0:
            raise ValueError("broker account timestamp must be positive")
        with self._lock:
            if self._snapshot and snapshot.updated_ns < self._snapshot.updated_ns:
                raise ValueError("stale broker account snapshot")
            self._snapshot = snapshot

    def snapshot(self) -> AccountSnapshot:
        with self._lock:
            if self._snapshot is None:
                raise RuntimeError("authoritative broker account state unavailable")
            return replace(self._snapshot)


class PositionBook:
    """Fill-ledger-derived positions with strategy ownership."""

    def __init__(self) -> None:
        self._positions: dict[str, Position] = {}
        self._fills: list[Fill] = []
        self._open_orders: dict[str, ManagedOrder] = {}
        self._broker_orders: dict[str, BrokerOrder] = {}
        # Pre-existing broker holdings that no C-Engine strategy owns (e.g. positions
        # established before C-Engine assumed execution authority). Keyed by symbol and
        # captured the first time the broker reports the symbol, then held fixed so that
        # later unexplained broker changes are detected.
        self._unattributed: dict[str, int] = {}
        # Exact nano-unit mirror of the fixed unattributed baseline (authoritative for the drift
        # guard at sub-share precision); ``self._unattributed`` is its toward-zero whole-share view.
        self._unattributed_nanos: dict[str, int] = {}
        self._broker_revision_ns = 0
        self._lock = RLock()

    def track_order(self, order: ManagedOrder) -> None:
        with self._lock:
            if order.status in {
                OrderStatus.FILLED,
                OrderStatus.CANCELED,
                OrderStatus.REJECTED,
                OrderStatus.EXPIRED,
                OrderStatus.RISK_REJECTED,
            }:
                self._open_orders.pop(order.client_order_id, None)
            else:
                self._open_orders[order.client_order_id] = replace(order)

    def _apply_signed(self, order: ManagedOrder, signed_nanos: int, price_ticks: int,
                      event_ns: int, venue_order_id: str) -> None:
        """Apply a signed economic delta in EXACT nano-units: allocate ownership against the
        PRE-fill net (M11.5), update the nano ledger + cost, then re-derive the whole-share int
        views (byte-identical for whole-share activity). Shared by the raw (apply_execution) and
        accepted (apply_accepted_fill) paths so there is exactly one economic-application path."""
        strategy = order.intent.strategy_id
        symbol = order.intent.symbol
        signed_whole = _sign(signed_nanos) * (abs(signed_nanos) // _QUANTITY_SCALE)
        fill = Fill(order.client_order_id, venue_order_id, strategy, symbol,
                    order.intent.side, abs(signed_whole), price_ticks, event_ns,
                    quantity_nanos=abs(signed_nanos))
        with self._lock:
            position = self._positions.setdefault(symbol, Position(symbol))
            _allocate_fill(position, strategy, signed_nanos)
            position.quantity_nanos += signed_nanos
            # Cost basis in ticks, descaled toward zero (exact for whole shares: signed_nanos =
            # shares*1e9 -> shares*price_ticks).
            position.cost_ticks += _sign(signed_nanos) * (abs(signed_nanos) * price_ticks // _QUANTITY_SCALE)
            _derive_int_views(position)
            self._fills.append(fill)
            self.track_order(order)

    def apply_execution(self, order: ManagedOrder, update: ExecutionUpdate) -> None:
        """Raw per-update application (direct-test / legacy path). The engine economic path uses
        apply_accepted_fill with the canonical incremental delta (M11.3) so duplicates/stale updates
        cannot double-apply."""
        last_nanos = (update.last_fill_nanos if update.last_fill_nanos is not None
                      else update.last_fill_quantity * _QUANTITY_SCALE)
        if last_nanos == 0:
            self.track_order(order)
            return
        if update.last_fill_price_ticks is None:
            raise ValueError("priced fill required")
        signed_nanos = last_nanos if order.intent.side is Side.BUY else -last_nanos
        self._apply_signed(order, signed_nanos, update.last_fill_price_ticks, update.event_ns,
                           update.venue_order_id)

    def apply_accepted_fill(self, order: ManagedOrder, incremental_quantity: int,
                            price_ticks: Optional[int], event_ns: int,
                            *, incremental_nanos: Optional[int] = None) -> None:
        """Apply ONLY the authoritative incremental economic delta of an ACCEPTED execution (M11.3).
        The magnitude is ``incremental_nanos`` when given (exact fractional), else
        ``incremental_quantity`` whole shares; the sign comes from the order side. Idempotency /
        duplicate-/stale-rejection is enforced upstream by the acceptance ledger + the OrderManager
        cumulative authority, so this method is only ever called for a genuine new economic fill."""
        nanos = (incremental_nanos if incremental_nanos is not None
                 else incremental_quantity * _QUANTITY_SCALE)
        if nanos <= 0:
            self.track_order(order)
            return
        if price_ticks is None:
            raise ValueError("priced fill required")
        signed_nanos = nanos if order.intent.side is Side.BUY else -nanos
        self._apply_signed(order, signed_nanos, price_ticks, event_ns,
                           order.venue_order_id or "")

    def quantity(self, symbol: str, strategy_id: Optional[str] = None) -> int:
        with self._lock:
            position = self._positions.get(symbol.strip().upper())
            if position is None:
                return 0
            if strategy_id is None:
                return position.quantity
            return position.strategy_quantities.get(strategy_id, 0)

    def quantity_nanos(self, symbol: str, strategy_id: Optional[str] = None) -> int:
        """Exact signed position in nano-units (scale 1e9) — the authoritative fractional amount
        for the native RiskEngine and for fully closing a fractional position. Equals
        quantity()*1e9 for whole-share positions."""
        with self._lock:
            position = self._positions.get(symbol.strip().upper())
            if position is None:
                return 0
            if strategy_id is None:
                return position.quantity_nanos
            return position.strategy_quantities_nanos.get(strategy_id, 0)

    def unattributed_quantity(self, symbol: str) -> int:
        """Live pre-existing broker-held quantity for ``symbol`` that no strategy owns.

        Returns the current unattributed residual (the same value as :meth:`unattributed`);
        ``self._unattributed`` holds the FIXED first-observation baseline used solely by the
        reconciliation drift guard, not the live exposure, so this reads the position field."""
        with self._lock:
            position = self._positions.get(symbol.strip().upper())
            return 0 if position is None else position.unattributed

    def replace_from_broker(
        self,
        positions: tuple[BrokerPosition, ...],
        orders: tuple[BrokerOrder, ...],
        observed_ns: int,
    ) -> None:
        """Reconcile to the authoritative broker totals (M11.1/M11.2 + the M11-P0 drift guard).

        Two independent invariants, both fail-closed and atomic:

        * **Attribution containment (M11.1).** Strategy ownership (attributed) is hard fill
          evidence and is NEVER fabricated. It must sit within the broker-authoritative net in
          the same direction; attributed exposure the broker does not hold is an UNEXPLAINED
          discrepancy and fails (never absorbed into negative unattributed).
        * **Unattributed drift guard (M11-P0).** The residual ``broker_total - attributed`` is
          pre-existing exposure no strategy owns. Its baseline is captured the first time the
          broker reports the symbol and held FIXED thereafter — and RETAINED even if the symbol
          is later omitted from a snapshot (Alpaca's ``/v2/positions`` lists only non-zero
          positions, so a momentarily-flat symbol simply disappears). The unowned residual may
          only shrink (shares no strategy owns being liquidated externally); an unexplained
          INCREASE beyond the fixed baseline is phantom exposure and is rejected as "diverged
          from broker" — a single incomplete snapshot can never disarm the guard.

        A complete candidate snapshot (positions + baselines) is built and fully validated before
        any committed state is mutated, so a rejected reconciliation leaves the book exactly as it
        was (no partial mutation). ``Position.unattributed`` carries the live residual; the fixed
        baseline is private drift-guard state.
        """
        if observed_ns <= 0:
            raise ValueError("broker observation timestamp must be positive")
        with self._lock:
            if observed_ns < self._broker_revision_ns:
                raise ValueError("stale broker portfolio snapshot")
            internal_symbols = set(self._positions)
            broker_symbols = {position.symbol for position in positions}
            # Build + validate the FULL candidate before mutating any committed state (atomic).
            # Carry every known baseline forward: a symbol absent from this snapshot keeps its
            # fixed baseline (an incomplete / non-zero-only broker listing must not disarm the
            # drift guard on the symbol's reappearance).
            candidate: dict[str, Position] = {}
            next_unattributed: dict[str, int] = dict(self._unattributed)
            next_unattributed_nanos: dict[str, int] = dict(self._unattributed_nanos)
            for position in positions:
                existing = self._positions.get(position.symbol)
                ownership = {} if existing is None else dict(existing.strategy_quantities)
                ownership_nanos = {} if existing is None else dict(existing.strategy_quantities_nanos)
                # Containment + drift guard operate on EXACT nano-units so sub-share over-claims and
                # phantom fractional growth cannot slip through a whole-share floor.
                attributed_nanos = sum(ownership_nanos.values())
                broker_nanos = position.effective_nanos()
                # (1) attribution containment — strategy ownership ⊆ broker net, same direction.
                if not _attributed_contained(attributed_nanos, broker_nanos):
                    raise RuntimeError(
                        f"strategy ownership diverged from broker for {position.symbol}: "
                        f"strategy-attributed {_whole_toward_zero(attributed_nanos)} "
                        f"({attributed_nanos} nanos) not contained in broker "
                        f"{_whole_toward_zero(broker_nanos)} ({broker_nanos} nanos)"
                    )
                residual_nanos = broker_nanos - attributed_nanos
                # (2) unattributed drift guard — baseline fixed at first observation; the unowned
                #     residual may only shrink, never grow unexplained.
                baseline_nanos = self._unattributed_nanos.get(position.symbol)
                if baseline_nanos is None:
                    baseline_nanos = residual_nanos  # first observation establishes the fixed baseline
                elif not _attributed_contained(residual_nanos, baseline_nanos):
                    raise RuntimeError(
                        f"strategy ownership diverged from broker for {position.symbol}: "
                        f"unattributed residual {residual_nanos} nanos exceeds fixed baseline "
                        f"{baseline_nanos} nanos"
                    )
                next_unattributed_nanos[position.symbol] = baseline_nanos
                next_unattributed[position.symbol] = _whole_toward_zero(baseline_nanos)
                candidate[position.symbol] = Position(
                    symbol=position.symbol,
                    quantity=_whole_toward_zero(broker_nanos),
                    # Cost basis in ticks, descaled toward zero (exact for whole shares:
                    # broker_nanos = shares*1e9 -> shares*avg_price).
                    cost_ticks=_sign(broker_nanos) * (
                        abs(broker_nanos) * position.average_entry_price_ticks // _QUANTITY_SCALE),
                    strategy_quantities=ownership,
                    unattributed=_whole_toward_zero(residual_nanos),
                    # Exact nano ledger: the broker-authoritative net in nanos, with exact strategy
                    # ownership carried forward from the prior ledger (preserves fractional
                    # attribution established via fills) and the exact unowned residual.
                    quantity_nanos=broker_nanos,
                    strategy_quantities_nanos=ownership_nanos,
                    unattributed_nanos=residual_nanos,
                )
            # Internal positions absent from the broker snapshot reconcile to flat (broker=0):
            # a purely-unattributed holding closed externally drops cleanly, but a position the
            # STRATEGIES still claim (attributed != 0, in nanos) vanishing at the broker is an
            # UNEXPLAINED discrepancy -> fail-closed (candidate discarded, committed state untouched).
            for symbol in internal_symbols - broker_symbols:
                attributed_nanos = sum(self._positions[symbol].strategy_quantities_nanos.values())
                if not _attributed_contained(attributed_nanos, 0):
                    raise RuntimeError(
                        f"unexplained ownership discrepancy for {symbol}: strategy-attributed "
                        f"{_whole_toward_zero(attributed_nanos)} ({attributed_nanos} nanos) but "
                        f"broker holds no position (diverged from broker)"
                    )
            # Commit atomically only after the entire candidate validated.
            self._positions = candidate
            self._unattributed = next_unattributed
            self._unattributed_nanos = next_unattributed_nanos
            self._broker_orders = {order.client_order_id: order for order in orders}
            self._broker_revision_ns = observed_ns

    def reattribute_within_net(self, symbol: str, strategy_quantities: dict[str, int], *,
                               strategy_quantities_nanos: Optional[dict] = None) -> bool:
        """Recovery (M11.3-B §7): re-attribute the broker-authoritative net to the given strategy
        ownership rebuilt from durable accepted fills, WITHOUT changing the net. Enforces the M11.1
        invariant — the rebuilt attribution must be contained within the current net in the same
        direction; the residual becomes unattributed. Returns False (and leaves state unchanged)
        when the symbol is unknown or the attribution is NOT contained (a contradiction with the
        broker-authoritative snapshot), so the caller can quarantine rather than fabricate it.
        Never adds to the net — it only redistributes between attributed and unattributed.

        Containment + assignment are exact in NANO-units so a fractional net is re-attributed
        without flooring. ``strategy_quantities_nanos`` (when given) is authoritative; otherwise the
        whole-share ``strategy_quantities`` map is scaled by 1e9 (byte-identical for whole shares).
        The whole-share int views are re-derived from the nano ledger."""
        key = symbol.strip().upper()
        if strategy_quantities_nanos is not None:
            cleaned_nanos = {s: int(q) for s, q in strategy_quantities_nanos.items() if q}
        else:
            cleaned_nanos = {s: int(q) * _QUANTITY_SCALE
                             for s, q in strategy_quantities.items() if q}
        attributed_nanos = sum(cleaned_nanos.values())
        with self._lock:
            position = self._positions.get(key)
            if position is None:
                return False
            if not _attributed_contained(attributed_nanos, position.quantity_nanos):
                return False
            position.strategy_quantities_nanos = dict(cleaned_nanos)
            position.unattributed_nanos = position.quantity_nanos - attributed_nanos
            _derive_int_views(position)
            return True

    def unattributed(self, symbol: str) -> int:
        """Exposure not attributed to any strategy (M11.1); 0 for an unknown symbol."""
        with self._lock:
            position = self._positions.get(symbol.strip().upper())
            return 0 if position is None else position.unattributed

    def assert_consistent(self) -> None:
        with self._lock:
            for client_id, managed in self._open_orders.items():
                # An order not yet acked by the venue (no venue_order_id) is IN-FLIGHT: the engine
                # has created/approved/submitted it but the broker has no record of it yet. It is
                # not broker-reconcilable, so skip it — a periodic reconcile landing in the
                # submit->ack window must NOT fail-close the engine. Only orders with a venue
                # identity are checked against the broker. (Once acked, the checks below apply.)
                if not managed.venue_order_id:
                    continue
                broker = self._broker_orders.get(client_id)
                if broker is None:
                    raise RuntimeError(f"internal open order absent at broker: {client_id}")
                if managed.venue_order_id != broker.venue_order_id:
                    raise RuntimeError(f"venue order mismatch for {client_id}")
            unknown = set(self._broker_orders) - set(self._open_orders)
            if unknown:
                raise RuntimeError(f"unowned broker open orders: {sorted(unknown)}")

    def adopt_broker_orders(self) -> list[str]:
        """Adopt broker-reported open orders the engine does not yet track, reconstructing a
        ManagedOrder for each (the broker is authoritative for open orders). Returns the adopted
        client_order_ids. This lets the engine reconcile TO the broker on startup instead of
        fail-closing on its own pre-restart open orders ('unowned broker open orders') and
        crash-looping. Idempotent — an already-tracked order is left untouched; the fill/accounting
        path then manages the adopted order normally. Fills remain broker-authoritative."""
        from order_manager import OrderIntent, OrderType, TimeInForce  # local: avoid import cycle
        adopted: list[str] = []
        with self._lock:
            for coid, bo in self._broker_orders.items():
                if coid in self._open_orders:
                    continue
                qty = int(bo.quantity)
                filled = int(getattr(bo, "filled_quantity", 0) or 0)
                status = (OrderStatus.PARTIALLY_FILLED if 0 < filled < qty
                          else OrderStatus.SUBMITTED)
                intent = OrderIntent(
                    symbol=bo.symbol, side=bo.side, quantity=qty,
                    order_type=OrderType.MARKET, time_in_force=TimeInForce.DAY,
                    strategy_id="adopted", client_order_id=coid)
                self._open_orders[coid] = ManagedOrder(
                    intent=intent, client_order_id=coid, status=status,
                    approved_quantity=qty, cumulative_filled_quantity=filled,
                    venue_order_id=bo.venue_order_id)
                adopted.append(coid)
        return adopted

    def broker_orders(self) -> tuple[BrokerOrder, ...]:
        with self._lock:
            return tuple(self._broker_orders.values())

    def fills(self) -> tuple[Fill, ...]:
        with self._lock:
            return tuple(self._fills)

    def open_orders(self) -> tuple[ManagedOrder, ...]:
        with self._lock:
            return tuple(replace(x) for x in self._open_orders.values())

    def positions(self) -> tuple[Position, ...]:
        with self._lock:
            return tuple(
                Position(
                    item.symbol,
                    item.quantity,
                    item.cost_ticks,
                    dict(item.strategy_quantities),
                    item.unattributed,
                    # Carry the EXACT nano ledger into the copy. Omitting these left every consumer
                    # of positions() seeing quantity_nanos==0, so a sub-1-share fractional holding
                    # (whole-share floor 0) vanished from exposure/position counts — diverging from
                    # the broker API that reports it.
                    quantity_nanos=item.quantity_nanos,
                    strategy_quantities_nanos=dict(item.strategy_quantities_nanos),
                    unattributed_nanos=item.unattributed_nanos,
                )
                for item in self._positions.values()
            )
