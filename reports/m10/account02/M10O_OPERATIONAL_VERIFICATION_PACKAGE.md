# M10-O — Operational Verification Package

Per-stage procedures to take the frozen canonical release candidate
(`m10-canonical-release-frozen-local`) from engineering acceptance toward operational activation.
**Every stage is INDEPENDENTLY AUTHORIZED** — no stage may be performed without its own explicit
go-ahead. This document performs NO authenticated request, migration, or activation; it is a plan.
Verifying account02 **connectivity never requires a production persistence migration** (Stage B is
independent of Stage F).

Ordering is dependency-based, not mandatory-sequential; stages with no dependency may be authorized
in any order.

---

## Stage A — Read-only account identity verification  *(auth: read-only `/v2/account`)*
- For EACH credential pair (account01 = `ALPACA_API_KEY/SECRET`; account02 = `ALPACA_API_KEY2/SECRET_KEY2`),
  one read-only `GET /v2/account`; record `account_number` only (never the keys).
- Assert account01.account_number ≠ account02.account_number (fail-closed if equal — the #1 hazard).
- Set `CENGINE_EXPECTED_ACCOUNT_NUMBER2` to the verified account02 number so runtime ownership +
  DuckDB identity pin it (mismatch → engine refuses to start).
- Exit criteria: two distinct verified account numbers recorded; expected-number env set.
- Depends on: nothing. Does NOT require migration or activation.

## Stage B — SIP / BOATS entitlement verification  *(auth: read-only entitlement probe)*
- Confirm account02 market-data entitlements: SIP (daytime execution-grade), real-time BOATS
  (overnight execution-grade), IEX (fallback). Record per-feed entitlement + any connection limits.
- Confirm BOATS operating calendar vs the configured overnight window
  (`DEFAULT_OVERNIGHT_START/END_MINUTE`); do NOT assume provider sessions.
- Exit criteria: entitlement matrix recorded; **G12 stays BLOCKED until real-time BOATS ingestion
  is actually observed** on a live connection.
- Depends on: A (account identity). Independent of migration/activation.

## Stage C — Account-specific configuration checklist  *(auth: config-file edit only)*
- `CENGINE_ACCOUNT=account02`; distinct journal/lakehouse/market-data roots (`state/account02/...`);
  `CENGINE_SESSION_AWARE_FEED` per entitlement; feed defaults execution-grade; overnight execution
  OFF; `CENGINE_RUNTIME_OWNERSHIP=1`; expected account number (Stage A).
- Verify credential isolation is fail-closed (account02 never falls back to account01 keys).
- Exit criteria: a reviewed account02 config with zero account01 credential bleed.
- Depends on: A.

## Stage D — Execution-disabled observation (paper, no orders)  *(auth: start engine, execution disabled)*
- Start account02 with `EmergencyControls.disable_execution()` (or ordering disabled) on PAPER;
  observe market-data ingestion, feed classification, provenance, transition behavior, protective
  monitoring, reconciliation — WITHOUT submitting any order.
- Exit criteria: clean ingestion + session-aware transitions + account-neutral provenance observed;
  zero orders; runtime-ownership lock acquired for account02 only.
- Depends on: A, C. Independent of migration.

## Stage E — Market-data subscription capacity assessment  *(auth: read-only)*
- Using the subscription-capacity module, assess account02 symbol/channel load vs the per-key
  connection limits from Stage B; confirm the independent-connection design stays within limits
  alongside account01.
- Exit criteria: capacity headroom recorded; no projected contention with account01.
- Depends on: B.

## Stage F — Production persistence migration plan  *(auth: migration — SEPARATE, later)*
- Plan account01 JSONL/Parquet → DuckDB cutover using the dry-run migration utility
  (`cengine/persistence/migration.py`) and the schema-migration registry (`schema-migrations-1.0.0`).
- Dry-run first (no writes); validate row counts, integrity, account_key stamping.
- Exit criteria: a reversible migration runbook with dry-run evidence. **NOT required for Stages A–E.**
- Depends on: G (backup) must precede any real migration.

## Stage G — Database backup + integrity verification  *(auth: read + backup copy)*
- Before any migration/cutover: back up account01's authoritative JSONL journal + Parquet replica +
  any existing DuckDB; run `TradingDatabase.integrity_check` + `journal_integrity` on copies.
- Exit criteria: verified restorable backup + integrity report.
- Depends on: nothing (precedes F).

## Stage H — Controlled service cutover plan  *(auth: launchd install, SEPARATE)*
- `scripts/account02_service.sh install --confirm` then `… activate --confirm` (confirm-guarded,
  currently inert). Paper first. Account02 runs as a SECOND OS process; account01 untouched.
- Exit criteria: a reviewed cutover runbook; service installed but NOT activated until Stage I.
- Depends on: A, C, D.

## Stage I — Account02 activation (paper)  *(auth: activation)*
- Activate account02 on PAPER via the service; confirm `state/account02/` DuckDB + ownership lock;
  confirm account01 process + orders untouched; observe for a full session.
- Exit criteria: account02 trading on paper, fully isolated from account01.
- Depends on: A–E, H.

## Stage J — Emergency suspension procedure  *(auth: operational control)*
- Validate `EmergencyControls.disable_execution()` / `suspend_new_entries()` suspend account02 new
  exposure WITHOUT affecting account01 and WITHOUT stripping protective exits (exits never gated).
- Exit criteria: rehearsed per-account kill that preserves protective risk reduction.
- Depends on: I.

## Stage K — Deployment rollback procedure  *(auth: operational control)*
- `scripts/account02_service.sh rollback --confirm` (service); `git reset --hard <recovery-tag>`
  (code: `m10-canonical-release-frozen-local` / `...-integration-local` / earlier); account02
  DuckDB/state removal is non-destructive to account01 (separate namespace).
- Exit criteria: rehearsed rollback restoring the prior state with account01 unaffected.
- Depends on: I.

## Stage L — Overnight execution authorization checklist  *(auth: overnight trading — LAST)*
- Only after A–K: approve account-specific overnight risk limits; set `overnight_authorized_fn`
  explicitly (BOATS connectivity alone never auto-enables overnight execution); confirm the 24/5
  order rules (limit-only / TIF / extended-hours / no cancel-at-boundary) and that delayed/derived
  feeds remain execution-ineligible.
- Exit criteria: documented overnight authorization with approved limits.
- Depends on: ALL prior stages + live real-time BOATS (G12 unblocked).
