# Theoretical-Average Campaign Management — Specification (V12 M4)

Implemented in `research_v12/campaign.py`, verified by `tests/test_campaign.py` (7 tests).

## State (per active campaign, from ACTUAL executed fills)
- **Q** remaining position quantity (shares)
- **A** ordinary weighted-average inventory cost
- **R** cumulative realized net campaign P&L (realized at average cost on each sell)
- **C** estimated remaining liquidation cost (consistent with the execution-cost model; 0 under zero-cost training)
- **B** theoretical campaign break-even

## Core identities
```
B = A − (R − C)/Q
Campaign P&L at liquidation price P  =  R + Q(P − A) − C
```
- Liquidating the entire remaining Q at **B** yields **zero** total campaign P&L (verified, C=0).
- Full liquidation reconciles `closed_realized` to the pre-liquidation `campaign_pnl(price)` (verified).
- The theoretical average is **undefined** when the campaign is closed (Q = 0).
- For price-dependent liquidation costs, B is solved consistently with the cost model rather than treated as exact.

## Accounting rules (enforced)
- Realized P&L accumulated once, at average cost, on sells — no double counting of profit, cost, or basis.
- Long-only: selling more than owned raises (fills are ledger-validated; an oversell signals a caller bug).
- Uses executed fills, never proposed orders.

## Observation features (RL input only — see CAMPAIGN_OBSERVATION_SCHEMA.json)
Tester / core / tactical inventory, A, B, R, unrealized, total P&L, realized-per-remaining-share,
distance-from-break-even, additions/reductions, campaign MFE/MAE, profit giveback, downside exposure.

## Reward policy
A declining theoretical average is **never** rewarded directly (that would reward turnover or
reward-accounting exploitation). A profit-funded position is **not** treated as risk-free: downside
exposure = Q·price is a tracked observation, distinct from break-even. Economic value (reconciled
equity change) is the only reward.
