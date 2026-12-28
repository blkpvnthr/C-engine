"""§7 — progressive 25M→253.5M training-feasibility probes on the M5 Max (bounded, not training).

For each capacity, builds a transformer encoder of the right size, runs a few forward+backward+optimizer
steps at the proposed micro-batch/sequence under FP32 with per-layer activation checkpointing, and
measures actual forward / backward / optimizer / peak memory, throughput, gradient finiteness and
checkpoint size. Enforces the 24 GiB research budget: a configuration projected or measured to exceed it
is reported as budget-exceeded (logged, never silently skipped). This is a feasibility probe (a handful
of steps), NOT a training run; the full 253.5M run stays gated until these probes pass.
"""
import argparse, json, os, sys, time, gc
from pathlib import Path
import torch
from torch import nn
from torch.utils.checkpoint import checkpoint_sequential

HERE = Path(__file__).resolve().parent

# (label, hidden, layers) chosen to approximate each parameter target (heads=16, seq=1280).
CONFIGS = [("~25M", 512, 8), ("~50M", 512, 16), ("~100M", 768, 14),
           ("~150M", 768, 21), ("~253.5M", 1024, 20)]
HEADS, SEQ, MICRO, BUDGET_GIB = 16, 1280, 6, 24.0


class Encoder(nn.Module):
    def __init__(self, hidden, layers, heads):
        super().__init__()
        self.inp = nn.Linear(hidden, hidden)
        self.pos = nn.Parameter(torch.zeros(1, SEQ, hidden))
        self.layers = nn.ModuleList([
            nn.TransformerEncoderLayer(hidden, heads, 4 * hidden, batch_first=True, norm_first=True)
            for _ in range(layers)])
        self.head = nn.Linear(hidden, 1)
        self.n_layers = layers

    def forward(self, x):
        x = self.inp(x) + self.pos
        # per-layer activation checkpointing to bound activation memory
        x = checkpoint_sequential(nn.Sequential(*self.layers), self.n_layers, x, use_reentrant=False)
        return self.head(x)


def mem_gib():
    if torch.backends.mps.is_available():
        return torch.mps.driver_allocated_memory() / 2**30
    return 0.0


def probe(label, hidden, layers, device, steps=3):
    gc.collect()
    if device == "mps":
        torch.mps.empty_cache()
    model = Encoder(hidden, layers, HEADS).to(device)
    params = sum(p.numel() for p in model.parameters())
    opt = torch.optim.AdamW(model.parameters(), lr=1e-4)
    x = torch.randn(MICRO, SEQ, hidden, device=device)
    tgt = torch.randn(MICRO, SEQ, 1, device=device)
    rec = dict(label=label, hidden=hidden, layers=layers, params=params,
               params_millions=round(params / 1e6, 1), micro_batch=MICRO, seq=SEQ)
    try:
        # forward
        t = time.perf_counter()
        out = model(x); loss = ((out - tgt) ** 2).mean()
        if device == "mps":
            torch.mps.synchronize()
        rec["forward_s"] = time.perf_counter() - t
        rec["mem_after_forward_gib"] = mem_gib()
        # backward
        t = time.perf_counter(); loss.backward()
        if device == "mps":
            torch.mps.synchronize()
        rec["backward_s"] = time.perf_counter() - t
        rec["mem_after_backward_gib"] = mem_gib()
        gfin = all(torch.isfinite(p.grad).all().item() for p in model.parameters() if p.grad is not None)
        rec["grad_finite"] = bool(gfin)
        # optimizer steps (timed throughput)
        t = time.perf_counter()
        for _ in range(steps):
            opt.zero_grad(set_to_none=True)
            out = model(x); loss = ((out - tgt) ** 2).mean(); loss.backward(); opt.step()
        if device == "mps":
            torch.mps.synchronize()
        dt = (time.perf_counter() - t) / steps
        rec["step_s"] = dt
        rec["steps_per_s"] = 1.0 / dt
        rec["peak_mem_gib"] = mem_gib()
        rec["within_24gib"] = rec["peak_mem_gib"] <= BUDGET_GIB
        rec["optimizer_state_gib"] = params * 2 * 4 / 2**30
        rec["checkpoint_bytes_est"] = params * 4 + params * 2 * 4   # weights + AdamW m,v
        rec["feasible"] = rec["within_24gib"] and gfin
    except RuntimeError as exc:
        rec["error"] = str(exc)[:200]
        rec["feasible"] = False
    del model, opt, x, tgt
    gc.collect()
    if device == "mps":
        torch.mps.empty_cache()
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    device = "mps" if torch.backends.mps.is_available() and os.getenv("PYTORCH_ENABLE_MPS_FALLBACK") != "1" else "cpu"
    torch.set_num_threads(1)
    out = args.output; out.mkdir(parents=True, exist_ok=True)
    report = dict(version="11.2-S7-scaling", device=device, heads=HEADS, seq=SEQ, micro_batch=MICRO,
                  budget_gib=BUDGET_GIB, precision="fp32 (reference)",
                  activation_checkpointing=True, probes=[])
    for label, hidden, layers in CONFIGS:
        rec = probe(label, hidden, layers, device)
        report["probes"].append(rec)
        print(f"{label:>9} h={hidden} L={layers} params={rec['params_millions']}M "
              f"peak={rec.get('peak_mem_gib', float('nan')):.2f}GiB step={rec.get('step_s', float('nan')):.3f}s "
              f"feasible={rec.get('feasible')}", flush=True)
    report["max_feasible"] = max((r["params_millions"] for r in report["probes"] if r.get("feasible")), default=0)
    (out / "scaling_probe_report.json").write_text(json.dumps(report, indent=2))
    print("max feasible params (M):", report["max_feasible"])
    print("Wrote", out / "scaling_probe_report.json")


if __name__ == "__main__":
    main()
