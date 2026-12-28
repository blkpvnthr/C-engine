"""G11/G14 — live-engine wiring on a REAL MarketEngine instance (directive §9).

Constructs an actual MarketEngine offline (native adapters present; no network, no run())
and verifies the session-aware orchestration seam: flag-ON builds the orchestrator + the
fail-closed transition eligibility gate; flag-OFF (account01) is byte-identical (no
orchestrator, no extra gate). Heavy subsystems (GPU/ATPI/regime/scanner/dynamic-universe/
HDF5) are disabled via env; all paths are tmp. Not a full run() (that needs a live stream);
this exercises the real engine object + its wiring + hook methods.
"""

from __future__ import annotations

import pytest

pytest.importorskip("_cengine_native")

import trade  # noqa: E402
from order_manager import TimeInForce  # noqa: E402


class _Side:
    def __init__(self, v):
        self.value = v


LONG = _Side("long")
EXIT = _Side("exit_long")


def _engine(tmp_path, monkeypatch, *, session_aware: bool):
    # Disable heavy/optional subsystems; route all state to tmp; dummy paper creds.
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
        "CENGINE_SESSION_AWARE_FEED": "1" if session_aware else "0",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    config = trade.config_from_env()
    risk_engine, venue = trade.load_native_adapters(
        config.native_adapter_module,
        credentials=("PKTEST", "sTEST"),
        base_url="https://paper-api.alpaca.markets",
    )
    import importlib

    state = importlib.import_module(config.native_adapter_module).STATE
    engine = trade.MarketEngine(
        config=config,
        quantity_policy=trade.ConfiguredQuantityPolicy(1),
        exit_quantity_provider=trade.StrategyOwnedExitProvider(state.positions),
        execution_policy=trade.ConfiguredExecutionPolicy(trade.OrderType.MARKET,
                                                         TimeInForce.DAY),
    )
    return engine


def test_flag_off_account01_has_no_orchestrator(tmp_path, monkeypatch):
    engine = _engine(tmp_path, monkeypatch, session_aware=False)
    assert engine._session_aware_feed is False
    assert engine._feed_orchestrator is None
    # No transition gate (flag off); the extra-checks are the broker-connectivity gate (M10-O.2),
    # a no-op in the HEALTHY state, plus the M11.3-B §9 accounting-quarantine gate (appended;
    # a no-op with no quarantined symbols) so legacy behavior is intact.
    checks = engine.execution_eligibility._extra_checks
    assert [c.__name__ for c in checks] == ["_connectivity_gate", "_quarantine_gate"]
    assert checks[0]("QQQ", LONG, 1) == ""   # HEALTHY -> no-op


def test_flag_on_builds_orchestrator_and_transition_gate(tmp_path, monkeypatch):
    engine = _engine(tmp_path, monkeypatch, session_aware=True)
    assert engine._session_aware_feed is True
    assert engine._feed_orchestrator is not None
    checks = engine.execution_eligibility._extra_checks
    # Four extra-checks: the transition gate + the execution-grade feed-quality gate (M10-C §6)
    # + the broker-connectivity gate (M10-O.2) + the M11.3-B §9 accounting-quarantine gate
    # (appended; no-op with no quarantined symbols). The transition gate remains checks[0].
    assert len(checks) == 4
    gate = checks[0]
    # orchestrator starts SUSPENDED (fail-closed) -> entries blocked, exits never gated
    assert gate("QQQ", LONG, 1) == "feed_transition_in_progress"
    assert gate("QQQ", EXIT, 1) == "feed_transition_in_progress"  # gate itself is side-agnostic
    # but the full eligibility contract never gates exits:
    assert engine.execution_eligibility.evaluate(symbol="QQQ", side=EXIT, now_ns=1).allowed is True


def test_engine_exposes_g11_g14_hooks(tmp_path, monkeypatch):
    engine = _engine(tmp_path, monkeypatch, session_aware=True)
    assert callable(engine._await_feed_fresh)
    # _feed_indicators_ready is evidence-backed (M10-F §7): fail-closed until a reseed has
    # reconstructed indicator state for the transition, then ready once (consumed).
    assert engine._feed_indicators_ready("boats") is False
    engine._on_feed_suspended("transition_to:boats")   # drops prior-feed indicator state
    assert engine._feed_indicators_ready("boats") is True
    assert engine._feed_indicators_ready("boats") is False  # consumed; next transition reseeds
    # _on_feed_resumed populates session_id (previously always None)
    engine._on_feed_resumed("boats")
    assert engine.session_id and "boats" in engine.session_id


def test_engine_is_long_only_unconditionally(tmp_path, monkeypatch):
    # The engine must NEVER open short exposure. Long-only is enforced UNCONDITIONALLY — not via
    # CENGINE_LONG_ONLY — so even with the old flag explicitly OFF the router stays long-only.
    monkeypatch.setenv("CENGINE_LONG_ONLY", "0")
    engine = _engine(tmp_path, monkeypatch, session_aware=False)
    assert engine._long_only_policy is True
    assert engine.router._long_only is True


async def test_orchestrator_tick_fail_closed_without_data(tmp_path, monkeypatch):
    monkeypatch.setenv("CENGINE_FEED_FRESH_TIMEOUT_S", "0.01")
    engine = _engine(tmp_path, monkeypatch, session_aware=True)
    # No live stream data -> freshness gate fails -> transition suspends (fail-closed).
    await engine._feed_orchestrator.tick()
    assert engine._feed_orchestrator.execution_ready is False
    assert engine.execution_eligibility._extra_checks[0]("QQQ", LONG, 1) == (
        "feed_transition_in_progress")
