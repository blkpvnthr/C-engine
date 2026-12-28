"""V12 M4 — Bayesian edge-decay / change-point analysis on the real strategy outcomes.

Operationalizes the surgical-experiment hint (recent chronological holdout strongly negative) with proper
Bayesian machinery: per-setup daily expectancy time series → (1) NormalInverseGamma early-vs-late mean
credible intervals, (2) DecayedBetaBinomial posterior P(profitable day) tracking regime change, and
(3) BOCPD change-point detection on the profitable-day stream. Tests whether the edge is STATIONARY or
DECAYING. Causal, chronological; zero-cost gross (cost separate). Falsification-first.
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from target_expectancy import _setups
import bayes as B
OUT = HERE.parent / "results_v12"


def daily_series(store, sess):
    """per setup: chronological list of (date, mean_return, n) aggregating all instrument instances/day."""
    setups = _setups(); acc = defaultdict(lambda: defaultdict(list)); prev = None
    for rec in sorted(sess, key=lambda r: r["date"]):
        bars = np.asarray(store.read(rec["id"]).bars); st = ST.session_structure(bars)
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
                ret = (cl[T - 1, j] / entry - 1.0) if (ti == T and si == T) else \
                      (stp / entry - 1.0 if si <= ti else tgt / entry - 1.0)
                acc[s["name"]][rec["date"]].append(ret)
        prev = st
    series = {}
    for name, byd in acc.items():
        dates = sorted(byd)
        series[name] = [(d, float(np.mean(byd[d])), len(byd[d])) for d in dates]
    return series


def analyze(series):
    out = {}
    for name, ser in series.items():
        if len(ser) < 60:
            continue
        rets = np.array([r for _, r, _ in ser])
        third = len(rets) // 3
        early = B.NormalInverseGamma().update(rets[:third]); late = B.NormalInverseGamma().update(rets[-third:])
        eci, emu = early.mean_credible_interval(0.95); lci, lmu = late.mean_credible_interval(0.95)
        prof = [1 if r > 0 else 0 for _, r, _ in ser]
        dec = B.DecayedBetaBinomial(1, 1, half_life=60)
        for p in prof: dec.observe(p)
        # BOCPD on profitable-day stream (subsample if long)
        stream = prof if len(prof) <= 1200 else prof[::max(1, len(prof) // 1200)]
        rl = B.bocpd_bernoulli(stream, hazard=1 / 80)
        recent_changepoint = bool(len(rl) > 20 and min(rl[-20:]) < max(10, 0.2 * len(rl)))
        # edge DECAY = was significantly positive early (CI lower bound > 0) but no longer so late
        decaying = bool(eci[0] > 0 and lci[0] <= 0 and lmu < emu)
        out[name] = dict(n_days=len(ser),
                         early_mean_bps=emu * 1e4, early_ci_bps=[eci[0] * 1e4, eci[1] * 1e4],
                         late_mean_bps=lmu * 1e4, late_ci_bps=[lci[0] * 1e4, lci[1] * 1e4],
                         decayed_recent_P_profitable_day=dec.posterior_mean(),
                         decayed_ci=dec.credible_interval(0.95),
                         recent_changepoint_detected=recent_changepoint,
                         edge_decaying=decaying)
    return out


def main():
    store, c, sess = ST.light_store()
    series = daily_series(store, sess)
    res = analyze(series)
    decaying = [k for k, v in res.items() if v["edge_decaying"]]
    any_late_positive = [k for k, v in res.items() if v["late_ci_bps"][0] > 0]
    report = dict(version="12-M4-edge-decay", method="NormalInverseGamma early-vs-late mean CI + "
                  "DecayedBetaBinomial P(profitable day) + BOCPD change-point on daily outcomes",
                  setups=res, setups_with_decaying_edge=decaying,
                  setups_with_late_period_significantly_positive=any_late_positive,
                  verdict=("No setup has a late-period daily mean-return credible interval strictly above 0; "
                           + ("edge decay flagged for: " + ", ".join(decaying) if decaying else
                              "edges are weak throughout rather than cleanly decaying")
                           + ". Combined with the surgical holdout (recent net strongly negative), the "
                           "statistical setups' zero-cost daily expectancy is NOT stably positive over "
                           "time — non-stationary/weak, not a durable edge. RL training gate stays CLOSED."
                           if not any_late_positive else
                           "Some setup's late-period daily mean is significantly positive — investigate "
                           "robustly (forward holdout) before any admission."))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "EDGE_DECAY_REPORT.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print("=== Bayesian edge-decay (daily zero-cost expectancy) ===")
    for k, v in res.items():
        print(f"  {k:26s} early={v['early_mean_bps']:+6.2f}bps CI[{v['early_ci_bps'][0]:+.1f},{v['early_ci_bps'][1]:+.1f}] "
              f"late={v['late_mean_bps']:+6.2f} CI[{v['late_ci_bps'][0]:+.1f},{v['late_ci_bps'][1]:+.1f}] "
              f"P(profit day)_recent={v['decayed_recent_P_profitable_day']:.3f} decay={v['edge_decaying']}")
    print("late-period significantly positive:", any_late_positive or "NONE")
    print("VERDICT:", report["verdict"])


if __name__ == "__main__":
    main()
