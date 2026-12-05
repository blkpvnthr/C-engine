"""Strategy inventory state derived solely from authoritative execution outcomes."""

from __future__ import annotations

from dataclasses import dataclass

from order_manager import TERMINAL_STATUSES, ExecutionUpdate, ManagedOrder, OrderStatus, Side


@dataclass(slots=True)
class StrategyInventory:
    quantity: int = 0
    rejected_orders: int = 0


class StrategyStateBook:
    def __init__(self) -> None:
        self._state: dict[tuple[str, str], StrategyInventory] = {}
        self._pending: dict[tuple[str, str], str] = {}

    def on_order(self, order: ManagedOrder) -> None:
        key = (order.intent.strategy_id, order.intent.symbol)
        if order.status in TERMINAL_STATUSES or order.status is OrderStatus.ERROR:
            if self._pending.get(key) == order.client_order_id:
                self._pending.pop(key, None)
        else:
            existing = self._pending.get(key)
            if existing not in {None, order.client_order_id}:
                raise RuntimeError(f"multiple pending orders for strategy/symbol {key}")
            self._pending[key] = order.client_order_id

    def can_submit(self, strategy_id: str, symbol: str) -> bool:
        return (strategy_id, symbol) not in self._pending

    def reconcile(self, order: ManagedOrder, update: ExecutionUpdate) -> None:
        """Raw per-update path (direct-test / legacy). The engine uses reconcile_accepted with the
        canonical incremental delta (M11.3)."""
        key = (order.intent.strategy_id, order.intent.symbol)
        state = self._state.setdefault(key, StrategyInventory())
        if update.last_fill_quantity:
            direction = 1 if order.intent.side is Side.BUY else -1
            state.quantity += direction * update.last_fill_quantity
        if update.status in {OrderStatus.REJECTED, OrderStatus.RISK_REJECTED}:
            state.rejected_orders += 1

    def reconcile_accepted(self, order: ManagedOrder, incremental_quantity: int) -> None:
        """Apply the canonical incremental economic delta of an accepted fill (M11.3) — not the raw
        provider last-fill — so duplicate/stale updates cannot double-count strategy inventory."""
        if incremental_quantity:
            key = (order.intent.strategy_id, order.intent.symbol)
            state = self._state.setdefault(key, StrategyInventory())
            direction = 1 if order.intent.side is Side.BUY else -1
            state.quantity += direction * incremental_quantity

    def record_rejection(self, order: ManagedOrder) -> None:
        """Count a rejected order (status-only) without any economic effect (M11.3)."""
        key = (order.intent.strategy_id, order.intent.symbol)
        self._state.setdefault(key, StrategyInventory()).rejected_orders += 1

    def restore_inventory(self, strategy_id: str, symbol: str, quantity: int) -> None:
        """Recovery (M11.3-B §7): set a strategy's inventory from durable accepted facts after a
        restart (strategy inventory is otherwise ephemeral and starts empty). Idempotent — it SETS
        the absolute quantity rather than accumulating, so re-running recovery is safe."""
        key = (strategy_id, symbol)
        state = self._state.setdefault(key, StrategyInventory())
        state.quantity = quantity

    def quantity(self, strategy_id: str, symbol: str) -> int:
        return self._state.get((strategy_id, symbol), StrategyInventory()).quantity
