"""V12 L1-M4 — incremental predictive utility of REAL order flow (pilot ticks).

Tests whether real SIP order flow (trailing OFI, microprice deviation) predicts the FORWARD midpoint
return, on the bounded SPY first-hour pilot. This is the genuine L1-M4 question, now on real ticks.
Causal throughout (trailing features, forward labels, as-of joins). Honest: a single-symbol few-session
pilot is NOT a certification — it is a first real-data signal to decide whether a larger backfill is
justified.
"""
import json, sys
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from microstructure.quote_state import QUOTE_DTYPE
from microstructure import order_flow, microprice, price_impact

ROOT = HERE.parent.parent
QDIR = ROOT / "market_data" / "quotes" / "SPY"
RESULTS = ROOT / "results_v12"
DECISION_STEP_NS = 5_000_000_000      # 5s decision cadence
OFI_WINDOW_NS = 30_000_000_000        # trailing 30s OFI
FWD_HORIZON_NS = 30_000_000_000       # forward 30s midpoint return


def load_quotes(path):
    df = pd.read_parquet(path)
    cols = {c.lower(): c for c in df.columns}
    def col(*names):
        for n in names:
            if n in cols:
                return cols[n]
        raise KeyError(f"missing any of {names} in {list(df.columns)}")
    # force true NANOSECONDS (parquet stores datetime64[us]; naive .astype gives microseconds)
    ts = pd.to_datetime(df[col("timestamp", "t")], utc=True).to_numpy().astype("datetime64[ns]").astype("int64")
    q = np.zeros(len(df), dtype=QUOTE_DTYPE)
    q["ts"] = ts
    q["bid_px"] = df[col("bid_price", "bp", "bid_px")].to_numpy(dtype="float64")
    q["ask_px"] = df[col("ask_price", "ap", "ask_px")].to_numpy(dtype="float64")
    q["bid_sz"] = df[col("bid_size", "bs", "bid_sz")].to_numpy(dtype="float64")
    q["ask_sz"] = df[col("ask_size", "as", "ask_sz")].to_numpy(dtype="float64")
    order = np.argsort(q["ts"], kind="stable")
    return q[order]


def session_samples(q):
    from microstructure.quote_state import quote_validity
    v = quote_validity(q)["valid"]
    mid = np.where(v, (q["bid_px"] + q["ask_px"]) / 2.0, np.nan)
    e = order_flow.ofi_events(q)
    ofi = order_flow.rolling_ofi(q["ts"], e, OFI_WINDOW_NS)
    mpdev = microprice.microprice_deviation(q)
    # decision grid
    t0, t1 = q["ts"][0] + OFI_WINDOW_NS, q["ts"][-1] - FWD_HORIZON_NS
    if t1 <= t0:
        return np.array([]), np.array([]), np.array([])
    grid = np.arange(t0, t1, DECISION_STEP_NS)
    idx = np.searchsorted(q["ts"], grid, side="right") - 1          # as-of (causal)
    fwd_idx = np.searchsorted(q["ts"], grid + FWD_HORIZON_NS, side="left")
    ofi_s, mp_s, fret = [], [], []
    for g, i, j in zip(grid, idx, fwd_idx):
        if i < 0 or j >= len(q) or not np.isfinite(mid[i]) or mid[i] <= 0 or not np.isfinite(mid[j]):
            continue
        if not np.isfinite(ofi[i]):
            continue
        ofi_s.append(ofi[i]); mp_s.append(mpdev[i] if np.isfinite(mpdev[i]) else 0.0)
        fret.append(mid[j] / mid[i] - 1.0)
    return np.array(ofi_s), np.array(mp_s), np.array(fret)


def main():
    files = sorted(QDIR.glob("*_0930-1030.parquet"))
    if not files:
        print("no pilot quote files — run l1_pilot.py first"); return
    OFI, MP, FR = [], [], []
    for f in files:
        o, m, r = session_samples(load_quotes(f))
        OFI.append(o); MP.append(m); FR.append(r)
        print(f"{f.name}: {len(r)} samples")
    ofi = np.concatenate(OFI); mp = np.concatenate(MP); fret = np.concatenate(FR)
    n = len(fret)
    # standardize OFI for interpretable beta
    ofi_z = (ofi - ofi.mean()) / (ofi.std() + 1e-12)
    resp = price_impact.conditional_price_response(ofi_z, fret)
    oos = price_impact.oos_predictive_skill(ofi_z, fret)
    # directional sign accuracy: does sign(OFI) predict sign(forward return)?
    m = np.abs(ofi_z) > 0
    sign_acc = float(np.mean(np.sign(ofi_z[m]) == np.sign(fret[m]))) if m.sum() else None
    mpresp = price_impact.conditional_price_response((mp - mp.mean()) / (mp.std() + 1e-12), fret)
    report = dict(
        version="12-L1-M4-predictive-utility", data="REAL SIP SPY first-hour pilot", sessions=len(files),
        samples=n, cadence="5s decisions, 30s trailing OFI, 30s forward midpoint return",
        ofi_forward_return=dict(beta=resp["beta"], r2=resp["r2"], oos_r2=oos.get("oos_r2"),
                                sign_accuracy=sign_acc),
        microprice_dev_forward_return=dict(beta=mpresp["beta"], r2=mpresp["r2"]),
        caveat="single-symbol, few-session PILOT — not a certification; purges/embargo and multi-symbol "
               "out-of-sample required before any economic claim.")
    # honest verdict
    r2 = resp["r2"] or 0.0; oosr2 = oos.get("oos_r2") or 0.0; sa = sign_acc if sign_acc is not None else 0.0
    report["verdict"] = (
        f"OFI shows in-sample R²={r2:.4f}, OOS R²={oosr2:.4f}, sign-accuracy={sa:.3f} vs 30s forward "
        f"midpoint return. " + (
            "Non-trivial short-horizon predictive skill — a larger bounded backfill is justified to test "
            "economic utility (does it survive costs + improve campaign P&L)."
            if (oosr2 > 0.01 and sign_acc and sign_acc > 0.52) else
            "Weak/negligible short-horizon skill on this pilot — does not yet justify a large backfill; "
            "consistent with the minute-bar no-edge gate."))
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "STATISTICAL_TARGET_CONDITIONING.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
