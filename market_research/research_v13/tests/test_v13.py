"""V13 integrity tests: causality (no look-ahead), panel alignment, backtest cost/lag semantics, and the
falsification gate logic. These guard the scientific claims, not just the arithmetic."""
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import panel as P
import strategies as S
import backtest as BT
import falsify as F


class SyntheticPanel:
    """Small deterministic panel for semantics tests (no network)."""
    def __init__(self, D=300, N=4, seed=0):
        import pandas as pd
        rng = np.random.default_rng(seed)
        dates = pd.bdate_range("2020-01-01", periods=D)
        steps = rng.normal(0.0004, 0.01, (D, N))
        close = 100 * np.cumprod(1 + steps, axis=0)
        self.dates = dates
        self.symbols = [f"S{i}" for i in range(N)]
        self.close = close
        self.open = close * (1 + rng.normal(0, 0.001, (D, N)))
        self.high = close * 1.01; self.low = close * 0.99
        self.volume = np.full((D, N), 1e6)
        self.elig = np.ones((D, N), bool)
    rets = property(lambda self: P.Panel.rets.fget(self))
    idx = lambda self, lo, hi: np.arange(len(self.dates))


class TestPanelCausality(unittest.TestCase):
    def test_rets_first_day_nan(self):
        sp = SyntheticPanel()
        r = sp.rets
        self.assertTrue(np.isnan(r[0]).all(), "day-0 return must be NaN (no prior close)")

    def test_rets_match_close(self):
        sp = SyntheticPanel()
        r = sp.rets
        expect = sp.close[5, 1] / sp.close[4, 1] - 1
        self.assertAlmostEqual(r[5, 1], expect, places=12)

    def test_splits_chronological_nonoverlap(self):
        import pandas as pd
        tr, va, ev = P.SPLITS["train"], P.SPLITS["validation"], P.SPLITS["evaluation"]
        self.assertLess(pd.Timestamp(tr[1]), pd.Timestamp(va[0]))
        self.assertLess(pd.Timestamp(va[1]), pd.Timestamp(ev[0]))


class TestBacktestSemantics(unittest.TestCase):
    def test_one_day_implementation_lag(self):
        """A target set at close of day t must earn its first return on t+1, never on t."""
        sp = SyntheticPanel()
        D, N = sp.close.shape
        tgt = np.full((D, N), np.nan)
        t0 = 10
        row = np.zeros(N); row[0] = 1.0; tgt[t0] = row
        res = BT.simulate(sp, tgt, cost_bps_per_side=0.0)
        self.assertEqual(res["gross"][t0], 0.0, "no return on the decision day itself")
        self.assertAlmostEqual(res["gross"][t0 + 1], sp.rets[t0 + 1, 0], places=12)

    def test_cost_monotonic(self):
        sp = SyntheticPanel()
        D, N = sp.close.shape
        tgt = np.full((D, N), np.nan)
        for d in range(5, D, 5):      # frequent rebalancing => turnover
            row = np.zeros(N); row[d % N] = 1.0; tgt[d] = row
        lo = BT.metrics(BT.simulate(sp, tgt, cost_bps_per_side=1.0)["net"])["total_return"]
        hi = BT.metrics(BT.simulate(sp, tgt, cost_bps_per_side=50.0)["net"])["total_return"]
        self.assertGreater(lo, hi, "higher cost must reduce net return")

    def test_long_only_leverage_cap(self):
        sp = SyntheticPanel()
        D, N = sp.close.shape
        tgt = np.full((D, N), np.nan)
        tgt[10] = np.ones(N)          # sums to N (>1) -> must be capped to <=100% invested
        res = BT.simulate(sp, tgt, cost_bps_per_side=0.0)
        self.assertLessEqual(res["exposure"][12], 1.0 + 1e-9)


class TestSignalNoLookahead(unittest.TestCase):
    def test_future_prices_do_not_change_past_weights(self):
        """Perturbing close AFTER a rebalance day must not change the weights decided on that day."""
        sp = SyntheticPanel()
        reb = S.month_end_idx(sp.dates)
        d = int(reb[3])
        t1 = S.ts_momentum(sp, lookback=63)
        sp2 = SyntheticPanel()
        sp2.close = sp.close.copy()
        sp2.close[d + 1:] *= 1.5       # mangle the future only
        t2 = S.ts_momentum(sp2, lookback=63)
        np.testing.assert_allclose(np.nan_to_num(t1[d]), np.nan_to_num(t2[d]), atol=1e-12)

    def test_trailing_return_insufficient_history(self):
        sp = SyntheticPanel()
        tr = S.trailing_return(sp.close, 10, lookback=252)
        self.assertTrue(np.isnan(tr).all(), "no 252d trailing return at day 10")


class TestStrategyShape(unittest.TestCase):
    def test_weights_long_only_and_bounded(self):
        sp = SyntheticPanel()
        for tgt in (S.ts_momentum(sp, 63), S.xs_momentum(sp, 63, 0, 2), S.risk_parity(sp)):
            fin = tgt[np.isfinite(tgt).any(axis=1)]
            self.assertTrue((np.nan_to_num(fin) >= -1e-12).all(), "no shorts")
            self.assertTrue((np.nansum(fin, axis=1) <= 1.0 + 1e-9).all(), "sum<=1")

    def test_leveraged_excluded_from_clean(self):
        class U:
            symbols = ["SPY", "TQQQ", "XLK", "SOXS"]
        self.assertEqual(set(S.clean_universe(U())), {"SPY", "XLK"})


class TestFalsifyGate(unittest.TestCase):
    def test_accept_requires_beating_equal_weight_oos(self):
        base = dict(evaluation=dict(sharpe=1.5, excess_ir=1.0, excess_ir_vs_EW=0.5),
                    validation=dict(excess_ir=1.0, excess_ir_vs_EW=0.5),
                    eval_excess_ir_ci=dict(ci_lo=0.4),
                    eval_excess_ir_ci_vs_EW=dict(ci_lo=0.3),
                    placebo=dict(placebo_p=0.02, degenerate=False),
                    cost_sensitivity={"20.0bps": dict(eval_sharpe=0.8)})
        self.assertEqual(F.verdict(base), "ACCEPT")
        # if it does NOT beat EW OOS (CI includes 0), cannot ACCEPT
        d = {**base, "eval_excess_ir_ci_vs_EW": dict(ci_lo=-0.1)}
        self.assertIn(F.verdict(d), ("QUARANTINE", "REJECT"))

    def test_degenerate_placebo_blocks_accept(self):
        base = dict(evaluation=dict(sharpe=1.5, excess_ir=1.0, excess_ir_vs_EW=0.5),
                    validation=dict(excess_ir=1.0, excess_ir_vs_EW=0.5),
                    eval_excess_ir_ci=dict(ci_lo=0.4),
                    eval_excess_ir_ci_vs_EW=dict(ci_lo=0.3),
                    placebo=dict(placebo_p=0.0, degenerate=True),  # full-breadth -> placebo meaningless
                    cost_sensitivity={"20.0bps": dict(eval_sharpe=0.8)})
        self.assertNotEqual(F.verdict(base), "ACCEPT")


if __name__ == "__main__":
    unittest.main(verbosity=2)
