# M10-C — Canonical Convergence Acceptance

**One canonical, locally-validated C-Engine release candidate** combining all completed M10
account02 runtime functionality with the reconciled DuckDB-persistence + CASPI integration
lineage. Engineering acceptance only — NOT operational deployment. Nothing pushed/merged to main.

## 1. Identity (§8)
- **Merge commit:** `f37b8dbfe37fe12ea0a837d8ab1ff35cd38ddf8c` (tree
  `8ef53bb398459c2e08c8258b9b435d3da9589cff`), parents `2c09175`
  (integration/m10-persistence-on-account2) + `5c7e1d7` (worktree-account2,
  `m10-acct02-runtime-closed-local`). Merge-base `6c6372c`.
- **Release-candidate HEAD:** the merge PLUS the M10-C safety-hardening commit (fail-closed
  readiness gate, non-execution-grade feed gate, suspend queue-drain + 4 tests + this report) — see
  the final tranche report for the exact hash.
- **Recovery tag:** `m10-canonical-integration-local` (at the hardening HEAD, after validation).
- **Built in:** isolated worktree `m10-canonical-integration` based at the integration HEAD; the
  integration worktree and its branch ref were NOT modified (verified ownership + cleanliness, §2).

## 2. Git graph + strategy (§3)
Verified before integration: destination `integration/m10-persistence-on-account2` HEAD `2c09175`
(checked out + clean in `.claude/worktrees/m10-integration`), merge-base `6c6372c`, account02 6
ahead, integration 18 ahead. The two lineages changed **disjoint file sets** — a `git merge` of
`5c7e1d7` produced **zero textual conflicts**. All source commits, branches and recovery tags
preserved (§3). account02 commits reconciled: `98e415c`, `621588b`, `50b70bd`, `235914c`,
`0d8296e`, `5c7e1d7`.

Integration lineage (18 commits) contributed: account2 advancement merge (`26a6928`), persistence
reconciliation (one canonical journal sink + recovery store `ffb7a05`, crypto/multi-asset port
`e68a0cb`, dedicated worker `940aee4`, schema-migration registry `6a68b70`), and the CASPI
namespace (Gaussian HMM `73ee66c`, Monte Carlo `ac46545`, unified contracts `9c806f9`, advisory
sentiment subtree `60868f0`, integrated + sentiment-connected vertical slices `1fc35c2`/`e060b62`).

## 3. Semantic reconciliation (§5)
Because the merge is textually disjoint, the risk was semantic — account02's `trade.py` runtime
wiring against integration's reconciled persistence modules. Verified:
- **Single canonical writer.** `TradingDatabase.open(...)` (`trade.py:721`) and
  `DuckDBJournalSink(self._trading_db)` (`trade.py:722`) are each constructed exactly ONCE in the
  live engine. No duplicate journal sink, no duplicate order store, no competing DB writer.
  Integration's `DuckDBPersistenceWorker` (`cengine/persistence/worker.py`) is preserved and
  tested but is NOT wired into the engine — an available enhancement, not a second writer.
- **API compatibility.** account02's imports resolve against integration's modules:
  `DuckDBJournalSink(db)`, `TradingDatabase.open(account_db, *, now_ns)`, `AccountDatabase`,
  `DatabaseIdentity` — signatures match.
- **CASPI advisory-only.** CASPI / sentiment are not imported into `trade.py`,
  `execution_eligibility.py` or the order path; they cannot bypass account, eligibility or native
  RiskEngine boundaries.
- **DI / init audit.** The DuckDB sink is appended to the `AuditJournal` sinks tuple (additive;
  JSONL remains authoritative); persistence never originates elective exposure.

## 4. Preserved runtime invariants (§4)
All 14 `5c7e1d7` runtime-loop invariants are present and tested in the converged tree: clock-driven
session transitions in `run()`; transition-shed guard in `_process_bar`; obsolete connection-
generation rejection; execution suspension throughout incomplete transitions; indicator reseed +
compatible reconstruction; position preservation during reseed; independent protective-order
monitoring; account-neutral provenance at `_publish_market_event`; live-feed bronze attribution;
non-execution-grade classification for delayed/derived data; transition health reporting; graceful
shutdown during active transitions; concurrent account-runtime isolation; account01 flag-off
compatibility.

## 5. Adversarial safety validation (§6)
An 8-agent adversarial audit each tried to REFUTE one §6/§5/§4 safety invariant against the
converged tree. **5 dimensions CONFIRMED SAFE** (independently verified): no duplicate/competing
DuckDB writers or order stores; persistence/recovery never bypasses eligibility/transition/native
RiskEngine; broker reconciliation + protective monitoring survive transitions and persistence
backpressure cannot invalidate transition safety; CASPI/sentiment are advisory-only (not in the
order/eligibility path); account01 flag-off byte-identical. The **provenance-originating-feed**
agent hit the StructuredOutput retry cap (no verdict); I verified it manually SAFE —
`_publish_market_event` captures provenance synchronously per-event with NO `await` before the
`_market_bronze_row` build (trade.py), so each persisted bronze row carries its own ingestion-time
(= originating) feed, not a persist-time label.

Two invariants were found WEAKER than claimed — **both pre-existing account02 characteristics, not
convergence regressions** — and HARDENED here (TDD; `tests/multi_account/test_m10c_convergence_hardening.py`):

1. **Fail-OPEN readiness gate (§6/§7).** `_on_feed_suspended` set `_indicators_reseeded = True`
   unconditionally, so if a reseed callback raised, `_feed_indicators_ready` would report ready and
   the transition could resume on contaminated state. **Fix:** the flag is now set only when BOTH
   reseeds run clean; a failed reseed stays fail-closed (transition remains suspended).

2. **Delayed/derived feed could authorize execution (§6).** No feed-quality gate was wired into
   eligibility; the derived "overnight"/`delayed_sip` feeds (registry `execution_grade=False`) were
   only incidentally spared (overnight window outside session hours). **Fix:** a session-aware
   execution-grade feed gate now blocks elective entries whenever the active feed is
   non-execution-grade; exits are never reached (the contract short-circuits exit sides before
   extra-checks). account01 (no extra-checks; default real-time iex/sip) is unchanged.

3. **FIFO-buffered old-feed observations (§6 obsolete-observation rejection).** The
   `execution_ready`-based shed guard in `_process_bar` did not cover old-feed bars already buffered
   in the strategy-event queue BEFORE a switch (consumable post-STEADY). **Fix:** `_on_feed_suspended`
   now drains the strategy-event queue, so no pre-transition-buffered observation survives into
   post-STEADY processing. (Deliberately NOT implemented: per-event connection-generation stamping
   on the frozen event dataclasses — larger surgery; a same-feed socket reconnect is not cross-feed
   contamination, so it is not a safety gap. account01's configured feed remains operator-controlled.)

The native C++ RiskEngine remains the mandatory final authority on every order regardless of the
above (confirmed in the audit).

## 6. Test inventory (§7)
Combined regression: **1707 passed / 19 skipped / 0 failed** (= 1703 convergence union + 4 M10-C
hardening tests). Clean disjoint union — **no duplicate, replaced or removed test files** (zero
test-path collisions between lineages).

| Source | Tests | Notes |
|---|---|---|
| Shared baseline (at `6c6372c`) | ~1428 | common ancestor |
| account02 lineage (new since base) | 69 | runtime/indicator: 17 `run()`-loop scenarios + 20 feed-transition-runtime + 4 g11-wiring + indicator_context/session_orchestrator/session_vwap/atr_reseed |
| integration lineage (new since base) | ~206 | CASPI 42 (contracts/pipeline/HMM/Monte-Carlo/evidence) · sentiment 63 · persistence+crypto+multi-asset+sessions 101 |
| M10-C hardening (this tranche) | 4 | fail-closed readiness, non-execution-grade feed gate, suspend queue-drain (`test_m10c_convergence_hardening.py`) |
| **Combined (converged)** | **1707 passed / 19 skipped** | 17 run-loop scenarios + M10-F indicator-continuity tests preserved and passing |

Skipped: 19 (unchanged — data-absent self-skips: no local lakehouse corpus / membership cache).
Duplicate: none. Replaced: none. Removed: none. Newly introduced by this convergence: the merge
commit itself adds no new tests (it is a union; both lineages' tests run together for the first
time).

## 7. Gate reassessment (§8)
Engineering vs operational distinction preserved. **G12 remains BLOCKED** until real-time BOATS
ingestion is actually observed. G11/G14 engineering-PASS carry over (runtime-loop evidence). The
convergence adds the DuckDB-canonical persistence + CASPI analytical namespace to the same tree
without regressing any account02 runtime gate (1703 green). Operational gates unchanged:
operator-gated.

## 8. Operational / authorization blockers (§9)
Real-time BOATS + SIP entitlements/connectivity (G12 + G8/G9); one-time read-only `/v2/account`
distinctness; account01→DuckDB production cutover; launchd service activation; overnight order
submission; live endpoint; **adopting `m10-canonical-integration-local` as the
`integration/m10-persistence-on-account2` HEAD** (a fast-forward if the ref is still at `2c09175`;
left to operator/coordination to avoid racing the concurrent integration session); push/merge to
main; subscription purchase.
