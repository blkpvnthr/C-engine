"""M1.3 / M1.4 — vectorized environment and the two-mode policy.

Key property (scalar-vs-batched ledger execution): with the deterministic fp64-cpu backend, which
is batch-composition invariant, stepping B accounts together must be bit-for-bit identical to
stepping each account alone. This isolates and proves the vectorized machinery and the integer
ledger independently of FP32/MPS inference non-determinism.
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
from tests.test_ledger_vs_v11_1 import synthetic_session


class VecEnvParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = bind(HERE.parent)
        import json
        cls.c = json.loads((HERE.parent / "research_v11_1" / "config.json").read_text())
        _, DDQN, Actor, *_ = cls.api
        torch.manual_seed(0)
        n = 4
        cls.q = DDQN(8, n, 16)
        cls.actor = Actor(8, n, 16)
        cls.configs = [(821, 1, True), (10000, 1, True), (10000, 2, False), (50000, 1, True)]

    def _run(self, configs, atlas):
        s = synthetic_session(n=4, T=72, seed=7)
        pol = BatchedPolicy(self.q, self.actor, backend="fp64-cpu")
        env = VecEnv(s, self.c, configs)
        rows, traces, prof = env.run(pol, atlas=atlas, trace=True)
        return rows, traces

    def test_batched_equals_scalar_fp64(self):
        for atlas in (False, True):
            rows_b, traces_b = self._run(self.configs, atlas)
            for i, cfg in enumerate(self.configs):
                rows_s, traces_s = self._run([cfg], atlas)
                self.assertEqual(len(traces_s[0]), len(traces_b[i]),
                                 f"step count differs cfg={cfg} atlas={atlas}")
                for step, (xs, xb) in enumerate(zip(traces_s[0], traces_b[i])):
                    self.assertEqual(xs[0], xb[0],
                                     f"decision differs cfg={cfg} atlas={atlas} step={step}: {xs} vs {xb}")
                    np.testing.assert_allclose(xs[1], xb[1], rtol=0, atol=0,
                                               err_msg=f"params differ cfg={cfg} step={step}")
                    self.assertEqual(xs[3], xb[3], f"fills differ cfg={cfg} step={step}")
                np.testing.assert_allclose(rows_s[0]["final_equity"], rows_b[i]["final_equity"],
                                           rtol=0, atol=1e-6, err_msg=f"equity cfg={cfg} atlas={atlas}")
                self.assertEqual(rows_s[0]["fills"], rows_b[i]["fills"])

    def test_pinning_is_batch_invariant_decisions(self):
        """fp32-mps + pinning: decisions must not depend on batch composition even near ties."""
        if not torch.backends.mps.is_available():
            self.skipTest("MPS unavailable")
        s = synthetic_session(n=4, T=72, seed=7)
        pol_full = BatchedPolicy(self.q, self.actor, backend="fp32-mps", pin=True)
        env = VecEnv(s, self.c, self.configs)
        rows_b, traces_b, _ = env.run(pol_full, atlas=True, trace=True)
        for i, cfg in enumerate(self.configs):
            pol = BatchedPolicy(self.q, self.actor, backend="fp32-mps", pin=True)
            env1 = VecEnv(s, self.c, [cfg])
            rows_s, traces_s, _ = env1.run(pol, atlas=True, trace=True)
            decisions_b = [x[0] for x in traces_b[i]]
            decisions_s = [x[0] for x in traces_s[0]]
            self.assertEqual(decisions_b, decisions_s,
                             f"pinned decisions depend on batch for cfg={cfg}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
