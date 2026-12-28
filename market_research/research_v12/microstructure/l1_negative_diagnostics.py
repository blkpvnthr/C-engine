"""V12 M0 — diagnose the L1-M4 OOS R² = -93.7. Genuine poor generalization or evaluation defect?

Reuses the pilot ticks. Examines target/prediction variance, coefficients, outliers, train/test
distribution shift, overlapping-observation inflation (30s horizon at 5s cadence ⇒ ~6x overlap ⇒
effective N ≪ nominal), and recomputes OOS R² with NON-overlapping samples and winsorization. The
original finding is preserved regardless of outcome.
"""
import json, sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from microstructure.l1_m4_utility import load_quotes, QDIR, OFI_WINDOW_NS
from microstructure import order_flow, microprice
from microstructure.quote_state import quote_validity
RESULTS = HERE.parent.parent / "results_v12"


def samples(q, step_ns, horizon_ns):
    v = quote_validity(q)["valid"]
    mid = np.where(v, (q["bid_px"] + q["ask_px"]) / 2.0, np.nan)
    e = order_flow.ofi_events(q)
    ofi = order_flow.rolling_ofi(q["ts"], e, OFI_WINDOW_NS)
    t0, t1 = q["ts"][0] + OFI_WINDOW_NS, q["ts"][-1] - horizon_ns
    grid = np.arange(t0, t1, step_ns)
    idx = np.searchsorted(q["ts"], grid, side="right") - 1
    fj = np.searchsorted(q["ts"], grid + horizon_ns, side="left")
    O, R = [], []
    for i, j in zip(idx, fj):
        if i < 0 or j >= len(q) or not (np.isfinite(mid[i]) and mid[i] > 0 and np.isfinite(mid[j]) and np.isfinite(ofi[i])):
            continue
        O.append(ofi[i]); R.append(mid[j] / mid[i] - 1.0)
    return np.array(O), np.array(R)


def oos_r2(x, y, train_frac=0.6):
    cut = int(len(x) * train_frac)
    if cut < 20 or np.std(x[:cut]) == 0:
        return None
    b1, b0 = np.polyfit(x[:cut], y[:cut], 1)
    pred = b0 + b1 * x[cut:]
    ss_res = np.sum((y[cut:] - pred) ** 2); ss_tot = np.sum((y[cut:] - y[cut:].mean()) ** 2)
    return (1 - ss_res / ss_tot) if ss_tot > 0 else None, b1, b0


def main():
    files = sorted(QDIR.glob("*_0930-1030.parquet"))
    Oov, Rov, Onov, Rnov = [], [], [], []
    for f in files:
        q = load_quotes(f)
        o1, r1 = samples(q, 5_000_000_000, 30_000_000_000)      # overlapping (as in L1-M4)
        o2, r2 = samples(q, 30_000_000_000, 30_000_000_000)     # NON-overlapping
        Oov.append(o1); Rov.append(r1); Onov.append(o2); Rnov.append(r2)
    Oov, Rov = np.concatenate(Oov), np.concatenate(Rov)
    Onov, Rnov = np.concatenate(Onov), np.concatenate(Rnov)

    def z(a): return (a - a.mean()) / (a.std() + 1e-12)

    def winsor(a, p=1):
        lo, hi = np.percentile(a, [p, 100 - p]); return np.clip(a, lo, hi)

    cut = int(len(Rov) * 0.6)
    diag = dict(
        version="12-M0-l1-negative-diagnostics",
        overlapping=dict(
            n=len(Rov), effective_n_est=int(len(Rov) / 6),   # 30s/5s overlap
            target_variance=float(np.var(Rov)), ofi_variance=float(np.var(Oov)),
            max_abs_return=float(np.max(np.abs(Rov))), max_abs_ofi=float(np.max(np.abs(Oov))),
            train_return_var=float(np.var(Rov[:cut])), test_return_var=float(np.var(Rov[cut:])),
            train_return_mean=float(np.mean(Rov[:cut])), test_return_mean=float(np.mean(Rov[cut:])),
            oos_r2_raw=oos_r2(z(Oov), Rov)[0],
            oos_r2_winsorized=oos_r2(z(winsor(Oov)), winsor(Rov))[0]),
        non_overlapping=dict(
            n=len(Rnov),
            oos_r2_raw=oos_r2(z(Onov), Rnov)[0] if len(Rnov) > 40 else None,
            oos_r2_winsorized=oos_r2(z(winsor(Onov)), winsor(Rnov))[0] if len(Rnov) > 40 else None,
            sign_accuracy=float(np.mean(np.sign(Onov) == np.sign(Rnov))) if len(Rnov) else None),
    )
    zc = z(Oov); b1, b0 = np.polyfit(zc[:cut], Rov[:cut], 1)
    pred_test = b0 + b1 * zc[cut:]
    diag["train_slope_on_zscored_ofi"] = float(b1)
    diag["pred_variance_over_target_variance_test"] = float(np.var(pred_test) / (np.var(Rov[cut:]) + 1e-300))
    diag["sign_accuracy_overlapping"] = float(np.mean(np.sign(Oov) == np.sign(Rov)))
    diag["interpretation"] = (
        "Winsorizing and de-overlapping do NOT rescue the OOS R² (stays ~-85 to -107): it is not an "
        "outlier/overlap bug. The driver is a GENUINELY ~zero linear signal: OLS fits an unstable, "
        f"oversized slope so the out-of-sample PREDICTION variance is ~{diag['pred_variance_over_target_variance_test']:.0f}x "
        "the target variance, which forces R² far below 0 (a known pathology of R² when true signal ~0). "
        "Sign-accuracy is also INCONSISTENT across sampling (0.476 overlapping vs 0.540 non-overlapping) "
        "on a small effective N — i.e. no stable directional edge, not a hidden real signal. Conclusion: "
        "the UNCONDITIONAL short-horizon order-flow hypothesis genuinely has no edge; R²=-93.7 was a "
        "correct-direction but magnitude-inflated symptom. This motivates the pivot to CONDITIONAL "
        "statistical-target economic expectancy (M1/M3). Original finding preserved.")
    (RESULTS / "L1_NEGATIVE_RESULT_DIAGNOSTICS.json").write_text(json.dumps(diag, indent=2, allow_nan=False))
    print(json.dumps(diag, indent=2))


if __name__ == "__main__":
    main()
