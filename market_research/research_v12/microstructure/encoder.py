"""V12 L1-M6 — causal microstructure encoder.

Compresses a window of multiscale Level 1 features into a causal latent for the strategic RL policy, so
the DDQN/SAC networks do not process every raw quote/trade. Uses a causal (left-padded) dilated temporal
convolution stack with learnable per-feature gates and masked multiscale pooling. Strictly causal: the
latent at the final step depends only on inputs at or before it (verified in tests).
"""
from __future__ import annotations
import torch
from torch import nn

ENCODER_SPEC = dict(
    version="12-L1-encoder-spec",
    input="(B, T, F) windowed multiscale L1 features + (B, T) validity mask",
    blocks="causal dilated Conv1d (left-padding), dilations 1,2,4,8; GELU; LayerNorm; residual",
    feature_selection="learnable per-feature sigmoid gates (interpretable sparsity)",
    pooling="masked last-step + masked mean (multiscale temporal pooling)",
    output="(B, latent) causal latent",
    integration="concatenated into the V12 observation; feeds QR-DQN value head + TQC SAC critics",
    causality="output[t] depends only on inputs <= t; no future leakage")


class CausalConv1d(nn.Module):
    def __init__(self, c_in, c_out, k, dilation):
        super().__init__()
        self.pad = (k - 1) * dilation
        self.conv = nn.Conv1d(c_in, c_out, k, dilation=dilation)

    def forward(self, x):                      # x: (B, C, T)
        x = nn.functional.pad(x, (self.pad, 0))  # left-pad only -> causal
        return self.conv(x)


class MicrostructureEncoder(nn.Module):
    def __init__(self, n_features, latent=64, width=64, k=3, dilations=(1, 2, 4, 8)):
        super().__init__()
        self.gate = nn.Parameter(torch.zeros(n_features))     # sigmoid -> ~0.5 init
        self.inp = nn.Conv1d(n_features, width, 1)
        self.blocks = nn.ModuleList()
        self.norms = nn.ModuleList()
        for d in dilations:
            self.blocks.append(CausalConv1d(width, width, k, d))
            self.norms.append(nn.LayerNorm(width))
        self.head = nn.Linear(2 * width, latent)

    def forward(self, x, mask=None):
        """x: (B, T, F); mask: (B, T) bool (True=valid). Returns (B, latent)."""
        g = torch.sigmoid(self.gate)
        x = x * g[None, None, :]
        h = self.inp(x.transpose(1, 2))        # (B, width, T)
        for blk, norm in zip(self.blocks, self.norms):
            y = blk(h)
            y = norm(y.transpose(1, 2)).transpose(1, 2)
            h = h + torch.nn.functional.gelu(y)
        h = h.transpose(1, 2)                   # (B, T, width)
        if mask is None:
            last = h[:, -1, :]; mean = h.mean(1)
        else:
            m = mask.float()[:, :, None]
            last = h[:, -1, :]
            denom = m.sum(1).clamp_min(1.0)
            mean = (h * m).sum(1) / denom
        return self.head(torch.cat([last, mean], dim=-1))

    def feature_gates(self):
        return torch.sigmoid(self.gate).detach()
