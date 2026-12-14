"""AMRL-M02 / STV-001 — faithful deterministic SuperTrend + whale-volume reference policy.

A causal, deterministic reproduction of the immutable Pine reference
(``docs/strategies/STV_SUPERTREND_PINE_REFERENCE.pine``). All indicators use only information
available through the current bar. No economic claim is made — this is a reproduction reference and
the initialization point for STV-002+ (equity-conditioned / profit-funded / Bayesian / Meta-RL).

TradingView vs C-Engine execution semantics (documented differences, directive §5):
- SuperTrend uses the canonical TradingView ``ta.supertrend`` recursion with Wilder ATR (``ta.atr``
  = RMA of true range). Direction is -1 in an uptrend (support/``up`` band active) and +1 in a
  downtrend — matching the Pine ``dir < 0`` long convention. ``flipLong`` = ``dir < 0 and dir[1] >= 0``.
- Pine ``strategy.exit`` fills TP limits / the shared stop INTRABAR. The reference models this
  conservatively bar-by-bar: within a bar the STOP is evaluated against the low BEFORE the TP ladder
  against the high (worst-case ordering), so a bar that spans both the stop and a TP is treated as a
  stop. Partial TP quantities (33/33/34%) are reported; the kernel applies them as fills.
- Fills in live C-Engine occur via the native-risk-authorized order path; here the policy only emits
  signals/levels — it never executes.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

MS = 10_000


class SuperTrend:
    """Canonical TradingView ``ta.supertrend`` (Wilder ATR). ``update`` returns the integer
    direction (-1 uptrend / +1 downtrend) or None until the ATR is warm."""

    def __init__(self, atr_len: int, factor: float) -> None:
        self.atr_len = atr_len
        self.factor = factor
        self._tr: deque[int] = deque(maxlen=atr_len)
        self._atr: float | None = None
        self._prev_close: int | None = None
        self._up_prev: float | None = None
        self._dn_prev: float | None = None
        self._dir_prev: int | None = None
        self._st_prev: float | None = None

    def update(self, high: int, low: int, close: int) -> int | None:
        tr = (high - low) if self._prev_close is None else max(
            high - low, abs(high - self._prev_close), abs(low - self._prev_close))
        # Wilder RMA ATR seeded by SMA of the first atr_len true ranges.
        if self._atr is None:
            self._tr.append(tr)
            if len(self._tr) < self.atr_len:
                self._prev_close = close
                return None
            self._atr = sum(self._tr) / self.atr_len
        else:
            self._atr = (self._atr * (self.atr_len - 1) + tr) / self.atr_len

        hl2 = (high + low) / 2.0
        up = hl2 - self.factor * self._atr        # support band (lower)
        dn = hl2 + self.factor * self._atr        # resistance band (upper)
        if self._up_prev is not None and self._prev_close is not None:
            if self._prev_close > self._up_prev:
                up = max(up, self._up_prev)
            if self._prev_close < self._dn_prev:
                dn = min(dn, self._dn_prev)

        if self._dir_prev is None:
            direction = 1                          # TradingView seeds direction = 1 (downtrend)
        elif self._st_prev == self._up_prev:
            direction = -1 if close > up else 1
        else:
            direction = 1 if close < dn else -1

        self._st_prev = up if direction == -1 else dn
        self._up_prev, self._dn_prev = up, dn
        self._dir_prev = direction
        self._prev_close = close
        return direction


class RSIWilder:
    """Wilder's RSI (``ta.rsi``). Returns a value in [0, 100] once warm, else None."""

    def __init__(self, length: int) -> None:
        self.length = length
        self._prev: int | None = None
        self._avg_gain: float | None = None
        self._avg_loss: float | None = None
        self._gains: deque[float] = deque(maxlen=length)
        self._losses: deque[float] = deque(maxlen=length)

    def update(self, close: int) -> float | None:
        if self._prev is None:
            self._prev = close
            return None
        change = close - self._prev
        self._prev = close
        gain = max(0.0, change)
        loss = max(0.0, -change)
        if self._avg_gain is None:
            self._gains.append(gain)
            self._losses.append(loss)
            if len(self._gains) < self.length:
                return None
            self._avg_gain = sum(self._gains) / self.length
            self._avg_loss = sum(self._losses) / self.length
        else:
            self._avg_gain = (self._avg_gain * (self.length - 1) + gain) / self.length
            self._avg_loss = (self._avg_loss * (self.length - 1) + loss) / self.length
        if self._avg_loss == 0:
            return 100.0
        rs = self._avg_gain / self._avg_loss
        return 100.0 - 100.0 / (1.0 + rs)


class _RollingMean:
    def __init__(self, length: int) -> None:
        self._buf: deque[float] = deque(maxlen=length)
        self._len = length

    def update(self, value: float) -> float | None:
        self._buf.append(value)
        if len(self._buf) < self._len:
            return None
        return sum(self._buf) / self._len


@dataclass(frozen=True)
class STVConfig:
    atr_len: int = 10
    factor: float = 3.0
    vol_len: int = 20
    vol_mult: float = 1.0
    require_up_bar: bool = True
    rsi_len: int = 14
    rsi_ma_len: int = 14
    use_rsi_exit: bool = True
    arm_after_tp1: bool = True
    sl_pct: float = 0.0985
    tp1_pct: float = 0.025
    tp2_pct: float = 0.051
    tp3_pct: float = 0.075
    max_bars: int = 26


@dataclass(frozen=True)
class ExitLevels:
    tp1_ticks: int
    tp2_ticks: int
    tp3_ticks: int
    stop_ticks: int


@dataclass(frozen=True)
class EntrySignal:
    enter: bool
    direction: int | None
    whale: bool
    reason: str = ""


@dataclass(frozen=True)
class ManageDecision:
    exit_all: bool = False
    reason: str = ""
    trims: tuple = ()          # tuple of (level_name, fraction) partial harvests this bar


class STV001Reference:
    """Faithful deterministic reference policy. Stateless w.r.t. the broker — it consumes bars and
    reports entry signals / exit levels / management decisions; the caller (kernel) executes."""

    def __init__(self, config: STVConfig | None = None) -> None:
        self.cfg = config or STVConfig()
        self._st = SuperTrend(self.cfg.atr_len, self.cfg.factor)
        self._rsi = RSIWilder(self.cfg.rsi_len)
        self._rsi_ma = _RollingMean(self.cfg.rsi_ma_len)
        self._vol_ma = _RollingMean(self.cfg.vol_len)
        self._dir_prev: int | None = None
        self._rsi_prev: float | None = None
        self._rsi_ma_prev: float | None = None
        self._tp1_hit = False

    # ---- indicators / entry -------------------------------------------------
    def on_bar(self, bar, *, in_position: bool) -> EntrySignal:
        """Update indicators with a BarEvent and return the entry signal for a FLAT book."""
        direction = self._st.update(bar.high_ticks, bar.low_ticks, bar.close_ticks)
        vol_avg = self._vol_ma.update(float(bar.volume))
        rsi = self._rsi.update(bar.close_ticks)
        rsi_ma = self._rsi_ma.update(rsi) if rsi is not None else None
        # record RSI crossunder state for manage()
        self._rsi_cross_under = (
            rsi is not None and rsi_ma is not None and self._rsi_prev is not None
            and self._rsi_ma_prev is not None
            and self._rsi_prev >= self._rsi_ma_prev and rsi < rsi_ma)
        self._rsi_prev, self._rsi_ma_prev = rsi, rsi_ma

        flip_long = (direction is not None and self._dir_prev is not None
                     and direction < 0 <= self._dir_prev)
        up_bar = bar.close_ticks >= bar.open_ticks
        whale = (vol_avg is not None and bar.volume > self.cfg.vol_mult * vol_avg
                 and (not self.cfg.require_up_bar or up_bar))
        self._dir_prev = direction
        if in_position:
            return EntrySignal(False, direction, bool(whale), "in_position")
        enter = bool(flip_long and whale)
        return EntrySignal(enter, direction, bool(whale),
                           "flip+whale" if enter else "no_entry")

    @property
    def last_rsi_cross_under(self) -> bool:
        return getattr(self, "_rsi_cross_under", False)

    # ---- exits --------------------------------------------------------------
    def exit_levels(self, entry_ticks: int) -> ExitLevels:
        c = self.cfg
        return ExitLevels(
            tp1_ticks=int(round(entry_ticks * (1 + c.tp1_pct))),
            tp2_ticks=int(round(entry_ticks * (1 + c.tp2_pct))),
            tp3_ticks=int(round(entry_ticks * (1 + c.tp3_pct))),
            stop_ticks=int(round(entry_ticks * (1 - c.sl_pct))))

    def reset_campaign(self) -> None:
        self._tp1_hit = False

    def manage(self, *, mark_ticks: int, high_ticks: int, low_ticks: int, entry_ticks: int,
               bars_held: int, rsi_cross_under: bool) -> ManageDecision:
        """Per-bar management of an open position. Stop is evaluated before the TP ladder
        (worst-case intrabar ordering). Returns partial trims and/or a full exit."""
        c = self.cfg
        lv = self.exit_levels(entry_ticks)
        # STOP first (conservative): a bar through the stop is a stop-out of the remainder.
        if low_ticks <= lv.stop_ticks:
            return ManageDecision(exit_all=True, reason="stop")
        # TP ladder (partial harvests). tp1 latches the RSI-exit arming.
        trims = []
        if high_ticks >= lv.tp1_ticks:
            self._tp1_hit = True
            trims.append(("tp1", 0.33))
        if high_ticks >= lv.tp2_ticks:
            trims.append(("tp2", 0.33))
        if high_ticks >= lv.tp3_ticks:
            return ManageDecision(exit_all=True, reason="tp3", trims=tuple(trims))
        armed = (not c.arm_after_tp1) or self._tp1_hit
        if c.use_rsi_exit and rsi_cross_under and armed:
            return ManageDecision(exit_all=True, reason="rsi", trims=tuple(trims))
        if bars_held >= c.max_bars:
            return ManageDecision(exit_all=True, reason="time", trims=tuple(trims))
        return ManageDecision(exit_all=False, reason="hold", trims=tuple(trims))
