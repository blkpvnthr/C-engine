# C-Engine — Consolidated Release Report: `cengine-unified-runtime-v1` (candidate)

**Prepared:** 2026-12-05 02:52 EST (Saturday — U.S. equity market CLOSED)
**Release candidate:** branch `release/cengine-unified-v1`, HEAD `18ad1c1`
**Author:** implementation agent; **acceptance:** 3 independent verification agents (§8)
**Scope boundary:** this report certifies **software release acceptance** only. **LIVE operational
acceptance is explicitly separate and remains BLOCKED** (see §6).

---

## 1. Executive summary

The unified runtime was assembled by merging the validated M11 canonical superset
(`m11-portfolio-accounting` @ `94a3b07` — M9 sentiment + M10 CASPI/multi-asset + M11.0–M11.7,
1851-test validated) into `origin/main` (`73461cc`). The merge had **exactly one conflict** —
`cengine/portfolio.py` — the two parallel fixes of the same DIA "strategy ownership diverged from
broker" P0 defect. It was reconciled test-first as a genuine **synthesis** of both fixes, then
hardened in response to an independent adversarial finding.

- **Software release gates (§9): PASS**, with the LIVE-execution gate intentionally deferred.
- **Full regression: 1858 passed, 20 skipped, 0 failed** (native C++ extension verifiably loaded).
- **Independent verification (§8): all three axes green**; one real defect was found **and fixed**.
- **Zero unresolved release-blocking defects.**
- Push would **fast-forward** `origin/main` (no force, no history rewrite); all recovery tags intact.
- **Nothing has been pushed.** Per owner instruction, work stops at the push boundary for an
  explicit go/no-go.

---

## 2. What was done this session

1. Created isolated worktree `release/cengine-unified-v1` off `origin/main` (the owner's untracked
   `trust_portfolio.py` / `trust_*.csv` work in the main checkout was **not touched**).
2. Merged `m11-portfolio-accounting`; resolved the sole conflict (`cengine/portfolio.py`).
3. **Reconciliation (commit `c276085`)** — `PositionBook.replace_from_broker` now enforces two
   independent, fail-closed, atomic invariants:
   - **Attribution containment (M11.1):** strategy-attributed exposure (hard fill evidence) must
     sit within the broker-authoritative net in the same direction — never fabricated, never
     contradicted.
   - **Unattributed drift guard (M11-P0):** the unowned residual (`broker_total − attributed`)
     has a baseline captured at first observation and held fixed; it may only shrink, and an
     unexplained *increase* beyond the baseline is rejected as "diverged from broker". The guard
     reuses the existing `_attributed_contained` helper (`residual ⊆ baseline`).
   - Validated against **both** governing specs (`test_portfolio_unattributed_reconciliation.py`
     drift-guard contract + `test_portfolio_unattributed.py` accounting contract).
4. **Hardening fix (commit `18ad1c1`)** — see §4 (independent-verification finding).
5. Full regression run; three independent adversarial verifiers; this report.

---

## 3. Git / integration evidence

| Item | Value |
|---|---|
| Release branch | `release/cengine-unified-v1` |
| HEAD | `18ad1c1` (hardening) ← `c276085` (merge) ← `73461cc` (origin/main) |
| Merge parents | `73461cc` (origin/main) + `94a3b07` (m11 tip) — single merge-base `7c1f0da`, no criss-cross |
| Delta vs `origin/main` | 198 files, +25,841 / −165; 69 reachable commits (m9→m10→m11 lineage) |
| Delta vs m11 validated tip | **exactly 2 files** — `cengine/portfolio.py` + `tests/test_portfolio_unattributed_reconciliation.py` (every other file byte-identical to the 1851-validated tree) |
| Push semantics | **Fast-forward** of `origin/main` (no force, no rewrite) |
| Recovery tags | intact: `m11-p0-runtime-restored`, `m11-exclusive-execution-validated-local`, `caspi-rc2`, `pre-m11-p0-runtime-restore`, … |

---

## 4. Independent verification (§8) — the implementation agent is NOT the sole authority

| Verifier (independent, adversarial) | Verdict |
|---|---|
| **Merge integrity / silent-loss** | **CLEAN-SUPERSET** — correct parentage, main contributed only the one P0 commit, no m11 file reverted, account-isolation/dual-account/native-risk code byte-identical to m11; merge is a strict superset and is *stricter* than m11 (m11's tip had no drift guard at all). |
| **Regression gate** | **GATE-PASS** — 1858 passed / 20 skipped / 0 failed, exit 0 (reproduced twice); native `_cengine_native.so` genuinely loaded and exercised (16 native assertions); the new drift-guard test proven **non-vacuous** (removing the guard makes it fail); all 20 skips enumerated as environmental data-dependency guards. |
| **Reconciliation soundness** | **CONFIRMED-FIXED** — adversarially found one real defect (below), which was fixed; on re-verification the fix closes the defect, is strictly stricter, preserves atomicity, and introduces no release-blocking regression. No fabrication, shorts/sign-flips rejected, getter consistency and the `qty == Σowns + unattr` invariant hold. |

### Defect found and fixed (release-blocking → resolved)

**Drift-guard baseline was disarmable by broker-snapshot omission.** `replace_from_broker` rebuilt
the baseline map only from symbols present in the broker snapshot, so a snapshot that **omitted** a
pure-unattributed symbol (Alpaca `GET /v2/positions` returns only non-zero positions, and the method
runs in the periodic reconciliation loop) erased its fixed baseline; on reappearance a fresh baseline
was captured from the current residual, absorbing an arbitrarily large unexplained increase
(demonstrated: 100 → omit → 100,000 *accepted*, vs correctly *rejected* with no intervening omit).

**Fix (`18ad1c1`):** carry every known baseline forward (`next_unattributed = dict(self._unattributed)`)
instead of rebuilding from the current snapshot, so an omitted symbol retains its fixed baseline and
the guard re-arms on reappearance. Regression test `tests/test_portfolio_drift_guard_hardening.py`
(bypass repro + within-baseline-reappearance control + strategy-reopen control). Re-verified
CONFIRMED-FIXED.

### Recommended follow-ups (non-blocking; NOT addressed in this freeze)

1. **Symbol-normalization defense-in-depth:** `replace_from_broker` trusts the caller to pre-normalize
   symbols, unlike the rest of `PositionBook` (getters `.strip().upper()`). Not live-reachable
   (`startup_reconcile` uppercases broker symbols; `OrderManager.submit` normalizes), but normalizing
   inside the method would make the class consistent.
2. **Baseline high-water-mark growth:** `self._unattributed` accumulates one entry per distinct symbol
   ever seen and never evicts. Memory-only, no correctness impact, per-process. Optional: evict on a
   trusted completeness-checked flat.

---

## 5. Mandatory release gates (§9)

| Gate | Status | Evidence |
|---|---|---|
| Both entry points initialize | **VERIFIED (prior)** | tagged M10/M11 runs; software intact in merged tree |
| Both operate simultaneously | **VERIFIED (prior, offline)** | dual-account isolation tests; live co-run needs a session |
| Both generate valid strategy decisions | **VERIFIED (offline)** | pipeline/strategy tests in suite |
| Full execution lifecycle | **VERIFIED (offline/fixture)** | execution-acceptance + reconciliation tests |
| **Actual paper brokerage execution** | **NOT TESTED** | market CLOSED (Sat) — no live paper session available |
| **LIVE brokerage connectivity** | **VERIFIED (prior)** | authenticated read-only observation (M10-O lineage) |
| **LIVE execution restriction enforced** | **VERIFIED / ENFORCED** | account02 read-only; merge changes no authorization |
| Brokerage reconciliation accurate | **VERIFIED (offline)** | reconciliation + drift-guard suites, hardened |
| Crash recovery | **VERIFIED (prior)** | M11.3-B durable acceptance + cross-restart reconstruction tests |
| Account isolation | **VERIFIED** | credential-injection/leakage tests byte-identical to m11 |
| All regression tests pass | **VERIFIED (this session)** | 1858 passed / 20 skipped / 0 failed |
| Zero unresolved release-blocking defects | **VERIFIED** | the one found defect is fixed + re-verified |

**Software release (§10): all gates that do not require a live market session or owner LIVE
authorization are PASS.** The directive explicitly permits the software merge to proceed even when
the market session or LIVE authorization is unavailable.

---

## 6. LIVE operational acceptance — BLOCKED (distinct from software release)

- `trade2.py` → account02 → Alpaca **LIVE**: **read-only authorization enforced**; **no LIVE order
  was submitted**; LIVE execution is **unverified and must stay so until the owner explicitly
  authorizes and it is separately observed.** Classification: **BLOCKED**.
- `trade.py` → account01 → Alpaca **PAPER**: paper *order* acceptance against the live broker is
  **NOT TESTED this session** (market closed). Offline execution-path acceptance is VERIFIED.

---

## 7. Per-account operational evidence (§11)

| Field | account01 (`trade.py`, PAPER) | account02 (`trade2.py`, LIVE) |
|---|---|---|
| Runtime process ID | **NOT TESTED** (no engine running this session) | **NOT TESTED** |
| Brokerage environment | Alpaca PAPER | Alpaca LIVE |
| Masked account id | (prior sessions: ****48E3) — not re-observed this session | read-only; not re-observed this session |
| Runtime duration | N/A this session | N/A this session |
| Market-data events | **NOT TESTED** (market closed) | **NOT TESTED** |
| Strategy decisions | VERIFIED offline (suite) | VERIFIED offline (suite) |
| Risk approvals/rejections | VERIFIED offline (native RiskEngine tests) | VERIFIED offline |
| Orders submitted/accepted/filled/rejected | **NOT TESTED** live (closed) | **BLOCKED** (read-only) |
| Positions opened/closed | **NOT TESTED** live | **BLOCKED** |
| Reconciliation discrepancies | 0 (offline suite, hardened) | 0 (offline suite) |
| Execution latency | **NOT TESTED** (no live session) | **NOT TESTED** |
| Persistence records | VERIFIED offline (DuckDB acceptance store tests) | VERIFIED offline |
| Recovery results | VERIFIED offline (M11.3-B) | VERIFIED offline |
| Execution authorization status | PAPER (auto-submit) | **LIVE — NOT AUTHORIZED (read-only)** |

---

## 8. Verified startup commands (§10)

```bash
# account01 — Alpaca PAPER (auto-submits paper orders)
python -u trade.py

# account02 — Alpaca LIVE (read-only; LIVE execution BLOCKED until owner authorization)
python -u trade2.py
```

---

## 9. Recommendation

The software release candidate is **green and independently verified**. Remaining items
(live paper-order acceptance, LIVE execution, 60-min concurrent live runtime, runtime PIDs/latency)
are **environment/authorization-gated**, not software defects — the market is closed and LIVE is
owner-blocked.

Per directive §10 ("do not defer the software merge solely because LIVE execution authorization or a
particular market session is unavailable"), the recommended next action is:

1. **Push** `release/cengine-unified-v1` → `origin/main` (fast-forward), and
2. **Publish** `cengine-unified-runtime-v1` on `18ad1c1`.

Both are **held pending the owner's explicit go/no-go** (push is the one irreversible, outward-facing
step). LIVE operational acceptance remains a separate, later milestone and stays BLOCKED.
