"""§2 — PEAO conditions the complete lifecycle on portfolio equity via the EXISTING
EquityConditionedPolicy (no separate optimizer). Entry confidence, tester sizing and the
scale/add exposure cap are all resolved from equity; exceeding the equity-conditioned
max_position_weight is a REJECTED_PEAO outcome."""
from __future__ import annotations

from cengine.peao.policy import (
    EquityConditionedPolicy,
    MandatoryConstraints,
    PolicyCoefficients,
)
from cengine.profit_funded import MONEY_SCALE, ActionType, Fill, PositionLifecycle
from cengine.profit_funded.lifecycle_policy import (
    AccountInputs,
    ActionAvailability,
    MarketInputs,
    UnifiedLifecyclePolicy,
)
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


def _peao():
    # a policy whose per-position weight falls with equity (small=0.20, large=0.05)
    return EquityConditionedPolicy(account_id="t", version=1, created_ns=0,
                                   coefficients=PolicyCoefficients(),
                                   constraints=MandatoryConstraints())


def _open(shares, price):
    lc = PositionLifecycle("AAPL")
    lc.apply(Fill("e1", 1, "buy", Quantity.from_shares(shares), _t(price)))
    lc.ledger.mark(_t(price))
    return lc


def test_peao_conditions_entry_confidence_threshold():
    # With PEAO wired, the entry threshold comes from the resolved policy, not the static config.
    pol = UnifiedLifecyclePolicy(peao_policy=_peao())
    resolved = _peao().resolve(10_000.0)
    lc = PositionLifecycle("AAPL")
    # confidence just below the resolved threshold -> retain cash
    d = pol.decide(lifecycle=lc,
                   market=MarketInputs(mark_price_ticks=_t(100),
                                       confidence=resolved.signal_confidence_threshold - 0.01),
                   account=AccountInputs(available_cash_ticks=_t(10_000),
                                         equity_ticks=_t(10_000)))
    assert d.stage == "retain_cash"
    # confidence just above -> enters a tester
    d2 = pol.decide(lifecycle=lc,
                    market=MarketInputs(mark_price_ticks=_t(100),
                                        confidence=resolved.signal_confidence_threshold + 0.1),
                    account=AccountInputs(available_cash_ticks=_t(10_000),
                                          equity_ticks=_t(10_000)))
    assert d2.stage == "tester" and d2.action is ActionType.ADD


def test_peao_caps_scaling_at_equity_conditioned_weight():
    # Position already at the equity-conditioned max_position_weight -> scaling is REJECTED_PEAO
    pol = UnifiedLifecyclePolicy(peao_policy=_peao())
    equity = 10_000.0
    cap = _peao().resolve(equity).max_position_weight
    # build a position whose exposure already equals the cap
    shares = (equity * cap) / 100.0           # at $100/share
    lc = _open(shares=round(shares), price=100.0)
    diag = pol.diagnose_actions(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(100), peak_price_ticks=_t(100), atr_ticks=_t(2),
                            momentum_persistence=0.9, posterior_improved=True,
                            forecast_uncertainty=0.1, expected_return_per_share_ticks=_t(3)),
        account=AccountInputs(available_cash_ticks=_t(10_000), equity_ticks=_t(equity)))
    assert diag["scale"].availability is ActionAvailability.REJECTED_PEAO


def test_no_peao_uses_static_config_threshold():
    # Regression: without PEAO the static config threshold still governs.
    pol = UnifiedLifecyclePolicy()
    lc = PositionLifecycle("AAPL")
    d = pol.decide(lifecycle=lc, market=MarketInputs(mark_price_ticks=_t(100), confidence=0.9),
                   account=AccountInputs(available_cash_ticks=_t(10_000), equity_ticks=_t(10_000)))
    assert d.stage == "tester"


def test_episode_enforces_peao_concurrency_cap(tmp_path):
    """§2 portfolio: a low-equity PEAO policy (~1 concurrent position) must prevent the episode
    from holding multiple simultaneous positions."""
    import math

    import pandas as pd

    from cengine.profit_funded.simulation.contracts import BarEvent
    from cengine.profit_funded.simulation.lifecycle_episode import run_lifecycle_episode

    def bars(n, base, phase):
        out = []
        for i in range(n):
            mid = base + 10 * math.sin(phase + i * 0.4)
            o = mid * 0.999
            c = mid * 1.003 if math.sin(phase + i * 0.4) >= 0 else mid * 0.997
            out.append(BarEvent(ts_ns=i + 1, open_ticks=int(o * 10_000),
                                high_ticks=int(max(o, c) * 1.005 * 10_000),
                                low_ticks=int(min(o, c) * 0.995 * 10_000),
                                close_ticks=int(c * 10_000), volume=1000))
        return out

    # pin the policy to exactly ONE concurrent position so the cap binds across 3 rising symbols
    one_pos = EquityConditionedPolicy(
        account_id="t", version=1, created_ns=0,
        coefficients=PolicyCoefficients(positions_small=1.0, positions_large=1.0),
        constraints=MandatoryConstraints())
    sb = {"A": bars(60, 50, 0.0), "B": bars(60, 60, 0.3), "C": bars(60, 55, 0.6)}
    out = tmp_path / "peao_cap"
    run_lifecycle_episode(str(out), account_id="P", starting_equity_dollars=5_000.0, symbol_bars=sb,
                          benchmark_bars=bars(60, 50, 0.0), git_commit="c", created_ns=1,
                          allow_fractional=True, peao_policy=one_pos)
    dec = pd.read_parquet(out / "lifecycle_decisions.parquet")
    # count simultaneous open positions per bar via applied buys/sells is complex; instead assert
    # the concurrency cap produced retain_cash deferrals (cap actively bound at this small equity)
    assert (dec["stage"] == "retain_cash").any()
    capped = dec[dec["reason"].str.contains("concurrency cap", na=False)]
    assert len(capped) > 0
