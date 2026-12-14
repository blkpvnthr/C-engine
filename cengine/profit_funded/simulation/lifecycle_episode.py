"""§8/§9 — the integrated lifecycle simulation episode.

Drives the :class:`UnifiedLifecyclePolicy` (the real PF3-PF7 intelligence) bar-by-bar over a
multi-symbol historical panel, applying each recommendation through the authoritative
:class:`PositionLedger` / :class:`PositionLifecycle` and — when supplied — the native C++ RiskEngine
gate (fractional-notional, §4). It is the production-compatible decision path: the same policy,
accounting, lifecycle semantics and risk governance intended for paper and live operation, not a
backtesting-only substitute.

Key properties required by the directive:
- NO arbitrary end-of-day liquidation. Positions carry across sessions; holding/exit timing is the
  policy's decision, driven by the statistical signals and the CTE, never by the calendar.
- Full per-decision instrumentation (§9): every material decision — applied, rejected or
  unavailable — is recorded with the economic state before and after.
- Reuses the canonical reporting engine (write_backtest_artifacts) — not a separate analytics
  system. Reporting stays off the decision hot path.
- Deterministic replay: no wall clock, no randomness.
"""
from __future__ import annotations

from pathlib import Path

from cengine.quantity import Quantity

from ...backtesting.reporting import metrics as _metrics
from ...backtesting.reporting.equity import EquityRecorder
from ...backtesting.reporting.schemas import BacktestManifest
from ...backtesting.reporting.tearsheet import write_backtest_artifacts
from ..counterfactual import ActionType
from ..lifecycle_policy import AccountInputs
from ..lifecycle_state import PositionLifecycle
from .contracts import BarEvent  # noqa: F401  (documents the bar contract this consumes)
from .fill_model import ConservativeFillModel
from .signals import SignalConfig, baseline_signals

_BUY = {ActionType.ADD, ActionType.RELOAD}
_SELL = {ActionType.TRIM, ActionType.LIQUIDATE, ActionType.REPLACE}


def run_lifecycle_episode(out_dir, *, account_id: str, starting_equity_dollars: float,
                          symbol_bars: dict, benchmark_bars: list, git_commit: str,
                          created_ns: int, policy=None, signal_config: SignalConfig | None = None,
                          risk_gate=None, allow_fractional: bool = True, peao_policy=None,
                          data_label: str = "synthetic", notes: str | None = None) -> dict:
    """Run the integrated lifecycle episode and write the canonical artifact directory plus the
    §9 ``lifecycle_decisions.parquet`` instrumentation. Returns a small result summary.

    When ``peao_policy`` is supplied it conditions the whole lifecycle on equity (§2): the policy
    resolves entry threshold / sizing / exposure cap from it, and the runner enforces the
    equity-conditioned portfolio limits (max concurrent positions, cash reserve)."""
    from ..lifecycle_policy import UnifiedLifecyclePolicy
    policy = policy or UnifiedLifecyclePolicy(peao_policy=peao_policy)
    scfg = signal_config or SignalConfig()
    fm = ConservativeFillModel()
    MS = 10_000
    cash = int(round(starting_equity_dollars * MS))

    lifecycles = {s: PositionLifecycle(s) for s in symbol_bars}
    peak = {s: 0 for s in symbol_bars}
    entry_px = {s: 0 for s in symbol_bars}
    seqs = {s: 0 for s in symbol_bars}
    campaign_id = {s: 0 for s in symbol_bars}  # increments each fresh campaign (open/closed split)
    prior_realized = {s: 0 for s in symbol_bars}
    campaign_pnls: list[int] = []
    decisions: list[dict] = []
    gating = risk_gate is not None
    n = len(benchmark_bars)
    bench0 = benchmark_bars[0].close_ticks
    recorder = EquityRecorder(account_id, cash)

    def _mkt(t):
        return sum(lifecycles[s].ledger.market_exposure_ticks(symbol_bars[s][t].close_ticks)
                   for s in symbol_bars)

    def _holdings():
        out = {}
        for s in symbol_bars:
            led = lifecycles[s].ledger
            w = led.remaining_quantity.whole_shares_toward_zero()
            if w:
                avg = led.ordinary_average_cost_ticks
                out[s] = (w, int(avg) if avg is not None else 0)
        return out

    def _gate_ok(sym, side, qty, price, bar, t):
        if not gating:
            return True, "ungated"
        whole = qty.whole_shares_toward_zero()
        is_frac = qty != Quantity.from_shares(whole)
        kw = dict(symbol=sym, side=side, mark_price_ticks=price, now_ns=bar.ts_ns, cash_ticks=cash,
                  buying_power_ticks=cash, equity_ticks=cash + _mkt(t), holdings=_holdings())
        if allow_fractional and is_frac:
            d = risk_gate.evaluate(quantity_shares=max(1, whole), fractional_quantity=qty, **kw)
        elif whole >= 1:
            d = risk_gate.evaluate(quantity_shares=whole, **kw)
        else:
            return False, "sub-share order not gateable (whole-share mode)"
        return bool(d.accepted), d.reason

    for t in range(n):
        equity_now = cash + _mkt(t)
        for sym, bars in symbol_bars.items():
            bar = bars[t]
            lc = lifecycles[sym]
            led = lc.ledger
            if led.is_closed:  # roll a fresh campaign (PF1: no realized carryover)
                closed = led.closed_net_realized_ticks or 0
                prior_realized[sym] += closed
                campaign_pnls.append(closed)
                lc = lifecycles[sym] = PositionLifecycle(sym)
                led = lc.ledger
                peak[sym] = entry_px[sym] = 0
                campaign_id[sym] += 1
            led.mark(bar.close_ticks)
            holding = led.remaining_quantity.units > 0
            if holding:
                peak[sym] = max(peak[sym], bar.close_ticks)

            market = baseline_signals(bars, t, peak_price_ticks=peak[sym],
                                      entry_price_ticks=entry_px[sym], holding=holding,
                                      config=scfg)
            # §2: equity-conditioned portfolio limits — hold back the cash reserve from the policy.
            resolved_pf = peao_policy.resolve(equity_now / MS) if peao_policy else None
            avail = cash
            if resolved_pf is not None:
                avail = max(0, cash - int(resolved_pf.cash_reserve_fraction * equity_now))
            account = AccountInputs(available_cash_ticks=avail, equity_ticks=equity_now)
            dec = policy.decide(lifecycle=lc, market=market, account=account,
                                fractionable=allow_fractional)
            # §2: enforce max concurrent positions — a new tester is deferred (retain cash) once
            # the equity-conditioned concurrency cap is reached.
            if (resolved_pf is not None and dec.stage == "tester" and not holding):
                open_count = sum(1 for s in symbol_bars
                                 if lifecycles[s].ledger.remaining_quantity.units > 0)
                if open_count >= resolved_pf.max_concurrent_positions:
                    from ..lifecycle_policy import LifecycleDecision
                    dec = LifecycleDecision(
                        ActionType.HOLD, "retain_cash", None, None, None,
                        f"PEAO concurrency cap {resolved_pf.max_concurrent_positions} reached "
                        f"({open_count} open)")
            # §3: classify scale/reload availability every holding bar (no gate weakened).
            # Only the profit-funded engine exposes diagnostics; conventional baselines do not.
            if holding and hasattr(policy, "diagnose_actions"):
                diag = policy.diagnose_actions(lifecycle=lc, market=market, account=account)
                scale_avail = diag["scale"].availability.value
                reload_avail = diag["reload"].availability.value
            else:
                scale_avail = reload_avail = "not_applicable"

            ta_before = led.theoretical_average_ticks()
            unrec_before = led.net_unrecovered_capital_ticks
            exposure_before = led.market_exposure_ticks(bar.close_ticks)
            applied, gate_reason, confirmed_units, fill_price = False, None, 0, 0

            if dec.action is not ActionType.HOLD and dec.quantity is not None \
                    and dec.quantity.units > 0:
                side = "buy" if dec.action in _BUY else "sell"
                price = fm.market_fill(side, bar, 0)
                ok, gate_reason = _gate_ok(sym, side, dec.quantity, price, bar, t)
                if ok:
                    seqs[sym] += 1
                    from ..events import Fill
                    lc.apply(Fill(f"{sym}{seqs[sym]}", seqs[sym], side, dec.quantity, price))
                    notional = dec.quantity.notional_ticks(price)
                    cash += -notional if side == "buy" else notional
                    applied = True
                    confirmed_units = dec.quantity.units
                    fill_price = price
                    if side == "buy" and entry_px[sym] == 0:
                        entry_px[sym] = price
                        peak[sym] = max(peak[sym], price)

            led2 = lc.ledger
            decisions.append({
                "ts_ns": bar.ts_ns, "symbol": sym, "campaign_id": campaign_id[sym],
                "fill_price_ticks": fill_price, "high_ticks": bar.high_ticks,
                "low_ticks": bar.low_ticks, "open_ticks": bar.open_ticks,
                "close_ticks": bar.close_ticks, "stage": dec.stage,
                "action": dec.action.value, "applied": applied, "mandatory": dec.mandatory,
                "gate_reason": gate_reason, "reason": dec.rationale,
                "confidence": market.confidence,
                "expected_return_per_share_ticks": market.expected_return_per_share_ticks,
                "requested_units": dec.quantity.units if dec.quantity else 0,
                "confirmed_units": confirmed_units,
                "theoretical_average_before": ta_before,
                "theoretical_average_after": led2.theoretical_average_ticks(),
                "unrecovered_before": unrec_before,
                "unrecovered_after": led2.net_unrecovered_capital_ticks,
                "exposure_before": exposure_before,
                "exposure_after": led2.market_exposure_ticks(bar.close_ticks),
                "realized_after": prior_realized[sym] + led2.cumulative_net_realized_ticks,
                "unrealized_after": led2.unrealized_ticks(bar.close_ticks),
                "cash_after": cash,
                "scale_availability": scale_avail,
                "reload_availability": reload_avail,
            })

        mkt = _mkt(t)
        realized = sum(prior_realized[s] + lifecycles[s].ledger.cumulative_net_realized_ticks
                       for s in symbol_bars)
        unrl = sum(lifecycles[s].ledger.unrealized_ticks(symbol_bars[s][t].close_ticks)
                   for s in symbol_bars)
        bench_eq = cash and (int(round(starting_equity_dollars * MS))
                             * benchmark_bars[t].close_ticks // bench0)
        recorder.record(timestamp_ns=t + 1, cash_ticks=cash, position_market_value_ticks=mkt,
                        realized_pnl_ticks=realized, unrealized_pnl_ticks=unrl,
                        gross_exposure_ticks=mkt, benchmark_equity_ticks=bench_eq)

    # Capture campaigns still open at the end as UNREALIZED (no forced liquidation, §2): their
    # realized is only booked if they closed naturally. Open campaigns contribute unrealized to
    # equity but are NOT counted as completed trades.
    report = _metrics.compute_report(recorder.equity_series(), periods_per_year=252,
                                     years=max(n / 252.0, 1e-9),
                                     benchmark_equity=recorder.benchmark_series(),
                                     trade_pnls=campaign_pnls or None)
    manifest = BacktestManifest(
        run_id=Path(out_dir).name, created_ns=created_ns, git_commit=git_commit,
        strategy="profit-funded-lifecycle", account_id=account_id,
        starting_equity_ticks=recorder.starting_equity_ticks,
        n_equity_points=len(recorder.records), simulation_contract_version="pf10.v1",
        reporting_version="pf10.6", certification_status="integration-test",
        notes=notes or "Integrated PF3-PF7 lifecycle on baseline signals; not certification.")
    paths = write_backtest_artifacts(
        out_dir, manifest=manifest,
        configuration={"symbols": list(symbol_bars), "sessions": n,
                       "starting_equity_dollars": starting_equity_dollars, "data": data_label,
                       "native_risk_gated": gating, "allow_fractional": allow_fractional,
                       "engine": "unified-lifecycle"},
        records=recorder.records, metrics=report, trade_pnls=campaign_pnls or None,
        decision_funnel=None)
    import pandas as pd
    pd.DataFrame(decisions).to_parquet(Path(out_dir) / "lifecycle_decisions.parquet")
    paths["lifecycle_decisions.parquet"] = str(Path(out_dir) / "lifecycle_decisions.parquet")

    final_equity = recorder.records[-1].equity_ticks if recorder.records else cash
    return {"paths": paths, "final_equity_ticks": final_equity, "n_decisions": len(decisions),
            "n_campaigns_closed": len(campaign_pnls), "ending_cash_ticks": cash}
