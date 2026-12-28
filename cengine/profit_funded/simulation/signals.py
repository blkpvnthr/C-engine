"""§7 — BASELINE statistical-signal provider for the lifecycle simulation.

Derives a :class:`MarketInputs` from trailing price history (momentum persistence, extension,
exhaustion, pullback/retracement, structural deterioration, a drift-based expected forward move).

These are deliberately simple, deterministic, PRICE-ONLY heuristics — a transparent baseline, NOT
validated alpha. The complete lifecycle's economic correctness lives in the ledger / CTE / native
risk gate, which are independently tested; this provider only supplies the discretionary EVIDENCE
the policy gates on. It is INJECTABLE so a calibrated, PF8.1-admitted Bayesian forecaster (or any
validated model) replaces it without touching the lifecycle. Unvalidated forecasts remain
research-only and make no economic claim.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..lifecycle_policy import MarketInputs


@dataclass(frozen=True)
class SignalConfig:
    window: int = 10
    long_window: int = 20
    entry_persistence: float = 0.6     # fraction of up-bars to call a trend worth testing
    max_drawdown_from_peak: float = 0.15
    reload_max_retracement: float = 0.6


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def baseline_signals(bars, t: int, *, peak_price_ticks: int, entry_price_ticks: int,
                     holding: bool, config: SignalConfig | None = None) -> MarketInputs:
    """Build MarketInputs for ``bars[t]`` from the trailing window. ``peak_price_ticks`` /
    ``entry_price_ticks`` are the campaign's running peak and entry (0 when flat)."""
    c = config or SignalConfig()
    bar = bars[t]
    k = min(c.window, t + 1)
    window = bars[t - k + 1:t + 1]
    closes = [b.close_ticks for b in window]
    atr = max(1, sum(b.high_ticks - b.low_ticks for b in window) // len(window))
    sma = sum(closes) // len(closes)
    up = sum(1 for b in window if b.close_ticks > b.open_ticks)
    persistence = up / len(window)

    lk = min(c.long_window, t + 1)
    long_closes = [b.close_ticks for b in bars[t - lk + 1:t + 1]]
    sma_long = sum(long_closes) // len(long_closes)

    drift_per_bar = (closes[-1] - closes[0]) // max(1, len(closes) - 1)  # signed, ticks/bar
    extension = (bar.close_ticks - sma) / atr                            # in ATR units

    peak = max(peak_price_ticks, bar.close_ticks) if holding else 0
    dd_from_peak = (peak - bar.close_ticks) / peak if (holding and peak > 0) else 0.0
    retracement = 0.0
    if holding and peak > entry_price_ticks > 0 and peak > bar.close_ticks:
        retracement = _clip((peak - bar.close_ticks) / (peak - entry_price_ticks))

    structural_det = holding and (bar.close_ticks < sma_long
                                  or dd_from_peak > c.max_drawdown_from_peak)
    reload_ready = (holding and 0.0 < retracement < c.reload_max_retracement
                    and not structural_det and drift_per_bar >= 0)

    confidence = persistence if drift_per_bar > 0 else 0.0
    momentum_exhaustion = _clip((extension - 1.5) / 1.5) if extension > 0 else 0.0
    pullback_probability = _clip(extension / 3.0)

    return MarketInputs(
        mark_price_ticks=bar.close_ticks,
        peak_price_ticks=peak or bar.close_ticks,
        atr_ticks=atr,
        confidence=confidence,
        momentum_persistence=persistence,
        posterior_improved=drift_per_bar > 0 and persistence >= c.entry_persistence,
        forecast_uncertainty=_clip(1.0 - persistence),
        price_extension=max(0.0, extension),
        momentum_exhaustion=momentum_exhaustion,
        pullback_probability=pullback_probability,
        retracement_depth=retracement,
        structural_deterioration=bool(structural_det),
        reload_ready=bool(reload_ready),
        expected_return_per_share_ticks=int(drift_per_bar),
        tail_loss_fraction=_clip(0.1 + 0.2 * pullback_probability),
        opportunity_cost_rate=0.0,
    )
