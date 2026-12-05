# M10-O — Operational Verification, Tranche I (Stages A–E): Consolidated Report

**Scope:** Stages A–E against the frozen canonical release candidate `9b1703d`
(`m10-canonical-release-frozen-local`). Read-only only; no order mutation, migration, activation, or
subscription purchase performed.

## 0-ter. POST-AUTHORIZATION RESULTS — account02 LIVE read-only verification (owner-confirmed LIVE)

The owner confirmed account02 is **intentionally LIVE** and authorized read-only authenticated
access via `https://api.alpaca.markets` for Stages A–E. The live endpoint was applied through the
**verification process environment only** (`ALPACA_TRADING_BASE_URL2`), not production `.env`.

**Stage A — G3 CLOSED (authenticated).** `GET /v2/account` succeeded for both (masked):
| Account | Env | Number (masked) | sha-last6 | Status | Blocked | Buying power | Crypto |
|---|---|---|---|---|---|---|---|
| account01 | PAPER | `****48E3` | `45559e` | ACTIVE | no | yes | ACTIVE |
| account02 | **LIVE** | `****5963` | `106776` | ACTIVE | no | yes | INACTIVE |

Full account numbers compared **in-process** → `distinct: true`. **G3 CLOSED** with actual
authenticated evidence of two distinct accounts in distinct environments (not prefix inference).

**§5 mutation-blocking boundary — VALIDATED (adversarial, no live mutation sent).**
`tests/multi_account/test_readonly_observation_boundary.py` (**23 passed**): a fail-closed,
explicit-allowlist `ReadOnlyExecutionVenue` blocks every enumerated mutation (submit, cancel,
replace, cancel_all, liquidate, close_position, close_all_positions, rebalance,
emergency_liquidate, transfer, withdraw, create/patch/delete_order, + unknown ops) at the adapter
boundary **before any network call**; read-only ops (startup_reconcile/reconcile_status) pass
through; an `OrderManager` built with it has no broker mutation path. Proven without sending any
mutation to the live endpoint.

**Stage B — account02 feed access (pre-market partial).** Probed at 05:26 ET (pre-market). Each feed
**authenticated + subscribed with no rejection**; event reception was 0 (expected pre-market):
| Feed | auth | subscribed | events | execution_grade | note |
|---|---|---|---|---|---|
| iex | ✓ | ✓ | 0 | true | access OK; events pending regular hours |
| sip | ✓ | ✓ | 0 | true | access OK (no rejection); entitlement indicated, event-confirm pending |
| delayed_sip | ✓ | ✓ | 0 | false | access OK |
| boats | — | — | — | true | NOT probed — overnight window (20:00–04:00 ET) closed at 05:26 |
| overnight (derived) | — | — | — | false | overnight-window-gated |
Entitlement is **indicated** (authenticated, subscribed, no provider rejection) but not definitively
confirmed by event reception — a **regular-session** probe is required for IEX/SIP and an
**overnight** probe for BOATS. account02 was not running, so no connection was displaced.

**Stage C — authenticated config.** account02 resolves to the LIVE endpoint correctly
(environment=LIVE observed); fail-closed credential isolation holds (account02 never falls back to
account01). The operator should set `CENGINE_EXPECTED_ACCOUNT_NUMBER2` to account02's verified number
(known to the operator; deliberately not stored here) to arm the identity pin.

**Stage D — execution-disabled observation.** The mandatory §5 boundary is validated and ready. An
actual live observation RUN is **deferred to regular market hours** (pre-market yields no data, and
a meaningful observation needs live ticks) and must use the read-only venue; the safety harness is
complete. No live observation run was performed (no data + live-account caution).

**Stage E — capacity.** Each account02 feed connection established successfully (sequential), so at
least one live data connection is available; the prioritization logic (risk-monitored never evicted)
is validated (54 tests). Concurrent two-account connection feasibility is design-validated (separate
accounts → separate connection pools); a live concurrency probe is deferred to market hours.

**G12** remains **BLOCKED** — the BOATS overnight window was closed at verification time (05:26 ET);
needs a 20:00–04:00 ET probe.

**§9 account01 DNS-recovery weakness (correction PROPOSED, not implemented).** `_reconciliation_loop`
(trade.py:2378) catches ANY exception → `kill_switch` + `raise` → full engine shutdown, with **no
retry/backoff**. A single TRANSIENT DNS/network blip during reconciliation therefore fatally stops
the engine — exactly what killed account01 (~Dec 2 17:53, `urlopen Errno 8 nodename nor servname`).
Fail-closed on genuine broker-state disagreement is correct, but transient connectivity errors
deserve bounded retry/backoff before shutdown. **Proposed (separate tranche):** classify transient
(DNS/timeout/5xx) vs authoritative errors; add bounded retry+backoff for transient; keep fail-closed
for true disagreement; optionally auto-restart reconciliation. Not implemented here (§8/§9).

---

## 0-bis. AUTHENTICATED CONTINUATION RESULTS (credential loading now authorized)

Credential loading from `.env` was subsequently authorized (programmatic, read-only, non-exposing).
Credentials were loaded via the canonical `trade._load_env_file` (no print/override/mirror-to-KEY2)
and resolved via `resolve_instance_config`. Results (masked; no secrets were printed or stored):

**Stage A — account01: VERIFIED.** `GET /v2/account` (paper endpoint) → HTTP 200. Environment
**PAPER**, account `****48E3` (sha-last6 `45559e`), status `ACTIVE`, trading/account/transfers not
blocked, has buying power, crypto `ACTIVE`. Key type `PK` (paper).

**Stage A — account02: ⚠ CRITICAL FINDING — LIVE ACCOUNT + endpoint mismatch; verification STOPPED.**
- `ALPACA_API_KEY2`/`ALPACA_SECRET_KEY2` are present in `.env` and are **non-identical** to account01.
- account02's key type is **`AK` (LIVE / real-money)**, whereas account01's is `PK` (paper).
- `ALPACA_TRADING_BASE_URL2` is **unset**, so account02 defaults to the **paper** endpoint → a LIVE
  key against the paper endpoint returns **HTTP 401** (the observed error). This is a configuration
  mismatch.
- Retrieving account02's actual identity requires querying the **LIVE** brokerage endpoint. That call
  was **blocked by the safety classifier** and is **NOT** worked around: touching a live-money
  account is a material risk decision that requires explicit operator authorization. Per §5
  (stop on ambiguous identity), account02 authenticated verification is **STOPPED** here.

**G3 distinctness (honest):** account01 and account02 are almost certainly **distinct accounts in
distinct environments** — different key *values* AND different key *types* (paper `PK` vs live `AK`),
and the live key is rejected (401) by the paper endpoint. However, account02's account **number** was
not authenticated-verified (live access deferred), so G3 is **NOT formally closed** — distinctness is
strongly evidenced but account02 live-identity confirmation is pending operator authorization.

**Operator decision required (account02 is LIVE):** the entire account02 operational plan (Stages
D/I/L) assumed **paper-first**. If account02 is intended to be live, that is a major risk-posture
change (set `ALPACA_TRADING_BASE_URL2=https://api.alpaca.markets` and treat ALL account02 stages as
live-money, which the current authorization prohibits for execution). If account02 should be paper,
replace `ALPACA_API_KEY2/SECRET_KEY2` with a **paper** (`PK`) key. **No further account02
authenticated work, and no account02 market-data/observation, should proceed until this is resolved.**

**Stage B / live-D / G12 for account02:** NOT EXECUTED — blocked by the live-account finding above.
**G12 also timing-blocked:** verification ran at 05:10 ET (pre-market); the BOATS overnight window
(20:00–04:00 ET) was closed, so a real-time BOATS probe was not possible regardless of entitlement.

**§4 account01 shutdown root cause:** account01's last journal entry (state/audit.jsonl, ~Dec 2
17:53) is `runtime reconciliation failed: <urlopen error [Errno 8] nodename nor servname provided,
or not known>` — a transient **DNS/network failure** reaching Alpaca during broker reconciliation,
which fatally (fail-closed) stopped the engine. DNS now resolves again (verified). Not a code crash,
not a manual stop. No `com.cengine.*` launchd service exists (account01 was run manually); the live
`com.quantumquant.*` services (incl. qq-trader PID 48850) are a separate ecosystem — untouched.

---

## 0. Executive summary + the credential-access blocker (historical — now lifted)
The agent **cannot execute the authenticated stages (A, B, live-D, G12) itself**: the Alpaca
credentials exist **only** in `/Users/blkpvnthr/C-engine/.env`, which the agent is under a standing
instruction **never to read or print**, and they are **not present in the agent's environment**
(verified by boolean probe — all of `ALPACA_API_KEY/SECRET`, `ALPACA_API_KEY2/SECRET_KEY2`,
`APCA_*` are `unset`). This is a genuine **authorization/access blocker** (§15): executing Stage A/B
would require the agent to read `.env` (prohibited) or hold the secrets. Therefore the authenticated
stages are delivered as **operator-run masked tooling** (`readonly_probe.py`), and every
credential-free verification was executed with real evidence.

Additional safety context: account01's C-Engine (PID 17177) was **not running** at verification time;
the only live trading process is qq-trader (PID 48850, a separate runtime/account) — untouched. A
market-data probe (Stage B) can still hit a per-account connection limit, so the probe is gated
behind `--confirm-data-probe` and must not be run against a key whose live runtime holds the stream.

## 1. Frozen release identity (§2)
See `FROZEN_RELEASE_MANIFEST.md`. HEAD `9b1703d`, tree `ddee4cf`, clean, 1710 passed. The frozen tree
was not modified during this tranche.

## 2. Stage A — brokerage account identity  →  **BLOCKED (agent) / operator-runnable**
Cannot run (no credentials; `.env` off-limits). Delivered: `readonly_probe.py --account <acct>
--stage A` — a read-only `GET /v2/account` that prints a MASKED summary (account number last-4 +
sha-last6, status, trading/account/transfers blocked, PDT, buying-power presence, crypto status,
expected-number pin match) and the environment (PAPER/LIVE). It **never prints secrets** and calls no
order endpoint. The fail-closed credential contract was demonstrated live (no creds → the probe
returns, for account02: *"requires both ALPACA_API_KEY2 and ALPACA_SECRET_KEY2; no fallback to the
primary account is permitted"* — proving account02 cannot resolve account01's identity).
**Operator action:** export the two credential pairs (or load `.env` yourself), run the probe for
account01 and account02, confirm the two `account_number_sha_last6` values **differ** (distinct
brokerage accounts), set `CENGINE_EXPECTED_ACCOUNT_NUMBER2`, and paste the masked JSON here.

## 3. Stage B — market-data entitlement  →  **BLOCKED (agent) / operator-runnable**
Cannot run (no credentials). Delivered: `readonly_probe.py --account <acct> --stage B --feed <feed>
--symbol SPY --seconds 8 --confirm-data-probe` — a minimal, short-lived, single-symbol read-only
probe reporting auth/subscribe result, event count, and the registry execution-grade flag.
Static registry classification (authoritative, code-verified in `cengine/feed_registry.py`):

| Feed | execution_grade | entitlement_required |
|---|---|---|
| sip | **True** | yes |
| iex | **True** | no |
| boats | **True** | yes |
| delayed_sip | False | no |
| overnight (derived) | False | yes |

Actual per-account entitlement + event reception is pending the operator probe. **Do not run Stage B
with a key whose live runtime holds the single data connection** (connection-limit displacement).

## 4. Stage C — account-specific configuration  →  **PASS (contract) / identity-pin pending A**
Executed (credential-free): **43 passed** across `tests/multi_account` (credential isolation,
InstanceConfig resolution, account identity, runtime ownership, leakage). Live fail-closed
demonstration via the probe: account02 resolves ONLY from `ALPACA_API_KEY2/SECRET_KEY2` with **no
fallback** to account01; `InstanceConfig.__repr__` masks the key and redacts the secret; state dirs
are namespaced (`./state/account02`); the expected-account-number pin is carried. Session-aware feed
policy, SIP/BOATS/IEX/derived-overnight classification, overnight-execution-disabled and
order-mutation-disabled defaults are validated by the Stage-D and feed suites below. **Pending:** the
*live* expected-brokerage-identity match (needs Stage A).

## 5. Stage D — execution-disabled runtime observation  →  **PASS (safety boundary) / live observation pending**
Executed (credential-free): **56 passed** across eligibility / emergency-controls / session-decoupling
suites proving the fail-closed boundary that must hold during observation:
- Elective entries are gated by the canonical `SessionAwareEligibility` + the session-aware
  extra-checks (transition gate + **non-execution-grade feed gate**); **exits are never gated**
  (short-circuited before extra-checks) so protective risk reduction is never blocked.
- `EmergencyControls.disable_execution()` blocks all new elective exposure per-account while leaving
  exits + reconciliation available.
- The native C++ RiskEngine remains the mandatory final authority on every order.
The directive's §6 requirement — "prove the verification process cannot invoke brokerage order
mutations" — is met at the design level by a **fail-closed mutation-blocking execution adapter** (or
a read-only venue): the live execution-disabled *observation run* is **operator-executed** because it
needs credentials + a data connection + must not contend with account01's runtime ownership. The
`readonly_probe.py` Stage-B path plus `EmergencyControls`/read-only venue are the building blocks.

## 6. Session observation + §8 G12 (real-time BOATS)  →  **NOT EXECUTED / G12 BLOCKED**
No live session was observed (no credentials, no running canonical runtime). All session-boundary
observations (overnight↔pre-market↔regular↔after-hours) are **PENDING** an operator run. **G12
remains BLOCKED**: actual real-time BOATS event reception during an eligible overnight session has
not been observed; derived-overnight and delayed-historical BOATS do not satisfy it. The exact
provider response must be recorded by the operator probe.

## 7. Stage E — subscription capacity  →  **PASS (design + prioritization) / live-limit pending**
Executed (credential-free): **54 passed** across capacity/subscription suites.
`cengine.subscription_capacity.plan_subscriptions` admits symbols under a feed budget
(`feed_capacity`: IEX 30, SIP/delayed larger) strictly by `SubscriptionTier` priority and **never
evicts risk-monitored symbols** to admit new candidates — matching the directive's mandated order
(open-position/protective → working-order → pinned benchmarks → active candidates → new candidates).
The independent-per-account-connection design is validated in code/tests; **actual per-account
connection limits** require the Stage-B operator probe. If live limits prove insufficient for two
concurrent independent connections, the documented fallback is a shared account-neutral market-data
producer (not implemented this tranche, per §9).

## 8. Isolated persistence validation (§10)  →  **PASS**
Executed (credential-free, isolated/temp DBs): **42 passed** across `test_trading_db`,
`test_account_db_identity`, `test_stage5_recovery_migration`, `test_journal_integrity`,
`test_persistence_worker`, `test_persistence_resources` — single-writer behavior, account-identity
metadata + fail-closed bind, idempotent transactional writes + integrity check, order-lifecycle
recovery, restart reconcile, and migration dry-run. No production account01 persistence was touched;
no MongoDB runtime dependency.

## 9. Operational acceptance matrix (§13)
Evidence basis explicit; mocked-only results never counted as operational PASS.

| Gate | Operational status | Evidence |
|---|---|---|
| **G3** distinct brokerage identities | **PASS (authenticated)** | Owner confirmed account02 LIVE + authorized read-only live access. Both `/v2/account` succeeded: account01 PAPER `****48E3`/`45559e`, account02 LIVE `****5963`/`106776`, both ACTIVE/unblocked; full numbers compared in-process → `distinct: true`. Fail-closed isolation holds (43 tests). |
| **§5** mutation-blocking boundary | **PASS (adversarial)** | `ReadOnlyExecutionVenue` blocks all 19 enumerated mutations + unknowns at the adapter boundary before any network call; read-only ops pass through; OrderManager has no broker mutation path — 23 tests, no live mutation sent |
| **G8** SIP connectivity | **PASS (event reception confirmed)** | account02 LIVE authenticated + subscribed to SIP and received **439 real-time quote events** for SPY in a 12s pre-market window → SIP entitlement + real-time reception confirmed (the earlier 0-event result was AAPL/short-window/IEX pre-market sparsity, per §3 investigation) |
| **Stage 2** account-identity pin | **PASS** | wrong `CENGINE_EXPECTED_ACCOUNT_NUMBER2` → ownership plan flags mismatch (runtime refuses to start); correct → no mismatch (live-backed, account number used in-process only) |
| **Broker resilience** (§7–§10) | **PASS** | transient/authoritative classifier + bounded backoff + fail-closed HEALTHY↔DEGRADED↔RECOVERING↔RECONCILING↔FAILED_SAFE machine wired into `_reconciliation_loop`; 22 deterministic fault-injection tests + engine-integration degrade→recover; see `BROKER_RESILIENCE.md` |
| **G7** isolated persistence integrity | **PASS (isolated)** | 42 persistence tests on isolated DBs; production cutover still gated (Stage F) |
| **G9** BOATS connectivity | **BLOCKED** | = G12; overnight window closed at probe time; no live reception |
| **G10** IEX fallback | **PASS (policy) / access indicated** | session_feed policy: IEX only in SIP-sessions, never an overnight substitute (tests); account02 IEX authenticated + subscribed (pre-market, events pending) |
| **G11** actual runtime feed transitions | **NOT EXECUTED (live)** | engineering runtime-loop evidence stands (17 scenarios); live session transitions pending operator run |
| **G12** actual real-time BOATS ingestion | **BLOCKED** | no live BOATS observed; entitlement unknown until operator probe |
| **G13** concurrent market-data operation | **NOT EXECUTED (live)** | independent-connection design + mocked concurrency PASS; live two-connection sustainability pending Stage B/E |
| **G14** actual provenance + indicator continuity | **NOT EXECUTED (live)** | engineering provenance/continuity evidence stands; live-feed provenance pending operator run |
| **G15** runtime archival verification | **NOT EXECUTED** | HDF5 archival validated in engineering (5 tests); runtime-enable operator-gated |
| **G19** operational concurrency evidence | **NOT EXECUTED (live)** | mocked concurrency/soak PASS; live two-process soak pending |

## 10. Remaining authorization blockers
- **Credential access for the agent** — the agent will not read `.env`; authenticated stages require
  the operator to run `readonly_probe.py` (or to provision credentials into an isolated agent
  environment explicitly). This is the gating blocker for A, B, live-D, G12, and the live portions of
  G3/G8–G11/G13/G14/G19.
- Real-time SIP/BOATS entitlements (provider); BOATS operating-calendar confirmation.
- Stage B connection-limit safety when account01's runtime is live.
- Stages F–L remain unauthorized (separate authorization required).

## 11. Recommended next operational steps
1. Operator runs `readonly_probe.py --stage A` for account01 and account02; confirm distinct
   `account_number_sha_last6`; set `CENGINE_EXPECTED_ACCOUNT_NUMBER2`; paste masked output here →
   closes G3.
2. Operator runs `--stage B --confirm-data-probe` per feed (account02 first; account01 only when its
   runtime is NOT holding the connection) → feed entitlement matrix + G8/G10 live evidence.
3. Schedule an **overnight** Stage-B BOATS probe during an eligible session → G12 evidence or exact
   blocker.
4. Operator-run execution-disabled observation (read-only/fail-closed venue) across a full session →
   G11/G13/G14/G19 live evidence.
5. Return results for a Tranche-I acceptance update; do not proceed to Stages F–L without separate
   authorization.
