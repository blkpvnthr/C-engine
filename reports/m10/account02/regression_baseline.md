# Regression Baseline (M10)

**Baseline commit:** `7c1f0da` (tag `m10-acct02-baseline`), worktree `worktree-account2`.

## Inherited suite (pre-implementation)
```
$ cd /Users/blkpvnthr/C-engine/.claude/worktrees/account2
$ /Users/blkpvnthr/C-engine/.venv/bin/python -m pytest -q
...
1235 passed, 19 skipped in 25.72s      (0 failed, 0 errors)
```

## How to reproduce (safe, non-disruptive)
- **Always run from the worktree cwd** — its root `conftest.py` drops the scikit-build `_editable_skbc` meta-path finder and purges foreign `cengine.*`/`market_data.*` so worktree code wins (per [[worktree-editable-install-import-shadowing]]).
- Uses the main checkout's venv interpreter (`/Users/blkpvnthr/C-engine/.venv/bin/python`); `_cengine_native` + metallib come from there (ABI matches — worktree == main at baseline).
- Offline: tests use fake sockets + tmp paths; `data/lakehouse` is absent in the worktree so lakehouse-dependent tests self-skip (the 19 skips).
- Native RiskEngine tests hard-import `_cengine_native` (present in the venv). If absent they error at collection.
- **Never** run `python trade.py`/`--validate` as a test step (that is the live engine entry and would contend with PID 17177).

## Acceptance rule for M10 work
Every milestone keeps `pytest -q` green (≥1235 passed, 0 failed/errors) and adds its own tests. New suites: `tests/multi_account/`, `tests/market_data/`. New markers to register: `multi_account`, `concurrency`, `feed_transition`, `fault_injection`, `native`, `live`.
