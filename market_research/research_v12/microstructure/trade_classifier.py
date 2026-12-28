"""V12 L1-M3 — trade aggressor classification (Lee–Ready) with explicit confidence labels.

Classifies each trade using the causally-available as-of quote midpoint, with a tick-rule fallback when
the trade prints at the midpoint. Labels every trade as confident / ambiguous / unclassified. Inferred
direction is a PROXY for the aggressor and is never represented as exchange-confirmed. No trade is
associated with a future quote (strict backward as-of join).
"""
from __future__ import annotations
import numpy as np
from .quote_state import quote_validity, as_of_quote_index

CONFIDENT, AMBIGUOUS, UNCLASSIFIED = 2, 1, 0


def classify(trades, quotes, quote_delay_ns=0):
    """Return (sign, label, signed_volume) per trade.
    sign: +1 buy, -1 sell, 0 unknown. label: CONFIDENT/AMBIGUOUS/UNCLASSIFIED."""
    v = quote_validity(quotes)["valid"]
    mid = np.where(v, (quotes["bid_px"] + quotes["ask_px"]) / 2.0, np.nan)
    qidx = as_of_quote_index(quotes["ts"], trades["ts"] - quote_delay_ns)
    n = len(trades)
    sign = np.zeros(n, int); label = np.full(n, UNCLASSIFIED)
    last_px = None; last_sign = 0
    for i in range(n):
        p = trades["price"][i]
        qi = qidx[i]
        m = mid[qi] if (qi >= 0 and np.isfinite(mid[qi])) else np.nan
        if np.isfinite(m):
            if p > m:
                sign[i] = 1; label[i] = CONFIDENT
            elif p < m:
                sign[i] = -1; label[i] = CONFIDENT
            else:  # at midpoint -> tick rule (ambiguous)
                if last_px is not None and p > last_px:
                    sign[i] = 1
                elif last_px is not None and p < last_px:
                    sign[i] = -1
                else:
                    sign[i] = last_sign
                label[i] = AMBIGUOUS
        else:
            # no causal quote -> tick rule only, unclassified confidence
            if last_px is not None and p > last_px:
                sign[i] = 1
            elif last_px is not None and p < last_px:
                sign[i] = -1
            else:
                sign[i] = last_sign
            label[i] = UNCLASSIFIED
        if sign[i] != 0:
            last_sign = sign[i]
        last_px = p
    signed_vol = sign * trades["size"]
    return sign, label, signed_vol


def aggressive_volumes(sign, size):
    buy = float(np.sum(size[sign > 0])); sell = float(np.sum(size[sign < 0]))
    return dict(aggressive_buy=buy, aggressive_sell=sell,
                signed_imbalance=(buy - sell) / (buy + sell) if (buy + sell) > 0 else np.nan)


def cumulative_volume_delta(signed_vol):
    return np.cumsum(signed_vol)


def classification_rates(label):
    n = len(label)
    return dict(n=n,
                confident=float(np.mean(label == CONFIDENT)) if n else 0.0,
                ambiguous=float(np.mean(label == AMBIGUOUS)) if n else 0.0,
                unclassified=float(np.mean(label == UNCLASSIFIED)) if n else 0.0)
