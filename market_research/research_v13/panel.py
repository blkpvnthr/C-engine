"""V13 — aligned daily total-return panel + chronological train/validation/evaluation splits.

Loads the acquired per-symbol daily parquet into date-aligned (D x N) matrices (close, open, high, low,
volume) on the union trading-day calendar, with a per-(date,symbol) eligibility mask (True iff that symbol
has a real bar that day — NaN before listing / on gaps, never forward-filled into tradeability). Provides
total-return daily returns and strictly chronological splits so no evaluation data informs any design
choice. All signal/position logic elsewhere consumes ONLY this causal panel.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE / "daily_data"

# Strictly chronological splits (no shuffling; evaluation = most recent, never touched during design).
# Regime composition is reported per split so the reader sees exactly what each window contains.
SPLITS = dict(train=("2016-01-01", "2020-12-31"),       # design / in-sample
              validation=("2021-01-01", "2022-12-31"),  # parameter selection (incl. 2022 bear)
              evaluation=("2023-01-01", "2099-12-31"))   # holdout (2023-2026), untouched until final


@dataclass
class Panel:
    dates: pd.DatetimeIndex      # (D,)
    symbols: list                # (N,)
    close: np.ndarray            # (D,N) total-return adjusted close; NaN where absent
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    volume: np.ndarray
    elig: np.ndarray             # (D,N) bool: real bar present

    @property
    def rets(self):
        """(D,N) daily total-return simple returns; NaN on first day / gaps."""
        c = self.close
        r = np.full_like(c, np.nan)
        r[1:] = c[1:] / c[:-1] - 1.0
        r[~(self.elig & np.roll(self.elig, 1, axis=0))] = np.nan
        r[0] = np.nan
        return r

    def mask(self, split):
        lo, hi = SPLITS[split]
        return (self.dates >= pd.Timestamp(lo)) & (self.dates <= pd.Timestamp(hi))

    def idx(self, split):
        return np.where(self.mask(split))[0]


def load(symbols=None) -> Panel:
    files = sorted(DATA.glob("*.parquet"))
    frames = {}
    for p in files:
        s = p.stem
        if symbols and s not in symbols:
            continue
        df = pd.read_parquet(p)
        df["date"] = pd.to_datetime(df["date"])
        frames[s] = df.set_index("date")
    syms = sorted(frames)
    all_dates = sorted(set().union(*[set(df.index) for df in frames.values()]))
    dates = pd.DatetimeIndex(all_dates)
    D, N = len(dates), len(syms)
    close = np.full((D, N), np.nan); op = close.copy(); hi = close.copy(); lo = close.copy(); vol = close.copy()
    pos = {d: i for i, d in enumerate(dates)}
    for j, s in enumerate(syms):
        df = frames[s]
        rows = np.array([pos[d] for d in df.index])
        close[rows, j] = df["close"].to_numpy()
        op[rows, j] = df["open"].to_numpy()
        hi[rows, j] = df["high"].to_numpy()
        lo[rows, j] = df["low"].to_numpy()
        vol[rows, j] = df["volume"].to_numpy()
    elig = np.isfinite(close) & (close > 0)
    return Panel(dates=dates, symbols=syms, close=close, open=op, high=hi, low=lo, volume=vol, elig=elig)


def regime_tag(panel: Panel):
    """Coarse SPY-based regime label per date for reporting (causal: trailing 60d return sign + vol)."""
    j = panel.symbols.index("SPY")
    c = panel.close[:, j]
    r = np.full(len(c), np.nan); r[1:] = c[1:] / c[:-1] - 1.0
    trail = pd.Series(c).pct_change(60).to_numpy()
    vol = pd.Series(r).rolling(20).std().to_numpy() * np.sqrt(252)
    tag = np.where(np.isnan(trail), "warmup",
          np.where(trail > 0.02, np.where(vol > 0.20, "bull_highvol", "bull"),
          np.where(trail < -0.02, np.where(vol > 0.20, "bear_highvol", "bear"), "flat")))
    return tag


if __name__ == "__main__":
    p = load()
    print(f"panel: {len(p.dates)} days x {len(p.symbols)} symbols, {p.dates[0].date()}..{p.dates[-1].date()}")
    for sp in SPLITS:
        idx = p.idx(sp)
        if len(idx):
            print(f"  {sp:11s} {p.dates[idx[0]].date()}..{p.dates[idx[-1]].date()}  n={len(idx)}")
    tag = regime_tag(p)
    import collections
    for sp in ("train", "validation", "evaluation"):
        idx = p.idx(sp)
        c = collections.Counter(tag[idx])
        print(f"  regimes[{sp}]:", dict(c))
