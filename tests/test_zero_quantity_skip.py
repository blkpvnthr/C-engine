"""Routing robustness: a zero sizing result is a clean skip, not a fatal error.

A quantity provider returning 0 whole shares is a LEGITIMATE "cannot size this candidate now"
outcome — e.g. a small account that cannot afford a single whole share (the whole-share-exclusion
case fractional sizing fixes). It is NOT a configuration error. Treating it as one (raising
``EngineConfigurationError`` from ``_to_order_intent``) crashed candidate routing with a traceback
every bar AND — because the raise propagates out of ``CandidateRouter.route`` — aborted routing of
the OTHER, affordable candidates in the same batch. This regression-guards the fix observed live on
the box: ``EngineConfigurationError: quantity provider returned 0 for apo_mean_reversion/XLU``.

A genuine misconfiguration (None, or a negative size) still raises (fail-closed).
"""
from __future__ import annotations

import pytest

from cengine.execution_policy import ConfiguredExecutionPolicy
from cengine.strategy_state import StrategyStateBook
from cengine.quantity import Quantity
from order_manager import OrderType, TimeInForce
from strategies import SignalSide, StrategyName, TradeCandidate
from trade import CandidateRouter, EngineConfigurationError


class _RouteManager:
    def __init__(self):
        self.intents = []

    async def submit(self, intent):
        self.intents.append(intent)


class _PerSymbolQty:
    """Entry policy returning a configured size per symbol (int, Quantity, or None)."""

    def __init__(self, sizes):
        self._sizes = sizes

    def quantity_for(self, candidate):
        return self._sizes[candidate.symbol]

    def quantity_to_close(self, candidate):
        return self._sizes[candidate.symbol]


def _router(sizes):
    pol = _PerSymbolQty(sizes)
    mgr = _RouteManager()
    router = CandidateRouter(
        order_manager=mgr, entry_quantity_policy=pol, exit_quantity_provider=pol,
        execution_policy=ConfiguredExecutionPolicy(OrderType.MARKET, TimeInForce.DAY),
        strategy_state=StrategyStateBook())
    return router, mgr


def _cand(symbol, side=SignalSide.LONG):
    return TradeCandidate(StrategyName.TURTLE, symbol, side, 1, 4_000_000, "t")


@pytest.mark.asyncio
async def test_zero_whole_share_is_skipped_not_raised():
    router, mgr = _router({"XLU": 0})
    submitted, conflicted = await router.route((_cand("XLU"),))
    assert submitted == 0 and conflicted is False
    assert mgr.intents == []                       # nothing routed, no exception


@pytest.mark.asyncio
async def test_zero_quantity_does_not_abort_other_candidates_in_batch():
    # XLU sizes to 0 (unaffordable), BBB sizes to 5. Before the fix, XLU's raise aborted the whole
    # batch and BBB never routed. Now XLU is skipped and BBB still routes.
    router, mgr = _router({"XLU": 0, "BBB": 5})
    submitted, _ = await router.route((_cand("XLU"), _cand("BBB")))
    assert submitted == 1
    assert [i.symbol for i in mgr.intents] == ["BBB"]
    assert mgr.intents[0].quantity == 5


@pytest.mark.asyncio
async def test_zero_fractional_units_is_skipped():
    router, mgr = _router({"XLU": Quantity.from_units(0)})
    submitted, _ = await router.route((_cand("XLU"),))
    assert submitted == 0 and mgr.intents == []


@pytest.mark.asyncio
async def test_none_quantity_still_raises():
    router, _ = _router({"XLU": None})
    with pytest.raises(EngineConfigurationError):
        await router.route((_cand("XLU"),))


@pytest.mark.asyncio
async def test_negative_quantity_still_raises():
    router, _ = _router({"XLU": -3})
    with pytest.raises(EngineConfigurationError):
        await router.route((_cand("XLU"),))


@pytest.mark.asyncio
async def test_positive_quantity_still_routes():
    router, mgr = _router({"XLU": 4})
    submitted, _ = await router.route((_cand("XLU"),))
    assert submitted == 1 and mgr.intents[0].quantity == 4


# ── sub-$1 notional skip (Alpaca fractional minimum) ────────────────────────
# _cand's reference_price_ticks is 4_000_000 == $400/share, so a fractional size sets the notional.

@pytest.mark.asyncio
async def test_sub_dollar_notional_entry_is_skipped():
    # 0.002 sh x $400 = $0.80 < $1 broker minimum -> skip the entry (would 403 "minimal amount").
    router, mgr = _router({"XLU": Quantity.from_units(2_000_000)})
    submitted, _ = await router.route((_cand("XLU"),))
    assert submitted == 0 and mgr.intents == []


@pytest.mark.asyncio
async def test_at_or_above_min_notional_entry_routes():
    # 0.003 sh x $400 = $1.20 >= $1 -> routes normally.
    router, mgr = _router({"XLU": Quantity.from_units(3_000_000)})
    submitted, _ = await router.route((_cand("XLU"),))
    assert submitted == 1
    assert mgr.intents[0].fractional_quantity == Quantity.from_units(3_000_000)


@pytest.mark.asyncio
async def test_sub_dollar_exit_is_not_gated():
    # An EXIT (closing a small/dust position) must NOT be gated by the $1 minimum — attempt it.
    router, mgr = _router({"XLU": Quantity.from_units(2_000_000)})
    submitted, _ = await router.route((_cand("XLU", side=SignalSide.EXIT_LONG),))
    assert submitted == 1
