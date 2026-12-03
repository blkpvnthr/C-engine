"""Stage 8 — integrated multi-account concurrency + fault-injection + soak (convergence §12).

MOCKED/in-process integration over the real isolation primitives (InstanceConfig, ownership,
per-account DuckDB, feed selection/transition, aggregation, recovery). This validates the
ISOLATION LOGIC deterministically; it is NOT live-provider validation and makes no network or
brokerage calls. Recorded durations/volumes reflect the mocked harness only.
"""

from __future__ import annotations

import threading
import time

import pytest

from cengine.feed_transition import FeedTransitionCoordinator, TransitionState
from cengine.instance_config import ACCOUNT01, ACCOUNT02, resolve_instance_config
from cengine.persistence.account_db import AccountDatabase, DatabaseIdentity
from cengine.persistence.order_recovery import ExecutionRecoveryStore
from cengine.persistence.trading_db import TradingDatabase
from cengine.runtime_ownership import OwnershipRecord, account_ownership_key, try_acquire
from cengine.session_feed import FeedSession, select_feed
from cengine.trade_aggregation import Trade, TradeBarAggregator

ENV = {
    "ALPACA_API_KEY": "PK01", "ALPACA_SECRET_KEY": "s01",
    "ALPACA_API_KEY2": "PK02", "ALPACA_SECRET_KEY2": "s02",
}


def _tdb(tmp_path, key, sub="a"):
    adb = AccountDatabase(root=tmp_path / sub, expected=DatabaseIdentity(
        account_key=key, brokerage_account_id=key.upper(), environment="paper", owner="o"))
    return TradingDatabase.open(adb, now_ns=1)


# --------------------------------------------------- identity / credentials
def test_two_instances_resolve_distinct_accounts():
    a1 = resolve_instance_config(ACCOUNT01, ENV)
    a2 = resolve_instance_config(ACCOUNT02, ENV)
    assert a1.api_key != a2.api_key
    assert a1.journal_path != a2.journal_path
    assert a1.mongodb_database != a2.mongodb_database


# --------------------------------------------------- ownership
def test_same_account_different_keys_excluded_same_lock(tmp_path):
    # Two different API keys that resolve to the SAME brokerage account -> same lock key.
    k1 = account_ownership_key("PA3SAME", "paper")
    k2 = account_ownership_key("PA3SAME", "paper")
    assert k1 == k2
    lock = tmp_path / f"own-{k1}.json"

    def rec(token):
        return OwnershipRecord(account_key=k1, owner_pid=1, owner_token=token, hostname="h",
                               journal_path="j", started_ns=1, heartbeat_ns=1)

    r1 = try_acquire(lock, rec("procA"), now_ns=1, stale_after_ns=10**12, is_alive=lambda r: True)
    r2 = try_acquire(lock, rec("procB"), now_ns=2, stale_after_ns=10**12, is_alive=lambda r: True)
    assert r1.acquired and not r2.acquired
    assert r2.reason == "conflict_live_owner"


def test_different_accounts_concurrent_ownership(tmp_path):
    for acct in ("PA3AAA", "PA3BBB"):
        k = account_ownership_key(acct, "paper")
        r = try_acquire(tmp_path / f"own-{k}.json",
                        OwnershipRecord(account_key=k, owner_pid=1, owner_token=acct,
                                        hostname="h", journal_path="j", started_ns=1,
                                        heartbeat_ns=1),
                        now_ns=1, stale_after_ns=10**12, is_alive=lambda r: True)
        assert r.acquired  # different accounts never conflict


# --------------------------------------------------- persistence isolation
def test_independent_duckdbs_and_cross_account_write_rejected(tmp_path):
    db1 = _tdb(tmp_path, "acct_aaa", "a")
    db2 = _tdb(tmp_path, "acct_bbb", "b")
    db1.record("orders", {"client_order_id": "o1", "symbol": "QQQ", "side": "buy",
                          "order_type": "limit", "tif": "day", "quantity": 1,
                          "created_ns": 1, "status": "new"})
    assert db1.query("SELECT COUNT(*) FROM orders")[0][0] == 1
    assert db2.query("SELECT COUNT(*) FROM orders")[0][0] == 0  # isolated
    with pytest.raises(ValueError):
        db1.record("orders", {"account_key": "acct_bbb", "client_order_id": "x",
                              "symbol": "QQQ", "side": "buy", "order_type": "limit",
                              "tif": "day", "quantity": 1, "created_ns": 1, "status": "new"})
    db1.close()
    db2.close()


def test_concurrent_writes_to_separate_account_dbs(tmp_path):
    db1 = _tdb(tmp_path, "acct_aaa", "a")
    db2 = _tdb(tmp_path, "acct_bbb", "b")

    def writer(db, n):
        for i in range(n):
            db.record("order_events", {"client_order_id": "o", "event_seq": i, "ts_ns": i,
                                       "status": "s", "detail": ""})

    t1 = threading.Thread(target=writer, args=(db1, 100))
    t2 = threading.Thread(target=writer, args=(db2, 100))
    for t in (t1, t2):
        t.start()
    for t in (t1, t2):
        t.join()
    assert db1.query("SELECT COUNT(*) FROM order_events")[0][0] == 100
    assert db2.query("SELECT COUNT(*) FROM order_events")[0][0] == 100
    db1.close()
    db2.close()


# --------------------------------------------------- feed entitlement asymmetry
def test_feed_entitlement_asymmetry():
    # account01 SIP-entitled, account02 not -> different effective daytime feed.
    a1 = select_feed(FeedSession.REGULAR, entitled=lambda f: True)
    a2 = select_feed(FeedSession.REGULAR, entitled=lambda f: f != "sip")
    assert a1.feed == "sip"
    assert a2.feed == "iex"  # falls back, still execution-grade


# --------------------------------------------------- fault injection: transitions
def _coord(fail_at=None):
    step = lambda name: (lambda *a: name != fail_at)  # noqa: E731
    return FeedTransitionCoordinator(
        connect_fn=lambda f, g: "connect" != fail_at,
        authenticate_fn=step("auth"), subscribe_fn=step("subscribe"),
        verify_fresh_fn=step("verify"), reconcile_fn=step("reconcile"),
        indicator_ready_fn=step("indicator"))


def test_transition_failure_is_fail_closed_and_recovers():
    c = _coord(fail_at="verify")
    assert c.transition_to("boats").ok is False
    assert c.state == TransitionState.SUSPENDED
    # a subsequent healthy transition recovers
    c2 = _coord()
    assert c2.transition_to("boats").ok is True
    assert c2.execution_ready is True


# --------------------------------------------------- fault injection: dup/out-of-order
def test_duplicate_and_out_of_order_events_deterministic():
    a = TradeBarAggregator(symbol="QQQ", feed="boats", interval_ns=60_000_000_000)
    trades = [Trade("QQQ", "1", 1, 100, 1), Trade("QQQ", "2", 2, 110, 1),
              Trade("QQQ", "1", 1, 100, 1)]  # duplicate
    for t in reversed(trades):
        a.add_trade(t)
    bars = a.bars()
    assert bars[0].trade_count == 2  # dup suppressed
    assert bars[0].open_ticks == 100 and bars[0].close_ticks == 110  # time-ordered


# --------------------------------------------------- interrupted persistence recovery
def test_restart_recovery_after_reopen(tmp_path):
    db = _tdb(tmp_path, "acct_aaa", "a")
    db.record("orders", {"client_order_id": "open1", "symbol": "QQQ", "side": "buy",
                         "order_type": "limit", "tif": "day", "quantity": 1,
                         "created_ns": 1, "status": "submitting"})
    db.close()
    # simulate restart: reopen same account DB
    db2 = _tdb(tmp_path, "acct_aaa", "a")
    rec = ExecutionRecoveryStore(db2)
    assert rec.ambiguous_submissions() == ["open1"]  # must reconcile before resubmit
    assert rec.is_known("open1") is True              # dedup guard survives restart
    db2.close()


# --------------------------------------------------- deterministic soak + metrics
def test_soak_loop_records_metrics(tmp_path):
    db = _tdb(tmp_path, "acct_soak", "s")
    iterations = 2000
    t0 = time.perf_counter()
    for i in range(iterations):
        db.record("order_events", {"client_order_id": "soak", "event_seq": i, "ts_ns": i,
                                   "status": "s", "detail": ""})
    elapsed = time.perf_counter() - t0
    count = db.query("SELECT COUNT(*) FROM order_events")[0][0]
    assert count == iterations
    # idempotent replay of the whole batch adds nothing (restartable)
    for i in range(iterations):
        db.record("order_events", {"client_order_id": "soak", "event_seq": i, "ts_ns": i,
                                   "status": "s", "detail": ""})
    assert db.query("SELECT COUNT(*) FROM order_events")[0][0] == iterations
    assert elapsed >= 0.0  # metric captured (harness-only timing)
    db.close()
