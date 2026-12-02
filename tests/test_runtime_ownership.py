"""Account-scoped runtime ownership (directive §9 + §11 ownership regressions).

Prevents two C-Engine runtimes from operating the SAME brokerage account/journal
at once, while allowing the same application to run DIFFERENT accounts concurrently.
Detection must not rely solely on a stored PID (PIDs are reused): ownership is keyed
by (account, pid, process-start token). It must not claim exclusivity against
external/uncooperative applications -- it is a cooperative, local guard.
"""

from __future__ import annotations

import os

import pytest

from cengine.runtime_ownership import (
    AcquireResult,
    OwnershipRecord,
    account_key,
    read_record,
    try_acquire,
    try_heartbeat,
    try_release,
)

STALE = 30_000_000_000  # 30s in ns


def _rec(pid=111, token="boot-A", account="acct-1", hb=1_000, started=1_000,
         journal="/x/state/audit.jsonl", host="h1"):
    return OwnershipRecord(
        account_key=account, owner_pid=pid, owner_token=token, hostname=host,
        journal_path=journal, started_ns=started, heartbeat_ns=hb,
    )


def _alive_set(*records):
    live = {(r.owner_pid, r.owner_token) for r in records}
    return lambda rec: (rec.owner_pid, rec.owner_token) in live


# --------------------------------------------------------------- account key
def test_account_key_is_stable_and_nonsecret():
    k1 = account_key("https://paper-api.alpaca.markets", "AKABC")
    k2 = account_key("https://paper-api.alpaca.markets", "AKABC")
    assert k1 == k2
    assert "AKABC" not in k1  # does not leak the key id
    assert account_key("https://api.alpaca.markets", "AKABC") != k1  # endpoint-scoped


def test_different_accounts_get_different_keys():
    assert account_key("https://paper-api.alpaca.markets", "AKA") != \
        account_key("https://paper-api.alpaca.markets", "AKB")


# ----------------------------------------------------------------- acquire
def test_fresh_acquire_writes_record(tmp_path):
    lock = tmp_path / "own.json"
    mine = _rec()
    res = try_acquire(lock, mine, now_ns=2_000, stale_after_ns=STALE,
                      is_alive=_alive_set())
    assert isinstance(res, AcquireResult)
    assert res.acquired is True
    assert res.reason == "fresh"
    on_disk = read_record(lock)
    assert on_disk.owner_pid == mine.owner_pid
    assert on_disk.heartbeat_ns == 2_000


def test_conflict_when_live_owner_holds_lock(tmp_path):
    lock = tmp_path / "own.json"
    other = _rec(pid=222, token="boot-OTHER", hb=1_900)
    try_acquire(lock, other, now_ns=1_900, stale_after_ns=STALE, is_alive=_alive_set())
    mine = _rec(pid=333, token="boot-MINE")
    res = try_acquire(lock, mine, now_ns=2_000, stale_after_ns=STALE,
                      is_alive=_alive_set(other))  # other still alive + fresh heartbeat
    assert res.acquired is False
    assert res.reason == "conflict_live_owner"
    assert res.existing.owner_pid == 222
    # lock must still belong to the live owner
    assert read_record(lock).owner_pid == 222


def test_reclaim_when_owner_dead(tmp_path):
    lock = tmp_path / "own.json"
    dead = _rec(pid=222, token="boot-DEAD", hb=1_990)
    try_acquire(lock, dead, now_ns=1_990, stale_after_ns=STALE, is_alive=_alive_set())
    mine = _rec(pid=333, token="boot-MINE")
    res = try_acquire(lock, mine, now_ns=2_000, stale_after_ns=STALE,
                      is_alive=_alive_set())  # nobody alive
    assert res.acquired is True
    assert res.reason == "reclaimed_dead"
    assert read_record(lock).owner_pid == 333


def test_reclaim_when_pid_reused_with_different_token(tmp_path):
    # PID 222 is alive but it is a DIFFERENT process (token mismatch) -> not the owner.
    lock = tmp_path / "own.json"
    old = _rec(pid=222, token="boot-OLD", hb=1_990)
    try_acquire(lock, old, now_ns=1_990, stale_after_ns=STALE, is_alive=_alive_set())
    reused = _rec(pid=222, token="boot-NEW-REUSED")  # same pid, different boot token
    res = try_acquire(lock, reused, now_ns=2_000, stale_after_ns=STALE,
                      is_alive=_alive_set(reused))  # only the reused pid/token is live
    assert res.acquired is True
    assert res.reason == "reclaimed_dead"  # original owner token is not alive
    assert read_record(lock).owner_token == "boot-NEW-REUSED"


def test_reclaim_when_heartbeat_stale_even_if_pid_alive(tmp_path):
    lock = tmp_path / "own.json"
    stuck = _rec(pid=222, token="boot-STUCK", hb=1_000)
    try_acquire(lock, stuck, now_ns=1_000, stale_after_ns=STALE, is_alive=_alive_set())
    mine = _rec(pid=333, token="boot-MINE")
    # now_ns far beyond stale window; owner pid still "alive" but heartbeat is stale
    res = try_acquire(lock, mine, now_ns=1_000 + STALE + 1, stale_after_ns=STALE,
                      is_alive=_alive_set(stuck))
    assert res.acquired is True
    assert res.reason == "reclaimed_stale"
    assert read_record(lock).owner_pid == 333


# ----------------------------------------------------------------- heartbeat
def test_heartbeat_updates_only_for_current_owner(tmp_path):
    lock = tmp_path / "own.json"
    mine = _rec(pid=111, token="boot-A", hb=1_000)
    try_acquire(lock, mine, now_ns=1_000, stale_after_ns=STALE, is_alive=_alive_set())
    assert try_heartbeat(lock, owner_token="boot-A", now_ns=5_000) is True
    assert read_record(lock).heartbeat_ns == 5_000
    # a non-owner must not be able to heartbeat the lock
    assert try_heartbeat(lock, owner_token="boot-OTHER", now_ns=9_000) is False
    assert read_record(lock).heartbeat_ns == 5_000


# ----------------------------------------------------------------- release
def test_release_only_by_owner(tmp_path):
    lock = tmp_path / "own.json"
    mine = _rec(pid=111, token="boot-A")
    try_acquire(lock, mine, now_ns=1_000, stale_after_ns=STALE, is_alive=_alive_set())
    assert try_release(lock, owner_token="boot-OTHER") is False
    assert lock.exists()
    assert try_release(lock, owner_token="boot-A") is True
    assert not lock.exists()


def test_release_missing_lock_is_noop(tmp_path):
    assert try_release(tmp_path / "nope.json", owner_token="boot-A") is False


# -------------------------------------------------- real-process (wired) paths
def test_guard_real_process_acquire_heartbeat_diagnostics_release(tmp_path):
    from cengine.runtime_ownership import RuntimeOwnershipGuard

    lock = tmp_path / "own.json"
    g = RuntimeOwnershipGuard(
        lock_path=lock, account_key="acct-X",
        journal_path=str(tmp_path / "audit.jsonl"))
    res = g.acquire()
    assert res.acquired is True and res.reason == "fresh"
    assert g.heartbeat() is True
    diag = g.diagnostics()
    assert diag["held"] is True and diag["held_by_self"] is True
    assert diag["owner_pid"] == os.getpid()
    assert g.release() is True
    assert not lock.exists()


def test_default_liveness_detects_self_alive_and_dead_pid():
    import socket
    from dataclasses import replace

    from cengine.runtime_ownership import _default_is_owner_alive, current_process_token

    self_rec = OwnershipRecord(
        account_key="a", owner_pid=os.getpid(), owner_token=current_process_token(),
        hostname=socket.gethostname(), journal_path="j", started_ns=1, heartbeat_ns=1)
    assert _default_is_owner_alive(self_rec) is True
    dead = replace(self_rec, owner_pid=2_000_000_000, owner_token="dead:2000000000")
    assert _default_is_owner_alive(dead) is False
