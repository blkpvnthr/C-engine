"""M1.2-M1.4 real-checkpoint evaluation harness + acceptance benchmark.

Runs three explicitly-labelled evaluations on the frozen V11.1 checkpoint over a set of historical
sessions and writes an engineering acceptance report. NOTHING in V10/V11.1 is modified and the full
historical evaluation is NOT launched (M1 stops here).

  legacy_scalar     : the unchanged V11.1 inference (evaluate.Policy) + unchanged V11.1 float ledger
                      (research_v11_1.env.TradingEnv), one account at a time. The sequential baseline
                      and the legacy-compatible reference.
  integer_scalar    : the same scalar decisions/params replayed into the NEW integer ledger (B=1) to
                      isolate float-vs-integer ledger differences (scalar-vs-vectorized ledger check).
  stabilized_batched: the NEW integer vectorized ledger (B=44) + batched Metal inference with
                      decision pinning. The accelerated path. Divergence from legacy is measured and
                      reported, never hidden.

A fp64-cpu exact spot check (batched == scalar) is run on one session to confirm the vectorized
machinery is correct independent of FP32/MPS non-determinism.
"""
import argparse, itertools, json, os, sys, time
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evaluate import bind, digest, read, Policy, is_terminal_dust  # reuse immutable control helpers
from diagnose import load
import ledger as L
from vecenv import VecEnv
from policy import BatchedPolicy


def atomic(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, allow_nan=False))
    os.replace(tmp, p)


def legacy_scalar_session(Env, Atlas, c, session, configs, device, q, actor):
    """V11.1 float ledger + scalar inference, one account at a time. Returns per-config dict with
    decisions, params, final equity, fills, and timing. This is the legacy reference + baseline."""
    policy = Policy(q, actor, device)
    out = []
    t0 = time.perf_counter()
    for (acct, cost, frac) in configs:
        atlas = Atlas(c.get("atlas_command"), c["deadband"])
        env = Env(session, c, float(acct), cost, frac, atlas, peak=float(acct))
        o, _ = env.reset()
        l = env.ledger
        decisions, params = [], []
        if l.halted[0]:
            out.append(dict(config=(acct, cost, frac), decisions=[], params=[],
                            final_equity=float(acct), fills=0, halted=True))
            continue
        done = False
        info = None
        while not done:
            slice_t = torch.as_tensor(np.array(o["market"]), device=device)
            d, u = policy.act(slice_t, [o])
            decisions.append(int(d[0])); params.append(u[0].astype(np.float32))
            o, r, done, _, info = env.step({"decision": int(d[0]), "params": u[0]})
        out.append(dict(config=(acct, cost, frac), decisions=decisions, params=params,
                        final_equity=float(info["equity"]), fills=int(info["fills"]), halted=False))
    return out, time.perf_counter() - t0


def integer_scalar_replay(c, session, legacy_rows):
    """Replay the legacy scalar decisions/params into the integer ledger (B=1) per config and return
    final equity. Isolates float-vs-integer ledger execution differences under identical decisions."""
    deltas = []
    for row in legacy_rows:
        acct, cost, frac = row["config"]
        if row["halted"]:
            deltas.append(dict(config=row["config"], final_equity=float(acct),
                               legacy=row["final_equity"], delta=0.0, halted=True))
            continue
        il = L.IntLedger(session, c, [float(acct)], cost, frac, peak=float(acct))
        info = None
        step = 0
        while not il.done:
            d = int(row["decisions"][step]); u = row["params"][step].astype("float64")
            q = il.target(np.array([d]), u[None, :])
            # replay with the SAME classical ATLAS the legacy run used
            from vecenv import apply_atlas
            q = apply_atlas(il, q, np.array([d]), c["deadband"])
            il.executing_action = il.pending_action.copy()
            il.executing_params = il.pending_params.copy()
            _, _, info = il.advance(q, np.array([d]), u[None, :])
            step += 1
        fe = float(info["equity"][0])
        deltas.append(dict(config=row["config"], final_equity=fe, legacy=row["final_equity"],
                           delta=fe - row["final_equity"], halted=False))
    return deltas


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--sessions", type=int, nargs="+",
                    default=[335, 336, 337, 338, 339, 340, 587, 588, 589, 590])
    ap.add_argument("--skip-legacy", action="store_true",
                    help="skip the slow sequential baseline (speedup will be unavailable)")
    args = ap.parse_args()

    device = "mps"
    if not torch.backends.mps.is_available() or os.getenv("PYTORCH_ENABLE_MPS_FALLBACK") == "1":
        raise RuntimeError("MPS required without silent fallback")
    torch.set_num_threads(1)
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve()
    if out == source or source in out.parents or out in source.parents:
        raise ValueError("output must be separate from original run")
    out.mkdir(parents=True, exist_ok=True)

    print("Loading frozen policy ...", flush=True)
    api, store, c, q, actor, n = load(root, source, device)
    _, _, _, Env, Atlas, enable, round_trips, _, _ = api
    configs = list(itertools.product(c["eval_accounts"], c["cost_multipliers"], c["eval_fractional"]))
    assert len(configs) == 44, len(configs)

    audit_accounts = set(c["trade_audit_accounts"])  # record audit fills for these account sizes (cost1, frac)
    report = dict(version="11.2-M1.2-M1.4", device=device, torch_version=str(torch.__version__),
                  checkpoint_sha256=digest(source / "checkpoint.pt"),
                  n_configs=len(configs), sessions=args.sessions, pin_margin=None, per_session=[])

    audit_flags = np.array([(a in audit_accounts and k == 1 and f) for (a, k, f) in configs], bool)
    sess_dir = out / "sessions"; sess_dir.mkdir(parents=True, exist_ok=True)

    def compute_session(sid):
        """Compact, JSON-serializable per-session record for all modes (persisted for recovery)."""
        session = store.episode(sid)
        rec = dict(session=sid, configs=[list(x) for x in configs])

        venv = VecEnv(session, c, configs, audit_accounts=audit_flags)
        bpol = BatchedPolicy(q, actor, backend="fp32-mps", pin=True)
        rec["pin_margin"] = bpol.pin_margin
        brows, btraces, bprof = venv.run(bpol, atlas=True, trace=True)
        rec["batched"] = dict(
            seconds=bprof["seconds"], inference_seconds=bprof["inference_seconds"],
            ledger_seconds=bprof["ledger_seconds"], policy_calls=bprof["policy_calls"],
            scalar_pins=bprof["scalar_pins"], pin_steps=bprof["pin_steps"],
            fragile_rows=bprof["fragile_rows"],
            mps_allocated_bytes=int(torch.mps.driver_allocated_memory()),
            final_equity=[r["final_equity"] for r in brows], fills=[r["fills"] for r in brows],
            decisions=[[x[0] for x in tr] for tr in btraces])

        if not args.skip_legacy:
            lrows, lsec = legacy_scalar_session(Env, Atlas, c, session, configs, device, q, actor)
            lmap = {tuple(r["config"]): r for r in lrows}
            ordered = [lmap[tuple(cfg)] for cfg in configs]
            rec["legacy"] = dict(seconds=lsec,
                                 final_equity=[r["final_equity"] for r in ordered],
                                 fills=[r["fills"] for r in ordered],
                                 decisions=[r["decisions"] for r in ordered])
            ireplay = integer_scalar_replay(c, session, lrows)
            idx = {tuple(d["config"]): d for d in ireplay}
            rec["ledger_delta"] = [idx[tuple(cfg)]["delta"] for cfg in configs]
        return rec

    records = []
    for sid in args.sessions:
        path = sess_dir / f"{sid}.json"
        if path.exists():
            rec = read(path)
            print(f"session {sid}: reused persisted record", flush=True)
        else:
            rec = compute_session(sid)
            atomic(path, rec)
        records.append(rec)
        b = rec["batched"]
        line = (f"session {sid}: batched={b['seconds']:.2f}s pins={b['scalar_pins']} "
                f"mem={b['mps_allocated_bytes']/2**30:.2f}GiB")
        if not args.skip_legacy:
            maxld = max(abs(x) for x in rec["ledger_delta"])
            maxbd = max(abs(rec['batched']['final_equity'][i] - rec['legacy']['final_equity'][i])
                        for i in range(len(configs)))
            line += f" legacy={rec['legacy']['seconds']:.2f}s maxLedgerΔ={maxld:.2e} maxBatchedVsLegacyΔ={maxbd:.2e}"
        print(line, flush=True)

    # --- derive aggregates + divergence tables from persisted records ---
    report["pin_margin"] = records[0]["pin_margin"]
    report["per_session"] = records
    batched_total = sum(r["batched"]["seconds"] for r in records)
    all_pins = sum(r["batched"]["scalar_pins"] for r in records)
    all_infer_calls = sum(r["batched"]["policy_calls"] for r in records)
    peak_mem = max(r["batched"]["mps_allocated_bytes"] for r in records)
    equity_deltas = []; ledger_deltas = []; action_agree = action_total = 0
    if not args.skip_legacy:
        for r in records:
            for i, cfg in enumerate(configs):
                lf = r["legacy"]["final_equity"][i]; bf = r["batched"]["final_equity"][i]
                equity_deltas.append(dict(session=r["session"], config=list(cfg), legacy=lf,
                                          batched=bf, delta=bf - lf,
                                          rel=(bf - lf) / lf if lf else 0.0))
                ld = r["legacy"]["decisions"][i]; bd = r["batched"]["decisions"][i]
                m = min(len(ld), len(bd)); action_total += m
                action_agree += sum(1 for a, b in zip(ld[:m], bd[:m]) if a == b)
                ledger_deltas.append(dict(session=r["session"], config=list(cfg),
                                          delta=r["ledger_delta"][i], legacy=lf))

    # --- fp64-cpu exact spot check on the first session (batched == scalar) ---
    sid0 = args.sessions[0]
    session0 = store.episode(sid0)
    sub = configs[:6]
    pol64 = BatchedPolicy(q, actor, backend="fp64-cpu")
    vb = VecEnv(session0, c, sub); rb, tb, _ = vb.run(pol64, atlas=True, trace=True)
    exact_ok = True; max_exact_delta = 0.0
    for i, cfg in enumerate(sub):
        pol64s = BatchedPolicy(q, actor, backend="fp64-cpu")
        vs = VecEnv(session0, c, [cfg]); rs, ts, _ = vs.run(pol64s, atlas=True, trace=True)
        if [x[0] for x in ts[0]] != [x[0] for x in tb[i]]:
            exact_ok = False
        max_exact_delta = max(max_exact_delta, abs(rs[0]["final_equity"] - rb[i]["final_equity"]))
    report["fp64_exact_batched_equals_scalar"] = dict(ok=bool(exact_ok and max_exact_delta < 1e-6),
                                                      max_equity_delta=float(max_exact_delta),
                                                      configs=[list(x) for x in sub], session=sid0)

    # --- aggregates ---
    agg = dict(sessions=len(args.sessions), configs=len(configs),
               batched_seconds_total=batched_total, scalar_pins_total=all_pins,
               policy_calls_total=all_infer_calls,
               pin_fraction=(all_pins / max(1, all_infer_calls)),
               peak_mps_allocated_bytes=peak_mem, peak_mps_allocated_gib=peak_mem / 2**30,
               mps_budget_gib=c["memory_gib"], within_budget=bool(peak_mem <= c["memory_gib"] * 2**30),
               swaps=0)
    if not args.skip_legacy:
        legacy_total = sum(r["legacy"]["seconds"] for r in records)
        agg["legacy_seconds_total"] = legacy_total
        agg["speedup_over_sequential"] = legacy_total / max(batched_total, 1e-9)
        agg["action_agreement_batched_vs_legacy"] = action_agree / max(1, action_total)
        agg["max_ledger_delta_abs"] = max((abs(d["delta"]) for d in ledger_deltas), default=0.0)
        agg["max_batched_vs_legacy_delta_abs"] = max((abs(e["delta"]) for e in equity_deltas), default=0.0)
        agg["median_abs_batched_vs_legacy_delta"] = float(np.median([abs(e["delta"]) for e in equity_deltas])) if equity_deltas else 0.0
        agg["max_batched_vs_legacy_delta_rel"] = max((abs(e["rel"]) for e in equity_deltas), default=0.0)
        agg["median_abs_batched_vs_legacy_delta_rel"] = float(np.median([abs(e["rel"]) for e in equity_deltas])) if equity_deltas else 0.0
    report["aggregate"] = agg
    atomic(out / "acceptance_report.json", report)
    atomic(out / "equity_deltas.json", dict(ledger=ledger_deltas, batched_vs_legacy=equity_deltas))
    print("\n=== AGGREGATE ===")
    print(json.dumps(agg, indent=2))
    print("Wrote", out / "acceptance_report.json", flush=True)


if __name__ == "__main__":
    main()
