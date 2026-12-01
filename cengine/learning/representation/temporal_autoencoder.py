"""Temporal autoencoder — self-supervised representation learning (M9.4, directive §13 Stage B).

Extends the existing MLX/Metal training loop (``cengine.learning.supervised.mlx_models._MLXBase``)
rather than reimplementing it. The encoder consumes a flattened trailing window ``[window * n_feat]``,
compresses it through a bottleneck of ``latent_dim``, and reconstructs it. The bottleneck activation
is the learned temporal embedding ``encode(seq)``.

Sequences are standardized by a scaler fit on the TRAINING windows only (no leakage); the scaler is
serialized alongside the weights so an embedding reloads identically. This is a Stage-B baseline
representation — it is only ever adopted if it adds predictive information beyond cheaper features
(hypothesis H1), never because it runs on the GPU.
"""
from __future__ import annotations

import json
from typing import Optional

import numpy as np

from cengine.learning.supervised.base import TrainConfig
from cengine.learning.supervised.mlx_models import _MLX, _MLXBase, _require_mlx

if _MLX:  # pragma: no cover - exercised only with MLX present
    import mlx.core as mx
    import mlx.nn as nn

REPRESENTATION_VERSION = "atpi-temporal-autoencoder-1.0.0"


class TemporalAutoencoder(_MLXBase):
    """Symmetric MLP autoencoder over flattened trailing windows with a bottleneck embedding."""

    model_type = "atpi_temporal_autoencoder"
    framework = "mlx"

    def __init__(self, window: int, n_feat: int, *, latent_dim: int = 16, enc_hidden: int = 64,
                 config: Optional[TrainConfig] = None, device_policy=None) -> None:
        _require_mlx()
        self.window = int(window)
        self.n_feat = int(n_feat)
        self.latent_dim = int(latent_dim)
        self.enc_hidden = int(enc_hidden)
        cfg = config or TrainConfig()
        cfg.hidden = (enc_hidden, latent_dim, enc_hidden)   # [in, enc, latent, enc, in]
        cfg.standardize = False                             # we standardize the flattened windows ourselves
        super().__init__(window * n_feat, n_out=window * n_feat, config=cfg,
                         device_policy=device_policy)
        self._seq_mean: Optional[np.ndarray] = None
        self._seq_std: Optional[np.ndarray] = None

    # reconstruction loss (standardized scale)
    def _loss(self, out, y):
        return mx.mean((out - y) ** 2)

    # ---- flattened-window standardization (train-only fit) -------------------------------------
    def _fit_flat_std(self, X: np.ndarray) -> None:
        self._seq_mean = X.mean(axis=0).astype(np.float32)
        std = X.std(axis=0).astype(np.float32)
        std[std < 1e-8] = 1.0
        self._seq_std = std

    def standardize_flat(self, X: np.ndarray) -> np.ndarray:
        if self._seq_mean is None:
            return X.astype(np.float32)
        return ((X - self._seq_mean) / self._seq_std).astype(np.float32)

    # ---- temporal API --------------------------------------------------------------------------
    def fit_sequences(self, seq: np.ndarray, seq_val: Optional[np.ndarray] = None):
        X = np.asarray(seq, dtype=np.float64).reshape(len(seq), -1)
        self._fit_flat_std(X)
        Z = self.standardize_flat(X)
        Zv = None
        if seq_val is not None and len(seq_val):
            Zv = self.standardize_flat(np.asarray(seq_val, dtype=np.float64).reshape(len(seq_val), -1))
        return self.fit(Z, Z, X_val=Zv, y_val=Zv)

    def encode(self, seq: np.ndarray) -> np.ndarray:
        """Return the bottleneck embedding ``[N, latent_dim]`` for trailing windows."""
        X = np.asarray(seq, dtype=np.float64).reshape(len(seq), -1)
        Z = self.standardize_flat(X)
        dec = self.policy.choose("atpi_encode", n_elements=len(Z) * self.n_features)
        with mx.stream(self.policy.mlx_device(dec)):
            h = mx.array(Z.astype(np.float32))
            h = nn.relu(self._net.layers[0](h))       # input -> enc_hidden
            z = nn.relu(self._net.layers[1](h))       # enc_hidden -> latent (bottleneck)
            mx.eval(z)
        return np.array(z)

    def reconstruct(self, seq: np.ndarray) -> np.ndarray:
        """Return the reconstruction ``[N, window*n_feat]`` on the standardized scale."""
        X = np.asarray(seq, dtype=np.float64).reshape(len(seq), -1)
        Z = self.standardize_flat(X)
        dec = self.policy.choose("atpi_reconstruct", n_elements=len(Z) * self.n_features)
        with mx.stream(self.policy.mlx_device(dec)):
            out = self._net(mx.array(Z.astype(np.float32)))
            mx.eval(out)
        return np.array(out)

    # LearningModel requires predict(); for an AE it is the reconstruction of a flattened window.
    def predict(self, X: np.ndarray) -> np.ndarray:
        Z = self.standardize_flat(np.asarray(X, dtype=np.float64))
        dec = self.policy.choose("atpi_reconstruct", n_elements=len(Z) * self.n_features)
        with mx.stream(self.policy.mlx_device(dec)):
            out = self._net(mx.array(Z.astype(np.float32)))
            mx.eval(out)
        return np.array(out)

    # ---- serialization (weights + sequence scaler + architecture) ------------------------------
    def params(self) -> dict:
        p = super().params()
        d = self.window * self.n_feat
        p["seqstd::mean"] = (self._seq_mean if self._seq_mean is not None
                             else np.zeros(d, dtype=np.float32))
        p["seqstd::std"] = (self._seq_std if self._seq_std is not None
                            else np.ones(d, dtype=np.float32))
        p["atpi::meta"] = np.frombuffer(json.dumps(
            {"window": self.window, "n_feat": self.n_feat, "latent_dim": self.latent_dim,
             "enc_hidden": self.enc_hidden, "version": REPRESENTATION_VERSION}).encode(),
            dtype=np.uint8)
        return p

    def load_params(self, params: dict) -> None:
        super().load_params(params)
        if "seqstd::mean" in params:
            self._seq_mean = np.asarray(params["seqstd::mean"], dtype=np.float32)
            self._seq_std = np.asarray(params["seqstd::std"], dtype=np.float32)
