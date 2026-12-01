"""Path-dependent / barrier / survival outcome labelling (M9.6 labels, directive §16/§17).

For a hypothetical executable long entry at the next bar's OPEN (same convention as
``portfolio_replay.resolve_exit``), compute over a forward horizon:

  * forward gross / net return (net ~= gross - 2*cost_frac)
  * MAE (max adverse excursion, via bar lows) and MFE (max favorable excursion, via bar highs)
  * first-passage to a favorable / adverse barrier (bar high / low) and which comes first
  * protective-stop incidence at the (unchanged) production -0.5% threshold
  * competing-risk outcome: 'favorable' | 'adverse' | 'timeout'

Intrabar ambiguity: when a single bar's [low, high] spans BOTH barriers and finer data is absent,
the order cannot be established — we resolve CONSERVATIVELY to 'adverse' and set ``barrier_ambiguous``
(never invent an intrabar path). Session-boundary crossing is flagged, not fabricated.

The production -0.5% protective threshold is never altered here; favorable/adverse research barriers
are independent parameters.
"""
from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

import numpy as np

from cengine.alpha.portfolio_replay import resolve_exit

PATH_OUTCOMES_VERSION = "atpi-path-outcomes-1.0.0"
_ET = ZoneInfo("America/New_York")


def _et_date(ns: int):
    return _dt.datetime.fromtimestamp(int(ns) / 1e9, tz=_ET).date()


def compute_path_outcomes(bars: dict, entry_indices, *, horizon_bars: int,
                          favorable_barrier: float = 0.01, adverse_barrier: float = 0.005,
                          protective_stop: float = 0.005, emergency_stop: float = 0.03,
                          cost_frac: float = 0.0004) -> dict:
    """Return per-entry outcome arrays (aligned to ``entry_indices``). See module docstring."""
    o = np.asarray(bars["o"], float); h = np.asarray(bars["h"], float)
    low = np.asarray(bars["l"], float); c = np.asarray(bars["c"], float)
    ts = np.asarray(bars["ts"], np.int64)
    n = len(c)
    entries = [int(e) for e in entry_indices]
    m = len(entries)

    out = {
        "entry_idx": np.array(entries, dtype=np.int64),
        "exec_idx": np.full(m, -1, dtype=np.int64),
        "exec_ts": np.zeros(m, dtype=np.int64),
        "exec_price": np.full(m, np.nan),
        "valid": np.zeros(m, dtype=bool),
        "censored_reason": np.array([""] * m, dtype=object),
        "fwd_return_gross": np.full(m, np.nan),
        "fwd_return_net": np.full(m, np.nan),
        "mae": np.full(m, np.nan),
        "mfe": np.full(m, np.nan),
        "time_to_mae": np.full(m, -1, dtype=np.int64),
        "time_to_mfe": np.full(m, -1, dtype=np.int64),
        "fav_hit": np.zeros(m, dtype=bool),
        "adv_hit": np.zeros(m, dtype=bool),
        "fav_time": np.full(m, -1, dtype=np.int64),
        "adv_time": np.full(m, -1, dtype=np.int64),
        "first_barrier": np.array([""] * m, dtype=object),
        "barrier_ambiguous": np.zeros(m, dtype=bool),
        "stop_hit": np.zeros(m, dtype=bool),
        "stop_time": np.full(m, -1, dtype=np.int64),
        "session_crossed": np.zeros(m, dtype=bool),
        "resolved_net_return": np.full(m, np.nan),
        "resolved_exit_idx": np.full(m, -1, dtype=np.int64),
    }

    for row, i in enumerate(entries):
        exec_idx = i + 1
        if exec_idx >= n:
            out["censored_reason"][row] = "no_execution_bar"
            continue
        win_end = exec_idx + horizon_bars              # exclusive
        if win_end > n:
            out["censored_reason"][row] = "insufficient_horizon"
            continue
        ep = float(o[exec_idx])
        if not np.isfinite(ep) or ep <= 0:
            out["censored_reason"][row] = "invalid_exec_price"
            continue

        out["exec_idx"][row] = exec_idx
        out["exec_ts"][row] = int(ts[exec_idx]) if exec_idx < len(ts) else 0
        out["exec_price"][row] = ep
        out["valid"][row] = True

        wl = low[exec_idx:win_end]; wh = h[exec_idx:win_end]; wc = c[exec_idx:win_end]

        out["mae"][row] = float(np.min(wl)) / ep - 1.0
        out["mfe"][row] = float(np.max(wh)) / ep - 1.0
        out["time_to_mae"][row] = int(np.argmin(wl)) + 1
        out["time_to_mfe"][row] = int(np.argmax(wh)) + 1
        out["fwd_return_gross"][row] = float(wc[-1]) / ep - 1.0
        out["fwd_return_net"][row] = float(wc[-1]) / ep - 1.0 - 2.0 * cost_frac

        fav_level = ep * (1.0 + favorable_barrier)
        adv_level = ep * (1.0 - adverse_barrier)
        stop_level = ep * (1.0 - protective_stop)
        fav_k = np.nonzero(wh >= fav_level)[0]
        adv_k = np.nonzero(wl <= adv_level)[0]
        stop_k = np.nonzero(wl <= stop_level)[0]
        fk = int(fav_k[0]) if len(fav_k) else None
        ak = int(adv_k[0]) if len(adv_k) else None
        out["fav_hit"][row] = fk is not None
        out["adv_hit"][row] = ak is not None
        if fk is not None:
            out["fav_time"][row] = fk + 1
        if ak is not None:
            out["adv_time"][row] = ak + 1
        if len(stop_k):
            out["stop_hit"][row] = True
            out["stop_time"][row] = int(stop_k[0]) + 1

        if fk is None and ak is None:
            out["first_barrier"][row] = "timeout"
        elif ak is None:
            out["first_barrier"][row] = "favorable"
        elif fk is None:
            out["first_barrier"][row] = "adverse"
        elif fk < ak:
            out["first_barrier"][row] = "favorable"
        elif ak < fk:
            out["first_barrier"][row] = "adverse"
        else:  # same bar — order unknown -> conservative adverse, flagged
            out["first_barrier"][row] = "adverse"
            out["barrier_ambiguous"][row] = True

        if exec_idx < len(ts) and (win_end - 1) < len(ts):
            out["session_crossed"][row] = _et_date(ts[exec_idx]) != _et_date(ts[win_end - 1])

        res = resolve_exit(bars, i, cost_frac=cost_frac, protective_stop=protective_stop,
                           emergency_stop=emergency_stop, max_hold=horizon_bars)
        if res is not None:
            out["resolved_exit_idx"][row] = int(res[0])
            out["resolved_net_return"][row] = float(res[3])

    return out
