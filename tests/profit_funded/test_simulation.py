"""PF10 — simulation contracts, conservative fills, episode determinism, instrumentation."""
from __future__ import annotations

from cengine.profit_funded import MONEY_SCALE, ActionType, ProposedAction
from cengine.profit_funded.simulation import (
    SIMULATION_CONTRACT_VERSION,
    BarEvent,
    ConservativeFillModel,
    EpisodeResult,
    SimConfig,
    run_episode,
)
from cengine.profit_funded.simulation.instrumentation import run_default_instrumentation
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


def _bar(ts, o, h, lo, c, v=1000):
    return BarEvent(ts_ns=ts, open_ticks=_t(o), high_ticks=_t(h), low_ticks=_t(lo),
                    close_ticks=_t(c), volume=v)


_BARS = [_bar(1, 10, 11, 9, 10), _bar(2, 10, 13, 10, 12), _bar(3, 12, 14, 11, 13),
         _bar(4, 13, 13, 9, 10)]


def test_contract_version_present():
    assert isinstance(SIMULATION_CONTRACT_VERSION, str) and SIMULATION_CONTRACT_VERSION


def test_conservative_fill_never_assumes_favorable_intrabar_path():
    fm = ConservativeFillModel()
    bar = _bar(1, 10, 12, 9, 11)
    # A buy pays up (>= close); a sell receives down (<= close) — never the favorable extreme.
    buy_px = fm.market_fill("buy", bar, spread_ticks=_t(0.02))
    sell_px = fm.market_fill("sell", bar, spread_ticks=_t(0.02))
    assert buy_px >= bar.close_ticks
    assert sell_px <= bar.close_ticks
    assert buy_px <= bar.high_ticks and sell_px >= bar.low_ticks


def _buy_first_liquidate_last(ledger, bar, cash_ticks, index, n_bars):
    if index == 0:
        return ProposedAction(ActionType.ADD, Quantity.from_shares(5))
    if index == n_bars - 1 and ledger.remaining_quantity.units > 0:
        return ProposedAction(ActionType.LIQUIDATE)
    return None


def test_run_episode_is_deterministic_and_accounts_exactly():
    cfg = SimConfig(spread_ticks=_t(0.02))
    a = run_episode(_BARS, _buy_first_liquidate_last, symbol="AAPL",
                    initial_cash_ticks=_t(10_000), config=cfg)
    b = run_episode(_BARS, _buy_first_liquidate_last, symbol="AAPL",
                    initial_cash_ticks=_t(10_000), config=cfg)
    assert isinstance(a, EpisodeResult)
    assert a == b                                   # fully deterministic replay
    assert a.n_trades == 2                          # one entry, one liquidation
    assert a.final_state.value == "closed"
    assert len(a.equity_curve) == len(_BARS)


def test_episode_equity_reflects_costs():
    cfg = SimConfig(spread_ticks=_t(0.02), entry_cost_bps=0, exit_cost_bps=0)
    res = run_episode(_BARS, _buy_first_liquidate_last, symbol="AAPL",
                      initial_cash_ticks=_t(10_000), config=cfg)
    # Bought 5 @ ~10 (paid up by spread), liquidated 5 @ ~10 (received down): round-trip loses the
    # spread, so final equity is below the starting $10,000.
    assert res.final_equity_ticks < _t(10_000)


def test_instrumentation_reports_positive_throughput():
    rep = run_default_instrumentation(scale=200)
    assert rep.clone_per_sec > 0
    assert rep.cte_eval_per_sec > 0
    assert rep.fill_apply_per_sec > 0
    assert rep.episode_bars_per_sec > 0
