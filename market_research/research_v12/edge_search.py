"""V12 — disciplined edge search: Bayesian decay-aware overlay on liquid-core setups at real cost.

Synthesizes the implemented methods into ONE principled adaptive policy and tests it honestly (no
holdout snooping, no cost-bar lowering, multiple-testing corrected):

  * restrict to the LIQUID CORE (broad + sector ETFs) where measured round-trip spread ~0.3-0.5 bps;
  * apply a realistic liquid-core cost (1 bps base, 2 bps stress) — NOT the blanket 12 bps;
  * trade a setup on day t ONLY IF its exponentially-decayed posterior daily NET expectancy, estimated
    from days strictly before t, has a 95% credible-lower-bound > 0 (i.e. the edge is currently LIVE) —
    this is the edge-decay detector used as an adaptive filter (decision theory: act iff credibly +EV);
  * tune the decay half-life on VALIDATION only; evaluate on the EVALUATION holdout; BH-FDR across setups.

If the adaptive policy's holdout net beats cash and survives FDR, it is a genuine candidate to train the
RL on. Otherwise the RL training gate stays CLOSED. Long-only, causal, zero look-ahead.
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from target_expectancy import _setups
OUT = HERE.parent / "results_v12"
# liquid core: broad-market + large sector ETFs (tight spreads); excludes leveraged/inverse/single names
LIQUID_CORE = ["SPY", "QQQ", "IWM", "DIA", "VTI", "RSP", "XLK", "XLF", "XLV", "XLY", "XLP", "XLE", "XLI"]
SETUPS = ["IB_breakout_1x", "prior_high_breakout", "IB_breakout_0.5x"]


def daily_net(store, sess, cost_bps):
    """per setup: chronological [(date, phase, net_mean_return)] pooled over the liquid core, net of cost."""
    setups = {s["name"]: s for s in _setups() if s["name"] in SETUPS}
    lc = [store.symbols.index(s) for s in LIQUID_CORE if s in store.symbols]
    acc = {n: defaultdict(list) for n in setups}; phase = {}; prev = None
    for rec in sorted(sess, key=lambda r: r["date"]):
        phase[rec["date"]] = rec["phase"]
        bars = np.asarray(store.read(rec["id"]).bars); st = ST.session_structure(bars)
        hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]; op = bars[:, :, 0]; T = cl.shape[0]
        for name, s in setups.items():
            a = s["avail"]
            for j in lc:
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
                acc[name][rec["date"]].append(ret - cost_bps / 1e4)
        prev = st
    series = {n: [(d, phase[d], float(np.mean(v))) for d, v in sorted(byd.items())] for n, byd in acc.items()}
    return series


def decayed_posterior_lb(hist_rets, half_life):
    """95% credible lower bound of the decay-weighted daily NET mean from PAST returns (causal)."""
    if len(hist_rets) < 10:
        return -1e9
    g = 0.5 ** (1.0 / half_life)
    w = g ** np.arange(len(hist_rets))[::-1]            # most recent highest weight
    w = w / w.sum()
    r = np.asarray(hist_rets)
    mu = float(np.sum(w * r)); var = float(np.sum(w * (r - mu) ** 2))
    ess = 1.0 / np.sum(w ** 2)                          # effective sample size under weights
    se = np.sqrt(var / max(ess, 1.0))
    return mu - 1.96 * se                               # credible lower bound


def adaptive_eval(series, half_life):
    """Adaptive: take a setup on day t iff its decayed posterior net-mean lower-CI (days<t) > 0.
    Returns per-setup validation & evaluation daily reward arrays (0 when abstaining)."""
    out = {}
    for name, ser in series.items():
        rows = ser                                     # chronological
        rets = [r for _, _, r in rows]
        va, ev, take_va, take_ev = [], [], [], []
        for i, (d, ph, r) in enumerate(rows):
            live = decayed_posterior_lb(rets[:i], half_life) > 0
            reward = r if live else 0.0
            if ph == "validation":
                va.append(reward); take_va.append(live)
            elif ph == "evaluation":
                ev.append(reward); take_ev.append(live)
        out[name] = dict(val=np.array(va), ev=np.array(ev),
                         val_take=np.mean(take_va) if take_va else 0.0,
                         ev_take=np.mean(take_ev) if take_ev else 0.0,
                         always_val=np.array([r for _, ph, r in rows if ph == "validation"]),
                         always_ev=np.array([r for _, ph, r in rows if ph == "evaluation"]))
    return out


def bh_fdr(p, q=0.1):
    p = np.array(p); n = len(p); order = np.argsort(p); thr = 0
    for rank, idx in enumerate(order, 1):
        if p[idx] <= q * rank / n:
            thr = rank
    return np.array([ (rank <= thr) for rank, _ in sorted(enumerate(order, 1), key=lambda t: t[1]) ]) if n else np.array([])


def tstat_p(x):
    x = np.asarray(x)
    if len(x) < 5 or x.std() == 0:
        return 0.0, 1.0
    from math import erf
    se = x.std(ddof=1) / np.sqrt(len(x)); t = x.mean() / se
    return float(t), float(2 * (1 - 0.5 * (1 + erf(abs(t) / np.sqrt(2)))))


def main():
    store, c, sess = ST.light_store()
    report = dict(version="12-edge-search", liquid_core=LIQUID_CORE, setups=SETUPS,
                  policy="Bayesian decay-aware adaptive overlay (trade iff decayed posterior net-mean "
                         "lower-CI>0), half-life tuned on validation, evaluated on holdout, BH-FDR",
                  costs={})
    for cost in (1.0, 2.0):
        series = daily_net(store, sess, cost)
        # tune half-life on VALIDATION pooled reward
        best_hl, best_val = None, -1e9
        for hl in (20, 40, 60, 90, 120):
            res = adaptive_eval(series, hl)
            val_pool = np.concatenate([res[n]["val"] for n in res]) if res else np.array([])
            m = val_pool.mean() if len(val_pool) else -1e9
            if m > best_val:
                best_val, best_hl = m, hl
        res = adaptive_eval(series, best_hl)
        # holdout (evaluation) stats per setup + pooled, with FDR on the adaptive-ev means
        per = {}; pvals = []; keys = []
        for n in res:
            ev = res[n]["ev"]; al = res[n]["always_ev"]
            t, p = tstat_p(ev)
            per[n] = dict(adaptive_ev_mean_bps=float(ev.mean() * 1e4) if len(ev) else None,
                          adaptive_ev_p=p, always_take_ev_mean_bps=float(al.mean() * 1e4) if len(al) else None,
                          ev_take_rate=res[n]["ev_take"])
            pvals.append(p); keys.append(n)
        sig = bh_fdr(pvals)
        pooled_ev = np.concatenate([res[n]["ev"] for n in res])
        report["costs"][f"{cost}bps"] = dict(best_half_life=best_hl,
            pooled_adaptive_ev_mean_bps=float(pooled_ev.mean() * 1e4),
            pooled_adaptive_ev_p=tstat_p(pooled_ev)[1],
            per_setup=per,
            any_fdr_significant_positive=bool(any(s and per[k]["adaptive_ev_mean_bps"] and per[k]["adaptive_ev_mean_bps"] > 0
                                                  for k, s in zip(keys, sig))),
            beats_cash=bool(pooled_ev.mean() > 0))
    # verdict
    r1 = report["costs"]["1.0bps"]
    report["verdict"] = (
        f"Liquid-core decay-aware adaptive overlay @1bps: pooled holdout net {r1['pooled_adaptive_ev_mean_bps']:+.2f} "
        f"bps/day (p={r1['pooled_adaptive_ev_p']:.3f}), FDR-significant-positive={r1['any_fdr_significant_positive']}. "
        + ("A candidate edge CLEARS the holdout at realistic liquid cost and survives FDR => this "
           "configuration is a legitimate target to train the RL on (still requires a genuine forward "
           "holdout before deployment)."
           if (r1["beats_cash"] and r1["any_fdr_significant_positive"]) else
           "No FDR-significant positive holdout edge even for the liquid-core decay-aware overlay at "
           "realistic cost => the methods do NOT surface a durable trainable edge; RL training gate stays "
           "CLOSED. Training now would be fitting a decayed/absent signal."))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "EDGE_SEARCH_RESULTS.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    for cost in ("1.0bps", "2.0bps"):
        rc = report["costs"][cost]
        print(f"@{cost}: hl={rc['best_half_life']} pooled_holdout={rc['pooled_adaptive_ev_mean_bps']:+.2f}bps "
              f"p={rc['pooled_adaptive_ev_p']:.3f} FDR+={rc['any_fdr_significant_positive']} beats_cash={rc['beats_cash']}")
        for n, v in rc["per_setup"].items():
            print(f"    {n:26s} adaptive_ev={v['adaptive_ev_mean_bps']} take={v['ev_take_rate']:.2f} "
                  f"always={v['always_take_ev_mean_bps']}")
    print("VERDICT:", report["verdict"])


if __name__ == "__main__":
    main()
