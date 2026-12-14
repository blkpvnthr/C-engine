"""§3 — missing-action diagnostics: for a holding position, classify WHY scale/reload did or did
not happen, using the existing policies' own gating/CTE reasons (no logic reconstructed). The
taxonomy distinguishes no-opportunity / statistically-unsupported / lifecycle / PEAO / CTE /
native-risk / execution. Used to explain the genuine-data finding without weakening any gate."""
from __future__ import annotations

from cengine.profit_funded import MONEY_SCALE, Fill, PositionLifecycle
from cengine.profit_funded.lifecycle_policy import (
    AccountInputs,
    ActionAvailability,
    MarketInputs,
    UnifiedLifecyclePolicy,
)
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


def _open(shares=10, price=100.0):
    lc = PositionLifecycle("AAPL")
    lc.apply(Fill("e1", 1, "buy", Quantity.from_shares(shares), _t(price)))
    lc.ledger.mark(_t(price))
    return lc


def _acct(cash, equity):
    return AccountInputs(available_cash_ticks=_t(cash), equity_ticks=_t(equity))


def test_scale_statistically_unsupported_when_momentum_weak():
    lc = _open()
    lc.ledger.mark(_t(101))
    diag = UnifiedLifecyclePolicy().diagnose_actions(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(101), peak_price_ticks=_t(101), atr_ticks=_t(2),
                            momentum_persistence=0.2, posterior_improved=False,
                            expected_return_per_share_ticks=_t(2)),
        account=_acct(10_000, 20_000))
    assert diag["scale"].availability is ActionAvailability.STATISTICALLY_UNSUPPORTED


def test_scale_rejected_by_cte_when_no_net_edge():
    lc = _open()
    lc.ledger.mark(_t(105))
    diag = UnifiedLifecyclePolicy().diagnose_actions(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(105), peak_price_ticks=_t(105), atr_ticks=_t(2),
                            momentum_persistence=0.9, posterior_improved=True,
                            forecast_uncertainty=0.1,
                            expected_return_per_share_ticks=0),  # evidence ok, but no net edge
        account=_acct(10_000, 20_000))
    assert diag["scale"].availability is ActionAvailability.REJECTED_CTE


def test_scale_available_when_evidence_and_edge():
    lc = _open()
    lc.ledger.mark(_t(105))
    diag = UnifiedLifecyclePolicy().diagnose_actions(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(105), peak_price_ticks=_t(105), atr_ticks=_t(2),
                            momentum_persistence=0.9, posterior_improved=True,
                            forecast_uncertainty=0.1, expected_return_per_share_ticks=_t(3)),
        account=_acct(10_000, 20_000))
    assert diag["scale"].availability is ActionAvailability.AVAILABLE


def test_scale_rejected_by_execution_when_cash_insufficient():
    lc = _open()
    lc.ledger.mark(_t(105))
    diag = UnifiedLifecyclePolicy().diagnose_actions(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(105), peak_price_ticks=_t(105), atr_ticks=_t(2),
                            momentum_persistence=0.9, posterior_improved=True,
                            forecast_uncertainty=0.1, expected_return_per_share_ticks=_t(3)),
        account=_acct(0.0, 20_000))  # evidence + edge, but no cash to fund the add
    assert diag["scale"].availability is ActionAvailability.UNAVAILABLE_EXECUTION


def test_reload_no_opportunity_when_not_ready():
    lc = _open()
    lc.ledger.mark(_t(99))
    diag = UnifiedLifecyclePolicy().diagnose_actions(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(99), peak_price_ticks=_t(110), atr_ticks=_t(2),
                            reload_ready=False),
        account=_acct(10_000, 20_000))
    assert diag["reload"].availability is ActionAvailability.NO_OPPORTUNITY


def test_reload_rejected_by_lifecycle_on_structural_deterioration():
    lc = _open()
    lc.ledger.mark(_t(96))
    diag = UnifiedLifecyclePolicy().diagnose_actions(
        lifecycle=lc,
        market=MarketInputs(mark_price_ticks=_t(96), peak_price_ticks=_t(110), atr_ticks=_t(2),
                            reload_ready=True, structural_deterioration=True,
                            expected_return_per_share_ticks=_t(3)),
        account=_acct(10_000, 20_000))
    assert diag["reload"].availability is ActionAvailability.REJECTED_LIFECYCLE
