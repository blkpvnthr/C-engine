"""Feed-aware subscription capacity + prioritization (convergence §6 / M10.5.3).

Streaming subscriptions are capacity-bounded (IEX 30; SIP/delayed_sip larger; BOATS/
overnight conservative + entitlement-gated). This plans which symbols get an ACTIVE
streaming subscription under the feed's budget, by priority:

  1. open positions + protective exits   (risk-monitored — NEVER evicted)
  2. working orders                       (risk-monitored — NEVER evicted)
  3. pinned benchmark symbols
  4. active strategy candidates
  5. newly discovered candidates

Risk-monitored symbols (tiers 1-2) are ALWAYS admitted even if that exceeds the budget —
they are never silently evicted; the resulting over-budget condition is surfaced
(``mandatory_overflow``) so the runtime can fail closed for affected NEW entries and
report it in health. Broad-universe discovery is a separate concern from the active
streaming set. No entitlement is purchased here.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Iterable


class SubscriptionTier(IntEnum):
    POSITION_OR_EXIT = 1   # risk-monitored
    WORKING_ORDER = 2      # risk-monitored
    PINNED = 3
    ACTIVE_CANDIDATE = 4
    DISCOVERED = 5


_RISK_MONITORED_TIERS = frozenset(
    {SubscriptionTier.POSITION_OR_EXIT, SubscriptionTier.WORKING_ORDER}
)

# Feed streaming-subscription budgets. BOATS/overnight are conservative + UNVERIFIED
# (entitlement-gated, addendum §A/G); the IEX 30 operating constraint is preserved.
FEED_SUBSCRIPTION_LIMITS: dict[str, int] = {
    "iex": 30,
    "sip": 250,
    "delayed_sip": 250,
    "boats": 30,
    "overnight": 30,
}


def feed_capacity(feed: str, *, default: int = 30) -> int:
    """Return the streaming-subscription budget for a feed (conservative default 30)."""
    return FEED_SUBSCRIPTION_LIMITS.get(feed, default)


@dataclass(frozen=True, slots=True)
class SubscriptionRequest:
    symbol: str
    tier: SubscriptionTier

    @property
    def risk_monitored(self) -> bool:
        return self.tier in _RISK_MONITORED_TIERS


@dataclass(frozen=True, slots=True)
class SubscriptionPlan:
    admitted: tuple[str, ...]            # symbols to actively stream (priority order)
    deferred: tuple[str, ...]            # not streamed this cycle (over budget)
    capacity: int
    overflow: bool                       # some requested symbols were deferred
    mandatory_overflow: bool             # risk-monitored demand alone exceeds the budget


def plan_subscriptions(
    requests: Iterable[SubscriptionRequest], *, capacity: int
) -> SubscriptionPlan:
    """Admit symbols under ``capacity`` by priority; never evict risk-monitored symbols."""
    if capacity <= 0:
        raise ValueError("capacity must be positive")

    # Dedup by symbol, keeping the highest-priority (lowest tier number) occurrence.
    best: dict[str, SubscriptionTier] = {}
    for req in requests:
        cur = best.get(req.symbol)
        if cur is None or req.tier < cur:
            best[req.symbol] = req.tier
    # Stable order: by tier, then symbol (deterministic).
    ordered = sorted(best.items(), key=lambda kv: (int(kv[1]), kv[0]))

    mandatory = [s for s, t in ordered if t in _RISK_MONITORED_TIERS]
    optional = [s for s, t in ordered if t not in _RISK_MONITORED_TIERS]

    admitted: list[str] = list(mandatory)  # risk-monitored are always admitted
    mandatory_overflow = len(mandatory) > capacity

    remaining = capacity - len(admitted)
    admitted_optional = optional[:remaining] if remaining > 0 else []
    admitted.extend(admitted_optional)

    deferred = optional[len(admitted_optional):]
    return SubscriptionPlan(
        admitted=tuple(admitted),
        deferred=tuple(deferred),
        capacity=capacity,
        overflow=bool(deferred) or mandatory_overflow,
        mandatory_overflow=mandatory_overflow,
    )
