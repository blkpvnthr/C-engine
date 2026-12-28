"""M1.3 — vectorized portfolio environment.

Steps up to B independent accounts through one trading session in lockstep on top of the
integer ledger (ledger.IntLedger, already batched over B). Immutable market data is shared;
per-minute portfolio observations are built once from the ledger's cached state; the batched
policy is invoked only on accounts whose mask offers more than the hold action; the ATLAS
deadband is evaluated for all accounts at once; terminal liquidation and drawdown halts are the
ledger's. No Python per-account environment loop and no per-account market tensor.

This replaces the independent-``MinuteLedger``-per-account stepping of evaluate.py with a single
vectorized trajectory while keeping every account's state and audit records independent.
"""
from __future__ import annotations
import time
import numpy as np

from ledger import IntLedger, ACTIONS, PARAMS


def apply_atlas(il: IntLedger, q_units, decision, deadband):
    """Vectorized classical ATLAS deadband (atlas.py), one row per account.

    Suppresses a proposed change whose magnitude (|Δweight|_1) is at or below ``deadband``, unless
    the DDQN action is a reduce/exit/manage (kinds 2,3,4), which are never deadband-blocked. Halted
    accounts hold. No external solver; exact classical reference only (M0/M1 rejects external ATLAS)."""
    decision = np.asarray(decision, dtype=np.int64)
    p = il._price(il.t - 1, 3)
    e = il._mark(p)                                                 # (B,)
    delta_shares = (q_units - il.units) / il.scale[:, None]
    mag = np.abs(delta_shares * p[None, :] / e[:, None]).sum(1)     # (B,)
    kind = np.where(decision > 0, (decision - 1) % ACTIONS, -1)
    protect = np.isin(kind, (2, 3, 4))
    accept = (decision == 0) | (mag == 0) | protect | (mag > deadband)
    accept = accept | il.halted
    out = np.where(accept[:, None], q_units, il.units)
    out[il.halted] = 0
    return out


class VecEnv:
    def __init__(self, session, c, configs, peaks=None, audit_accounts=None):
        """configs: list of (account_equity, cost_multiplier, fractional). All stepped together."""
        self.session = session
        self.c = c
        self.configs = list(configs)
        eq = [float(a) for a, _, _ in configs]
        cost = [float(k) for _, k, _ in configs]
        frac = [bool(f) for _, _, f in configs]
        pk = list(peaks) if peaks is not None else eq
        self.il = IntLedger(session, c, eq, cost, frac, peak=pk)
        self.deadband = c["deadband"]
        self.B = self.il.B
        # per-account audit flags
        self.audit_flags = np.zeros(self.B, bool) if audit_accounts is None else np.asarray(audit_accounts, bool)
        if self.audit_flags.any():
            self.il.audit_enabled = True
            self.il.audit_accounts = set(np.flatnonzero(self.audit_flags).tolist())
            self.il.audit_fills = []

    def obs(self):
        """Batched observation: (asset (B,N,ASSET), portfolio (B,GLOBAL), mask (B,A))."""
        a, g = self.il.state()
        mask = self.il.mask()
        return a, g, mask

    def market_slice(self):
        return np.asarray(self.session.x[self.il.t])

    def run(self, policy, atlas=True, trace=False, profile=None, optimizer=None):
        """Drive the whole batch to terminal with ``policy`` (policy.BatchedPolicy). Returns
        per-account result rows plus timing. ``trace`` records (decision, params, equity, fills)
        per step per account for parity diagnostics. ``optimizer``, if given, is applied to the
        integer target after the ATLAS deadband (the M4 portfolio-equity-aware seam):
        ``q = optimizer(il, q, decisions)`` returning adjusted integer units."""
        prof = profile if profile is not None else {}
        t0 = time.perf_counter()
        infer_s = ledger_s = 0.0
        calls = pins = pin_steps = fragile_total = 0
        traces = [[] for _ in range(self.B)] if trace else None
        info = None

        while not self.il.done:
            a, g, mask = self.obs()                                 # cached state
            ms = self.market_slice()
            active = np.flatnonzero(mask[:, 1:].any(1))             # >hold available
            d = np.zeros(self.B, dtype=np.int64)
            u = np.zeros((self.B, PARAMS), dtype=np.float32)
            if active.size:
                t = time.perf_counter()
                dd, uu, diag = policy.act(ms, a[active], g[active], mask[active])
                infer_s += time.perf_counter() - t
                d[active] = dd
                u[active] = uu
                calls += 1
                fragile_total += diag["fragile"]
                pins += diag["pinned"]
                pin_steps += 1 if diag["pinned"] else 0

            t = time.perf_counter()
            q = self.il.target(d, u.astype("float64"))
            if atlas:
                q = apply_atlas(self.il, q, d, self.deadband)
            if optimizer is not None:
                q = optimizer(self.il, q, d)
            self.il.executing_action = self.il.pending_action.copy()
            self.il.executing_params = self.il.pending_params.copy()
            r, done, info = self.il.advance(q, d, u.astype("float64"))
            ledger_s += time.perf_counter() - t
            if trace:
                eq = info["equity"]; fills = info["fills"]
                for i in range(self.B):
                    traces[i].append((int(d[i]), u[i].tolist(), float(eq[i]), int(fills[i])))

        rows = self._rows(info)
        prof.update(seconds=time.perf_counter() - t0, inference_seconds=infer_s,
                    ledger_seconds=ledger_s, policy_calls=calls, scalar_pins=pins,
                    pin_steps=pin_steps, fragile_rows=fragile_total)
        return rows, traces, prof

    def _rows(self, info):
        il = self.il
        if np.any(il.units != 0):
            raise ArithmeticError("terminal inventory not flat")
        rows = []
        for i, (a, k, f) in enumerate(self.configs):
            rows.append(dict(
                session=None, equity=float(a), cost=float(k), fractional=bool(f),
                net_return=float(il.reward_total[i]),
                final_equity=float(info["equity"][i]),
                fees=float(il.fees[i]), fills=int(il.trades[i]),
                realized=float(il.realized[i]),
                max_drawdown=float(il.maxdd[i]), peak=float(il.peak[i]),
                exit_events=dict(il.exit_events)))
        return rows

    def audit_fills_for(self, account_index):
        return [f for f in self.il.audit_fills if f["account"] == account_index]
