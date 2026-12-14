"""PBM-M01/M02 — Pin Bar Magic faithful reference + corrected long-only.

Causal reproduction of the immutable Pine reference
(``docs/strategies/PBM_PIN_BAR_MAGIC_PINE_REFERENCE.pine``) — the new PRIMARY AMRL strategic
foundation. PBM-001 is a FAITHFUL port (entry trigger from the PREVIOUS bar high, stop from the
previous bar low − ATR·mult, long + analytical short); PBM-002 is the corrected executable
strictly-long-only variant (entry from the QUALIFYING pin-bar high, real protective stop below its
low − ATR·mult). No economic claim — reproduction + correction only; the profit-funded lifecycle
(PBM-004) supplies management, the native RiskEngine authorizes execution.

TradingView-vs-C-Engine execution semantics (documented): Pine ``strategy.entry(..., stop=trigger)``
is a stop-entry filled intrabar when price trades through the trigger; ``strategy.exit(trail_...)``
is a trailing stop in TICK units (the Pine labels say "pips"). C-Engine models entries/exits through
the persistent kernel + native risk authority; this module emits signals/levels only.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

MS = 10_000


# ------------------------------------------------------------------ indicators (causal)
class _RollingMean:
    def __init__(self, length: int) -> None:
        self._buf: deque[float] = deque(maxlen=length)
        self._len = length

    def update(self, value: float) -> float | None:
        self._buf.append(value)
        return sum(self._buf) / self._len if len(self._buf) == self._len else None


class EMA:
    """Pine ``ta.ema``: alpha = 2/(n+1), seeded with the SMA of the first ``length`` values."""

    def __init__(self, length: int) -> None:
        self.length = length
        self.alpha = 2.0 / (length + 1)
        self._seed: deque[float] = deque(maxlen=length)
        self._value: float | None = None

    def update(self, value: float) -> float | None:
        if self._value is None:
            self._seed.append(value)
            if len(self._seed) < self.length:
                return None
            self._value = sum(self._seed) / self.length
            return self._value
        self._value = value * self.alpha + self._value * (1 - self.alpha)
        return self._value


class WilderATR:
    """Pine ``ta.atr`` = RMA of true range, seeded with the SMA of the first ``length`` TRs."""

    def __init__(self, length: int) -> None:
        self.length = length
        self._tr: deque[float] = deque(maxlen=length)
        self._atr: float | None = None
        self._prev_close: float | None = None

    def update(self, high: float, low: float, close: float) -> float | None:
        tr = (high - low) if self._prev_close is None else max(
            high - low, abs(high - self._prev_close), abs(low - self._prev_close))
        self._prev_close = close
        if self._atr is None:
            self._tr.append(tr)
            if len(self._tr) < self.length:
                return None
            self._atr = sum(self._tr) / self.length
            return self._atr
        self._atr = (self._atr * (self.length - 1) + tr) / self.length
        return self._atr


# ------------------------------------------------------------------ candlestick geometry
def bullish_pin_bar(o: int, h: int, lo: int, c: int) -> bool:
    """Long lower wick (> 66% of range) — the Pine bullish pin-bar rule. Zero-range safe."""
    rng = h - lo
    if rng <= 0:
        return False
    lower_wick = min(o, c) - lo
    return lower_wick > 0.66 * rng


def bearish_pin_bar(o: int, h: int, lo: int, c: int) -> bool:
    """Long upper wick (> 66% of range) — the Pine bearish pin-bar rule. Zero-range safe."""
    rng = h - lo
    if rng <= 0:
        return False
    upper_wick = h - max(o, c)
    return upper_wick > 0.66 * rng


def _bull_pierce(o, h, lo, c, mas) -> bool:
    return any(m is not None and lo < m and o > m and c > m for m in mas)


def _bear_pierce(o, h, lo, c, mas) -> bool:
    return any(m is not None and h > m and o < m and c < m for m in mas)


@dataclass(frozen=True)
class PBMConfig:
    ema_fast: int = 6
    ema_medm: int = 18
    sma_slow: int = 50
    atr_period: int = 14
    atr_mult: float = 0.5
    risk_fraction: float = 0.03
    entry_cancel_bars: int = 3
    wick_threshold: float = 0.66   # kept for adaptive variants; PBM-001/002 use the rule above


@dataclass(frozen=True)
class EntryPlan:
    side: str                      # "long" | "short"
    trigger_ticks: int             # stop-entry trigger price
    stop_ticks: int                # initial protective stop
    risk_per_unit_ticks: int       # trigger-to-stop distance (sizing input; always positive)


@dataclass(frozen=True)
class PBMSignal:
    long_signal: bool
    short_signal: bool
    side: str | None
    entry_plan: EntryPlan | None
    fan_up: bool
    fan_dn: bool
    ema_recross_down: bool         # crossunder(fast, medm) -> exit long
    ema_recross_up: bool           # crossover(fast, medm)  -> exit short


class _PBMBase:
    """Shared indicator state + signal computation for the Pin Bar Magic variants."""

    def __init__(self, config: PBMConfig | None = None) -> None:
        self.cfg = config or PBMConfig()
        self._fast = EMA(self.cfg.ema_fast)
        self._medm = EMA(self.cfg.ema_medm)
        self._slow = _RollingMean(self.cfg.sma_slow)
        self._atr = WilderATR(self.cfg.atr_period)
        self._prev_fast: float | None = None
        self._prev_medm: float | None = None
        self._prev_high: int | None = None
        self._prev_low: int | None = None
        self._prev_atr: float | None = None
        self._bars_since_signal: int | None = None
        self.prev_high_ticks_at_signal: int | None = None

    def _indicators(self, bar):
        fast = self._fast.update(bar.close_ticks)
        medm = self._medm.update(bar.close_ticks)
        slow = self._slow.update(bar.close_ticks)
        atr = self._atr.update(bar.high_ticks, bar.low_ticks, bar.close_ticks)
        return fast, medm, slow, atr

    def should_cancel_pending(self) -> bool:
        return self._bars_since_signal is not None \
            and self._bars_since_signal > self.cfg.entry_cancel_bars

    def _compute(self, bar):
        fast, medm, slow, atr = self._indicators(bar)
        o, h, lo, c = bar.open_ticks, bar.high_ticks, bar.low_ticks, bar.close_ticks
        fan_up = fan_dn = False
        bull_pierce = bear_pierce = False
        if None not in (fast, medm, slow):
            fan_up = fast > medm > slow
            fan_dn = fast < medm < slow
            mas = (fast, medm, slow)
            bull_pierce = _bull_pierce(o, h, lo, c, mas)
            bear_pierce = _bear_pierce(o, h, lo, c, mas)
        bull_pin = bullish_pin_bar(o, h, lo, c)
        bear_pin = bearish_pin_bar(o, h, lo, c)
        long_sig = fan_up and bull_pin and bull_pierce
        short_sig = fan_dn and bear_pin and bear_pierce
        have_prev = (self._prev_fast is not None and self._prev_medm is not None
                     and fast is not None and medm is not None)
        recross_down = have_prev and self._prev_fast >= self._prev_medm and fast < medm
        recross_up = have_prev and self._prev_fast <= self._prev_medm and fast > medm
        return (fast, medm, slow, atr, fan_up, fan_dn, long_sig, short_sig,
                recross_down, recross_up)

    def _advance(self, bar, fast, medm, atr, fired: bool):
        if fired:
            self._bars_since_signal = 0
            self.prev_high_ticks_at_signal = self._prev_high
        elif self._bars_since_signal is not None:
            self._bars_since_signal += 1
        self._prev_fast, self._prev_medm = fast, medm
        self._prev_high, self._prev_low = bar.high_ticks, bar.low_ticks
        self._prev_atr = atr


class PBM001Reference(_PBMBase):
    """Faithful port — entry trigger = PREVIOUS bar high, stop = previous bar low − ATR[prev]·mult
    (reproduces the Pine high[1]/low[1]/atr[1]). Emits long and analytical short plans."""

    def on_bar(self, bar, *, in_position: bool) -> PBMSignal:
        (fast, medm, slow, atr, fan_up, fan_dn, long_sig, short_sig,
         recross_down, recross_up) = self._compute(bar)
        plan = None
        side = None
        fired = False
        if not in_position and (long_sig or short_sig) and self._prev_high is not None \
                and self._prev_low is not None and self._prev_atr is not None:
            if long_sig:
                trigger = self._prev_high
                stop = int(round(self._prev_low - self._prev_atr * self.cfg.atr_mult))
                if trigger - stop > 0:
                    plan = EntryPlan("long", trigger, stop, trigger - stop)
                    side = "long"
                    fired = True
            elif short_sig:
                trigger = self._prev_low
                stop = int(round(self._prev_high + self._prev_atr * self.cfg.atr_mult))
                if stop - trigger > 0:
                    plan = EntryPlan("short", trigger, stop, stop - trigger)
                    side = "short"
                    fired = True
        self._advance(bar, fast, medm, atr, fired)
        return PBMSignal(long_sig, short_sig, side, plan, fan_up, fan_dn,
                         recross_down, recross_up)


class PBM002LongOnly(_PBMBase):
    """Corrected executable LONG-ONLY variant — entry trigger = the QUALIFYING pin-bar high,
    stop = its low − ATR·mult (a real protective stop, not merely a sizing assumption). Short
    signals are surfaced only as rejection / deterioration context, never as executable entries."""

    def on_bar(self, bar, *, in_position: bool) -> PBMSignal:
        (fast, medm, slow, atr, fan_up, fan_dn, long_sig, short_sig,
         recross_down, recross_up) = self._compute(bar)
        plan = None
        side = None
        fired = False
        if not in_position and long_sig and atr is not None:
            trigger = bar.high_ticks                         # qualifying pin-bar high (corrected)
            stop = int(round(bar.low_ticks - atr * self.cfg.atr_mult))
            if trigger - stop > 0:                           # reject invalid/nonpositive risk
                plan = EntryPlan("long", trigger, stop, trigger - stop)
                side = "long"
                fired = True
        self._advance(bar, fast, medm, atr, fired)
        # short_sig is NEVER an executable entry here (strictly long-only); surfaced for context.
        return PBMSignal(long_sig, short_sig, side, plan, fan_up, fan_dn,
                         recross_down, recross_up)
