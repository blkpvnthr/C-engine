"""V12 M2 — causal, point-in-time statistical market-intelligence engine.

Computes instrument-specific intraday market-structure statistics from the immutable RTH minute bars
(09:30–16:00 ET, bar index = open minute): opening range (first 5 min, completes 09:35), initial
balance (first 60 min, completes 10:30), daily range, and prior-session relationships. Estimates event
probabilities with Beta-Binomial Bayesian posteriors, overall and as monthly point-in-time snapshots
(each snapshot uses ONLY sessions strictly before its effective date). Independently tests the cited
"statistical trader" probabilities against the actual equity/ETF data (they are hypotheses, not
parameters — never hardcoded), and — the decisive gate for V12 — tests whether opening-range / IB
breakout DIRECTION carries any directional edge in the remaining-session return.

Honest scope: the RTH session bars contain no premarket/overnight tick data, so overnight/premarket
range statistics are reported as UNAVAILABLE from this dataset rather than fabricated. Same-bar
high/low ordering ambiguity is handled explicitly (counted separately, never guessed). No future
information is used for any event classified at a causal cutoff.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "research_v11_2"))
from evaluate import bind, read  # light store setup only

M_OR = 5     # opening range: bars[0:5], completes at 09:35
M_IB = 60    # initial balance: bars[0:60], completes at 10:30


def light_store():
    api = bind(HERE.parent)
    Store = api[0]
    source = (HERE.parent / "results_v11_1" / "20261212T145600Z").resolve()
    man = read(source / "manifest.json"); c = man["config"]; sess = read(source / "sessions.json")
    store = Store(HERE.parent.resolve(), c, source); store.sessions = sess
    store.symbols = man["symbols"]; store.fingerprint = man["fingerprint"]
    return store, c, sess


def session_structure(bars):
    """Per-instrument causal structural levels for one session. bars: (T,N,5) O,H,L,C,V.
    Returns dict of (N,) arrays. NaN where the instrument is not present/complete."""
    o = bars[:, :, 0]; hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]
    eligible = np.isfinite(bars).all((0, 2)) & (cl[-1] > 0)
    def nanmax(a): return np.where(eligible, np.nanmax(np.where(np.isfinite(a), a, -np.inf), 0), np.nan)
    def nanmin(a): return np.where(eligible, np.nanmin(np.where(np.isfinite(a), a, np.inf), 0), np.nan)
    orH = nanmax(hi[:M_OR]); orL = nanmin(lo[:M_OR])
    ibH = nanmax(hi[:M_IB]); ibL = nanmin(lo[:M_IB])
    dayH = nanmax(hi); dayL = nanmin(lo)
    ib_std = np.where(eligible, np.nanstd(cl[:M_IB], 0), np.nan)
    return dict(eligible=eligible, open=o[0], close=cl[-1],
                or_high=orH, or_low=orL, or_mid=(orH + orL) / 2, or_width=orH - orL,
                ib_high=ibH, ib_low=ibL, ib_mid=(ibH + ibL) / 2, ib_width=ibH - ibL, ib_std=ib_std,
                day_high=dayH, day_low=dayL, daily_range=dayH - dayL)


def _first_break(hi, lo, up_level, dn_level):
    """First post-cutoff bar breaking up_level or dn_level. Returns per-instrument:
    code 0=none, 1=up-first, 2=down-first, 3=ambiguous(same bar both). (N,) int + break index."""
    N = hi.shape[1]
    code = np.zeros(N, int); idx = np.full(N, -1)
    up = hi > up_level[None, :]
    dn = lo < dn_level[None, :]
    for t in range(hi.shape[0]):
        u, d = up[t], dn[t]
        newly = (code == 0)
        both = newly & u & d
        onlyu = newly & u & ~d
        onlyd = newly & d & ~u
        code[both] = 3; idx[both] = t
        code[onlyu] = 1; idx[onlyu] = t
        code[onlyd] = 2; idx[onlyd] = t
    return code, idx


def session_events(bars, struct, prev):
    """Causal events for one session. Returns per-instrument dict of event outcomes (NaN = N/A)."""
    hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]
    elig = struct["eligible"]
    N = bars.shape[1]
    out = {}
    # --- IB breakout (after m=60) ---
    code_ib, idx_ib = _first_break(hi[M_IB:], lo[M_IB:], struct["ib_high"], struct["ib_low"])
    out["ib_break_any"] = np.where(elig, (code_ib > 0) & (code_ib != 3), np.nan)
    out["ib_break_ambiguous"] = np.where(elig, code_ib == 3, np.nan)
    out["ib_break_up"] = np.where(elig & (code_ib != 3), code_ib == 1, np.nan)
    out["ib_break_down"] = np.where(elig & (code_ib != 3), code_ib == 2, np.nan)
    # conditional: after first (unambiguous) break, reach OPPOSITE extreme before close?
    opp = np.full(N, np.nan)
    for j in range(N):
        if not elig[j] or code_ib[j] not in (1, 2):
            continue
        start = M_IB + idx_ib[j]
        if code_ib[j] == 1:   # broke up first -> opposite is ib_low
            opp[j] = float(np.any(lo[start:, j] < struct["ib_low"][j]))
        else:
            opp[j] = float(np.any(hi[start:, j] > struct["ib_high"][j]))
    out["ib_opposite_after_break"] = opp
    # --- OR breakout (after m=5) + DIRECTIONAL EDGE ---
    code_or, idx_or = _first_break(hi[M_OR:], lo[M_OR:], struct["or_high"], struct["or_low"])
    out["or_break_any"] = np.where(elig, (code_or > 0) & (code_or != 3), np.nan)
    out["or_break_up"] = np.where(elig & (code_or != 3), code_or == 1, np.nan)
    # remaining-session return from the breakout bar's close to session close, signed by break dir
    edge = np.full(N, np.nan); rem = np.full(N, np.nan)
    for j in range(N):
        if not elig[j] or code_or[j] not in (1, 2):
            continue
        bt = M_OR + idx_or[j]
        px = cl[bt, j]
        if px <= 0:
            continue
        r = cl[-1, j] / px - 1.0
        rem[j] = r
        # directional edge: did price continue in the breakout direction?
        edge[j] = float((r > 0) if code_or[j] == 1 else (r < 0))
    out["or_breakout_continues"] = edge          # 1 if remaining move agreed with breakout dir
    out["or_remaining_return_dir_signed"] = np.where(
        np.isfinite(rem), rem * np.where(code_or == 1, 1.0, -1.0), np.nan)
    # --- gap vs prior close ---
    if prev is not None:
        pc = prev["close"]
        gap_up = np.where(elig & np.isfinite(pc), struct["open"] > pc, np.nan)
        # gap fill: open gapped up and price later touches prior close (or gapped down and touches)
        fill = np.full(N, np.nan)
        for j in range(N):
            if not elig[j] or not np.isfinite(pc[j]):
                continue
            if struct["open"][j] > pc[j]:
                fill[j] = float(np.any(lo[:, j] <= pc[j]))
            elif struct["open"][j] < pc[j]:
                fill[j] = float(np.any(hi[:, j] >= pc[j]))
            else:
                fill[j] = 1.0
        out["gap_up"] = gap_up
        out["gap_fill"] = fill
        # opening inside prior IB?
        out["open_inside_prior_ib"] = np.where(
            elig & np.isfinite(prev["ib_high"]),
            (struct["open"] <= prev["ib_high"]) & (struct["open"] >= prev["ib_low"]), np.nan)
    return out


def beta_binomial(k, n, a0=1.0, b0=1.0):
    """Posterior Beta(a0+k, b0+n-k): mean, sd, 95% credible interval."""
    if n == 0:
        return dict(n=0, empirical=None, posterior_mean=a0 / (a0 + b0), posterior_sd=None, ci95=None)
    a, b = a0 + k, b0 + (n - k)
    mean = a / (a + b)
    var = a * b / ((a + b) ** 2 * (a + b + 1))
    from scipy.stats import beta as Beta
    ci = Beta.ppf([0.025, 0.975], a, b).tolist()
    return dict(n=int(n), k=int(k), empirical=k / n, posterior_mean=float(mean),
                posterior_sd=float(np.sqrt(var)), ci95=[float(ci[0]), float(ci[1])],
                prior=f"Beta({a0},{b0})")
