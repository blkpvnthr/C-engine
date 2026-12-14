"""Shared strictly-long-only structural invariant (defense in depth).

The native C++ RiskEngine does not — and by its RiskRejectReason set cannot — reject short or
oversell orders; its authority is market-data / buying-power / exposure / notional / price risk.
C-Engine's profit-funded strategy is STRICTLY LONG-ONLY, so this account-configurable structural
check is enforced at the ONE shared risk-adapter seam used by historical, paper and live execution
prep — never simulation-only. It runs BEFORE (not instead of) the native engine, which stays the
sole authoritative pre-trade RISK evaluator.

Reservation-aware: callers pass the projected position AFTER outstanding sell reservations (via the
native adapter's ``reservations.projected_position``), so concurrent/partial pending sells cannot
combine into an oversell.
"""
from __future__ import annotations


def long_only_violation(*, side_is_buy: bool, quantity: int, projected_position: int) -> str | None:
    """Return a rejection reason if ``quantity`` would drive the (reservation-adjusted) position
    below zero — a naked short or an oversell — else ``None``. A buy never creates a short."""
    if side_is_buy:
        return None
    resulting = projected_position - quantity
    if resulting < 0:
        return (f"long-only: sell {quantity} would drive position to {resulting} "
                f"(projected {projected_position}) — short/oversell forbidden")
    return None
