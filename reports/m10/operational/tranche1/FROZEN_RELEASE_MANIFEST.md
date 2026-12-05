# Frozen Release Identity Manifest — M10-O Tranche I

Verified at the start of operational verification (§2).

| Field | Value |
|---|---|
| Branch | `m10-canonical-integration` (isolated worktree `.claude/worktrees/m10-canonical`) |
| HEAD commit | `9b1703d15e78c133f4f95931cbf92232b90d52f1` |
| Tree | `ddee4cf75b7bed935ebf6b572a9cd0fb1c807ac3` |
| Freeze tag | `m10-canonical-release-frozen-local` → `9b1703d` |
| Worktree status | clean (0 modified) at verification start |
| Regression (frozen) | 1710 passed / 19 skipped / 0 failed |
| Python / DuckDB / NumPy | 3.11.8 / 2.0.1 / 2.4.6 |
| DB schema | `trading-1.0.0`; migration registry `schema-migrations-1.0.0` |
| Native ext | `_cengine_native` present + importable |

**Preserved recovery tags (unmoved):** `m10-acct02-engineering` (6c6372c),
`...engineering-complete-local` (50b70bd), `...indicator-hardened-local` (0d8296e),
`...runtime-closed-local` (5c7e1d7), `m10-canonical-integration-local` (4acf157),
`m10-canonical-presync-local` (4acf157), `m10-canonical-release-frozen-local` (9b1703d).

**The frozen tree was NOT modified during Tranche I.** The agent did not read `.env`, did not make
any authenticated brokerage request (credentials are not present in the agent environment — see the
report), and did not start a competing runtime. The live qq-trader process (PID 48850, separate
runtime/account) was left untouched; account01's C-Engine (PID 17177) was not running at verification
time.
