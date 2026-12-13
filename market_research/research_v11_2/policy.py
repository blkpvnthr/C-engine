"""M1.4 — two explicitly identified inference modes with deterministic decision-boundary handling.

The V11.1 policy was trained and evaluated in FP32 on MPS. Batched FP32 MPS inference is NOT
bit-identical to scalar FP32 MPS inference (matmul reduction order depends on the batch dimension);
the measured divergence on identical observations is ~7e-7 in Q and ~2e-7 in the actor output
(see diagnose.py / diagnostic.json). That divergence is far below the greedy top-two Q margin, so
it never flips an action on an identical observation — but when two accounts are stepped as
independent trajectories it accumulates as microshare sizing drift and eventually produces
genuinely different observations and therefore different decisions.

Two modes are therefore provided and must never be conflated:

  reference  (backend='fp32-mps', batch_invariant=False, pin disabled, used per-account/scalar):
     bit-for-bit the original V11.1 inference. The legacy-compatible control.

  stabilized (backend='fp32-mps', pin enabled) OR (backend='fp64-cpu'):
     * fp32-mps + decision pinning: Metal-accelerated batched inference whose *discrete decisions*
       are made batch-composition-invariant by re-inferring any account whose top-two masked-Q
       margin is within a safety threshold at batch-of-1 (the canonical scalar path). Residual
       sizing (actor u) still carries ~2e-7 batch variance and is reported, not hidden.
     * fp64-cpu: an explicit (never silent) deterministic backend. FP64 batch non-associativity
       is ~1e-14, below half a microshare after sizing, so scalar and batched produce identical
       integer executions — exact scalar==batched parity, at the cost of running on CPU. This is
       NOT equal to the legacy FP32 policy and is labelled as such.
"""
from __future__ import annotations
import copy
import numpy as np
import torch

# Safety threshold on the top-two masked-Q margin below which a decision is re-inferred scalar.
# 1e-5 is ~14x the largest measured identical-observation Q divergence (7.2e-7), so pinning
# guarantees batch-invariant decisions while firing only on genuinely near-tied rankings.
PIN_MARGIN = 1e-5


class BatchedPolicy:
    def __init__(self, q, actor, backend="fp32-mps", pin=True, pin_margin=PIN_MARGIN):
        if backend not in ("fp32-mps", "fp64-cpu"):
            raise ValueError("backend must be fp32-mps or fp64-cpu")
        self.backend = backend
        self.pin = pin and backend == "fp32-mps"   # fp64-cpu is already batch-invariant
        self.pin_margin = pin_margin
        # Copy so switching modes never mutates the caller's (checkpoint-loaded) networks in place.
        q = copy.deepcopy(q)
        actor = copy.deepcopy(actor)
        if backend == "fp64-cpu":
            self.device = torch.device("cpu")
            self.dtype = torch.float64
            # MPS has no float64; move to CPU (float32) first, then widen to double.
            self.q = q.to("cpu").to(torch.float64)
            self.actor = actor.to("cpu").to(torch.float64)
        else:
            if not torch.backends.mps.is_available():
                raise RuntimeError("fp32-mps backend requires MPS")
            self.device = torch.device("mps")
            self.dtype = torch.float32
            self.q = q.to(self.device)
            self.actor = actor.to(self.device)
        self.pins = 0
        self.pin_steps = 0
        self.calls = 0

    def _to(self, arr):
        return torch.as_tensor(np.asarray(arr), dtype=self.dtype, device=self.device)

    @torch.no_grad()
    def _forward(self, x, a, g, mask):
        values = self.q(x, (a, g))
        masked = values.masked_fill(~mask, -1e9)
        d = masked.argmax(1)
        u, _ = self.actor(x, (a, g), d, True)
        return values, masked, d, u

    @staticmethod
    def _margin(masked):
        """Top-two valid-Q margin per row (inf when fewer than two valid actions)."""
        top2 = torch.topk(masked, k=min(2, masked.shape[1]), dim=1).values
        if top2.shape[1] < 2:
            return torch.full((masked.shape[0],), float("inf"), device=masked.device)
        gap = top2[:, 0] - top2[:, 1]
        # rows whose runner-up is a masked sentinel have an effectively infinite margin
        gap = torch.where(top2[:, 1] <= -1e8, torch.full_like(gap, float("inf")), gap)
        return gap

    @torch.no_grad()
    def act(self, market_slice_np, a_np, g_np, mask_np):
        """Infer decisions + params for a batch of active accounts sharing one market slice.

        market_slice_np: (N, d); a_np: (B,N,ASSET); g_np: (B,GLOBAL); mask_np: (B,A) bool.
        Returns decisions (B,) int64, params (B,PARAMS) float32, and a diagnostics dict.
        """
        self.calls += 1
        B = a_np.shape[0]
        x1 = self._to(market_slice_np)
        x = x1.unsqueeze(0).expand(B, -1, -1).contiguous()
        a = self._to(a_np)
        g = self._to(g_np)
        mask = torch.as_tensor(np.asarray(mask_np).astype(bool), device=self.device)
        if not mask.any(1).all().item():
            raise ArithmeticError("empty action mask")
        values, masked, d, u = self._forward(x, a, g, mask)
        margin = self._margin(masked)

        pinned = 0
        if self.pin:
            fragile = (margin <= self.pin_margin).nonzero(as_tuple=True)[0]
            if fragile.numel():
                self.pin_steps += 1
                for row in fragile.tolist():
                    xr = x1.unsqueeze(0)
                    ar = a[row:row + 1]
                    gr = g[row:row + 1]
                    mr = mask[row:row + 1]
                    _, _, dr, ur = self._forward(xr, ar, gr, mr)
                    d[row] = dr[0]
                    u[row] = ur[0]
                    pinned += 1
                self.pins += pinned

        d_np = d.detach().cpu().numpy().astype(np.int64)
        u_np = u.detach().cpu().numpy().astype(np.float32)
        if not np.isfinite(u_np).all():
            raise ArithmeticError("nonfinite actor output")
        diag = dict(min_margin=float(margin.min().item()),
                    fragile=int((margin <= self.pin_margin).sum().item()),
                    pinned=pinned)
        return d_np, u_np, diag
