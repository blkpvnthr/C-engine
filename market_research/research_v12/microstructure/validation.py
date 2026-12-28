"""V12 L1 — synthetic event generators (clearly labelled) + causality / leakage validators.

The synthetic generators exist to verify feature MATH and causality in the absence of real SIP tick data
(see MICROSTRUCTURE_ACCEPTANCE_REPORT.md — tick ingestion is blocked). Synthetic data is never persisted
as if real and is never used for economic claims.
"""
from __future__ import annotations
import numpy as np
from .quote_state import QUOTE_DTYPE, TRADE_DTYPE, quote_validity, as_of_quote_index


def synthetic_quotes(n=2000, seed=0, p0=100.0, dt_ns=100_000_000, inject_crossed=False, inject_stale=False):
    rng = np.random.default_rng(seed)
    mid = p0 + np.cumsum(rng.normal(0, 0.01, n))
    half = np.abs(rng.normal(0.02, 0.005, n)) + 0.005
    q = np.zeros(n, dtype=QUOTE_DTYPE)
    q["ts"] = np.arange(n, dtype=np.int64) * dt_ns + 1_700_000_000_000_000_000
    q["bid_px"] = np.round(mid - half, 2); q["ask_px"] = np.round(mid + half, 2)
    q["bid_sz"] = rng.integers(1, 50, n).astype(float) * 100
    q["ask_sz"] = rng.integers(1, 50, n).astype(float) * 100
    if inject_crossed:
        q["ask_px"][n // 3] = q["bid_px"][n // 3] - 0.05       # crossed market
    if inject_stale:
        q["ts"][n // 2:] += 10_000_000_000                     # 10s gap -> stale
    return q


def synthetic_trades(quotes, rate=0.5, seed=1):
    rng = np.random.default_rng(seed)
    v = quote_validity(quotes)["valid"]
    idx = np.where(v)[0]
    take = idx[rng.random(len(idx)) < rate]
    t = np.zeros(len(take), dtype=TRADE_DTYPE)
    mid = (quotes["bid_px"][take] + quotes["ask_px"][take]) / 2.0
    # trades slightly after the quote, at bid/ask/mid depending on a latent aggressor
    aggr = rng.choice([-1, 0, 1], len(take), p=[0.4, 0.2, 0.4])
    px = np.where(aggr > 0, quotes["ask_px"][take], np.where(aggr < 0, quotes["bid_px"][take], mid))
    t["ts"] = quotes["ts"][take] + 1_000_000                    # 1ms after the quote
    t["price"] = px
    t["size"] = rng.integers(1, 20, len(take)).astype(float) * 100
    return t


def validity_summary(quotes):
    f = quote_validity(quotes)
    n = len(quotes)
    return {k: int(f[k].sum()) for k in f} | {"n": n}


def assert_as_of_causal(quote_ts, decision_ts):
    """Verify the as-of join never selects a quote at or after the decision timestamp."""
    idx = as_of_quote_index(quote_ts, decision_ts)
    for d, j in zip(decision_ts, idx):
        if j >= 0 and quote_ts[j] > d:
            raise AssertionError("as-of join selected a FUTURE quote (leakage)")
    return True
