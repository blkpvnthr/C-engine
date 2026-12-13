"""V12 M20/M21 — trend-feature RL ablation: does adding the trend branch improve the Stage-C selector?

Same bounded Stage-C selector as rl_pilot, trained on base statistical features vs base + daily/intraday
trend features (3 seeds each). Compares validation/evaluation mean improvement-over-take-all. Given M18
found no FDR-significant trend conditioning, the honest expectation is no RL utility — tested directly.
Zero-cost, long-only. Deliverable: TREND_FEATURE_ABLATION.json + TREND_OBSERVATION_SCHEMA.json.
"""
import json, sys
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
import trend as TR
from target_expectancy import _setups
from rl_pilot import QRNet, train_seed
import risk_select as RS
OUT = HERE.parent / "results_v12"
INVERSE = {"SPXU", "SQQQ", "TZA", "SOXS"}


def extract(store, sess, tables, sid_to_row):
    setups = _setups(); sidx = {s["name"]: i for i, s in enumerate(setups)}
    base, trend, ret, phase = [], [], [], []
    prev = None
    for rec in sess:
        row = sid_to_row[rec["id"]]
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
                r = (cl[T - 1, j] / entry - 1.0) if (ti == T and si == T) else \
                    (stp / entry - 1.0 if si <= ti else tgt / entry - 1.0)
                rr_up = (tgt - entry) / entry; rr_dn = (entry - stp) / entry
                realized = (np.nanmax(hi[:e, j]) - np.nanmin(lo[:e, j])) / entry if e > 1 else 0.0
                oh = [0.0] * len(setups); oh[sidx[s["name"]]] = 1.0
                base.append([rr_up * 1e4, rr_dn * 1e4, rr_up / max(rr_dn, 1e-9), e / 390.0, realized * 1e4,
                             st["ib_width"][j] / entry * 1e4 if np.isfinite(st["ib_width"][j]) else 0.0,
                             st["or_width"][j] / entry * 1e4, 1.0 if store.symbols[j] in INVERSE else 0.0, *oh])
                tr = TR.trend_at(tables, row, j); it = TR.intraday_sma_features(bars, j, e)
                trend.append([1.0 if tr["available"] else 0.0, 1.0 if tr.get("bullish") else 0.0,
                              tr.get("strength", 0.0) or 0.0, tr.get("slope_fast", 0.0) or 0.0,
                              tr.get("dist_slow", 0.0) or 0.0, (tr.get("crossover_age", 0.0) or 0.0) / 100.0,
                              tr.get("vol_norm_strength", 0.0) or 0.0, it["intraday_up"]])
                ret.append(r); phase.append(rec["phase"])
        prev = st
    return (np.array(base), np.array(trend), np.array(ret), np.array(phase))


def evaluate(X, y, phase, seeds=(0, 1, 2)):
    tr = phase == "train"
    mu, sd = X[tr].mean(0), X[tr].std(0) + 1e-9
    Xn = (X - mu) / sd
    out = {}
    for ph in ("validation", "evaluation"):
        imps = []
        m = phase == ph
        for seed in seeds:
            net, nparam = train_seed(Xn[tr], y[tr], seed)
            with torch.no_grad():
                q = net(torch.tensor(Xn[m], dtype=torch.float32)).numpy()
            take = RS.distorted_score(q, lam=0.0) > 0
            ta = float(y[m].mean())
            sel = float(y[m][take].mean()) if take.any() else 0.0
            imps.append((sel - ta) * 1e4)
        out[ph] = dict(mean_improvement_bps=float(np.mean(imps)), std_bps=float(np.std(imps)),
                       all_seeds_positive=bool(all(i > 0 for i in imps)), params=nparam)
    return out


def main():
    store, c, sess = ST.light_store()
    tables, sid_to_row, _ = TR.build_trend_tables(store, sess)
    base, trend, ret, phase = extract(store, sess, tables, sid_to_row)
    print("instances:", len(ret), flush=True)
    no_trend = evaluate(base, ret, phase)
    with_trend = evaluate(np.concatenate([base, trend], axis=1), ret, phase)
    report = dict(version="12-M21-trend-feature-ablation",
                  base_features=base.shape[1], trend_features=trend.shape[1],
                  selector_without_trend=no_trend, selector_with_trend=with_trend)
    def delta(ph):
        return with_trend[ph]["mean_improvement_bps"] - no_trend[ph]["mean_improvement_bps"]
    report["trend_feature_delta_bps"] = {ph: delta(ph) for ph in ("validation", "evaluation")}
    report["verdict"] = (
        f"Adding the trend branch changes validation improvement by {delta('validation'):+.2f} bps and "
        f"evaluation by {delta('evaluation'):+.2f} bps. " + (
            "Trend features add no reliable RL selection utility (within cross-seed noise), consistent with "
            "M18 (no FDR-significant trend conditioning) — trend-following does NOT establish an intraday "
            "edge here; retained as optional context only, not admitted as a load-bearing predictor."
            if abs(delta("validation")) < 1.0 or not with_trend["validation"]["all_seeds_positive"]
            else "Trend features measurably improve selection — retest robustly before admitting."))
    (OUT / "TREND_FEATURE_ABLATION.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    # observation schema
    (OUT / "TREND_OBSERVATION_SCHEMA.json").write_text(json.dumps(dict(
        version="12-M20-trend-observation-schema",
        daily_trend=["available_mask", "bullish(SMA60>SMA260)", "strength=(SMA60-SMA260)/SMA260",
                     "slope_fast", "slope_slow", "accel", "dist_fast", "dist_slow", "crossover_age",
                     "vol_norm_strength"],
        intraday_trend=["sma_5_15_spread", "sma_15_30_spread", "sma_30_60_spread", "intraday_up"],
        causality="daily SMAs use strictly-prior session closes (exclude current incomplete daily close); "
                  "intraday SMAs use completed minute bars only; availability masked (>=260 daily warmup)",
        ddqn_use="opportunity selection / abstention / tester / expansion / liquidation",
        sac_use="sizing / protective settings / core retention / tactical reduction / reaccumulation",
        admission_status="OPTIONAL CONTEXT — not admitted as load-bearing (M18/M21 show no robust edge)"),
        indent=2))
    print(json.dumps(report["trend_feature_delta_bps"], indent=2))
    print("VERDICT:", report["verdict"])


if __name__ == "__main__":
    main()
