"""Multi-session market model incl. the overnight (BOATS) window (M10.1/M10.8/M10.10).

The baseline ``cengine.runtime.calendar.SessionPhase`` distinguishes
CLOSED/PRE_MARKET/REGULAR/AFTER_HOURS but folds the Blue Ocean ATS overnight window
(20:00-04:00 ET, Sun night-Fri morning) into CLOSED. M10 needs that window as a
first-class session for (a) session-conditioned intelligence features and (b)
session-aware execution constraints (overnight is limit-only, TIF day/gtc, NMS
``overnight_tradable`` only).

This module EXTENDS the authoritative calendar (reusing its holiday/early-close logic)
WITHOUT mutating it, so the running engine's existing phase behavior is untouched. It is
best-effort (documented), never an authorization to trade by itself; the native
RiskEngine + OrderManager remain the only execution authority.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from enum import Enum
from zoneinfo import ZoneInfo

from cengine.runtime.calendar import early_closes, is_trading_day

SESSION_MODEL_VERSION = "m10-market-session-1.0.0"
SESSION_FEATURE_VERSION = "m10-session-features-1.0.0"
_ET = ZoneInfo("America/New_York")


class MarketSession(str, Enum):
    OVERNIGHT = "overnight"        # 20:00-04:00 ET (Blue Ocean ATS), Sun night-Fri morning
    PRE_MARKET = "pre_market"      # 04:00-09:30 ET
    REGULAR = "regular"            # 09:30-16:00 ET (13:00 on early-close days)
    AFTER_HOURS = "after_hours"    # close-20:00 ET
    CLOSED = "closed"              # weekend/holiday with no eligible session


# Stable ordering for one-hot feature encoding.
SESSION_ORDER: tuple[MarketSession, ...] = (
    MarketSession.OVERNIGHT, MarketSession.PRE_MARKET, MarketSession.REGULAR,
    MarketSession.AFTER_HOURS, MarketSession.CLOSED,
)


def _et(ts_ns: int) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(ts_ns / 1e9, tz=_ET)


def market_session(ts_ns: int) -> MarketSession:
    """Classify a UTC-ns timestamp into a :class:`MarketSession` (ET, DST-aware).

    Overnight is modelled as 20:00-24:00 on an evening that leads into a trading day,
    plus 00:00-04:00 on a trading day's morning. This mirrors Alpaca's documented
    overnight availability (Sun night through Fri morning), including skipping the
    night before a holiday/weekend.
    """
    now = _et(ts_ns)
    d = now.date()
    mins = now.hour * 60 + now.minute
    trading_today = is_trading_day(d)

    if trading_today:
        close = 13 * 60 if d in early_closes(d.year) else 16 * 60
        if 4 * 60 <= mins < 9 * 60 + 30:
            return MarketSession.PRE_MARKET
        if 9 * 60 + 30 <= mins < close:
            return MarketSession.REGULAR
        if close <= mins < 20 * 60:
            return MarketSession.AFTER_HOURS

    # Overnight evening [20:00, 24:00): active if the next calendar day trades.
    if mins >= 20 * 60:
        return (MarketSession.OVERNIGHT
                if is_trading_day(d + _dt.timedelta(days=1)) else MarketSession.CLOSED)
    # Overnight morning [00:00, 04:00): active if today itself trades.
    if mins < 4 * 60:
        return MarketSession.OVERNIGHT if trading_today else MarketSession.CLOSED
    return MarketSession.CLOSED


@dataclass(frozen=True, slots=True)
class SessionOrderPolicy:
    """Provider-supported order constraints for a session (see provider_capabilities.json).

    This describes what Alpaca PERMITS per session; it does not authorize an order. The
    native RiskEngine + OrderManager remain the sole execution authority.
    """

    session: MarketSession
    allows_orders: bool
    market_allowed: bool
    limit_required: bool
    extended_hours_flag: bool
    time_in_force: tuple[str, ...]
    requires_overnight_tradable: bool


def session_order_policy(session: MarketSession) -> SessionOrderPolicy:
    if session is MarketSession.REGULAR:
        return SessionOrderPolicy(session, True, True, False, False, ("day", "gtc"), False)
    if session in (MarketSession.PRE_MARKET, MarketSession.AFTER_HOURS):
        # Extended hours: limit-only, extended_hours flag set, day TIF.
        return SessionOrderPolicy(session, True, False, True, True, ("day",), False)
    if session is MarketSession.OVERNIGHT:
        # Blue Ocean ATS: limit-only, extended_hours flag, day/gtc, NMS overnight_tradable.
        return SessionOrderPolicy(session, True, False, True, True, ("day", "gtc"), True)
    return SessionOrderPolicy(session, False, False, True, False, (), False)


def is_execution_session(session: MarketSession) -> bool:
    return session is not MarketSession.CLOSED


def is_extended_hours(session: MarketSession) -> bool:
    return session in (MarketSession.OVERNIGHT, MarketSession.PRE_MARKET,
                       MarketSession.AFTER_HOURS)


def session_features(ts_ns: int) -> dict:
    """Point-in-time, leak-free session-conditioning features for a timestamp.

    All derived deterministically from the decision timestamp itself (no market data),
    so they can never leak future information. Consumed by session-conditioned ATPI
    (M10.8); the one-hot order is fixed by :data:`SESSION_ORDER`.
    """
    now = _et(ts_ns)
    session = market_session(ts_ns)
    minute_of_day = now.hour * 60 + now.minute
    feats: dict[str, float] = {f"session_{s.value}": 1.0 if s is session else 0.0
                               for s in SESSION_ORDER}
    feats["minute_of_day"] = float(minute_of_day)
    feats["minute_of_day_frac"] = minute_of_day / 1440.0
    feats["day_of_week"] = float(now.weekday())
    feats["is_regular"] = 1.0 if session is MarketSession.REGULAR else 0.0
    feats["is_overnight"] = 1.0 if session is MarketSession.OVERNIGHT else 0.0
    feats["is_extended_hours"] = 1.0 if is_extended_hours(session) else 0.0
    feats["feature_version"] = SESSION_FEATURE_VERSION
    return feats


SESSION_FEATURE_NAMES: tuple[str, ...] = (
    *(f"session_{s.value}" for s in SESSION_ORDER),
    "minute_of_day", "minute_of_day_frac", "day_of_week",
    "is_regular", "is_overnight", "is_extended_hours",
)
