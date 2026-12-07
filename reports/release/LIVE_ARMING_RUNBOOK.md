# account02 LIVE Arming Runbook — "prepared to the line"

**Prepared:** 2026-12-05 (market closed). **Status: NOT ARMED.** Nothing in this session enabled
live execution. The final arming step is yours (§ "Arm it" below) — the software cannot and did not
mint the risk-acknowledgment confirmations.

---

## 0. Read this first — the honest risk picture

- **No certified economic edge.** The walk-forward came back QUARANTINE. The system's own staged
  framework (`cengine/certification/live_framework.py`) gates `PILOT_TINY` behind
  `requires_economic_edge=True` — i.e. it will *refuse* a pilot without a certified edge, capping
  deployable capital at **1%** even when authorized. Putting real capital behind unproven edge is
  exactly what CLAUDE.md says to reject. If you arm anyway, treat it as a **capital-at-risk
  experiment**, not a profit strategy.
- **LIVE execution has never been observed.** No real fill, no live reconciliation against real
  fills, no 60-min live runtime, no live crash-recovery. The protocol in §2 produces that evidence.
- The **−0.5% protective exit and the native C++ RiskEngine remain the authority** in every mode and
  cannot be bypassed by arming.

## 1. What is verified NOW (safe, done this session)

| Item | Status |
|---|---|
| account02 software/pipeline functional parity with account01 | VERIFIED (186 multi-account tests; `trade2.py --validate` → READY) |
| Credential isolation (fail-closed, zero fallback to account01) | VERIFIED (`instance_config.py`; credential injection/leakage tests) |
| Read-only observation boundary (`ReadOnlyExecutionVenue`) | VERIFIED (mutation blocked before any network I/O) |
| Endpoint fail-safe (account02 never inherits account01's live URL) | VERIFIED (`instance_config.py:150`) |
| Live endpoint gate (3 strings) behaves as documented | VERIFIED offline (`tests/test_execution_safety.py`, 3 passed) |
| Full regression | VERIFIED (1858 passed / 20 skipped / 0 failed) |

## 2. Pre-arming LIVE operational acceptance — RUN AT MARKET OPEN (Mon 2026-12-07)

Do NOT arm for autonomous trading until these produce real evidence (directive §4/§11):

1. **Read-only LIVE connectivity** (no orders): set `ALPACA_TRADING_BASE_URL2=https://api.alpaca.markets`
   + real live `ALPACA_API_KEY2`/`ALPACA_SECRET_KEY2`, then `python -u trade2.py --status`.
   Confirm: authenticates, correct (masked) LIVE account number, `trading_blocked=false`, equity/cash sane.
2. **Controlled single live order** — one tiny marketable order (e.g. 1 share of a liquid name),
   observed end-to-end: submit → broker accept → fill → `apply_accepted_fill` → reconciliation →
   PnL. Verify every §5 field against Alpaca's own record. Then cancel/flatten.
3. **Reconciliation agreement** — confirm paper-replay vs broker state agree (this is what the
   `CENGINE_LIVE_RECONCILIATION_CERTIFIED` string attests; don't set it until you've seen it).
4. **60-min concurrent runtime** — `trade.py` (paper) + `trade2.py` (live) together: no duplicate
   orders, no cross-account contamination, no reconciliation divergence, stable memory.
5. **Crash-recovery** — kill during/after a live fill; confirm no duplicate order/fill/position on restart.

I can drive 2–5 with you when the market is open; say the word and I'll run the observed protocol.

## 3. Arm it — the exact "line" (YOU set these; I will not)

Once §2 passes and you accept the risk, in your own shell / `.env`:

```bash
# Real LIVE account02 API keys (NOT paper keys)
export ALPACA_API_KEY2=<live-key>
export ALPACA_SECRET_KEY2=<live-secret>

# account02 live endpoint (account02 never inherits account01's URL)
export ALPACA_TRADING_BASE_URL2=https://api.alpaca.markets

# The three endpoint risk-acknowledgment gates (exact strings; typed by a human)
export CENGINE_ENABLE_LIVE=YES_I_ACCEPT_LIVE_TRADING_RISK
export CENGINE_LIVE_CONFIRMATION=LIVE_ORDERS_MAY_LOSE_MONEY
export CENGINE_LIVE_RECONCILIATION_CERTIFIED=PAPER_REPLAY_AND_BROKER_STATE_AGREE   # only after §2.3 observed

# Strategy execution authorization for live (default is NONE = routes nothing)
export CENGINE_STRATEGY_EXECUTION_AUTH=live

# Strongly recommended hard caps while edge is unproven (pilot posture):
export CENGINE_MAX_CONCURRENT_ENTRIES=1
export CENGINE_AUTHORIZED_GEARED=        # keep leveraged/geared products OFF

# Launch live
python -u trade2.py --live
```

Any missing/incorrect gate string → `ExecutionConfigurationError` (live endpoint blocked) — fail-closed.
Any unknown `CENGINE_STRATEGY_EXECUTION_AUTH` → `NONE` (routes nothing) — fail-safe.

## 4. Rollback / disarm (immediate)

```bash
unset CENGINE_ENABLE_LIVE CENGINE_LIVE_CONFIRMATION CENGINE_LIVE_RECONCILIATION_CERTIFIED
unset CENGINE_STRATEGY_EXECUTION_AUTH ALPACA_TRADING_BASE_URL2
# restart as paper / stop trade2.py
```
Removing any one gate string reverts account02 to the fail-closed paper posture on next start.

## 5. Recommendation

Given no certified edge: run §2 to gather the first real live/reconciliation evidence, then start in
**SHADOW** (decisions logged, zero orders) or at most **PILOT_TINY** with the 1% cap + `MAX_CONCURRENT_ENTRIES=1`,
and watch it before scaling. The native risk gate and −0.5% exit remain the authority throughout.
