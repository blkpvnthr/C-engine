"""M3 scaffold tests — distributional heads + risk selection, synthetic only, NO training.

Proves: QRDDQN forward shape and that q_scalar() matches the scalar DDQN output shape (drop-in);
quantile Huber produces a finite gradient; TQC truncation drops exactly the top-d atoms; risk-selection
degenerates to expectation at neutral settings (so the control policy is never silently altered).
"""
import sys, unittest
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from evaluate import bind
bind(HERE.parent)                                    # set up V11.1 trunk import path
import dist_model as DM
import risk_select as RS
from model import DDQN, ACTIONS


class Distributional(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(0)
        self.d, self.n, self.w, self.B = 8, 4, 16, 3
        self.x = torch.randn(self.B, self.n, self.d)
        self.a = torch.randn(self.B, self.n, 21)
        self.g = torch.randn(self.B, 15)

    def test_qrddqn_shapes_and_scalar_dropin(self):
        k = 51
        qr = DM.QRDDQN(self.d, self.n, self.w, k=k)
        z = qr(self.x, (self.a, self.g))
        self.assertEqual(tuple(z.shape), (self.B, 1 + ACTIONS * self.n, k))
        qs = qr.q_scalar(self.x, (self.a, self.g))
        ref = DDQN(self.d, self.n, self.w)(self.x, (self.a, self.g))
        self.assertEqual(qs.shape, ref.shape, "q_scalar must match scalar DDQN output shape")

    def test_quantile_critic_shape(self):
        m = 25
        qc = DM.QuantileCritic(self.d, self.n, self.w, m=m)
        act = torch.randint(0, 1 + ACTIONS * self.n, (self.B,))
        u = torch.rand(self.B, 4)
        out = qc(self.x, (self.a, self.g), act, u)
        self.assertEqual(tuple(out.shape), (self.B, m))

    def test_quantile_huber_grad_finite(self):
        qr = DM.QRDDQN(self.d, self.n, self.w, k=11)
        z = qr(self.x, (self.a, self.g))
        pred = z[:, 0, :]                               # hold action quantiles
        target = torch.randn(self.B, 11)
        loss = DM.quantile_huber(pred, target, qr.taus)
        loss.backward()
        gnorm = sum(p.grad.abs().sum().item() for p in qr.parameters() if p.grad is not None)
        self.assertTrue(np.isfinite(loss.item()) and np.isfinite(gnorm) and gnorm > 0)

    def test_tqc_truncation(self):
        pooled = torch.tensor([[1.0, 5.0, 2.0, 4.0, 3.0]])
        out = DM.tqc_target_atoms(pooled, truncate_top=2)
        self.assertEqual(out.shape[1], 3)
        self.assertEqual(sorted(out[0].tolist()), [1.0, 2.0, 3.0])   # top 2 (4,5) dropped

    def test_risk_degenerates_to_mean(self):
        atoms = np.random.default_rng(0).normal(size=(7, 51))
        np.testing.assert_allclose(RS.distorted_score(atoms, lam=0.0), atoms.mean(-1), rtol=0, atol=0)
        np.testing.assert_allclose(RS.cvar(atoms, alpha=1.0), atoms.mean(-1), rtol=0, atol=1e-12)
        np.testing.assert_allclose(RS.size_scale(np.abs(atoms) + 1.0, alpha=0.1), 1.0)

    def test_cvar_is_lower_tail(self):
        atoms = np.linspace(-1, 1, 101)[None, :]
        c = RS.cvar(atoms, alpha=0.1)
        self.assertLess(float(c[0]), float(atoms.mean()))     # tail mean below overall mean


if __name__ == "__main__":
    unittest.main(verbosity=2)
