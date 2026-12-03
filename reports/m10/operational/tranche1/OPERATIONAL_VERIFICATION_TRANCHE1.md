# M10-O — Operational Verification, Tranche I (Stages A–E): Consolidated Report

**Scope:** Stages A–E against the frozen canonical release candidate `9b1703d`
(`m10-canonical-release-frozen-local`). Read-only only; no order mutation, migration, activation, or
subscription purchase performed.

## 0. Executive summary + the credential-access blocker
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
| **G3** distinct brokerage identities | **BLOCKED** (agent) — operator-runnable | fail-closed credential isolation PASS (43 tests + live demo); live `/v2/account` distinctness pending Stage A probe |
| **G7** isolated persistence integrity | **PASS (isolated)** | 42 persistence tests on isolated DBs; production cutover still gated (Stage F) |
| **G8** SIP connectivity | **NOT EXECUTED** | operator Stage-B probe; registry marks SIP execution-grade |
| **G9** BOATS connectivity | **BLOCKED** | = G12; no live reception |
| **G10** IEX fallback | **PASS (policy) / live NOT EXECUTED** | session_feed policy: IEX only in SIP-sessions, never an overnight substitute (tests); live probe pending |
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
