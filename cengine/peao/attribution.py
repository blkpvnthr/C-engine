"""Account-specific performance attribution (PEAO-M1, directive §4).

Reads an account's *own* genuine journal records and produces normalized, honestly-bounded
performance metrics. The engine consumes already-parsed records (dicts with ``kind`` +
``payload``) so it is pure and testable; :func:`load_journal_records` is the thin file adapter.

Honesty contract (see ``docs/peao/m0_architecture_reconciliation.md`` §5):

* No equity observations -> :class:`AttributionStatus.INSUFFICIENT_DATA` (e.g. account02, which
  has no local lakehouse). Nothing is fabricated.
* No genuine closed round-trips -> net expectancy is **withheld**, never reported as ``0``.
* A suspected UNRECORDED capital flow (a large equity discontinuity with no accompanying flow
  record — an account-funding deposit is not a +99,900% return) -> the naive time-weighted
  return across it is **withheld** and the flow surfaced; status degrades to
  :class:`AttributionStatus.PARTIAL`. The engine never books an unrecorded flow as performance.

The engine computes nothing it cannot defend from the records in hand; every limitation is
recorded in ``notes``.
"""

from __future__ import annotations

import enum
import json
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

from cengine.peao.returns import linked_time_weighted_return

# A single-step equity ratio beyond this (±) with no matching flow record is treated as a
# suspected unrecorded external capital flow rather than genuine performance.
SUSPECTED_FLOW_STEP_THRESHOLD = 0.50


class AttributionStatus(enum.Enum):
    """Outcome of an attribution run."""

    OK = "ok"
    PARTIAL = "partial"
    INSUFFICIENT_DATA = "insufficient_data"


@dataclass(frozen=True)
class AccountAttributionReport:
    """Normalized, honestly-bounded account performance attribution (directive §4)."""

    account_id: str
    status: AttributionStatus
    data_available: bool
    observations: int
    time_span_ns: Optional[Tuple[int, int]] = None
    begin_equity: Optional[float] = None
    end_equity: Optional[float] = None
    peak_equity: Optional[float] = None
    simple_return: Optional[float] = None
    time_weighted_return: Optional[float] = None
    max_drawdown: Optional[float] = None
    capital_utilization_mean: Optional[float] = None
    turnover: Optional[float] = None
    order_count: int = 0
    fill_count: int = 0
    rejection_count: int = 0
    fill_rate: Optional[float] = None
    closed_trade_count: int = 0
    net_expectancy_per_trade: Optional[float] = None
    flows_available: bool = False
    suspected_unrecorded_flows: int = 0
    trustworthy_window_observations: int = 0
    trustworthy_window_return: Optional[float] = None
    trustworthy_window_begin_equity: Optional[float] = None
    trustworthy_window_end_equity: Optional[float] = None
    notes: List[str] = field(default_factory=list)


def _max_drawdown(equities: Sequence[float]) -> float:
    """Largest peak-to-trough decline as a (<= 0) fraction; 0.0 if monotonically non-decreasing."""
    peak = equities[0]
    worst = 0.0
    for v in equities:
        if v > peak:
            peak = v
        if peak > 0:
            dd = (v - peak) / peak
            if dd < worst:
                worst = dd
    return worst


def attribute_account(
    account_id: str,
    records: Iterable[dict],
    price_scale: int,
) -> AccountAttributionReport:
    """Attribute one account's performance from its genuine journal records."""
    equities: List[float] = []
    timestamps: List[int] = []
    gross: List[float] = []
    realized: List[float] = []
    order_count = 0
    rejection_count = 0
    fill_count = 0

    for rec in records:
        kind = rec.get("kind")
        payload = rec.get("payload", {})
        if kind == "portfolio_metrics":
            eq_ticks = payload.get("equity_ticks")
            if eq_ticks is None:
                continue
            equities.append(eq_ticks / price_scale)
            gross.append(payload.get("gross_exposure_ticks", 0) / price_scale)
            realized.append(payload.get("realized_pnl_ticks", 0) / price_scale)
            ts = payload.get("timestamp_ns")
            if ts is not None:
                timestamps.append(int(ts))
        elif kind == "order_event":
            event = payload.get("event")
            if event == "created":
                order_count += 1
            elif event in ("rejected", "canceled", "cancelled"):
                if event == "rejected":
                    rejection_count += 1
        elif kind == "execution_update":
            status = payload.get("status")
            filled_qty = payload.get("cumulative_filled_quantity", 0) or 0
            if status == "filled" or (status == "partially_filled" and filled_qty > 0):
                fill_count += 1

    notes: List[str] = []

    if not equities:
        notes.append(
            "No portfolio_metrics equity observations for this account "
            "(e.g. no local lakehouse/journal namespace); attribution withheld."
        )
        return AccountAttributionReport(
            account_id=account_id,
            status=AttributionStatus.INSUFFICIENT_DATA,
            data_available=False,
            observations=0,
            order_count=order_count,
            rejection_count=rejection_count,
            fill_count=fill_count,
            notes=notes,
        )

    begin_equity = equities[0]
    end_equity = equities[-1]
    peak_equity = max(equities)

    # Suspected unrecorded capital flows: large single-step discontinuities with no flow record.
    # Each such step splits the equity path into a flow-free segment boundary.
    flow_steps: List[int] = []
    for i in range(1, len(equities)):
        prev = equities[i - 1]
        if prev > 0 and abs(equities[i] / prev - 1.0) > SUSPECTED_FLOW_STEP_THRESHOLD:
            flow_steps.append(i)
    suspected_flows = len(flow_steps)

    simple_return = (end_equity / begin_equity - 1.0) if begin_equity > 0 else None

    # Trustworthy flow-free sub-window: the largest contiguous segment between suspected flows.
    twr_window_obs = 0
    twr_window_return: Optional[float] = None
    twr_window_begin: Optional[float] = None
    twr_window_end: Optional[float] = None

    # We have no external-flow feed on main (reconciliation gap G3); flows_available stays False.
    if suspected_flows > 0:
        twr: Optional[float] = None
        # Segment boundaries start at 0 and at each flow step.
        seg_starts = [0] + flow_steps
        seg_bounds = list(zip(seg_starts, flow_steps + [len(equities)]))
        best = max(seg_bounds, key=lambda b: b[1] - b[0])
        seg = equities[best[0]:best[1]]
        if len(seg) >= 2:
            twr_window_obs = len(seg)
            twr_window_return = linked_time_weighted_return(equities=seg, flows=[])
            twr_window_begin = seg[0]
            twr_window_end = seg[-1]
        notes.append(
            f"{suspected_flows} suspected unrecorded capital flow(s) detected (single-step "
            f"equity change > {SUSPECTED_FLOW_STEP_THRESHOLD:.0%}); overall time-weighted return "
            "withheld across the discontinuity rather than booking a flow as performance. "
            "Trustworthy metrics are reported over the largest flow-free sub-window "
            f"({twr_window_obs} obs). Supply an external-flow record series for a full-window TWR."
        )
    else:
        twr = linked_time_weighted_return(equities=equities, flows=[])
        notes.append(
            "No external capital-flow feed available on this branch; with no suspected flows, "
            "the time-weighted return equals the simple return over the window."
        )

    max_dd = _max_drawdown(equities)

    # Capital utilization: mean gross-exposure / equity where equity is positive.
    utils = [g / e for g, e in zip(gross, equities) if e > 0]
    capital_utilization_mean = (sum(utils) / len(utils)) if utils else None

    # Closed round-trips are proxied by changes in cumulative realized P&L (the engine does not
    # materialize gold/position_outcomes). All-zero realized P&L => no genuine closed trades.
    closed_trade_count = 0
    last = realized[0] if realized else 0.0
    for v in realized[1:]:
        if v != last:
            closed_trade_count += 1
            last = v

    if closed_trade_count == 0:
        net_expectancy = None
        notes.append(
            "No genuine closed round-trips observed (cumulative realized P&L never changed); "
            "net expectancy per trade withheld rather than reported as zero."
        )
    else:
        net_expectancy = (realized[-1] - realized[0]) / closed_trade_count

    fill_rate = (fill_count / order_count) if order_count > 0 else None

    status = AttributionStatus.PARTIAL if suspected_flows > 0 else AttributionStatus.OK

    return AccountAttributionReport(
        account_id=account_id,
        status=status,
        data_available=True,
        observations=len(equities),
        time_span_ns=(min(timestamps), max(timestamps)) if timestamps else None,
        begin_equity=begin_equity,
        end_equity=end_equity,
        peak_equity=peak_equity,
        simple_return=simple_return,
        time_weighted_return=twr,
        max_drawdown=max_dd,
        capital_utilization_mean=capital_utilization_mean,
        turnover=None,
        order_count=order_count,
        fill_count=fill_count,
        rejection_count=rejection_count,
        fill_rate=fill_rate,
        closed_trade_count=closed_trade_count,
        net_expectancy_per_trade=net_expectancy,
        flows_available=False,
        suspected_unrecorded_flows=suspected_flows,
        trustworthy_window_observations=twr_window_obs,
        trustworthy_window_return=twr_window_return,
        trustworthy_window_begin_equity=twr_window_begin,
        trustworthy_window_end_equity=twr_window_end,
        notes=notes,
    )


def load_journal_records(path: str) -> Iterable[dict]:
    """Thin file adapter: yield parsed JSONL records from an audit journal (skips bad lines)."""
    with open(path, "r") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue
