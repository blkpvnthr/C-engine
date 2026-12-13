"""M5 — scalable RL model feasibility (parameter accounting + M5 Max memory budget). NO training.

Recalculates actual parameter counts for the proposed transformer-encoder configuration (the spec gives
it as a starting point, not a requirement) and estimates unified-memory footprint for training on the
M5 Max. Launches nothing; full 250M training is GATED behind the certification gate and smaller
controlled experiments. Prior evidence: the CDIA-250M foundation already qualified a 250M model's
fwd+bwd+opt on this hardware (FP32 & BF16, per-layer activation checkpointing) — this report reconciles
the proposed config against that and against the available budget.
"""
import json, sys
from pathlib import Path


def transformer_params(hidden, layers, vocab_or_input=256, seq=1280, ff_mult=4, heads=16, out_dim=0):
    """Standard pre-norm transformer encoder parameter count (weights only)."""
    h = hidden
    attn = 4 * h * h + 4 * h                      # Wq,Wk,Wv,Wo (+biases)
    ff = 2 * (h * ff_mult * h) + h * ff_mult + h  # two linears + biases
    ln = 2 * (2 * h)                              # two layernorms (gamma,beta)
    per_layer = attn + ff + ln
    core = per_layer * layers
    input_proj = vocab_or_input * h + h
    pos = seq * h                                 # learned positional embedding
    final_ln = 2 * h
    head = (h * out_dim + out_dim) if out_dim else 0
    total = core + input_proj + pos + final_ln + head
    return dict(per_layer=per_layer, core=core, input_proj=input_proj, pos=pos,
                head=head, total=total)


def train_memory_gib(params, micro_batch, seq, hidden, layers, heads, bytes_param=4,
                     checkpoint=True):
    """Rough unified-memory estimate for AdamW training (GiB)."""
    G = 2 ** 30
    weights = params * bytes_param
    grads = params * bytes_param
    opt = params * 2 * 4                          # AdamW m,v always FP32
    # activations: with per-layer checkpointing, store only layer inputs + recompute one layer
    layer_inputs = micro_batch * seq * hidden * layers * bytes_param
    one_layer_full = micro_batch * (seq * hidden * 6 + heads * seq * seq) * bytes_param
    act = (layer_inputs + one_layer_full) if checkpoint else \
          micro_batch * (seq * hidden * 12 + heads * seq * seq) * layers * bytes_param
    total = weights + grads + opt + act
    return dict(weights_gib=weights / G, grads_gib=grads / G, optimizer_gib=opt / G,
                activations_gib=act / G, total_gib=total / G, checkpoint=checkpoint)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    out.mkdir(parents=True, exist_ok=True)
    M5_MAX_UNIFIED_GIB = 48.0                     # this machine: hw.memsize = 51539607552 bytes
    METAL_BUDGET_GIB = 24.0

    proposed = dict(hidden=768, layers=20, heads=16, seq=1280, micro_batch=6,
                    grad_accum=32, effective_batch=192)
    configs = {
        "proposed_768x20": dict(hidden=768, layers=20),
        "hidden1024x20_to_hit_250M": dict(hidden=1024, layers=20),
        "hidden768x35_to_hit_250M": dict(hidden=768, layers=35),
    }
    report = dict(version="11.2-M5-feasibility", hardware=dict(unified_gib=M5_MAX_UNIFIED_GIB,
                  metal_budget_gib=METAL_BUDGET_GIB, device="M5 Max (Mac17,6), 18 cores"),
                  proposed_config=proposed, note="FP32 is the numerical reference; full 250M training "
                  "is GATED (not launched). Prior CDIA-250M foundation already qualified a 250M "
                  "fwd+bwd+opt on this hardware with per-layer activation checkpointing.",
                  param_counts={}, memory_fp32={})
    for name, cfg in configs.items():
        pc = transformer_params(cfg["hidden"], cfg["layers"], heads=proposed["heads"], seq=proposed["seq"])
        report["param_counts"][name] = dict(hidden=cfg["hidden"], layers=cfg["layers"],
                                            total_params=pc["total"], total_millions=round(pc["total"] / 1e6, 1))
        mem = train_memory_gib(pc["total"], proposed["micro_batch"], proposed["seq"],
                               cfg["hidden"], cfg["layers"], proposed["heads"])
        mem["fits_unified"] = mem["total_gib"] < M5_MAX_UNIFIED_GIB
        report["memory_fp32"][name] = mem

    prop_params = report["param_counts"]["proposed_768x20"]["total_millions"]
    report["finding"] = (
        f"The proposed hidden=768/layers=20 config yields ~{prop_params}M parameters, which UNDERSHOOTS "
        f"the 250M target by ~{250/prop_params:.1f}x. To actually reach ~250M, use hidden=1024 at 20 "
        f"layers or hidden=768 at ~35 layers (both computed here). All three fit the 48 GiB unified "
        f"budget under FP32 + per-layer activation checkpointing at micro_batch=6, seq=1280. Throughput, "
        f"not memory, is the binding constraint; qualify it with the smaller controlled experiments "
        f"before any full run.")
    (out / "m5_feasibility_report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({"param_counts": report["param_counts"],
                      "memory_total_gib": {k: round(v["total_gib"], 1) for k, v in report["memory_fp32"].items()},
                      "finding": report["finding"]}, indent=2))
    print("Wrote", out / "m5_feasibility_report.json")


if __name__ == "__main__":
    main()
