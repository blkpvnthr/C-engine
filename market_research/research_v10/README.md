# Market Research v10 — equity-aware historical replay

Offline research only. Never connects to Alpaca or any broker. Separate from v6–v9.1; inputs are read-only. Default run uses the user's v9.1 run `20261212T114532Z_d32723` and v6 run `20261212T065600Z_b3b5c6`. It also needs v9's OOF source files referenced by the v9.1 manifest, the raw `market_data/*.csv` and `*.source.json` files. No downloads. All output is written to a new `results_v10/<run-id>` directory.

## Run from C-engine root

Extract the archive inside `market_research` (it contains `research_v10/`).

```bash
source market_research/.venv/bin/activate
unset PYTORCH_ENABLE_MPS_FALLBACK
python -m pip install -r market_research/research_v10/requirements.txt
python -m unittest discover -s market_research/research_v10/tests -v
python -u market_research/research_v10/research.py --smoke
/usr/bin/time -l python -u market_research/research_v10/research.py 2>&1 | tee market_research/v10_runtime.log
```

`--smoke` limits replay to the first three sessions per partition, but still verifies the full partition's source shards; it is not a full historical run. An optional `--config path.json` changes the configuration. CLI requires MPS and rejects silent fallback. CPU is an explicitly designated reference/test backend, not automatic fallback.

## Default experiment grid

50 symbols in source order. Five representations: refit_qubo_8, balanced_16, qubo_16, mi_64, raw. Eleven fixed equities: $500, $821, $1k, $2.5k, $5k, $10k, $25k, $50k, $100k, $250k, $1M. Eight strategies; 1x/2x cost stress; whole and fractional shares. 352 parallel account configurations per representation per partition, 1,760 across representations, 5,280 across train/validation/evaluation. Accounts are independent hypothetical ledgers, not competing for shared liquidity. Training episodes for V11 may use log-uniform random starting capital; the fixed benchmarks do not randomize equity.

## Timestamp contract and integrity

v6 bars are stamped by minute OPEN; v9.1 features are stamped at completed-bar END. At decision timestamp t the last visible close and volume are bar t-1 minute; default action executes at the open of bar t+1 minute, not t or the previous close. Target shares and participation allowance use the known prior close/volume. The actual execution open and affordable cash determine realized fills. No future OHLC high, low, close or volume is used for sizing the submitted action. A missing execution bar cancels that fill, not a future-price search. No forward-fill of market features. Unknown feature values are zero with explicit masks. Trading only on observed asset timestamps. Held assets lacking a required mark cause a fail-closed error.

Raw file and metadata SHA-256 are checked against the v6 source manifest; SIP required. OOF hashes are checked against the v9.1 source audit, and each v9.1 export is reconstructed from OOF features plus the frozen scaler. Shard names, dimensions, exact timestamps, phase, fingerprint, cutoffs, mask, feature ordering and partition boundaries are checked. Identical observation availability grids are required across representations. All source inputs are kept unchanged.

The existing observation grid is usually 5-minute and ends well before the market close because v6 required all forward horizons to fit within the session. It is NOT a full-market observation stream. The environment monitors completed minute marks between decisions; actions cannot be taken outside the grid except scheduled terminal liquidation. The original complete-session and label-availability filters are ex-post dataset selection; validation-selected features are retrospective. Therefore this is not a point-in-time investable universe or fresh policy evaluation. No claim of look-ahead-free universe selection or independent certification is made.

## Ledger and execution assumptions

* FP64 NumPy batched cash/position ledger, average-cost basis, realized/unrealized P&L, cash and buying power, equity, exposure and drawdown. Long-only, no leverage/shorting, no margin. Inverse ETFs may be bought as long positions if present. Accounts independently consume simulated liquidity.
* Action is a matrix `[batch, assets]` of desired long weights. Clip each to `max_weight` (20%), scale the tradable budget to `max_exposure` (95%) after reserving exposure of unobserved holdings. Unobserved holdings are held unless a risk halt requests liquidation. These are **target** caps, not guarantees after gaps or partial fills.
* Default IOC orders execute one minute after observation. Cap by 1% of the prior completed minute's volume (a proxy, not actual available depth). Sell before buy; pro-rata cash scaling, floor to whole shares or six fractional decimal places, min order $1, allow small full exits. Unfilled quantities are canceled. No queue, limit-order or order-book model.
* Simulated costs per side: half spread 2 bps + slippage 3 bps + 10 bps times sqrt(quantity / max(known volume,1)); commission 0 bps. All configurable and stressed by 2x. Not calibrated quotes. Prices may differ from recorded OHLC due to assumed costs.
* Default buying power does not reuse sale proceeds within a session. All cash is treated as available at the next replay session, a simplified settlement convention (not a historical T+1/T+2 rule engine). `reuse_sale_proceeds=true` permits immediate recycling as a research scenario.
* Minute-close mark paths update high-water equity and drawdown. A 15% drawdown latches a halt during the session; new buys are blocked and liquidation requested at the next executable decision. It is not a guaranteed stop-loss, since price gaps, liquidity caps and gaps in the action grid can delay exits. Peak equity carries across sessions in a partition; halt re-evaluates at next session start.
* Every episode is flat at the scheduled final-minute OPEN (15:59 Eastern on normal days). Terminal liquidation is explicitly uncapped by participation, includes modeled costs, and fails if held asset prices are missing. This is a **liquidation assumption**, especially optimistic for large portfolios; terminal turnover is reported separately. No overnight positions, corporate action ledger, dividends, financing, borrow, real settlement, taxes or market-depth simulation. Baselines compound net daily equity within each partition, independently reset between partitions.
* Terminal cash change must reconcile to realized P&L; cash/buying power cannot go negative. Reward is `log(E_next/E_previous) - lambda*drawdown - gamma*turnover/E_previous`. Costs already reduce equity, no double-counting. Drawdown penalty per decision is configurable; last decision can cover a longer interval than other decisions.

## Eight baselines

Cash; capped SPY intraday target (NOT overnight buy-and-hold); equal weight; 15-minute momentum; negative 15-minute return mean reversion; inverse realized volatility weighting (not a covariance-targeted volatility strategy); feature-activity tilt (inverse volatility multiplied by exp(-standardized 1m range)); ridge_5m (representation-dependent signed-return predictor).

Fixed rule parameters are not tuned on validation/evaluation. Ridge uses each representation's feature values AND availability masks. Its target is 5-minute return between delayed execution opens. Fit sufficient statistics on completed training sessions, start with cash during the first 20 training sessions, refit every 20 sessions, then freeze the final training fit before validation/evaluation. MPS matrix products with FP64 CPU accumulated statistics and ridge solve; target predictions are clipped to positive excess over nominal round-trip spread/slippage/commission. This simple baseline is not an RL policy or economic proof. Feature-activity uses the same range feature in all five candidates, so most price-based baselines should agree across representation runs. Differences due to actual representations are primarily evaluated via ridge, then via future policy ablations.

Regime registry uses the median available instrument 1m return volatility at decision time and v9.1 tercile thresholds. It records conditional log return, turnover and reward totals; this is a market-level classification, not the original instrument-level supervised regime score. Terminal intervals can be longer than five minutes.

## V11 interface

```python
import sys
sys.path.insert(0, 'market_research/research_v10')
from training_interface import training_environments
import torch
for env in training_environments(representation='balanced_16', batch=32, seed=42):
    obs = env.observe()
    while not env.done:
        # Replace this zero target with a trained policy.
        action = torch.zeros((env.B, env.N), device=env.device)
        obs, reward, done, info = env.step(action)
    break
```

`obs['market']` is `[B,N,2K]` (standardized feature vector followed by availability mask), `asset_state` is `[B,N,7]`, `portfolio` is `[B,15]`, `tradable` is `[B,N]`; timestamp is integer UTC nanoseconds. Tensors are FP32 on specified device, reward and info are NumPy FP64 host values; `done` is a shared bool for the synchronized session batch. Instantiate a new environment to reset. `training_environments` only uses train partitions, yields independent session episodes with seeded log-uniform equity, randomized cost and fractional mode. No RL training, Gymnasium adapter, vectorized independent episode clocks, multi-session trajectory stitching, replay buffer or transformer is included. Agent must respect environment state/masks. The seed does not imply bitwise identical GPU reductions across hardware.

MPS is used for policy-grid calculations, model sufficient statistics and RL observations. The full ledger and minute-level mark accounting deliberately remain on CPU FP64. This is batched CPU simulation plus Metal numerical processing, not a fully GPU-native simulator. The 24 GiB check covers estimated loaded arrays and MPS driver allocation; it is not a hard process memory limit.

## Outputs

- `manifest.json`, `environment_schema.json`, `input_hashes.json`, `coverage.json` — provenance, source contracts and replay coverage.
- `economic_registry.json`, `benchmark_summary.csv` — net return, daily Sharpe/Sortino (zero risk-free assumption), minute-close/decision drawdown, execution costs, turnover, fills, rejections and reward by configuration.
- `<representation>_<partition>_daily.json.gz` — daily equity and accounting summary, configuration order in manifest. No individual order-level fill log in this version.
- `ridge_registry.json`, `<representation>_ridge.npz` — frozen training-only baseline coefficients.
- `regime_registry.json` — market-level decision regime results.
- `runtime_registry.json`, `COMPLETE.json` — completed scope and backend. Always exploratory, not certified.

## Verification

CPU unit tests, including a synthetic end-to-end adapter using source hashes, actual replay timestamp conventions and export parity, are included. The supplied actual v6/v9.1 metadata was checked for source fingerprint, 50-symbol coverage, all five feature orders, regime feature presence and all 246 non-pretraining shard names. Real market CSVs, OOF shards and RL exports are on the user's machine and were not available for full historical execution here. MPS parity test is skipped where Apple hardware is unavailable. No evidence of profitability or policy optimality until actual replay and future fresh-data evaluation.

### Execution hotfix (v10.0.1)
Prevents fractional quantity rounding from overselling an accumulated FP64 position by one ULP. Quantization cannot increase a requested quantity; sells are capped again at actual holdings. Invalid inputs and nonfinite ledger state fail closed. Cash and P&L invariants remain in force. Includes deterministic fractional-rounding regression and 500-step stress tests. Full historical replay and Apple MPS execution still require local verification.
