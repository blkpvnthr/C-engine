"""PF10 §4 — first integrated backtest demonstration (engineering integration test).

Wires the real profit-funded components end-to-end — equity-aware tester sizing, per-symbol
PositionLifecycle + authoritative ledger, CTE-gated profit protection, conservative fills — into a
multi-symbol, multi-session long-only portfolio simulation, then records account equity and emits
the full institutional tear-sheet artifact directory.

This is an INTEGRATION TEST, not economic certification. It runs on either genuine archived daily
bars (cengine/backtesting/data.py) or labeled SYNTHETIC bars; the ``data_label`` records which. No
orders, no live broker, no RiskEngine bypass. PF12 does the controlled, out-of-sample validation.
"""
from __future__ import annotations

import math
from pathlib import Path

from cengine.profit_funded import (
    MONEY_SCALE,
    ActionType,
    CounterfactualEvaluator,
    DecisionContext,
    Fill,
    PositionLifecycle,
    ProfitProtectionPolicy,
)
from cengine.profit_funded.simulation.contracts import BarEvent
from cengine.profit_funded.simulation.fill_model import ConservativeFillModel
from cengine.profit_funded.sizing import TesterSizer
from cengine.quantity import Quantity

from .reporting import metrics
from .reporting.equity import EquityRecorder
from .reporting.schemas import BacktestManifest
from .reporting.tearsheet import write_backtest_artifacts


def _t(d: float) -> int:
    return int(round(d * MONEY_SCALE))


def synthetic_bars(n: int, base: float, amp: float, drift: float, phase: float) -> list[BarEvent]:
    """Deterministic OHLC walk (no randomness, no wall clock) — a labeled synthetic series."""
    bars = []
    for i in range(n):
        mid = base * (1 + drift * i / n) + amp * math.sin(phase + i * 0.3)
        o = mid * 0.999
        c = mid * 1.001 if math.sin(phase + i * 0.3) >= 0 else mid * 0.999
        hi = max(o, c) * 1.004
        lo = min(o, c) * 0.996
        bars.append(BarEvent(ts_ns=i + 1, open_ticks=_t(o), high_ticks=_t(hi),
                             low_ticks=_t(lo), close_ticks=_t(c), volume=1000))
    return bars


def run_integration_demo(out_dir, *, account_id: str, starting_equity_dollars: float,
                         symbol_bars: dict, benchmark_bars: list, git_commit: str,
                         created_ns: int, strategy: str = "profit-funded",
                         data_label: str = "synthetic", notes: str | None = None,
                         risk_gate=None, record_funnel: bool = False,
                         allow_fractional: bool = False) -> dict:
    cash = _t(starting_equity_dollars)
    lifecycles = {s: PositionLifecycle(s) for s in symbol_bars}
    sizer = TesterSizer()
    protect = ProfitProtectionPolicy(CounterfactualEvaluator())
    fm = ConservativeFillModel()
    recorder = EquityRecorder(account_id, cash)
    n = len(benchmark_bars)
    peak_price = {s: 0 for s in symbol_bars}
    seqs = {s: 0 for s in symbol_bars}
    prior_realized = {s: 0 for s in symbol_bars}  # net realized from completed (closed) campaigns
    campaign_pnls: list[int] = []  # §9: net realized P&L of each completed round-trip campaign
    bench0 = benchmark_bars[0].close_ticks
    gating = risk_gate is not None
    risk_events: list[dict] = []
    funnel: list[dict] = []

    def _funnel(bar, sym, outcome, reason):
        if record_funnel:
            funnel.append({"ts_ns": bar.ts_ns, "symbol": sym, "outcome": outcome,
                           "reason": reason, "cash_ticks": cash,
                           "equity_ticks": cash + _mkt(t), "price_ticks": bar.close_ticks})

    def _mkt(t):
        return sum(lifecycles[s].ledger.market_exposure_ticks(symbol_bars[s][t].close_ticks)
                   for s in symbol_bars)

    def _realized():
        return sum(prior_realized[s] + lifecycles[s].ledger.cumulative_net_realized_ticks
                   for s in symbol_bars)

    def _holdings():
        out = {}
        for s in symbol_bars:
            led_s = lifecycles[s].ledger
            w = led_s.remaining_quantity.whole_shares_toward_zero()
            if w:
                avg = led_s.ordinary_average_cost_ticks
                out[s] = (w, int(avg) if avg is not None else 0)
        return out

    def _submit(lc, sym, side, qty, price, bar, t):
        """Apply an order, gating EVERY submission through the native RiskEngine when a gate is set.
        Returns (signed_cash_delta, status, reason); status in {applied, risk_rejected, skipped}.
        No order bypasses the gate. When ``allow_fractional`` is set, a fractional order is gated
        by its exact notional (§4); else gating is whole-share only (sub-share orders skipped)."""
        if gating:
            whole = qty.whole_shares_toward_zero()
            is_fractional = qty != Quantity.from_shares(whole)
            if allow_fractional and is_fractional:
                # gate the exact fractional notional through the native authority
                d = risk_gate.evaluate(symbol=sym, side=side, quantity_shares=max(1, whole),
                                       mark_price_ticks=price, now_ns=bar.ts_ns, cash_ticks=cash,
                                       buying_power_ticks=cash, equity_ticks=cash + _mkt(t),
                                       holdings=_holdings(), fractional_quantity=qty)
                logged_qty = str(qty)
            else:
                if whole <= 0:
                    reason = "sub-share order not gateable (whole-share mode)"
                    risk_events.append({"ts_ns": bar.ts_ns, "symbol": sym, "side": side,
                                        "quantity": 0, "accepted": False, "source": "skipped",
                                        "reason": reason})
                    return 0, "skipped", reason
                d = risk_gate.evaluate(symbol=sym, side=side, quantity_shares=whole,
                                       mark_price_ticks=price, now_ns=bar.ts_ns, cash_ticks=cash,
                                       buying_power_ticks=cash, equity_ticks=cash + _mkt(t),
                                       holdings=_holdings())
                qty = Quantity.from_shares(whole)  # whole-share mode fills only the integer part
                logged_qty = whole
            risk_events.append({"ts_ns": bar.ts_ns, "symbol": sym, "side": side,
                                "quantity": logged_qty, "accepted": d.accepted,
                                "source": d.source, "reason": d.reason})
            if not d.accepted:
                return 0, "risk_rejected", d.reason or d.source
        seqs[sym] += 1
        lc.apply(Fill(f"{sym}{seqs[sym]}", seqs[sym], side, qty, price))
        notional = qty.notional_ticks(price)
        return (-notional if side == "buy" else notional), "applied", None

    for t in range(n):
        equity_now = cash + _mkt(t)
        for sym, bars in symbol_bars.items():
            bar = bars[t]
            lc = lifecycles[sym]
            led = lc.ledger
            # Roll a fresh campaign if the prior one closed (PF1: no realized carryover into a new
            # lifecycle); the completed campaign's realized is retained in prior_realized.
            if led.is_closed:
                closed_pnl = led.closed_net_realized_ticks or 0
                prior_realized[sym] += closed_pnl
                campaign_pnls.append(closed_pnl)      # §9: a completed round-trip -> a trade result
                lc = PositionLifecycle(sym)
                lifecycles[sym] = lc
                led = lc.ledger
                peak_price[sym] = 0
            led.mark(bar.close_ticks)
            peak_price[sym] = max(peak_price[sym], bar.close_ticks)
            last_bar = t == n - 1

            if last_bar and led.remaining_quantity.units > 0:
                delta, status, reason = _submit(lc, sym, "sell", led.remaining_quantity,
                                                fm.market_fill("sell", bar, 0), bar, t)
                cash += delta
                _funnel(bar, sym, "mandatory_exit" if status == "applied" else "hold",
                        reason or "end-of-horizon liquidation")
            elif led.remaining_quantity.units == 0 and bar.close_ticks > bar.open_ticks:
                # fractional when allowed (§4 remediation) or when ungated; whole-share only when
                # natively risk-gated AND fractional disabled (preserves the whole-share baseline)
                plan = sizer.plan(sym, equity_ticks=equity_now, available_cash_ticks=cash,
                                  price_ticks=bar.close_ticks, confidence=0.6,
                                  fractionable=allow_fractional or not gating)
                if not (plan.viable and plan.quantity.units > 0):
                    _funnel(bar, sym, "not_viable",
                            plan.reason or "tester plan non-viable")
                else:
                    price = fm.market_fill("buy", bar, 0)
                    need = plan.quantity.notional_ticks(price)
                    if not gating and cash < need:
                        _funnel(bar, sym, "insufficient_cash",
                                f"need {need} ticks, have {cash} ticks")
                    else:
                        delta, status, reason = _submit(lc, sym, "buy", plan.quantity, price,
                                                        bar, t)
                        cash += delta
                        if status == "applied":
                            _funnel(bar, sym, "buy", f"tester entry {plan.quantity} @ {price}")
                        elif status == "risk_rejected":
                            _funnel(bar, sym, "risk_rejected", reason)
                        else:  # skipped (whole-share floored to zero under gating)
                            _funnel(bar, sym, "not_viable", reason)
            elif led.remaining_quantity.units > 0:
                ctx = DecisionContext(mark_price_ticks=bar.close_ticks, tail_loss_fraction=0.2,
                                      expected_return_per_share_ticks=0)
                rec = protect.evaluate(led, ctx, peak_price_ticks=peak_price[sym],
                                       atr_ticks=max(1, bar.high_ticks - bar.low_ticks),
                                       asset_class="large_cap")
                if rec.accept and rec.action in (ActionType.LIQUIDATE, ActionType.TRIM):
                    delta, status, reason = _submit(lc, sym, "sell", led.remaining_quantity,
                                                    fm.market_fill("sell", bar, 0), bar, t)
                    cash += delta
                    _funnel(bar, sym, "protect_exit" if status == "applied" else "hold",
                            reason or f"protective {rec.action.name.lower()}")
                else:
                    _funnel(bar, sym, "hold", "position held (no protective trigger)")
            else:
                _funnel(bar, sym, "no_signal", "flat, no entry signal (not an up-day)")

        mkt = _mkt(t)
        realized = _realized()
        unrl = sum(lifecycles[s].ledger.unrealized_ticks(symbol_bars[s][t].close_ticks)
                   for s in symbol_bars)
        bench_equity = _t(starting_equity_dollars) * benchmark_bars[t].close_ticks // bench0
        recorder.record(timestamp_ns=t + 1, cash_ticks=cash, position_market_value_ticks=mkt,
                        realized_pnl_ticks=realized, unrealized_pnl_ticks=unrl,
                        gross_exposure_ticks=mkt, benchmark_equity_ticks=bench_equity)

    # §9: campaigns closed on the FINAL bar (mandatory exit) never roll over, so capture them now.
    for sym in symbol_bars:
        led_final = lifecycles[sym].ledger
        if led_final.is_closed:
            campaign_pnls.append(led_final.closed_net_realized_ticks or 0)

    report = metrics.compute_report(recorder.equity_series(), periods_per_year=252,
                                    years=max(n / 252.0, 1e-9),
                                    benchmark_equity=recorder.benchmark_series(),
                                    trade_pnls=campaign_pnls or None)
    manifest = BacktestManifest(
        run_id=Path(out_dir).name, created_ns=created_ns, git_commit=git_commit, strategy=strategy,
        account_id=account_id, starting_equity_ticks=cash if not recorder.records else
        recorder.starting_equity_ticks, n_equity_points=len(recorder.records),
        simulation_contract_version="pf10.v1", reporting_version="pf10.6",
        certification_status="integration-test",
        notes=notes or "Synthetic deterministic bars (no live history); not certification.")
    return write_backtest_artifacts(
        out_dir, manifest=manifest,
        configuration={"symbols": list(symbol_bars), "sessions": n,
                       "starting_equity_dollars": starting_equity_dollars, "data": data_label,
                       "native_risk_gated": gating},
        records=recorder.records, metrics=report, risk_events=risk_events or None,
        trade_pnls=campaign_pnls or None,
        decision_funnel=funnel if record_funnel else None)
