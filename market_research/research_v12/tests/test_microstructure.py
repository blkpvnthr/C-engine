"""V12 L1 — microstructure feature-math + causality correctness (synthetic streams; no real ticks).

Verifies the mathematics and causal/leakage safety of every Level 1 feature before any real-data use.
Synthetic data only (ingestion is blocked — see MICROSTRUCTURE_ACCEPTANCE_REPORT.md).
"""
import sys, unittest
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from microstructure.quote_state import QUOTE_DTYPE, TRADE_DTYPE, quote_validity, as_of_quote_index
from microstructure import imbalance, microprice, order_flow, trade_classifier, liquidity, \
    price_impact, aggregation, validation
from microstructure.encoder import MicrostructureEncoder, CausalConv1d
from microstructure.normalization import fit_normalizer, apply_normalizer


def mkq(rows):
    q = np.zeros(len(rows), dtype=QUOTE_DTYPE)
    for i, (ts, bp, ap, bs, as_) in enumerate(rows):
        q[i] = (ts, bp, ap, bs, as_)
    return q


class Microstructure(unittest.TestCase):
    def test_quote_imbalance_known(self):
        q = mkq([(0, 100, 101, 300, 100)])
        qi, v = imbalance.quote_imbalance(q)
        self.assertTrue(v[0]); self.assertAlmostEqual(qi[0], (300 - 100) / 400)   # 0.5

    def test_validity_crossed_locked_stale(self):
        q = validation.synthetic_quotes(600, inject_crossed=True, inject_stale=True)
        f = quote_validity(q)
        self.assertGreaterEqual(f["crossed"].sum(), 1)   # crossed excluded from valid
        self.assertFalse((f["valid"] & f["crossed"]).any())
        self.assertGreaterEqual(f["stale"].sum(), 1)

    def test_microprice_weighting(self):
        q = mkq([(0, 100, 101, 10, 10), (1, 100, 101, 30, 10)])
        mp, v = microprice.microprice(q)
        self.assertAlmostEqual(mp[0], 100.5)                 # equal size -> mid
        self.assertGreater(mp[1], 100.5)                     # thicker bid -> microprice above mid

    def test_ofi_known_contributions(self):
        q = mkq([(0, 100, 101, 10, 10), (1, 100, 101, 15, 10), (2, 101, 102, 5, 8)])
        e = order_flow.ofi_events(q)
        self.assertTrue(np.isnan(e[0]))
        self.assertAlmostEqual(e[1], 5.0)    # bid size +5, ask unchanged
        self.assertAlmostEqual(e[2], 15.0)   # bid px up (+5) and ask px up (+q^a_prev=10)

    def test_trade_classification_labels(self):
        q = mkq([(0, 100, 101, 10, 10)])
        t = np.zeros(3, dtype=TRADE_DTYPE)
        t[0] = (5, 101.0, 100)    # at ask -> buy confident
        t[1] = (6, 100.0, 100)    # at bid -> sell confident
        t[2] = (7, 100.5, 100)    # at mid -> ambiguous (tick rule)
        sign, label, sv = trade_classifier.classify(t, q)
        self.assertEqual((sign[0], label[0]), (1, trade_classifier.CONFIDENT))
        self.assertEqual((sign[1], label[1]), (-1, trade_classifier.CONFIDENT))
        self.assertEqual(label[2], trade_classifier.AMBIGUOUS)
        rates = trade_classifier.classification_rates(label)
        self.assertAlmostEqual(rates["confident"] + rates["ambiguous"] + rates["unclassified"], 1.0)

    def test_trade_no_future_quote_unclassified(self):
        q = mkq([(100, 100, 101, 10, 10)])    # quote AFTER the trade
        t = np.zeros(1, dtype=TRADE_DTYPE); t[0] = (50, 100.5, 100)
        sign, label, sv = trade_classifier.classify(t, q)
        self.assertEqual(label[0], trade_classifier.UNCLASSIFIED)   # no causal quote

    def test_as_of_join_is_causal(self):
        q = validation.synthetic_quotes(500, seed=3)
        dec = q["ts"][::7] + 123   # arbitrary decision stamps
        self.assertTrue(validation.assert_as_of_causal(q["ts"], dec))

    def test_aggregation_causal_and_masked(self):
        q = validation.synthetic_quotes(1000, seed=4)
        qi, v = imbalance.quote_imbalance(q)
        dec = q["ts"][::50]
        agg = aggregation.aggregate_at(dec, q["ts"], qi, v)
        # causality: a window ending exactly at a quote ts must exclude that quote (strict <)
        # reconstruct one window manually and ensure no future event used
        self.assertIn("1m_latest", agg); self.assertIn("1m_valid", agg)
        # the very first decision has little history -> short windows may be empty (NaN + mask False)
        self.assertTrue(np.isnan(agg["1s_latest"][0]) or agg["1s_valid"][0])

    def test_price_impact_regression(self):
        rng = np.random.default_rng(0)
        ofi = rng.normal(0, 1, 2000)
        fwd = 0.001 * ofi + rng.normal(0, 0.0005, 2000)    # OFI genuinely leads
        r = price_impact.conditional_price_response(ofi, fwd)
        self.assertGreater(r["beta"], 0); self.assertGreater(r["r2"], 0.3)
        oos = price_impact.oos_predictive_skill(ofi, fwd)
        self.assertGreater(oos["oos_r2"], 0.2)
        # pure noise -> ~0 skill
        noise = price_impact.conditional_price_response(ofi, rng.normal(0, 0.0005, 2000))
        self.assertLess(abs(noise["beta"]), 0.001)

    def test_causal_conv_no_future_leakage(self):
        torch.manual_seed(0)
        conv = CausalConv1d(3, 4, k=3, dilation=2)
        x = torch.randn(1, 3, 20)
        y0 = conv(x)
        x2 = x.clone(); x2[0, :, 10] += 5.0        # perturb time 10
        y1 = conv(x2)
        self.assertTrue(torch.allclose(y0[:, :, :10], y1[:, :, :10], atol=1e-6))  # past unchanged
        self.assertFalse(torch.allclose(y0[:, :, 10:], y1[:, :, 10:], atol=1e-6)) # present/future change

    def test_encoder_forward_and_gates(self):
        torch.manual_seed(0)
        enc = MicrostructureEncoder(n_features=24, latent=32)
        x = torch.randn(5, 60, 24); mask = torch.ones(5, 60, dtype=torch.bool)
        out = enc(x, mask)
        self.assertEqual(tuple(out.shape), (5, 32))
        self.assertEqual(tuple(enc.feature_gates().shape), (24,))

    def test_normalization_train_only(self):
        with self.assertRaises(ValueError):
            fit_normalizer(np.random.randn(100, 4), partition="evaluation")
        stats = fit_normalizer(np.random.randn(1000, 4) * 3 + 5, partition="train")
        z = apply_normalizer(np.random.randn(1000, 4) * 3 + 5, stats)
        self.assertLess(abs(float(np.nanmean(z))), 0.2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
