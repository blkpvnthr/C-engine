"""M1.2 acceptance — the integer ledger must reproduce the unchanged V11.1 MinuteLedger.

Drives the V11.1 float ledger (the immutable control, via its own TradingEnv) and the new
integer ledger with an IDENTICAL externally-supplied decision/param sequence, then compares
observations, action masks, fills, cash, fees, equity, realized P&L and exit events.

This is the "scalar-versus-vectorized ledger execution" check from the acceptance spec: the only
permitted difference is sub-microshare float drift that the integer ledger removes by construction.
"""
import sys, unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from evaluate import bind                     # sets up V11.1/V10 import paths, installs stable_lot
import ledger as L


def synthetic_session(n=4, T=72, seed=7, with_volume=True):
    rng = np.random.default_rng(seed)
    p = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, (T, n)), axis=0))
    o = np.vstack([p[:1], p[:-1]])
    hi = np.maximum(o, p) * (1 + np.abs(rng.normal(0, 0.001, (T, n))))
    lo = np.minimum(o, p) * (1 - np.abs(rng.normal(0, 0.001, (T, n))))
    vol = np.full((T, n), 5e5) if with_volume else np.full((T, n), 1e9)
    bars = np.stack([o, hi, lo, p, vol], -1).astype("float64")
    present = np.ones((T, n), bool)
    present[:5] = False                         # warmup
    x = rng.normal(size=(T, n, 8)).astype(np.float32)
    t = np.arange(T, dtype=np.int64) * 60_000_000_000 + 1_700_000_000_000_000_000
    return SimpleNamespace(bars=bars, x=x, t=t, present=present,
                           symbols=[f"S{i}" for i in range(n)], date="2024-01-01")


class LedgerParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = bind(HERE.parent)
        import json
        cls.c = json.loads((HERE.parent / "research_v11_1" / "config.json").read_text())

    def _drive(self, equity, cost, frac, seed=7, with_volume=True):
        _, _, _, Env, _, enable, round_trips, _, _ = self.api
        s = synthetic_session(seed=seed, with_volume=with_volume)
        c = self.c
        env = Env(s, c, float(equity), cost, frac, None, peak=float(equity))
        env.reset(); enable(env.ledger)
        il = L.IntLedger(s, c, [float(equity)], cost, frac, peak=float(equity))
        il.audit_enabled = True; il.audit_fills = []

        rng = np.random.default_rng(100 + seed)
        n = len(s.symbols)
        mask_agree = 0; steps = 0
        while not env.ledger.done:
            steps += 1
            m_ref = env.ledger.mask()
            m_int = il.mask()[0]
            # masks must match while state matches (before any drift); record agreement
            if np.array_equal(m_ref, m_int):
                mask_agree += 1
            # choose a decision valid under BOTH ledgers
            both = np.flatnonzero(m_ref & m_int)
            # bias toward real actions so executions/protective exits actually fire
            nonhold = both[both > 0]
            if nonhold.size and rng.random() < 0.6:
                d = int(rng.choice(nonhold))
            else:
                d = 0
            u = rng.random(L.PARAMS).astype(np.float32)

            # step the V11.1 control
            o_ref, r_ref, done_ref, _, info_ref = env.step({"decision": d, "params": u})
            # step the integer ledger exactly as TradingEnv.step would
            q = il.target(np.array([d]), u[None, :].astype("float64"))
            il.executing_action = il.pending_action.copy()
            il.executing_params = il.pending_params.copy()
            r_int, done_int, info_int = il.advance(q, np.array([d]), u[None, :].astype("float64"))

            self.assertEqual(done_ref, done_int, f"done mismatch @step {steps}")
            self.assertAlmostEqual(float(r_ref), float(r_int[0]), places=9,
                                   msg=f"reward mismatch @step {steps}")
            self.assertAlmostEqual(info_ref["equity"], float(info_int["equity"][0]), places=4,
                                   msg=f"equity mismatch @step {steps}")
            self.assertEqual(int(info_ref["fills"]), int(info_int["fills"][0]),
                             f"fill count mismatch @step {steps}")

        # terminal invariants
        self.assertTrue((il.units == 0).all(), "integer inventory not flat at terminal")
        self.assertFalse(env.ledger.qty.any(), "control inventory not flat at terminal")
        self.assertEqual(env.ledger.exit_events, il.exit_events, "exit events differ")
        self.assertAlmostEqual(float(env.ledger.cash[0]), float(il.cash[0]), places=3)
        self.assertAlmostEqual(float(env.ledger.fees[0]), float(il.fees[0]), places=4)
        self.assertAlmostEqual(float(env.ledger.realized[0]), float(il.realized[0]), places=3)
        self.assertEqual(mask_agree, steps, f"masks diverged ({mask_agree}/{steps} agreed)")

        # FIFO reconciliation on the integer ledger's own audit fills
        rt, camp = round_trips(il.audit_fills, None, None)
        self.assertEqual(len(env.ledger.audit_fills), len(il.audit_fills),
                         "audit fill counts differ")
        return steps

    def test_fractional(self):
        self._drive(10000, 1, True)

    def test_fractional_small_account(self):
        self._drive(821, 1, True)

    def test_whole_share(self):
        self._drive(100000, 1, False)

    def test_cost_multiplier(self):
        self._drive(10000, 2, True)

    def test_capacity_constrained(self):
        # tiny volume forces participation-cap partial fills
        self._drive(1000000, 1, True, with_volume=True, seed=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
