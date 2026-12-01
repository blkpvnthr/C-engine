# ATPI (M9) — Limitations & Preserved Negative Findings

ATPI is a research system. Its primary scientific result is **negative**, and that result is preserved
here deliberately (CLAUDE.md: *prefer rejection over false confidence*).

## Scientific limitations (what ATPI did NOT establish)
1. **No economic edge.** On genuine SIP data across every evaluation split (dev, chronological
   holdout, cross-sectional generalization, sealed symbol+time OOS), **cash/NO_TRADE dominates** all
   active arms. Barrier-clf top-decile net expectancy is negative on every split and in all 5
   walk-forward folds (mean −0.00092). This reproduces the M8 finding on a larger, fresher universe.
2. **Representation adds nothing (H1 REJECTED).** The temporal autoencoder reconstructs genuine
   structure (recon skill +0.32) but its embedding adds **+0.0002** AUC over existing features — no
   material predictive information.
3. **Barrier-order ≠ return edge.** Models predict favorable-before-adverse with AUC ≈ 0.71, but this
   is **volatility selection**: forward-return rank-IC ≈ 0 and R² < 0. High AUC is not alpha.
4. **The lone nominal gate pass is noise.** One arm passed on the holdout split with only 43 trades;
   it fails on the sealed independent cohort and in all walk-forward folds. With 12 gated configs
   examined, this is multiple-testing noise, not an edge.

## Data limitations
- **L1 microstructure INSUFFICIENT_DATA:** only ~3 days of genuine SIP quotes/trades on disk →
  ATPI-12 cannot be economically evaluated (infrastructure built; forward accumulation required).
- **Consumed holdouts:** the M7 5-symbol and M8 26-symbol cohorts are permanently consumed; Gate G
  relies on the newly-acquired sealed cohort, a few of whose symbols have short spans (partial
  INSUFFICIENT_DATA).
- **Schema evolution:** live-engine partitions ≥ 2026-11-23 drop `timeframe`; they are excluded from
  training (not assumed 1Min) pending canonical normalisation.

## Engineering scope limitations (Priority-1/2, not yet done)
- Primary slice is **5Min, horizon 12 bars (60 min), window 20**. Multi-timeframe fusion, additional
  horizons, session-aligned higher-TF candles (`aligned_bars`), TCN/masked-pretraining/attention
  encoders, autonomous pattern clustering + persistent registry, regime MoE, cross-asset factor
  controls, contextual bandits / offline RL — all are extensible and currently **DEFERRED**.
- The encoder is a flattened-window MLP autoencoder (Stage B), not a causal TCN (Stage C).

## Safety boundaries (intentional, not limitations to remove)
ATPI is shadow-only with no order/broker/risk surface; the native RiskEngine remains the sole
authority; the −0.5% protective exit + 5-second backstop are unchanged; live-capital is disabled;
frozen economic gates (`22136c42daa0c109`) are unchanged. NO_TRADE remains the economically-preferred
policy until an arm passes those gates on genuinely independent forward evidence.
