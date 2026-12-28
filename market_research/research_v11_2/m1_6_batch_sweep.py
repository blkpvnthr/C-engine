"""M1.6 — adaptive Metal execution qualification: throughput vs inference batch size.

Sweeps the inference batch size (how many of the 44 portfolios are inferred per policy call) and
measures wall-clock, portfolio-step throughput, peak MPS allocation and scalar-pin overhead. Confirms
empirically that the largest batch is not automatically the fastest. Also qualifies the explicit
fp64-cpu fallback (never silent) and reports hardware capability detection.

Device-resident parameters/tensors and shared immutable market data are already provided by
policy.BatchedPolicy (networks moved once to device) and vecenv.VecEnv (one market tensor per session,
cached observations); this script measures them rather than re-implementing.
"""
import argparse, json, os, sys, time, itertools
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from diagnose import load
from vecenv import VecEnv
from policy import BatchedPolicy


def run_chunked(store, c, sid, configs, backend, pin, chunk):
    """Run the configs in chunks of `chunk` through independent VecEnvs; aggregate timing."""
    session = store.episode(sid)
    secs = infer = 0.0; pins = 0; steps = 0
    for off in range(0, len(configs), chunk):
        sub = configs[off:off + chunk]
        pol = BatchedPolicy(POL_Q, POL_A, backend=backend, pin=pin)
        venv = VecEnv(session, c, sub)
        rows, _, prof = venv.run(pol, atlas=True)
        secs += prof["seconds"]; infer += prof["inference_seconds"]; pins += prof["scalar_pins"]
        steps += len(sub) * len(venv.il.steps)
    mem = int(torch.mps.driver_allocated_memory()) if backend == "fp32-mps" else 0
    return dict(seconds=secs, inference_seconds=infer, scalar_pins=pins,
                portfolio_steps=steps, portfolio_steps_per_s=steps / max(secs, 1e-9),
                peak_mps_bytes=mem)


def main():
    global POL_Q, POL_A
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--session", type=int, default=340)
    ap.add_argument("--batch-sizes", type=int, nargs="+", default=[1, 8, 16, 22, 44])
    args = ap.parse_args()
    torch.set_num_threads(1)
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    hw = dict(mps_available=bool(torch.backends.mps.is_available()),
              mps_built=bool(torch.backends.mps.is_built()),
              silent_fallback_env=os.getenv("PYTORCH_ENABLE_MPS_FALLBACK"))
    if not hw["mps_available"] or hw["silent_fallback_env"] == "1":
        raise RuntimeError("MPS required without silent fallback")
    api, store, c, q, actor, n = load(root, source, "mps")
    POL_Q, POL_A = q, actor
    configs = list(itertools.product(c["eval_accounts"], c["cost_multipliers"], c["eval_fractional"]))

    report = dict(version="11.2-M1.6-adaptive-metal", session=args.session, hardware=hw,
                  n_configs=len(configs), sweep=[])
    for bs in args.batch_sizes:
        r = run_chunked(store, c, args.session, configs, "fp32-mps", pin=True, chunk=bs)
        r["batch_size"] = bs
        report["sweep"].append(r)
        print(f"fp32-mps batch={bs:>3}: {r['seconds']:.2f}s "
              f"{r['portfolio_steps_per_s']:.0f} pstep/s pins={r['scalar_pins']} "
              f"mem={r['peak_mps_bytes']/2**30:.2f}GiB", flush=True)

    # explicit fp64-cpu fallback qualification (never silent) on a representative subset
    t = time.perf_counter()
    cpu = run_chunked(store, c, args.session, configs[:8], "fp64-cpu", pin=False, chunk=8)
    cpu["configs"] = 8; cpu["wall_seconds"] = time.perf_counter() - t
    report["fp64_cpu_fallback"] = cpu
    print(f"fp64-cpu fallback (8 cfgs): {cpu['seconds']:.2f}s {cpu['portfolio_steps_per_s']:.0f} pstep/s",
          flush=True)

    best = max(report["sweep"], key=lambda r: r["portfolio_steps_per_s"])
    report["best_batch_size"] = best["batch_size"]
    report["largest_is_not_fastest"] = bool(best["batch_size"] != max(args.batch_sizes))
    (out / "m1_6_batch_sweep.json").write_text(json.dumps(report, indent=2))
    print("best throughput at batch_size =", best["batch_size"],
          "(largest not fastest:", report["largest_is_not_fastest"], ")", flush=True)
    print("Wrote", out / "m1_6_batch_sweep.json")


if __name__ == "__main__":
    main()
