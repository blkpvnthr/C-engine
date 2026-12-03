"""M10-F §9 — end-to-end feed-transition runtime on a REAL MarketEngine.

This exercises the LIVE transition path, not isolated hooks: it drives the real
``SessionFeedOrchestrator`` / ``FeedTransitionCoordinator`` that the engine builds in its
constructor (wired to the engine's real ``_on_feed_suspended`` / ``_await_feed_fresh`` /
``_feed_indicators_ready`` / ``_on_feed_resumed`` and the real stream's ``switch_feed``),
with a real ATRTracker threaded as the engine's ``atr_reseeder`` and DIBB enabled so the
reconstruction is observed on REAL indicator objects. Freshness is simulated by faking the
stream's ``health()`` (the single data source ``_await_feed_fresh`` reads) — so the real
freshness logic runs; no network, no ``run()``.

Covered (directive §9): transition lifecycle to STEADY, eligibility suspension during and
restoration after, fail-closed on no-fresh-data, connection-generation increment + stale-event
rejection, indicator reconstruction (ATR + strategy bar windows + session VWAP reseeded, then
rebuilt on the new feed with NO cross-feed contamination), position preservation, monotonic-
guard reset, evidence-backed readiness gate, session-id provenance, exits never gated, the
clock-driven tick path (regular -> sip, closed -> suspend), a full SIP->BOATS->SIP cycle, and
account01 (flag-off) byte-identical non-wiring.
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
from strategies import Bar, StrategyName  # noqa: E402

_ET = ZoneInfo("America/New_York")


class _Side:
    def __init__(self, v: str) -> None:
        self.value = v


LONG = _Side("long")
EXIT = _Side("exit_long")


def _ts(y: int, mo: int, d: int, h: int, mi: int) -> int:
    return int(_dt.datetime(y, mo, d, h, mi, tzinfo=_ET).timestamp() * 1e9)


def _bar(sym: str, ts: int, px: int) -> Bar:
    return Bar(symbol=sym, timestamp_ns=ts, open_ticks=px, high_ticks=px + 5,
               low_ticks=px - 5, close_ticks=px, volume=100)


def _fresh(engine, *, age_ns: int = 0) -> None:
    """Make the stream report execution-grade-fresh data (what a resumed feed looks like)."""
    engine.stream.health = lambda: SimpleNamespace(data_age_ns=lambda now: age_ns)


def _stale(engine) -> None:
    """Make the stream report no data on the new feed -> freshness gate must fail-closed."""
    engine.stream.health = lambda: SimpleNamespace(data_age_ns=lambda now: None)


def _engine(tmp_path, monkeypatch, *, session_aware: bool = True, dibb: bool = True):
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
        "CENGINE_DIBB_ENABLED": "1" if dibb else "0",
        # Keep the freshness wait bounded even when a test asserts the stale path.
        "CENGINE_FEED_FRESH_TIMEOUT_S": "0.05",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    config = trade.config_from_env()
    trade.load_native_adapters(
        config.native_adapter_module,
        credentials=("PKTEST", "sTEST"),
        base_url="https://paper-api.alpaca.markets",
    )
    state = importlib.import_module(config.native_adapter_module).STATE
    atr = trade.ATRTracker(3)
    engine = trade.MarketEngine(
        config=config,
        quantity_policy=trade.ConfiguredQuantityPolicy(1),
        exit_quantity_provider=trade.StrategyOwnedExitProvider(state.positions),
        execution_policy=trade.ConfiguredExecutionPolicy(trade.OrderType.MARKET,
                                                         TimeInForce.DAY),
        bar_observer=atr.observe,            # mirrors the composition root
        atr_reseeder=atr.reseed,             # M10-F §5/§8 transition reseed handle
    )
    return engine, atr


def _dibb(engine):
    for s in engine.strategies.strategies:
        if s.name == StrategyName.DI_BB:
            return s
    raise AssertionError("DIBB strategy not present")


async def _drive(engine, feed: str):
    """Drive one real transition through the engine-wired coordinator (not a hook call)."""
    return await engine._feed_orchestrator._coordinator.atransition_to(feed)


def _gate(engine):
    return engine.execution_eligibility._extra_checks[0]


# --------------------------------------------------------------------------- lifecycle

async def test_successful_transition_reaches_steady(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    res = await _drive(engine, "boats")
    assert res.ok is True
    assert engine._feed_orchestrator.execution_ready is True
    assert engine.stream._feed == "boats"


async def test_transition_restores_execution_eligibility(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    # Before any transition the coordinator is SUSPENDED (fail-closed): entries blocked.
    assert _gate(engine)("QQQ", LONG, 1) == "feed_transition_in_progress"
    _fresh(engine)
    await _drive(engine, "sip")
    # After a full successful lifecycle the transition gate clears.
    assert _gate(engine)("QQQ", LONG, 1) == ""


async def test_transition_suspended_before_resume(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    # A freshly built engine's orchestrator is fail-closed until the first transition
    # completes — eligibility is suspended, not open.
    assert engine._feed_orchestrator.execution_ready is False
    assert _gate(engine)("QQQ", LONG, 1) == "feed_transition_in_progress"


async def test_transition_fail_closed_no_fresh_data(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _stale(engine)                       # new feed delivers nothing
    res = await _drive(engine, "boats")
    assert res.ok is False
    assert res.reason == "no_fresh_observations"
    assert engine._feed_orchestrator.execution_ready is False
    assert _gate(engine)("QQQ", LONG, 1) == "feed_transition_in_progress"


async def test_transition_increments_connection_generation(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    g0 = engine._feed_orchestrator.connection_generation
    await _drive(engine, "sip")
    assert engine._feed_orchestrator.connection_generation == g0 + 1


async def test_stale_generation_events_rejected(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    await _drive(engine, "sip")
    gen = engine._feed_orchestrator.connection_generation
    assert engine._feed_orchestrator.accept_event(gen) is True
    assert engine._feed_orchestrator.accept_event(gen - 1) is False  # obsolete connection


# --------------------------------------------------------- indicator reconstruction (ATR)

async def test_on_suspend_reseeds_atr(tmp_path, monkeypatch):
    engine, atr = _engine(tmp_path, monkeypatch)
    for i, px in enumerate((100, 102, 98)):
        atr.observe(_bar("QQQ", _ts(2026, 12, 2, 10, i), px))
    assert atr.atr_ticks("QQQ") is not None     # warmed on the old feed
    _fresh(engine)
    await _drive(engine, "boats")
    assert atr.atr_ticks("QQQ") is None          # transition dropped recursive ATR state


async def test_atr_reconstructs_without_cross_feed_contamination(tmp_path, monkeypatch):
    engine, atr = _engine(tmp_path, monkeypatch)
    # Wide-range "old feed" bars that would skew a contaminated ATR.
    for i, (h, lo, c) in enumerate([(200, 100, 150), (210, 110, 160), (190, 90, 140)]):
        atr.observe(Bar("QQQ", _ts(2026, 12, 2, 9, i), c, h, lo, c, 100))
    _fresh(engine)
    await _drive(engine, "boats")                # reseed via the real engine wiring
    clean = [(105, 95, 100), (106, 96, 101), (104, 94, 99), (107, 97, 102)]
    for i, (h, lo, c) in enumerate(clean):
        atr.observe(Bar("QQQ", _ts(2026, 12, 2, 21, i), c, h, lo, c, 100))
    ref = trade.ATRTracker(3)
    for i, (h, lo, c) in enumerate(clean):
        ref.observe(Bar("QQQ", _ts(2026, 12, 2, 21, i), c, h, lo, c, 100))
    assert atr.atr_ticks("QQQ") == ref.atr_ticks("QQQ") is not None


# ----------------------------------------------- indicator reconstruction (strategy state)

async def test_on_suspend_reseeds_strategy_bar_windows(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    dibb = _dibb(engine)
    for i, px in enumerate((100, 101, 102)):
        dibb.on_bar(_bar("QQQ", _ts(2026, 12, 2, 10, i), px))
    assert dibb._bars.get("QQQ")                 # window populated
    _fresh(engine)
    await _drive(engine, "boats")
    assert not dibb._bars.get("QQQ")             # window dropped for the new feed


async def test_on_suspend_resets_strategy_vwap(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    dibb = _dibb(engine)
    for i, px in enumerate((100, 101, 102)):
        dibb.on_bar(_bar("QQQ", _ts(2026, 12, 2, 10, i), px))
    assert dibb._vwap.value("QQQ") is not None
    _fresh(engine)
    await _drive(engine, "boats")
    assert dibb._vwap.value("QQQ") is None       # VWAP accumulation reset


async def test_transition_preserves_positions(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    dibb = _dibb(engine)
    dibb.on_position("QQQ", 7)
    for i, px in enumerate((100, 101, 102)):
        dibb.on_bar(_bar("QQQ", _ts(2026, 12, 2, 10, i), px))
    _fresh(engine)
    await _drive(engine, "boats")
    assert dibb._positions.get("QQQ") == 7       # only indicator state reseeded, not positions


async def test_transition_clears_monotonic_guard(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    late = _ts(2026, 12, 2, 16, 0)
    engine.strategies.on_bar(_bar("QQQ", late, 100))     # advances _last_timestamp
    _fresh(engine)
    await _drive(engine, "boats")
    # An EARLIER-stamped bar from the new feed's backfill must now be accepted (guard reset).
    engine.strategies.on_bar(_bar("QQQ", _ts(2026, 12, 2, 15, 0), 101))


# ---------------------------------------------------------------- readiness / provenance

async def test_feed_indicators_ready_evidence_backed(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    # Fail-closed before any reconstruction.
    assert engine._feed_indicators_ready("boats") is False
    _fresh(engine)
    await _drive(engine, "boats")                # on_suspend reseeds -> gate consumed in-flight
    # The in-flight gate was consumed by the successful transition; a bare re-check is again
    # fail-closed (no new reseed yet) — the counter alone never re-opens it.
    assert engine._feed_indicators_ready("boats") is False


async def test_resume_sets_session_id_provenance(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    await _drive(engine, "boats")
    assert engine.session_id and engine.session_id.startswith("boats:")


async def test_exits_never_gated_during_transition(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    # Mid-transition (SUSPENDED) the full eligibility contract still permits risk-reducing
    # exits even though elective entries are blocked.
    assert engine._feed_orchestrator.execution_ready is False
    assert engine.execution_eligibility.evaluate(
        symbol="QQQ", side=EXIT, now_ns=1).allowed is True


async def test_switch_feed_retargets_stream(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    await _drive(engine, "sip")
    assert engine.stream._feed == "sip"
    await _drive(engine, "boats")
    assert engine.stream._feed == "boats"


# ------------------------------------------------------------------- clock-driven tick

async def test_clock_tick_drives_transition_regular_session(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    engine._feed_orchestrator._now_fn = lambda: _ts(2026, 12, 2, 10, 0)  # Wed regular session
    await engine._feed_orchestrator.tick()
    assert engine.stream._feed == "sip"          # policy: regular -> SIP
    assert engine._feed_orchestrator.execution_ready is True


async def test_clock_tick_suspends_when_closed(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    engine._feed_orchestrator._now_fn = lambda: _ts(2026, 12, 5, 10, 0)  # Saturday -> closed
    await engine._feed_orchestrator.tick()
    assert engine._feed_orchestrator.execution_ready is False  # no valid feed -> fail-closed


async def test_full_cycle_reseeds_each_leg(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    _fresh(engine)
    calls: list = []
    original = engine.strategies.reseed

    def _spy(symbol=None):
        calls.append(symbol)
        return original(symbol)

    engine.strategies.reseed = _spy
    await _drive(engine, "sip")
    await _drive(engine, "boats")
    await _drive(engine, "sip")
    assert len(calls) == 3                        # every leg reconstructs indicator state
    assert engine._feed_orchestrator.execution_ready is True
    assert engine.stream._feed == "sip"


# ------------------------------------------------------------- account01 (flag off)

def test_account01_flag_off_no_transition_wiring(tmp_path, monkeypatch):
    engine, atr = _engine(tmp_path, monkeypatch, session_aware=False)
    assert engine._feed_orchestrator is None
    # account01 (flag off) has NO session-aware feed gates; the extra-checks are the broker-
    # connectivity gate (M10-O.2), a no-op in the HEALTHY state, plus the M11.3-B §9
    # accounting-quarantine gate (appended; no-op with no quarantined symbols).
    checks = engine.execution_eligibility._extra_checks
    assert [c.__name__ for c in checks] == ["_connectivity_gate", "_quarantine_gate"]
    assert checks[0]("QQQ", LONG, 1) == ""   # HEALTHY -> no-op
    # ATR accumulates with NO transition reseed path exercised -> legacy behavior intact.
    for i, px in enumerate((100, 102, 98, 101)):
        atr.observe(_bar("QQQ", _ts(2026, 12, 2, 10, i), px))
    assert atr.atr_ticks("QQQ") is not None
