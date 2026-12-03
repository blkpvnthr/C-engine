# Handoff — M10-O Tranche I (LIVE account02 authorized): G3 CLOSED + §5 boundary

**Status: Stages A/C/E done; §5 mutation-boundary done; Stage B/D/G12 pending market-hours/overnight.**
Evidence commit `af7327b` on `m10-canonical-integration`. Frozen release tag
`m10-canonical-release-frozen-local` @ `9b1703d` UNMOVED. `.env` never printed; nothing pushed;
account01 not restarted; qq-trader untouched.

## Owner decision applied
account02 is intentionally **LIVE** (trade2.py=LIVE, trade.py=PAPER; one shared runtime). Read-only
live-endpoint access authorized. Live endpoint applied via the verification **process env only**
(`ALPACA_TRADING_BASE_URL2=https://api.alpaca.markets`), NOT production `.env`.

## Results (masked)
- **Stage A / G3 CLOSED** (authenticated): account01 PAPER `****48E3` (sha `45559e`) ACTIVE;
  account02 **LIVE** `****5963` (sha `106776`) ACTIVE/unblocked. Full numbers compared in-process →
  **distinct: true**.
- **§5 mutation-blocking boundary DONE**: `tests/multi_account/test_readonly_observation_boundary.py`
  (23 tests) — fail-closed allowlist `ReadOnlyExecutionVenue` blocks all mutations at the adapter
  boundary before any network call; proven without any live mutation.
- **Stage B** (pre-market): account02 auth+subscribed iex/sip/delayed_sip, no rejection, 0 events →
  access indicated; **event-reception confirm pending regular hours**; BOATS/overnight window closed.
- **Stage C**: LIVE endpoint resolves correctly; set `CENGINE_EXPECTED_ACCOUNT_NUMBER2` to arm the pin.
- **Stage D**: boundary ready; live observation deferred to market hours (no pre-market data).
- **Stage E**: data connection establishes; prioritization validated (54 tests).
- **G12 BLOCKED**: overnight BOATS window (20:00–04:00 ET) closed at probe time.

## §9 recovery weakness (PROPOSED, not implemented)
`_reconciliation_loop` (trade.py:2378) catches any exception → `kill_switch` → shutdown, with NO
retry/backoff → a transient DNS blip fatally stops the engine (killed account01 ~Dec 2 17:53).
Proposal: classify transient (DNS/timeout/5xx) vs authoritative errors; bounded retry+backoff for
transient; keep fail-closed for true disagreement. Separate tranche.

## Next (operator/next session)
1. Regular-session Stage B probe → IEX/SIP event reception (closes G8/G10 live).
2. Overnight (20:00–04:00 ET) BOATS probe → G12 evidence or exact provider blocker.
3. Live execution-disabled observation using `ReadOnlyExecutionVenue` → G11/G13/G14 live.
Tooling: `reports/m10/operational/tranche1/readonly_probe.py`. Stages F–L need separate authorization.
