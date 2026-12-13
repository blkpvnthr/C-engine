"""§9 — M9 controlled-ablation experiment matrix (machine-readable spec; NO training launched).

Emits the complete A–F experiment matrix with shared methodology: identical temporal splits, comparable
training budgets, multiple seeds, and strict held-out-test isolation (the 503-session evaluation is the
held-out TEST and must NOT be used for model selection or tuning). Full-scale training and final
ablations remain GATED until feasibility (scaling_probe), cost, and methodology are established; the
bounded pilots that are already satisfied are referenced per arm.
"""
import argparse, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evaluate import read


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    c = read(args.source.resolve() / "manifest.json")["config"]
    out = args.output; out.mkdir(parents=True, exist_ok=True)

    common = dict(
        temporal_splits=dict(train="2023-08-10..2024-12-06", validation="2024-12-09..2025-12-10",
                             evaluation="2025-12-11..2026-12-10 (HELD-OUT TEST — selection-isolated)"),
        seeds=[42, 43, 44],
        training_budget="comparable per arm; set by feasibility (scaling_probe) — bounded pilots only now",
        costs={k: c[k] for k in ("half_spread_bps", "slippage_bps", "impact_bps", "commission_bps")},
        model_selection="on validation only; evaluation never used to pick models/hyperparameters",
        control="unchanged V11.1 scalar DDQN+SAC checkpoint (frozen)")

    arms = {
        "A_baseline_RL": dict(policy="V11.1 DDQN+SAC (control)", distributional=False, equity_aware=False,
                              component="research_v11_1 (frozen) / research_v11_2 execution",
                              pilot="full historical eval done (fp32-mps + fp64-cpu authoritative)"),
        "B_baseline_plus_PEAO": dict(policy="V11.1 DDQN+SAC", distributional=False, equity_aware=True,
                                     component="peao_optimizer.PeaoEquityOptimizer at VecEnv seam",
                                     pilot="M4 ablation (m4_ablation.py) across 8 account sizes done"),
        "C_distributional_RL": dict(policy="QR-DQN value head (dist_model.QRDDQN) + CVaR selection",
                                    distributional=True, equity_aware=False,
                                    component="dist_model + dist_trainer + risk_select",
                                    pilot="synthetic calibration + CVaR + resume verified (test_dist_training)",
                                    gated="real-data training GATED"),
        "D_distributional_plus_PEAO": dict(policy="QR-DQN + CVaR selection + PEAO", distributional=True,
                                           equity_aware=True, component="C + B composed",
                                           gated="real-data training GATED"),
        "E_alternative_capacities": dict(policy="baseline arch at alt widths/depths",
                                         capacities_millions=[25, 50, 100, 150, 253.5],
                                         component="scaling_probe configs",
                                         pilot="feasibility probes (scaling_probe.py)",
                                         gated="training GATED; probes measure fwd/bwd/opt/mem/throughput"),
        "F_alternative_rewards": dict(policy="baseline arch, alternative reward formulation",
                                      justification="only if the expectancy diagnostic (expectancy.py) "
                                                    "shows reward design — not signal — is the limiter",
                                      status="CONDITIONAL — expectancy.py shows ~0 GROSS intraday edge, so "
                                             "reward redesign alone is unlikely to create edge; documented, not asserted",
                                      gated="training GATED"),
    }
    matrix = dict(version="11.2-S9-ablation-matrix", common=common, arms=arms,
                  methodology_notes=[
                      "Falsification-first: every arm starts as unproven; OOS/holdout expectancy decides.",
                      "No arm promoted on a single favourable evaluation or on zero-cost numbers.",
                      "Held-out 2025-12-11..2026-12-10 evaluation is TEST-only; selection uses validation.",
                      "Full-scale training and final ablations remain gated until feasibility + methodology sign-off.",
                  ])
    (out / "m9_ablation_matrix.json").write_text(json.dumps(matrix, indent=2))
    print("Arms:", ", ".join(arms.keys()))
    print("Wrote", out / "m9_ablation_matrix.json")


if __name__ == "__main__":
    main()
