"""M4 — portfolio-equity-aware optimizer adapter (reuses cengine.peao) at the VecEnv seam.

Verifies the adapter contract: it only TIGHTENS the increasing (buy) side per the equity-resolved
caps, never forces a position below the current holding, never exceeds the neural proposal, honors
halted accounts, and runs end-to-end without breaking the integer ledger's invariants. Equity-aware
behaviour is confirmed by the small-account concentration cap actually reducing an over-sized buy.
"""
import sys, unittest
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from evaluate import bind
import ledger as L
from vecenv import VecEnv
from policy import BatchedPolicy
from peao_optimizer import PeaoEquityOptimizer
from tests.test_ledger_vs_v11_1 import synthetic_session

API = bind(HERE.parent)
import json
C = json.loads((HERE.parent / "research_v11_1" / "config.json").read_text())


class PeaoM4(unittest.TestCase):
    def _ledger_with_holdings(self, configs, seed=7):
        s = synthetic_session(n=4, T=72, seed=seed)
        il = L.IntLedger(s, C, [a for a, _, _ in configs], [k for _, k, _ in configs],
                         [f for _, _, f in configs])
        return s, il

    def test_contract_bounds_and_no_forced_sell(self):
        configs = [(500, 1, True), (10000, 1, True), (100000, 1, False), (821, 1, True)]
        s, il = self._ledger_with_holdings(configs)
        opt = PeaoEquityOptimizer(configs)
        rng = np.random.default_rng(3)
        # give some accounts current holdings
        il.units[1, 0] = 50_000_000      # 50 shares fractional
        il.units[2, 1] = 10              # 10 whole shares
        il.basis[1, 0] = 100.0; il.basis[2, 1] = 100.0
        for _ in range(5):
            prop = il.units + rng.integers(-20, 200, size=il.units.shape) * 1000
            prop = np.maximum(prop, 0)
            d = np.zeros(il.B, np.int64)
            out = opt(il, prop.copy(), d)
            lo = np.minimum(il.units, prop)
            hi = np.maximum(il.units, prop)
            self.assertTrue((out >= lo).all(), "optimizer forced below min(current,proposal)")
            self.assertTrue((out <= hi).all(), "optimizer exceeded max(current,proposal)")
            # never forces a held position below its current units (no fabricated sells)
            self.assertTrue((out[il.units > 0] >= np.minimum(il.units, prop)[il.units > 0]).all())

    def test_small_account_concentration_tightens(self):
        configs = [(821, 1, True)]
        s, il = self._ledger_with_holdings(configs)
        opt = PeaoEquityOptimizer(configs)
        p = il._price(il.t - 1, 3)
        e = il._mark(p)[0]
        r = opt.policies[0].resolve(float(e))
        # propose a single-name buy at 90% weight — far above the resolved per-name cap
        j = 0
        over_shares = 0.9 * e / p[j]
        prop = il.units.copy()
        prop[0, j] = il._to_units(np.array([[over_shares]]))[0, 0]
        out = opt(il, prop.copy(), np.array([0]))
        out_weight = (out[0, j] / il.scale[0]) * p[j] / e
        self.assertLess(out[0, j], prop[0, j], "concentration cap did not tighten an oversized buy")
        self.assertLessEqual(out_weight, r.max_position_weight + 1e-6,
                             "resulting weight exceeds resolved max_position_weight")

    def test_halted_untouched_then_flat(self):
        configs = [(10000, 1, True)]
        s, il = self._ledger_with_holdings(configs)
        il.halted[0] = True
        opt = PeaoEquityOptimizer(configs)
        prop = il.units.copy(); prop[0, 0] = 5_000_000
        out = opt(il, prop.copy(), np.array([0]))
        # adapter leaves halted rows alone; the ledger is what flattens them
        self.assertTrue((out[0] == prop[0]).all())

    def test_no_overflow_on_invalid_price_large_account(self):
        # Regression: a zero/invalid price must not produce an astronomical weight-cap that overflows
        # INT64 (weight*equity/~0). Large account + a knocked-out price.
        configs = [(1_000_000, 1, True)]
        s, il = self._ledger_with_holdings(configs)
        opt = PeaoEquityOptimizer(configs)
        s.bars[il.t - 1, 0, 3] = 0.0           # invalid last price for symbol 0
        prop = il.units.copy()
        prop[0, 1] = 5_000_000                  # a buy on a valid symbol
        out = opt(il, prop.copy(), np.array([0]))   # must not raise OverflowError
        self.assertTrue((out >= 0).all())

    def test_end_to_end_runs_and_flat(self):
        torch.manual_seed(0)
        _, DDQN, Actor, *_ = API
        q = DDQN(8, 4, 16); actor = Actor(8, 4, 16)
        configs = [(821, 1, True), (10000, 1, True), (100000, 1, False)]
        s = synthetic_session(n=4, T=72, seed=7)
        pol = BatchedPolicy(q, actor, backend="fp64-cpu")
        venv = VecEnv(s, C, configs)
        opt = PeaoEquityOptimizer(configs)
        rows, _, prof = venv.run(pol, atlas=True, optimizer=opt)
        self.assertTrue((venv.il.units == 0).all(), "not flat at terminal with PEAO optimizer")
        self.assertGreater(opt.resolve_calls, 0, "PEAO resolve() never exercised")
        for r in rows:
            self.assertGreaterEqual(r["final_equity"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
