"""PBM-M03 (execution) — faithful Pin-Bar-Magic stop-entry decider over the persistent kernel.

Reproduces the Pine execution mechanics on real kernel orders: on a PBM-002 long signal, place a
BUY-STOP at the qualifying pin-bar high; size by risk (risk_fraction × equity / entry-to-stop
distance), bounded by available cash and fractional eligibility; cancel the pending entry after
``entry_cancel_bars`` if it has not triggered; once filled, place a protective SELL-STOP at the
planned stop (mandatory, independent protection — directive §13); liquidate on an adverse fast/medium
EMA recross. Strictly long-only. Distinct from PBM-004 (lifecycle-managed market entries): this is
the faithful executable PBM path. No economic claim.
"""
from __future__ import annotations

from cengine.quantity import Quantity

from ..simulation.kernel import SubmitRequest
from .pin_bar_magic import PBM002LongOnly, PBMConfig

QTY_SCALE = 1_000_000_000


def make_pbm_stop_entry_decider(symbol_bars: dict, *, pbm_config: PBMConfig | None = None,
                                fractionable: bool = True, max_risk_fraction: float = 0.03):
    """Return a ``decide(view, t, ctx)`` callable implementing the faithful PBM stop-entry +
    protective-stop execution over the persistent kernel."""
    cfg = pbm_config or PBMConfig()
    pbm = {s: PBM002LongOnly(cfg) for s in symbol_bars}
    pending_entry: dict[str, str] = {}      # symbol -> resting buy-stop order id
    entry_bar: dict[str, int] = {}          # symbol -> bar index the entry was placed
    planned_stop: dict[str, int] = {}       # symbol -> protective stop trigger (ticks)
    protective: dict[str, str] = {}         # symbol -> resting protective sell-stop order id

    def _risk_qty(plan, equity_ticks, cash_ticks) -> Quantity:
        risk_budget = int(min(max_risk_fraction, cfg.risk_fraction) * equity_ticks)
        if plan.risk_per_unit_ticks <= 0:
            return Quantity.zero()
        units_shares = risk_budget / plan.risk_per_unit_ticks
        # cap by affordability at the (higher) trigger price
        max_affordable = cash_ticks / plan.trigger_ticks if plan.trigger_ticks > 0 else 0.0
        shares = min(units_shares, max_affordable)
        if not fractionable:
            shares = float(int(shares))
        if shares <= 0:
            return Quantity.zero()
        return Quantity.from_units(int(shares * QTY_SCALE))

    def decide(view, t, ctx):
        reqs = []
        for sym, bars in symbol_bars.items():
            if t >= len(bars):
                continue
            holding = view.has_position(sym)
            sig = pbm[sym].on_bar(bars[t], in_position=holding)
            oid_entry = pending_entry.get(sym)

            # (1) pending entry filled? -> drop the pending handle and arm the protective stop.
            if oid_entry is not None and holding:
                pending_entry.pop(sym, None)
                if sym not in protective and planned_stop.get(sym):
                    pid = f"pbmstop-{sym}-{t}"
                    reqs.append(SubmitRequest(sym, "sell", view.position(sym),
                                              order_type="stop", stop_ticks=planned_stop[sym],
                                              client_order_id=pid))
                    protective[sym] = pid

            # (2) cancel a stale un-triggered pending entry after the cancellation window.
            if oid_entry is not None and not holding \
                    and t - entry_bar.get(sym, t) > cfg.entry_cancel_bars:
                reqs.append(SubmitRequest.cancel(oid_entry))
                pending_entry.pop(sym, None)
                planned_stop.pop(sym, None)

            # (3) flat + long signal + no pending entry -> place a buy-stop at the qualifying high.
            if not holding and sym not in pending_entry and sig.entry_plan is not None \
                    and sig.entry_plan.side == "long":
                qty = _risk_qty(sig.entry_plan, view.equity_ticks, view.available_cash_ticks)
                if qty.units > 0:
                    eid = f"pbmentry-{sym}-{t}"
                    reqs.append(SubmitRequest(sym, "buy", qty, order_type="stop",
                                              stop_ticks=sig.entry_plan.trigger_ticks,
                                              client_order_id=eid))
                    pending_entry[sym] = eid
                    entry_bar[sym] = t
                    planned_stop[sym] = sig.entry_plan.stop_ticks

            # (4) adverse fast/medium EMA recross -> liquidate (cancel the protective stop first).
            if holding and sig.ema_recross_down:
                if sym in protective:
                    reqs.append(SubmitRequest.cancel(protective.pop(sym)))
                reqs.append(SubmitRequest(sym, "sell", view.position(sym), order_type="market"))
                planned_stop.pop(sym, None)

            # (5) truly idle (flat, no pending entry) -> reset any stale protective/stop handles.
            if not holding and sym not in pending_entry:
                protective.pop(sym, None)
                planned_stop.pop(sym, None)

        return reqs

    return decide
