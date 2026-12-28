"""V12 M4 — theoretical-average campaign accounting correctness (TDD)."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campaign import Campaign


class CampaignAccounting(unittest.TestCase):
    def test_break_even_identity(self):
        c = Campaign("X", liquidation_cost_rate=0.0)
        c.add_fill(+100, 10.0)      # buy 100 @10
        c.add_fill(-40, 12.0)       # sell 40 @12 -> realized (12-10)*40 = 80
        self.assertAlmostEqual(c.realized, 80.0)
        self.assertEqual(c.qty, 60.0)
        B = c.break_even()
        self.assertAlmostEqual(B, c.avg - (c.realized - 0.0) / c.qty)   # A - (R-C)/Q
        self.assertAlmostEqual(B, 10.0 - 80.0 / 60.0)

    def test_liquidation_at_break_even_is_zero_pnl(self):
        c = Campaign("X")
        c.add_fill(+100, 10.0); c.add_fill(-30, 11.0)
        B = c.break_even()
        self.assertAlmostEqual(c.campaign_pnl(B), 0.0, places=9)   # liquidating at B -> total 0

    def test_full_liquidation_reconciles(self):
        c = Campaign("X")
        c.add_fill(+100, 10.0); c.add_fill(-50, 13.0)
        pnl_if_liq = c.campaign_pnl(14.0)          # R + Q(P-A) - C
        c.add_fill(-50, 14.0)                      # actually liquidate the rest at 14
        self.assertTrue(c.closed)
        self.assertAlmostEqual(c.closed_realized, pnl_if_liq, places=9)
        self.assertIsNone(c.break_even())          # undefined when closed

    def test_no_double_counting(self):
        c = Campaign("X")
        c.add_fill(+100, 10.0); c.add_fill(+100, 20.0)   # avg 15
        self.assertAlmostEqual(c.avg, 15.0)
        c.add_fill(-50, 25.0)                            # realize (25-15)*50 = 500
        self.assertAlmostEqual(c.realized, 500.0)
        # realized equals avg-cost realization, counted once
        self.assertAlmostEqual(c.campaign_pnl(15.0), 500.0)   # remaining 150 @ avg -> only realized

    def test_long_only_no_oversell(self):
        c = Campaign("X")
        c.add_fill(+10, 5.0)
        with self.assertRaises(ValueError):
            c.add_fill(-20, 6.0)                   # cannot sell more than owned

    def test_closed_avg_undefined_and_mfe_mae(self):
        c = Campaign("X")
        c.add_fill(+100, 10.0)
        c.mark(12.0); c.mark(9.0); c.mark(11.0)
        self.assertGreater(c.peak_total, 0)        # MFE from +2
        self.assertLess(c.trough_total, 0)         # MAE from -1
        obs = c.observation(11.0, equity=10000)
        self.assertEqual(obs["downside_exposure_value"], 100 * 11.0)   # profit-funded != risk-free
        c.add_fill(-100, 11.0)
        self.assertIsNone(c.observation(11.0)["avg"])  # undefined when closed

    def test_realistic_cost_break_even_shifts_up(self):
        c0 = Campaign("X", liquidation_cost_rate=0.0)
        c1 = Campaign("X", liquidation_cost_rate=0.001)
        for c in (c0, c1):
            c.add_fill(+100, 10.0); c.add_fill(-20, 11.0)
        self.assertGreater(c1.break_even(11.0), c0.break_even(11.0))   # costs raise break-even


if __name__ == "__main__":
    unittest.main(verbosity=2)
