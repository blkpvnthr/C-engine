"""Canonical execution acceptance contract (M11.3).

ONE authoritative place that validates + classifies every execution update before any economic state
changes, so duplicate / stale / status-only / rejected updates cannot modify positions, strategy
ownership, native risk, protective state, P&L, metrics or analytical records. It REUSES the existing
canonical cumulative-fill authority in ``order_manager.OrderManager.reconcile`` (which already
computes the incremental ``fill_delta`` from cumulative quantities and rejects regressions /
out-of-order events) rather than a competing pipeline — the acceptance is derived from the accepted
cumulative BEFORE vs AFTER reconciliation. It adds: a typed outcome, the canonical incremental
economic delta, account-scoped identity, and an idempotent ledger + recovery watermark so a replayed
update is never economically applied twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class ExecutionOutcome(str, Enum):
    ACCEPTED_FILL = "accepted_fill"            # a new economic fill (incremental_quantity > 0)
    ACCEPTED_STATUS_ONLY = "accepted_status_only"  # valid lifecycle advance, no economic fill
    DUPLICATE = "duplicate"                    # already-accepted cumulative; no economic effect
    STALE = "stale"                            # superseded (older sequence/regression); no effect
    REJECTED = "rejected"                      # malformed/invalid/unsafe; structured reason


@dataclass(frozen=True, slots=True)
class ExecutionAcceptance:
    """Typed result of classifying one execution update. The economic delta is authoritative and
    account/order/execution-scoped; downstream consumers apply ONLY ``incremental_quantity`` on an
    ACCEPTED_FILL (signed by ``side``), never the raw provider last-fill."""

    outcome: ExecutionOutcome
    account_key: str
    client_order_id: str
    venue_order_id: str
    symbol: str
    strategy_id: str
    side: str
    incremental_quantity: int          # authoritative magnitude of the NEW economic fill (>= 0)
    cumulative_accepted: int           # accepted cumulative filled quantity after this update
    fill_price_ticks: Optional[int]
    event_ns: int
    venue_sequence: Optional[int]
    # Authoritative cumulative average execution price (ticks) after this update, as computed
    # by the OrderManager cumulative-fill authority. Carried so durable accounting records the
    # provider's cost basis directly (M11.3-B §8) rather than fabricating it downstream.
    cumulative_avg_price_ticks: Optional[int] = None
    reason: str = ""
    # Exact fixed-point economic delta (nano-units). For a fractional order this is authoritative
    # (the whole incremental_quantity may be 0 for a sub-share fill); for a whole-share order it
    # equals incremental_quantity*1e9. M11.4.
    incremental_nanos: int = 0
    cumulative_accepted_nanos: int = 0

    @property
    def is_economic_fill(self) -> bool:
        return self.outcome is ExecutionOutcome.ACCEPTED_FILL and (
            self.incremental_quantity > 0 or self.incremental_nanos > 0)

    def signed_incremental(self, buy_side_value: str) -> int:
        inc = self.incremental_quantity
        return inc if self.side == buy_side_value else -inc

    def as_record(self) -> dict:
        """Account-/order-/execution-scoped provenance for the audit journal + durable watermark."""
        return {
            "outcome": self.outcome.value,
            "account_key": self.account_key,
            "client_order_id": self.client_order_id,
            "venue_order_id": self.venue_order_id,
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "side": self.side,
            "incremental_quantity": self.incremental_quantity,
            "cumulative_accepted": self.cumulative_accepted,
            "fill_price_ticks": self.fill_price_ticks,
            "cumulative_avg_price_ticks": self.cumulative_avg_price_ticks,
            "event_ns": self.event_ns,
            "venue_sequence": self.venue_sequence,
            "reason": self.reason,
        }


class ExecutionAcceptanceLedger:
    """Account-scoped idempotency + recovery watermark for accepted executions.

    Keyed by (account_key, client_order_id) so identical client/strategy/venue identifiers in
    DIFFERENT accounts (e.g. PAPER vs LIVE) never collide. ``register`` records the accepted
    cumulative + a monotonic recovery watermark per account; ``already_applied`` lets a replay after
    restart skip an economic effect already durably applied. The authoritative cumulative-fill
    arithmetic itself lives in OrderManager (reused, not duplicated).

    With an optional durable ``store`` (a single-account
    :class:`cengine.persistence.execution_acceptance_store.DurableExecutionAcceptanceStore`) the
    in-memory maps become a write-through cache over the per-account DuckDB: ``register`` persists
    each accepted economic fill (and quarantine) BEFORE the engine applies downstream projections,
    and the cache is rehydrated from the store on construction so idempotency + quarantine survive a
    restart. With ``store=None`` the behaviour is exactly the in-memory ledger (unchanged)."""

    def __init__(self, store=None) -> None:
        self._accepted_cumulative: dict[tuple[str, str], int] = {}
        self._watermark: dict[str, int] = {}
        self._quarantined: dict[tuple[str, str], str] = {}
        self._store = store
        if store is not None:
            self._rehydrate_from_store()

    def _rehydrate_from_store(self) -> None:
        """Load durable accepted cumulative + quarantine into the in-memory cache (restart)."""
        account_key = self._store.account_key
        for fill in self._store.accepted_fills():
            key = (account_key, fill.client_order_id)
            if fill.cumulative_accepted > self._accepted_cumulative.get(key, 0):
                self._accepted_cumulative[key] = fill.cumulative_accepted
            if fill.venue_sequence is not None:
                self._watermark[account_key] = max(
                    self._watermark.get(account_key, 0), fill.venue_sequence)
        for scope in self._store.quarantined_scopes():
            # Order-scoped quarantine ('order:<coid>') maps back onto the (account, coid) key.
            if scope.startswith("order:"):
                self._quarantined[(account_key, scope.split(":", 1)[1])] = "quarantined"

    def already_applied(self, account_key: str, client_order_id: str, cumulative: int) -> bool:
        """True iff this (account, order) has already economically accepted >= ``cumulative`` — so a
        duplicate/replayed update must NOT be applied again (idempotent recovery)."""
        prior = self._accepted_cumulative.get((account_key, client_order_id))
        return prior is not None and prior >= cumulative

    def register(self, acceptance: ExecutionAcceptance) -> None:
        key = (acceptance.account_key, acceptance.client_order_id)
        if acceptance.outcome is ExecutionOutcome.REJECTED:
            self._quarantined[key] = acceptance.reason
            self._persist_quarantine(acceptance)
            return
        prior = self._accepted_cumulative.get(key, 0)
        if acceptance.cumulative_accepted > prior:
            self._accepted_cumulative[key] = acceptance.cumulative_accepted
        if acceptance.venue_sequence is not None:
            self._watermark[acceptance.account_key] = max(
                self._watermark.get(acceptance.account_key, 0), acceptance.venue_sequence)
        self._persist_accepted(acceptance)

    def _persist_accepted(self, acceptance: ExecutionAcceptance) -> None:
        """Durably record an accepted ECONOMIC fill before downstream projection (idempotent)."""
        if self._store is None or not acceptance.is_economic_fill:
            return
        self._store.record_accepted_fill(
            client_order_id=acceptance.client_order_id,
            cumulative_accepted=acceptance.cumulative_accepted,
            incremental_quantity=acceptance.incremental_quantity,
            venue_order_id=acceptance.venue_order_id,
            symbol=acceptance.symbol,
            strategy=acceptance.strategy_id,
            side=acceptance.side,
            outcome=acceptance.outcome.value,
            fill_price_ticks=acceptance.fill_price_ticks,
            cumulative_avg_price_ticks=acceptance.cumulative_avg_price_ticks,
            event_ns=acceptance.event_ns,
            ingest_ns=acceptance.event_ns,
            venue_sequence=acceptance.venue_sequence,
            seq_scope="order",
            cumulative_accepted_nanos=acceptance.cumulative_accepted_nanos,
            incremental_nanos=acceptance.incremental_nanos,
        )

    def _persist_quarantine(self, acceptance: ExecutionAcceptance) -> None:
        if self._store is None:
            return
        self._store.quarantine(
            scope=f"order:{acceptance.client_order_id}",
            reason=acceptance.reason or "rejected", ts_ns=acceptance.event_ns)

    def accepted_cumulative(self, account_key: str, client_order_id: str) -> int:
        return self._accepted_cumulative.get((account_key, client_order_id), 0)

    def watermark(self, account_key: str) -> int:
        return self._watermark.get(account_key, 0)

    def is_quarantined(self, account_key: str, client_order_id: str) -> bool:
        return (account_key, client_order_id) in self._quarantined


_QUANTITY_SCALE = 1_000_000_000


def classify_acceptance(
    *,
    account_key: str,
    update,
    prior_cumulative: int,
    order_after,
    prior_status,
    error: Optional[Exception] = None,
    prior_cumulative_nanos: int = 0,
) -> ExecutionAcceptance:
    """Derive the typed acceptance from an update + the order's accepted cumulative BEFORE vs the
    reconciled order AFTER (or a ReconciliationError). This is the single authoritative classifier;
    it never infers an economic fill from status alone — only from a cumulative increase."""
    coid = update.client_order_id
    void = update.venue_order_id
    if error is not None:
        return ExecutionAcceptance(
            ExecutionOutcome.REJECTED, account_key, coid, void, "", "", "",
            0, prior_cumulative, update.last_fill_price_ticks, update.event_ns,
            update.venue_sequence, reason=str(error))

    symbol = order_after.intent.symbol
    strategy_id = order_after.intent.strategy_id
    side = order_after.intent.side.value
    cumulative = order_after.cumulative_filled_quantity
    incremental = cumulative - prior_cumulative
    # Exact nano-unit economic delta — AUTHORITATIVE for the accepted/duplicate/stale decision so a
    # sub-share fractional fill (whole incremental 0) is not silently dropped. A fractional order
    # tracks non-zero cumulative_filled_nanos; a whole-share order (or a test stub) does not, so
    # both the cumulative and the prior are derived as *1e9 and classification is byte-identical.
    cum_nanos = getattr(order_after, "cumulative_filled_nanos", 0) or 0
    if cum_nanos:
        cumulative_nanos = cum_nanos
        prior_nanos = prior_cumulative_nanos
    else:
        cumulative_nanos = cumulative * _QUANTITY_SCALE
        prior_nanos = prior_cumulative * _QUANTITY_SCALE
    incremental_nanos = cumulative_nanos - prior_nanos
    if incremental_nanos > 0:
        outcome = ExecutionOutcome.ACCEPTED_FILL
    elif incremental_nanos < 0:                 # defensive: OrderManager rejects regressions first
        outcome = ExecutionOutcome.STALE
        incremental = 0
        incremental_nanos = 0
    elif prior_status is not None and order_after.status is not prior_status:
        outcome = ExecutionOutcome.ACCEPTED_STATUS_ONLY
    elif update.venue_sequence is not None and (update.last_fill_quantity > 0
                                                or (update.last_fill_nanos or 0) > 0):
        # Same cumulative + a repeated priced last-fill -> a duplicate delivery of a prior fill.
        outcome = ExecutionOutcome.DUPLICATE
    else:
        outcome = ExecutionOutcome.ACCEPTED_STATUS_ONLY
    # Authoritative cumulative average execution price from the OrderManager cumulative-fill
    # authority (not re-derived here) so durable accounting records the provider's cost basis.
    cumulative_avg = getattr(order_after, "average_fill_price_ticks", None)
    return ExecutionAcceptance(
        outcome, account_key, coid, void, symbol, strategy_id, side,
        max(0, incremental), cumulative, update.last_fill_price_ticks, update.event_ns,
        update.venue_sequence, cumulative_avg_price_ticks=cumulative_avg, reason="",
        incremental_nanos=max(0, incremental_nanos), cumulative_accepted_nanos=cumulative_nanos)
