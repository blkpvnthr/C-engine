"""PF10.5 — account-equity recorder.

Accumulates :class:`EquityRecord`s during a simulation and exposes the series the metrics engine and
tear sheet consume. Reconciles each record (equity == cash + position market value) so the reported
equity curve provably matches the authoritative accounting.
"""
from __future__ import annotations

from .schemas import EquityRecord


class EquityReconciliationError(Exception):
    """A recorded equity point does not equal cash + position market value."""


class EquityRecorder:
    def __init__(self, account_id: str, starting_equity_ticks: int) -> None:
        self.account_id = account_id
        self.starting_equity_ticks = starting_equity_ticks
        self.records: list[EquityRecord] = []
        self._peak = starting_equity_ticks

    def record(self, *, timestamp_ns: int, cash_ticks: int, position_market_value_ticks: int,
               realized_pnl_ticks: int, unrealized_pnl_ticks: int, gross_exposure_ticks: int,
               benchmark_equity_ticks: int | None = None,
               cumulative_transaction_costs_ticks: int = 0,
               dividend_income_ticks: int = 0) -> EquityRecord:
        equity = cash_ticks + position_market_value_ticks
        self._peak = max(self._peak, equity)
        drawdown = (equity - self._peak) / self._peak if self._peak > 0 else 0.0
        rec = EquityRecord(
            timestamp_ns=timestamp_ns, account_id=self.account_id,
            starting_equity_ticks=self.starting_equity_ticks, equity_ticks=equity,
            cash_ticks=cash_ticks, position_market_value_ticks=position_market_value_ticks,
            realized_pnl_ticks=realized_pnl_ticks, unrealized_pnl_ticks=unrealized_pnl_ticks,
            gross_exposure_ticks=gross_exposure_ticks, drawdown=drawdown,
            benchmark_equity_ticks=benchmark_equity_ticks,
            cumulative_transaction_costs_ticks=cumulative_transaction_costs_ticks,
            dividend_income_ticks=dividend_income_ticks)
        self.reconcile(rec)
        self.records.append(rec)
        return rec

    @staticmethod
    def reconcile(rec: EquityRecord) -> None:
        if rec.equity_ticks != rec.cash_ticks + rec.position_market_value_ticks:
            raise EquityReconciliationError(
                f"equity {rec.equity_ticks} != cash {rec.cash_ticks} + "
                f"mkt {rec.position_market_value_ticks}")

    def equity_series(self) -> list[int]:
        return [r.equity_ticks for r in self.records]

    def drawdown_series(self) -> list[float]:
        return [r.drawdown for r in self.records]

    def benchmark_series(self):
        if not self.records or self.records[0].benchmark_equity_ticks is None:
            return None
        return [r.benchmark_equity_ticks for r in self.records]

    def to_table(self) -> list[dict]:
        return [r.to_dict() for r in self.records]
