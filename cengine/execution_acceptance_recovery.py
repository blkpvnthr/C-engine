"""Crash-recovery reconstruction of economic projections from durable accepted facts
(M11.3-B §6/§7/§12).

After a restart the broker is authoritative for *net* exposure (restored by
``PositionBook.replace_from_broker`` during ``startup_reconcile``). Strategy attribution
and strategy-state inventory are NOT held by the broker and are otherwise lost on a cold
start. This module deterministically rebuilds them from the durable
``execution_acceptances`` facts, **bounded by the broker-authoritative net** — it
re-attributes within the net and never replays fills on top of an already-reconciled
snapshot, honouring the directive's recovery-boundary rule ("Do not replay historical
fills into an already reconciled position snapshot without establishing the correct
recovery boundary" / "Do not fabricate historical strategy ownership").

Contradictions between the durable attribution and the broker net (opposite direction,
or attribution exceeding the net because the position was externally/protectively
reduced) are NOT forced — the affected symbol is quarantined and left unattributed, so
uncertain accounting cannot silently increase exposure.

Consumer recovery classification (directive §12):
  * PositionBook NET            -> broker-authoritative (startup_reconcile); not rebuilt here.
  * PositionBook ATTRIBUTION    -> rebuilt here (bounded by net), projection-tracked.
  * StrategyState inventory     -> rebuilt here, projection-tracked.
  * Native risk / protective    -> derived from the restored PositionBook; auto-correct.
  * Realized P&L / cost basis   -> broker-sourced (live) or offline FIFO; durable price is
                                   recorded, never fabricated here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from cengine.persistence.execution_acceptance_store import (
    PROJECTION_POSITION_BOOK,
    PROJECTION_STRATEGY_STATE,
    DurableExecutionAcceptanceStore,
)


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    """Outcome of a reconstruction pass (for the startup log + evidence)."""

    reattributed_symbols: tuple[str, ...] = ()
    quarantined_symbols: tuple[str, ...] = ()
    strategy_inventories: dict = field(default_factory=dict)  # (strategy, symbol) -> qty
    fills_replayed: int = 0


def _signed(side: str, magnitude: int) -> int:
    return magnitude if str(side).upper().endswith("BUY") else -magnitude


def reconstruct_projections(
    *,
    store: DurableExecutionAcceptanceStore,
    position_book,
    strategy_state,
    now_ns: int,
) -> RecoveryResult:
    """Rebuild strategy attribution + inventory from durable accepted fills, bounded by the
    broker-authoritative net already loaded into ``position_book``. Quarantines any symbol whose
    durable attribution contradicts the net. Idempotent: re-running sets absolute values and marks
    projections, so it never double-applies."""
    fills = store.accepted_fills()

    # Deterministic per-(symbol, strategy) net inventory from the durable fills.
    per_symbol: dict[str, dict[str, int]] = {}
    inventory: dict[tuple[str, str], int] = {}
    for f in fills:
        signed = _signed(f.side, f.incremental_quantity)
        per_symbol.setdefault(f.symbol, {}).setdefault(f.strategy, 0)
        per_symbol[f.symbol][f.strategy] += signed
        key = (f.strategy, f.symbol)
        inventory[key] = inventory.get(key, 0) + signed

    reattributed: list[str] = []
    quarantined: list[str] = []
    for symbol, strat_qty in per_symbol.items():
        cleaned = {s: q for s, q in strat_qty.items() if q != 0}
        # Re-attribute within the broker net; False => contradiction => quarantine, no fabrication.
        if position_book.reattribute_within_net(symbol, cleaned):
            reattributed.append(symbol)
        else:
            quarantined.append(symbol)
            store.quarantine(
                scope=f"symbol:{symbol}",
                reason="durable strategy attribution not contained in broker-reconciled net",
                ts_ns=now_ns)

    # Rebuild strategy-state inventory ONLY for symbols that re-attributed cleanly (absolute set).
    restored_inventory: dict[tuple[str, str], int] = {}
    quarantined_set = set(quarantined)
    for (strategy, symbol), qty in inventory.items():
        if symbol in quarantined_set:
            continue
        strategy_state.restore_inventory(strategy, symbol, qty)
        restored_inventory[(strategy, symbol)] = qty

    # Mark projections applied for every durable fill (idempotent), so incomplete_projections()
    # reports nothing outstanding after a completed recovery.
    for f in fills:
        if f.symbol in quarantined_set:
            continue
        store.mark_projection_applied(
            projection=PROJECTION_POSITION_BOOK, client_order_id=f.client_order_id,
            cumulative_accepted=f.cumulative_accepted, applied_ns=now_ns)
        store.mark_projection_applied(
            projection=PROJECTION_STRATEGY_STATE, client_order_id=f.client_order_id,
            cumulative_accepted=f.cumulative_accepted, applied_ns=now_ns)

    return RecoveryResult(
        reattributed_symbols=tuple(reattributed),
        quarantined_symbols=tuple(quarantined),
        strategy_inventories=restored_inventory,
        fills_replayed=len(fills),
    )
