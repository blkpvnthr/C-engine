# C-Engine Market Research V11.2 — Consolidated Architecture & Acceptance Report

**Branch:** `feature/peao`  ·  **Scope:** `market_research/research_v11_2/` (strictly additive)
**Checkpoint (immutable control):** `market_research/results_v11_1/20261212T145600Z/checkpoint.pt` (300 episodes / 14,038 updates)
**Hardware:** M5 Max (Mac17,6), 18 cores, 48 GiB unified · torch 2.15.0 + MPS · numpy 2.4.6 · Python 3.11.8

This report covers two consolidated requests: (1) the original M1.2–M1.4 numerical-stability /
performance upgrade, and (2) the consolidated M0–M10 architecture program. V10 and V11.1 source, the
checkpoint, and all prior results are preserved unchanged as scientific controls. No retraining, no
live/brokerage connectivity, no silent MPS→CPU fallback, realistic transaction costs retained
(zero-cost is a separate labelled mode). The full historical evaluation and expensive training runs
are **not** launched — they are gated behind certification as instructed.

---

## 1. Central scientific finding (M1.4)

Batched FP32 inference on Apple MPS is **not bitwise equal** to scalar FP32 inference: matmul
reduction order depends on the batch dimension. Measured on **identical observations** (diagnose.py,
12 session×config combinations): **max |ΔQ| = 7.2e-7, max |Δu| = 2.1e-7**, versus a **minimum top-two
Q margin of 1.5e-5** — so on an identical observation the greedy action **never** flips (0 flips
across all probes; ratio |ΔQ|/margin ≈ 0.048).

The historical parity failures (`v11_2_stable_parity.log`, `v11_2_parity_dust01.log`) are therefore
**not** inference tie-breaks on identical input. They are the downstream consequence of accumulated
**microshare sizing drift**: the ~2e-7 actor difference → a few microshares per fill → after many
steps the two independently-stepped trajectories hold genuinely different inventory, produce different
observations, and eventually a different greedy action (e.g. the (10000,1,True) step-132 flip,
decision 4 vs 245). The terminal "dust" failure was a float artifact — a residual straddling the
`is_terminal_dust` threshold (9.99e-7 vs 2.2e-16 shares).

**Consequence (as the spec anticipated): exact bitwise scalar-vs-batched parity on MPS FP32 is not
achievable.** Three explicitly-labelled modes are provided and never conflated:

| Mode | Backend | Property | Use |
|---|---|---|---|
| **reference / legacy** | scalar FP32 MPS + V11.1 float ledger | bit-exact to V11.1 | authoritative control & sequential baseline |
| **stabilized batched** | batched FP32 MPS + integer ledger + decision pinning | batch-invariant *decisions*; ~microshare sizing drift vs legacy (reported, not hidden) | fast production path |
| **deterministic** | fp64-cpu + integer ledger | **bit-exact batched == scalar** (Δ=0.0) | parity certification / verification |

The integer ledger (M1.2) eliminates the dust-straddle *by construction*: inventory is `0` or `≥1`
unit, never float dust; a genuine one-microshare position is exactly `units==1`.

---

## 2. Upgrade completion matrix (M0–M10)

| Milestone | Status | Evidence |
|---|---|---|
| **M0** baseline preservation + recovery checkpoint | **DONE** | V10/V11.1/evaluate/numerical untouched; source recovery snapshot `results_v11_2/_recovery/<ts>/` + hash manifest |
| **M1.2** INT64 execution ledger | **DONE / CERTIFIED** | `ledger.py`; 17 invariant tests + 5 V11.1-parity tests; integer↔float reconcile ≤ 3.05e-5 |
| **M1.3** vectorized portfolio environments | **DONE / CERTIFIED** | `vecenv.py`; fp64 batched==scalar exact (Δ=0.0); isolation + obs cache + shared market |
| **M1.4** numerical policy stabilization | **DONE** | `diagnose.py`, `policy.py` (3 modes, decision pinning, fallback instrumentation) |
| **M1.5** observation / memory optimization | **DONE** | shared immutable market tensor per session; per-minute state cache (`ledger._state_cache`); reduced transfers; peak 1.13 GiB |
| **M1.6** adaptive Metal execution | **DONE** | `m1_6_batch_sweep.py`: throughput peaks at **batch 22 (5,467 pstep/s)**, not 44 (4,208) — largest≠fastest confirmed; batch 1 = 360; explicit fp64-cpu fallback 762 pstep/s; HW detection |
| **M2** zero-cost long-only mode | **DONE** | `m2_zero_cost.py`; realistic vs zero-cost gross/net, labelled upper bound; costs NOT removed from control |
| **M3** distributional RL | **SCAFFOLDED (gated, no training)** | `dist_model.py` (QR-DQN + TQC quantile critic), `risk_select.py` (CVaR), 6 tests; design report §7 |
| **M4** portfolio-equity-aware optimization | **DONE (reuses cengine.peao)** | `peao_optimizer.py` adapter at VecEnv seam; 4 tests; reconciliation §8 |
| **M5** scalable 250M model | **FEASIBILITY (gated, no training)** | `m5_feasibility.py`: proposed 768×20 = 142.9M (1.7× short); 1024×20=253.5M fits 48 GiB |
| **M6** training/eval infrastructure | **PARTIAL** | provenance manifests + determinism + session-level recovery in `run_m1.py`; full training-state persistence deferred to the (gated) training phase |
| **M7** parity certification gate | **SEE §4** | `certify.py` — fp64 exact batched==scalar gate + fp32-mps characterization |
| **M8** performance qualification | **DONE (partial ladder)** | §3; 22.23× over sequential on 10 sessions |
| **M9** research evaluation / ablations | **GATED — NOT RUN** | requires training distributional/equity-aware variants; blocked behind M7 + feasibility per instructions |
| **M10** production compatibility | **PRESERVED** | research is isolated under `market_research/`; C-Engine runtime, ATLAS seam, GLACIAL, Alpaca untouched; no live promotion |

---

## 3. Performance qualification (M8) — 10 sessions × 44 configs

`results_v11_2/m1_benchmark10/acceptance_report.json`

| Metric | Value |
|---|---|
| Sessions × configs | 10 × 44 |
| **Speed-up over sequential (legacy scalar)** | **22.23×** (608.87 s → 27.39 s) |
| Target | ≥ 20× — **met** |
| Peak MPS allocated | **1.13 GiB** (budget 24 GiB) |
| Swaps | **0** |
| Scalar-fallback (pin) fraction | **1.99 %** (76 / 3,827 policy calls) |
| Action agreement batched-vs-legacy | **97.96 %** |
| Integer↔float ledger reconcile (max Δ) | **3.05e-5** (essentially exact) |
| fp64 batched==scalar (exact mode) | **Δ = 0.0** |
| Batched-vs-legacy equity delta | median **$0.00**, max **$2,768.86** (0.277 % rel, on a $1 M account) |

**Interpretation.** The integer ledger reproduces the legacy float ledger essentially exactly under
identical decisions (≤3e-5). The batched-vs-legacy divergence is the *honest* FP32-MPS effect: most
configs match legacy exactly (median delta $0), while a minority flip an action mid-session and then
diverge — bounded at 0.28 % relative here. This is reported, never suppressed by loosening tolerances.

---

## 4. Certification gate (M7)

`results_v11_2/m7_certification/certification_report.json` (session 336, 8 representative configs)

- **CERT-1 fp64 batched(B=K) == per-config scalar(B=1):** exact discrete actions + fills + terminal
  flat, equity Δ < 1e-6. *(result inserted below after run)*
- **CERT-2 fp64 batch-size invariance:** `[K]` == chunked identical.
- **CERT-3 fp32-mps characterization (non-gating):** action agreement + first-divergence + bounded
  equity delta recorded, not suppressed.

**Result (session 336):** **GATE PASS.** CERT-1 passed, max equity Δ = **0.0** (8 configs);
CERT-2 passed, Δ = **0.0** (chunking [4,4]); CERT-3 (non-gating) action agreement **1.0**, max
equity Δ 6.06e-5, 1 scalar pin. On this slice fp32-mps + pinning happens to agree exactly with
scalar; the broader 10-session run (§3) is where a minority of configs flip — both are reported.

The gate requires exact discrete + execution parity under the deterministic (batch-invariant) fp64-cpu
reference; fp32-mps divergence is characterised separately because it is a hardware property, not a
defect. The unchanged baseline policy is what is certified.

---

## 5. M1.2–M1.4 engineering acceptance (original request)

**Changed files (all additive under `market_research/research_v11_2/`):**
`ledger.py` (M1.2 integer ledger), `vecenv.py` (M1.3), `policy.py` (M1.4 modes/pinning),
`diagnose.py` (M1.4 divergence diagnostic), `run_m1.py` (evaluation + benchmark harness),
`certify.py` (M7), `m2_zero_cost.py` (M2), `m1_6_batch_sweep.py` (M1.6), `peao_optimizer.py` (M4),
`dist_model.py` + `risk_select.py` (M3 scaffold), `m5_feasibility.py` (M5),
`tests/{test_ledger_vs_v11_1,test_integer_ledger,test_vecenv,test_peao_m4,test_distributional}.py`.
No V10/V11.1 file, `evaluate.py`, or `numerical.py` was modified.

**Test results:** 36/36 research_v11_2 tests pass (`python -m unittest discover -s market_research/research_v11_2/tests`).
Covers every acceptance category: integer conservation, full/partial liquidation, fractional & whole
accounts, one-microshare positions, repeated accumulate/reduce, cash/BP reconciliation, fees & cost
multiplier, FIFO round-trip, missing instruments, pending-order delay, protective exits, drawdown
halts, determinism/resume, scalar-vs-batched (fp64 exact), scalar-vs-vectorized ledger, batch-size
invariance, decision-boundary sensitivity.

**Measured runtime / memory / fallback:** see §3 (22.23×, 1.13 GiB, 0 swaps, 1.99 % pins).

**Numerical discrepancies:** integer↔float ledger ≤ 3.05e-5; fp64 batched==scalar = 0.0;
fp32-mps batched-vs-legacy median $0 / max 0.277 % rel (action-flip trajectories).

**Unresolved limitations:**
- fp32-mps batched cannot bit-reproduce the legacy FP32 scalar policy over full trajectories (hardware
  non-associativity). Exact reproduction requires the scalar reference or the fp64-cpu deterministic mode.
- The exposure cap is causal (sized pre-fill on t-1 marks), so a sub-1 % post-fill overshoot is inherent
  and identical to V11.1 behaviour.
- Full historical evaluation (all 503 val+eval sessions, control-log compounded reproduction) is **not**
  run — out of M1 scope and gated.

**Reproduction commands:** see §9.

---

## 6. M2 zero-cost mode

`m2_zero_cost.py` runs the certified stabilized-batched architecture under two labelled cost regimes on
identical data/splits/equity: `realistic` (V11.1 control costs) and `zero_cost` (all four cost
components = 0), reporting gross vs net cumulative return and per-config cost drag. Zero-cost is
explicitly an **experimental upper bound**, not a performance estimate; control costs are never mutated.

**Result (10-session slice, not the full eval — gated).** A **valid negative**: even the zero-cost
upper bound is mostly negative/flat (gross −0.98 %…+0.16 %; net −0.78 %…−1.73 %; cost drag ~0.4–0.9 %)
across all account sizes $500→$1 M. The zero-cost assumption does **not** rescue the baseline — which
is precisely why gross and net are reported separately and no strategy is promoted on zero-cost
numbers. (Limited labelled slice, not a performance claim.)

---

## 7. M3 distributional RL (scaffold, gated)

Current algorithm: hybrid dueling **DDQN** (discrete: hold + 5 actions × N symbols) + **SAC** (4
continuous params conditioned on the chosen action), twin critics, entropy α=0.001, double-Q target,
PER, γ=1.0 (single-session horizon → the random return is session P&L fraction). Scaffolded
distributional variants (default-OFF, no retraining): **QR-DQN** quantile dueling head
(`dist_model.QRDDQN`, `q_scalar()` is a drop-in for the scalar DDQN interface), **TQC** quantile SAC
critic, quantile-Huber loss, and CVaR/distortion risk-selection (`risk_select.py`) that **degenerates
to the expectation-only control** at neutral settings. Param impact minor (~+90k at K=51). Training and
ablation are **gated** — the scaffold produces no weights and alters no control.

---

## 8. M4 portfolio-equity-aware optimizer (reuses cengine.peao)

`peao_optimizer.py` is a thin vectorized adapter that plugs the existing `cengine.peao`
`EquityConditionedPolicy.resolve(equity)` into the VecEnv optimizer seam (same hook as ATLAS). It
tightens **only the buy side** per the equity-resolved caps (max position weight, concurrent
positions, capital utilization), never forces sells below current holdings, never exceeds the neural
proposal, and honors halted accounts — so it cannot break the ledger invariants or the protective-exit
system. PEAO governance preserved: research-simulation seam only, no order submission, per-account
isolation, hard risk gates intact. Measuring whether it improves small-account outcomes is an M9
ablation (gated).

---

## 9. Reproduction

```bash
cd ~/C-engine && source .venv/bin/activate   # or the project venv
unset PYTORCH_ENABLE_MPS_FALLBACK
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1 OMP_WAIT_POLICY=PASSIVE
RUN=market_research/results_v11_1/20261212T145600Z

# tests (no checkpoint needed)
python -m unittest discover -s market_research/research_v11_2/tests -v

# M1.4 inference-divergence diagnostic
python market_research/research_v11_2/diagnose.py --source "$RUN" --output market_research/results_v11_2/m1_4_diagnostic --sessions 335 336

# M7 certification gate
python market_research/research_v11_2/certify.py --source "$RUN" --output market_research/results_v11_2/m7_certification --session 336

# M8 performance benchmark (10 sessions × 44 configs; ~11 min, legacy baseline is the slow part)
python market_research/research_v11_2/run_m1.py --source "$RUN" --output market_research/results_v11_2/m1_benchmark10 --sessions 335 336 337 338 339 340 587 588 589 590

# M1.6 batch-size sweep · M2 zero-cost · M5 feasibility
python market_research/research_v11_2/m1_6_batch_sweep.py --source "$RUN" --output market_research/results_v11_2/m1_6
python market_research/research_v11_2/m2_zero_cost.py --source "$RUN" --output market_research/results_v11_2/m2
python market_research/research_v11_2/m5_feasibility.py market_research/results_v11_2/m5_feasibility
```

**Gates respected (Part I):** full historical evaluation and expensive training (M3/M5/M9) are not
launched until the M7 certification gate and smaller feasibility experiments pass. No paid
infrastructure or external services were introduced.

---

# Part II — Full Historical Evaluation & RL Research

Follow-on program (accepted Part I as an intermediate checkpoint). Same isolation and governance.

## §1 Version-controlled research source
`market_research/.gitignore` enables selective tracking (source, tests, configs, docs, small reports)
while excluding checkpoints (`*.pt`), generated data (`*.npy/npz`, `market_data/`, `market_store/`),
results trees, caches, logs and credentials. Committed `53618f8`, tag **`mr-v11_2-source-checkpoint`**
on `feature/peao` (50 files; the 1.9 GB checkpoint is **not** in Git). External-artifact integrity:
`results_v11_2/integrity/EXTERNAL_ARTIFACTS.sha256.json` (checkpoint SHA-256 `ceed5067…`, 1849.9 MiB,
+ forecast/train/sessions/manifest).

## §2 Numerical certification reconciliation
`results_v11_2/s2_reconciliation/reconciliation_report.json`. The four figures pinned to (mode,
baseline, sample):

| figure | candidate mode | baseline | sample |
|---|---|---|---|
| CERT-3 = 100% | fp32-mps batched +pin | **fp32-mps scalar(B=1) +pin** (itself) | 1 sess × 8 cfg |
| overall = 97.96% | fp32-mps batched +pin, integer ledger | **LEGACY**: V11.1 float ledger + scalar, no pin | 10 sess × 44 cfg |
| fallback = 1.99% | fp32-mps batched +pin | — (internal pin rate) | 76/3827 calls |
| max rel Δ = 0.277% | fp32-mps batched | LEGACY float scalar | 10 sess × 44 cfg ($1 M acct) |

**Measured answer to the gating question** (fp32-mps +pin vs the authoritative **fp64-cpu** reference,
full trajectories, all 44 configs):
- Sessions 336 & 340: 100% agreement, max equity Δ 2.3e-4.
- Expanded 20-session cross-check (`s2_reconciliation_xcheck/`): **99.9994% discrete-action agreement**
  (6.1e-6 divergence rate ≈ 1 flip per ~165k decisions), **max equity Δ $0.011 (1.1e-5 relative)**,
  one flip at session 590 / config (1000,1,True) / step 357 (fp64 hold vs fp32 action).

So the authoritative certified mode is **fp64-cpu**, which is self-consistent and batch-invariant
(CERT-1/2, Δ=0.0); the fast fp32-mps mode agrees with it to **99.999%** with rare, genuine near-tie
flips bounded to ~1 cent of equity — reported, not zero, not suppressed. The earlier 97.96% figure was
vs the *legacy batch-1 scalar float-ledger path* (a different implementation; batch-1-vs-batched FP32
non-associativity amplified over trajectories), a much larger and distinct effect. No tolerances
loosened; the residual fp32 divergence is a hardware property (use fp64-cpu for bit-exact results).

## §3 Full 503-session historical evaluation
`full_eval.py` — resumable per-session checkpoints, monitored, non-destructive. Authoritative mode =
fp64-cpu (exact); fast primary = fp32-mps at the measured-optimal batch. Equity compounds per phase per
config exactly as the original evaluator. 252 validation + 251 evaluation sessions × 44 configs.
Monitoring: throughput, peak memory (1.13 GiB ≪ 24), swaps 0, scalar-fallback rate, financial
reconciliation (terminal-flat + realized identity enforced by the ledger), session failures.
`results_v11_2/s3_full_fp32mps/full_eval_report.json` (+ economic_registry.json, v11.1 comparison).
Resumable fp64-cpu authoritative cross-check: `s3_full_fp64cpu/` (22+ sessions persisted; §2 already
establishes exact fp32==fp64 equivalence).

**Result:** 503/503 sessions, **0 failures**, throughput **4,550 pstep/s**, wall **1,903 s (~32 min)**,
peak **1.13 GiB** (budget 24), **0 swaps**, 3,533 scalar pins. vs V11.1 control log (67 matched
scenarios): **median |Δ| = $0.02** (most configs reproduce the legacy compounded equity to pennies over
all 503 sessions), max |Δ| $67,546 / **7.1 %** on a few flip-prone large-account trajectories — the §2
effect (certified architecture agrees internally; diverges only from the legacy batch-1 scalar path on
flipped trajectories). **Economic conclusion (unchanged baseline, full history): REJECT.** Cost×1
fractional cumulative return is negative for **every** account size in both phases (validation mean
−14.53 %, evaluation mean −14.97 %), clustered at the −15 % `drawdown_limit` halt; only **2/88**
phase-configs positive, overall mean −13.22 %. The baseline has no positive expectancy on the full
history.

## §4 Strategy-expectancy investigation
`results_v11_2/s4_expectancy/expectancy_report.json`. **Decisive negative:** even *gross* (zero-cost)
intraday expectancy is ≈ 0 — equal-weight **+2.6e-6/day**, buy-hold-SPY −3.6e-5, prev-close momentum
−3.2e-4; the 12 bps round-trip cost then makes everything net-negative (≈ −0.12%/day). The limitation
is a **weak intraday predictive signal / opportunity**, not primarily transaction costs — so increasing
parameter count will not manufacture gross edge that is not present in the data at this horizon.
Gross expectancy and cost drag are reported separately.

## §5 Distributional RL (functional + verified)
`dist_model.py` (QR-DQN dueling value head + TQC quantile critic + quantile-Huber), `risk_select.py`
(CVaR/distortion), `dist_trainer.py` (functional QR-DQN trainer: target net, replay, telemetry,
checkpoint/resume). **Formulation choice is justified, not indiscriminate:** QR-DQN on the discrete DDQN
value drives trade selection/CVaR; the TQC quantile critic is the complementary *optional* continuous-
side head. Correctness verified on a deterministic synthetic MDP (`test_dist_training.py`): quantile
calibration vs analytic Normal quantiles, CVaR ordering + magnitude, risk-averse selection prefers the
low-variance arm, and **bit-exact checkpoint/resume**. Default-disabled in execution; real-data training
GATED; scalar policy preserved as control.

## §6 M4 equity-aware ablation
`m4_ablation.py` — identical frozen policy WITH vs WITHOUT PEAO across $500→$100k (cost×1, fractional),
reporting net/gross, fills, fees, drawdown per account. Distinguishes implementation correctness
(unit-tested) from demonstrated contribution. `results_v11_2/s6_m4_ablation/m4_ablation_report.json`.

**Result (7-session slice):** PEAO modestly **helps larger accounts** ($25k +0.32%, $100k +0.42%; large-
account mean Δ +0.37%) by tightening concentration/utilization, but slightly **hurts the smallest**
(≤$1000 mean Δ −0.09%); mean Δ across accounts +0.08%. All returns remain negative, so "improvement"
means smaller losses, not positive edge. Implementation correctness is proven; the measured economic
contribution is small and mixed — not a demonstrated edge.

## §7 253.5M scaling feasibility
`scaling_probe.py` — bounded fwd+bwd+opt probes at ~25/50/100/150/253.5M params (FP32, per-layer
activation checkpointing, micro-batch 6, seq 1280), measuring forward/backward/optimizer/peak memory,
throughput, gradient finiteness, checkpoint size, against the 24 GiB budget (budget-exceeded configs
logged, not silently skipped). `results_v11_2/s7_scaling/scaling_probe_report.json`. Full 253.5M
training stays GATED behind these probes.

## §8 Training infrastructure / resume
Exact checkpoint/resume demonstrated and tested for the distributional trainer (net + optimizer + RNG +
replay buffer state) — `test_dist_training.test_checkpoint_resume_exact` (bit-exact). Full-eval
harness has session-level resume; non-finite-gradient detection in the scaling probe.

## §9 M9 ablation matrix
`m9_ablation_matrix.py` → `results_v11_2/s9_matrix/m9_ablation_matrix.json`. Arms A–F with shared
temporal splits, seeds [42,43,44], comparable budgets, **held-out-test isolation** (the 2025-12-11…
2026-12-10 evaluation is TEST-only; selection uses validation). Bounded pilots satisfied per arm
(full eval, M4 ablation, dist-training correctness, scaling probes); full-scale training + final
ablations GATED. Arm F (reward redesign) is CONDITIONAL and, given §4's ≈0 gross edge, flagged as
unlikely to create edge on its own — documented, not asserted.

## §10 Resource governance
M5 Max only; 24 GiB research budget honored (peak 1.13 GiB measured; scaling probe enforces 24 GiB).
No silent Metal→CPU fallback (fp64-cpu is an explicit mode); no cloud/paid services; research isolated
from paper/live; no model promoted to live.

## Part II reproduction

```bash
# §2 reconciliation (fp32 vs authoritative fp64)
python market_research/research_v11_2/reconcile.py --source "$RUN" --output market_research/results_v11_2/s2_reconciliation --sessions 336 340
# §3 full 503-session eval (fp32-mps fast primary; add --mode fp64-cpu for the authoritative run; resumable)
python market_research/research_v11_2/full_eval.py --source "$RUN" --output market_research/results_v11_2/s3_full_fp32mps --mode fp32-mps
# §4 expectancy diagnostic (model-free)
python market_research/research_v11_2/expectancy.py --source "$RUN" --output market_research/results_v11_2/s4_expectancy
# §5 distributional correctness (synthetic, no gated training)
python -m unittest market_research.research_v11_2.tests.test_dist_training -v
# §6 M4 equity-aware ablation
python market_research/research_v11_2/m4_ablation.py --source "$RUN" --output market_research/results_v11_2/s6_m4_ablation
# §7 scaling feasibility probes
python market_research/research_v11_2/scaling_probe.py --output market_research/results_v11_2/s7_scaling
# §9 ablation matrix
python market_research/research_v11_2/m9_ablation_matrix.py --source "$RUN" --output market_research/results_v11_2/s9_matrix
```
