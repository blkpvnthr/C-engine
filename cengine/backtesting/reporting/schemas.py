"""PF10.5 §13 — canonical account-equity event schema.

One :class:`EquityRecord` per sampled point (intraday or end-of-session). All money is integer
money-ticks (``MONEY_SCALE`` = 10_000/$), reconcilable against the authoritative ledger. Fields the
simulation cannot yet populate (settled/unsettled split, buying power) are explicit, not faked.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class EquityRecord:
    timestamp_ns: int
    account_id: str
    starting_equity_ticks: int
    equity_ticks: int                 # net liquidation value = cash + position market value
    cash_ticks: int
    position_market_value_ticks: int
    realized_pnl_ticks: int
    unrealized_pnl_ticks: int
    gross_exposure_ticks: int
    drawdown: float                   # <= 0, fraction from running-peak equity
    benchmark_equity_ticks: int | None = None
    dividend_income_ticks: int = 0
    reserved_capital_ticks: int = 0
    cumulative_transaction_costs_ticks: int = 0
    settled_cash_ticks: int | None = None     # None until settlement modeling (PF10.3+)
    unsettled_cash_ticks: int | None = None
    buying_power_ticks: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class BacktestManifest:
    run_id: str
    created_ns: int
    git_commit: str
    strategy: str
    account_id: str
    starting_equity_ticks: int
    n_equity_points: int
    simulation_contract_version: str
    reporting_version: str
    certification_status: str          # e.g. "integration-test"; never "certified" without evidence
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)
