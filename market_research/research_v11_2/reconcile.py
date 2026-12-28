"""§2 — numerical certification reconciliation.

Explains the four reported figures by pinning each to its (mode, baseline, sample) and then measures
the one question that actually gates the full evaluation: does the fast fp32-mps production mode diverge
in DISCRETE ACTIONS from the authoritative, batch-invariant fp64-cpu reference over full trajectories?

  Figure                          Mode (candidate)        Baseline                          Sample
  CERT-3 agreement 100%           fp32-mps batched +pin   fp32-mps scalar(B=1) +pin         1 sess (336) x 8 cfg
  overall agreement 97.96%        fp32-mps batched +pin   LEGACY: V11.1 float ledger +      10 sess x 44 cfg
                                                          evaluate.Policy scalar (no pin)
  scalar fallback 1.99%           fp32-mps batched +pin   (n/a — internal pin rate)         10 sess x 44 cfg (76/3827 calls)
  max rel legacy Δ 0.277%         fp32-mps batched        LEGACY float scalar               10 sess x 44 cfg (on a $1M acct)

The 100% vs 97.96% gap is a DIFFERENT-BASELINE gap, not a hidden regression: CERT-3 compares the fast
mode against ITSELF at batch 1 (so pinning makes it batch-invariant → 100%), whereas 97.96% compares the
fast integer-ledger mode against the LEGACY float-ledger scalar path (different ledger representation and
no pinning), over 44x more trajectories. Neither establishes fp32-mps == the exact reference.

This script measures that directly: fp32-mps(+pin) batched vs fp64-cpu (CERT-1/2 certified exact,
Δ=0.0) across full sessions and all 44 configs. The authoritative certified mode is fp64-cpu; its
discrete divergence from scalar is zero by construction. Any fp32-mps divergence is a property of the
fast path and is reported, never suppressed.
"""
import argparse, itertools, json, os, sys, time
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from diagnose import load
from vecenv import VecEnv
from policy import BatchedPolicy


def run(store, c, sid, configs, backend, pin):
    pol = BatchedPolicy(POL_Q, POL_A, backend=backend, pin=pin)
    venv = VecEnv(store.episode(sid), c, configs)
    rows, traces, prof = venv.run(pol, atlas=True, trace=True)
    return rows, traces, prof


def main():
    global POL_Q, POL_A
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--sessions", type=int, nargs="+", default=[336, 340])
    args = ap.parse_args()
    if not torch.backends.mps.is_available() or os.getenv("PYTORCH_ENABLE_MPS_FALLBACK") == "1":
        raise RuntimeError("MPS required without silent fallback")
    torch.set_num_threads(1)
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    api, store, c, q, actor, n = load(root, source, "mps")
    POL_Q, POL_A = q, actor
    configs = list(itertools.product(c["eval_accounts"], c["cost_multipliers"], c["eval_fractional"]))

    provenance = {
        "CERT-3_agreement_1.00": dict(candidate="fp32-mps batched+pin", baseline="fp32-mps scalar(B=1)+pin",
                                      sample="1 session (336) x 8 representative configs",
                                      meaning="internal batch-invariance of the fast mode (pinning works)"),
        "overall_agreement_0.9796": dict(candidate="fp32-mps batched+pin (integer ledger)",
                                         baseline="LEGACY: V11.1 float ledger + evaluate.Policy scalar, no pin",
                                         sample="10 sessions x 44 configs",
                                         meaning="fast mode vs a DIFFERENT (legacy) execution path"),
        "scalar_fallback_0.0199": dict(candidate="fp32-mps batched+pin", baseline="n/a (internal pin rate)",
                                       sample="10 sessions x 44 configs (76/3827 policy calls)",
                                       meaning="fraction of policy calls with >=1 near-tie decision re-inferred scalar"),
        "max_rel_legacy_delta_0.00277": dict(candidate="fp32-mps batched", baseline="LEGACY float scalar",
                                             sample="10 sessions x 44 configs (max on a $1M account)",
                                             meaning="bounded equity divergence from legacy on flipped trajectories"),
    }

    report = dict(version="11.2-S2-reconciliation", provenance=provenance,
                  authoritative_mode="fp64-cpu (CERT-1/2: batched==scalar, delta=0.0)",
                  fast_mode="fp32-mps batched + decision pinning", sessions=args.sessions, per_session=[])

    tot_agree = tot = 0
    worst_div = None
    max_abs = max_rel = 0.0
    for sid in args.sessions:
        t = time.perf_counter()
        r64, t64, _ = run(store, c, sid, configs, "fp64-cpu", pin=False)     # authoritative
        r32, t32, p32 = run(store, c, sid, configs, "fp32-mps", pin=True)    # fast
        rec = dict(session=sid, seconds=time.perf_counter() - t, scalar_pins=p32["scalar_pins"])
        sess_agree = sess_tot = 0
        first_div = None
        for i, cfg in enumerate(configs):
            a = [x[0] for x in t64[i]]; b = [x[0] for x in t32[i]]
            m = min(len(a), len(b)); sess_tot += m
            match = sum(1 for x, y in zip(a[:m], b[:m]) if x == y)
            sess_agree += match
            if first_div is None:
                for s in range(m):
                    if a[s] != b[s]:
                        first_div = dict(config=list(cfg), step=s, fp64=a[s], fp32=b[s]); break
            lf = r64[i]["final_equity"]; bf = r32[i]["final_equity"]
            da = abs(bf - lf); dr = da / lf if lf else 0.0
            if da > max_abs:
                max_abs = da
            if dr > max_rel:
                max_rel = dr
        rec.update(action_agreement_fp32_vs_fp64=sess_agree / max(1, sess_tot),
                   first_divergence=first_div)
        report["per_session"].append(rec)
        tot_agree += sess_agree; tot += sess_tot
        if first_div and worst_div is None:
            worst_div = dict(session=sid, **first_div)
        print(f"session {sid}: fp32-vs-fp64 action agreement "
              f"{sess_agree/max(1,sess_tot):.4%} pins={p32['scalar_pins']} "
              f"first_div={first_div}", flush=True)

    report["aggregate"] = dict(
        action_agreement_fp32_vs_fp64_authoritative=tot_agree / max(1, tot),
        max_abs_equity_delta_fp32_vs_fp64=max_abs, max_rel_equity_delta_fp32_vs_fp64=max_rel,
        discrete_divergence_in_authoritative_fp64_mode=0.0,
        discrete_divergence_in_fast_fp32_mode_vs_authoritative=1.0 - tot_agree / max(1, tot),
        first_divergence=worst_div)
    report["verdict"] = (
        "Authoritative certified mode is fp64-cpu with ZERO discrete divergence (CERT-1/2, delta=0.0). "
        "The fast fp32-mps mode is batch-invariant internally (CERT-3) but diverges from the exact "
        "fp64 reference over full trajectories by the amount measured here (hardware FP32 non-"
        "associativity -> microshare sizing drift -> occasional action flips). Resolution: the full "
        "historical evaluation is run in the authoritative fp64-cpu mode; fp32-mps is reported as the "
        "fast cross-check with this measured, bounded divergence. No tolerances loosened.")
    (out / "reconciliation_report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print("\n=== AGGREGATE ===")
    print(json.dumps(report["aggregate"], indent=2))
    print("Wrote", out / "reconciliation_report.json")


if __name__ == "__main__":
    main()
