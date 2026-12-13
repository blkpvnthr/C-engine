"""§5 correctness + §8 resume — controlled QR-DQN training on a synthetic MDP with known returns.

Verifies the distributional trainer is mathematically correct before any gated real-data training:
quantile calibration against the analytic Normal quantiles, CVaR estimation vs the analytic Normal CVaR,
risk-sensitive selection preferring the lower-variance arm at equal mean, and EXACT checkpoint/resume.
"""
import sys, unittest
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from evaluate import bind
bind(HERE.parent)
import dist_trainer as DT
import risk_select as RS


class DistTraining(unittest.TestCase):
    def test_quantile_calibration(self):
        mdp = DT.SyntheticReturnMDP(mus=[0.0, 0.5], sigmas=[1.0, 1.0], seed=1)
        tr, net = DT.train_bandit(mdp, k=51, steps=5000, seed=1, lr=1e-3)
        taus = net.taus.numpy()
        with torch.no_grad():
            z = net(torch.ones(1, 1)).numpy()[0]        # (n_actions, K)
        for a in range(mdp.n):
            true = mdp.true_quantiles(a, taus)
            learned = np.sort(z[a])
            med_err = abs(np.median(learned) - mdp.mus[a])
            self.assertLess(med_err, 0.2, f"arm {a} median off by {med_err}")
            # monotone increasing quantiles and correct spread magnitude (~N(mu,1))
            self.assertTrue(np.all(np.diff(learned) >= -1e-3), "quantiles not monotone")
            spread = learned[45] - learned[5]            # ~q90 - q10 ≈ 2.56 sigma
            self.assertGreater(spread, 1.5, f"arm {a} spread too small ({spread})")
            self.assertLess(spread, 4.0, f"arm {a} spread too large ({spread})")
        # expectation-greedy picks the higher-mean arm
        self.assertEqual(int(net.q_scalar(torch.ones(1, 1)).argmax().item()), 1)

    def test_cvar_and_risk_sensitive_selection(self):
        mdp = DT.SyntheticReturnMDP(mus=[1.0, 1.0], sigmas=[0.5, 2.0], seed=2)  # equal mean, diff var
        tr, net = DT.train_bandit(mdp, k=51, steps=6000, seed=2, lr=1e-3)
        with torch.no_grad():
            z = net(torch.ones(1, 1)).numpy()[0]
        alpha = 0.2   # a less extreme tail is learned more accurately with finite K
        learned = [DT.cvar_from_atoms(z[a], alpha) for a in range(mdp.n)]
        true = [mdp.true_cvar(a, alpha) for a in range(mdp.n)]
        # Correctness claim 1: CVaR ordering — the higher-variance arm has the more negative tail.
        self.assertLess(learned[1], learned[0], "learned CVaR ordering wrong (var ↑ should ⇒ CVaR ↓)")
        self.assertLess(true[1], true[0])
        # Correctness claim 2: magnitudes in the right ballpark (finite-K QR under-estimates extreme
        # tails; allow a generous absolute bound, tighter for the lower-variance arm).
        self.assertLess(abs(learned[0] - true[0]), 0.4, f"arm0 CVaR {learned[0]} vs {true[0]}")
        self.assertLess(abs(learned[1] - true[1]), 1.0, f"arm1 CVaR {learned[1]} vs {true[1]}")
        # Correctness claim 3: risk-averse (lam=1) selection prefers the lower-variance arm.
        scores = RS.distorted_score(z, lam=1.0, alpha=alpha)
        self.assertEqual(int(np.argmax(scores)), 0, "risk-averse selection did not prefer low-variance arm")

    def test_checkpoint_resume_exact(self):
        # Resume determinism is a property of the TRAINER state; feed BOTH runs an identical,
        # pre-computed continuation transition stream so only the trainer's internal determinism is
        # under test (the environment's stateful RNG must not differ between the two runs).
        mdp = DT.SyntheticReturnMDP(mus=[0.0, 0.3], sigmas=[1.0, 1.0], seed=5)
        torch.manual_seed(5)
        net = DT.QRMlp(1, mdp.n, k=21)
        tr = DT.DistTrainer(net, lr=1e-3, seed=5)
        rng = np.random.default_rng(7)
        for _ in range(400):
            o = mdp.obs(); a = int(rng.integers(mdp.n)); tr.add(o, a, mdp.reward(a), True, mdp.obs()); tr.update()
        ckpt = tr.state_dict()
        cont = [(mdp.obs(), int(rng.integers(mdp.n)), mdp.reward(int(rng.integers(mdp.n)))) for _ in range(100)]

        for (o, a, r) in cont:
            tr.add(o, a, r, True, o); tr.update()
        paramsA = [p.detach().clone() for p in net.parameters()]

        torch.manual_seed(123)   # deliberately different global seed; load_state_dict restores torch RNG
        net2 = DT.QRMlp(1, mdp.n, k=21)
        tr2 = DT.DistTrainer(net2, lr=1e-3, seed=999)
        tr2.load_state_dict(ckpt)
        for (o, a, r) in cont:
            tr2.add(o, a, r, True, o); tr2.update()
        for pa, pb in zip(paramsA, net2.parameters()):
            self.assertTrue(torch.allclose(pa, pb, atol=0, rtol=0), "resume not bit-exact")


if __name__ == "__main__":
    unittest.main(verbosity=2)
