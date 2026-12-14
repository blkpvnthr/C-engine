"""PBM-M04 — profit-funded adaptive Pin Bar Magic over the persistent kernel.

Pin Bar Magic (PBM-002 long-only signal engine) supplies the ENTRY gate and the structural-
deterioration signal (bearish pin / downward MA fan / adverse EMA recross); the existing
:class:`UnifiedLifecyclePolicy` supplies all position management (tester → scale → harvest → reload
→ protect → replace). Nothing from the lifecycle is re-implemented and the Pine trailing exit is NOT
hard-coded — PBM-004 lets the proven lifecycle manage, driven by Pin-Bar-Magic evidence. Produces a
``decide`` callable for the persistent :class:`SimulationKernel`. Strictly long-only; no economic
claim. Directly analogous to STV-003 ``make_stv003_decider``.
"""
from __future__ import annotations

from dataclasses import replace

from ..counterfactual import ActionType
from ..lifecycle_policy import AccountInputs, UnifiedLifecyclePolicy
from ..simulation.kernel import SubmitRequest
from ..simulation.signals import SignalConfig, baseline_signals
from .pin_bar_magic import PBM002LongOnly, PBMConfig

_BUY = {ActionType.ADD, ActionType.RELOAD}


def make_pbm004_decider(symbol_bars: dict, *, policy: UnifiedLifecyclePolicy | None = None,
                        pbm_config: PBMConfig | None = None,
                        signal_config: SignalConfig | None = None,
                        peao_policy=None, fractionable: bool = True):
    """Return a ``decide(view, t, ctx)`` callable: Pin-Bar-Magic-gated entries managed by the
    profit-funded lifecycle, over the persistent kernel."""
    policy = policy or UnifiedLifecyclePolicy(peao_policy=peao_policy)
    scfg = signal_config or SignalConfig()
    pbm = {s: PBM002LongOnly(pbm_config or PBMConfig()) for s in symbol_bars}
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
            sig = pbm[sym].on_bar(bar, in_position=holding)
            # structural deterioration while holding: downward fan, a bearish rejection, or an
            # adverse fast/medium EMA recross (the Pine long-exit conditions).
            deteriorate = bool(holding and (sig.fan_dn or sig.short_signal
                                            or sig.ema_recross_down))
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
            market = replace(base,
                             confidence=0.9 if (not holding and sig.side == "long") else 0.0,
                             structural_deterioration=deteriorate)
            account = AccountInputs(available_cash_ticks=view.available_cash_ticks,
                                    equity_ticks=view.equity_ticks)
            dec = policy.decide(lifecycle=lc, market=market, account=account,
                                fractionable=fractionable)
            if dec.action is ActionType.HOLD or dec.quantity is None or dec.quantity.units <= 0:
                continue
            # PBM-003: PEAO portfolio concurrency cap — defer a NEW tester entry once the equity-
            # conditioned max concurrent positions is reached (entry-confidence threshold, exposure
            # cap and tester sizing are already PEAO-conditioned inside policy.decide).
            if peao_policy is not None and dec.stage == "tester":
                cap = peao_policy.resolve(view.equity_ticks / 10_000).max_concurrent_positions
                open_count = sum(1 for s in symbol_bars if view.has_position(s))
                if open_count >= cap:
                    continue
            side = "buy" if dec.action in _BUY else "sell"
            reqs.append(SubmitRequest(sym, side, dec.quantity, order_type="market"))
        return reqs

    return decide
