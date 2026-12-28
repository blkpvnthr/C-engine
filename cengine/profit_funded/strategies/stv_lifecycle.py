"""STV-003 — profit-funded adaptive SuperTrend over the persistent kernel.

SuperTrend + whale-volume (STV-001 signal engine) supplies the ENTRY gate and structural-
deterioration signal; the existing :class:`UnifiedLifecyclePolicy` supplies all position management
(tester → scale → harvest → reload → protect → replace). Nothing from the lifecycle is
re-implemented and the Pine TP/SL ladder is NOT hard-coded — STV-003 lets the proven lifecycle
manage, driven by SuperTrend-derived evidence. Produces a ``decide`` callable for the persistent
:class:`SimulationKernel`.
"""
from __future__ import annotations

from ..counterfactual import ActionType
from ..lifecycle_policy import AccountInputs, UnifiedLifecyclePolicy
from ..simulation.kernel import SubmitRequest
from ..simulation.signals import SignalConfig, baseline_signals
from .stv_supertrend import STV001Reference, STVConfig

_BUY = {ActionType.ADD, ActionType.RELOAD}


def make_stv003_decider(symbol_bars: dict, *, policy: UnifiedLifecyclePolicy | None = None,
                        stv_config: STVConfig | None = None,
                        signal_config: SignalConfig | None = None,
                        peao_policy=None, fractionable: bool = True):
    """Return a ``decide(view, t, ctx)`` callable: SuperTrend-gated entries managed by the
    profit-funded lifecycle, over the persistent kernel."""
    policy = policy or UnifiedLifecyclePolicy(peao_policy=peao_policy)
    scfg = signal_config or SignalConfig()
    stv = {s: STV001Reference(stv_config or STVConfig()) for s in symbol_bars}
    peak: dict[str, int] = {}
    entry_px: dict[str, int] = {}

    def decide(view, t, ctx):
        reqs = []
        for sym, bars in symbol_bars.items():
            if t >= len(bars):
                continue
            lc = view.lifecycle(sym)
            holding = lc.ledger.remaining_quantity.units > 0
            bar = bars[t]
            # advance SuperTrend / whale state and read the STV entry gate + trend direction
            sig = stv[sym].on_bar(bar, in_position=holding)
            st_down = sig.direction is not None and sig.direction >= 0   # resistance active = down
            if not holding:
                peak[sym] = 0
                entry_px[sym] = 0
            else:
                peak[sym] = max(peak.get(sym, 0), bar.close_ticks)
                if entry_px.get(sym, 0) == 0:
                    entry_px[sym] = bar.close_ticks
            base = baseline_signals(bars, t, peak_price_ticks=peak.get(sym, 0),
                                    entry_price_ticks=entry_px.get(sym, 0), holding=holding,
                                    config=scfg)
            # STV-003 overrides: SuperTrend+whale is the ENTRY gate; a flip back to downtrend is
            # structural deterioration (lets the lifecycle protect/liquidate on a real trend break).
            from dataclasses import replace
            market = replace(base,
                             confidence=0.9 if (not holding and sig.enter) else 0.0,
                             structural_deterioration=bool(holding and st_down))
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
