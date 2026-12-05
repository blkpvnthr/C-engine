"""Autonomous intelligence scheduler (M9 §11).

Fires scheduled assessments at fixed America/New_York wall-clock times on trading
days, honouring the existing NYSE calendar (holidays, early closes, DST) via
:mod:`cengine.runtime.calendar`. There is no cron mechanism in the engine; this
is a ``_due``-style state machine: each tick (``now_ns`` injected) checks whether
a target ET time for *today* has passed and has not yet fired, and returns the
list of newly-due assessments. It is pure and deterministic for testing.

Event-driven assessments (significant news, abnormal volatility, major sentiment
shifts, detected regime transitions) are handled by the service, not here.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from cengine.runtime import calendar as cal

from .config import INTELLIGENCE_SCHEDULE

_ET = ZoneInfo("America/New_York")


@dataclass
class ScheduledAssessment:
    label: str
    hour: int
    minute: int

    def target_today(self, et_now: _dt.datetime) -> _dt.datetime:
        return et_now.replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)


@dataclass
class IntelligenceScheduler:
    """Fires the §11 assessment cadence on trading days (ET)."""

    schedule: tuple[tuple[int, int, str], ...] = INTELLIGENCE_SCHEDULE
    _fired: dict[str, str] = field(default_factory=dict)  # label -> trade_date fired

    def __post_init__(self) -> None:
        self._assessments = [ScheduledAssessment(lbl, h, m) for (h, m, lbl) in self.schedule]

    def due(self, now_ns: int) -> list[str]:
        """Return labels whose ET target has passed today and not yet fired.

        Some assessments (overnight/premarket/post-market/daily-aggregation) run on
        any calendar day; the intraday ones require a trading day. We gate the
        intraday-session labels on ``is_trading_day`` and let the research-window
        labels run daily.
        """
        et_now = _dt.datetime.fromtimestamp(now_ns / 1e9, tz=_ET)
        today = et_now.date().isoformat()
        trading = cal.is_trading_day(et_now.date())
        research_labels = {
            "overnight_international",
            "premarket_macro",
            "post_market",
            "daily_aggregation",
        }

        due: list[str] = []
        for a in self._assessments:
            if self._fired.get(a.label) == today:
                continue
            # Intraday session assessments only on trading days.
            if a.label not in research_labels and not trading:
                continue
            if et_now >= a.target_today(et_now):
                due.append(a.label)
                self._fired[a.label] = today
        return due

    def reset_day(self) -> None:
        self._fired.clear()

    def next_due(self, now_ns: int) -> tuple[str, int] | None:
        """Return (label, ns) of the next upcoming assessment today, or None."""
        et_now = _dt.datetime.fromtimestamp(now_ns / 1e9, tz=_ET)
        today = et_now.date().isoformat()
        upcoming: list[tuple[int, str]] = []
        for a in self._assessments:
            if self._fired.get(a.label) == today:
                continue
            target = a.target_today(et_now)
            if target >= et_now:
                upcoming.append((int(target.timestamp() * 1e9), a.label))
        if not upcoming:
            return None
        ns, label = min(upcoming)
        return label, ns
