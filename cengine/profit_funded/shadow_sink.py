"""§3 — production PositionLedger SHADOW seam.

A default-off, exception-isolated projection of CONFIRMED production fills into per-(account,
symbol) profit-funded :class:`PositionLedger`s, fed at the single production fill seam (``trade.py``
after ``PositionBook.apply_accepted_fill``). It is SHADOW-ONLY: it never influences order decisions,
never mutates authoritative broker/PositionBook state, and — belt-and-suspenders — never raises into
the engine. Enabled only when ``CENGINE_PF_SHADOW_LEDGER`` env flag is truthy; else a no-op.

Provenance honesty (§3): a position the shadow never observed being opened (the first fill it sees
for a flat symbol is a SELL — a pre-existing broker holding) cannot have a theoretical average
honestly reconstructed; such a lifecycle is flagged ``provenance_incomplete`` and NOT fabricated.
"""
from __future__ import annotations

import os

from cengine.quantity import Quantity

from .events import Fill
from .ledger import LifecycleClosed, OversellError, PositionLedger

_ENV_FLAG = "CENGINE_PF_SHADOW_LEDGER"


class ShadowLedgerRegistry:
    """Per-(account_key, symbol) campaign ledgers fed from confirmed fills. Account-isolated; rolls
    a fresh campaign when a lifecycle closes; idempotent on fill event-id."""

    def __init__(self) -> None:
        self._ledgers: dict[tuple[str, str], PositionLedger] = {}
        self._seq: dict[tuple[str, str], int] = {}
        self._applied: set[str] = set()
        self._provenance_incomplete: set[tuple[str, str]] = set()

    def record(self, account_key: str, symbol: str, side: str, incremental_quantity: int,
               fill_price_ticks: int | None, event_id: str) -> None:
        if fill_price_ticks is None or incremental_quantity <= 0:
            return
        key = (account_key, symbol)
        if event_id in self._applied:
            return  # idempotent: duplicate/stale re-delivery
        led = self._ledgers.get(key)
        if led is None or led.is_closed:        # campaign closure/reset -> fresh lifecycle
            led = PositionLedger(symbol)
            self._ledgers[key] = led
            self._seq[key] = 0
        if side == "sell" and led.remaining_quantity.units == 0:
            # pre-existing position the shadow never saw opened -> no honest theoretical average
            self._provenance_incomplete.add(key)
            self._applied.add(event_id)
            return
        self._seq[key] += 1
        try:
            led.apply(Fill(event_id, self._seq[key], side,
                           Quantity.from_shares(int(incremental_quantity)), int(fill_price_ticks)))
            self._applied.add(event_id)
        except (OversellError, LifecycleClosed):
            self._provenance_incomplete.add(key)

    def ledger(self, account_key: str, symbol: str) -> PositionLedger | None:
        return self._ledgers.get((account_key, symbol))

    def provenance_incomplete(self, account_key: str, symbol: str) -> bool:
        return (account_key, symbol) in self._provenance_incomplete

    def symbols(self, account_key: str) -> list[str]:
        return sorted(s for (a, s) in self._ledgers if a == account_key)

    def clear(self) -> None:
        self.__init__()


REGISTRY = ShadowLedgerRegistry()


def enabled() -> bool:
    return os.environ.get(_ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def record_shadow_fill(account_key: str, order, acceptance) -> None:
    """Default-off, inert shadow projection of a confirmed economic fill. NEVER raises into the
    engine; NEVER changes trading decisions or authoritative state."""
    if not enabled():
        return
    try:
        raw = getattr(order.side, "value", order.side)
        side = "buy" if str(raw).lower().startswith("b") else "sell"
        event_id = f"{acceptance.client_order_id}:{acceptance.event_ns}"
        REGISTRY.record(account_key, order.symbol, side, acceptance.incremental_quantity,
                        acceptance.fill_price_ticks, event_id)
    except Exception:
        pass  # shadow must be completely inert relative to the engine
