"""M9.12 — exclusive brokerage-account ownership lease (directive §11 "Exclusive brokerage ownership").

A local, atomic lock guards against two C-Engine EXECUTION runtimes managing the same account. It fails
closed against an active owner, reclaims only a STALE owner, and never stores credentials. (It cannot
guard against an external app on another account/host — documented in the module.)
"""
from __future__ import annotations

import time

from cengine.runtime.account_ownership import AccountOwnershipLease


def test_lease_acquire_and_release(tmp_path):
    lease = AccountOwnershipLease(account_key="paper:acct", lock_dir=tmp_path, owner="engineA")
    assert lease.acquire() is True
    assert lease.current_owner() == "engineA"
    lease.release()
    assert lease.current_owner() is None


def test_second_owner_fails_closed(tmp_path):
    a = AccountOwnershipLease(account_key="paper:acct", lock_dir=tmp_path, owner="engineA")
    b = AccountOwnershipLease(account_key="paper:acct", lock_dir=tmp_path, owner="engineB")
    assert a.acquire() is True
    assert b.acquire() is False            # fail closed; never steals an active owner
    assert b.current_owner() == "engineA"


def test_stale_owner_reclaimable(tmp_path):
    a = AccountOwnershipLease(account_key="paper:acct", lock_dir=tmp_path, owner="engineA",
                             heartbeat_ttl_s=0.0)
    assert a.acquire() is True
    time.sleep(0.01)
    b = AccountOwnershipLease(account_key="paper:acct", lock_dir=tmp_path, owner="engineB",
                             heartbeat_ttl_s=0.0)
    assert b.acquire() is True             # stale A reclaimed (not stolen from an active runtime)
    assert b.current_owner() == "engineB"


def test_lease_does_not_expose_credentials(tmp_path):
    lease = AccountOwnershipLease(account_key="paper:acct", lock_dir=tmp_path, owner="engineA")
    lease.acquire()
    content = (tmp_path / lease.lock_filename).read_text()
    assert "ALPACA" not in content and "SECRET" not in content and "KEY" not in content.upper()


def test_heartbeat_keeps_ownership(tmp_path):
    a = AccountOwnershipLease(account_key="paper:acct", lock_dir=tmp_path, owner="engineA",
                             heartbeat_ttl_s=100.0)
    assert a.acquire() is True
    a.heartbeat()
    assert a.current_owner() == "engineA"
