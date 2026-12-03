"""Quantitative market-sentiment dimensions (M9 §7).

Eight independent dimensions, each scored in ``[-100, +100]`` from a point-in-time
market snapshot. Missing inputs remain *explicitly missing* (``present=False``);
they are never silently coerced to neutral. The composite layer renormalises
weights over present dimensions and reports evidence coverage + degraded
confidence, honouring the M9 integrity rule.

A :class:`MarketSnapshot` maps ``symbol -> features`` where features is a dict
that may contain: ``price, sma20, sma50, sma200, ret_1d, ret_5d, ret_20d,
rel_volume, atr, realized_vol, feed`` (all optional). Indices like VIX provide
``price``. The snapshot is produced by the service from the engine's bar history
and the monitoring universe; this module is pure and feed-agnostic (feed
provenance is carried through for honesty, not used to mix distributions).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..nlp.base import clamp
from . import universe as U

MarketSnapshot = dict[str, dict]


@dataclass(frozen=True)
class DimensionScore:
    name: str
    value: float  # -100..+100
    confidence: float  # 0..1
    present: bool  # False => no evidence (excluded from composite)
    coverage: float = 1.0  # share of inputs that were available
    detail: dict = field(default_factory=dict)

    @classmethod
    def missing(cls, name: str) -> "DimensionScore":
        return cls(name=name, value=0.0, confidence=0.0, present=False, coverage=0.0)


def _feat(snap: MarketSnapshot, sym: str, key: str) -> float | None:
    row = snap.get(sym)
    if not row:
        return None
    val = row.get(key)
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _trend_vote(snap: MarketSnapshot, sym: str) -> float | None:
    """Per-symbol trend score in [-100,100] from price vs SMAs; None if no data."""
    price = _feat(snap, sym, "price")
    if price is None:
        return None
    votes: list[float] = []
    for key, weight in (("sma20", 0.5), ("sma50", 0.3), ("sma200", 0.2)):
        ma = _feat(snap, sym, key)
        if ma and ma > 0:
            votes.append(weight * (1.0 if price > ma else -1.0))
    if not votes:
        # fall back to short-term return if present
        r = _feat(snap, sym, "ret_5d")
        if r is None:
            return None
        return clamp(r * 2000.0, -100.0, 100.0)
    total_w = sum(w for _, w in (("sma20", 0.5), ("sma50", 0.3), ("sma200", 0.2)))
    return clamp(sum(votes) / total_w * 100.0, -100.0, 100.0)


# --------------------------------------------------------------------------- 1
def technical_sentiment(snap: MarketSnapshot) -> DimensionScore:
    """Benchmark-ETF trend posture (price vs moving averages + momentum)."""
    syms = U.BENCHMARK_ETFS
    votes = [v for s in syms if (v := _trend_vote(snap, s)) is not None]
    if not votes:
        return DimensionScore.missing("technical")
    value = clamp(sum(votes) / len(votes), -100.0, 100.0)
    coverage = len(votes) / len(syms)
    return DimensionScore("technical", value, clamp(0.4 + 0.6 * coverage, 0, 1), True, coverage,
                          {"n": len(votes)})


# --------------------------------------------------------------------------- 2
def breadth_sentiment(snap: MarketSnapshot) -> DimensionScore:
    """Participation: equal-weight vs cap-weight + sector trend breadth."""
    parts: list[float] = []
    detail: dict = {}
    # RSP/SPY relative momentum (equal-weight breadth).
    rsp, spy = _feat(snap, "RSP", "ret_5d"), _feat(snap, "SPY", "ret_5d")
    if rsp is not None and spy is not None:
        parts.append(clamp((rsp - spy) * 4000.0, -100.0, 100.0))
        detail["rsp_spy"] = rsp - spy
    # Fraction of sector ETFs above their 50-SMA.
    above = 0
    total = 0
    for s in U.SECTOR_ETFS:
        price, ma = _feat(snap, s, "price"), _feat(snap, s, "sma50")
        if price is not None and ma:
            total += 1
            above += 1 if price > ma else 0
    if total:
        frac = above / total
        parts.append(clamp((frac - 0.5) * 200.0, -100.0, 100.0))
        detail["sector_above_50sma"] = f"{above}/{total}"
    # Explicit advance/decline if provided.
    adv = _feat(snap, "ADSPD", "price")
    if adv is not None:
        parts.append(clamp(adv, -100.0, 100.0))
    if not parts:
        return DimensionScore.missing("breadth")
    value = clamp(sum(parts) / len(parts), -100.0, 100.0)
    return DimensionScore("breadth", value, clamp(0.3 + 0.2 * len(parts), 0, 1), True,
                          len(parts) / 3.0, detail)


# --------------------------------------------------------------------------- 3
def cross_asset_sentiment(snap: MarketSnapshot) -> DimensionScore:
    """Risk-on/off from cross-asset ratio momentum (context-dependent signals)."""
    votes: list[float] = []
    detail: dict = {}
    for num, den, direction in U.CROSS_ASSET_PAIRS:
        rn, rd = _feat(snap, num, "ret_5d"), _feat(snap, den, "ret_5d")
        if rn is None or rd is None:
            continue
        spread = (rn - rd) * direction
        v = clamp(spread * 4000.0, -100.0, 100.0)
        votes.append(v)
        detail[f"{num}/{den}"] = round(v, 1)
    if not votes:
        return DimensionScore.missing("cross_asset")
    value = clamp(sum(votes) / len(votes), -100.0, 100.0)
    coverage = len(votes) / len(U.CROSS_ASSET_PAIRS)
    return DimensionScore("cross_asset", value, clamp(0.3 + 0.7 * coverage, 0, 1), True,
                          coverage, detail)


# --------------------------------------------------------------------------- 4
def news_sentiment(news_score: float | None, news_confidence: float | None) -> DimensionScore:
    """Financial-news NLP dimension (supplied by the sentiment ensemble)."""
    if news_score is None or news_confidence is None or news_confidence <= 0:
        return DimensionScore.missing("news")
    return DimensionScore("news", clamp(news_score, -100, 100), clamp(news_confidence, 0, 1),
                          True, 1.0)


# --------------------------------------------------------------------------- 5
def volatility_sentiment(snap: MarketSnapshot) -> DimensionScore:
    """Fear gauge: VIX level + term structure (low/backwardated => risk tone)."""
    parts: list[float] = []
    detail: dict = {}
    vix = _feat(snap, "VIX", "price")
    if vix is not None:
        # Map VIX ~12 (calm) -> +80, ~20 -> 0, ~35 (fear) -> -90 (piecewise linear).
        level_score = clamp((20.0 - vix) / 15.0 * 80.0, -100.0, 100.0)
        parts.append(level_score)
        detail["vix"] = vix
    vix3m = _feat(snap, "VIX3M", "price")
    if vix is not None and vix3m and vix3m > 0:
        # Contango (VIX < VIX3M) => calm/risk-on; backwardation => stress.
        ts = (vix3m - vix) / vix3m
        parts.append(clamp(ts * 500.0, -100.0, 100.0))
        detail["term_structure"] = round(ts, 4)
    if not parts:
        return DimensionScore.missing("volatility")
    value = clamp(sum(parts) / len(parts), -100.0, 100.0)
    return DimensionScore("volatility", value, clamp(0.5 + 0.25 * len(parts), 0, 1), True,
                          len(parts) / 2.0, detail)


# --------------------------------------------------------------------------- 6
def fixed_income_sentiment(snap: MarketSnapshot) -> DimensionScore:
    """Credit + rates posture: credit spreads and duration demand."""
    parts: list[float] = []
    detail: dict = {}
    # Credit appetite via HYG vs LQD momentum.
    hyg, lqd = _feat(snap, "HYG", "ret_5d"), _feat(snap, "LQD", "ret_5d")
    if hyg is not None and lqd is not None:
        parts.append(clamp((hyg - lqd) * 5000.0, -100.0, 100.0))
        detail["hyg_lqd"] = hyg - lqd
    # Safe-haven duration bid is risk-off: TLT up => negative.
    tlt = _feat(snap, "TLT", "ret_5d")
    if tlt is not None:
        parts.append(clamp(-tlt * 3000.0, -100.0, 100.0))
        detail["tlt"] = tlt
    if not parts:
        return DimensionScore.missing("fixed_income")
    value = clamp(sum(parts) / len(parts), -100.0, 100.0)
    return DimensionScore("fixed_income", value, clamp(0.4 + 0.3 * len(parts), 0, 1), True,
                          len(parts) / 2.0, detail)


# --------------------------------------------------------------------------- 7
def options_sentiment(snap: MarketSnapshot) -> DimensionScore:
    """Options positioning (put/call, skew). Often unavailable -> missing."""
    pc = _feat(snap, "PCALL", "price")  # put/call ratio if provided by a source
    if pc is None:
        return DimensionScore.missing("options")
    # High put/call (>1) => bearish positioning.
    value = clamp((1.0 - pc) * 150.0, -100.0, 100.0)
    return DimensionScore("options", value, 0.5, True, 1.0, {"put_call": pc})


# --------------------------------------------------------------------------- 8
def global_sentiment(snap: MarketSnapshot) -> DimensionScore:
    """International risk tone via EFA/EEM momentum."""
    votes = [v for s in U.INTL_ETFS if (r := _feat(snap, s, "ret_5d")) is not None
             and (v := clamp(r * 3000.0, -100.0, 100.0)) is not None]
    if not votes:
        return DimensionScore.missing("global_markets")
    value = clamp(sum(votes) / len(votes), -100.0, 100.0)
    coverage = len(votes) / len(U.INTL_ETFS)
    return DimensionScore("global_markets", value, clamp(0.3 + 0.5 * coverage, 0, 1), True,
                          coverage)


def all_dimensions(
    snap: MarketSnapshot,
    *,
    news_score: float | None = None,
    news_confidence: float | None = None,
) -> dict[str, DimensionScore]:
    """Compute all eight dimensions from a snapshot (+ optional news input)."""
    return {
        "technical": technical_sentiment(snap),
        "breadth": breadth_sentiment(snap),
        "cross_asset": cross_asset_sentiment(snap),
        "news": news_sentiment(news_score, news_confidence),
        "volatility": volatility_sentiment(snap),
        "fixed_income": fixed_income_sentiment(snap),
        "options": options_sentiment(snap),
        "global_markets": global_sentiment(snap),
    }
