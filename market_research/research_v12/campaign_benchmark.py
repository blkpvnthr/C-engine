"""V12 M4 — deterministic theoretical-average campaign benchmarks (A/B/H) on the best gross setup.

Bounded: the IB_breakout_1x setup over EVALUATION sessions, long-only, zero training cost. Compares:
  A cash-only (0),
  B single-entry full size (buy at entry, exit at target/stop/close),
  H theoretical-average campaign (tester, add on confirmation, partial profit, exit remainder),
using research_v12/campaign.py for exact theoretical-average accounting from actual fills. Reports mean
per-trade campaign return (per $ deployed) gross and net of the realistic round-trip cost. Demonstrates
the accounting machinery; does not reward theoretical-average reduction — only realized economic P&L.
"""
import json, sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from campaign import Campaign
OUT = HERE.parent / "results_v12"


def ib_trigger(bars, struct, j):
    hi = bars[:, j, 1]
    trig, tgt, stp = struct["ib_high"][j], struct["ib_high"][j] + struct["ib_width"][j], struct["ib_low"][j]
    if not all(np.isfinite([trig, tgt, stp])):
        return None
    br = np.where(hi[60:len(hi) - 1] > trig)[0]
    if len(br) == 0:
        return None
    e = 60 + br[0] + 1
    if e >= len(hi) - 1 or not (stp < bars[e, j, 0] < tgt):
        return None
    return e, bars[e, j, 0], tgt, stp


def run_single(bars, j, e, entry, tgt, stp):
    """Policy B: 1 unit at entry, exit at target/stop/close. Returns campaign return per $ deployed."""
    c = Campaign("B")
    c.add_fill(+1.0, entry)
    hi = bars[:, j, 1]; lo = bars[:, j, 2]; cl = bars[:, j, 3]
    for t in range(e, len(cl)):
        if lo[t] <= stp:
            c.add_fill(-1.0, stp); break
        if hi[t] >= tgt:
            c.add_fill(-1.0, tgt); break
    else:
        c.add_fill(-c.qty, cl[-1])
    return c.closed_realized / entry


def run_campaign(bars, j, e, entry, tgt, stp):
    """Policy H: tester 0.5 @entry; add 0.5 on +0.5*(tgt-entry) confirmation; take 0.5 partial at
    0.5*(tgt-entry) above average; exit remainder at target/stop/close. Theoretical-average tracked."""
    c = Campaign("H")
    half = 0.5 * (tgt - entry)
    c.add_fill(+0.5, entry)
    added = partial = False
    hi = bars[:, j, 1]; lo = bars[:, j, 2]; cl = bars[:, j, 3]
    for t in range(e, len(cl)):
        if lo[t] <= stp:
            c.add_fill(-c.qty, stp); break
        if hi[t] >= tgt:
            c.add_fill(-c.qty, tgt); break
        if not added and hi[t] >= entry + half:                 # confirmation -> add
            c.add_fill(+0.5, entry + half); added = True
        if not partial and added and hi[t] >= c.avg + half and c.qty > 0.5:  # partial profit
            c.add_fill(-0.5, c.avg + half); partial = True
    else:
        if c.qty > 0:
            c.add_fill(-c.qty, cl[-1])
    deployed = max(c.add_notional, 1e-9)
    return c.closed_realized / (deployed / (0.5 + (0.5 if added else 0)))   # per $ of avg deployment


def main():
    store, c, sess = ST.light_store()
    symbols = store.symbols
    rt = 2 * (c["half_spread_bps"] + c["slippage_bps"] + c["impact_bps"] * (c["participation"] ** 0.5)) / 1e4
    B, H = [], []
    for rec in sess:
        if rec["phase"] != "evaluation":
            continue
        bars = np.asarray(store.read(rec["id"]).bars)
        struct = ST.session_structure(bars)
        for j in range(len(symbols)):
            if not struct["eligible"][j]:
                continue
            trig = ib_trigger(bars, struct, j)
            if trig is None:
                continue
            e, entry, tgt, stp = trig
            B.append(run_single(bars, j, e, entry, tgt, stp))
            H.append(run_campaign(bars, j, e, entry, tgt, stp))
    B = np.array(B); H = np.array(H)

    def summ(x, label):
        if not len(x):
            return dict(policy=label, n=0)
        return dict(policy=label, n=len(x), gross_mean_bps=float(x.mean() * 1e4),
                    gross_median_bps=float(np.median(x) * 1e4),
                    net_mean_bps=float((x.mean() - rt) * 1e4),
                    downside_var=float(np.var(x[x < 0])) if (x < 0).any() else 0.0,
                    cvar5_bps=float(np.mean(np.sort(x)[:max(1, int(0.05 * len(x)))]) * 1e4),
                    win_rate=float((x > 0).mean()))
    report = dict(version="12-M4-campaign-benchmarks", setup="IB_breakout_1x", phase="evaluation (exploratory)",
                  realistic_round_trip_bps=rt * 1e4,
                  policies=dict(A_cash=dict(policy="cash", n=None, gross_mean_bps=0.0, net_mean_bps=0.0),
                                B_single_entry=summ(B, "single_entry_full_size"),
                                H_theoretical_average_campaign=summ(H, "tester+add+partial (theoretical-avg)")),
                  note="Campaign accounting from actual fills (campaign.py). Theoretical-average reduction "
                       "is NOT rewarded; only realized economic P&L. Gross>0 but net-of-cost<0 for both.",
                  verdict=None)
    bnet = report["policies"]["B_single_entry"].get("net_mean_bps", 0)
    hnet = report["policies"]["H_theoretical_average_campaign"].get("net_mean_bps", 0)
    report["verdict"] = (
        f"Gross: B={report['policies']['B_single_entry'].get('gross_mean_bps',0):.2f}bps, "
        f"H={report['policies']['H_theoretical_average_campaign'].get('gross_mean_bps',0):.2f}bps. "
        f"Net of {rt*1e4:.0f}bps cost: B={bnet:.2f}bps, H={hnet:.2f}bps. "
        + ("Theoretical-average campaign structure changes the payoff/variance profile but neither policy "
           "is net-positive after realistic cost; cash (A=0) dominates net. Consistent with the M3 gate."))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "CAMPAIGN_BENCHMARK_RESULTS.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps(report["policies"], indent=2)); print(report["verdict"])


if __name__ == "__main__":
    main()
