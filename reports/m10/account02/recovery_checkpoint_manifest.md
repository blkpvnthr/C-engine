# Recovery Checkpoint Manifest (M10)

## Baseline checkpoint
- **Tag:** `m10-acct02-baseline` (annotated, `e96272e`) → **commit `7c1f0da`**.
- Reachable from `origin/main` (published base; not an unpushed island).
- Branch `worktree-account2` fast-forwarded `358b391 → 7c1f0da` (clean FF; worktree had zero unique commits).
- Pre-FF HEAD `358b391` remains in reflog/history (secondary recovery point).

## What the checkpoint guarantees
- Inherits the M10 foundation: `cengine/execution_eligibility.py`, `cengine/runtime_ownership.py` (wired), session-aware execution correction, account-scoped ownership guard.
- Regression green: 1235 passed / 19 skipped / 0 failed (see `regression_baseline.md`).
- No `trade2.py`, no M10 implementation yet — a clean pre-implementation line.

## Rollback procedure (worktree-only; never touches the live checkout or PID 17177)
```
cd /Users/blkpvnthr/C-engine/.claude/worktrees/account2
git status                      # confirm what would be discarded
git reset --hard m10-acct02-baseline   # or: git checkout m10-acct02-baseline -- <paths>
```
To discard untracked M10 files created during implementation: `git clean -nd` (review) then `git clean -fd` (scoped to reports/m10, tests/multi_account, etc. — review first).

## Safety invariants during M10 work
- Work only in this worktree (cwd `/Users/blkpvnthr/C-engine/.claude/worktrees/account2`).
- Never modify `/Users/blkpvnthr/C-engine` (live account01 checkout) or `/Users/blkpvnthr/qq-trader` (legacy).
- Never `git push`/`merge`/tag-push without authorization.
- Never load/unload launchd or signal PIDs 17177 / 48850.
- Never read/print/commit `.env` contents (lives only at `/Users/blkpvnthr/C-engine/.env`).
