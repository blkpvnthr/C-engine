"""M10 Stage 2 — runtime-ownership hardening (§1/§3 of the continuation directive).

Ownership identity must derive from the VERIFIED brokerage account number + the
canonical brokerage environment, not the API key id — so two different API keys
that authenticate the SAME account cannot both acquire execution ownership (T3),
and endpoint aliases cannot bypass it. The existing account01 (key_id-based)
legacy lock must still be respected: an active legacy owner blocks acquisition.
All deterministic via injected clock + liveness (no real process/network).
"""

from __future__ import annotations

from cengine.runtime_ownership import (
    DEFAULT_STALE_AFTER_NS,
    OwnershipRecord,
    RuntimeOwnershipGuard,
    account_key,
    account_ownership_key,
    canonical_environment,
    find_active_conflict,
    plan_ownership,
)

PAPER = "https://paper-api.alpaca.markets"


# ------------------------------------------------------------ canonical env
def test_canonical_environment_collapses_endpoint_aliases():
    paper_aliases = [
        "https://paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets/",
        "https://paper-api.alpaca.markets/v2",
        "https://paper-api.alpaca.markets/v2/",
    ]
    assert len({canonical_environment(u) for u in paper_aliases}) == 1
    assert canonical_environment("https://paper-api.alpaca.markets/v2") == "paper"
    assert canonical_environment("https://api.alpaca.markets") == "live"
    # paper and live never collapse together
    assert canonical_environment("https://paper-api.alpaca.markets") != canonical_environment(
        "https://api.alpaca.markets"
    )


# ------------------------------------------------------------ account key
def test_account_key_independent_of_api_key():
    # Same account + env -> same key regardless of which API key authenticated (T3).
    k1 = account_ownership_key("PA3ABCDEF", "paper")
    k2 = account_ownership_key("PA3ABCDEF", "paper")
    assert k1 == k2


def test_account_key_differs_by_account_and_env():
    assert account_ownership_key("PA3AAA", "paper") != account_ownership_key("PA3BBB", "paper")
    assert account_ownership_key("PA3AAA", "paper") != account_ownership_key("PA3AAA", "live")


def test_account_key_is_nonsecret_and_bounded():
    key = account_ownership_key("PA3SECRETacct", "paper")
    assert "PA3SECRETacct" not in key
    assert len(key) <= 32 and key.isalnum()


# ------------------------------------------------------------ legacy conflict
def _rec(path, token="other:1:1.0", hb=1000):
    return OwnershipRecord(
        account_key="legacyhash", owner_pid=4242, owner_token=token,
        hostname="h", journal_path=str(path), started_ns=hb, heartbeat_ns=hb,
    )


def test_find_active_conflict_blocks_on_live_fresh_legacy_owner(tmp_path):
    legacy = tmp_path / "runtime-ownership-legacy.json"
    from cengine.runtime_ownership import _write_atomic

    _write_atomic(legacy, _rec(legacy, hb=10_000))
    conflict = find_active_conflict(
        [legacy], now_ns=10_000, stale_after_ns=DEFAULT_STALE_AFTER_NS,
        is_alive=lambda r: True,
    )
    assert conflict is not None
    assert conflict.journal_path == str(legacy)


def test_find_active_conflict_ignores_dead_or_stale_legacy(tmp_path):
    legacy = tmp_path / "runtime-ownership-legacy.json"
    from cengine.runtime_ownership import _write_atomic

    _write_atomic(legacy, _rec(legacy, hb=0))
    # dead owner
    assert find_active_conflict([legacy], now_ns=10_000, stale_after_ns=DEFAULT_STALE_AFTER_NS,
                                is_alive=lambda r: False) is None
    # alive but stale heartbeat
    assert find_active_conflict([legacy], now_ns=10**12, stale_after_ns=DEFAULT_STALE_AFTER_NS,
                                is_alive=lambda r: True) is None
    # missing path
    assert find_active_conflict([tmp_path / "nope.json"], now_ns=1, stale_after_ns=1,
                                is_alive=lambda r: True) is None


# ------------------------------------------------------------ guard behavior
def _guard(tmp_path, acct_number, env, *, legacy=(), pid_token="me:1:1.0", now=5000):
    lock = tmp_path / f"runtime-ownership-acct-{account_ownership_key(acct_number, env)}.json"
    g = RuntimeOwnershipGuard(
        lock_path=lock,
        account_key=account_ownership_key(acct_number, env),
        journal_path=str(tmp_path / "audit.jsonl"),
        legacy_lock_paths=tuple(legacy),
        now_fn=lambda: now,
        is_alive=lambda r: True,
    )
    return g, lock


def test_different_accounts_acquire_independently(tmp_path):
    g1, _ = _guard(tmp_path, "PA3AAA", "paper")
    g2, _ = _guard(tmp_path, "PA3BBB", "paper")
    assert g1.acquire().acquired
    assert g2.acquire().acquired  # different account -> no conflict


def test_same_account_second_process_is_blocked(tmp_path):
    # Two DISTINCT processes (distinct owner tokens) targeting one account lock:
    # the first acquires, the second is refused. Exercised via try_acquire so the
    # two "processes" have genuinely different identity tokens (a single test
    # process otherwise shares one token).
    from cengine.runtime_ownership import try_acquire

    key = account_ownership_key("PA3AAA", "paper")
    lock = tmp_path / f"runtime-ownership-acct-{key}.json"

    def _record(token):
        return OwnershipRecord(
            account_key=key, owner_pid=1, owner_token=token, hostname="h",
            journal_path=str(tmp_path / "audit.jsonl"), started_ns=5000, heartbeat_ns=5000,
        )

    r1 = try_acquire(lock, _record("procA:1:1.0"), now_ns=5000,
                     stale_after_ns=DEFAULT_STALE_AFTER_NS, is_alive=lambda r: True)
    assert r1.acquired
    r2 = try_acquire(lock, _record("procB:2:2.0"), now_ns=5001,
                     stale_after_ns=DEFAULT_STALE_AFTER_NS, is_alive=lambda r: True)
    assert not r2.acquired
    assert r2.reason == "conflict_live_owner"


def test_active_legacy_owner_blocks_new_format_acquire(tmp_path):
    from cengine.runtime_ownership import _write_atomic

    legacy = tmp_path / "runtime-ownership-legacykey.json"
    _write_atomic(legacy, _rec(legacy, hb=5000))
    g, _ = _guard(tmp_path, "PA3AAA", "paper", legacy=[legacy], now=5000)
    res = g.acquire()
    assert not res.acquired
    assert res.reason == "conflict_legacy_owner"


def test_release_and_heartbeat_owner_specific(tmp_path):
    g, lock = _guard(tmp_path, "PA3AAA", "paper")
    assert g.acquire().acquired
    assert g.heartbeat() is True
    assert g.release() is True
    # after release a fresh guard can acquire
    g2, _ = _guard(tmp_path, "PA3AAA", "paper")
    assert g2.acquire().acquired


# ------------------------------------------------------------ plan_ownership
def test_plan_ownership_uses_account_number_when_verified(tmp_path):
    plan = plan_ownership(
        lock_dir=tmp_path, endpoint=PAPER + "/v2", key_id="PKANYKEY",
        account_number="PA3VERIFIED", expected_account_number=None,
    )
    assert plan.keyed_by == "account_number"
    assert not plan.mismatch
    assert plan.account_key == account_ownership_key("PA3VERIFIED", "paper")
    # the legacy key-id lock is respected as a legacy path
    legacy_lock = tmp_path / f"runtime-ownership-{account_key(PAPER + '/v2', 'PKANYKEY')}.json"
    assert legacy_lock in plan.legacy_lock_paths


def test_plan_ownership_same_account_different_keys_same_lock(tmp_path):
    # Different API keys, same verified account + endpoint -> same ownership lock.
    p1 = plan_ownership(lock_dir=tmp_path, endpoint=PAPER, key_id="PKKEY_A",
                        account_number="PA3SAME", expected_account_number=None)
    p2 = plan_ownership(lock_dir=tmp_path, endpoint=PAPER, key_id="PKKEY_B",
                        account_number="PA3SAME", expected_account_number=None)
    assert p1.lock_path == p2.lock_path
    assert p1.account_key == p2.account_key


def test_plan_ownership_endpoint_alias_same_lock(tmp_path):
    p1 = plan_ownership(lock_dir=tmp_path, endpoint=PAPER, key_id="K",
                        account_number="PA3SAME", expected_account_number=None)
    p2 = plan_ownership(lock_dir=tmp_path, endpoint=PAPER + "/v2/", key_id="K",
                        account_number="PA3SAME", expected_account_number=None)
    assert p1.lock_path == p2.lock_path  # alias cannot bypass


def test_plan_ownership_expected_mismatch_fails_closed(tmp_path):
    plan = plan_ownership(lock_dir=tmp_path, endpoint=PAPER, key_id="K",
                          account_number="PA3ACTUAL", expected_account_number="PA3EXPECTED")
    assert plan.mismatch  # non-empty -> caller must refuse to start


def test_plan_ownership_falls_back_to_legacy_when_unverified(tmp_path):
    plan = plan_ownership(lock_dir=tmp_path, endpoint=PAPER, key_id="PKLEGACY",
                          account_number=None, expected_account_number=None)
    assert plan.keyed_by == "api_key_legacy"
    assert plan.account_key == account_key(PAPER, "PKLEGACY")
    assert plan.legacy_lock_paths == ()
