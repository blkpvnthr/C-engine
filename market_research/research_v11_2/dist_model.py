"""M3 scaffold — distributional heads reusing the frozen V11.1 trunk. NO retraining (gated).

Provides drop-in distributional variants of the V11.1 value heads:
  * QRDDQN   — QR-DQN quantile version of the dueling DDQN (model.py:42-46). forward() returns
               (B, 1+ACTIONS*N, K) quantiles; q_scalar() == mean over quantiles, matching the scalar
               DDQN output shape so policy.BatchedPolicy / decision-pinning consume it unchanged.
  * QuantileCritic — TQC-style quantile SAC critic (model.py:52-56) emitting M atoms instead of a scalar.
  * quantile_huber — the quantile Huber regression loss used to train either head.

γ=1.0 and each episode is a single session, so the modelled random return is the session P&L fraction
(env.py:63 / trainer.py:75) — QR/IQN are the correct choice (no fixed value support). These classes are
structural scaffolding: unit-tested on synthetic tensors only. No checkpoint is produced and no training
is launched here; the existing scalar V11.1 policy remains the authoritative control.
"""
from __future__ import annotations
import sys
from pathlib import Path
import torch
from torch import nn
import torch.nn.functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "research_v11_1"))
from model import StateNet, parameter_mask, ACTIONS, PARAMS  # reuse the unchanged V11.1 trunk


class QRDDQN(nn.Module):
    """Quantile-regression dueling DDQN. K quantiles per discrete action."""

    def __init__(self, d, n, w, k=51):
        super().__init__()
        self.enc = StateNet(d, n, w)
        self.n = n
        self.k = k
        self.adv = nn.Linear(w, ACTIONS * k)
        self.value = nn.Linear(w, k)
        self.hold = nn.Linear(w, k)
        taus = (torch.arange(k, dtype=torch.float32) + 0.5) / k
        self.register_buffer("taus", taus)

    def forward(self, x, p):
        z = self.enc(x, p)                                          # (B,N,w)
        g = z.mean(1)                                               # (B,w)
        B = z.shape[0]
        hold = self.hold(g).view(B, 1, self.k)                     # (B,1,K)
        adv = self.adv(z).view(B, self.n * ACTIONS, self.k)        # (B,N*ACTIONS,K)
        a = torch.cat([hold, adv], dim=1)                          # (B,1+N*ACTIONS,K)
        value = self.value(g).view(B, 1, self.k)                   # (B,1,K)
        return value + a - a.mean(dim=1, keepdim=True)             # (B,1+N*ACTIONS,K)

    def q_scalar(self, x, p):
        """Expected Q per action — identical shape/semantics to the scalar DDQN output."""
        return self.forward(x, p).mean(-1)


class QuantileCritic(nn.Module):
    """TQC-style quantile SAC critic (M atoms). Mirrors Critic input construction (model.py:52-56)."""

    def __init__(self, d, n, w, m=25):
        super().__init__()
        self.enc = StateNet(d, n, w)
        self.m = m
        self.head = nn.Sequential(nn.Linear(2 * w + ACTIONS + PARAMS + 1, w), nn.GELU(), nn.Linear(w, m))
        taus = (torch.arange(m, dtype=torch.float32) + 0.5) / m
        self.register_buffer("taus", taus)

    def forward(self, x, p, a, u):
        z = self.enc(x, p)
        idx = ((a - 1).clamp_min(0) // ACTIONS)
        kind = F.one_hot((a - 1).clamp_min(0) % ACTIONS, ACTIONS).float() * (a != 0)[:, None]
        ar = torch.arange(len(z), device=z.device)
        feat = torch.cat([z.mean(1), z[ar, idx] * (a != 0)[:, None], kind,
                          u * parameter_mask(a), (a == 0).float()[:, None]], -1)
        return self.head(feat)                                     # (B,M)


def quantile_huber(pred, target, taus, kappa=1.0):
    """Quantile Huber loss. pred:(B,Kp) predicted quantiles; target:(B,Kt) target atoms;
    taus:(Kp,) quantile fractions of pred. Returns scalar mean loss."""
    # pairwise TD errors u_ij = target_j - pred_i
    u = target.unsqueeze(1) - pred.unsqueeze(2)                    # (B,Kp,Kt)
    huber = torch.where(u.abs() <= kappa, 0.5 * u.pow(2), kappa * (u.abs() - 0.5 * kappa))
    weight = (taus.view(1, -1, 1) - (u.detach() < 0).float()).abs()
    return (weight * huber).mean(dim=2).sum(dim=1).mean()


def tqc_target_atoms(pooled, truncate_top):
    """Sort pooled next-state atoms (B, 2M) and drop the `truncate_top` largest per row (TQC)."""
    s, _ = torch.sort(pooled, dim=1)
    if truncate_top > 0:
        s = s[:, : s.shape[1] - truncate_top]
    return s
