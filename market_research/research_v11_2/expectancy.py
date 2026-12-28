"""§4 — strategy-expectancy diagnostic: passive/simple benchmarks + gross-vs-cost decomposition.

The zero-cost evaluation (M2) was negative/flat, so the weak performance is NOT merely a cost problem.
This script quantifies that by:
  1. computing deterministic passive/simple benchmarks on the SAME sessions (cash, equal-weight
     intraday, buy-and-hold SPY proxy, previous-close momentum) with gross and net variants using the
     control cost model — isolating gross expectancy from transaction-cost drag; and
  2. (when the full-eval economic_registry exists) comparing the RL policy's net/gross daily expectancy
     against those benchmarks.

It does not load the checkpoint (benchmarks are model-free), so it can run alongside the full eval.
Finding categories (weak signal / reward / timing / exposure / regime) are reported from the evidence,
honestly — no positive edge is asserted that the data does not support.
"""
import argparse, json, sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evaluate import bind, read


def light_store(root, source):
    """Configure the V11.1 Store from the source WITHOUT loading the 1.9 GB checkpoint."""
    api = bind(root)
    Store = api[0]
    manifest = read(source / "manifest.json"); c = manifest["config"]
    sessions = read(source / "sessions.json")
    store = Store(root, c, source); store.sessions = sessions
    store.symbols = manifest["symbols"]; store.fingerprint = manifest["fingerprint"]
    return store, c, sessions


def round_trip_cost_frac(c, participation):
    """Approximate round-trip cost as a return fraction under the control cost model."""
    impact = c["impact_bps"] * np.sqrt(participation)
    one_way = (c["half_spread_bps"] + c["slippage_bps"] + impact + c["commission_bps"]) / 1e4
    return 2 * one_way


def session_benchmarks(s, c):
    """Gross daily returns for deterministic benchmarks on one session (buy at first tradable open,
    liquidate at session close). Returns dict name -> gross_return."""
    bars = np.asarray(s.bars)
    present = np.asarray(s.present)
    T, N, _ = bars.shape
    # first tradable minute (>=5) and the close
    openrow = None
    for t in range(5, T - 1):
        if present[t].any():
            openrow = t; break
    if openrow is None:
        return {"cash": 0.0, "equal_weight": 0.0, "buy_hold_spy": 0.0, "momentum_prevclose": 0.0}
    op = bars[openrow, :, 0]                       # open at entry minute
    cl = bars[T - 1, :, 3]                         # session close
    tradable = present[openrow] & np.isfinite(op) & (op > 0) & np.isfinite(cl) & (cl > 0)
    ret = np.where(tradable, cl / np.where(op > 0, op, 1) - 1, 0.0)
    out = {"cash": 0.0}
    out["equal_weight"] = float(ret[tradable].mean()) if tradable.any() else 0.0
    # SPY proxy
    spy = [i for i, sym in enumerate(s.symbols) if sym == "SPY"]
    out["buy_hold_spy"] = float(ret[spy[0]]) if spy and tradable[spy[0]] else out["equal_weight"]
    # simple momentum: hold names whose entry open > previous close (bars[openrow-1,:,3])
    prev = bars[openrow - 1, :, 3]
    up = tradable & np.isfinite(prev) & (prev > 0) & (op > prev)
    out["momentum_prevclose"] = float(ret[up].mean()) if up.any() else 0.0
    return out


def summarize(daily):
    d = np.asarray(daily, dtype="float64")
    if len(d) == 0:
        return dict(n=0)
    mean = float(d.mean()); sd = float(d.std(ddof=1)) if len(d) > 1 else 0.0
    return dict(n=len(d), mean_daily=mean, cumulative=float(np.prod(1 + d) - 1),
                daily_sharpe_annualized=float(np.sqrt(252) * mean / sd) if sd > 0 else None,
                win_rate=float((d > 0).mean()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--phases", nargs="+", default=["validation", "evaluation"])
    ap.add_argument("--rl-registry", type=Path, default=None,
                    help="full_eval economic_registry.json to compare the RL policy (optional)")
    ap.add_argument("--max-sessions", type=int, default=0)
    args = ap.parse_args()
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    store, c, sessions = light_store(root, source)
    rt_cost = round_trip_cost_frac(c, c["participation"])

    series = {}  # name -> {phase -> [daily gross]}
    for phase in args.phases:
        ids = [s["id"] for s in sessions if s["phase"] == phase]
        if args.max_sessions:
            ids = ids[:args.max_sessions]
        for sid in ids:
            s = store.read(sid)
            s = SimpleNamespace(bars=s.bars, present=s.present, symbols=store.symbols, t=s.t)
            b = session_benchmarks(s, c)
            for name, g in b.items():
                series.setdefault(name, {}).setdefault(phase, []).append(g)

    report = dict(version="11.2-S4-expectancy", cost_model={k: c[k] for k in
                  ("half_spread_bps", "slippage_bps", "impact_bps", "commission_bps", "participation")},
                  round_trip_cost_frac=rt_cost, benchmarks={})
    for name, byphase in series.items():
        allg = [g for ph in args.phases for g in byphase.get(ph, [])]
        gross = summarize(allg)
        # net applies one round-trip cost per session except cash
        net_daily = [g - (0.0 if name == "cash" else rt_cost) for g in allg]
        net = summarize(net_daily)
        report["benchmarks"][name] = dict(gross=gross, net=net,
                                          per_phase_gross={ph: summarize(byphase.get(ph, [])) for ph in args.phases})

    # optional RL comparison
    if args.rl_registry and Path(args.rl_registry).exists():
        rl = read(Path(args.rl_registry))
        # economic_registry rows carry mean_daily_return and cumulative_return per (phase,account,cost,frac)
        rl_summary = {}
        for r in rl:
            key = f"{r['phase']}_a{r['account']}_c{r['cost']}_f{int(bool(r['fractional']))}"
            rl_summary[key] = dict(mean_daily=r.get("mean_daily_return"),
                                   cumulative=r.get("cumulative_return"), sessions=r.get("sessions"))
        report["rl_policy"] = rl_summary
        # headline: RL mean daily net across configs vs equal-weight net
        rl_means = [r["mean_daily_return"] for r in rl if r.get("mean_daily_return") is not None]
        report["rl_mean_daily_net_across_configs"] = float(np.mean(rl_means)) if rl_means else None

    # honest diagnosis from the evidence
    ew = report["benchmarks"]["equal_weight"]
    report["diagnosis"] = dict(
        equal_weight_gross_mean_daily=ew["gross"]["mean_daily"],
        equal_weight_net_mean_daily=ew["net"]["mean_daily"],
        transaction_cost_drag_per_session=rt_cost,
        note=("If even gross benchmark/RL expectancy is ~0 or negative, the limitation is a weak "
              "predictive signal / reward-objective problem, not primarily transaction costs. Cost drag "
              "is reported separately; increasing parameter count does not fix a weak learning objective."))
    (out / "expectancy_report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps({"round_trip_cost_frac": rt_cost,
                      "benchmarks_net_mean_daily": {k: v["net"]["mean_daily"] for k, v in report["benchmarks"].items()},
                      "benchmarks_gross_mean_daily": {k: v["gross"]["mean_daily"] for k, v in report["benchmarks"].items()}},
                     indent=2))
    print("Wrote", out / "expectancy_report.json")


if __name__ == "__main__":
    main()
