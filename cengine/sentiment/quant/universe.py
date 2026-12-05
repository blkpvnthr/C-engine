"""Market-monitoring universe for quantitative sentiment (M9 §7).

Separates genuine indices from ETF proxies and records provider provenance, per
the milestone's requirement not to conflate the two. Instruments are grouped so
the quant dimensions can request exactly the slice they need (breadth refs,
volatility term structure, cross-asset ratios, sector RS, etc.).
"""

from __future__ import annotations

from dataclasses import dataclass

# --- benchmark / breadth ETFs (tradable proxies) -----------------------------
BENCHMARK_ETFS = ("SPY", "QQQ", "DIA", "IWM", "RSP", "QQQE")
# --- genuine indices (NOT tradable; provider-sourced) ------------------------
INDICES = ("SPX", "NDX", "RUT")
# --- volatility (VIX complex) ------------------------------------------------
VOL_INDICES = ("VIX", "VIX9D", "VIX3M", "VVIX")
# --- fixed income / rates ----------------------------------------------------
RATES_ETFS = ("SGOV", "BIL", "TLT", "GOVT", "IEF", "SHY")
CREDIT_ETFS = ("HYG", "LQD", "BND", "JNK")
# --- commodities -------------------------------------------------------------
COMMODITY_ETFS = ("GLD", "SLV", "USO", "UNG", "DBC", "CPER")
# --- dollar ------------------------------------------------------------------
DOLLAR_ETFS = ("DXY", "UUP")
# --- technology / semis ------------------------------------------------------
TECH_ETFS = ("XLK", "SMH", "SOXX")
# --- GICS sector SPDRs -------------------------------------------------------
SECTOR_ETFS = (
    "XLF", "XLV", "XLP", "XLY", "XLE", "XLI", "XLU", "XLB", "XLRE", "XLC",
)
# --- international -----------------------------------------------------------
INTL_ETFS = ("EFA", "EEM")
# --- crypto ------------------------------------------------------------------
CRYPTO = ("BTC/USD", "ETH/USD")
# --- breadth references (where available) ------------------------------------
BREADTH_REFS = ("TRIN", "ADSPD")  # advance/decline, provider-dependent


@dataclass(frozen=True)
class Instrument:
    symbol: str
    group: str
    is_index: bool  # True = genuine index (not a tradable ETF)
    provider: str = "alpaca"  # provenance; indices typically come from elsewhere


def _mk(symbols: tuple[str, ...], group: str, *, is_index: bool, provider: str) -> list[Instrument]:
    return [Instrument(s, group, is_index, provider) for s in symbols]


def monitoring_universe() -> tuple[Instrument, ...]:
    """Full monitoring universe with group + index/ETF + provider provenance."""
    out: list[Instrument] = []
    out += _mk(BENCHMARK_ETFS, "benchmark", is_index=False, provider="alpaca")
    out += _mk(INDICES, "index", is_index=True, provider="external")
    out += _mk(VOL_INDICES, "volatility", is_index=True, provider="external")
    out += _mk(RATES_ETFS, "rates", is_index=False, provider="alpaca")
    out += _mk(CREDIT_ETFS, "credit", is_index=False, provider="alpaca")
    out += _mk(COMMODITY_ETFS, "commodity", is_index=False, provider="alpaca")
    out += _mk(DOLLAR_ETFS, "dollar", is_index=False, provider="alpaca")
    out += _mk(TECH_ETFS, "tech", is_index=False, provider="alpaca")
    out += _mk(SECTOR_ETFS, "sector", is_index=False, provider="alpaca")
    out += _mk(INTL_ETFS, "international", is_index=False, provider="alpaca")
    out += _mk(CRYPTO, "crypto", is_index=False, provider="alpaca")
    out += _mk(BREADTH_REFS, "breadth", is_index=True, provider="external")
    return tuple(out)


def tradable_symbols() -> tuple[str, ...]:
    """Symbols that can be subscribed on Alpaca equity feeds (ETFs + crypto)."""
    return tuple(i.symbol for i in monitoring_universe() if not i.is_index)


def group_symbols(group: str) -> tuple[str, ...]:
    return tuple(i.symbol for i in monitoring_universe() if i.group == group)


# Cross-asset ratio pairs (M9 §7). Context-dependent probabilistic signals,
# NOT unconditional rules. (numerator, denominator, risk_on_direction).
CROSS_ASSET_PAIRS: tuple[tuple[str, str, int], ...] = (
    ("QQQ", "SPY", +1),   # tech leadership -> risk-on
    ("IWM", "SPY", +1),   # small-cap leadership -> risk-on
    ("RSP", "SPY", +1),   # equal-weight breadth -> risk-on when rising
    ("HYG", "LQD", +1),   # credit risk appetite -> risk-on
    ("HYG", "IEF", +1),   # high-yield vs duration -> risk-on
    ("XLY", "XLP", +1),   # discretionary vs staples -> risk-on
    ("XLK", "XLU", +1),   # tech vs utilities -> risk-on
    ("GLD", "SPY", -1),   # gold leadership -> risk-off
    ("TLT", "SGOV", -1),  # duration bid -> risk-off
    ("VIX", "VIX3M", -1), # vol term-structure backwardation -> risk-off
)
