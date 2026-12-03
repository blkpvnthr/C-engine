# Handoff — M10-O Tranche I (operational verification, Stages A–E)

**Status: DONE (credential-free parts) + OPERATOR ACTION REQUIRED (authenticated parts).**
Evidence commit `41af9c8` on `m10-canonical-integration` (isolated worktree
`.claude/worktrees/m10-canonical`). Frozen release tag `m10-canonical-release-frozen-local` @
`9b1703d` **UNMOVED** (frozen tree preserved; evidence added after the freeze). Nothing pushed.

## Credential-access blocker (the key fact)
Alpaca credentials live ONLY in `/Users/blkpvnthr/C-engine/.env` (agent must never read it) and are
UNSET in the agent environment. So the agent CANNOT run the authenticated stages (A account identity,
B entitlement, live-D observation, G12). Delivered as **operator-run masked tooling**:
`reports/m10/operational/tranche1/readonly_probe.py` (fail-closed cred resolution, read-only
`/v2/account` + minimal data probe, prints only masked results, no order endpoint, data probe gated
by `--confirm-data-probe`).

## Executed credential-free (real evidence)
- Stage C config contract: 43 tests + live fail-closed demo (account02 never falls back to account01).
- Stage D execution-disabled safety boundary: 56 tests (exits never gated; non-exec-grade feed gate;
  emergency controls; native RiskEngine authority).
- Stage E capacity/prioritization: 54 tests (risk-monitored symbols never evicted).
- Isolated persistence (§10): 42 tests on isolated DBs.

## Operational acceptance (no mocked-as-operational-PASS)
G7 PASS(isolated) · G10 PASS(policy) · G3 isolation-PASS + live-distinctness BLOCKED(operator) ·
G8/G11/G13/G14/G15/G19 NOT EXECUTED(live) · **G9/G12 BLOCKED** (no live BOATS).
Reports: `reports/m10/operational/tranche1/` (FROZEN_RELEASE_MANIFEST, OPERATIONAL_VERIFICATION_TRANCHE1,
readonly_probe.py).

## Next (operator)
1. Run `readonly_probe.py --account account01/account02 --stage A`; confirm distinct
   `account_number_sha_last6`; set `CENGINE_EXPECTED_ACCOUNT_NUMBER2`; paste masked output → closes G3.
2. `--stage B --confirm-data-probe` per feed (account02 first; account01 only when its runtime isn't
   holding the data connection) → entitlement matrix + G8/G10 live.
3. Overnight Stage-B BOATS probe during an eligible session → G12 evidence or exact blocker.
4. Operator-run execution-disabled observation across a session → G11/G13/G14/G19 live.
Stages F–L require SEPARATE authorization. account01 C-Engine (PID 17177) was not running; qq-trader
(48850) untouched.
