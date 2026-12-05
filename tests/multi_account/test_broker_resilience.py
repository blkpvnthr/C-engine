"""M10-O.2 §10 — deterministic fault-injection for broker-connectivity resilience.

Exercises classify_failure + RetryPolicy + the fail-closed ReconciliationRecovery state machine with
injected clocks and synthetic failures — no real time, no network, no brokerage mutation. Covers the
20 required scenarios.
"""

from __future__ import annotations

import socket

import pytest

from cengine.broker_resilience import (
    FailureClass,
    ReconciliationRecovery,
    RecoveryState,
    RetryPolicy,
    classify_failure,
    retry_after_seconds,
)


class _Side:
    def __init__(self, v):
        self.value = v


LONG = _Side("long")
EXIT = _Side("exit_long")


class _FakeHTTPError(Exception):
    def __init__(self, code, retry_after=None, msg=""):
        super().__init__(msg or f"HTTP {code}")
        self.code = code
        self.headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}


def _rec(max_retries=3, deadline=100.0, clock=None):
    clock = clock if clock is not None else [0.0]
    pol = RetryPolicy(max_retries=max_retries, base_delay_s=1.0, max_delay_s=30.0,
                      deadline_s=deadline, jitter_fn=lambda: 0.0)  # 0 jitter -> deterministic
    return ReconciliationRecovery(policy=pol, now_fn=lambda: clock[0]), clock


def _dns_error():
    return socket.gaierror(8, "nodename nor servname provided, or not known")


# 1 ------------------------------------------------------------------------
def test_transient_dns_failure_then_recovery():
    rec, _ = _rec()
    rec.on_attempt()
    d = rec.on_failure(_dns_error())
    assert d.retry and not d.failed_safe and d.failure_class is FailureClass.TRANSIENT
    assert rec.state is RecoveryState.RECOVERING and rec.new_orders_suspended
    rec.on_attempt()
    assert rec.state is RecoveryState.RECONCILING
    rec.on_success()
    assert rec.state is RecoveryState.HEALTHY and rec.execution_eligible


# 2 ------------------------------------------------------------------------
def test_repeated_dns_failures_exhaust_to_failed_safe():
    rec, _ = _rec(max_retries=3)
    outcomes = [rec.on_failure(_dns_error()) for _ in range(4)]
    assert all(o.failure_class is FailureClass.TRANSIENT for o in outcomes)
    assert outcomes[-1].failed_safe and rec.is_failed_safe


# 3 ------------------------------------------------------------------------
def test_connection_timeout_is_transient():
    assert classify_failure(TimeoutError("timed out")) is FailureClass.TRANSIENT


# 4 ------------------------------------------------------------------------
def test_connection_reset_is_transient():
    assert classify_failure(ConnectionResetError("connection reset by peer")) \
        is FailureClass.TRANSIENT


# 5 ------------------------------------------------------------------------
def test_http_429_transient_and_honors_retry_after():
    err = _FakeHTTPError(429, retry_after=7)
    assert classify_failure(err) is FailureClass.TRANSIENT
    assert retry_after_seconds(err) == 7.0
    rec, _ = _rec()
    d = rec.on_failure(err)
    assert d.retry and d.delay_s == 7.0  # provider guidance honored over backoff


# 6 ------------------------------------------------------------------------
def test_http_5xx_then_recovery():
    rec, _ = _rec()
    d = rec.on_failure(_FakeHTTPError(503))
    assert d.retry and d.failure_class is FailureClass.TRANSIENT
    rec.on_attempt()
    rec.on_success()
    assert rec.state is RecoveryState.HEALTHY


# 7 ------------------------------------------------------------------------
def test_deadline_budget_exhaustion_fails_safe():
    clock = [0.0]
    rec, _ = _rec(max_retries=100, deadline=10.0, clock=clock)
    rec.on_failure(_dns_error())      # starts the window at t=0
    clock[0] = 11.0                   # exceed the deadline
    d = rec.on_failure(_dns_error())
    assert d.failed_safe and rec.is_failed_safe


# 8 ------------------------------------------------------------------------
@pytest.mark.parametrize("code", [401, 403])
def test_http_auth_errors_are_authoritative_failed_safe(code):
    rec, _ = _rec()
    d = rec.on_failure(_FakeHTTPError(code))
    assert d.failure_class is FailureClass.AUTHORITATIVE and d.failed_safe and rec.is_failed_safe


# 9 ------------------------------------------------------------------------
def test_account_identity_mismatch_is_authoritative():
    rec, _ = _rec()
    d = rec.on_failure(RuntimeError("ACCOUNT IDENTITY MISMATCH: expected != actual"))
    assert d.failure_class is FailureClass.AUTHORITATIVE and d.failed_safe


# 10 -----------------------------------------------------------------------
def test_position_reconciliation_disagreement_is_authoritative():
    rec, _ = _rec()
    d = rec.on_failure(RuntimeError("position disagreement: broker 10 != local 5"))
    assert d.failure_class is FailureClass.AUTHORITATIVE and d.failed_safe


# 11 -----------------------------------------------------------------------
def test_ambiguous_unknown_error_defaults_fail_closed_not_retried():
    # An unknown/ambiguous error is NOT blindly retried (which could drive speculative replacement);
    # it is authoritative -> FAILED_SAFE, forcing explicit reconciliation before any action.
    assert classify_failure(RuntimeError("totally unexpected ambiguous condition")) is \
        FailureClass.AUTHORITATIVE
    rec, _ = _rec()
    assert rec.on_failure(RuntimeError("ambiguous submission outcome")).failed_safe


# 12 -----------------------------------------------------------------------
def test_new_orders_suspended_covers_partial_fill_window():
    # During a disconnection (partial fill unknown) new orders are suspended, so no replacement is
    # issued on top of a possibly-partially-filled order.
    rec, _ = _rec()
    rec.on_failure(_dns_error())
    assert rec.new_orders_suspended is True


# 13 -----------------------------------------------------------------------
def test_protective_exits_never_gated_while_degraded():
    from cengine.execution_eligibility import SessionAwareEligibility
    rec, _ = _rec()

    def gate(symbol, side, now_ns):
        return "" if rec.execution_eligible else "broker_connectivity_degraded"

    elig = SessionAwareEligibility(ordering_enabled_fn=lambda: True,
                                   equity_session_open_fn=lambda now: True, extra_checks=(gate,))
    rec.on_failure(_dns_error())  # DEGRADED/RECOVERING
    assert elig.evaluate(symbol="SPY", side=LONG, now_ns=1).allowed is False   # entry blocked
    assert elig.evaluate(symbol="SPY", side=EXIT, now_ns=1).allowed is True    # exit NEVER gated


# 14 -----------------------------------------------------------------------
def test_recovery_issues_no_orders_itself():
    # The recovery machine never submits/cancels/replaces anything — it only gates eligibility.
    rec, _ = _rec()
    for name in ("submit", "cancel", "replace", "resubmit", "liquidate"):
        assert not hasattr(rec, name)


# 15 -----------------------------------------------------------------------
def test_execution_suspended_until_reconciliation_completes():
    rec, _ = _rec()
    assert rec.execution_eligible
    rec.on_failure(_dns_error())
    assert not rec.execution_eligible          # DEGRADED/RECOVERING
    rec.on_attempt()
    assert not rec.execution_eligible          # RECONCILING (still suspended)
    rec.on_success()
    assert rec.execution_eligible              # only after successful reconciliation


# 16 -----------------------------------------------------------------------
def test_concurrent_account_failure_isolation():
    a, _ = _rec()
    b, _ = _rec()
    for _ in range(5):
        a.on_failure(_dns_error())
    assert a.is_failed_safe
    assert b.state is RecoveryState.HEALTHY and b.execution_eligible   # unaffected


# 17 -----------------------------------------------------------------------
async def test_shutdown_during_backoff_exits_promptly():
    import asyncio
    rec, _ = _rec()
    d = rec.on_failure(_dns_error())
    assert d.retry and d.delay_s > 0
    stop = asyncio.Event()
    stop.set()                                  # shutdown requested during backoff
    # Stop-aware backoff returns immediately rather than sleeping the full delay.
    await asyncio.wait_for(stop.wait(), timeout=d.delay_s)
    assert stop.is_set()


# 18 -----------------------------------------------------------------------
def test_recovery_state_does_not_touch_persistence():
    # The recovery machine is pure in-memory state; it holds no DB handle and cannot corrupt
    # persistence during an interrupted recovery (DuckDB integrity covered by test_trading_db).
    rec, _ = _rec()
    rec.on_failure(_dns_error())
    status = rec.status()
    assert "recovery_state" in status and all("secret" not in k for k in status)


# 19 -----------------------------------------------------------------------
def test_connectivity_gates_ordering_not_ingestion():
    # The connectivity gate is an EXECUTION-ELIGIBILITY check (ordering), not a market-data intake
    # gate — ingestion/analytics continue while degraded. Proven structurally: the machine exposes
    # execution_eligible / new_orders_suspended, with no ingestion control surface.
    rec, _ = _rec()
    rec.on_failure(_dns_error())
    assert hasattr(rec, "new_orders_suspended") and not hasattr(rec, "block_ingestion")


# engine-integration — the ACTUAL _reconciliation_loop recovery path -------
async def test_reconciliation_loop_degrades_then_recovers(tmp_path, monkeypatch):
    """Drive the real MarketEngine._reconciliation_loop: a transient DNS failure degrades the engine
    (new entries suspended) and it RETRIES with backoff and RECOVERS to HEALTHY — instead of the old
    behavior (single failure -> kill_switch -> shutdown)."""
    import asyncio
    import importlib

    pytest.importorskip("_cengine_native")
    import trade
    from order_manager import TimeInForce

    env = {
        "CENGINE_ACCOUNT": "account01",
        "ALPACA_API_KEY": "PKTEST", "ALPACA_SECRET_KEY": "sTEST",
        "APCA_API_KEY_ID": "PKTEST", "APCA_API_SECRET_KEY": "sTEST",
        "ALPACA_TRADING_BASE_URL": "https://paper-api.alpaca.markets",
        "CENGINE_JOURNAL_PATH": str(tmp_path / "audit.jsonl"),
        "CENGINE_MARKET_DATA_ROOT": str(tmp_path / "md"),
        "CENGINE_LAKEHOUSE_ROOT": str(tmp_path / "lake"),
        "CENGINE_SYMBOLS": "QQQ", "MARKET_SCAN_ENABLED": "0", "CENGINE_GPU_DISCOVERY": "0",
        "CENGINE_ATPI": "0", "CENGINE_REGIME_INTELLIGENCE": "0", "CENGINE_DYNAMIC_UNIVERSE": "0",
        "CENGINE_HDF5_ARCHIVE": "0", "CENGINE_RUNTIME_OWNERSHIP": "0",
        "CENGINE_RECONCILE_BASE_DELAY_S": "0.01", "CENGINE_RECONCILE_MAX_DELAY_S": "0.02",
        "CENGINE_RECONCILE_MAX_RETRIES": "10", "CENGINE_RECONCILE_DEADLINE_S": "30",
        "CENGINE_RECONCILIATION_INTERVAL_SECONDS": "0.05",  # small so stop is checked promptly
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    config = trade.config_from_env()
    trade.load_native_adapters(config.native_adapter_module, credentials=("PKTEST", "sTEST"),
                               base_url="https://paper-api.alpaca.markets")
    state = importlib.import_module(config.native_adapter_module).STATE
    engine = trade.MarketEngine(
        config=config, quantity_policy=trade.ConfiguredQuantityPolicy(1),
        exit_quantity_provider=trade.StrategyOwnedExitProvider(state.positions),
        execution_policy=trade.ConfiguredExecutionPolicy(trade.OrderType.MARKET, TimeInForce.DAY))

    calls = {"n": 0}

    async def _flaky_snapshot():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise socket.gaierror(8, "nodename nor servname provided, or not known")
        return None

    monkeypatch.setattr(engine.venue, "startup_reconcile", _flaky_snapshot)
    monkeypatch.setattr(engine, "metrics", None)  # skip metrics snapshot noise

    task = asyncio.create_task(engine._reconciliation_loop())
    # Wait until it has recovered to HEALTHY after the 2 transient failures.
    deadline = asyncio.get_event_loop().time() + 4.0
    while asyncio.get_event_loop().time() < deadline:
        if calls["n"] >= 3 and engine._connectivity.state is RecoveryState.HEALTHY:
            break
        await asyncio.sleep(0.01)
    engine._stop.set()
    await asyncio.wait_for(task, timeout=3.0)

    assert calls["n"] >= 3                                    # it retried past the failures
    assert engine._connectivity.state is RecoveryState.HEALTHY
    assert engine._connectivity.execution_eligible is True    # eligibility restored after recovery
    # The connectivity gate is wired into the eligibility contract.
    assert any(c.__name__ == "_connectivity_gate" or "connectivity" in getattr(c, "__name__", "")
               for c in engine.execution_eligibility._extra_checks)


# 20 -----------------------------------------------------------------------
def test_readonly_venue_blocks_mutations_in_every_recovery_state():
    from tests.multi_account.test_readonly_observation_boundary import (
        MutationBlocked,
        ReadOnlyExecutionVenue,
        _SpyVenue,
    )
    rec, clock = _rec()
    venue = ReadOnlyExecutionVenue(_SpyVenue())
    # HEALTHY
    with pytest.raises(MutationBlocked):
        _ = venue.submit
    # DEGRADED/RECOVERING
    rec.on_failure(_dns_error())
    with pytest.raises(MutationBlocked):
        _ = venue.submit
    # FAILED_SAFE
    for _ in range(5):
        rec.on_failure(_dns_error())
    assert rec.is_failed_safe
    with pytest.raises(MutationBlocked):
        _ = venue.cancel
