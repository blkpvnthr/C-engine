"""Execution-constraint impact modeling (PEAO-M1; reconciliation gaps G5/G6).

Quantifies the purely-mechanical consequence of C-Engine's whole-share + absolute-min-notional
execution model at a given equity level. This is the mechanistic half of the account-divergence
investigation (directive §4): it needs no live data, only the sizing arithmetic the engine
already performs, and it isolates how a small ($821) account is structurally penalized versus a
large ($10,000) one on an identical target allocation.

The model is deliberately simple and exact so it can be hand-verified and composed into the
multi-equity simulation lab (M3).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class AllocationQuantization:
    """Result of quantizing one target allocation under the engine's execution constraints."""

    equity: float
    price: float
    target_weight: float
    intended_notional: float
    shares: float
    deployed_notional: float
    cash_drag: float
    excluded: bool
    exclusion_reason: Optional[str] = None


def quantize_allocation(
    equity: float,
    price: float,
    target_weight: float,
    min_notional: float,
    fractionable: bool,
) -> AllocationQuantization:
    """Model deploying ``target_weight`` of ``equity`` into a name priced at ``price``.

    ``cash_drag`` is the fraction of the intended allocation that cannot be deployed — the
    structural tax whole-share rounding imposes, which is severe for small accounts and
    negligible for large ones. A position whose intended notional is below ``min_notional``, or
    that rounds to zero whole shares, is ``excluded``.
    """
    intended = equity * target_weight

    if intended < min_notional:
        return AllocationQuantization(
            equity=equity,
            price=price,
            target_weight=target_weight,
            intended_notional=intended,
            shares=0.0,
            deployed_notional=0.0,
            cash_drag=1.0 if intended > 0 else 0.0,
            excluded=True,
            exclusion_reason="below_min_notional",
        )

    if fractionable:
        shares = intended / price if price > 0 else 0.0
    elif price > 0:
        # Floor to whole shares, but tolerate float-epsilon shortfalls below an exact share
        # boundary (e.g. 9.9999999998 -> 10) so IEEE-754 rounding never silently drops a share.
        raw = intended / price
        shares = float(math.floor(raw + 1e-9))
    else:
        shares = 0.0

    deployed = shares * price
    cash_drag = ((intended - deployed) / intended) if intended > 0 else 0.0
    excluded = shares <= 0.0
    reason = "whole_share_rounds_to_zero" if excluded else None

    return AllocationQuantization(
        equity=equity,
        price=price,
        target_weight=target_weight,
        intended_notional=intended,
        shares=shares,
        deployed_notional=deployed,
        cash_drag=cash_drag,
        excluded=excluded,
        exclusion_reason=reason,
    )
