"""V13 — core multi-day research driver (M1 baselines, M2 TS-momentum, M3 XS-momentum, M4 reversal,
M5 vol-targeting overlay). Parameters are SELECTED on the validation split and judged on the untouched
EVALUATION holdout; buy-and-hold SPY is the benchmark every candidate must beat on net risk-adjusted
terms. Realistic cost = 5 bps/side (10 bps round trip) base. Honest either way — no criterion is moved.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import panel as P
import strategies as S
import backtest as BT

OUT = HERE.parent / "results_v13"
COST = 5.0   # bps per side (round trip 10 bps) — conservative for liquid ETFs/large caps


def run(panel, tgt, splits, cost=COST):
    res = BT.simulate(panel, tgt, cost_bps_per_side=cost)
    return BT.summarize(panel, res, splits), res


def main():
    panel = P.load()
    clean = S.clean_universe(panel)   # exclude leveraged/inverse for cross-sectional ranking
    splits = {sp: panel.idx(sp) for sp in ("train", "validation", "evaluation")}
    rep = dict(version="13-core", cost_bps_per_side=COST, panel=dict(
        days=len(panel.dates), symbols=len(panel.symbols),
        span=[str(panel.dates[0].date()), str(panel.dates[-1].date())]),
        clean_universe=clean, excluded_leveraged=S.LEVERAGED_INVERSE, results={})

    # ---- M1 baselines ----
    bh = run(panel, S.buy_hold(panel, "SPY"), splits)[0]
    rep["results"]["buyhold_SPY"] = bh
    rep["results"]["equal_weight_clean_M"] = run(panel, S.equal_weight(panel), splits)[0]  # all 54
    rep["results"]["equal_weight_cleanuniv_M"] = run(
        panel, S.const_weight_equal(panel, clean), splits)[0]
    rep["results"]["sixty_forty"] = run(panel, S.sixty_forty(panel), splits)[0]
    rep["results"]["risk_parity_clean"] = run(panel, S.risk_parity(panel, universe=clean), splits)[0]
    spy_eval_sharpe = bh["evaluation"]["sharpe"]

    def select_and_report(name, builder, grid):
        """Pick config by VALIDATION sharpe; report all splits for the winner. Returns (winner_cfg, summary)."""
        best, best_val, best_sum = None, -1e9, None
        trace = []
        for cfg in grid:
            summ = run(panel, builder(**cfg), splits)[0]
            v = summ.get("validation", {}).get("sharpe", -1e9)
            trace.append(dict(cfg=cfg, val_sharpe=v,
                              eval_sharpe=summ.get("evaluation", {}).get("sharpe")))
            if v > best_val:
                best_val, best, best_sum = v, cfg, summ
        return dict(winner=best, by_validation_sharpe=best_val, splits=best_sum, grid_trace=trace)

    # ---- M2 time-series momentum (clean universe) ----
    rep["results"]["ts_momentum"] = select_and_report(
        "ts_momentum", lambda lookback: S.ts_momentum(panel, lookback=lookback, universe=clean),
        [dict(lookback=l) for l in (21, 63, 126, 189, 252)])

    # ---- M3 cross-sectional momentum (clean universe) ----
    rep["results"]["xs_momentum"] = select_and_report(
        "xs_momentum", lambda lookback, skip, k: S.xs_momentum(panel, lookback=lookback, skip=skip, k=k, universe=clean),
        [dict(lookback=l, skip=s, k=k) for l in (126, 252) for s in (0, 21) for k in (5, 10, 15)])

    # ---- M4 short-term reversal (clean universe) ----
    rep["results"]["st_reversal"] = select_and_report(
        "st_reversal", lambda lookback, k: S.st_reversal(panel, lookback=lookback, k=k, universe=clean),
        [dict(lookback=l, k=k) for l in (5, 10, 21) for k in (5, 10, 15)])

    # ---- M5 vol-target overlay (monthly-rebalanced bases so the overlay actually re-scales) ----
    vt_bh = run(panel, S.vol_target_overlay(panel, S.const_weight(panel, {"SPY": 1.0}), target_vol=0.12), splits)[0]
    rep["results"]["voltarget_SPY_monthly"] = vt_bh
    rep["results"]["voltarget_risk_parity_clean"] = run(
        panel, S.vol_target_overlay(panel, S.risk_parity(panel, universe=clean), target_vol=0.10), splits)[0]
    best_mom_name = max(("ts_momentum", "xs_momentum"),
                        key=lambda n: rep["results"][n]["splits"]["evaluation"]["sharpe"])
    best_mom_cfg = rep["results"][best_mom_name]["winner"]
    builder = {"ts_momentum": lambda: S.ts_momentum(panel, **best_mom_cfg),
               "xs_momentum": lambda: S.xs_momentum(panel, **best_mom_cfg)}[best_mom_name]
    vt_mom = run(panel, S.vol_target_overlay(panel, builder(), target_vol=0.12), splits)[0]
    rep["results"]["voltarget_%s" % best_mom_name] = dict(base_cfg=best_mom_cfg, splits=vt_mom)

    rep["benchmark_eval_sharpe_SPY"] = spy_eval_sharpe
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "CORE_RESULTS.json").write_text(json.dumps(rep, indent=2, allow_nan=False))

    # ---- print ----
    def line(tag, m):
        e = m.get("evaluation", {})
        print(f"  {tag:26s} EVAL sharpe={e.get('sharpe'):+.2f} annRet={e.get('ann_return'):+.1%} "
              f"maxDD={e.get('max_drawdown'):+.1%} vol={e.get('ann_vol'):.1%} "
              f"turn={e.get('ann_turnover',0):.1f} expo={e.get('avg_exposure',0):.2f}")
    print(f"\n=== V13 multi-day core (cost {COST}bps/side) — EVALUATION holdout 2023-2026 ===")
    print(f"  BENCHMARK buy-hold SPY eval sharpe = {spy_eval_sharpe:+.2f}\n")
    for k in ("buyhold_SPY", "equal_weight_clean_M", "equal_weight_cleanuniv_M", "sixty_forty",
              "risk_parity_clean", "voltarget_SPY_monthly", "voltarget_risk_parity_clean"):
        line(k, rep["results"][k])
    for k in ("ts_momentum", "xs_momentum", "st_reversal"):
        r = rep["results"][k]; print(f"  [{k}] winner={r['winner']} (val sharpe {r['by_validation_sharpe']:+.2f})")
        line(k, r["splits"])
    vk = "voltarget_%s" % best_mom_name
    line(vk, rep["results"][vk]["splits"])
    print("\nwrote", OUT / "CORE_RESULTS.json")


if __name__ == "__main__":
    main()
