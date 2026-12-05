"""Canonical execution-eligibility contract.

One authoritative place that decides whether an *elective* order may be routed
right now. It is consulted at the single routing convergence point
(``CandidateRouter.route``) so every elective entry path -- primary strategy
routing, regime-intelligence routing and portfolio-optimizer routing -- is held
to the same rule without duplicating session logic per strategy (directive §2).

Design contract
---------------
* **Risk-reducing closes are never gated.** Exit sides always evaluate eligible;
  the independent protective-exit path (which bypasses the router entirely and
  submits straight to the OrderManager) is therefore unaffected (directive §6).
* **Asset-aware, not a single global boolean** (directive §3). Equity eligibility
  is governed by the exchange session (holiday/early-close aware via the injected
  session gate); cryptocurrency is continuously eligible (24/7) unless an injected
  availability function reports a venue/asset restriction. Equity-market closure
  must never block an eligible cryptocurrency order.
* **Interim scope** (directive §5): this enforces ``ordering_enabled`` + session
  eligibility only; it deliberately does NOT enable extended-hours contracts. The
  remaining M10 inputs (order type, TIF, extended-hours eligibility, halt status,
  account permissions, venue availability, data freshness) plug into this same
  interface without new call sites or duplicated gating.

The implementation is intentionally decoupled from the engine/safety classes:
it consumes plain callables, so it is trivially testable and M10-extensible.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional, Protocol


class AssetClass(str, Enum):
    EQUITY = "equity"
    CRYPTO = "crypto"


@dataclass(frozen=True, slots=True)
class EligibilityDecision:
    """Outcome of one eligibility evaluation.

    ``reason`` is an empty string when allowed, otherwise a stable machine-usable
    code (e.g. ``"ordering_disabled"``, ``"equity_session_closed"``) suitable for
    health counters, journaling and dashboards.
    """

    allowed: bool
    reason: str = ""


# Exit / risk-reducing sides that must NEVER be gated. Compared by value so the
# contract does not import the strategy enum (decoupling).
_EXIT_SIDE_VALUES = frozenset({"exit_long", "exit_short"})


def _side_value(side: object) -> str:
    return str(getattr(side, "value", side))


def default_asset_classifier(symbol: str) -> AssetClass:
    """Interim asset classifier: Alpaca crypto pairs carry a ``/`` (``BTC/USD``).

    M10 replaces this with authoritative Alpaca asset metadata (directive §4); the
    interface is unchanged so no call site moves.
    """
    return AssetClass.CRYPTO if "/" in str(symbol) else AssetClass.EQUITY


class ExecutionEligibility(Protocol):
    """The contract every elective order path is held to."""

    def evaluate(self, *, symbol: str, side: object, now_ns: int) -> EligibilityDecision:
        ...


# An elective-entry eligibility check: returns a stable reason code to BLOCK, or an
# empty string to allow. Composed after the base session/ordering gate so the single
# contract grows without new call sites (directive §7). Checks consume plain callables
# so this module stays decoupled from the engine/session/market classes.
EligibilityCheck = Callable[[str, object, int], str]


class SessionAwareEligibility:
    """Asset-aware, session-aware execution-eligibility with composable M10 gates.

    The base gate is unchanged (ordering authorization + asset-aware session; exits
    never gated). ``extra_checks`` are additional elective-entry gates — overnight
    eligibility, order-type/TIF/extended-hours/fractional restrictions, data freshness,
    feed provenance, indicator readiness, liquidity/spread, account overnight risk —
    applied in order to every elective entry (equity AND crypto). They gate BEFORE the
    native C++ RiskEngine, never instead of it, and never affect exits (directive §7).
    """

    def __init__(
        self,
        *,
        ordering_enabled_fn: Callable[[], bool],
        equity_session_open_fn: Callable[[int], bool],
        asset_classifier: Callable[[str], AssetClass] = default_asset_classifier,
        crypto_available_fn: Optional[Callable[[str, int], bool]] = None,
        extra_checks: tuple[EligibilityCheck, ...] = (),
    ) -> None:
        self._ordering_enabled_fn = ordering_enabled_fn
        self._equity_session_open_fn = equity_session_open_fn
        self._asset_classifier = asset_classifier
        self._crypto_available_fn = crypto_available_fn
        self._extra_checks = tuple(extra_checks)

    def _run_extra_checks(self, symbol: str, side: object, now_ns: int) -> EligibilityDecision:
        for check in self._extra_checks:
            reason = check(symbol, side, now_ns)
            if reason:
                return EligibilityDecision(False, reason)
        return EligibilityDecision(True, "")

    def evaluate(self, *, symbol: str, side: object, now_ns: int) -> EligibilityDecision:
        # 1. Risk-reducing closes are never gated (directive §6).
        if _side_value(side) in _EXIT_SIDE_VALUES:
            return EligibilityDecision(True, "")

        # 2. Elective entries require the engine's ordering authorization.
        if not self._ordering_enabled_fn():
            return EligibilityDecision(False, "ordering_disabled")

        # 3. Asset-aware session eligibility.
        asset = self._asset_classifier(symbol)
        if asset is AssetClass.CRYPTO:
            # Continuously eligible unless a venue/asset restriction says otherwise.
            # Equity-market closure never reaches here, so it cannot block crypto.
            if self._crypto_available_fn is not None and not self._crypto_available_fn(
                symbol, now_ns
            ):
                return EligibilityDecision(False, "crypto_unavailable")
            return self._run_extra_checks(symbol, side, now_ns)

        # Equity: base gate is the exchange session. Overnight execution is NOT enabled
        # by the session gate — it is governed by the overnight extra-check (which
        # requires explicit authorization), so BOATS connectivity alone never enables it.
        if not self._equity_session_open_fn(now_ns):
            return EligibilityDecision(False, "equity_session_closed")
        return self._run_extra_checks(symbol, side, now_ns)


# ---------------------------------------------------------------------------
# M10 eligibility check factories (directive §7). Each returns an EligibilityCheck.
# All consume plain predicates/callables so this module imports no engine/session code.
# A check returns "" to allow or a stable snake_case reason code to block.
# ---------------------------------------------------------------------------
def overnight_execution_check(
    *,
    is_overnight_fn: Callable[[int], bool],
    overnight_authorized_fn: Callable[[], bool],
    overnight_asset_eligible_fn: Callable[[str], bool] = lambda symbol: True,
) -> EligibilityCheck:
    """Gate elective entries during the overnight session (directive §6.8/§7).

    Inert outside the overnight window. During overnight, an elective entry is blocked
    unless overnight execution is EXPLICITLY authorized AND the asset is overnight
    eligible. BOATS market-data connectivity never flips ``overnight_authorized_fn``.
    """

    def check(symbol: str, side: object, now_ns: int) -> str:
        if not is_overnight_fn(now_ns):
            return ""
        if not overnight_authorized_fn():
            return "overnight_execution_not_authorized"
        if not overnight_asset_eligible_fn(symbol):
            return "overnight_asset_ineligible"
        return ""

    return check


def data_freshness_check(*, fresh_fn: Callable[[str, int], bool]) -> EligibilityCheck:
    """Block an elective entry when the symbol's market data is stale (directive §7)."""

    def check(symbol: str, side: object, now_ns: int) -> str:
        return "" if fresh_fn(symbol, now_ns) else "stale_market_data"

    return check


def feed_provenance_check(*, provenance_ok_fn: Callable[[str], bool]) -> EligibilityCheck:
    """Block when the symbol's active feed provenance is invalid/unauthorized (§7)."""

    def check(symbol: str, side: object, now_ns: int) -> str:
        return "" if provenance_ok_fn(symbol) else "invalid_feed_provenance"

    return check


def indicator_readiness_check(*, ready_fn: Callable[[str], bool]) -> EligibilityCheck:
    """Block until the symbol's indicators are warmed up for the current feed/session."""

    def check(symbol: str, side: object, now_ns: int) -> str:
        return "" if ready_fn(symbol) else "indicators_not_ready"

    return check


def liquidity_spread_check(
    *, acceptable_fn: Callable[[str], bool]
) -> EligibilityCheck:
    """Block when liquidity/bid-ask spread is outside the acceptable band (§7)."""

    def check(symbol: str, side: object, now_ns: int) -> str:
        return "" if acceptable_fn(symbol) else "liquidity_or_spread_unacceptable"

    return check


def order_constraints_check(
    *, constraint_reason_fn: Callable[[str, object, int], str]
) -> EligibilityCheck:
    """Block on unsupported order-type / TIF / extended-hours / fractional config (§7).

    ``constraint_reason_fn`` returns a stable reason code (e.g. ``"unsupported_order_type"``,
    ``"tif_not_supported"``, ``"extended_hours_required"``, ``"fractional_not_permitted"``)
    or "" when the order configuration is acceptable for the symbol/side/session.
    """

    def check(symbol: str, side: object, now_ns: int) -> str:
        return constraint_reason_fn(symbol, side, now_ns) or ""

    return check


def account_overnight_risk_check(
    *, within_limits_fn: Callable[[str, object], bool]
) -> EligibilityCheck:
    """Block when an elective entry would breach account-specific overnight risk (§7).

    This is an ELIGIBILITY pre-gate for account-specific overnight policy; the native
    C++ RiskEngine remains the authoritative pre-trade risk enforcement afterwards.
    """

    def check(symbol: str, side: object, now_ns: int) -> str:
        return "" if within_limits_fn(symbol, side) else "overnight_risk_limit"

    return check
