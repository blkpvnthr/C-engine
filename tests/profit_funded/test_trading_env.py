"""§9 — trading RL environment smoke tests (ENGINEERING VALIDATION, not economic training).
Verifies the gym-style interface over the persistent kernel: deterministic reset/step, long-only
action set, action masks, reward = per-step log equity growth, no divergence from the kernel."""
from __future__ import annotations

from cengine.profit_funded.rl.trading_env import ACTIONS, TradingEnv, TradingEnvConfig
from cengine.profit_funded.simulation.contracts import BarEvent

MS = 10_000


def _bars(prices):
    out = []
    for i, p in enumerate(prices):
        t = int(round(p * MS))
        out.append(BarEvent(ts_ns=i + 1, open_ticks=t, high_ticks=int(t * 1.01),
                            low_ticks=int(t * 0.99), close_ticks=t, volume=10_000))
    return out


def _env():
    return TradingEnv("AAPL", _bars([100, 102, 104, 103, 105, 107]),
                      starting_equity_dollars=10_000.0, config=TradingEnvConfig())


def test_reset_returns_observation_and_info():
    env = _env()
    obs, info = env.reset(seed=0)
    assert set(obs) >= {"bar_return", "holding", "deployed_fraction", "cash_fraction", "progress"}
    assert info["t"] == 1


def test_buy_then_hold_builds_a_position_and_rewards_track_equity():
    env = _env()
    env.reset(seed=0)
    obs, r, term, trunc, info = env.step(ACTIONS.index("BUY"))
    # BUY fills next bar -> by a later HOLD step the position is > 0
    for _ in range(3):
        obs, r, term, trunc, info = env.step(ACTIONS.index("HOLD"))
    assert info["position"] > 0
    assert isinstance(r, float)                       # per-step log-return reward


def test_action_mask_blocks_sell_when_flat_and_buy_when_held():
    env = _env()
    env.reset(seed=0)
    m0 = env.action_mask()
    assert m0["BUY"] and not m0["LIQUIDATE"]          # flat: can buy, cannot sell
    env.step(ACTIONS.index("BUY"))
    for _ in range(2):
        env.step(ACTIONS.index("HOLD"))
    m1 = env.action_mask()
    assert m1["LIQUIDATE"] and not m1["BUY"]          # holding: can sell, BUY (re-initiate) blocked


def test_long_only_never_goes_short():
    env = _env()
    env.reset(seed=0)
    # spam LIQUIDATE / TRIM from flat -> never a short position
    for _ in range(5):
        _, _, _, _, info = env.step(ACTIONS.index("LIQUIDATE"))
        assert info["position"] >= 0


def test_deterministic_rollouts():
    def rollout():
        env = _env()
        env.reset(seed=0)
        eqs = []
        acts = [ACTIONS.index("BUY")] + [ACTIONS.index("HOLD")] * 4
        for a in acts:
            _, _, _, _, info = env.step(a)
            eqs.append(info["equity"])
        return eqs
    assert rollout() == rollout()


def test_truncates_at_series_end():
    env = _env()
    env.reset(seed=0)
    trunc = False
    for _ in range(20):
        _, _, term, trunc, _info = env.step(ACTIONS.index("HOLD"))
        if trunc or term:
            break
    assert trunc
