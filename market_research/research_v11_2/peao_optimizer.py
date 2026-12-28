"""M4 — portfolio-equity-aware optimizer seam (REUSES the existing cengine.peao implementation).

This does NOT reimplement PEAO. It is a thin, vectorized adapter that plugs the already-built
``cengine.peao`` equity-conditioned policy into the research_v11_2 VecEnv execution seam (the same
hook ATLAS uses: ``optimizer(ledger, q_units, decisions) -> adjusted q_units``).

Design (safe, buy-side tightening only — respects PEAO governance):
  * Per account, ``cengine.peao.policy.EquityConditionedPolicy.resolve(equity)`` maps the account's
    CURRENT equity to caps: max position weight, max concurrent positions, target capital utilization.
  * These caps tighten the proposed target ONLY where it would INCREASE exposure (a buy). Reductions,
    exits and the protective/risk system are never overridden, and existing holdings are never forced
    down — so this cannot fabricate sells the policy did not ask for.
  * Halted accounts are left flat (handled by the ledger). The adapter never increases a target beyond
    what the neural policy proposed, so VecEnv's bounds and terminal-flat invariants still hold.

Governance preserved (see cengine/peao/__init__.py and runtime_shadow.py): this is a RESEARCH
simulation seam only; it submits no orders, touches no live account, and does not alter the protective
exit. Equity-aware sizing/concentration/exposure reuse PEAO's resolve(); the integer-unit conversion is
the ledger's canonical boundary. Per-account policies are independent (no cross-account state).
"""
from __future__ import annotations
import numpy as np

from cengine.peao.policy import EquityConditionedPolicy, PolicyCoefficients, MandatoryConstraints
from cengine.peao.constraint_impact import quantize_allocation


class PeaoEquityOptimizer:
    """Equity-aware tightening optimizer for the VecEnv seam. One PEAO policy per account."""

    def __init__(self, configs, coefficients=None, constraints=None):
        coeffs = coefficients or PolicyCoefficients()
        cons = constraints or MandatoryConstraints()
        self.policies = [
            EquityConditionedPolicy(account_id=f"research_{a}_{k}_{int(bool(f))}",
                                    version="v11_2_m4", created_ns=0,
                                    coefficients=coeffs, constraints=cons)
            for (a, k, f) in configs]
        self.configs = list(configs)
        self.resolve_calls = 0

    def resolved_table(self, equities):
        """Equity -> resolved caps for each account (for reporting / attribution)."""
        return [self.policies[i].resolve(float(equities[i])).__dict__ for i in range(len(self.policies))]

    def __call__(self, il, q_units, decisions):
        p = il._price(il.t - 1, 3)                                  # (N,)
        e = il._mark(p)                                             # (B,)
        out = q_units.copy()
        for i in range(il.B):
            if il.halted[i]:
                continue                                            # ledger keeps halted flat
            r = self.policies[i].resolve(float(e[i]))
            self.resolve_calls += 1
            scale = il.scale[i]
            cur = il.units[i]
            prop = q_units[i]
            increasing = prop > cur                                 # buy side only
            if not increasing.any():
                continue
            # per-name weight cap -> max units allowed for an increased name. Guard invalid prices
            # (p<=0): those names cannot be bought (proposal there is non-increasing), so a zero cap is
            # safe and avoids an astronomical shares = weight*equity/~0 that would overflow INT64.
            cap_shares = np.where(p > 0, r.max_position_weight * e[i] / np.maximum(p, 1e-12), 0.0)
            cap_units = il._to_units(cap_shares[None, :])[0]
            # target capital utilization cap on the increasing names (scale down proportionally)
            prop_shares = prop / scale
            incr_notional = np.where(increasing, prop_shares * p, 0.0).sum()
            util_cap_notional = r.target_capital_utilization * e[i]
            if incr_notional > util_cap_notional and incr_notional > 0:
                factor = util_cap_notional / incr_notional
            else:
                factor = 1.0
            capped = np.where(increasing,
                              np.minimum(prop, il._to_units((factor * np.minimum(prop_shares, cap_shares))[None, :])[0]),
                              prop)
            # never force below the current holding (no fabricated sells)
            capped = np.maximum(capped, np.minimum(cur, prop))
            # enforce max concurrent positions among names that would be held after this step
            held_after = capped > 0
            if int(held_after.sum()) > r.max_concurrent_positions:
                notional = (capped / scale) * p
                # keep the current holdings and the largest new names up to the cap
                order = np.argsort(notional)[::-1]
                keep = np.zeros(il.N, bool)
                kept = 0
                for j in order:
                    if kept >= r.max_concurrent_positions:
                        break
                    if capped[j] > 0:
                        keep[j] = True
                        kept += 1
                # do not drop a name we already hold (that would be a forced sell); only trim NEW names
                keep |= (cur > 0)
                capped = np.where(keep, capped, np.minimum(cur, prop))
            out[i] = capped
        # final safety: never exceed the neural proposal on the increasing side, never below min(cur,prop)
        out = np.minimum(out, np.maximum(q_units, il.units))
        out = np.maximum(out, np.minimum(il.units, q_units))
        return out
