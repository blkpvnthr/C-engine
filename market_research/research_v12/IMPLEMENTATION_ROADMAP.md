# V12 Implementation Roadmap

Dependency-ordered. ✅ done · ◻ scaffolded/gated · ⛔ gated-not-run.

| M | Milestone | State | Gate to advance |
|---|---|---|---|
| M0 | Repo/research audit + V12 structure | ✅ | — |
| M1 | Numerical execution certification | ✅ (V11.2 reused) | fp64 batched==scalar Δ=0; 40 tests pass |
| M2 | Statistical intelligence engine | ✅ | registries + PIT snapshots emitted |
| M3 | Feature optimization & registry | ◻ | **directional edge gate (M2) — NOT MET** |
| M4 | Campaign management (theoretical average) | ✅ | 7 TDD tests |
| M5 | Zero-cost long-only env + inverse ETFs | ✅ | reuses V11.2 ledger; TRAINING_CONFIG.json |
| M6 | Distributional DDQN/SAC + ATLAS | ◻ | edge gate |
| M7 | Integrated training architecture | ◻ | edge gate + M6 |
| M8 | Smoke training | ◻ | dist correctness verified (V11.2); run on edge |
| M9 | Pilot training (multi-seed, bounded) | ⛔ | edge gate |
| M10 | Full training | ⛔ | all acceptance gates |

## Critical gate
**Economic directional edge.** Measured OR-breakout continuation ≈ 51.04% (n=35,619), +3.7 bps signed
remaining return, best simple conditional ≈ 52% — economically negligible vs costs. Until a genuine
conditional edge is demonstrated on a **future untouched holdout**, M3/M6–M10 remain gated. This is the
falsification-first blocker reported (not bypassed) per the spec.

## When the gate is met (ready-to-run path)
1. M3: run feature optimization (CMI/SHAP/LASSO/QUBO/walk-forward) against the *directional/economic*
   objective; produce OPTIMAL_DDQN_FEATURES.json / OPTIMAL_SAC_FEATURES.json.
2. M6: instantiate QR-DQN/TQC on the 14-branch observation (reuse dist_model/dist_trainer/risk_select).
3. M8 smoke → M9 pilot (seeds 42/43/44, bounded, zero-cost) → ablations A–M (§17) → M10.
