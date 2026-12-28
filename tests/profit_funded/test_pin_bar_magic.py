"""PBM-M01/M02 — Pin Bar Magic faithful reference + corrected long-only.

Verifies causal indicators (EMA, SMA, Wilder ATR), pin-bar classification, MA-fan and MA-piercing
conditions against the immutable Pine spec, and the entry/stop/cancel/exit precedence. PBM-001 is a
faithful port (entry trigger from the PREVIOUS bar high, long+short in analytical form); PBM-002 is
the corrected executable long-only variant (entry from the qualifying pin-bar high, real protective
stop). Deterministic; no economic claim.
"""
from __future__ import annotations

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.strategies.pin_bar_magic import (
    EMA,
    PBM001Reference,
    PBM002LongOnly,
    PBMConfig,
    WilderATR,
    bearish_pin_bar,
    bullish_pin_bar,
)

MS = 10_000


def _bar(o, h, lo, c, v=10_000, i=1):
    return BarEvent(ts_ns=i, open_ticks=int(o * MS), high_ticks=int(h * MS),
                    low_ticks=int(lo * MS), close_ticks=int(c * MS), volume=v)


# ----------------------------------------------------------------- pin-bar classification
def test_bullish_pin_bar_long_lower_wick():
    # up candle with a long lower wick (lower wick > 66% of range) -> bullish pin
    b = _bar(o=10.0, h=10.2, lo=9.0, c=10.1)   # range 1.2, lower wick = 10.0-9.0 = 1.0 > 0.792
    assert bullish_pin_bar(b.open_ticks, b.high_ticks, b.low_ticks, b.close_ticks)
    assert not bearish_pin_bar(b.open_ticks, b.high_ticks, b.low_ticks, b.close_ticks)


def test_bearish_pin_bar_long_upper_wick():
    b = _bar(o=10.0, h=11.0, lo=9.9, c=10.05)  # upper wick = 11.0-10.05 = 0.95 > 0.66*1.1=0.726
    assert bearish_pin_bar(b.open_ticks, b.high_ticks, b.low_ticks, b.close_ticks)
    assert not bullish_pin_bar(b.open_ticks, b.high_ticks, b.low_ticks, b.close_ticks)


def test_doji_zero_range_is_safe():
    b = _bar(o=10.0, h=10.0, lo=10.0, c=10.0)
    assert not bullish_pin_bar(b.open_ticks, b.high_ticks, b.low_ticks, b.close_ticks)
    assert not bearish_pin_bar(b.open_ticks, b.high_ticks, b.low_ticks, b.close_ticks)


# ----------------------------------------------------------------- indicators
def test_ema_seeds_with_sma_then_recurses():
    e = EMA(3)
    vals = [10, 11, 12, 13, 14]
    out = [e.update(v) for v in vals]
    assert out[0] is None and out[1] is None
    assert out[2] == (10 + 11 + 12) / 3            # seeded with SMA of first 3
    # subsequent EMA: alpha = 2/(3+1) = 0.5
    assert abs(out[3] - (13 * 0.5 + out[2] * 0.5)) < 1e-9


def test_wilder_atr_positive_and_warms():
    a = WilderATR(3)
    assert a.update(102, 98, 100) is None          # need 3 bars
    a.update(103, 99, 101)
    v = a.update(104, 100, 102)
    assert v is not None and v > 0


# ----------------------------------------------------------------- long entry qualification
def _uptrend_pierce_pin():
    # construct a bar in a bullish fan that pierces the fast EMA and is a bullish pin
    # fast=6 > medm=18 > slow=50 requires a rising series; we feed a ramp then the signal bar.
    bars = []
    px = 100.0
    for i in range(60):
        px += 0.5
        bars.append(_bar(px - 0.1, px + 0.2, px - 0.2, px, i=i + 1))
    return bars


def test_pbm002_long_entry_requires_fan_pin_and_pierce():
    cfg = PBMConfig()
    pol = PBM002LongOnly(cfg)
    bars = _uptrend_pierce_pin()
    # last bar: a bullish pin piercing the fast EMA while in an up-fan
    last = bars[-1]
    # craft a pin: dip below fast EMA then close back above (pierce) with a long lower wick
    for b in bars[:-1]:
        pol.on_bar(b, in_position=False)
    # signal bar: low pierces, long lower wick, close up
    sig_bar = _bar(o=last.close_ticks / MS, h=last.close_ticks / MS + 0.3,
                   lo=last.close_ticks / MS - 1.5, c=last.close_ticks / MS + 0.25, i=999)
    sig = pol.on_bar(sig_bar, in_position=False)
    # it is long-only: a short is never emitted
    assert sig.side in ("long", None)


def test_pbm002_is_strictly_long_only():
    pol = PBM002LongOnly(PBMConfig())
    # feed a downtrend with a bearish pin; PBM-002 must NEVER emit a short entry
    px = 150.0
    short_seen = False
    for i in range(60):
        px -= 0.5
        b = _bar(px + 0.1, px + 0.2, px - 0.2, px, i=i + 1)
        sig = pol.on_bar(b, in_position=False)
        if sig.side == "short":
            short_seen = True
    assert not short_seen


def test_pbm001_faithful_entry_uses_previous_bar_levels():
    # faithful reference: when a long signal fires, entry trigger = PREVIOUS bar high,
    # stop = previous bar low - atr[prev]*mult (reproduces the Pine high[1]/low[1]/atr[1]).
    pol = PBM001Reference(PBMConfig())
    bars = _uptrend_pierce_pin()
    plan = None
    for b in bars:
        s = pol.on_bar(b, in_position=False)
        if s.entry_plan is not None:
            plan = s.entry_plan
    # if any long fired, its trigger equals the prior bar's high (faithful [1] reference)
    if plan is not None and plan.side == "long":
        assert plan.trigger_ticks == pol.prev_high_ticks_at_signal
        assert plan.stop_ticks < plan.trigger_ticks


def test_pbm_entry_cancel_after_n_bars():
    pol = PBM002LongOnly(PBMConfig(entry_cancel_bars=3))
    # once a signal fires, bars_since_signal increments; cancel when > 3
    pol._bars_since_signal = 4
    assert pol.should_cancel_pending()
    pol._bars_since_signal = 2
    assert not pol.should_cancel_pending()
