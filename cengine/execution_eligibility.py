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


class SessionAwareEligibility:
    """Interim asset-aware, session-aware execution-eligibility implementation."""

    def __init__(
        self,
        *,
        ordering_enabled_fn: Callable[[], bool],
        equity_session_open_fn: Callable[[int], bool],
        asset_classifier: Callable[[str], AssetClass] = default_asset_classifier,
        crypto_available_fn: Optional[Callable[[str, int], bool]] = None,
    ) -> None:
        self._ordering_enabled_fn = ordering_enabled_fn
        self._equity_session_open_fn = equity_session_open_fn
        self._asset_classifier = asset_classifier
        self._crypto_available_fn = crypto_available_fn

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
            return EligibilityDecision(True, "")

        # Equity: interim gating is the exchange session only (no extended-hours
        # contracts enabled; that is an explicit M10 increment, directive §4/§5).
        if not self._equity_session_open_fn(now_ns):
            return EligibilityDecision(False, "equity_session_closed")
        return EligibilityDecision(True, "")
