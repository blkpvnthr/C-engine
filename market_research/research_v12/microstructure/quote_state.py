"""V12 L1-M2 — event schema + top-of-book (NBBO) quote-state construction.

Level 1 only: best bid/ask price and size. No Level 2 depth is inferred. Quote validity, locked and
crossed markets, and stale quotes are handled explicitly with availability masks; nothing is fabricated.
"""
from __future__ import annotations
import numpy as np

QUOTE_DTYPE = np.dtype([("ts", "i8"), ("bid_px", "f8"), ("ask_px", "f8"),
                        ("bid_sz", "f8"), ("ask_sz", "f8")])
TRADE_DTYPE = np.dtype([("ts", "i8"), ("price", "f8"), ("size", "f8")])


def quote_validity(q, stale_ns=5_000_000_000):
    """Per-quote validity + market-condition flags. q: structured array (QUOTE_DTYPE).

    Returns dict of boolean arrays: valid (two-sided, positive, not crossed), locked (bid==ask),
    crossed (ask<bid), stale (gap since previous valid quote exceeds stale_ns)."""
    bid, ask = q["bid_px"], q["ask_px"]
    bsz, asz = q["bid_sz"], q["ask_sz"]
    two_sided = (bid > 0) & (ask > 0) & (bsz > 0) & (asz > 0) & np.isfinite(bid) & np.isfinite(ask)
    crossed = two_sided & (ask < bid)
    locked = two_sided & (ask == bid)
    valid = two_sided & (ask >= bid)                 # locked allowed as valid; crossed excluded
    # staleness: time since the previous VALID quote
    stale = np.zeros(len(q), bool)
    last_valid_ts = None
    for i in range(len(q)):
        if valid[i]:
            if last_valid_ts is not None and (q["ts"][i] - last_valid_ts) > stale_ns:
                stale[i] = True
            last_valid_ts = q["ts"][i]
    return dict(valid=valid, locked=locked, crossed=crossed, stale=stale)


def mid(q):
    """Quote midpoint (NaN where invalid)."""
    v = quote_validity(q)["valid"]
    m = (q["bid_px"] + q["ask_px"]) / 2.0
    return np.where(v, m, np.nan)


def as_of_quote_index(quote_ts, decision_ts):
    """Backward-looking as-of join: for each decision_ts, the index of the most recent quote with
    quote_ts <= decision_ts (−1 if none). Prevents associating a decision with a FUTURE quote."""
    quote_ts = np.asarray(quote_ts); decision_ts = np.asarray(decision_ts)
    idx = np.searchsorted(quote_ts, decision_ts, side="right") - 1
    return idx
