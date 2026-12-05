"""M10-C §6 — safety hardening surfaced by the convergence adversarial audit.

Three fixes to the account02 session-aware runtime, verified on a REAL MarketEngine:
1. _feed_indicators_ready is FAIL-CLOSED on a reseed failure (was fail-open: the reconstruction
   flag was set even when reseed raised, so a transition could resume on contaminated state).
2. A non-execution-grade ACTIVE feed (derived "overnight" / delayed_sip) blocks elective entries
   via the eligibility contract, while exits are never gated.
3. _on_feed_suspended drains pre-transition observations buffered in the strategy-event queue so a
   FIFO-buffered old-feed bar cannot be consumed after the transition resumes (STEADY).
"""

from __future__ import annotations

import datetime as _dt
import importlib
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("_cengine_native")

import trade  # noqa: E402
from order_manager import TimeInForce  # noqa: E402

_ET = ZoneInfo("America/New_York")
REG_TS = int(_dt.datetime(2026, 12, 2, 10, 0, tzinfo=_ET).timestamp() * 1e9)
OVN_TS = int(_dt.datetime(2026, 12, 2, 21, 0, tzinfo=_ET).timestamp() * 1e9)


class _Side:
    def __init__(self, v: str) -> None:
        self.value = v


LONG = _Side("long")
EXIT = _Side("exit_long")


def _fresh(engine):
    engine.stream.health = lambda: SimpleNamespace(data_age_ns=lambda now: 0)


def _engine(tmp_path, monkeypatch):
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
        "CENGINE_RUNTIME_OWNERSHIP": "0",
        "CENGINE_SESSION_AWARE_FEED": "1",
        "CENGINE_DIBB_ENABLED": "1",
        "CENGINE_FEED_FRESH_TIMEOUT_S": "0.1",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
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
        bar_observer=atr.observe, atr_reseeder=atr.reseed)
    return engine, atr


# 1 — fail-closed on reseed failure -----------------------------------------
def test_feed_indicators_ready_fail_closed_on_reseed_failure(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)

    def _boom(symbol=None):
        raise RuntimeError("reseed exploded")

    monkeypatch.setattr(engine.strategies, "reseed", _boom)
    engine._on_feed_suspended("transition_to:boats")
    # Reconstruction did NOT complete -> gate stays fail-closed, transition cannot resume.
    assert engine._feed_indicators_ready("boats") is False


def test_feed_indicators_ready_true_when_reseed_succeeds(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    engine._on_feed_suspended("transition_to:boats")   # clean reseed
    assert engine._feed_indicators_ready("boats") is True
    assert engine._feed_indicators_ready("boats") is False   # consumed


# 2 — non-execution-grade feed blocks entries, never exits ------------------
async def test_non_execution_grade_feed_blocks_entries(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    checks = engine.execution_eligibility._extra_checks
    # transition + feed-quality (M10-C) + connectivity (M10-O.2) + quarantine (M11.3-B §9, appended)
    assert len(checks) == 4
    quality_gate = checks[1]
    # Execution-grade feed (SIP): entries allowed by the quality gate.
    await engine._feed_orchestrator._coordinator.atransition_to("sip")
    assert quality_gate("QQQ", LONG, REG_TS) == ""
    # Derived overnight feed (non-execution-grade): entries blocked.
    await engine._feed_orchestrator._coordinator.atransition_to("overnight")
    assert engine.stream.feed == "overnight"
    assert quality_gate("QQQ", LONG, OVN_TS) == "non_execution_grade_feed"
    # Exits are NEVER gated — the full contract short-circuits exit sides before extra_checks.
    assert engine.execution_eligibility.evaluate(
        symbol="QQQ", side=EXIT, now_ns=OVN_TS).allowed is True


# 3 — suspend drains buffered pre-transition observations -------------------
async def test_suspend_drains_buffered_events(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    q = engine.strategy_events.queue
    for i in range(5):
        q.put_nowait(trade.BarEvent(
            symbol="QQQ", timestamp_ns=REG_TS + i, open_ticks=100, high_ticks=105,
            low_ticks=95, close_ticks=100, volume=10, trade_count=1, vwap_ticks=100,
            sequence=i, received_ns=REG_TS + i))
    assert q.qsize() == 5
    engine._on_feed_suspended("transition_to:boats")
    # Buffered pre-transition observations are dropped so none can be processed post-STEADY.
    assert q.qsize() == 0
