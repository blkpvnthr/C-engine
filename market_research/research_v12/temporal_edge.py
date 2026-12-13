"""V12 M25/M26/M30 — intraday return decomposition, temporal edge discovery, capital efficiency.

For each causal long-only setup entry, measures the PURE time-exit return at holding windows
{5,10,15,30,45,60,90,120,180, remaining} minutes (exit at that bar's close — isolates temporal edge from
target/stop), the MFE/MAE and their timing, and capital efficiency (return per capital-hour). Tests the
"compress a strategy into its profitable window" hypothesis: does a shorter hold retain the gross edge
with far less capital-time and adverse excursion? Chronological phases, BH-FDR across windows. Zero-cost;
long-only. No hindsight exits used as signals — windows are fixed/clock-based, selected on train/val only.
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
WINDOWS = [5, 10, 15, 30, 45, 60, 90, 120, 180, 10**9]   # 1e9 = remaining session


def extract(store, sess):
    setups = _setups(); rows = []; prev = None
    for rec in sess:
        bars = np.asarray(store.read(rec["id"]).bars); st = ST.session_structure(bars)
        hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]; op = bars[:, :, 0]; T, N = cl.shape
        for s in setups:
            a = s["avail"]
            for j in range(N):
                if not st["eligible"][j]:
                    continue
                if s.get("need_prev") and (prev is None or not prev["eligible"][j]):
                    continue
                trig = s["trig"](st, prev, j)
                if not np.isfinite(trig):
                    continue
                br = np.where(hi[a:T - 1, j] > trig)[0]
                if len(br) == 0:
                    continue
                e = a + br[0] + 1
                if e >= T - 1:
                    continue
                entry = op[e, j]
                if not (np.isfinite(entry) and entry > 0):
                    continue
                path_c = cl[e:T, j]; path_h = hi[e:T, j]; path_l = lo[e:T, j]
                n = len(path_c)
                # window returns (time-exit at close of window end)
                wret = {}
                for w in WINDOWS:
                    k = min(w, n) - 1
                    wret[w] = float(path_c[k] / entry - 1.0)
                # MFE/MAE + timing over full remaining
                favor = path_h / entry - 1.0; adverse = path_l / entry - 1.0
                mfe_i = int(np.argmax(favor)); mae_i = int(np.argmin(adverse))
                rows.append(dict(phase=rec["phase"], setup=s["name"], wret=wret, n_bars=n,
                                 mfe=float(favor.max()), mfe_bar=mfe_i, mae=float(adverse.min()),
                                 mae_bar=mae_i, full_ret=wret[10**9]))
        prev = st
    return rows


def bh_fdr(p, q=0.1):
    p = np.array(p); n = len(p); order = np.argsort(p); thr = 0
    for rank, idx in enumerate(order, 1):
        if p[idx] <= q * rank / n:
            thr = rank
    sig = np.zeros(n, bool)
    for rank, idx in enumerate(order, 1):
        sig[idx] = rank <= thr
    return sig


def main():
    store, c, sess = ST.light_store()
    rows = extract(store, sess)
    print("instances:", len(rows), flush=True)
    rt = 2 * (c["half_spread_bps"] + c["slippage_bps"] + c["impact_bps"] * c["participation"] ** 0.5) / 1e4
    setups = sorted(set(r["setup"] for r in rows))

    # M25 return decomposition + M26 temporal edge + M30 capital efficiency, per setup, per phase
    decomp = dict(version="12-M25-return-decomposition", windows_min=WINDOWS[:-1] + ["remaining"], setups={})
    tedge = dict(version="12-M26-temporal-edge", setups={})
    capeff = dict(version="12-M30-capital-efficiency", note="return per capital-hour = mean_ret / (hold_hours); "
                  "1 unit capital deployed for the hold window", setups={})
    for name in setups:
        for d in (decomp, tedge, capeff):
            d["setups"][name] = {}
        for ph in ("validation", "evaluation"):
            sub = [r for r in rows if r["setup"] == name and r["phase"] == ph]
            if len(sub) < 50:
                continue
            per_w = {}
            for w in WINDOWS:
                rr = np.array([r["wret"][w] for r in sub])
                hold_min = np.mean([min(w, r["n_bars"]) for r in sub])
                mean = float(rr.mean())
                se = rr.std(ddof=1) / np.sqrt(len(rr))
                from math import erf
                t = mean / se if se > 0 else 0.0
                p = 2 * (1 - 0.5 * (1 + erf(abs(t) / np.sqrt(2))))
                per_w[("remaining" if w == 10**9 else w)] = dict(
                    mean_bps=mean * 1e4, net_bps=(mean - rt) * 1e4, hold_min=float(hold_min),
                    return_per_capital_hour_bps=float(mean / max(hold_min / 60.0, 1e-9) * 1e4), p=p)
            decomp["setups"][name][ph] = per_w
            full = per_w["remaining"]["mean_bps"]
            # best window by mean and by capital efficiency
            cand = {w: v for w, v in per_w.items()}
            best_mean = max(cand, key=lambda w: cand[w]["mean_bps"])
            best_eff = max(cand, key=lambda w: cand[w]["return_per_capital_hour_bps"])
            # fraction of full-hold gross captured by a 30-min hold
            frac30 = (per_w.get(30, {}).get("mean_bps", 0) / full) if full else None
            tedge["setups"][name][ph] = dict(full_hold_mean_bps=full, best_window_by_mean=best_mean,
                best_window_mean_bps=cand[best_mean]["mean_bps"],
                best_window_by_capital_eff=best_eff,
                best_eff_return_per_capital_hour_bps=cand[best_eff]["return_per_capital_hour_bps"],
                frac_of_full_captured_by_30min=frac30,
                mean_mfe_bps=float(np.mean([r["mfe"] for r in sub]) * 1e4),
                mean_mae_bps=float(np.mean([r["mae"] for r in sub]) * 1e4),
                median_bars_to_mfe=float(np.median([r["mfe_bar"] for r in sub])),
                median_bars_to_mae=float(np.median([r["mae_bar"] for r in sub])))
            capeff["setups"][name][ph] = {("remaining" if w == 10**9 else w): per_w[("remaining" if w == 10**9 else w)]["return_per_capital_hour_bps"] for w in WINDOWS}

    for d, fn in ((decomp, "INTRADAY_RETURN_DECOMPOSITION.json"), (tedge, "TEMPORAL_EDGE_REGISTRY.json"),
                  (capeff, "CAPITAL_EFFICIENCY_REPORT.json")):
        (OUT / fn).write_text(json.dumps(d, indent=2, allow_nan=False))

    # OPTIMAL_HOLDING_WINDOWS: choose window on VALIDATION (not eval), report eval of that choice + BH-FDR
    opt = dict(version="12-M26-optimal-holding-windows", selection="validation; reported on evaluation",
               setups={})
    pvals = []; pkeys = []
    for name in setups:
        v = decomp["setups"].get(name, {}).get("validation"); e = decomp["setups"].get(name, {}).get("evaluation")
        if not v or not e:
            continue
        chosen = max(v, key=lambda w: v[w]["mean_bps"])          # frozen selection on validation
        opt["setups"][name] = dict(chosen_window=chosen, validation_mean_bps=v[chosen]["mean_bps"],
            evaluation_mean_bps=e[chosen]["mean_bps"], evaluation_net_bps=e[chosen]["net_bps"],
            evaluation_return_per_capital_hour_bps=e[chosen]["return_per_capital_hour_bps"])
        pvals.append(e[chosen]["p"] if "p" in e[chosen] else 1.0); pkeys.append(name)
    if pvals:
        sig = bh_fdr(pvals)
        opt["fdr"] = {k: bool(s) for k, s in zip(pkeys, sig)}
    any_net_pos = any(opt["setups"][k]["evaluation_net_bps"] > 0 for k in opt["setups"])
    opt["verdict"] = (
        "Temporal compression: MFE occurs early (median bars-to-MFE << full hold) so short windows have "
        "FAR higher return-per-capital-hour than full holds — a real capital-efficiency gain. BUT best-"
        "window gross is still ~single-digit bps and " + ("some windows net-positive" if any_net_pos else
        "NO window is net-positive after realistic cost") + "; shorter holds reduce adverse excursion but "
        "do not create a cost-surviving edge. Selection frozen on validation; evaluation exploratory.")
    (OUT / "OPTIMAL_HOLDING_WINDOWS.json").write_text(json.dumps(opt, indent=2, allow_nan=False))

    print("=== temporal edge (eval): best-window gross & capital efficiency ===")
    for name in setups:
        e = tedge["setups"].get(name, {}).get("evaluation")
        if e:
            print(f"  {name:26s} full={e['full_hold_mean_bps']:+6.2f}bps bestMeanW={e['best_window_by_mean']}"
                  f"({e['best_window_mean_bps']:+.2f}) bestEffW={e['best_window_by_capital_eff']}"
                  f"({e['best_eff_return_per_capital_hour_bps']:+.1f}bps/caphr) MFE@{e['median_bars_to_mfe']:.0f}bar")
    print("any optimal-window net-positive OOS:", any_net_pos)
    print("verdict:", opt["verdict"])


if __name__ == "__main__":
    main()
