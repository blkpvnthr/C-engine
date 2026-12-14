"""AMRL-M02 / STV-001 — faithful deterministic SuperTrend + whale-volume reference.

Verifies the causal indicators (SuperTrend direction via the canonical TradingView recursion;
Wilder RSI) and the reference policy's entry/exit precedence against the immutable Pine spec:
flip-long + whale-volume entry, TP 33/33/34% @ +2.5/5.1/7.5%, shared stop −9.85%, RSI-cross exit
armed-after-TP1, 26-bar time exit. Deterministic; no economic claim (reproduction only).
"""
from __future__ import annotations

from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.strategies.stv_supertrend import (
    RSIWilder,
    STV001Reference,
    STVConfig,
    SuperTrend,
)

MS = 10_000


def _bar(o, h, lo, c, v=10_000, i=1):
    return BarEvent(ts_ns=i, open_ticks=int(o * MS), high_ticks=int(h * MS),
                    low_ticks=int(lo * MS), close_ticks=int(c * MS), volume=v)


# ----------------------------------------------------------------- SuperTrend direction
def test_supertrend_flips_up_on_sustained_rally():
    st = SuperTrend(atr_len=3, factor=2.0)
    # downtrend then a decisive rally -> direction must flip from down(+1) to up(-1)
    downs = [100, 98, 96, 94, 92, 90]
    ups = [92, 96, 101, 107, 114]
    dirs = []
    px = 100.0
    for i, c in enumerate(downs + ups):
        h, lo = c + 0.5, c - 0.5
        dirs.append(st.update(int(h * MS), int(lo * MS), int(c * MS)))
        px = c
    assert px == 114
    # by the end of the rally the trend is up (-1); earlier in the decline it was down (+1)
    assert dirs[-1] == -1
    assert 1 in dirs                      # was in a downtrend at some point
    # a genuine flip (>=0 -> <0) occurs
    assert any(dirs[k] is not None and dirs[k - 1] is not None and dirs[k] < 0 <= dirs[k - 1]
               for k in range(1, len(dirs)))


def test_supertrend_warms_up_with_none_direction():
    st = SuperTrend(atr_len=5, factor=3.0)
    d0 = st.update(101 * MS, 99 * MS, 100 * MS)
    assert d0 is None                     # not enough bars for ATR yet


# ----------------------------------------------------------------- Wilder RSI
def test_rsi_wilder_monotone_bounds():
    r = RSIWilder(14)
    out = None
    for c in [100 + i for i in range(20)]:   # strictly rising -> RSI -> 100
        out = r.update(int(c * MS))
    assert out is not None and 95 <= out <= 100


def test_rsi_none_until_warm():
    r = RSIWilder(14)
    assert r.update(100 * MS) is None


# ----------------------------------------------------------------- STV-001 policy
def _rally(n, start, step):
    bars = []
    px = start
    for i in range(n):
        o = px
        c = px + step
        h = max(o, c) + 0.2
        lo = min(o, c) - 0.2
        bars.append(_bar(o, h, lo, c, v=10_000, i=i + 1))
        px = c
    return bars


def test_entry_requires_flip_and_whale_volume():
    cfg = STVConfig(atr_len=3, factor=2.0, vol_len=5, vol_mult=1.0)
    pol = STV001Reference(cfg)
    # feed a decline then a rally; entry signal only on the up-flip bar with volume > avg on an up-bar
    entries = []
    bars = _rally(4, 100, -2) + _rally(6, 92, 3)
    for i, b in enumerate(bars):
        # inflate volume on later bars so the whale filter can pass post-warmup
        b2 = BarEvent(ts_ns=b.ts_ns, open_ticks=b.open_ticks, high_ticks=b.high_ticks,
                      low_ticks=b.low_ticks, close_ticks=b.close_ticks,
                      volume=30_000 if i >= 4 else 5_000)
        sig = pol.on_bar(b2, in_position=False)
        if sig.enter:
            entries.append(i)
    assert entries, "a flip-long + whale-volume entry should fire during the rally"
    assert all(i >= 4 for i in entries)   # never during the initial decline


def test_tp_ladder_and_stop_levels_exact():
    cfg = STVConfig()
    pol = STV001Reference(cfg)
    ep = 100.0
    levels = pol.exit_levels(int(ep * MS))
    assert levels.tp1_ticks == int(round(ep * 1.025 * MS))
    assert levels.tp2_ticks == int(round(ep * 1.051 * MS))
    assert levels.tp3_ticks == int(round(ep * 1.075 * MS))
    assert levels.stop_ticks == int(round(ep * (1 - 0.0985) * MS))


def test_time_exit_after_max_bars():
    cfg = STVConfig(max_bars=5)
    pol = STV001Reference(cfg)
    # once in a position, after max_bars held the policy signals a time exit
    reason = None
    for k in range(10):
        dec = pol.manage(mark_ticks=int(100 * MS), high_ticks=int(100 * MS),
                         low_ticks=int(100 * MS), entry_ticks=int(100 * MS), bars_held=k,
                         rsi_cross_under=False)
        if dec.exit_all:
            reason = dec.reason
            break
    assert reason == "time"


def test_rsi_exit_armed_only_after_tp1():
    cfg = STVConfig(arm_after_tp1=True)
    pol = STV001Reference(cfg)
    ep = 100.0
    # RSI crossunder BEFORE tp1 hit -> no exit (not armed)
    d1 = pol.manage(mark_ticks=int(101 * MS), high_ticks=int(101 * MS), low_ticks=int(100 * MS),
                    entry_ticks=int(ep * MS), bars_held=1, rsi_cross_under=True)
    assert not d1.exit_all
    # after a bar whose high reaches TP1 (+2.5%), the RSI exit arms
    pol.manage(mark_ticks=int(103 * MS), high_ticks=int(103 * MS), low_ticks=int(102 * MS),
               entry_ticks=int(ep * MS), bars_held=2, rsi_cross_under=False)
    d2 = pol.manage(mark_ticks=int(103 * MS), high_ticks=int(103 * MS), low_ticks=int(102 * MS),
                    entry_ticks=int(ep * MS), bars_held=3, rsi_cross_under=True)
    assert d2.exit_all and d2.reason == "rsi"
