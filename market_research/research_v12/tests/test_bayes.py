"""V12 M4/M5/M6 — Bayesian inference, decay, change-point, decision theory, MCMC diagnostics."""
import sys, unittest
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import bayes as B
import decision_theory as DT
import mcmc as MC


class Bayes(unittest.TestCase):
    def test_beta_binomial_conjugate(self):
        m = B.BetaBinomial(1, 1).update(7, 3)
        self.assertAlmostEqual(m.posterior_mean(), (1 + 7) / (2 + 10))      # (a0+s)/(a0+b0+s+f)
        lo, hi = m.credible_interval(0.95)
        self.assertTrue(lo < m.posterior_mean() < hi)
        self.assertAlmostEqual(m.posterior_predictive_next(), m.posterior_mean())
        # no double counting: two updates of 1 == one update of 2
        a = B.BetaBinomial().update(1, 0).update(1, 0); b = B.BetaBinomial().update(2, 0)
        self.assertEqual((a.a, a.b), (b.a, b.b))

    def test_decay_adapts_to_regime_change(self):
        d = B.DecayedBetaBinomial(1, 1, half_life=20)
        for _ in range(200): d.observe(1)          # long success regime
        high = d.posterior_mean()
        for _ in range(60): d.observe(0)            # switch to failures
        low = d.posterior_mean()
        self.assertGreater(high, 0.8)
        self.assertLess(low, 0.4)                    # decayed estimate followed the regime down
        self.assertLess(d.effective_sample_size(), 1 / (1 - d.gamma) + 1)   # ESS bounded

    def test_hierarchical_shrink(self):
        # sparse group (1/2) shrinks toward pool more than dense group (90/100)
        shr = B.hierarchical_shrink([1, 90, 50], [2, 100, 100])
        pool = (1 + 90 + 50) / (2 + 100 + 100)
        self.assertLess(abs(shr[0] - pool), abs(0.5 - pool))     # sparse pulled toward pool
        self.assertLess(abs(shr[1] - 0.9), abs(shr[0] - 0.5))    # dense barely moves

    def test_normal_inverse_gamma_mean_ci(self):
        rng = np.random.default_rng(0); x = rng.normal(0.01, 0.02, 500)
        nig = B.NormalInverseGamma().update(x)
        ci, mu = nig.mean_credible_interval(0.95)
        self.assertTrue(ci[0] < 0.01 < ci[1])

    def test_bocpd_detects_changepoint(self):
        rng = np.random.default_rng(1)
        stream = list((rng.random(100) < 0.9).astype(int)) + list((rng.random(100) < 0.15).astype(int))
        rl = B.bocpd_bernoulli(stream, hazard=1 / 80)
        # run-length should grow to ~100 then DROP sharply after the change near t=100
        self.assertGreater(rl[95], 50)
        self.assertLess(min(rl[100:130]), 30)


class Decision(unittest.TestCase):
    def test_asymmetric_penalizes_downside(self):
        self.assertGreater(DT.asymmetric_loss([-1.0], 2.0)[0], DT.asymmetric_loss([1.0], 2.0)[0])

    def test_select_prefers_positive_ev_over_cash(self):
        rng = np.random.default_rng(0)
        acts = {"good": rng.normal(0.002, 0.01, 4000), "bad": rng.normal(-0.002, 0.01, 4000)}
        best, loss = DT.select_action(acts, dict(downside_mult=2.0, lam_foregone=1.0))
        self.assertEqual(best, "good")
        self.assertGreater(loss["cash"], loss["good"])          # cash not free vs +EV

    def test_cash_wins_when_all_negative_ev(self):
        rng = np.random.default_rng(1)
        acts = {"a": rng.normal(-0.003, 0.01, 4000), "b": rng.normal(-0.005, 0.01, 4000)}
        best, _ = DT.select_action(acts, dict(downside_mult=2.0))
        self.assertEqual(best, "cash")                          # abstain when nothing has edge


class MCMC(unittest.TestCase):
    def test_mh_recovers_gaussian_and_diagnostics(self):
        def log_post(x): return -0.5 * ((x[0] - 1.3) / 0.5) ** 2   # N(1.3, 0.5)
        chains = []
        for seed in range(4):
            c, acc = MC.metropolis_hastings(log_post, [0.0], n_samples=3000, step=0.6, seed=seed)
            chains.append(c[:, 0])
        allc = np.concatenate(chains)
        self.assertLess(abs(allc.mean() - 1.3), 0.1)
        self.assertLess(B := abs(MC.rhat(np.array(chains)) - 1.0), 0.1)   # converged
        self.assertGreater(MC.ess(chains[0]), 50)


if __name__ == "__main__":
    unittest.main(verbosity=2)
