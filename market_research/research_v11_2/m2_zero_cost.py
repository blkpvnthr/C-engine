"""M2 — zero-cost long-only evaluation mode (experimental UPPER BOUND, not a performance estimate).

Three evaluation modes share one dataset, one temporal split, one initial equity and the same frozen
policy; they differ only in the transaction-cost assumptions applied by the integer ledger:

  realistic : the V11.1 control costs (half_spread 2bps, slippage 3bps, impact 10bps, commission 0bps).
  zero_cost : all four cost components set to zero. Explicitly an upper bound on achievable gross
              performance, NOT a realistic trading estimate. Structural constraints (participation,
              min_order_dollars, max_weight, max_exposure, drawdown_limit, execution delay) are kept
              identical so the only difference is cost.

Gross (zero_cost) and net (realistic) are reported separately. Costs are NOT removed from the
authoritative control configuration; this is a labelled parallel experiment that reuses the certified
stabilized batched architecture (vecenv + policy) and never overwrites the realistic results.
"""
import argparse, json, os, sys, time
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from diagnose import load
from vecenv import VecEnv
from policy import BatchedPolicy


def zero_cost_config(c):
    z = dict(c)
    z["half_spread_bps"] = 0.0
    z["slippage_bps"] = 0.0
    z["impact_bps"] = 0.0
    z["commission_bps"] = 0.0
    return z


def compound(store, cfg, configs, sessions, policy):
    """Compound equity session-to-session per config (mirrors evaluate.main carry of equity/peak)."""
    equities = [float(a) for a, _, _ in configs]
    peaks = equities.copy()
    daily = [[] for _ in configs]
    fees = [0.0] * len(configs)
    turnover = [0.0] * len(configs)
    maxdd = [0.0] * len(configs)
    for sid in sessions:
        session = store.episode(sid)
        local = [(equities[i], configs[i][1], configs[i][2]) for i in range(len(configs))]
        venv = VecEnv(session, cfg, local, peaks=peaks)
        rows, _, _ = venv.run(policy, atlas=True)
        for i, r in enumerate(rows):
            daily[i].append(r["net_return"])
            equities[i] = r["final_equity"]
            peaks[i] = r["peak"]
            fees[i] += r["fees"]
            maxdd[i] = max(maxdd[i], r["max_drawdown"])
    out = []
    for i, (a, k, f) in enumerate(configs):
        d = np.array(daily[i])
        out.append(dict(account=a, cost=k, fractional=f, initial=float(a),
                        final_equity=equities[i], cumulative_return=equities[i] / a - 1,
                        mean_daily_return=float(d.mean()) if len(d) else 0.0,
                        sessions=len(d), total_fees=fees[i], max_drawdown=maxdd[i]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--sessions", type=int, nargs="+",
                    default=[335, 336, 337, 338, 339, 340, 587, 588, 589, 590])
    args = ap.parse_args()
    if not torch.backends.mps.is_available() or os.getenv("PYTORCH_ENABLE_MPS_FALLBACK") == "1":
        raise RuntimeError("MPS required without silent fallback")
    torch.set_num_threads(1)
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    api, store, c, q, actor, n = load(root, source, "mps")
    import itertools
    configs = list(itertools.product(c["eval_accounts"], c["cost_multipliers"], c["eval_fractional"]))

    modes = {"realistic": c, "zero_cost": zero_cost_config(c)}
    results = {}
    for name, cfg in modes.items():
        t0 = time.perf_counter()
        pol = BatchedPolicy(q, actor, backend="fp32-mps", pin=True)
        results[name] = compound(store, cfg, configs, args.sessions, pol)
        print(f"{name}: {time.perf_counter()-t0:.1f}s", flush=True)

    # gross vs net drag per config
    drag = []
    rmap = {(r["account"], r["cost"], r["fractional"]): r for r in results["realistic"]}
    zmap = {(r["account"], r["cost"], r["fractional"]): r for r in results["zero_cost"]}
    for key in rmap:
        net = rmap[key]["cumulative_return"]; gross = zmap[key]["cumulative_return"]
        drag.append(dict(config=list(key), gross_return=gross, net_return=net,
                         cost_drag=gross - net, total_fees_realistic=rmap[key]["total_fees"]))
    report = dict(
        version="11.2-M2-zero-cost",
        label="zero_cost is an EXPERIMENTAL UPPER BOUND, not a realistic performance estimate",
        sessions=args.sessions, n_configs=len(configs),
        cost_assumptions=dict(realistic={k: c[k] for k in ("half_spread_bps", "slippage_bps", "impact_bps", "commission_bps")},
                              zero_cost={k: 0.0 for k in ("half_spread_bps", "slippage_bps", "impact_bps", "commission_bps")}),
        results=results, gross_vs_net=drag,
        mean_cost_drag=float(np.mean([d["cost_drag"] for d in drag])))
    (out / "m2_zero_cost_report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print("mean cost drag (gross-net cumulative return):", report["mean_cost_drag"], flush=True)
    print("Wrote", out / "m2_zero_cost_report.json", flush=True)


if __name__ == "__main__":
    main()
