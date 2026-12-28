"""M1.2 — V11.2-native integer execution ledger (vectorized over B accounts).

Inventory is held as exact INT64 *units*:
  * fractional accounts: 1 share = 1_000_000 units (microshares)
  * whole-share accounts: 1 share = 1 unit
Cash, cost basis, fees, equity and realized P&L are FP64.

This reproduces the economics of the frozen V11.1 ``MinuteLedger`` (which itself wraps the
patched V10 ``ReplayEnv``) — execution timing, the one-minute pending-order delay, transaction
cost model, participation cap, ``min_order_dollars`` gate, buying-power scaling, settlement
restriction (``reuse_sale_proceeds``), weighted-average cost basis, protective stop/target/trailing
exits, forced liquidation, drawdown halts and scheduled terminal liquidation — but performs all
inventory changes as exact integer arithmetic.

Integers make three things exact that float microshares made ambiguous:
  * full-position liquidation (sell the entire integer inventory, no residual),
  * the held / flat test used by action masks (``units > 0``),
  * the distinction between a genuine one-microshare position (``units == 1``) and float dust
    (which simply never enters an integer inventory).

Nothing in V10 or V11.1 is imported for execution; this is a self-contained re-implementation so
the originals remain immutable scientific controls. It is validated against the unchanged V11.1
ledger by ``tests/test_ledger_vs_v11_1.py``.
"""
from __future__ import annotations
import numpy as np

ACTIONS = 5   # enter, increase, reduce, exit, manage   (== research_v11_1.model.ACTIONS)
PARAMS = 4    # size/partial, stop, target, trailing      (== research_v11_1.model.PARAMS)
ASSET = 21
GLOBAL = 15
MICRO = 1_000_000  # units per share for fractional accounts


class IntLedger:
    """Batched integer-inventory minute ledger. One instance drives ``B`` independent accounts
    over a single trading session, stepping every minute in lockstep (identical to the V11.1
    minute queue ``arange(5, len(t) - 1)``)."""

    def __init__(self, session, c, equity, cost=1.0, fractional=True, peak=None):
        self.s = session
        self.c = c
        self.N = len(session.symbols)
        equity = np.atleast_1d(np.asarray(equity, dtype="float64"))
        self.B = len(equity)
        if not np.isfinite(equity).all() or (equity <= 0).any():
            raise ValueError("invalid capital")
        self.cash = equity.copy()
        self.initial = equity.copy()
        self.buying_power = equity.copy()
        self.mult = np.broadcast_to(cost, (self.B,)).astype("float64").copy()
        if not np.isfinite(self.mult).all() or (self.mult < 0).any():
            raise ValueError("invalid cost multiplier")
        self.frac = np.broadcast_to(fractional, (self.B,)).astype(bool).copy()
        self.scale = np.where(self.frac, MICRO, 1).astype(np.int64)  # (B,) units per share

        # Integer inventory, FP64 per-share cost basis.
        self.units = np.zeros((self.B, self.N), dtype=np.int64)
        self.basis = np.zeros((self.B, self.N), dtype="float64")

        self.realized = np.zeros(self.B)
        self.fees = np.zeros(self.B)
        self.turnover = np.zeros(self.B)
        self.trades = np.zeros(self.B, dtype=np.int64)
        self.rejected = np.zeros(self.B, dtype=np.int64)
        self.risk_events = np.zeros(self.B, dtype=np.int64)

        self.peak = self.cash.copy() if peak is None else np.maximum(self.cash, np.broadcast_to(peak, (self.B,)))
        self.dd = 1 - self.cash / self.peak
        self.maxdd = self.dd.copy()
        self.halted = self.dd >= c["drawdown_limit"]

        # Session minute queue: V11.1 MinuteLedger steps every minute from 5 to len(t)-2.
        self.terminal = len(session.t) - 1
        self.steps = np.arange(5, len(session.t) - 1)
        self.i = 0
        self.done = not len(self.steps)

        # Protective / trade state (B, N).
        self.age = np.zeros((self.B, self.N))
        self.high = np.zeros((self.B, self.N))
        self.low = np.zeros((self.B, self.N))
        self.stop = np.zeros((self.B, self.N))
        self.target_distance = np.zeros((self.B, self.N))
        self.trail = np.zeros((self.B, self.N))
        self.forced = np.zeros((self.B, self.N), dtype=bool)

        # Pending one-minute-delayed order.
        self.pending = self.units.copy()
        self.pending_change = np.zeros((self.B, self.N), dtype=bool)
        self.pending_volume = np.zeros(self.N)                       # market-wide, shared
        self.pending_action = np.zeros(self.B, dtype=np.int64)
        self.pending_params = np.zeros((self.B, PARAMS))
        self.executing_action = np.zeros(self.B, dtype=np.int64)
        self.executing_params = np.zeros((self.B, PARAMS))

        self.last_equity = self.cash.copy()
        self.last_fill = np.zeros((self.B, self.N))                  # signed shares, last execution
        self.reward_total = np.zeros(self.B)
        self.audit_enabled = False
        self.audit_fills = []
        self.audit_accounts = None   # None = record every account; else a set of account indices
        self.audit_execution_index = None
        self.exit_events = {"stop": 0, "target": 0, "trail": 0, "ambiguous": 0, "risk": 0}
        self._state_cache = None   # (a, g) valid until the next mutation (M1.3 obs cache)

    # ------------------------------------------------------------------ helpers
    @property
    def t(self):
        return int(self.steps[self.i]) if not self.done else self.terminal

    def _price(self, t, col):
        a = self.s.bars[t, :, col]
        return np.where(np.isfinite(a) & (a > 0), a, 0.0)

    def shares(self):
        """Current holdings expressed in shares (FP64), exact up to the integer grid."""
        return self.units / self.scale[:, None]

    def _mark(self, p):
        held = self.units > 0
        if np.any(held & (p[None, :] <= 0)):
            raise ValueError("missing market mark for held instrument")
        return self.cash + (self.shares() * p[None, :]).sum(1)

    def _to_units(self, shares):
        """Canonical lot conversion at an execution boundary: shares -> floored integer units.

        Snaps representation noise to the nearest integer within 4 ULP before flooring, matching
        ``research_v11_2.numerical.stable_lot`` so a value that is a whole number of units up to
        float noise is never truncated down by one unit."""
        shares = np.asarray(shares, dtype="float64")
        if not np.isfinite(shares).all():
            raise ArithmeticError("nonfinite share quantity")
        u = np.maximum(shares, 0.0) * self.scale[:, None]
        nearest = np.rint(u)
        tol = 4.0 * np.spacing(np.maximum(np.abs(u), 1.0))
        u = np.where(np.abs(u - nearest) <= tol, nearest, u)
        out = np.floor(u)
        if out.max(initial=0) > np.iinfo(np.int64).max:
            raise OverflowError("unit count exceeds INT64 range")
        return out.astype(np.int64)

    def _risk(self, e):
        self.peak = np.maximum(self.peak, e)
        self.dd = np.maximum(0, 1 - e / self.peak)
        self.maxdd = np.maximum(self.maxdd, self.dd)
        trigger = self.dd >= self.c["drawdown_limit"]
        self.risk_events += (trigger & ~self.halted).astype(np.int64)
        self.halted |= trigger

    def _risk_path(self, start, end):
        if end <= start:
            return
        p = self.s.bars[start:end, :, 3]
        valid = np.isfinite(p) & (p > 0)
        held = (self.units > 0)
        if np.any((~valid).any(axis=0)[None, :] & held):
            raise ValueError("missing minute mark for held instrument")
        marks = np.where(valid, p, 0.0)                              # (steps, N)
        e = self.cash[:, None] + self.shares() @ marks.T            # (B, steps)
        peaks = np.maximum.accumulate(
            np.concatenate([self.peak[:, None], e], axis=1), axis=1)[:, 1:]
        dd = np.maximum(0, 1 - e / peaks)
        self.peak = peaks[:, -1]
        self.dd = dd[:, -1]
        self.maxdd = np.maximum(self.maxdd, dd.max(axis=1))
        trigger = (dd >= self.c["drawdown_limit"]).any(axis=1)
        self.risk_events += (trigger & ~self.halted).astype(np.int64)
        self.halted |= trigger

    def _impact_rate(self, q_shares, volume):
        ratio = q_shares / np.maximum(volume, 1.0)
        return np.minimum(
            0.95,
            self.mult[:, None] * (self.c["half_spread_bps"] + self.c["slippage_bps"]
                                  + self.c["impact_bps"] * np.sqrt(ratio)) / 1e4)

    def _bn_volume(self, known_volume):
        """Normalize a shared (N,) or per-account (B,N) raw volume vector to a clean (B,N) FP64."""
        kv = np.asarray(known_volume, dtype="float64")
        if kv.ndim == 1:
            kv = np.broadcast_to(kv, (self.B, self.N))
        return np.where(np.isfinite(kv) & (kv > 0), kv, 0.0)

    # ------------------------------------------------------------------ execution
    def _execute(self, desired_units, p, known_volume, terminal=False):
        """Immediate-or-cancel execution toward ``desired_units`` (B, N) at prices ``p`` (N,).

        Mirrors V10 ``ReplayEnv._execute`` with exact integer inventory. Returns turnover (B,)."""
        if (self.units < 0).any():
            raise ArithmeticError("invalid pre-execution holdings")
        if not np.isfinite(self.cash).all() or not np.isfinite(self.buying_power).all() \
           or (self.cash < -1e-7).any() or (self.buying_power < -1e-7).any():
            raise ArithmeticError("invalid pre-execution cash or buying power")
        if (desired_units < 0).any():
            raise ValueError("invalid desired holdings")

        prev = self.units.copy()
        valid = p > 0
        volume = self._bn_volume(known_volume)                      # (B,N)
        cap_units = self._to_units(volume * self.c["participation"])
        delta = desired_units - prev
        sell = np.minimum(np.maximum(-delta, 0), prev)
        buy = np.maximum(delta, 0)
        if not terminal:
            sell = np.minimum(sell, cap_units)
            buy = np.minimum(buy, cap_units)
        else:
            buy = np.zeros_like(buy)
        sell = np.minimum(sell, prev)                               # never oversell integer inventory

        min_dollars = self.c["min_order_dollars"]
        sell = np.where(valid[None, :], sell, 0)
        buy = np.where(valid[None, :], buy, 0)
        if terminal and np.any((prev > 0) & ~valid[None, :]):
            raise ValueError("missing scheduled liquidation bar")
        if not terminal:
            sell_shares = sell / self.scale[:, None]
            # keep a sell only if it clears the dollar floor OR is a full exit of the position
            sell = np.where((sell_shares * p[None, :] >= min_dollars) | (sell >= prev), sell, 0)

        fee_rate = self.mult[:, None] * self.c["commission_bps"] / 1e4

        # ---- sells ----
        sell_shares = sell / self.scale[:, None]
        sp = p[None, :] * (1 - self._impact_rate(sell_shares, volume))
        proceeds = sell_shares * sp
        sf = proceeds * fee_rate
        self.cash += (proceeds - sf).sum(1)
        if self.c.get("reuse_sale_proceeds", False):
            self.buying_power += (proceeds - sf).sum(1)
        self.realized += ((sp - self.basis) * sell_shares - sf).sum(1)
        self.units = self.units - sell                              # EXACT integer subtraction
        self.fees += (sell_shares * (p[None, :] - sp) + sf).sum(1)

        # ---- buys (buying-power scaled, then re-floored to integer units) ----
        buy_shares = buy / self.scale[:, None]
        bp = p[None, :] * (1 + self._impact_rate(buy_shares, volume))
        total = (buy_shares * bp * (1 + fee_rate)).sum(1)
        bp_scale = np.clip(self.buying_power / np.maximum(total, 1e-30), 0.0, 1.0)
        buy = self._to_units(buy_shares * bp_scale[:, None])
        buy_shares = buy / self.scale[:, None]
        buy = np.where(buy_shares * p[None, :] >= min_dollars, buy, 0)
        buy_shares = buy / self.scale[:, None]
        bp = p[None, :] * (1 + self._impact_rate(buy_shares, volume))
        cost = buy_shares * bp
        bf = cost * fee_rate
        new = self.units + buy
        new_shares = new / self.scale[:, None]
        old_shares = self.units / self.scale[:, None]
        self.basis = np.divide(self.basis * old_shares + cost + bf, new_shares,
                               out=np.zeros_like(new_shares), where=new > 0)
        self.units = new
        self.cash -= (cost + bf).sum(1)
        self.buying_power -= (cost + bf).sum(1)
        self.fees += (buy_shares * (bp - p[None, :]) + bf).sum(1)

        turnover = ((sell_shares + buy_shares) * p[None, :]).sum(1)
        self.turnover += turnover
        self.trades += ((sell > 0) | (buy > 0)).sum(1)
        executed_units = (self.units - prev)
        self.rejected += (np.abs((desired_units - prev) - executed_units) > 0).sum(1)

        if (self.buying_power < -1e-7).any() or (self.buying_power > self.cash + 1e-7).any() \
           or (self.cash < -1e-7).any() or (self.units < 0).any() \
           or not all(np.isfinite(z).all() for z in (self.cash, self.buying_power, self.basis,
                                                     self.realized, self.fees, self.turnover)):
            raise ArithmeticError("ledger invariant failure")
        self.cash = np.maximum(self.cash, 0)
        self.buying_power = np.maximum(self.buying_power, 0)

        if self.audit_enabled:
            self._audit(prev, p, volume, fee_rate, terminal)
        return turnover

    def _audit(self, prev, p, volume, fee_rate, terminal):
        """Record actual fills reconstructed from the integer inventory change (no phantom fills)."""
        t = self.terminal if terminal else self.audit_execution_index
        delta_units = self.units - prev
        delta_shares = delta_units / self.scale[:, None]
        q = np.abs(delta_shares)
        rate = np.minimum(
            0.95,
            self.mult[:, None] * (self.c["half_spread_bps"] + self.c["slippage_bps"]
                                  + self.c["impact_bps"] * np.sqrt(q / np.maximum(volume, 1.0))) / 1e4)
        price = p[None, :] * (1 + np.sign(delta_shares) * rate)
        commission = q * price * fee_rate
        effective = price * (1 + np.sign(delta_shares) * fee_rate)
        cost = q * np.abs(price - p[None, :]) + commission
        for i, j in zip(*np.nonzero(delta_units)):
            if self.audit_accounts is not None and int(i) not in self.audit_accounts:
                continue
            self.audit_fills.append(dict(
                account=int(i), symbol=self.s.symbols[j], timestamp_ns=int(self.s.t[t]),
                units=int(delta_units[i, j]), amount=float(delta_shares[i, j]),
                price=float(price[i, j]), effective_price=float(effective[i, j]),
                commission=float(commission[i, j]), execution_cost=float(cost[i, j]),
                terminal=bool(terminal)))

    # ------------------------------------------------------------------ observation
    def state(self):
        """Return (asset (B,N,ASSET), portfolio (B,GLOBAL)) matching V11.1 MinuteLedger.state().

        Cached within a minute; the cache is cleared whenever ``advance`` mutates account state."""
        if self._state_cache is not None:
            return self._state_cache
        t = self.t
        p = self._price(t - 1, 3)
        e = self._mark(p)                                            # (B,)
        qty = self.shares()                                         # (B,N)
        pos = qty * p[None, :]
        v = np.nan_to_num(self.s.bars[t - 1, :, 4])
        trad = self.s.present[t]                                    # (N,)
        held = self.units > 0                                      # (B,N)
        ref = np.maximum(self.basis, 1e-12)
        pend_delta = (self.pending - self.units) / self.scale[:, None]

        pending_attr = np.zeros((self.B, self.N, 5))
        on = self.pending_action > 0
        pj = np.where(on, (self.pending_action - 1) // ACTIONS, 0)
        rows = np.arange(self.B)
        pending_attr[rows[on], pj[on], :4] = self.pending_params[on]
        pending_attr[rows[on], pj[on], 4] = ((self.pending_action[on] - 1) % ACTIONS + 1) / ACTIONS

        pcol = (self.pending_change.astype(float))                 # (B,N)
        a = np.stack([
            pos / e[:, None],
            np.log1p(qty),
            np.broadcast_to(np.log1p(p), (self.B, self.N)),
            np.broadcast_to(np.log1p(v), (self.B, self.N)),
            np.broadcast_to(trad.astype(float), (self.B, self.N)),
            (p[None, :] - self.basis) * qty / e[:, None],
            pend_delta * p[None, :] / e[:, None] * pcol,
            np.broadcast_to(np.log1p(self.pending_volume), (self.B, self.N)),
            self.age / 390,
            np.where(held, np.maximum(0, self.high / ref - 1), 0),
            np.where(held, np.maximum(0, 1 - self.low / ref), 0),
            self.stop, self.target_distance, self.trail,
            self.forced.astype(float),
            pcol,
            pending_attr[:, :, 0], pending_attr[:, :, 1], pending_attr[:, :, 2],
            pending_attr[:, :, 3], pending_attr[:, :, 4],
        ], axis=-1).astype("float32")

        g = np.stack([
            np.log(self.initial),
            np.log(e),
            self.cash / e,
            self.dd,
            pos.sum(1) / e,
            self.fees / self.initial,
            self.buying_power / e,
            self.realized / self.initial,
            np.full(self.B, t / 390),
            self.halted.astype(float),
            self.frac.astype(float),
            self.mult,
            np.full(self.B, self.c["max_weight"]),
            np.full(self.B, self.c["max_exposure"]),
            self.c["min_order_dollars"] / e,
        ], axis=1).astype("float32")
        self._state_cache = (a, g)
        return a, g

    def mask(self):
        """Integer-based action masks (B, 1 + ACTIONS*N) matching V11.1 MinuteLedger.mask()."""
        a, g = self.state()
        t = self.t
        valid = self.s.present[t]                                  # (N,)
        held = self.units > 0                                      # (B,N)
        bp_e = g[:, 6][:, None]
        exposure = g[:, 4][:, None]
        buy = (valid[None, :] & (bp_e > 0) & (a[:, :, 0] < self.c["max_weight"] - 1e-6)
               & (exposure < self.c["max_exposure"] - 1e-6)
               & ~self.halted[:, None] & ~self.forced)
        out = np.zeros((self.B, 1 + ACTIONS * self.N), dtype=bool)
        out[:, 0] = True
        block = (t >= self.terminal - 1) | (self.pending_action > 0) | self.halted | self.forced.any(1)
        body = np.stack([buy & ~held, buy & held,
                         valid[None, :] & held, valid[None, :] & held, valid[None, :] & held],
                        axis=-1).reshape(self.B, ACTIONS * self.N)
        out[:, 1:] = np.where(block[:, None], False, body)
        return out

    # ------------------------------------------------------------------ order construction
    def target(self, decision, params):
        """Desired integer holdings (B, N) for the given per-account decision + params."""
        a, g = self.state()
        w = a[:, :, 0].astype("float64")                           # (B,N) pos/e
        p = self._price(self.t - 1, 3)
        e = self._mark(p)
        q = self.units.copy()
        decision = np.asarray(decision, dtype=np.int64)
        params = np.asarray(params, dtype="float64")
        on = decision > 0
        j = np.where(on, (decision - 1) // ACTIONS, 0)
        k = np.where(on, (decision - 1) % ACTIONS, 0)
        rows = np.arange(self.B)
        old = w[rows, j]
        bp_e = g[:, 6].astype("float64")
        room = np.maximum(0, np.minimum(np.minimum(self.c["max_weight"] - old,
                                                   self.c["max_exposure"] - w.sum(1)), bp_e))
        u0 = params[:, 0]
        new = np.where(k < 2, old + u0 * room,
              np.where(k == 2, old * (1 - u0),
              np.where(k == 3, 0.0, old)))
        set_qty = on & (k != 4)
        new_units = self._to_units(
            np.where(set_qty, new * e / np.maximum(p[j], 1e-12), 0.0)[:, None])[:, 0]
        q[rows[set_qty], j[set_qty]] = new_units[set_qty]
        q[self.halted] = 0
        q[self.forced] = 0
        return q

    # ------------------------------------------------------------------ protective exits
    def _apply_settings(self, params, where_mask):
        """Set stop/target/trail distances for rows/symbols flagged in where_mask (B,N)."""
        stop = (0.001 + 0.019 * params[:, 1])[:, None]
        tgt = (0.001 + 0.029 * params[:, 2])[:, None]
        trl = np.where(params[:, 3] < 0.95, 0.001 + 0.019 * params[:, 3], 0.0)[:, None]
        self.stop = np.where(where_mask, stop, self.stop)
        self.target_distance = np.where(where_mask, tgt, self.target_distance)
        self.trail = np.where(where_mask, trl, self.trail)

    def _update_trade_state(self, t, before_units, fill):
        held = self.units > 0
        new = held & (before_units <= 0)
        self.high = np.where(new, fill[None, :], self.high)
        self.low = np.where(new, fill[None, :], self.low)
        self.age = np.where(new, 0, self.age)

        # Apply protective settings for the order that just executed (executing_action/params).
        on = self.executing_action > 0
        if on.any():
            j = np.where(on, (self.executing_action - 1) // ACTIONS, 0)
            k = np.where(on, (self.executing_action - 1) % ACTIONS, 0)
            rows = np.arange(self.B)
            held_j = held[rows, j]
            increased = (k < 2) & (self.units[rows, j] > before_units[rows, j])
            trigger = on & held_j & (increased | (k == 4))
            sym_mask = np.zeros((self.B, self.N), dtype=bool)
            sym_mask[rows[trigger], j[trigger]] = True
            self._apply_settings(self.executing_params, sym_mask)

        closed = ~held
        for arr in (self.high, self.low, self.age, self.stop, self.target_distance, self.trail):
            arr[closed] = 0
        self.forced[closed] = False

        # Completed-bar protective evaluation (conservative; both hit => ambiguous, no fictional fill).
        bar = self.s.bars[t]
        hi = bar[:, 1]
        lo = bar[:, 2]
        self.high = np.where(held, np.maximum(self.high, hi[None, :]), self.high)
        self.low = np.where(held, np.minimum(self.low, lo[None, :]), self.low)
        self.age = np.where(held, self.age + 1, self.age)
        basis = self.basis
        st = held & (self.stop > 0) & (lo[None, :] <= basis * (1 - self.stop))
        tg = held & (self.target_distance > 0) & (hi[None, :] >= basis * (1 + self.target_distance))
        tr = held & (self.trail > 0) & (lo[None, :] <= self.high * (1 - self.trail))
        fresh = ~self.forced
        amb = st & tg & fresh
        self.exit_events["ambiguous"] += int(amb.sum())
        self.exit_events["stop"] += int((st & ~tg & fresh).sum())
        self.exit_events["target"] += int((tg & ~st & fresh).sum())
        self.exit_events["trail"] += int((tr & ~st & ~tg & fresh).sum())
        self.forced |= st | tg | tr

    # ------------------------------------------------------------------ step
    def advance(self, target_units, decision, params):
        """Execute the pending order at ``t`` open, queue the new order, run protective/risk logic.

        Mirrors V11.1 MinuteLedger.advance exactly, vectorized and integer. Returns (reward, done, info).
        ``executing_action``/``executing_params`` must already hold the order being executed now
        (i.e. the previous step's pending action/params)."""
        t = self.t
        self._state_cache = None                                    # mutation invalidates obs cache
        old = self.last_equity.copy()
        v = self.s.bars[t - 1, :, 4]
        before = self.units.copy()
        fill = self._price(t, 0)
        fees0 = self.fees.copy()

        # Previous decision executes at t open; forced/halted request liquidation.
        q = np.where(self.pending_change, self.pending, self.units)
        q[self.halted] = 0

        # Causal exposure clamp on positive deltas using last completed marks (t-1 close).
        mark = self._price(t - 1, 3)
        e = self._mark(mark)                                        # (B,)
        q_shares = q / self.scale[:, None]
        cur_shares = self.shares()
        buy = np.maximum(q_shares - cur_shares, 0)
        sell = np.minimum(q_shares, cur_shares)
        room = np.maximum(0, self.c["max_weight"] * e[:, None] - sell * mark[None, :])
        buy = np.minimum(buy, np.divide(room, mark[None, :], out=np.zeros_like(room),
                                        where=mark[None, :] > 0))
        budget = np.maximum(0, self.c["max_exposure"] * e - (sell * mark[None, :]).sum(1))
        buy = buy * np.minimum(1, budget / np.maximum((buy * mark[None, :]).sum(1), 1e-30))[:, None]
        q_shares = sell + buy
        q = self._to_units(q_shares)
        q[self.halted] = 0

        self.audit_execution_index = t
        turn = np.zeros(self.B)
        changed = np.any(q != self.units, axis=1)
        if changed.any():
            use_pending_vol = (self.pending_action > 0) | self.pending_change.any(1)   # (B,)
            live_v = np.where(np.isfinite(v) & (v >= 0), v, 0.0)                        # (N,)
            # Per-account volume: the queued order's recorded volume where an order is pending,
            # otherwise the latest completed-bar volume (matches V11.1 single-account selection).
            vol = np.where(use_pending_vol[:, None],
                           self.pending_volume[None, :], live_v[None, :])              # (B,N)
            turn = self._execute(q, fill, vol)

        self.last_fill = (self.units - before) / self.scale[:, None]
        self.pending_change = np.abs(target_units - before) > 0
        self.pending = target_units.copy()
        self.pending_volume = np.where(np.isfinite(v) & (v >= 0), v, 0.0)
        new_action = np.asarray(decision, dtype=np.int64)

        # Apply settings belonging to the order just executed, then restore the queue.
        saved_action = self.pending_action.copy()
        saved_params = self.pending_params.copy()
        self.pending_action = self.executing_action.copy()
        self.pending_params = self.executing_params.copy()
        self._update_trade_state(t, before, fill)
        self.pending_action = new_action
        self.pending_params = np.asarray(params, dtype="float64").copy()

        self._risk_path(t, t + 1)
        self.i += 1

        if self.i == len(self.steps):
            self.pending_change[:] = False
            self.pending_action[:] = 0
            prev = self.units.copy()
            turn = turn + self._execute(np.zeros_like(self.units), self._price(self.terminal, 0),
                                        self.s.bars[self.terminal - 1, :, 4], terminal=True)
            self.last_fill += (self.units - prev) / self.scale[:, None]
            self.done = True
            e = self.cash.copy()
            if not np.allclose(e - self.initial, self.realized, atol=1e-5, rtol=1e-8):
                raise ArithmeticError("terminal reconciliation")
        else:
            e = self._mark(self._price(self.t - 1, 3))

        self._risk(e)
        self.last_equity = e
        reward = (e - old) / self.initial
        self.reward_total += reward
        info = dict(equity=e.copy(), turnover=turn.copy(), fees=self.fees.copy(),
                    step_fees=(self.fees - fees0).copy(), drawdown=self.dd.copy(),
                    fills=self.trades.copy())
        return reward, self.done, info
