# Market Research V11.2 M0/M1 — frozen-policy evaluator

This is a separate evaluation-only release, not a new trainer. It reads the original V11.1 Python modules and patched V10 ledger from the installed market_research tree, using the exact source hashes in the original V11.1 manifest. No old file is replaced. Requires the original run's market_store (not just the checkpoint backup). Use only a trusted locally generated checkpoint because torch.load uses weights_only=False. It imports only the online Q and actor weights; replay/optimizer state is not restored into a trainer. No brokerage connectivity. No new data downloads.

## Usage (from ~/C-engine, activated existing venv)

```bash
unset PYTORCH_ENABLE_MPS_FALLBACK
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1 OMP_WAIT_POLICY=PASSIVE
RUN=market_research/results_v11_1/20261212T145600Z
OUT=market_research/results_v11_2/v11_1_control_batch44
python -u market_research/research_v11_2/evaluate.py --source "$RUN" --output "$OUT" --control-log market_research/checkpoints/v11_1_control/v11_1_full_runtime.log --parity-only
python -u market_research/research_v11_2/evaluate.py --source "$RUN" --output "$OUT" --control-log market_research/checkpoints/v11_1_control/v11_1_full_runtime.log
```

Use exactly the same arguments on restart (remove --parity-only for simulation). Do not run two writers into the same output directory. If parity fails, inspect the exception; try --batch-size 8 with a new output directory, then 1 if necessary. Batch 1 isolates the effect of the hold shortcuts and shared feature cache; no automatic CPU fallback. --cpu-test is allowed only together with --parity-only and requires a separate output path. --no-pyfolio omits only native tear sheets, not FIFO and Bayesian reporting. --parity-sessions defaults to 2. The control log is optional but strongly recommended: completed original scenarios are matched after both partitions and a discrepancy blocks COMPLETE. Do not edit or relax provenance/threshold checks just to force a pass.

## What is optimized
- Shared session market feature construction and one device-resident market tensor per active session.
- Batched deterministic Q/actor inference, independent masks and account states.
- Hold-only actions skip neural inference. Initially flat accounts already halted at the original drawdown limit skip the entire minute loop; no trades are invented. Exact shortcut parity is checked against full minute simulation.
- Original single-account CPU FP64 ledger and original ATLAS accept/hold logic remain unchanged; no vectorized ledger rewrite in this milestone. External ATLAS commands rejected.
- Session-level atomic progress records include actual audit fills for original selected audit configurations. Restart reconstructs equity/peak histories from these records. Reports are generated after simulation. Hashes bind checkpoint, cache inputs, original source and evaluator; V10 hashes record current sources, not independently attested historical versions.
- Parity gate compares scalar and batched actions, fills, continuous parameters (2e-5 absolute), equity/fees ($0.01 + 1e-7 relative), fill quantity (2e-6 absolute + 2e-5 relative), exit events and terminal flatness on initial validation sessions. GPU batch arithmetic is not necessarily bitwise identical. Sample parity does not guarantee every later trajectory matches; control log comparisons check final equity of prior completed scenarios with $0.01 + 1e-7 relative tolerance.

## Outputs
manifest.json, parity.json, sessions/{validation,evaluation}/<id>.json, economic_registry.json, optional control_comparison.json, rl_trade_audit/, COMPLETE.json. No completion marker on failed parity. Restart does not repeat completed session simulations, but regenerates summary reports. Initial file hashing and checkpoint loading can take time; no benchmark speedup is asserted for the actual Mac until measured.

## Scope
Original fees, long-only constraints, trained policy, data and chronological compounding retained. Zero-cost training, distributional critics, variance optimization, theoretical average, new ATLAS and parallel training are later milestones. No fresh evaluation or live certification.

Tests: `python -m unittest discover -s market_research/research_v11_2/tests -v` (requires original patched V11.1 and V10 directories). CPU synthetic tests were run in the build environment using archived sources with the pending-volume and FIFO dust fixes. Native MPS, real checkpoint/cache import and historical control parity must be tested on the user's machine.
