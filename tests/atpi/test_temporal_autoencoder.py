"""M9.4 — temporal autoencoder (self-supervised representation, directive §13 Stage B).

Trains on flattened trailing windows and exposes a bottleneck embedding. Compared downstream against
cheaper baselines (a neural model is never preferred merely for using the GPU). Skipped without MLX.
"""
from __future__ import annotations

import numpy as np
import pytest

from cengine.learning.supervised.base import TrainConfig
from cengine.learning.representation.temporal_autoencoder import TemporalAutoencoder
from cengine.learning.supervised.mlx_models import mlx_is_available

pytestmark = pytest.mark.skipif(not mlx_is_available(), reason="MLX not available")


def _structured_sequences(n=400, window=6, feat=3, seed=0):
    rng = np.random.default_rng(seed)
    # low-rank structure: each window is a ramp with a per-sample slope + small noise
    slopes = rng.normal(0, 1, (n, 1, feat))
    base = np.linspace(0, 1, window).reshape(1, window, 1)
    seq = base * slopes + rng.normal(0, 0.02, (n, window, feat))
    return seq.astype(np.float64)


def _cfg():
    return TrainConfig(epochs=60, batch_size=64, learning_rate=1e-2, patience=15)


def test_fit_reduces_reconstruction_vs_naive():
    seq = _structured_sequences(500)
    tr, va = seq[:400], seq[400:]
    ae = TemporalAutoencoder(window=6, n_feat=3, latent_dim=4, enc_hidden=32, config=_cfg())
    ae.fit_sequences(tr, va)
    recon = ae.reconstruct(va)                      # [N, window*feat] on standardized scale
    Xv = ae.standardize_flat(va.reshape(len(va), -1))
    mse_model = float(np.mean((recon - Xv) ** 2))
    mse_naive = float(np.mean((Xv - Xv.mean(axis=0)) ** 2))   # predict per-feature mean
    assert mse_model < 0.9 * mse_naive               # learns genuine structure


def test_encode_shape_and_finite():
    seq = _structured_sequences(300)
    ae = TemporalAutoencoder(window=6, n_feat=3, latent_dim=5, enc_hidden=32, config=_cfg())
    ae.fit_sequences(seq[:250], seq[250:])
    z = ae.encode(seq[250:])
    assert z.shape == (50, 5)
    assert np.all(np.isfinite(z))


def test_save_load_round_trip_identical_embedding():
    seq = _structured_sequences(300)
    ae = TemporalAutoencoder(window=6, n_feat=3, latent_dim=4, enc_hidden=16, config=_cfg())
    ae.fit_sequences(seq[:250], seq[250:])
    z1 = ae.encode(seq[250:])
    params = ae.params()
    ae2 = TemporalAutoencoder(window=6, n_feat=3, latent_dim=4, enc_hidden=16, config=_cfg())
    ae2.load_params(params)
    z2 = ae2.encode(seq[250:])
    assert np.allclose(z1, z2, atol=1e-5)


def test_device_recorded():
    seq = _structured_sequences(200)
    ae = TemporalAutoencoder(window=6, n_feat=3, latent_dim=4, enc_hidden=16, config=_cfg())
    fr = ae.fit_sequences(seq[:160], seq[160:])
    assert ae.device in ("cpu", "gpu")
    assert fr.epochs_run >= 1
