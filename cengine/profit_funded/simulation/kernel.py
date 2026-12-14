"""§5 — persistent, deterministic, event-driven minute-level simulation kernel.

A production-compatible backtester whose account, position, reservation and settlement state is
CONTINUOUS across events (never reconstructed per order). It reuses the authoritative
:class:`PositionLedger` for economics, the fractional :class:`RiskReservationBook` for pending-order
reservations, and the native C++ RiskEngine (via :class:`SimulatedRiskGate`) as the sole pre-trade
risk authority — consulted per order with the LIVE persistent reservation-adjusted buying power and
holdings (the persistent truth lives here; the engine is the authority).

Temporal causality: a decision taken after observing bar ``t`` produces orders that REST and are
executed against bar ``t+1`` — never the same bar — so there is no same-bar look-ahead. Positions
carry across sessions; there is no forced end-of-day liquidation (adaptive multi-session holding).

Execution is modeled conservatively where minute bars cannot establish true fills (documented): a
market order fills at the next bar's open plus slippage; a limit order fills only if the next bar
trades through the limit. Partial fills shrink the reservation; sell proceeds are unsettled for
``settle_sessions`` sessions, then settle. Deterministic: no wall clock, no randomness.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from cengine.quantity import Quantity
from cengine.reservations import RiskReservation, RiskReservationBook

from ..events import Fill
from ..lifecycle_state import PositionLifecycle

try:  # optional native risk authority
    from order_manager import Side  # noqa: F401
    _HAVE_OM = True
except Exception:  # pragma: no cover
    _HAVE_OM = False

MONEY_SCALE = 10_000
QTY_SCALE = 1_000_000_000


@dataclass
class SubmitRequest:
    """A decision-layer order request (recommendation). ``is_cancel`` cancels a resting order."""

    symbol: str = ""
    side: str = "buy"
    quantity: Quantity | None = None
    order_type: str = "market"            # market | limit | stop
    limit_ticks: int | None = None
    stop_ticks: int | None = None         # trigger for a stop order (buy-stop / sell-stop)
    client_order_id: str | None = None
    tif: str = "gtc"                      # gtc | day
    is_cancel: bool = False
    cancel_id: str | None = None

    @classmethod
    def cancel(cls, client_order_id: str) -> "SubmitRequest":
        return cls(is_cancel=True, cancel_id=client_order_id)


@dataclass
class Order:
    client_order_id: str
    symbol: str
    side: str
    quantity: Quantity
    order_type: str
    limit_ticks: int | None
    tif: str
    submit_index: int
    stop_ticks: int | None = None
    filled_nanos: int = 0
    status: str = "resting"               # resting | filled | cancelled | expired

    @property
    def remaining_nanos(self) -> int:
        return max(0, self.quantity.units - self.filled_nanos)


@dataclass
class KernelResult:
    final_equity_ticks: int
    n_equity_points: int
    n_fills: int
    _positions: dict = field(default_factory=dict)
    _reservations_open: int = 0
    _unsettled_ticks: int = 0
    equity_series: list = field(default_factory=list)
    # §2/§3 audit analytics (ticks unless noted)
    final_realized_ticks: int = 0
    final_unrealized_ticks: int = 0
    final_position_value_ticks: int = 0
    n_open_positions: int = 0
    n_closed_campaigns: int = 0
    n_buys: int = 0
    n_sells: int = 0
    mean_deployed_fraction: float = 0.0
    max_deployed_fraction: float = 0.0

    def final_position_shares(self, symbol: str) -> int:
        return self._positions.get(symbol, Quantity.zero()).whole_shares_toward_zero()

    def open_reservation_count(self) -> int:
        return self._reservations_open

    def final_unsettled_cash_ticks(self) -> int:
        return self._unsettled_ticks


class _RuntimeView:
    """Read-only view handed to the decision function (persistent state, never reconstructed)."""

    def __init__(self, kernel: "SimulationKernel") -> None:
        self._k = kernel

    def has_position(self, symbol: str) -> bool:
        lc = self._k._ledgers.get(symbol)
        return lc is not None and lc.ledger.remaining_quantity.units > 0

    def position(self, symbol: str) -> Quantity:
        lc = self._k._ledgers.get(symbol)
        return lc.ledger.remaining_quantity if lc is not None else Quantity.zero()

    def lifecycle(self, symbol: str):
        """The kernel's PERSISTENT PositionLifecycle for a symbol (created on first access)."""
        return self._k._ledger(symbol)

    @property
    def equity_ticks(self) -> int:
        return self._k._last_equity

    @property
    def settled_cash_ticks(self) -> int:
        return self._k._settled

    @property
    def available_cash_ticks(self) -> int:
        return self._k._available_cash()


class SimulationKernel:
    def __init__(self, *, starting_equity_dollars: float, settle_sessions: int = 1,
                 max_fill_shares_per_bar: int | None = None, slippage_bps: int = 0,
                 risk_gate=None, long_only: bool = True) -> None:
        self._settled = int(round(starting_equity_dollars * MONEY_SCALE))
        self._unsettled: list[list[int]] = []        # [amount_ticks, settle_index]
        self._settle_sessions = settle_sessions
        self._max_fill = max_fill_shares_per_bar
        self._slippage_bps = slippage_bps
        self._ledgers: dict[str, PositionLifecycle] = {}
        self._reservations = RiskReservationBook()
        self._open_orders: dict[str, Order] = {}
        self._seq: dict[str, int] = {}
        self._order_seq = 0
        self._risk_gate = risk_gate
        self._long_only = long_only
        self._last_equity = self._settled
        self._n_buys = 0
        self._n_sells = 0
        self._n_closed = 0
        self._realized_closed_ticks = 0

    # ------------------------------------------------------------------ cash / settlement
    def _available_cash(self) -> int:
        unsettled = sum(a for a, _ in self._unsettled)
        reserved = self._reservations.reserved_buy_notional_ticks()
        return self._settled + unsettled - reserved

    def _settle_due(self, t: int) -> None:
        still: list[list[int]] = []
        for amount, settle_idx in self._unsettled:
            if settle_idx <= t:
                self._settled += amount
            else:
                still.append([amount, settle_idx])
        self._unsettled = still

    # ------------------------------------------------------------------ ledgers
    def _ledger(self, symbol: str) -> PositionLifecycle:
        led = self._ledgers.get(symbol)
        if led is None:
            led = PositionLifecycle(symbol)
            self._ledgers[symbol] = led
            self._seq[symbol] = 0
        return led

    # ------------------------------------------------------------------ run
    def run(self, symbol_bars: dict, decide_fn, *, on_fill=None,
            corporate_actions: dict | None = None) -> KernelResult:
        """``corporate_actions`` maps symbol -> list of (bar_index, Split|Dividend). Each event is
        applied to the authoritative ledger at the TOP of its bar (before fills), re-stamped onto
        the kernel's monotonic per-symbol sequence, so corporate actions adjust basis/quantity
        exactly and never create spurious fills or signals."""
        from dataclasses import replace as _replace
        n = max((len(b) for b in symbol_bars.values()), default=0)
        ca: dict[tuple[str, int], list] = {}
        for sym, events in (corporate_actions or {}).items():
            for idx, ev in events:
                ca.setdefault((sym, idx), []).append(ev)
        view = _RuntimeView(self)
        equity_series: list[int] = []
        deployed: list[float] = []
        n_fills = 0

        for t in range(n):
            self._settle_due(t)

            # 0. corporate actions for this bar (basis/quantity adjust on the authoritative ledger)
            for sym in symbol_bars:
                for ev in ca.get((sym, t), ()):
                    lc = self._ledger(sym)
                    self._seq[sym] += 1
                    lc.apply(_replace(ev, sequence=self._seq[sym]))

            # 1. mark ledgers to this bar's close
            for sym, bars in symbol_bars.items():
                if t < len(bars):
                    self._ledger(sym).ledger.mark(bars[t].close_ticks)

            # 2. execute RESTING orders against bar t (submitted on an earlier bar -> no look-ahead)
            for oid in list(self._open_orders):
                order = self._open_orders.get(oid)
                if order is None or order.submit_index >= t:
                    continue  # submitted this bar -> cannot fill same bar
                bar = symbol_bars[order.symbol][t] if t < len(symbol_bars[order.symbol]) else None
                if bar is None:
                    continue
                filled = self._try_fill(order, bar, t)
                if filled:
                    n_fills += 1
                    if on_fill is not None:
                        on_fill(order, filled[0], filled[1])
                # DAY orders expire at end of the bar after their fill attempt
                if order.status == "resting" and order.tif == "day" and order.submit_index < t:
                    order.status = "expired"
                    self._reservations.release(order.client_order_id)
                    self._open_orders.pop(order.client_order_id, None)

            # 3. decision step — equity reflects post-fill state at bar t; new orders REST (fill
            #    next bar, no look-ahead); cancels release immediately.
            self._last_equity = self._equity_ticks(symbol_bars, t)
            for req in (decide_fn(view, t, None) or []):
                if req.is_cancel:
                    self._cancel(req.cancel_id)
                    continue
                self._submit(req, symbol_bars, t)

            # 4. record equity (settled + unsettled + marked market value) + deployed fraction
            eq = self._equity_ticks(symbol_bars, t)
            equity_series.append(eq)
            mv_t = sum(lc.ledger.market_exposure_ticks(symbol_bars[s][t].close_ticks)
                       for s, lc in self._ledgers.items() if t < len(symbol_bars[s]))
            deployed.append(mv_t / eq if eq > 0 else 0.0)

        positions = {s: lc.ledger.remaining_quantity for s, lc in self._ledgers.items()}
        last = n - 1

        def _inbar(s):
            return 0 <= last < len(symbol_bars[s])
        final_mv = sum(lc.ledger.market_exposure_ticks(symbol_bars[s][last].close_ticks)
                       for s, lc in self._ledgers.items() if _inbar(s))
        final_unrl = sum(lc.ledger.unrealized_ticks(symbol_bars[s][last].close_ticks)
                         for s, lc in self._ledgers.items() if _inbar(s))
        open_realized = sum(lc.ledger.cumulative_net_realized_ticks
                            for lc in self._ledgers.values())
        n_open = sum(1 for lc in self._ledgers.values() if lc.ledger.remaining_quantity.units > 0)
        return KernelResult(
            final_equity_ticks=equity_series[-1] if equity_series else self._settled,
            n_equity_points=len(equity_series), n_fills=n_fills, _positions=positions,
            _reservations_open=len(self._reservations.snapshot()),
            _unsettled_ticks=sum(a for a, _ in self._unsettled), equity_series=equity_series,
            final_realized_ticks=self._realized_closed_ticks + open_realized,
            final_unrealized_ticks=final_unrl, final_position_value_ticks=final_mv,
            n_open_positions=n_open, n_closed_campaigns=self._n_closed,
            n_buys=self._n_buys, n_sells=self._n_sells,
            mean_deployed_fraction=(sum(deployed) / len(deployed)) if deployed else 0.0,
            max_deployed_fraction=max(deployed) if deployed else 0.0)

    # ------------------------------------------------------------------ order handling
    def _submit(self, req: SubmitRequest, symbol_bars: dict, t: int) -> None:
        if req.quantity is None or req.quantity.units <= 0:
            return
        self._order_seq += 1
        oid = req.client_order_id or f"k{self._order_seq}"
        # reservation-aware risk: oversell + buying power against the LIVE persistent state
        held = self._ledger(req.symbol).ledger.remaining_quantity.units
        if req.side == "sell" and self._long_only:
            if self._reservations.would_oversell(req.symbol, held, req.quantity.units):
                return  # would oversell given outstanding sell reservations -> reject
        price = symbol_bars[req.symbol][t].close_ticks
        if req.side == "buy":
            need = req.quantity.notional_ticks(price)
            if need > self._available_cash():
                return  # insufficient reservation-adjusted buying power
        if not self._native_accepts(req, price, held, t):
            return
        order = Order(oid, req.symbol, req.side, req.quantity, req.order_type,
                      req.limit_ticks, req.tif, submit_index=t, stop_ticks=req.stop_ticks)
        self._open_orders[oid] = order
        self._reservations.reserve(RiskReservation(
            oid, req.symbol, _side(req.side), 0, max(1, price),
            quantity_nanos=req.quantity.units))

    def _native_accepts(self, req: SubmitRequest, price: int, held_nanos: int, t: int) -> bool:
        if self._risk_gate is None:
            return True  # risk gate optional for pure-accounting runs
        d = self._risk_gate.evaluate(
            symbol=req.symbol, side=req.side,
            quantity_shares=req.quantity.whole_shares_toward_zero() or 1,
            mark_price_ticks=price, now_ns=t + 1, cash_ticks=self._available_cash(),
            buying_power_ticks=self._available_cash(),
            equity_ticks=self._settled, holdings={req.symbol: (held_nanos // QTY_SCALE, price)},
            fractional_quantity=req.quantity)
        return bool(d.accepted)

    def _cancel(self, oid: str | None) -> None:
        if oid and oid in self._open_orders:
            self._open_orders[oid].status = "cancelled"
            self._reservations.release(oid)
            self._open_orders.pop(oid, None)

    def _try_fill(self, order: Order, bar, t: int):
        """Conservative fill of ``order`` against ``bar``; returns (price, qty) or None."""
        if order.order_type == "market":
            slip = bar.open_ticks * self._slippage_bps // 10_000
            price = bar.open_ticks + (slip if order.side == "buy" else -slip)
        elif order.order_type == "stop":
            # stop-entry / protective stop: triggers only when price trades THROUGH the stop.
            # Gap-through fills at the bar open (conservative): higher for a buy, lower for a sell.
            trig = order.stop_ticks
            if order.side == "buy" and bar.high_ticks >= trig:
                price = max(bar.open_ticks, trig)
            elif order.side == "sell" and bar.low_ticks <= trig:
                price = min(bar.open_ticks, trig)
            else:
                return None
        else:  # limit
            if order.side == "buy" and bar.low_ticks <= order.limit_ticks:
                price = min(bar.open_ticks, order.limit_ticks)
            elif order.side == "sell" and bar.high_ticks >= order.limit_ticks:
                price = max(bar.open_ticks, order.limit_ticks)
            else:
                return None
        # fill quantity (partial cap)
        remaining = order.remaining_nanos
        cap = self._max_fill * QTY_SCALE if self._max_fill is not None else remaining
        fill_nanos = min(remaining, cap)
        if fill_nanos <= 0:
            return None
        qty = Quantity.from_units(fill_nanos)
        self._apply_fill(order, qty, price, t)
        return (price, qty)

    def _apply_fill(self, order: Order, qty: Quantity, price: int, t: int) -> None:
        lc = self._ledger(order.symbol)
        if lc.ledger.is_closed:                       # roll a fresh campaign
            lc = self._ledgers[order.symbol] = PositionLifecycle(order.symbol)
            self._seq[order.symbol] = 0
        self._seq[order.symbol] += 1
        lc.apply(Fill(f"{order.client_order_id}:{self._seq[order.symbol]}",
                      self._seq[order.symbol], order.side, qty, price))
        notional = qty.notional_ticks(price)
        if order.side == "buy":
            self._settled -= notional
        else:
            self._unsettled.append([notional, t + self._settle_sessions])
        order.filled_nanos += qty.units
        self._reservations.apply_fill(order.client_order_id, filled_nanos=qty.units)
        if order.side == "buy":
            self._n_buys += 1
        else:
            self._n_sells += 1
        if lc.ledger.is_closed:                       # this fill closed the campaign (round trip)
            self._n_closed += 1
            self._realized_closed_ticks += lc.ledger.closed_net_realized_ticks or 0
        if order.remaining_nanos <= 0:
            order.status = "filled"
            self._open_orders.pop(order.client_order_id, None)

    def _equity_ticks(self, symbol_bars: dict, t: int) -> int:
        mv = 0
        for sym, lc in self._ledgers.items():
            if t < len(symbol_bars[sym]):
                mv += lc.ledger.market_exposure_ticks(symbol_bars[sym][t].close_ticks)
        unsettled = sum(a for a, _ in self._unsettled)
        return self._settled + unsettled + mv


def _side(side: str):
    from order_manager import Side
    return Side.BUY if side == "buy" else Side.SELL
