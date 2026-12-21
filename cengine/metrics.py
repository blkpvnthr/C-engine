"""Portfolio telemetry calculated from authoritative state and observed prices."""

from __future__ import annotations

import time
from dataclasses import dataclass
from threading import RLock
from typing import Protocol

from .portfolio import AccountState, PositionBook
from .reservations import RiskReservationBook

# Nano-units per share (scale 1e9); defined locally to avoid a cengine/__init__ -> portfolio
# import cycle, matching portfolio.py / execution_acceptance.py.
_QUANTITY_SCALE = 1_000_000_000


class PriceProvider(Protocol):
    def price_ticks(self, symbol: str) -> int: ...


@dataclass(frozen=True, slots=True)
class PortfolioMetrics:
    timestamp_ns: int
    cash_ticks: int
    equity_ticks: int
    buying_power_ticks: int
    realized_pnl_ticks: int
    gross_exposure_ticks: int
    net_exposure_ticks: int
    reserved_notional_ticks: int
    position_count: int
    open_order_count: int
    drawdown_bps: int
    intraday_pnl_ticks: int = 0


class PortfolioMetricsCollector:
    def __init__(
        self,
        account: AccountState,
        positions: PositionBook,
        reservations: RiskReservationBook,
        prices: PriceProvider,
    ) -> None:
        self.account = account
        self.positions = positions
        self.reservations = reservations
        self.prices = prices
        self._high_water_equity_ticks = 0
        self._lock = RLock()

    def snapshot(self, timestamp_ns: int | None = None) -> PortfolioMetrics:
        account = self.account.snapshot()
        gross = 0
        net = 0
        positions = self.positions.positions()
        held = 0
        for position in positions:
            # The EXACT fractional size (nano-units, scale 1e9). quantity_nanos is authoritative;
            # fall back to quantity*1e9 for a whole-share position that left it at the 0 sentinel
            # (effective-nanos semantics, matching BrokerPosition.effective_nanos). Using the
            # toward-zero whole-share floor instead would drop any sub-1-share holding (floor 0)
            # from exposure AND the position count, diverging from the broker API that reports it.
            eff_nanos = position.quantity_nanos or position.quantity * _QUANTITY_SCALE
            if eff_nanos != 0:
                held += 1
            try:
                price = self.prices.price_ticks(position.symbol)
                sign = (eff_nanos > 0) - (eff_nanos < 0)
                # Round the magnitude toward zero (sign-preserving); byte-identical to
                # quantity*price when eff_nanos == quantity * 1e9.
                value = sign * (abs(eff_nanos) * price // _QUANTITY_SCALE)
            except Exception:  # noqa: BLE001 — a held position without a fresh quote
                # (at startup before its first quote arrives, or a quiet symbol) must
                # NOT crash the telemetry/reconciliation loop. Mark it at cost basis
                # (signed cumulative cost) until a quote is available again.
                value = int(getattr(position, "cost_ticks", 0) or 0)
            gross += abs(value)
            net += value
        with self._lock:
            self._high_water_equity_ticks = max(self._high_water_equity_ticks, account.equity_ticks)
            drawdown_bps = 0
            if self._high_water_equity_ticks > 0:
                drawdown_bps = max(
                    0,
                    (self._high_water_equity_ticks - account.equity_ticks)
                    * 10_000
                    // self._high_water_equity_ticks,
                )
        return PortfolioMetrics(
            timestamp_ns=timestamp_ns or time.time_ns(),
            cash_ticks=account.cash_ticks,
            equity_ticks=account.equity_ticks,
            buying_power_ticks=account.buying_power_ticks,
            realized_pnl_ticks=account.realized_pnl_ticks,
            gross_exposure_ticks=gross,
            net_exposure_ticks=net,
            reserved_notional_ticks=self.reservations.gross_notional_ticks(),
            position_count=held,
            open_order_count=len(self.positions.open_orders()),
            drawdown_bps=drawdown_bps,
            intraday_pnl_ticks=account.intraday_pnl_ticks,
        )
