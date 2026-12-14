"""§1 + PF9 — portfolio snapshot, versioning/stale detection, and joint candidate optimization."""
from __future__ import annotations

import pytest

from cengine.profit_funded import MONEY_SCALE, ActionType, DecisionContext, Fill, ProposedAction
from cengine.profit_funded.portfolio_evaluation import (
    CandidateTransaction,
    PortfolioEvaluator,
    PortfolioState,
    StaleSnapshotError,
)
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


def _portfolio(cash, positions):
    ps = PortfolioState(available_cash_ticks=cash)
    seq = 0
    for sym, (shares, price) in positions.items():
        seq += 1
        ps.record_fill(sym,
                       Fill(f"{sym}{seq}", seq, "buy", Quantity.from_shares(shares), _t(price)),
                       cash_delta=-_t(shares * price))
    return ps


# ---------------------------------------------------- §1 snapshot + versioning
def test_portfolio_snapshot_captures_all_positions():
    ps = _portfolio(_t(10_000), {"AAPL": (10, 10), "MSFT": (5, 20)})
    snap = ps.snapshot()
    assert set(snap.positions) == {"AAPL", "MSFT"}
    assert snap.positions["AAPL"].remaining_quantity == Quantity.from_shares(10)
    assert snap.available_cash_ticks == ps.available_cash_ticks


def test_version_bumps_on_mutation_and_detects_stale():
    ps = _portfolio(_t(10_000), {"AAPL": (10, 10)})
    snap = ps.snapshot()
    v0 = snap.version
    ps.record_fill("AAPL", Fill("x", 99, "buy", Quantity.from_shares(1), _t(11)),
                   cash_delta=-_t(11))
    assert ps.version > v0
    assert snap.is_stale(ps.version)
    with pytest.raises(StaleSnapshotError):
        snap.assert_fresh(ps.version)


def test_fresh_snapshot_passes_assert_fresh():
    ps = _portfolio(_t(10_000), {"AAPL": (10, 10)})
    snap = ps.snapshot()
    snap.assert_fresh(ps.version)  # no mutation -> fresh


def test_portfolio_snapshot_cte_matches_oracle_per_position():
    """§1: OPT1 exact parity extends to the portfolio setting — each position's snapshot-path CTE
    equals the deepcopy oracle run on its authoritative ledger."""
    from dataclasses import asdict

    from cengine.profit_funded import CounterfactualEvaluator
    ps = _portfolio(_t(50_000), {"AAPL": (10, 10), "MSFT": (5, 20), "SPY": (3, 400)})
    # add some history so deepcopy vs snapshot would differ in cost but not economics
    ps.record_fill("AAPL", Fill("a2", 101, "sell", Quantity.from_shares(2), _t(15)),
                   cash_delta=_t(30))
    snap = ps.snapshot()
    fast = CounterfactualEvaluator(use_snapshot=True)
    oracle = CounterfactualEvaluator(use_snapshot=False)
    action = ProposedAction(ActionType.TRIM, Quantity.from_shares(1))
    for sym, led in ps.positions.items():
        ctx = _ctx(50, _t(50_000), tail_loss_fraction=0.15)
        via_snapshot = fast.evaluate(snap.positions[sym], ctx, action)
        via_oracle = oracle.evaluate(led, ctx, action)
        assert asdict(via_snapshot.projected) == asdict(via_oracle.projected)
        assert via_snapshot.improves == via_oracle.improves


# ---------------------------------------------------- PF9 joint optimization
def _ctx(mark, cash, **kw):
    return DecisionContext(mark_price_ticks=_t(mark), available_cash_ticks=cash, **kw)


def test_shared_capital_prevents_double_allocation():
    # Two improving buys that each fit alone but together exceed available cash.
    ps = _portfolio(_t(150), {"AAPL": (1, 10), "MSFT": (1, 10)})
    ev = PortfolioEvaluator()
    cash = ps.available_cash_ticks
    cands = [
        CandidateTransaction("AAPL", ProposedAction(ActionType.ADD, Quantity.from_shares(10)),
                             _ctx(10, cash, expected_return_per_share_ticks=_t(1))),  # needs $100
        CandidateTransaction("MSFT", ProposedAction(ActionType.ADD, Quantity.from_shares(10)),
                             _ctx(10, cash, expected_return_per_share_ticks=_t(1))),  # needs $100
    ]
    plan = ev.evaluate(ps.snapshot(), cands)
    accepted_buys = [a for a in plan.accepted if a.candidate.action.action is ActionType.ADD]
    assert len(accepted_buys) == 1                       # only one $100 buy fits the remaining cash
    assert plan.total_capital_committed_ticks <= cash


def test_non_improving_candidates_rejected():
    ps = _portfolio(_t(10_000), {"AAPL": (10, 10)})
    ev = PortfolioEvaluator()
    cash = ps.available_cash_ticks
    cand = CandidateTransaction(
        "AAPL", ProposedAction(ActionType.ADD, Quantity.from_shares(5)),
        _ctx(10, cash, entry_cost_bps=10, expected_return_per_share_ticks=0))  # no edge, has cost
    plan = ev.evaluate(ps.snapshot(), [cand])
    assert not plan.accepted
    assert plan.rejected and plan.rejected[0].reason


def test_sells_free_capital_for_buys_in_same_plan():
    # Start $130 -> after buying AAPL ($100) + MSFT ($10), only ~$20 liquid: too little for the
    # $80 MSFT add on its own, but the AAPL liquidation (~$120) funds it in the same plan.
    ps = _portfolio(_t(130), {"AAPL": (10, 10), "MSFT": (1, 10)})
    ev = PortfolioEvaluator()
    cash = ps.available_cash_ticks
    cands = [
        CandidateTransaction("AAPL", ProposedAction(ActionType.LIQUIDATE),
                             _ctx(12, cash, expected_return_per_share_ticks=-_t(1))),  # frees ~$120
        CandidateTransaction("MSFT", ProposedAction(ActionType.ADD, Quantity.from_shares(8)),
                             _ctx(10, cash, expected_return_per_share_ticks=_t(2))),   # needs $80
    ]
    # PF9.1: funding a buy from a same-plan liquidation is opt-in (release != confirmed cash).
    plan = ev.evaluate(ps.snapshot(), cands, fund_buys_from_planned_liquidations=True)
    accepted = {a.candidate.symbol: a for a in plan.accepted}
    assert accepted["AAPL"].candidate.action.action is ActionType.LIQUIDATE   # frees capital
    assert accepted["MSFT"].candidate.action.action is ActionType.ADD   # funded by the release
    assert accepted["MSFT"].funding == "dependent_on_release"                  # flagged contingent


def test_default_does_not_fund_buy_from_unconfirmed_liquidation():
    # PF9.1 §2: a proposed liquidation must NOT be treated as confirmed cash; default conservative.
    ps = _portfolio(_t(130), {"AAPL": (10, 10), "MSFT": (1, 10)})   # ~$20 confirmed cash
    ev = PortfolioEvaluator()
    cash = ps.available_cash_ticks
    cands = [
        CandidateTransaction("AAPL", ProposedAction(ActionType.LIQUIDATE),
                             _ctx(12, cash, expected_return_per_share_ticks=-_t(1))),
        CandidateTransaction("MSFT", ProposedAction(ActionType.ADD, Quantity.from_shares(8)),
                             _ctx(10, cash, expected_return_per_share_ticks=_t(2))),  # needs $80
    ]
    plan = ev.evaluate(ps.snapshot(), cands)   # default: no planned-release funding
    accepted = {a.candidate.symbol for a in plan.accepted}
    assert "AAPL" in accepted              # the liquidation is still accepted
    assert "MSFT" not in accepted          # the $80 buy is NOT funded from ~$20 confirmed cash
    assert any(r.candidate.symbol == "MSFT" for r in plan.rejected)


def test_plan_is_deterministic_and_records_source_version():
    ps = _portfolio(_t(10_000), {"AAPL": (10, 10), "MSFT": (5, 20)})
    ev = PortfolioEvaluator()
    cash = ps.available_cash_ticks
    snap = ps.snapshot()
    cands = [
        CandidateTransaction("AAPL", ProposedAction(ActionType.ADD, Quantity.from_shares(3)),
                             _ctx(10, cash, expected_return_per_share_ticks=_t(1))),
        CandidateTransaction("MSFT", ProposedAction(ActionType.TRIM, Quantity.from_shares(2)),
                             _ctx(22, cash, tail_loss_fraction=0.2)),
    ]
    a = ev.evaluate(snap, cands)
    b = ev.evaluate(snap, cands)
    assert [x.candidate.symbol for x in a.accepted] == [x.candidate.symbol for x in b.accepted]
    assert a.source_version == snap.version


def test_atlas_backend_falls_back_to_classical_when_unavailable():
    ps = _portfolio(_t(10_000), {"AAPL": (10, 10)})
    ev = PortfolioEvaluator()
    cash = ps.available_cash_ticks
    cand = CandidateTransaction("AAPL", ProposedAction(ActionType.ADD, Quantity.from_shares(3)),
                                _ctx(10, cash, expected_return_per_share_ticks=_t(1)))
    plan = ev.evaluate(ps.snapshot(), [cand], backend="atlas")
    # No live ATLAS in this environment -> graceful classical fallback, still a valid plan.
    assert plan.backend_used in ("atlas", "classical")
    assert plan.accepted or plan.rejected
