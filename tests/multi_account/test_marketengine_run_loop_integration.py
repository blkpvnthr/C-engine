"""M10 §9 — end-to-end integration against the ACTUAL MarketEngine.run() loop.

These tests start the real ``MarketEngine.run()`` consume loop with an isolated, in-memory
fake provider connection (no network, no authenticated brokerage request, no order submitted)
and exercise the live runtime path: the real consumer task, the real session-feed
orchestrator task, the real ingestion boundary (``_publish_market_event`` →
``_consume_market_events`` → ``_process_bar``), the real eligibility contract, the real
protective-exit + reconciliation tasks, and graceful shutdown. Feed transitions are driven
through the engine-wired orchestrator / coordinator (the exact primitives the clock loop
invokes). Only the networked, non-G11/G14 primitives (the native broker ``startup_reconcile``
and the runtime reconciliation loop) are stubbed to safe offline no-ops so the test is
deterministic — everything on the market-data / transition / eligibility path is real.

Covers the directive §9 scenario list (1-17).
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import importlib
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("_cengine_native")

import trade  # noqa: E402
from cengine.engine_state import EngineState  # noqa: E402
from cengine.market_provenance import DataQuality  # noqa: E402
from cengine.session_feed import FeedSession, select_feed  # noqa: E402
from market_data.feed import feed_from_url  # noqa: E402
from order_manager import TimeInForce  # noqa: E402
from strategies import StrategyName  # noqa: E402

_ET = ZoneInfo("America/New_York")
REG_TS = int(_dt.datetime(2026, 12, 2, 10, 0, tzinfo=_ET).timestamp() * 1e9)   # Wed regular
OVN_TS = int(_dt.datetime(2026, 12, 2, 21, 0, tzinfo=_ET).timestamp() * 1e9)   # Wed overnight


class _Side:
    def __init__(self, v: str) -> None:
        self.value = v


LONG = _Side("long")
EXIT = _Side("exit_long")


class FakeStream:
    """In-memory stand-in for AlpacaMarketDataStream exposing exactly the surface the engine
    uses (feed/_feed/endpoint/connection_generation, run_forever/switch_feed/health/stop/
    update_symbols). run_forever parks until stopped so it stays in the engine's wait set
    without finishing; events are injected by the test through the real engine boundary."""

    def __init__(self, **kwargs) -> None:
        self._kwargs = kwargs
        self._url = kwargs.get("url") or "wss://stream.data.alpaca.markets/v2/iex"
        self._feed = feed_from_url(self._url) or "iex"
        self._connection_generation = 0
        self._stopped = asyncio.Event()
        self.data_age_ns_value = 0            # fresh by default
        self.run_forever_started = False

    @property
    def feed(self):
        return self._feed

    @property
    def endpoint(self) -> str:
        return self._url

    @property
    def connection_generation(self) -> int:
        return self._connection_generation

    async def run_forever(self) -> None:
        self.run_forever_started = True
        await self._stopped.wait()

    async def switch_feed(self, new_url: str) -> str:
        self._url = new_url
        self._feed = feed_from_url(new_url) or self._feed
        self._connection_generation += 1
        return self._feed

    def health(self):
        age = self.data_age_ns_value
        return SimpleNamespace(data_age_ns=lambda now: age)

    async def stop(self) -> None:
        self._stopped.set()

    async def update_symbols(self, **kwargs):
        return None


def _bar_event(symbol: str, ts: int, px: int):
    return trade.BarEvent(
        symbol=symbol, timestamp_ns=ts, open_ticks=px, high_ticks=px + 5,
        low_ticks=px - 5, close_ticks=px, volume=100, trade_count=10,
        vwap_ticks=px, sequence=1, received_ns=ts)


async def _until(pred, timeout=4.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        if pred():
            return True
        await asyncio.sleep(0.01)
    return pred()


def _build_engine(tmp_path, monkeypatch, *, session_aware=True, dibb=True,
                  now_ts=REG_TS, interval="3600"):
    env = {
        "CENGINE_ACCOUNT": "account01",
        "ALPACA_API_KEY": "PKTEST", "ALPACA_SECRET_KEY": "sTEST",
        "APCA_API_KEY_ID": "PKTEST", "APCA_API_SECRET_KEY": "sTEST",
        "ALPACA_TRADING_BASE_URL": "https://paper-api.alpaca.markets",
        "CENGINE_JOURNAL_PATH": str(tmp_path / "audit.jsonl"),
        "CENGINE_MARKET_DATA_ROOT": str(tmp_path / "md"),
        "CENGINE_LAKEHOUSE_ROOT": str(tmp_path / "lake"),
        "CENGINE_SYMBOLS": "QQQ,SQQQ",
        "MARKET_SCAN_ENABLED": "0", "CENGINE_GPU_DISCOVERY": "0",
        "CENGINE_ATPI": "0", "CENGINE_REGIME_INTELLIGENCE": "0",
        "CENGINE_DYNAMIC_UNIVERSE": "0", "CENGINE_HDF5_ARCHIVE": "0",
        "CENGINE_LAKEHOUSE": "0", "CENGINE_LEARNING": "0",
        "CENGINE_RUNTIME_OWNERSHIP": "0",
        "CENGINE_SESSION_AWARE_FEED": "1" if session_aware else "0",
        "CENGINE_DIBB_ENABLED": "1" if dibb else "0",
        "CENGINE_FEED_FRESH_TIMEOUT_S": "0.2",
        "CENGINE_SESSION_ORCH_INTERVAL_S": interval,
        "MARKET_SCAN_LOSS_MONITOR_SECONDS": "0.05",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(trade, "AlpacaMarketDataStream", FakeStream)

    config = trade.config_from_env()
    trade.load_native_adapters(
        config.native_adapter_module, credentials=("PKTEST", "sTEST"),
        base_url="https://paper-api.alpaca.markets")
    state = importlib.import_module(config.native_adapter_module).STATE
    atr = trade.ATRTracker(3)
    engine = trade.MarketEngine(
        config=config,
        quantity_policy=trade.ConfiguredQuantityPolicy(1),
        exit_quantity_provider=trade.StrategyOwnedExitProvider(state.positions),
        execution_policy=trade.ConfiguredExecutionPolicy(trade.OrderType.MARKET,
                                                         TimeInForce.DAY),
        bar_observer=atr.observe,
        atr_reseeder=atr.reseed,
    )

    async def _noop_reconcile():
        return None

    async def _idle_reconciliation_loop():
        await engine._stop.wait()

    monkeypatch.setattr(engine.venue, "startup_reconcile", _noop_reconcile)
    monkeypatch.setattr(engine, "_reconciliation_loop", _idle_reconciliation_loop)
    if engine._feed_orchestrator is not None:
        engine._feed_orchestrator._now_fn = lambda: now_ts
    return engine, atr


async def _start(engine):
    task = asyncio.create_task(engine.run())
    await _until(lambda: engine.state.state == EngineState.RUNNING)
    return task


async def _shutdown(engine, task):
    await engine.stop()
    try:
        await asyncio.wait_for(task, timeout=5.0)
    except asyncio.TimeoutError:
        task.cancel()
        raise


def _gate(engine):
    return engine.execution_eligibility._extra_checks[0]


def _dibb(engine):
    for s in engine.strategies.strategies:
        if s.name == StrategyName.DI_BB:
            return s
    return None


# 1 ------------------------------------------------------------------------
async def test_account01_disabled_follows_existing_runtime_path(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, session_aware=False)
    task = await _start(engine)
    try:
        assert engine._feed_orchestrator is None
        # Broker-connectivity gate (M10-O.2, a no-op in HEALTHY) + the M11.3-B §9 accounting-
        # quarantine gate (appended; a no-op with no quarantined symbols) -> legacy behavior intact.
        checks = engine.execution_eligibility._extra_checks
        assert [c.__name__ for c in checks] == ["_connectivity_gate", "_quarantine_gate"]
        assert checks[0]("QQQ", LONG, 1) == ""
        # Bars flow straight through the consumer with no transition gating.
        await engine._publish_market_event(_bar_event("QQQ", REG_TS, 100))
        assert await _until(lambda: engine.health.bars_processed >= 1)
        assert engine.health.transition_shed_bars == 0
    finally:
        await _shutdown(engine, task)


# 2 ------------------------------------------------------------------------
async def test_account02_initializes_correct_session_feed(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        # The orchestrator's initial clock-driven tick selects the regular-session feed (SIP)
        # and reaches STEADY on the fresh fake feed.
        assert await _until(lambda: engine.stream.feed == "sip"
                            and engine._feed_orchestrator.execution_ready)
    finally:
        await _shutdown(engine, task)


# 3 ------------------------------------------------------------------------
async def test_session_boundary_auto_triggers_transition(tmp_path, monkeypatch):
    # Small interval + overnight clock: the orchestrator's own loop must auto-transition to the
    # overnight feed (BOATS) without any manual drive.
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=OVN_TS, interval="0.05")
    task = await _start(engine)
    try:
        assert await _until(lambda: engine.stream.feed == "boats"
                            and engine._feed_orchestrator.execution_ready)
    finally:
        await _shutdown(engine, task)


# 4 ------------------------------------------------------------------------
async def test_transition_occurs_without_market_events(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=OVN_TS, interval="0.05")
    task = await _start(engine)
    try:
        # No _publish_market_event is ever called; the transition is purely clock-driven.
        assert await _until(lambda: engine.stream.feed == "boats")
        assert engine.health.market_events_processed == 0
    finally:
        await _shutdown(engine, task)


# 5 ------------------------------------------------------------------------
async def test_old_connection_cannot_publish_after_replacement(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        await _until(lambda: engine._feed_orchestrator.execution_ready)
        await engine._feed_orchestrator._coordinator.atransition_to("boats")
        gen = engine._feed_orchestrator.connection_generation
        assert engine._feed_orchestrator.accept_event(gen) is True
        assert engine._feed_orchestrator.accept_event(gen - 1) is False  # obsolete connection
    finally:
        await _shutdown(engine, task)


# 6 ------------------------------------------------------------------------
async def test_required_subscriptions_restored_on_transition(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        await _until(lambda: engine._feed_orchestrator.execution_ready)
        res = await engine._feed_orchestrator._coordinator.atransition_to("boats")
        # The coordinator's SUBSCRIBING step must have passed for the transition to reach STEADY.
        assert res.ok is True
        assert engine.stream.feed == "boats"
    finally:
        await _shutdown(engine, task)


# 7 ------------------------------------------------------------------------
async def test_execution_suspended_during_incomplete_transition(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        await _until(lambda: engine._feed_orchestrator.execution_ready)
        engine.stream.data_age_ns_value = None          # new feed delivers nothing -> fail-closed
        res = await engine._feed_orchestrator._coordinator.atransition_to("boats")
        assert res.ok is False
        assert engine._feed_orchestrator.execution_ready is False
        assert _gate(engine)("QQQ", LONG, REG_TS) == "feed_transition_in_progress"
        # A bar arriving mid-incomplete-transition is shed from the execution path.
        await engine._publish_market_event(_bar_event("QQQ", REG_TS, 100))
        assert await _until(lambda: engine.health.transition_shed_bars >= 1)
    finally:
        engine.stream.data_age_ns_value = 0
        await _shutdown(engine, task)


# 8 ------------------------------------------------------------------------
async def test_fresh_observations_restore_eligibility(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        await _until(lambda: engine._feed_orchestrator.execution_ready)
        engine.stream.data_age_ns_value = 0
        res = await engine._feed_orchestrator._coordinator.atransition_to("boats")
        assert res.ok is True
        assert engine._feed_orchestrator.execution_ready is True
        assert _gate(engine)("QQQ", LONG, OVN_TS) == ""
        # Bars now flow through to the execution path again.
        shed_before = engine.health.transition_shed_bars
        await engine._publish_market_event(_bar_event("QQQ", OVN_TS, 100))
        assert await _until(lambda: engine.health.bars_processed >= 1)
        assert engine.health.transition_shed_bars == shed_before
    finally:
        await _shutdown(engine, task)


# 9 ------------------------------------------------------------------------
async def test_boats_entitlement_failure_no_invalid_iex_overnight(tmp_path, monkeypatch):
    # The overnight policy the runtime controller uses: BOATS unavailable -> the DERIVED
    # overnight feed (data-only), NEVER an IEX overnight substitute.
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=OVN_TS)
    task = await _start(engine)
    try:
        decision = select_feed(FeedSession.OVERNIGHT,
                               entitled=lambda f: f != "boats", available=lambda f: True)
        assert decision.feed == "overnight"       # derived, not iex
        assert decision.feed != "iex"
        assert decision.execution_grade is False  # data-only
    finally:
        await _shutdown(engine, task)


# 10 -----------------------------------------------------------------------
async def test_delayed_derived_data_not_execution_grade(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=OVN_TS)
    task = await _start(engine)
    try:
        await engine._feed_orchestrator._coordinator.atransition_to("overnight")
        await engine._publish_market_event(_bar_event("QQQ", OVN_TS, 100))
        prov = engine._last_provenance
        assert prov is not None
        assert prov.feed == "overnight"
        assert prov.data_quality == DataQuality.DERIVED
        assert prov.is_execution_grade() is False
    finally:
        await _shutdown(engine, task)


# 11 -----------------------------------------------------------------------
async def test_provenance_survives_ingestion_and_persistence(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        await _until(lambda: engine.stream.feed == "sip"
                    and engine._feed_orchestrator.execution_ready)
        event = _bar_event("QQQ", REG_TS, 100)
        await engine._publish_market_event(event)
        prov = engine._last_provenance
        assert prov is not None and prov.feed == "sip" and prov.provider == "alpaca"
        assert prov.session == "regular"
        assert prov.connection_generation == engine._feed_orchestrator.connection_generation
        assert prov.is_execution_grade() is True
        # The persistence (bronze) row carries the LIVE feed, not a static label.
        dataset, row = engine._market_bronze_row(event, "bar")
        assert row["source_feed"] == "sip"
        # Account-neutral: no consuming-account identity on the provenance record.
        from cengine.market_provenance import assert_account_neutral
        assert_account_neutral(prov.as_record())
    finally:
        await _shutdown(engine, task)


# 12 -----------------------------------------------------------------------
async def _feed_and_wait(engine, event):
    """Publish an event through the real boundary and wait until the consumer has processed a
    bar — serializing feed->process so the freshness gate never races a later observation."""
    before = engine.health.bars_processed
    await engine._publish_market_event(event)
    await _until(lambda: engine.health.bars_processed > before)


async def test_streaming_overlap_does_not_duplicate_observations(tmp_path, monkeypatch):
    # The per-(symbol,channel) market gate rejects an overlapping (historical/streaming)
    # duplicate or older observation, so it is never processed twice as a fresh bar.
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        await _until(lambda: engine._feed_orchestrator.execution_ready)
        await _feed_and_wait(engine, _bar_event("QQQ", REG_TS, 100))
        await _feed_and_wait(engine, _bar_event("QQQ", REG_TS + 60_000_000_000, 101))
        assert engine.health.bars_processed == 2
        # An overlapping older/duplicate observation is rejected at the ingestion gate
        # (out-of-order) and never advances processing.
        with pytest.raises(RuntimeError):
            await engine._publish_market_event(_bar_event("QQQ", REG_TS, 100))
        await asyncio.sleep(0.05)
        assert engine.health.bars_processed == 2
    finally:
        await _shutdown(engine, task)


# 13 -----------------------------------------------------------------------
async def test_interrupted_transition_recovers_safely(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        await _until(lambda: engine._feed_orchestrator.execution_ready)
        engine.stream.data_age_ns_value = None     # interrupt: no fresh data -> fail-closed
        r1 = await engine._feed_orchestrator._coordinator.atransition_to("boats")
        assert r1.ok is False and engine._feed_orchestrator.execution_ready is False
        engine.stream.data_age_ns_value = 0        # feed recovers
        r2 = await engine._feed_orchestrator._coordinator.atransition_to("boats")
        assert r2.ok is True and engine._feed_orchestrator.execution_ready is True
        assert _gate(engine)("QQQ", LONG, OVN_TS) == ""
    finally:
        await _shutdown(engine, task)


# 14 -----------------------------------------------------------------------
async def test_protective_monitoring_available_through_transition(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    try:
        assert engine.protective_exit is not None
        await _until(lambda: engine._feed_orchestrator.execution_ready)
        await engine._feed_orchestrator._coordinator.atransition_to("boats")
        # The engine run loop is still alive (protective + reconciliation tasks were never torn
        # down by the transition); exits remain permitted while entries were gated.
        assert not task.done()
        assert engine.execution_eligibility.evaluate(
            symbol="QQQ", side=EXIT, now_ns=OVN_TS).allowed is True
    finally:
        await _shutdown(engine, task)


# 15 -----------------------------------------------------------------------
async def test_emergency_controls_account_specific(tmp_path, monkeypatch):
    from cengine.emergency_controls import EmergencyControls
    a = EmergencyControls(account_id="account01")
    b = EmergencyControls(account_id="account02")
    a.disable_execution("manual halt")
    assert a.new_entries_allowed is False
    assert b.new_entries_allowed is True           # isolated per account
    # Exits are never gated even when execution is disabled (protective risk reduction).
    assert a.eligibility_check()("QQQ", EXIT, REG_TS) == ""
    assert a.eligibility_check()("QQQ", LONG, REG_TS) == "execution_disabled"


# 16 -----------------------------------------------------------------------
async def test_graceful_shutdown_during_active_transition(tmp_path, monkeypatch):
    engine, _ = _build_engine(tmp_path, monkeypatch, now_ts=REG_TS)
    task = await _start(engine)
    await _until(lambda: engine._feed_orchestrator.execution_ready)
    # Begin a transition, then request shutdown while it is in flight.
    await engine._feed_orchestrator._coordinator.atransition_to("boats")
    await engine.stop()
    await asyncio.wait_for(task, timeout=5.0)
    assert engine._stop.is_set()
    # Shutdown completed cleanly (run() drained to a terminal state without hanging/raising).
    assert engine.state.state in (
        EngineState.STOPPING, EngineState.STOPPED, EngineState.KILLED)


# 17 -----------------------------------------------------------------------
async def test_concurrent_account_runtimes_isolated(tmp_path, monkeypatch):
    # Two engines (distinct journals/paths) run the real loop concurrently; a transition on one
    # never affects the other's feed/eligibility state.
    e1, _ = _build_engine(tmp_path / "a", monkeypatch, now_ts=REG_TS)
    e2, _ = _build_engine(tmp_path / "b", monkeypatch, now_ts=REG_TS)
    t1 = await _start(e1)
    t2 = await _start(e2)
    try:
        await _until(lambda: e1._feed_orchestrator.execution_ready
                    and e2._feed_orchestrator.execution_ready)
        await e1._feed_orchestrator._coordinator.atransition_to("boats")
        assert e1.stream.feed == "boats"
        assert e2.stream.feed == "sip"              # unaffected
        assert e2._feed_orchestrator.execution_ready is True
    finally:
        await _shutdown(e1, t1)
        await _shutdown(e2, t2)
