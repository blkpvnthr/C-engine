"""§3 — full 503-session historical evaluation (resumable, monitored, non-destructive).

Runs the unchanged V11.1 baseline policy through the complete validation+evaluation history using the
certified V11.2 architecture (integer ledger + vectorized env). Two selectable modes:

  --mode fp64-cpu : the AUTHORITATIVE certified-exact mode (CERT-1/2: batched==scalar, delta=0.0,
                    batch-invariant). Slower (CPU) but the deterministic reference result.
  --mode fp32-mps : the fast Metal mode at the measured-optimal batch (default 22). Reported as the
                    fast cross-check; its divergence from fp64-cpu is quantified in §2.

Equity compounds per phase per config exactly as the original evaluate.py (equity/peak reset to the
account's initial value at the start of each phase, then carried session-to-session). Per-session
records are persisted atomically; a restart skips completed sessions and rebuilds carried state, so an
interrupted run resumes correctly. Original results are never overwritten (new output dir required).
Realistic transaction costs retained. No full historical results are overwritten; no live trading.
"""
import argparse, itertools, json, os, re, sys, time
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from diagnose import load
from vecenv import VecEnv
from policy import BatchedPolicy


def atomic(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, allow_nan=False)); os.replace(tmp, p)


def parse_control_log(path):
    ref = {}
    if not path or not Path(path).exists():
        return ref
    for line in Path(path).read_text().splitlines():
        m = re.fullmatch(r'(validation|evaluation) (\d+(?:\.\d+)?) (\d+(?:\.\d+)?) (True|False) ([0-9.eE+-]+)', line.strip())
        if m:
            ph, a, k, f, e = m.groups()
            ref[(ph, float(a), float(k), f == 'True')] = float(e)
    return ref


def main():
    global POL_Q, POL_A
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--mode", choices=["fp64-cpu", "fp32-mps"], default="fp64-cpu")
    ap.add_argument("--batch", type=int, default=22, help="fp32-mps inference chunk (measured optimum)")
    ap.add_argument("--control-log", type=Path,
                    default=Path("market_research/checkpoints/v11_1_control/v11_1_full_runtime.log"))
    ap.add_argument("--max-sessions", type=int, default=0, help="0 = all; else cap per phase (debug)")
    args = ap.parse_args()
    device = "cpu" if args.mode == "fp64-cpu" else "mps"
    if device == "mps" and (not torch.backends.mps.is_available() or os.getenv("PYTORCH_ENABLE_MPS_FALLBACK") == "1"):
        raise RuntimeError("MPS required without silent fallback")
    torch.set_num_threads(1)
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve()
    if out == source or source in out.parents or out in source.parents:
        raise ValueError("output must be separate from original run")
    out.mkdir(parents=True, exist_ok=True)
    api, store, c, q, actor, n = load(root, source, "mps" if device == "mps" else "cpu")
    POL_Q, POL_A = q, actor
    configs = list(itertools.product(c["eval_accounts"], c["cost_multipliers"], c["eval_fractional"]))
    audit = set(c["trade_audit_accounts"])
    audit_flags = np.array([(a in audit and k == 1 and f) for (a, k, f) in configs], bool)
    sessions = store.sessions
    selected = {ph: [s["id"] for s in sessions if s["phase"] == ph] for ph in ("validation", "evaluation")}
    if args.max_sessions:
        selected = {ph: ids[:args.max_sessions] for ph, ids in selected.items()}
    ref = parse_control_log(args.control_log)

    pol = (BatchedPolicy(q, actor, backend="fp64-cpu") if args.mode == "fp64-cpu"
           else BatchedPolicy(q, actor, backend="fp32-mps", pin=True))

    manifest = dict(version="11.2-S3-full-eval", mode=args.mode, device=device,
                    batch=args.batch if args.mode == "fp32-mps" else None,
                    source=str(source), n_configs=len(configs),
                    sessions={ph: len(ids) for ph, ids in selected.items()},
                    costs={k: c[k] for k in ("half_spread_bps", "slippage_bps", "impact_bps", "commission_bps")})
    atomic(out / "manifest.json", manifest)

    t_start = time.time()
    monitor = dict(sessions_done=0, sessions_failed=[], psteps=0, seconds=0.0, scalar_pins=0,
                   peak_mps_bytes=0, swaps=0)
    phase_rows = []

    def run_session(sid, equities, peaks):
        local = [(equities[i], configs[i][1], configs[i][2]) for i in range(len(configs))]
        venv = VecEnv(store.episode(sid), c, local, peaks=peaks, audit_accounts=audit_flags)
        nsteps = len(venv.il.steps)
        rows, _, prof = venv.run(pol, atlas=True)
        return rows, prof, nsteps

    for phase in ("validation", "evaluation"):
        ids = selected[phase]
        equities = [float(a) for a, _, _ in configs]
        peaks = equities.copy()
        days = [[] for _ in configs]
        for j, sid in enumerate(ids):
            rec_path = out / "full_eval_sessions" / phase / f"{sid}.json"
            if rec_path.exists():
                saved = json.loads(rec_path.read_text())
                rows = saved["rows"]; perf = saved["perf"]
            else:
                try:
                    rows_obj, prof, nsteps = run_session(sid, equities, peaks)
                    rows = [dict(final_equity=r["final_equity"], peak=r["peak"], net_return=r["net_return"],
                                 fees=r["fees"], fills=r["fills"], max_drawdown=r["max_drawdown"],
                                 realized=r["realized"]) for r in rows_obj]
                    perf = dict(seconds=prof["seconds"], psteps=len(configs) * nsteps,
                                scalar_pins=prof.get("scalar_pins", 0))
                    atomic(rec_path, dict(session=sid, phase=phase, rows=rows, perf=perf))
                except Exception as exc:  # record and continue; a financial-invariant failure is surfaced
                    monitor["sessions_failed"].append(dict(session=sid, phase=phase, error=str(exc)))
                    print(f"SESSION FAILED {phase} {sid}: {exc}", flush=True)
                    continue
            for i, r in enumerate(rows):
                equities[i] = r["final_equity"]; peaks[i] = r["peak"]; days[i].append(r["net_return"])
            monitor["sessions_done"] += 1
            monitor["psteps"] += perf.get("psteps", 0)
            monitor["seconds"] += perf["seconds"]
            monitor["scalar_pins"] += perf.get("scalar_pins", 0)
            if device == "mps":
                monitor["peak_mps_bytes"] = max(monitor["peak_mps_bytes"], int(torch.mps.driver_allocated_memory()))
            if (j + 1) % 20 == 0 or j + 1 == len(ids):
                thr = monitor["psteps"] / max(monitor["seconds"], 1e-9)
                print(f"[{args.mode}] {phase} {j+1}/{len(ids)} done={monitor['sessions_done']} "
                      f"thr={thr:.0f} pstep/s mem={monitor['peak_mps_bytes']/2**30:.2f}GiB "
                      f"pins={monitor['scalar_pins']} elapsed={time.time()-t_start:.0f}s", flush=True)
        for i, (a, k, f) in enumerate(configs):
            d = np.array(days[i])
            row = dict(phase=phase, account=a, cost=k, fractional=f, initial=float(a),
                       final_equity=equities[i], cumulative_return=equities[i] / a - 1,
                       mean_daily_return=float(d.mean()) if len(d) else 0.0, sessions=len(d))
            key = (phase, float(a), float(k), bool(f))
            if key in ref:
                row["v11_1_control_final"] = ref[key]
                row["delta_vs_v11_1"] = equities[i] - ref[key]
                row["rel_delta_vs_v11_1"] = (equities[i] - ref[key]) / ref[key] if ref[key] else 0.0
            phase_rows.append(row)
        atomic(out / "economic_registry.json", phase_rows)

    thr = monitor["psteps"] / max(monitor["seconds"], 1e-9)
    compared = [r for r in phase_rows if "delta_vs_v11_1" in r]
    report = dict(manifest=manifest, monitor=dict(**monitor, throughput_pstep_s=thr,
                  wall_seconds=time.time() - t_start, within_24gib=monitor["peak_mps_bytes"] <= 24 * 2**30),
                  v11_1_comparison=dict(compared=len(compared),
                      max_abs_delta=max((abs(r["delta_vs_v11_1"]) for r in compared), default=0.0),
                      max_rel_delta=max((abs(r["rel_delta_vs_v11_1"]) for r in compared), default=0.0),
                      median_abs_delta=float(np.median([abs(r["delta_vs_v11_1"]) for r in compared])) if compared else 0.0),
                  economic_rows=len(phase_rows))
    atomic(out / "full_eval_report.json", report)
    print("\n=== FULL EVAL DONE ===")
    print(json.dumps(report["monitor"], indent=2))
    print("v11.1 comparison:", json.dumps(report["v11_1_comparison"], indent=2))
    print("Wrote", out / "full_eval_report.json")


if __name__ == "__main__":
    main()
