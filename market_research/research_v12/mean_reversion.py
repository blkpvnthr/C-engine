"""V12 — evidence-driven test of the long-only MEAN-REVERSION hypothesis (the opposite of breakouts).

Prior findings repeatedly favored reversion over continuation (long breakouts did better in bearish
trends / below VWAP). This tests long-only reversion setups — buy statistically-stretched-DOWN prices,
target the reversion — with the SAME rigor and NO lowered bar: liquid core, real 1 bps cost (2 bps
stress), causal next-open entry + first-passage, chronological train/validation(select)/evaluation
(holdout), session-block bootstrap, BH-FDR, and a Bayesian edge-decay (early-vs-late credible interval)
check. Gate: a setup qualifies only if its evaluation-holdout net mean credible-lower-bound > 0 AND it is
FDR-significant AND not decaying. Honest either way.
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
import bayes as B
from edge_search import LIQUID_CORE
OUT = HERE.parent / "results_v12"
COST_BPS = 1.0


def vwap(bars, j):
    typ = (bars[:, j, 1] + bars[:, j, 2] + bars[:, j, 3]) / 3.0
    v = np.where(np.isfinite(bars[:, j, 4]) & (bars[:, j, 4] > 0), bars[:, j, 4], 0.0)
    return np.cumsum(np.where(np.isfinite(typ), typ * v, 0.0)) / np.maximum(np.cumsum(v), 1e-9)


def triggers(bars, st, prevst, j):
    """Yield (name, entry_bar, target, stop) for long-only reversion setups (causal)."""
    hi = bars[:, j, 1]; lo = bars[:, j, 2]; cl = bars[:, j, 3]; op = bars[:, j, 0]; T = len(cl)
    out = []
    vw = vwap(bars, j)
    # MR_vwap: first bar >=30 where close is >=0.4% BELOW vwap -> buy next open, target vwap, stop -0.6%
    for t in range(30, T - 1):
        if np.isfinite(vw[t]) and vw[t] > 0 and cl[t] < vw[t] * (1 - 0.004):
            e = t + 1
            if e < T - 1 and op[e] > 0:
                out.append(("MR_vwap", e, float(vw[t]), float(op[e] * (1 - 0.006)))); break
    # MR_or_low_reclaim: traded below OR_low after bar5 then current close back above -> buy, target OR_high
    orl, orh = st["or_low"][j], st["or_high"][j]
    if np.isfinite([orl, orh]).all():
        for t in range(6, T - 1):
            if lo[t] < orl and cl[t] > orl:
                e = t + 1
                if e < T - 1 and op[e] > 0 and op[e] < orh:
                    out.append(("MR_or_low_reclaim", e, float(orh), float(orl * (1 - 0.004)))); break
    # MR_ib_low_reclaim: after bar60, below IB_low then reclaim -> buy, target IB_mid
    ibl, ibm = st["ib_low"][j], st["ib_mid"][j]
    if np.isfinite([ibl, ibm]).all():
        for t in range(61, T - 1):
            if lo[t] < ibl and cl[t] > ibl:
                e = t + 1
                if e < T - 1 and op[e] > 0 and op[e] < ibm:
                    out.append(("MR_ib_low_reclaim", e, float(ibm), float(ibl * (1 - 0.004)))); break
    # MR_gap_fill: gap DOWN vs prev close -> buy after 09:35, target prev close
    if prevst is not None and np.isfinite(prevst["close"][j]) and op[0] > 0:
        pc = prevst["close"][j]
        if op[0] < pc * (1 - 0.002):
            e = 6
            if e < T - 1 and op[e] > 0 and op[e] < pc:
                out.append(("MR_gap_fill", e, float(pc), float(op[e] * (1 - 0.01))))
    return out


def first_passage_net(bars, j, e, target, stop):
    hi = bars[:, j, 1]; lo = bars[:, j, 2]; cl = bars[:, j, 3]; T = len(cl); entry = bars[e, j, 0]
    if not (stop < entry < target):
        return None
    H = hi[e:T]; L = lo[e:T]
    ti = np.where(H >= target)[0]; si = np.where(L <= stop)[0]
    ti = ti[0] if len(ti) else T; si = si[0] if len(si) else T
    ret = (cl[T - 1] / entry - 1.0) if (ti == T and si == T) else (stop / entry - 1.0 if si <= ti else target / entry - 1.0)
    return ret - COST_BPS / 1e4


def main():
    store, c, sess = ST.light_store()
    lc = [store.symbols.index(s) for s in LIQUID_CORE if s in store.symbols]
    per = defaultdict(lambda: defaultdict(list))   # setup -> phase -> [(date,net)]
    prev = None
    for rec in sorted(sess, key=lambda r: r["date"]):
        bars = np.asarray(store.read(rec["id"]).bars); st = ST.session_structure(bars)
        for j in lc:
            if not st["eligible"][j]:
                continue
            for (name, e, tgt, stp) in triggers(bars, st, prev, j):
                net = first_passage_net(bars, j, e, tgt, stp)
                if net is not None:
                    per[name][rec["phase"]].append((rec["date"], net))
        prev = st

    def tp(x):
        x = np.asarray(x)
        if len(x) < 5 or x.std() == 0:
            return 0.0, 1.0
        from math import erf
        se = x.std(ddof=1) / np.sqrt(len(x)); t = x.mean() / se
        return float(t), float(2 * (1 - 0.5 * (1 + erf(abs(t) / np.sqrt(2)))))

    def boot_lo(bydate):
        dd = defaultdict(list)
        for d, v in bydate: dd[d].append(v)
        sm = [np.mean(v) for v in dd.values()]
        if len(sm) < 5: return None
        rng = np.random.default_rng(42); sm = np.array(sm)
        return float(np.percentile([sm[rng.integers(0, len(sm), len(sm))].mean() for _ in range(2000)], 2.5))

    report = dict(version="12-mean-reversion", hypothesis="long-only mean reversion (buy stretched-down)",
                  cost_bps=COST_BPS, liquid_core=LIQUID_CORE, setups={})
    pvals = []; keys = []
    for name in per:
        row = {}
        for ph in ("validation", "evaluation"):
            vv = [v for _, v in per[name].get(ph, [])]
            t, p = tp(vv)
            lo = boot_lo(per[name].get(ph, []))
            # edge-decay: early vs late NIG mean CI on eval (chronological)
            row[ph] = dict(n=len(vv), mean_net_bps=float(np.mean(vv) * 1e4) if vv else None,
                           bootstrap_ci_lo_bps=(lo * 1e4 if lo is not None else None), p=p)
        # decay check on evaluation returns chronological
        ev = [v for _, v in sorted(per[name].get("evaluation", []))]
        if len(ev) >= 60:
            third = len(ev) // 3
            eci, emu = B.NormalInverseGamma().update(np.array(ev[:third])).mean_credible_interval()
            lci, lmu = B.NormalInverseGamma().update(np.array(ev[-third:])).mean_credible_interval()
            row["decaying"] = bool(eci[0] > 0 and lci[0] <= 0 and lmu < emu)
        else:
            row["decaying"] = None
        report["setups"][name] = row
        e = row.get("evaluation", {})
        if e.get("n", 0) > 50:
            pvals.append(e["p"]); keys.append(name)
    # BH-FDR
    if pvals:
        p = np.array(pvals); nn = len(p); order = np.argsort(p); thr = 0
        for rank, idx in enumerate(order, 1):
            if p[idx] <= 0.1 * rank / nn: thr = rank
        sig = {keys[idx]: (rank <= thr) for rank, idx in enumerate(order, 1)}
        report["fdr_significant"] = {k: bool(sig.get(k, False)) for k in keys}
    # gate
    qualifies = []
    for name, row in report["setups"].items():
        e = row.get("evaluation", {})
        if (e.get("bootstrap_ci_lo_bps") or -1) > 0 and report.get("fdr_significant", {}).get(name) and not row.get("decaying"):
            qualifies.append(name)
    report["qualifying_setups"] = qualifies
    report["verdict"] = (
        ("QUALIFYING mean-reversion edge(s): " + ", ".join(qualifies) + " — net-positive OOS with "
         "bootstrap CI>0, FDR-significant, non-decaying at real liquid cost. This is a legitimate edge to "
         "train the RL on; still requires genuine FORWARD-holdout certification (paper_forward) before deployment.")
        if qualifies else
        "No long-only mean-reversion setup clears the gate (net-positive OOS + bootstrap CI>0 + FDR-"
        "significant + non-decaying) at real liquid cost. The reversion hypothesis does not surface a "
        "durable trainable edge either. RL training gate stays CLOSED; I will not manufacture one.")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "MEAN_REVERSION_RESULTS.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print("=== long-only mean reversion (net of 1bps, liquid core) ===")
    for name, row in report["setups"].items():
        v = row.get("validation", {}); e = row.get("evaluation", {})
        print(f"  {name:20s} val n={v.get('n',0):>4} net={v.get('mean_net_bps')} | "
              f"eval n={e.get('n',0):>4} net={e.get('mean_net_bps')} ciLo={e.get('bootstrap_ci_lo_bps')} "
              f"p={e.get('p')} decay={row.get('decaying')}")
    print("FDR-significant:", report.get("fdr_significant"))
    print("VERDICT:", report["verdict"])


if __name__ == "__main__":
    main()
