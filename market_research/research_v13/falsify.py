"""V13 M7 — falsification battery and the benchmark-relative admission gate.

A long-only strategy in a bull-heavy holdout earns return from beta, not skill. So the question is NEVER
"is Sharpe > 0" — it is: does the strategy beat BUY-AND-HOLD SPY, net of realistic cost, out-of-sample,
on RISK-ADJUSTED terms, ROBUSTLY across regimes, and does its SELECTION beat a random same-breadth
allocation (placebo)? For each candidate we compute, on the untouched evaluation holdout:

  * daily excess return vs SPY -> information ratio + 21-day block-bootstrap 95% CI (gate: CI_lo > 0);
  * per-regime net return (bull/bear/flat/high-vol) so a bull-only artifact is exposed;
  * placebo: K random long-only portfolios matching the strategy's per-rebalance breadth & schedule,
    drawn from the clean universe -> p = P(placebo eval Sharpe >= strategy) (gate: p < 0.10);
  * cost sensitivity at 5/10/20 bps per side;
  * validation-split excess vs SPY (must also be > 0 -> not a holdout fluke).

BH-FDR across candidates on the excess-vs-SPY p-value. Verdict per CLAUDE.md: ACCEPT / QUARANTINE / REJECT.
Nothing is reinterpreted; a long-only beta portfolio that merely matches SPY risk-adjusted is QUARANTINE,
not an edge.
"""
from __future__ import annotations
import json, sys
from math import erf, sqrt
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import panel as P
import strategies as S
import backtest as BT

OUT = HERE.parent / "results_v13"
ANN = 252.0


def ann_sharpe(r):
    r = r[np.isfinite(r)]
    return float(r.mean() / r.std(ddof=1) * np.sqrt(ANN)) if len(r) > 2 and r.std() > 0 else 0.0


def block_boot_ir(excess, block=21, n=2000, seed=42):
    """Block-bootstrap 95% CI of the annualized information ratio of a daily excess-return series."""
    e = excess[np.isfinite(excess)]
    if len(e) < block * 2:
        return None
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(len(e) / block))
    irs = []
    starts_max = len(e) - block
    for _ in range(n):
        starts = rng.integers(0, starts_max + 1, nb)
        samp = np.concatenate([e[s:s + block] for s in starts])[:len(e)]
        sd = samp.std(ddof=1)
        irs.append(samp.mean() / sd * np.sqrt(ANN) if sd > 0 else 0.0)
    return dict(ir=float(e.mean() / e.std(ddof=1) * np.sqrt(ANN)),
                ci_lo=float(np.percentile(irs, 2.5)), ci_hi=float(np.percentile(irs, 97.5)))


def norm_p_twosided(mean, sd, n):
    if sd <= 0 or n < 2:
        return 1.0
    t = mean / (sd / sqrt(n))
    return float(2 * (1 - 0.5 * (1 + erf(abs(t) / sqrt(2)))))


def placebo(panel, strat_target, clean_mask, idx, strat_sharpe, K=200, seed=7, cost=5.0):
    """Random long-only portfolios matching the strategy's per-rebalance breadth & schedule.
    Degenerate (and so flagged N/A) when the strategy holds ~the whole clean universe: then the random
    same-breadth draw IS the strategy, and the placebo carries no selection-skill information."""
    rng = np.random.default_rng(seed)
    D, N = panel.close.shape
    reb = np.where(np.isfinite(strat_target).any(axis=1))[0]
    breadth = {d: int((np.nan_to_num(strat_target[d]) > 0).sum()) for d in reb}
    elig = panel.elig
    sharpes = []
    cleanN = np.where(clean_mask)[0]
    med_breadth = float(np.median([breadth[d] for d in reb])) if len(reb) else 0.0
    degenerate = med_breadth >= 0.9 * clean_mask.sum()
    for _ in range(K):
        tgt = np.full((D, N), np.nan)
        for d in reb:
            k = breadth[d]
            avail = cleanN[elig[d, cleanN]]
            if k <= 0 or len(avail) == 0:
                tgt[d] = np.zeros(N); continue
            pick = rng.choice(avail, size=min(k, len(avail)), replace=False)
            row = np.zeros(N); row[pick] = 1.0 / len(pick); tgt[d] = row
        res = BT.simulate(panel, tgt, cost_bps_per_side=cost)
        sharpes.append(ann_sharpe(res["net"][idx]))
    sharpes = np.array(sharpes)
    return dict(placebo_mean_sharpe=float(sharpes.mean()), placebo_p=float((sharpes >= strat_sharpe).mean()),
                placebo_pctile=float((sharpes < strat_sharpe).mean()),
                median_breadth=med_breadth, degenerate=bool(degenerate))


def _ir(series, idx):
    e = series[idx]; e = e[np.isfinite(e)]
    return float(e.mean() / e.std(ddof=1) * np.sqrt(ANN)) if len(e) > 2 and e.std() > 0 else 0.0


def evaluate(panel, name, target, spy_net, ew_net, clean_mask, regimes, splits, run_placebo=True):
    out = {"name": name}
    # cost sensitivity + base net series (5 bps)
    base = BT.simulate(panel, target, cost_bps_per_side=5.0)
    out["cost_sensitivity"] = {}
    for c in (5.0, 10.0, 20.0):
        res = BT.simulate(panel, target, cost_bps_per_side=c)
        out["cost_sensitivity"][f"{c}bps"] = dict(
            eval_sharpe=ann_sharpe(res["net"][splits["evaluation"]]),
            eval_ann_ret=BT.metrics(res["net"], splits["evaluation"]).get("ann_return"))
    net = base["net"]
    # excess vs SPY (beta benchmark) AND vs equal-weight-clean (SELECTION-skill benchmark)
    for sp in ("validation", "evaluation"):
        idx = splits[sp]
        e = (net - spy_net)[idx]; e = e[np.isfinite(e)]
        out[sp] = dict(sharpe=ann_sharpe(net[idx]),
                       mean_excess_ann_bps=float(np.nanmean((net - spy_net)[idx]) * ANN * 1e4),
                       excess_ir=(float(e.mean() / e.std(ddof=1) * np.sqrt(ANN)) if e.std() > 0 else 0.0),
                       excess_p=norm_p_twosided(e.mean(), e.std(ddof=1), len(e)),
                       excess_ir_vs_EW=_ir(net - ew_net, idx))     # >0 == beats equal-weighting same universe
    out["eval_excess_ir_ci"] = block_boot_ir((net - spy_net)[splits["evaluation"]])
    out["eval_excess_ir_ci_vs_EW"] = block_boot_ir((net - ew_net)[splits["evaluation"]])
    # per-regime net (eval)
    idx = splits["evaluation"]; tag = regimes[idx]; rn = net[idx]
    out["eval_by_regime"] = {r: dict(n=int((tag == r).sum()),
                                     mean_bps=float(np.nanmean(rn[tag == r]) * 1e4) if (tag == r).any() else None)
                             for r in sorted(set(tag))}
    if run_placebo:
        out["placebo"] = placebo(panel, target, clean_mask, idx, out["evaluation"]["sharpe"])
    return out


def verdict(c):
    """A SELECTION edge must beat the equal-weight-of-same-universe benchmark OOS (CI_lo>0), hold in
    validation, beat a non-degenerate random placebo, and survive 20bps cost. Merely beating cap-weighted
    SPY while matching/behind equal-weight is a weighting tilt, not an edge -> QUARANTINE."""
    ci_ew = c.get("eval_excess_ir_ci_vs_EW") or {}
    ev, va = c["evaluation"], c["validation"]
    pb = c.get("placebo", {})
    beats_ew_eval = ci_ew.get("ci_lo", -1) > 0
    beats_ew_val = va.get("excess_ir_vs_EW", -1) > 0
    placebo_ok = (not pb.get("degenerate", False)) and pb.get("placebo_p", 1.0) < 0.10
    cost_ok = c["cost_sensitivity"]["20.0bps"]["eval_sharpe"] > 0
    beats_spy_eval = (c.get("eval_excess_ir_ci") or {}).get("ci_lo", -1) > 0
    if beats_ew_eval and beats_ew_val and placebo_ok and cost_ok:
        return "ACCEPT"
    if (ev.get("excess_ir_vs_EW", -1) > 0 and (beats_ew_val or placebo_ok)) or beats_spy_eval:
        return "QUARANTINE"
    return "REJECT"


def main():
    panel = P.load()
    clean = S.clean_universe(panel)
    clean_mask = np.array([s in set(clean) for s in panel.symbols])
    splits = {sp: panel.idx(sp) for sp in ("train", "validation", "evaluation")}
    regimes = P.regime_tag(panel)
    spy_net = BT.simulate(panel, S.buy_hold(panel, "SPY"), cost_bps_per_side=5.0)["net"]
    ew_net = BT.simulate(panel, S.const_weight_equal(panel, clean), cost_bps_per_side=5.0)["net"]

    cands = {
        "risk_parity_clean": S.risk_parity(panel, universe=clean),
        "voltarget_risk_parity_clean": S.vol_target_overlay(panel, S.risk_parity(panel, universe=clean), target_vol=0.10),
        "equal_weight_cleanuniv": S.const_weight_equal(panel, clean),
        "ts_momentum_126": S.ts_momentum(panel, lookback=126, universe=clean),
        "voltarget_ts_momentum_126": S.vol_target_overlay(panel, S.ts_momentum(panel, lookback=126, universe=clean), target_vol=0.12),
        "xs_momentum_126_5": S.xs_momentum(panel, lookback=126, skip=0, k=5, universe=clean),
        "st_reversal_10_10": S.st_reversal(panel, lookback=10, k=10, universe=clean),
    }
    report = dict(version="13-M7-falsification", benchmark="buy_hold_SPY (net, 5bps/side)",
                  gate="eval excess-IR block-bootstrap CI_lo>0 AND validation excess-IR>0 AND placebo p<0.10 "
                       "AND eval sharpe>0 at 20bps/side; BH-FDR on eval excess-vs-SPY p", candidates={})
    pvals, keys = [], []
    for name, tgt in cands.items():
        c = evaluate(panel, name, tgt, spy_net, ew_net, clean_mask, regimes, splits)
        c["verdict"] = verdict(c)
        report["candidates"][name] = c
        pvals.append(c["evaluation"]["excess_p"]); keys.append(name)
    # BH-FDR q=0.10 on eval excess-vs-SPY
    p = np.array(pvals); nn = len(p); order = np.argsort(p); thr = 0
    for rank, i in enumerate(order, 1):
        if p[i] <= 0.10 * rank / nn:
            thr = rank
    report["fdr_significant"] = {keys[i]: bool(rank <= thr) for rank, i in enumerate(order, 1)}
    def clean_nan(o):
        if isinstance(o, dict):
            return {k: clean_nan(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean_nan(v) for v in o]
        if isinstance(o, float) and not np.isfinite(o):
            return None
        return o
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "FALSIFICATION_RESULTS.json").write_text(json.dumps(clean_nan(report), indent=2, allow_nan=False))

    print("=== V13 M7 falsification (EVALUATION holdout 2023-2026) ===")
    print("  benchmarks: SPY (beta) and EW-clean (selection-skill). exIR>0 vs EW == genuine selection.\n")
    for name, c in report["candidates"].items():
        ews = c.get("eval_excess_ir_ci_vs_EW") or {}
        pb = c.get("placebo", {})
        pstr = "N/A(full-breadth)" if pb.get("degenerate") else f"{pb.get('placebo_p'):.2f}"
        print(f"  {name:28s} evalSh={c['evaluation']['sharpe']:+.2f} "
              f"vsSPY_IR={c['evaluation']['excess_ir']:+.2f} "
              f"vsEW_IR={c['evaluation']['excess_ir_vs_EW']:+.2f} CI_EW=[{ews.get('ci_lo',float('nan')):+.2f},{ews.get('ci_hi',float('nan')):+.2f}] "
              f"vsEW_val={c['validation']['excess_ir_vs_EW']:+.2f} placeboP={pstr} -> {c['verdict']}")
    print("\nwrote", OUT / "FALSIFICATION_RESULTS.json")


if __name__ == "__main__":
    main()
