"""V12 L1-M3 — multiscale causal aggregation of event-level microstructure features.

For each strategic decision timestamp (e.g. a completed minute-bar), aggregates an event-level feature
series over trailing windows {1s,5s,15s,30s,1m,5m} using backward-looking as-of joins. No window ever
incorporates an event at or after the decision timestamp (strict causality). Windows that contain no
valid events yield NaN with an explicit availability mask — never fabricated.
"""
from __future__ import annotations
import numpy as np

WINDOWS_NS = {"1s": 1_000_000_000, "5s": 5_000_000_000, "15s": 15_000_000_000,
              "30s": 30_000_000_000, "1m": 60_000_000_000, "5m": 300_000_000_000}


def _window_slice(event_ts, lo, hi):
    """Indices of events with lo < ts <= hi (hi exclusive of future == causal)."""
    a = np.searchsorted(event_ts, lo, side="right")
    b = np.searchsorted(event_ts, hi, side="right")   # hi is the decision ts; events strictly before
    return a, b


def aggregate_at(decision_ts, event_ts, value, valid, windows=WINDOWS_NS):
    """Return {f'{win}_{stat}': (D,) array} and {f'{win}_valid': mask}. Causal (events strictly before
    each decision ts). Stats: latest, mean, var, change (last-first), persistence (sign agreement),
    acceleration (Δ of change vs the prior half-window)."""
    decision_ts = np.asarray(decision_ts); event_ts = np.asarray(event_ts)
    value = np.asarray(value, float); valid = np.asarray(valid, bool)
    D = len(decision_ts); out = {}
    for win, w in windows.items():
        latest = np.full(D, np.nan); mean = np.full(D, np.nan); var = np.full(D, np.nan)
        change = np.full(D, np.nan); persist = np.full(D, np.nan); accel = np.full(D, np.nan)
        avail = np.zeros(D, bool)
        for i, dts in enumerate(decision_ts):
            a, b = _window_slice(event_ts, dts - w, dts)   # (dts-w, dts), dts exclusive
            if b <= a:
                continue
            vseg = value[a:b]; mseg = valid[a:b] & np.isfinite(vseg)
            if mseg.sum() == 0:
                continue
            avail[i] = True
            vv = vseg[mseg]
            latest[i] = vv[-1]; mean[i] = vv.mean()
            var[i] = vv.var() if len(vv) > 1 else 0.0
            change[i] = vv[-1] - vv[0]
            persist[i] = float(np.mean(np.sign(vv) == np.sign(vv[-1]))) if vv[-1] != 0 else np.nan
            if len(vv) >= 4:
                half = len(vv) // 2
                accel[i] = (vv[-1] - vv[half]) - (vv[half] - vv[0])
        out[f"{win}_latest"] = latest; out[f"{win}_mean"] = mean; out[f"{win}_var"] = var
        out[f"{win}_change"] = change; out[f"{win}_persistence"] = persist
        out[f"{win}_acceleration"] = accel; out[f"{win}_valid"] = avail
    return out
