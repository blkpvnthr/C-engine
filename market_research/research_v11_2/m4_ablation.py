"""§6 — M4 equity-aware optimizer ablation: identical policy, WITH vs WITHOUT PEAO, per account size.

Runs the frozen baseline policy through the same sessions twice — once with the tightening-only PEAO
equity-aware optimizer at the VecEnv seam and once without — for each established account size, and
reports the per-account metric deltas. This distinguishes PEAO implementation correctness (already
unit-tested) from demonstrated strategy improvement (measured here). Uses the fast fp32-mps mode, which
§2 showed matches the authoritative fp64-cpu mode on discrete actions.
"""
import argparse, itertools, json, os, sys
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from diagnose import load
from vecenv import VecEnv
from policy import BatchedPolicy
from peao_optimizer import PeaoEquityOptimizer

ACCOUNTS = [500, 821, 1000, 2500, 5000, 10000, 25000, 100000]


def compound(store, c, configs, sessions, policy, optimizer):
    equities = [float(a) for a, _, _ in configs]; peaks = equities.copy()
    daily = [[] for _ in configs]; fees = [0.0] * len(configs); turn = [0.0] * len(configs)
    maxdd = [0.0] * len(configs); fills = [0] * len(configs)
    for sid in sessions:
        local = [(equities[i], configs[i][1], configs[i][2]) for i in range(len(configs))]
        venv = VecEnv(store.episode(sid), c, local, peaks=peaks)
        opt = optimizer(configs) if optimizer else None
        rows, _, _ = venv.run(policy, atlas=True, optimizer=opt)
        for i, r in enumerate(rows):
            daily[i].append(r["net_return"]); equities[i] = r["final_equity"]; peaks[i] = r["peak"]
            fees[i] += r["fees"]; maxdd[i] = max(maxdd[i], r["max_drawdown"]); fills[i] += r["fills"]
    out = []
    for i, (a, k, f) in enumerate(configs):
        d = np.array(daily[i])
        out.append(dict(account=a, final_equity=equities[i], cumulative_return=equities[i] / a - 1,
                        mean_daily=float(d.mean()) if len(d) else 0.0, total_fees=fees[i],
                        fills=fills[i], max_drawdown=maxdd[i]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--sessions", type=int, nargs="+", default=[335, 336, 337, 338, 339, 587, 588])
    args = ap.parse_args()
    if not torch.backends.mps.is_available():
        raise RuntimeError("MPS required")
    torch.set_num_threads(1)
    root = HERE.parent; source = args.source.resolve(); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    api, store, c, q, actor, n = load(root, source, "mps")
    configs = [(a, 1, True) for a in ACCOUNTS]   # equity-sensitive case: cost x1, fractional
    pol = BatchedPolicy(q, actor, backend="fp32-mps", pin=True)

    without = compound(store, c, configs, args.sessions, pol, optimizer=None)
    polp = BatchedPolicy(q, actor, backend="fp32-mps", pin=True)
    withp = compound(store, c, configs, args.sessions, polp, optimizer=lambda cfgs: PeaoEquityOptimizer(cfgs))

    rows = []
    for i, a in enumerate(ACCOUNTS):
        wo, wp = without[i], withp[i]
        rows.append(dict(account=a,
                         net_return_without=wo["cumulative_return"], net_return_with=wp["cumulative_return"],
                         delta_return=wp["cumulative_return"] - wo["cumulative_return"],
                         fees_without=wo["total_fees"], fees_with=wp["total_fees"],
                         fills_without=wo["fills"], fills_with=wp["fills"],
                         maxdd_without=wo["max_drawdown"], maxdd_with=wp["max_drawdown"]))
    report = dict(version="11.2-S6-m4-ablation", sessions=args.sessions, accounts=ACCOUNTS,
                  note="Identical frozen policy; PEAO is a tightening-only equity-aware constraint. "
                       "Correctness is unit-tested; this measures demonstrated contribution per account.",
                  rows=rows,
                  mean_delta_return=float(np.mean([r["delta_return"] for r in rows])),
                  small_accounts_delta=float(np.mean([r["delta_return"] for r in rows if r["account"] <= 1000])),
                  large_accounts_delta=float(np.mean([r["delta_return"] for r in rows if r["account"] >= 25000])))
    (out / "m4_ablation_report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    for r in rows:
        print(f"  acct ${r['account']:>7}: without={r['net_return_without']*100:6.2f}%  "
              f"with_PEAO={r['net_return_with']*100:6.2f}%  Δ={r['delta_return']*100:+.3f}%  "
              f"fills {r['fills_without']}->{r['fills_with']}", flush=True)
    print("mean Δreturn:", report["mean_delta_return"], "| small:", report["small_accounts_delta"],
          "| large:", report["large_accounts_delta"])
    print("Wrote", out / "m4_ablation_report.json")


if __name__ == "__main__":
    main()
