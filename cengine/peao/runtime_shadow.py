"""PEAO runtime shadow seam (PEAO-M8, directive §11).

Integrates PEAO into the live decision pipeline **default-OFF** and, when enabled, **shadow-only**:
:class:`ShadowQuantityPolicy` wraps the engine's existing ``QuantityPolicy``, returns that
policy's quantity **verbatim** (zero change to order flow), and merely *records* what the
equity-conditioned policy would recommend. A failed shadow computation is swallowed so it can
**never interrupt trading or block a risk-reducing exit** (directive §11).

Live activation is deliberately **not** reachable through an environment variable — only ``off``
and ``shadow`` are env-selectable; ``active`` requires the M7 operator approval path. This keeps
the directive's invariant: new optimization behavior defaults to shadow, per-account.
"""

from __future__ import annotations

import enum
import logging
from typing import Any, Callable, Mapping, Optional

from cengine.peao.policy import EquityConditionedPolicy

LOGGER = logging.getLogger("cengine.peao.runtime_shadow")


class PeaoMode(enum.Enum):
    OFF = "off"
    SHADOW = "shadow"
    # ACTIVE exists in the lifecycle but is NOT env-selectable (M7 operator gate only).


def resolve_peao_mode(env: Mapping[str, str], account_id: str) -> PeaoMode:
    """Resolve the PEAO runtime mode for an account; default OFF, fail-safe.

    Honors a per-account override ``CENGINE_PEAO_MODE_<ACCOUNT>`` over the global
    ``CENGINE_PEAO_MODE``. Only ``shadow`` enables anything; any other value (including
    ``active``) resolves to OFF — live is never turned on by an env var.
    """
    key = f"CENGINE_PEAO_MODE_{account_id.upper()}"
    raw = (env.get(key) or env.get("CENGINE_PEAO_MODE") or "off").strip().lower()
    return PeaoMode.SHADOW if raw == "shadow" else PeaoMode.OFF


class ShadowQuantityPolicy:
    """Wrap a ``QuantityPolicy`` to record PEAO recommendations without altering its output."""

    def __init__(
        self,
        inner: Any,
        peao_policy: EquityConditionedPolicy,
        account_id: str,
        mode: PeaoMode,
        equity_fn: Callable[[], float],
        typical_price_fn: Callable[[Any], float],
        sink: Callable[[dict], None],
    ) -> None:
        self._inner = inner
        self._peao = peao_policy
        self._account_id = account_id
        self._mode = mode
        self._equity_fn = equity_fn
        self._typical_price_fn = typical_price_fn
        self._sink = sink

    def quantity_for(self, candidate: Any):
        # Call the inner policy exactly ONCE (it may carry state, e.g. ATR). In SHADOW mode make
        # a best-effort record, then return the inner quantity verbatim. Any failure in the shadow
        # path is swallowed — trading must never be interrupted by PEAO.
        actual = self._inner.quantity_for(candidate)
        if self._mode is PeaoMode.SHADOW:
            try:
                self._record(candidate, actual)
            except Exception as exc:  # noqa: BLE001 - must never propagate into the engine
                LOGGER.warning("PEAO shadow record failed (ignored): %s", exc)
                try:
                    self._sink({"account_id": self._account_id, "error": str(exc)})
                except Exception:  # noqa: BLE001
                    pass
        return actual

    def _record(self, candidate: Any, actual: Any) -> None:
        equity = float(self._equity_fn())
        price = float(self._typical_price_fn(candidate))
        resolved = self._peao.resolve(equity)
        self._sink(
            {
                "account_id": self._account_id,
                "equity": equity,
                "typical_price": price,
                "actual_quantity": actual if isinstance(actual, int) else None,
                "resolved_max_position_weight": resolved.max_position_weight,
                "resolved_max_concurrent_positions": resolved.max_concurrent_positions,
                "resolved_target_capital_utilization": resolved.target_capital_utilization,
                "recommended_fractional": self._peao.recommends_fractional(equity, price),
                "policy_version": self._peao.version,
                "mode": self._mode.value,
                "note": "shadow-only; engine quantity unchanged; no order placed",
            }
        )
