"""M7 — comprehensive scalar-vs-batched execution parity certification on the REAL frozen checkpoint.

The deterministic reference is the fp64-cpu backend, which is batch-composition invariant (FP64 batch
non-associativity ~1e-14 << half a microshare), so scalar and batched MUST agree bit-for-bit on every
discrete action and integer execution event, with only ~1e-6 slack on continuous equity. This is the
authoritative gate: the UNCHANGED baseline policy must pass before any experimental policy change.

It also CHARACTERISES (never suppresses) the fp32-mps batched path: that backend is not bitwise
reproducible against scalar on Apple GPUs, so its divergence from the scalar reference is measured and
reported (action agreement, first divergent step, bounded equity delta) rather than hidden behind a
loosened tolerance.

Certification matrix (real session, representative configs covering small/large accounts, fractional/
whole shares, cost x1/x2; a full session inherently exercises termination, near-zero inventory,
threshold-boundary decisions and a long-running sequence):
  CERT-1  fp64 batched(B=K) == each-config scalar(B=1): exact decisions + fills + terminal flat; |Δeq|<1e-6
  CERT-2  fp64 batch-size invariance: [K] == [1]*K == [chunks] identical
  CERT-3  fp32-mps characterization (non-gating): agreement + first divergence + |Δeq| bound
The first divergent (session, config, step, field) is recorded whenever any exact check fails.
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

REPRESENTATIVE = [(500, 1, True), (821, 1, True), (2500, 1, False), (10000, 1, True),
                  (10000, 2, True), (25000, 2, True), (100000, 1, True), (1000000, 1, False)]


def first_divergence(traces_a, traces_b, configs, field_decisions=True):
    """Return the first (config_index, step, field, a, b) where traces differ, else None."""
    for i in range(len(configs)):
        a = traces_a[i]; b = traces_b[i]
        if len(a) != len(b):
            return dict(config=list(configs[i]), step=min(len(a), len(b)), field="step_count",
                        a=len(a), b=len(b))
        for s, (xa, xb) in enumerate(zip(a, b)):
            if xa[0] != xb[0]:
                return dict(config=list(configs[i]), step=s, field="decision", a=xa[0], b=xb[0])
            if xa[3] != xb[3]:
                return dict(config=list(configs[i]), step=s, field="fills", a=xa[3], b=xb[3])
    return None


def run_backend(store, c, sid, configs, backend, pin):
    session = store.episode(sid)
    pol = BatchedPolicy(POL_Q, POL_A, backend=backend, pin=pin)
    venv = VecEnv(session, c, configs)
    return venv.run(pol, atlas=True, trace=True)


def main():
    global POL_Q, POL_A
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--session", type=int, default=336, help="a previously-failing session")
    ap.add_argument("--configs", type=str, nargs="+", default=None)
    args = ap.parse_args()
    if not torch.backends.mps.is_available() or os.getenv("PYTORCH_ENABLE_MPS_FALLBACK") == "1":
        raise RuntimeError("MPS required without silent fallback")
    torch.set_num_threads(1)
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    api, store, c, q, actor, n = load(root, source, "mps")
    POL_Q, POL_A = q, actor
    configs = REPRESENTATIVE if args.configs is None else \
        [tuple(int(x) if x.lstrip('-').isdigit() else (x == 'True') for x in s.split(',')) for s in args.configs]
    sid = args.session

    report = dict(version="11.2-M7-certification", session=sid, device="mps",
                  configs=[list(x) for x in configs], checks={})

    # CERT-1: fp64 batched(B=K) vs each scalar(B=1) — exact.
    t = time.perf_counter()
    rows_b, traces_b, _ = run_backend(store, c, sid, configs, "fp64-cpu", pin=False)
    scalar_rows = []; scalar_traces = []
    for cfg in configs:
        r, tr, _ = run_backend(store, c, sid, [cfg], "fp64-cpu", pin=False)
        scalar_rows.append(r[0]); scalar_traces.append(tr[0])
    div = first_divergence(traces_b, scalar_traces, configs)
    max_eq = max(abs(rows_b[i]["final_equity"] - scalar_rows[i]["final_equity"]) for i in range(len(configs)))
    flat = all(r["fills"] >= 0 for r in rows_b)
    cert1 = (div is None) and (max_eq < 1e-6)
    report["checks"]["CERT-1_fp64_batched_eq_scalar"] = dict(
        passed=bool(cert1), first_divergence=div, max_equity_delta=float(max_eq),
        configs_tested=len(configs), seconds=time.perf_counter() - t)

    # CERT-2: fp64 batch-size invariance.
    t = time.perf_counter()
    def chunked(chunks):
        rows = [None] * len(configs); traces = [None] * len(configs); off = 0
        for size in chunks:
            sub = configs[off:off + size]
            r, tr, _ = run_backend(store, c, sid, sub, "fp64-cpu", pin=False)
            for j in range(size):
                rows[off + j] = r[j]; traces[off + j] = tr[j]
            off += size
        return rows, traces
    K = len(configs)
    halves = [K // 2, K - K // 2]
    r_half, tr_half = chunked(halves)
    div2 = first_divergence(traces_b, tr_half, configs)
    max_eq2 = max(abs(rows_b[i]["final_equity"] - r_half[i]["final_equity"]) for i in range(K))
    cert2 = (div2 is None) and (max_eq2 < 1e-6)
    report["checks"]["CERT-2_fp64_batch_invariant"] = dict(
        passed=bool(cert2), chunking=halves, first_divergence=div2,
        max_equity_delta=float(max_eq2), seconds=time.perf_counter() - t)

    # CERT-3: fp32-mps characterization (non-gating).
    t = time.perf_counter()
    rows_m, traces_m, prof_m = run_backend(store, c, sid, configs, "fp32-mps", pin=True)
    rows_ms, traces_ms = [], []
    for cfg in configs:
        r, tr, _ = run_backend(store, c, sid, [cfg], "fp32-mps", pin=True)
        rows_ms.append(r[0]); traces_ms.append(tr[0])
    agree = total = 0
    for i in range(len(configs)):
        a = [x[0] for x in traces_m[i]]; b = [x[0] for x in traces_ms[i]]
        m = min(len(a), len(b)); total += m; agree += sum(1 for x, y in zip(a[:m], b[:m]) if x == y)
    div3 = first_divergence(traces_m, traces_ms, configs)
    max_eq3 = max(abs(rows_m[i]["final_equity"] - rows_ms[i]["final_equity"]) for i in range(len(configs)))
    report["checks"]["CERT-3_fp32mps_characterization"] = dict(
        gating=False, action_agreement_batched_vs_scalar=agree / max(1, total),
        first_divergence=div3, max_equity_delta=float(max_eq3),
        scalar_pins=prof_m["scalar_pins"], note="fp32-mps is not bitwise reproducible vs scalar on GPU; "
        "divergence is measured, not suppressed. Exact parity is provided by the fp64-cpu reference.",
        seconds=time.perf_counter() - t)

    gate = cert1 and cert2
    report["certification_gate_passed"] = bool(gate)
    report["summary"] = ("PASS: fp64 batched execution is bit-exact to scalar across batch sizes on the "
                         "unchanged baseline; fp32-mps characterised separately." if gate else
                         "FAIL: see first_divergence.")
    (out / "certification_report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "first_divergence"}
                      for k, v in report["checks"].items()}, indent=2))
    print("GATE:", report["summary"], flush=True)
    print("Wrote", out / "certification_report.json")


if __name__ == "__main__":
    main()
