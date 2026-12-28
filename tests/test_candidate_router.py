import pytest

from cengine.execution_policy import ConfiguredExecutionPolicy
from cengine.strategy_state import StrategyStateBook
from order_manager import OrderType, TimeInForce
from strategies import SignalSide, StrategyName, TradeCandidate
from trade import CandidateRouter


class Manager:
    def __init__(self):
        self.intents = []

    async def submit(self, intent):
        self.intents.append(intent)


class EntryQuantity:
    def quantity_for(self, candidate):
        return 5


class ExitQuantity:
    def quantity_to_close(self, candidate):
        return 3


def candidate(side, symbol="AAPL"):
    return TradeCandidate(StrategyName.TURTLE, symbol, side, 1, 100, "test")


@pytest.mark.asyncio
async def test_exit_wins_over_opposed_entry_signal():
    manager = Manager()
    router = CandidateRouter(
        order_manager=manager,
        entry_quantity_policy=EntryQuantity(),
        exit_quantity_provider=ExitQuantity(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook(),
    )
    submitted, conflicted = await router.route(
        (candidate(SignalSide.EXIT_LONG), candidate(SignalSide.LONG))
    )
    assert submitted == 1
    assert not conflicted
    assert manager.intents[0].quantity == 3
    assert manager.intents[0].side.value == "sell"


@pytest.mark.asyncio
async def test_long_only_blocks_short_entries():
    manager = Manager()
    router = CandidateRouter(
        order_manager=manager, entry_quantity_policy=EntryQuantity(),
        exit_quantity_provider=ExitQuantity(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook(), long_only=True)
    submitted, conflicted = await router.route((candidate(SignalSide.SHORT, "XLE"),))
    assert submitted == 0 and not conflicted
    assert manager.intents == []  # no short opened


@pytest.mark.asyncio
async def test_long_only_still_allows_long_entries():
    manager = Manager()
    router = CandidateRouter(
        order_manager=manager, entry_quantity_policy=EntryQuantity(),
        exit_quantity_provider=ExitQuantity(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook(), long_only=True)
    submitted, _ = await router.route((candidate(SignalSide.LONG, "XLK"),))
    assert submitted == 1
    assert manager.intents[0].side.value == "buy"


@pytest.mark.asyncio
async def test_long_only_still_allows_covering_an_existing_short():
    # EXIT_SHORT = buy to cover. Long-only must NEVER block flattening an existing short.
    manager = Manager()
    router = CandidateRouter(
        order_manager=manager, entry_quantity_policy=EntryQuantity(),
        exit_quantity_provider=ExitQuantity(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook(), long_only=True)
    submitted, _ = await router.route((candidate(SignalSide.EXIT_SHORT, "XLF"),))
    assert submitted == 1
    assert manager.intents[0].side.value == "buy"  # cover


@pytest.mark.asyncio
async def test_long_only_is_the_default_shorts_blocked_without_opt_in():
    # The engine must NEVER trade short: long-only is the DEFAULT (no flag needed). A router
    # constructed without any long_only argument drops SHORT entries.
    manager = Manager()
    router = CandidateRouter(
        order_manager=manager, entry_quantity_policy=EntryQuantity(),
        exit_quantity_provider=ExitQuantity(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook())
    submitted, conflicted = await router.route((candidate(SignalSide.SHORT, "XLE"),))
    assert submitted == 0 and not conflicted
    assert manager.intents == []  # no short opened by default


@pytest.mark.asyncio
async def test_explicit_opt_out_allows_shorts_for_analysis_only():
    # The capability is not removed from the codebase: a non-production harness may explicitly pass
    # long_only=False to study short behavior. No engine/production path ever does this.
    manager = Manager()
    router = CandidateRouter(
        order_manager=manager, entry_quantity_policy=EntryQuantity(),
        exit_quantity_provider=ExitQuantity(),
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook(), long_only=False)
    submitted, _ = await router.route((candidate(SignalSide.SHORT, "XLE"),))
    assert submitted == 1
    assert manager.intents[0].side.value == "sell"
