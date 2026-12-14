# P0 continuity — paper (account01) release deployment

Run the P0 market-data continuity hotfix from an **immutable staged release**
(`/opt/cengine-releases/p0-continuity`) while every runtime write stays in the existing
operational root (`/opt/cengine`). Paper account only. account02 (LIVE), runtime and
gateway are untouched. All commands run on the OCI host and are the operator's to run.

## Preconditions (already verified)

- Staged release present at `/opt/cengine-releases/p0-continuity` at the hotfix commit.
- Native ARM64 RiskEngine imports successfully on the box.
- The P0 regression tests pass on the box.
- `CENGINE_OPERATIONAL_ROOT=/opt/cengine` makes every operational file resolve to its
  current location — **no data migration**.

## Step 0 — read-only capture (confirm the drop-in matches reality)

```
systemctl cat cengine-account01 | grep -E 'ExecStart|WorkingDirectory|EnvironmentFile|ProtectSystem|ReadWritePaths'
git -C /opt/cengine-releases/p0-continuity rev-parse --short HEAD
/opt/cengine/.venv/bin/python -c 'import sys; print(sys.executable)'
```

If the base-unit `ExecStart` interpreter is not `/opt/cengine/.venv/bin/python`, or it
passes extra flags after `trade.py --paper`, edit `10-p0-continuity-release.conf`
accordingly before installing.

## Step 1 — belt-and-suspenders import + path proof on the box (no restart yet)

Prove the release's own code loads (not the old `/opt/cengine` copy) and that writes
would land in the operational root — from a plain interpreter, no pytest:

```
cd /opt/cengine && CENGINE_OPERATIONAL_ROOT=/opt/cengine PYTHONDONTWRITEBYTECODE=1 \
  /opt/cengine/.venv/bin/python -c '
import operational_paths; operational_paths.ensure_source_root()
import trade, universe
print("trade     :", trade.__file__)
print("universe  :", str(universe.UNIVERSE_TXT))
print("source    :", str(operational_paths.SOURCE_ROOT))
print("operational:", str(operational_paths.OPERATIONAL_ROOT))
' 2>&1
# Run the SAME line with the release on PYTHONPATH to confirm it wins:
cd /opt/cengine-releases/p0-continuity && CENGINE_OPERATIONAL_ROOT=/opt/cengine \
  /opt/cengine/.venv/bin/python trade.py --validate   # offline mode; no broker connectivity
```

Expect `trade.__file__` under `/opt/cengine-releases/p0-continuity`, `universe.UNIVERSE_TXT`
under `/opt/cengine`.

## Step 2 — install the drop-in and restart PAPER only

```
sudo install -D -m 0644 \
  /opt/cengine-releases/p0-continuity/deploy/p0-continuity/10-p0-continuity-release.conf \
  /etc/systemd/system/cengine-account01.service.d/10-p0-continuity-release.conf
sudo systemctl daemon-reload
sudo systemctl restart cengine-account01
systemctl show cengine-account01 -p ExecStart -p Environment   # confirm the release path + CENGINE_OPERATIONAL_ROOT
```

## Rollback (fully reversible)

```
sudo rm /etc/systemd/system/cengine-account01.service.d/10-p0-continuity-release.conf
sudo rmdir --ignore-fail-on-non-empty /etc/systemd/system/cengine-account01.service.d
sudo systemctl daemon-reload
sudo systemctl restart cengine-account01
```

The engine returns to the in-place `/opt/cengine` source. No operational data changes
across either direction (same `CENGINE_OPERATIONAL_ROOT`).

---

## M8.6 — operational certification criteria

Do **not** claim certification until observed runtime evidence supports every line.
Gather evidence from journald (`journalctl -u cengine-account01 --since '<restart>'`) and
the read-only gateway (loopback `127.0.0.1:8793`), not from code inspection.

| # | Criterion | Observable evidence |
|---|---|---|
| 1 | Correct paper-account identity | log/health shows `account=account01`, `mode=paper`, paper broker endpoint; NOT live |
| 2 | SIP authentication + subscription continuity | `state=subscribed feed=sip`, authenticated; no `attempt=N` reconnect storm; `reconnects` not climbing |
| 3 | Symbol-level quarantine | on an in-session gap: `feed-quarantined <SYM>` for ONE symbol, feed stays up for others; `handler_errors` not climbing |
| 4 | Successful historical gap recovery | warm-up scheduler re-warms the invalidated symbol; `feed quarantine lifted` on a contiguous bar |
| 5 | Dynamic universe synchronization | `universe.txt` read from the operational root; subscription set tracks published universe |
| 6 | Portfolio optimizer initialization | `allocation_policy` leaves `warming_up`; `covariance_source` populated (not `n/a`) |
| 7 | Broker reconciliation | startup reconcile completes; no divergence kill-switch; positions match broker |
| 8 | Native pre-trade risk enforcement | C++ RiskEngine authoritative on the order path (orders routed through it; no bypass) |
| 9 | Journal continuity | `state/audit.jsonl` sequence is gap-free across the restart (AuditJournal reopen check passes) |
| 10 | No duplicate ownership or execution | account01 ownership lease acquired; no lease conflict; single OrderManager |
| 11 | No impact on account02 | `cengine-account02` stays `active`; its journal/positions/lease unchanged; no shared-file contention observed |

### Evidence-gathering commands

```
# restart time + no reconnect storm + account identity
journalctl -u cengine-account01 --since '-15 min' --no-pager | \
  grep -E 'account0|mode=|feed=sip|subscribed|reconnect|attempt=' | tail -40
# quarantine / recovery / optimizer readiness
journalctl -u cengine-account01 --since '-15 min' --no-pager | \
  grep -E 'feed-quarantined|quarantine lifted|allocation_policy|covariance|warming_up' | tail -40
# journal continuity (sequence must be contiguous)
tail -3 /opt/cengine/state/audit.jsonl
# account02 untouched
systemctl is-active cengine-account02 ; tail -1 /opt/cengine/state/account02/audit.jsonl
```

Observe across at least one SIP session boundary (overnight/weekend) to confirm the
session-aware gate does not feed-quarantine on the expected gap.
