# V12 Level 1 Microstructure Architecture

Third foundational component of V12 (with conditional statistics + theoretical-average campaigns).
Strictly additive under `research_v12/microstructure/`; reuses the certified V11.2 execution core and
the V12 statistical/campaign engines. **Level 1 only — no Level 2 depth is ever inferred.**

## Pipeline
1. **Ingestion** (`ingestion.py`, L1-M1) — resumable, paginated, rate-limit-aware Alpaca SIP quote/trade
   backfill → partitioned zstd Parquet under `market_data/{quotes,trades}/`; checkpoints, dedup,
   checksummed manifests, provenance. Requires credentials; **currently BLOCKED** (see acceptance report).
2. **Quote state** (`quote_state.py`, L1-M2) — NBBO reconstruction; validity / locked / crossed / stale
   flags; backward-looking as-of joins.
3. **Feature extraction** (L1-M3) — `imbalance.py` (QI), `microprice.py`, `order_flow.py` (event-based
   OFI, Cont–Kukanov–Stoikov), `trade_classifier.py` (Lee–Ready + confidence labels), `liquidity.py`
   (spread/depth/resilience proxies), `price_impact.py` (forward-return predictive skill).
4. **Multiscale aggregation** (`aggregation.py`) — trailing {1s,5s,15s,30s,1m,5m} causal windows →
   latest/mean/var/change/persistence/acceleration + validity masks. 24 base × 6 windows = 144 candidate.
5. **Normalization** (`normalization.py`) — training-partition-only statistics.
6. **Encoder** (`encoder.py`, L1-M6) — causal dilated-TCN + gated feature selection + masked multiscale
   pooling → 64-dim latent; feeds QR-DQN value head, TQC SAC critics, ATLAS. Does not force the RL net
   to process raw ticks.
7. **Integration** — adds observation branch 15 (microstructure latent) to the V12 schema
   (`INTEGRATED_RL_OBSERVATION_SCHEMA.json`); conditions campaign tester/expand/reduce/reaccumulate/exit;
   auxiliary forecasting heads (midpoint/executable direction, spread expansion, liquidity deterioration,
   target attainment, adverse selection) at 1s–15m horizons; daily P&L remains the primary RL objective.

## Causality & integrity
All joins backward-looking; windows strictly before the decision timestamp; trades never matched to
future quotes; stale/locked/crossed excluded; predictive skill measured vs future returns; unavailable
data carried as explicit validity masks (never fabricated). Verified by 12 synthetic tests
(`tests/test_microstructure.py`). Realistic execution uses actual executable quotes + a documented
slippage/impact model; queue positions and passive-fill assumptions are never invented.

## Gate
Level 1 integration and training are gated on (a) real SIP tick coverage (currently unavailable) and
(b) the V12 directional-edge gate (not met on minute bars). Reported, not bypassed.
