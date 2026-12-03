"""Overnight trade-date rollover, asset eligibility, and 24/5 order constraints.

Addendum §D/§E/§F (Alpaca 24/5). Pure/deterministic over injected timestamps + metadata.

§D trade-date rollover: in 24/5 trading the overnight session (20:00-04:00 ET) attributes
to the NEXT trading date, using the authoritative exchange calendar (weekends, holidays,
early closes, DST via zoneinfo) — not weekday arithmetic.

§E overnight asset eligibility: ``overnight_tradable`` + ``overnight_halted`` metadata with
a freshness window; FAIL-CLOSED when eligibility is unknown, stale, halted, or not tradable
(never inferred from daytime tradability). Refresh targets 19:55 ET on trading evenings; a
process starting after that must refresh at startup.

§F 24/5 order constraints: provider-documented overnight order rules (limit-only, DAY/GTC
TIF, extended-hours designation, fractional restriction) as a pure evaluator. These are
PROVIDER restrictions; stricter internal C-Engine risk policy composes on top, and the
native C++ RiskEngine remains the mandatory final authority. Overnight EXECUTION stays
disabled pending separate authorization (gated elsewhere).
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from cengine.runtime.calendar import is_trading_day

_ET = ZoneInfo("America/New_York")

OVERNIGHT_EVENING_MINUTE = 20 * 60  # 20:00 ET
OVERNIGHT_MORNING_MINUTE = 4 * 60   # 04:00 ET
ELIGIBILITY_REFRESH_MINUTE = 19 * 60 + 55  # 19:55 ET


def _et(ts_ns: int) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(ts_ns / 1e9, tz=_ET)


def _next_trading_day_on_or_after(d: _dt.date) -> _dt.date:
    for _ in range(14):  # bounded scan across long holiday weekends
        if is_trading_day(d):
            return d
        d = d + _dt.timedelta(days=1)
    return d


def trade_date(ts_ns: int) -> _dt.date:
    """24/5 trade-date attribution (overnight rolls to the next trading date, §D)."""
    et = _et(ts_ns)
    minute = et.hour * 60 + et.minute
    d = et.date()
    if minute >= OVERNIGHT_EVENING_MINUTE:
        # Evening overnight leg -> the trading day that this night leads into.
        return _next_trading_day_on_or_after(d + _dt.timedelta(days=1))
    if minute < OVERNIGHT_MORNING_MINUTE:
        # Early-morning overnight leg -> the trading day it precedes/belongs to.
        return _next_trading_day_on_or_after(d)
    # Daytime (04:00-20:00): today if it trades, else the next trading day.
    return _next_trading_day_on_or_after(d)


def next_eligibility_refresh_ns(now_ns: int) -> int:
    """Timestamp (ns) of the next 19:55 ET eligibility refresh on a trading day (§E)."""
    et = _et(now_ns)
    candidate = et.replace(hour=19, minute=55, second=0, microsecond=0)
    if et >= candidate:
        candidate = candidate + _dt.timedelta(days=1)
    for _ in range(14):
        if is_trading_day(candidate.date()):
            return int(candidate.timestamp() * 1e9)
        candidate = candidate + _dt.timedelta(days=1)
    return int(candidate.timestamp() * 1e9)


@dataclass(frozen=True, slots=True)
class AssetOvernightStatus:
    symbol: str
    overnight_tradable: bool
    overnight_halted: bool
    refreshed_ns: int


class OvernightAssetEligibility:
    """Fail-closed overnight asset-eligibility store with a freshness window (§E)."""

    def __init__(self, *, max_age_ns: int) -> None:
        if max_age_ns <= 0:
            raise ValueError("max_age_ns must be positive")
        self._max_age = max_age_ns
        self._status: dict[str, AssetOvernightStatus] = {}
        self._last_refresh_ns: int | None = None

    def refresh(self, statuses, now_ns: int) -> None:
        for s in statuses:
            self._status[s.symbol] = AssetOvernightStatus(
                symbol=s.symbol, overnight_tradable=s.overnight_tradable,
                overnight_halted=s.overnight_halted, refreshed_ns=now_ns,
            )
        self._last_refresh_ns = now_ns

    def needs_startup_refresh(self, now_ns: int) -> bool:
        """A process with no (or stale) eligibility data must refresh before overnight use."""
        if self._last_refresh_ns is None:
            return True
        return (now_ns - self._last_refresh_ns) > self._max_age

    def is_overnight_eligible(self, symbol: str, now_ns: int) -> tuple[bool, str]:
        """Return (eligible, reason). Fail-closed on unknown/stale/halted/not-tradable."""
        s = self._status.get(symbol)
        if s is None:
            return False, "overnight_eligibility_unknown"
        if (now_ns - s.refreshed_ns) > self._max_age:
            return False, "overnight_eligibility_stale"
        if s.overnight_halted:
            return False, "overnight_halted"
        if not s.overnight_tradable:
            return False, "overnight_not_tradable"
        return True, ""


# §F — provider-documented 24/5 order constraints (overnight). Reason "" means acceptable.
_OVERNIGHT_SUPPORTED_TIF = frozenset({"day", "gtc"})


def evaluate_overnight_order(
    *,
    order_type: str,
    time_in_force: str,
    extended_hours: bool,
    is_fractional: bool,
    allow_fractional: bool = False,
) -> str:
    """Validate an overnight order against documented provider rules (§F). Reason or "".

    Rules (provider): overnight requires a LIMIT order, DAY or GTC time-in-force, and the
    extended-hours designation. Fractional overnight quantities are restricted and blocked
    unless the operator has explicitly allowed them (``allow_fractional``) — distinguishing
    the provider restriction from a possibly-stricter internal policy.
    """
    if str(order_type).lower() != "limit":
        return "overnight_requires_limit"
    if str(time_in_force).lower() not in _OVERNIGHT_SUPPORTED_TIF:
        return "overnight_tif_unsupported"
    if not extended_hours:
        return "extended_hours_required"
    if is_fractional and not allow_fractional:
        return "overnight_fractional_not_permitted"
    return ""
