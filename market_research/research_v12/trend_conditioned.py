"""V12 M18/M19/M22 — trend-conditioned statistical expectancy + standalone trend benchmark.

Tests whether conditioning the existing long-only breakout setups on the instrument's own causal daily
trend (SMA60 vs SMA260) and intraday trend improves OOS economic expectancy — and crucially whether any
gain is genuine TIMING value or merely market DRIFT (beta), by comparing against the same instrument's
passive buy-and-hold-to-close return over the same window. Hierarchical-shrinkage pooling for sparse
bins; BH-FDR across the trend-difference tests. Falsification-first: trend-following is not assumed to
help intraday. Zero-cost, long-only (inverse ETFs' own uptrends = bearish underlying).
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
import trend as TR
from target_expectancy import _setups
OUT = HERE.parent / "results_v12"


def extract(store, sess, tables, sid_to_row):
    setups = _setups(); rows = []; prev = None
    for rec in sess:
        sid = rec["id"]; ph = rec["phase"]; row = sid_to_row[sid]
        bars = np.asarray(store.read(sid).bars); st = ST.session_structure(bars)
        hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]; op = bars[:, :, 0]; T, N = cl.shape
        for s in setups:
            a = s["avail"]
            for j in range(N):
                if not st["eligible"][j]:
                    continue
                if s.get("need_prev") and (prev is None or not prev["eligible"][j]):
                    continue
                trig = s["trig"](st, prev, j); tgt = s["tgt"](st, prev, j); stp = s["stop"](st, prev, j)
                if not np.isfinite([trig, tgt, stp]).all():
                    continue
                br = np.where(hi[a:T - 1, j] > trig)[0]
                if len(br) == 0:
                    continue
                e = a + br[0] + 1
                if e >= T - 1:
                    continue
                entry = op[e, j]
                if not (np.isfinite(entry) and entry > 0 and stp < entry < tgt):
                    continue
                H = hi[e:T, j]; L = lo[e:T, j]
                ti = np.where(H >= tgt)[0]; si = np.where(L <= stp)[0]
                ti = ti[0] if len(ti) else T; si = si[0] if len(si) else T
                if ti == T and si == T:
                    ret = cl[T - 1, j] / entry - 1.0; oc = "time"
                elif si <= ti:
                    ret = stp / entry - 1.0; oc = "stop"
                else:
                    ret = tgt / entry - 1.0; oc = "target"
                buyhold = cl[T - 1, j] / entry - 1.0           # passive long entry->close
                tr = TR.trend_at(tables, row, j)
                intr = TR.intraday_sma_features(bars, j, e)
                rows.append(dict(phase=ph, setup=s["name"], j=j, ret=ret, outcome=oc, buyhold=buyhold,
                                 trend_avail=tr["available"], bullish=tr.get("bullish"),
                                 strength=tr.get("strength"), intraday_up=bool(intr["intraday_up"])))
        prev = st
    return rows


def beta_binom_shrink(k, n, mu0, nu=20):
    """Hierarchical-shrinkage posterior mean toward pooled rate mu0 (pseudo-count nu)."""
    return (k + nu * mu0) / (n + nu) if n >= 0 else mu0


def mean_ci(x):
    x = np.asarray(x)
    if len(x) < 5:
        return dict(n=len(x), mean_bps=float(x.mean() * 1e4) if len(x) else None)
    se = x.std(ddof=1) / np.sqrt(len(x))
    return dict(n=len(x), mean_bps=float(x.mean() * 1e4), se_bps=float(se * 1e4),
                ci95_bps=[float((x.mean() - 1.96 * se) * 1e4), float((x.mean() + 1.96 * se) * 1e4)])


def bh_fdr(p, q=0.1):
    p = np.array(p); n = len(p); order = np.argsort(p); thr = 0
    for rank, idx in enumerate(order, 1):
        if p[idx] <= q * rank / n:
            thr = rank
    sig = np.zeros(n, bool)
    for rank, idx in enumerate(order, 1):
        if rank <= thr:
            sig[idx] = True
    return sig


def main():
    store, c, sess = ST.light_store()
    tables, sid_to_row, closes = TR.build_trend_tables(store, sess)
    rows = extract(store, sess, tables, sid_to_row)
    print("instances:", len(rows), "| with trend:", sum(r["trend_avail"] for r in rows), flush=True)

    # multiscale trend statistics summary
    av = [r for r in rows if r["trend_avail"]]
    bull = np.mean([r["bullish"] for r in av]) if av else None
    mstats = dict(version="12-M17-multiscale-trend-statistics", fast=TR.FAST, slow=TR.SLOW,
                  instances_with_daily_trend=len(av), fraction_bullish=float(bull) if bull is not None else None,
                  note="daily SMA60/SMA260 from RTH session closes, strictly-prior (causal); >=260 warmup")
    (OUT / "MULTISCALE_TREND_STATISTICS.json").write_text(json.dumps(mstats, indent=2, allow_nan=False))

    # M18/M22: trend-conditioned expectancy per setup, OOS, timing-vs-drift
    setups = sorted(set(r["setup"] for r in rows))
    report = dict(version="12-M18-M22-trend-conditioned-expectancy",
                  disclaimer="trend-following NOT assumed to help; timing separated from drift via buyhold.",
                  setups={})
    pvals = []; pkeys = []
    for name in setups:
        report["setups"][name] = {}
        for ph in ("validation", "evaluation"):
            sub = [r for r in rows if r["setup"] == name and r["phase"] == ph and r["trend_avail"]]
            if len(sub) < 50:
                continue
            uncond = np.array([r["ret"] for r in sub])
            bl = np.array([r["ret"] for r in sub if r["bullish"]])
            be = np.array([r["ret"] for r in sub if not r["bullish"]])
            bh_bl = np.array([r["buyhold"] for r in sub if r["bullish"]])
            # strength top-tercile
            strs = np.array([r["strength"] for r in sub])
            hi_thr = np.quantile(strs, 0.66)
            strong = np.array([r["ret"] for r in sub if r["strength"] >= hi_thr])
            # daily+intraday agreement (both up)
            agree = np.array([r["ret"] for r in sub if r["bullish"] and r["intraday_up"]])
            d = dict(unconditional=mean_ci(uncond), bullish=mean_ci(bl), bearish=mean_ci(be),
                     strong_uptrend_top_tercile=mean_ci(strong), daily_and_intraday_up=mean_ci(agree),
                     passive_buyhold_bullish=mean_ci(bh_bl),
                     timing_minus_drift_bullish_bps=(float(bl.mean() - bh_bl.mean()) * 1e4
                                                     if len(bl) and len(bh_bl) else None))
            report["setups"][name][ph] = d
            # test bullish vs bearish difference (Welch approx) for FDR
            if len(bl) > 20 and len(be) > 20:
                se = np.sqrt(bl.var(ddof=1) / len(bl) + be.var(ddof=1) / len(be))
                t = (bl.mean() - be.mean()) / se if se > 0 else 0.0
                from math import erf
                pvals.append(2 * (1 - 0.5 * (1 + erf(abs(t) / np.sqrt(2)))))
                pkeys.append((name, ph, float((bl.mean() - be.mean()) * 1e4)))
    if pvals:
        sig = bh_fdr(pvals)
        report["trend_difference_tests"] = [dict(setup=k[0], phase=k[1], bullish_minus_bearish_bps=k[2],
                                                 p=pv, fdr_significant=bool(s))
                                            for k, pv, s in zip(pkeys, pvals, sig)]
        report["any_trend_conditioning_fdr_significant"] = bool(any(sig))
    (OUT / "TREND_CONDITIONED_EXPECTANCY.json").write_text(json.dumps(report, indent=2, allow_nan=False))

    # target-before-stop conditional probabilities (shrunk)
    probs = dict(version="12-M18-trend-conditioned-target-probabilities", setups={})
    for name in setups:
        probs["setups"][name] = {}
        for cond, pred in [("bullish", lambda r: r["bullish"]), ("bearish", lambda r: not r["bullish"])]:
            sub = [r for r in rows if r["setup"] == name and r["phase"] == "evaluation" and r["trend_avail"] and pred(r)]
            if not sub:
                continue
            k = sum(r["outcome"] == "target" for r in sub); n = len(sub)
            pooled = np.mean([r["outcome"] == "target" for r in rows if r["setup"] == name])
            probs["setups"][name][cond] = dict(n=n, p_target_raw=k / n if n else None,
                                               p_target_shrunk=beta_binom_shrink(k, n, pooled))
    (OUT / "TREND_CONDITIONED_TARGET_PROBABILITIES.json").write_text(json.dumps(probs, indent=2, allow_nan=False))

    # M19 standalone daily trend benchmark (B): long-on-bullish passive = essentially market beta
    bench = dict(version="12-M19-trend-following-benchmarks",
                 standalone_daily_trend_long_when_bullish=dict(
                     mean_session_buyhold_when_bullish_bps=float(np.mean(
                         [r["buyhold"] for r in av if r["bullish"]]) * 1e4) if av else None,
                     mean_session_buyhold_all_bps=float(np.mean([r["buyhold"] for r in rows]) * 1e4),
                     interpretation="long-when-bullish return is passive market DRIFT (beta), not intraday "
                                    "timing alpha; reported to separate the two per M22."))
    (OUT / "TREND_FOLLOWING_BENCHMARKS.json").write_text(json.dumps(bench, indent=2, allow_nan=False))

    print("=== trend-conditioned expected return (eval, bps) ===")
    for name in setups:
        e = report["setups"].get(name, {}).get("evaluation")
        if e:
            print(f"  {name:26s} uncond={e['unconditional']['mean_bps']:+6.2f} "
                  f"bull={e['bullish'].get('mean_bps',0):+6.2f} bear={e['bearish'].get('mean_bps',0):+6.2f} "
                  f"strong={e['strong_uptrend_top_tercile'].get('mean_bps',0):+6.2f} "
                  f"timing-drift={e['timing_minus_drift_bullish_bps']:+.2f}")
    print("any trend-conditioning FDR-significant:", report.get("any_trend_conditioning_fdr_significant"))


if __name__ == "__main__":
    main()
