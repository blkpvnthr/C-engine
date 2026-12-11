"""Time-weighted and cash-flow-adjusted return primitives (PEAO-M1, directive §4).

C-Engine records only raw point-in-time equity snapshots (reconciliation gap G3): a naive
``(end - begin) / begin`` on a live account conflates genuine trading performance with
deposits and withdrawals. These two primitives correct that:

* :func:`modified_dietz_return` — a single-period approximation that weights each external
  flow by the fraction of the period it was invested.
* :func:`linked_time_weighted_return` — true revaluation TWR: the equity path is split at
  every external flow and the sub-period market returns are geometrically linked, so capital
  flows cannot distort the measured return.

Both are pure float math (dollars). Callers convert fixed-point ticks to dollars upstream.
Every ill-defined input (non-positive capital base, empty/singleton series) returns ``None``
— never a silent ``0.0`` — so "undefined" and "flat" are never confused.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence


@dataclass(frozen=True)
class CashFlow:
    """An external capital flow (deposit > 0, withdrawal < 0).

    Two addressing modes, matching the two primitives:

    * ``weight`` — for :func:`modified_dietz_return`: the fraction of the period the flow was
      invested (1.0 = present the whole period, 0.0 = arrived at the very end).
    * ``index`` — for :func:`linked_time_weighted_return`: the equity-sample index at whose
      start the flow was applied (so ``equities[index]`` already includes it).
    """

    amount: float
    weight: Optional[float] = None
    index: Optional[int] = None


def modified_dietz_return(
    begin_value: float,
    end_value: float,
    flows: Sequence[CashFlow],
) -> Optional[float]:
    """Modified-Dietz return over one period.

    ``r = (EMV - BMV - sum(flows)) / (BMV + sum(weight_i * flow_i))``.

    Returns ``None`` when the average capital base is non-positive (undefined).
    """
    net_flow = sum(f.amount for f in flows)
    weighted_flow = sum((f.weight if f.weight is not None else 1.0) * f.amount for f in flows)
    average_capital = begin_value + weighted_flow
    if average_capital <= 0.0:
        return None
    return (end_value - begin_value - net_flow) / average_capital


def linked_time_weighted_return(
    equities: Sequence[float],
    flows: Sequence[CashFlow],
) -> Optional[float]:
    """True time-weighted return by revaluation at each external flow.

    ``equities`` is sampled at every sub-period boundary; a flow with ``index == i`` is applied
    entering sample ``i`` (so ``equities[i]`` includes it). For each step ``i-1 -> i`` the
    market holding-period return is ``(equities[i] - flow_at_i) / equities[i-1]``; the sub-period
    returns are geometrically linked. Returns ``None`` for an empty/singleton series or when any
    sub-period begins at a non-positive capital base (undefined).
    """
    if len(equities) < 2:
        return None
    flow_by_index = {f.index: f.amount for f in flows if f.index is not None}
    product = 1.0
    for i in range(1, len(equities)):
        begin = equities[i - 1]
        if begin <= 0.0:
            return None
        market_end = equities[i] - flow_by_index.get(i, 0.0)
        product *= market_end / begin
    return product - 1.0
