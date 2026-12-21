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

A symbol whose durable fills net to zero AND that the broker holds nothing of is NOT a
contradiction — it is a cleanly-closed, flat position (e.g. opened by one strategy and
closed by ``protective_exit``, so the per-strategy nets don't cancel but the total does).
The broker API is authoritative: flat at the broker means flat. Such a symbol is
reconciled to flat (no quarantine, no fabricated inventory), never blocked from trading.
Only a durable net != 0 that the broker does not hold is a genuine vanished-position
discrepancy, and is still quarantined.

Self-healing: a symbol that this pass resolves (cleanly closed/flat, or reattributed within
the broker net) and that a PRIOR pass had durably quarantined has its stale quarantine
released (an auditable appended event), so a once-wrongly-quarantined symbol becomes tradable
again on the next restart instead of staying blocked. Unresolved contradictions are never
released.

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
    cleanly_closed_symbols: tuple[str, ...] = ()  # durable-net-zero AND broker-flat: reconciled flat
    released_quarantines: tuple[str, ...] = ()  # stale quarantines cleared (now flat/consistent)
    strategy_inventories: dict = field(default_factory=dict)  # (strategy, symbol) -> qty
    fills_replayed: int = 0


_QUANTITY_SCALE = 1_000_000_000  # local (avoid cengine/__init__ -> portfolio import cycle)


def _signed(side: str, magnitude: int) -> int:
    return magnitude if str(side).upper().endswith("BUY") else -magnitude


def _whole_toward_zero(nanos: int) -> int:
    return ((nanos > 0) - (nanos < 0)) * (abs(nanos) // _QUANTITY_SCALE)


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

    # Deterministic per-(symbol, strategy) net inventory from the durable fills, in EXACT nano-units
    # (scale 1e9). A pre-increment-10 / whole-share row has incremental_nanos == 0, so fall back to
    # the whole-share incremental * 1e9 (byte-identical for whole shares).
    per_symbol_nanos: dict[str, dict[str, int]] = {}
    inventory_nanos: dict[tuple[str, str], int] = {}
    for f in fills:
        inc_nanos = f.incremental_nanos or (f.incremental_quantity * _QUANTITY_SCALE)
        signed = _signed(f.side, inc_nanos)
        per_symbol_nanos.setdefault(f.symbol, {}).setdefault(f.strategy, 0)
        per_symbol_nanos[f.symbol][f.strategy] += signed
        key = (f.strategy, f.symbol)
        inventory_nanos[key] = inventory_nanos.get(key, 0) + signed

    reattributed: list[str] = []
    quarantined: list[str] = []
    cleanly_closed: list[str] = []
    for symbol, strat_qty_nanos in per_symbol_nanos.items():
        cleaned_nanos = {s: q for s, q in strat_qty_nanos.items() if q != 0}
        # Broker API is authoritative for the net: durable fills net to zero AND the broker holds
        # nothing => cleanly-closed, flat position (e.g. opened by one strategy, closed by
        # protective_exit, so per-strategy nets don't cancel but the total does). Not a
        # contradiction — reconcile to flat: no quarantine, no fabricated inventory. A durable
        # net != 0 that vanished at the broker still falls through to the containment check.
        total_net_nanos = sum(cleaned_nanos.values())
        if total_net_nanos == 0 and position_book.quantity_nanos(symbol) == 0:
            cleanly_closed.append(symbol)
            continue
        # Whole-share floor view (for the legacy positional arg); nanos map is authoritative.
        cleaned_whole = {s: _whole_toward_zero(q) for s, q in cleaned_nanos.items()}
        # Re-attribute within the broker net; False => contradiction => quarantine, no fabrication.
        if position_book.reattribute_within_net(
                symbol, cleaned_whole, strategy_quantities_nanos=cleaned_nanos):
            reattributed.append(symbol)
        else:
            quarantined.append(symbol)
            store.quarantine(
                scope=f"symbol:{symbol}",
                reason="durable strategy attribution not contained in broker-reconciled net",
                ts_ns=now_ns)

    # Self-heal: a symbol that is now cleanly closed (flat) OR reattributes within the broker net is
    # demonstrably consistent with the broker-authoritative snapshot. If a PRIOR (pre-fix) recovery
    # pass durably quarantined it, release that stale quarantine so it is tradable again on restart
    # instead of staying blocked forever. Only resolved symbols are released; a symbol still in
    # `quarantined` (an unresolved contradiction) is never cleared. Release is an auditable appended
    # event, not a destructive delete.
    released: list[str] = []
    for symbol in (*cleanly_closed, *reattributed):
        scope = f"symbol:{symbol}"
        if store.is_quarantined(scope):
            store.release_quarantine(
                scope=scope,
                reason="recovery: symbol flat/consistent with broker net — stale quarantine released",
                ts_ns=now_ns)
            released.append(symbol)

    # Rebuild strategy-state inventory ONLY for symbols that re-attributed cleanly (absolute set).
    # Inventory is whole-share (gating, not economic): the toward-zero floor of the exact nano total
    # (not a sum of per-fill floors), so it matches the broker-reconciled whole-share view.
    restored_inventory: dict[tuple[str, str], int] = {}
    quarantined_set = set(quarantined)
    # Cleanly-closed symbols are flat: their per-strategy nets (e.g. opener +1, protective_exit -1)
    # must NOT be restored — doing so would fabricate inventory, including a short on the closing
    # leg. They carry no inventory; skip them alongside the quarantined ones.
    flat_set = set(cleanly_closed)
    for (strategy, symbol), qty_nanos in inventory_nanos.items():
        if symbol in quarantined_set or symbol in flat_set:
            continue
        qty = _whole_toward_zero(qty_nanos)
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
        cleanly_closed_symbols=tuple(cleanly_closed),
        released_quarantines=tuple(released),
        strategy_inventories=restored_inventory,
        fills_replayed=len(fills),
    )
