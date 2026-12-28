# §1 — .remember daemon behavior & safe development workflow

## What the daemon does (observed from `git reflog`)

The `.remember` session daemon (pid in `.remember/tmp/save-session.pid`) periodically, on a timer
(~minutes), performs Git operations on the working tree:

- **Auto-commits** the current working tree: `commit: auto: .remember <HH:MM>` (e.g. `ab34aa1`).
- **Resets** (`reset: moving to HEAD`).
- **Merges `origin/main`** into the current branch (e.g. the `6c92f2e` merge that pulled in the
  already-merged M7 opsgateway work: +82 files, which raised the test count 2137 → 2210).

**Consequence:** uncommitted edits to *already-tracked* files can be swept into an `auto:` commit or
reset out from under in-progress work between my tool calls. New *untracked* files survive (they are
swept into the auto-commit, not deleted). This caused the mid-PF9 reversion of `counterfactual.py` and
`__init__.py` edits.

## Safe workflow (adopted; daemon left running per directive "do not disable unrelated services")

1. **Commit tracked-file edits immediately** per sub-step — never leave edits to tracked files
   uncommitted across work that spans multiple tool calls.
2. **Use annotated milestone tags as recovery anchors.** The daemon moves `HEAD`/branches but does not
   move my tags (`opt1-...`, `pf9-...`). Tags are the durable recovery points.
3. **Verify integrity at milestone boundaries:** `git log --oneline -1`, confirm HEAD is my commit,
   `git show HEAD:<file> | grep <marker>` to confirm committed content, `git status --short` for a
   clean tree. Do not rely on uncommitted working-tree state for recovery.
4. **Expect `origin/main` content** to appear via the daemon's merges; re-run full regression after a
   suspected merge and treat a changed test count as a possible merge, not a regression, until checked.
5. Do **not** disable the daemon or delete `.remember/` history (unrelated service + research log).

## Current verified state

- Branch `feature/peao`, HEAD `4998925` (PF9), tags `opt1-cte-snapshot-local` /
  `pf9-portfolio-evaluation-local` intact. Full suite 2210 passed / 1 skipped / 0 failed.
