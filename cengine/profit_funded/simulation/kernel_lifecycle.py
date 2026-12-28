"""§10 — run the complete UnifiedLifecyclePolicy inside the persistent minute-level kernel.

A thin adapter that, each bar, builds the baseline MarketInputs + AccountInputs from the kernel's
PERSISTENT state and the symbol's causal bar history, asks the real :class:`UnifiedLifecyclePolicy`
for a decision per symbol, and maps the :class:`LifecycleDecision` to kernel order requests. No
lifecycle logic is reconstructed; the kernel owns the authoritative PositionLifecycle per symbol and
the policy decides over it. Recommendation-only: the kernel applies fills through the native risk
authority and the authoritative ledger.
"""
from __future__ import annotations

from ..counterfactual import ActionType
from ..lifecycle_policy import AccountInputs, UnifiedLifecyclePolicy
from .kernel import SubmitRequest
from .signals import SignalConfig, baseline_signals

_BUY = {ActionType.ADD, ActionType.RELOAD}
_SELL = {ActionType.TRIM, ActionType.LIQUIDATE, ActionType.REPLACE}


def make_lifecycle_decider(symbol_bars: dict, *, policy: UnifiedLifecyclePolicy | None = None,
                           signal_config: SignalConfig | None = None,
                           fractionable: bool = True):
    """Return a ``decide(view, t, ctx)`` callable for :meth:`SimulationKernel.run`."""
    policy = policy or UnifiedLifecyclePolicy()
    scfg = signal_config or SignalConfig()
    peak: dict[str, int] = {}
    entry_px: dict[str, int] = {}

    def decide(view, t, ctx):
        reqs = []
        for sym, bars in symbol_bars.items():
            if t >= len(bars):
                continue
            lc = view.lifecycle(sym)
            holding = lc.ledger.remaining_quantity.units > 0
            if not holding:
                peak[sym] = 0
                entry_px[sym] = 0
            else:
                peak[sym] = max(peak.get(sym, 0), bars[t].close_ticks)
                if entry_px.get(sym, 0) == 0:
                    entry_px[sym] = bars[t].close_ticks
            market = baseline_signals(bars, t, peak_price_ticks=peak.get(sym, 0),
                                      entry_price_ticks=entry_px.get(sym, 0), holding=holding,
                                      config=scfg)
            account = AccountInputs(available_cash_ticks=view.available_cash_ticks,
                                    equity_ticks=view.equity_ticks)
            dec = policy.decide(lifecycle=lc, market=market, account=account,
                                fractionable=fractionable)
            if dec.action is ActionType.HOLD or dec.quantity is None or dec.quantity.units <= 0:
                continue
            side = "buy" if dec.action in _BUY else "sell"
            reqs.append(SubmitRequest(sym, side, dec.quantity, order_type="market"))
        return reqs

    return decide
