"""M1.2 regression suite — integer-ledger invariants on crafted sessions (no checkpoint needed).

Covers acceptance categories: integer inventory conservation, full/partial liquidation, fractional
and whole-share accounts, one-microshare positions, repeated accumulation/reduction, cash and
buying-power reconciliation, fees and execution costs, FIFO round-trip reconciliation, missing
instruments, pending-order delay, protective exits, drawdown halts, resume/determinism, overflow /
buying-power / participation / exposure checks, and different batch sizes.
"""
import sys, unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from evaluate import bind
import ledger as L
from vecenv import VecEnv, apply_atlas

API = bind(HERE.parent)
import json
C = json.loads((HERE.parent / "research_v11_1" / "config.json").read_text())
ROUND_TRIPS = API[6]


def make_session(prices, volume=1e7, n=None, t0=1_700_000_000_000_000_000):
    """prices: (T, N) close path. Builds OHLCV bars with modest range and full presence after warmup."""
    prices = np.asarray(prices, dtype="float64")
    T, N = prices.shape
    o = np.vstack([prices[:1], prices[:-1]])
    hi = np.maximum(o, prices) * 1.001
    lo = np.minimum(o, prices) * 0.999
    vol = np.full((T, N), float(volume))
    bars = np.stack([o, hi, lo, prices, vol], -1)
    present = np.ones((T, N), bool); present[:5] = False
    x = np.zeros((T, N, 8), np.float32)
    t = np.arange(T, dtype=np.int64) * 60_000_000_000 + t0
    return SimpleNamespace(bars=bars, x=x, t=t, present=present,
                           symbols=[f"S{i}" for i in range(N)], date="2024-01-01")


def step_int(il, d, u):
    """Drive one IntLedger step like TradingEnv.step (no ATLAS)."""
    d = np.atleast_1d(np.asarray(d, np.int64))
    u = np.atleast_2d(np.asarray(u, "float64"))
    q = il.target(d, u)
    il.executing_action = il.pending_action.copy()
    il.executing_params = il.pending_params.copy()
    return il.advance(q, d, u)


def enter_action(symbol, kind=0):
    """Decision index for (symbol, action kind)."""
    return 1 + symbol * L.ACTIONS + kind


class IntegerLedger(unittest.TestCase):
    # ---- conservation / liquidation -------------------------------------------------
    def test_inventory_conservation_and_no_phantom(self):
        s = make_session(100 + np.cumsum(np.full((60, 2), 0.01), axis=0))
        il = L.IntLedger(s, C, [10000.0], 1, True); il.audit_enabled = True; il.audit_fills = []
        step = 0
        while not il.done:
            d = enter_action(0, 0) if step == 0 else 0           # buy S0 once, then hold to terminal
            m = il.mask()[0]
            if not m[d]:
                d = 0
            step_int(il, d, [0.5, 0.5, 0.5, 1.0])
            self.assertTrue((il.units >= 0).all(), "negative integer inventory")
            step += 1
        self.assertTrue((il.units == 0).all(), "not flat at terminal")
        # conservation: per (account,symbol) signed units sum to zero; no zero-unit fills
        net = {}
        for f in il.audit_fills:
            self.assertNotEqual(f["units"], 0, "phantom zero-unit fill recorded")
            net[(f["account"], f["symbol"])] = net.get((f["account"], f["symbol"]), 0) + f["units"]
        for k, v in net.items():
            self.assertEqual(v, 0, f"units not conserved for {k}: net {v}")

    def test_full_liquidation_exact(self):
        s = make_session(np.full((40, 1), 50.0))
        il = L.IntLedger(s, C, [5000.0], 1, True)
        step_int(il, enter_action(0, 0), [0.8, 0.5, 0.5, 1.0])    # big enter
        for _ in range(3):
            if il.done:
                break
            step_int(il, 0, [0, 0, 0, 1.0])
        held = int(il.units[0, 0])
        self.assertGreater(held, 0)
        # full exit (kind 3)
        if not il.done and il.mask()[0][enter_action(0, 3)]:
            step_int(il, enter_action(0, 3), [1.0, 0.5, 0.5, 1.0])
        while not il.done:
            step_int(il, 0, [0, 0, 0, 1.0])
        self.assertEqual(int(il.units[0, 0]), 0, "position not fully liquidated to zero units")

    # ---- one microshare -------------------------------------------------------------
    def test_one_microshare_is_genuine_not_dust(self):
        s = make_session(np.full((20, 1), 100.0))
        il = L.IntLedger(s, C, [10000.0], 1, True)
        il.units[0, 0] = 1                                        # exactly one microshare
        il.basis[0, 0] = 100.0
        a, g = il.state()
        self.assertTrue(il.mask()[0][enter_action(0, 2)], "held one-microshare not marked held (reduce)")
        self.assertEqual(int(il.units[0, 0]), 1)
        self.assertGreater(il.shares()[0, 0], 0.0)
        # a sub-microshare target never materializes as inventory
        il2 = L.IntLedger(s, C, [10000.0], 1, True)
        units = il2._to_units(np.array([[4e-7]]))                 # < half a microshare rounds to 0
        self.assertEqual(int(units[0, 0]), 0)
        units2 = il2._to_units(np.array([[1.0000004e-6]]))        # ~1 microshare + noise -> 1
        self.assertEqual(int(units2[0, 0]), 1)

    def test_whole_share_rounding(self):
        s = make_session(np.full((20, 1), 100.0))
        il = L.IntLedger(s, C, [10000.0], 1, False)
        u = il._to_units(np.array([[4.0 - 1e-15]]))               # ULP noise below 4 -> snapped to 4
        self.assertEqual(int(u[0, 0]), 4)
        self.assertEqual(int(il._to_units(np.array([[3.9999999]]))[0, 0]), 3)  # genuinely < 4 -> floor 3
        self.assertEqual(int(il._to_units(np.array([[3.4]]))[0, 0]), 3)

    # ---- accumulate / reduce --------------------------------------------------------
    def test_repeated_accumulate_reduce_basis(self):
        s = make_session(np.full((60, 1), 100.0), volume=1e9)
        il = L.IntLedger(s, C, [100000.0], 1, True); il.audit_enabled = True; il.audit_fills = []
        seq = [enter_action(0, 0), 0, enter_action(0, 1), 0, enter_action(0, 2), 0,
               enter_action(0, 1), 0]
        step = 0
        while not il.done:
            d = seq[step] if step < len(seq) else 0
            if not il.mask()[0][d]:
                d = 0
            step_int(il, d, [0.3, 0.5, 0.5, 1.0])
            self.assertTrue(np.isfinite(il.basis).all())
            self.assertTrue((il.basis >= 0).all())
            step += 1
        self.assertEqual(int(il.units[0, 0]), 0)
        rt, camp = ROUND_TRIPS(il.audit_fills, None, None)        # FIFO reconciles without error

    # ---- cash / buying power / fees -------------------------------------------------
    def test_cash_buying_power_reconciliation(self):
        s = make_session(100 + np.cumsum(np.full((50, 3), 0.02), axis=0))
        il = L.IntLedger(s, C, [25000.0], 1, True)
        step = 0
        while not il.done:
            d = enter_action(step % 3, 0) if step < 6 else 0
            if not il.mask()[0][d]:
                d = 0
            _, _, info = step_int(il, d, [0.2, 0.5, 0.5, 1.0])
            self.assertGreaterEqual(il.cash[0], -1e-7)
            self.assertGreaterEqual(il.buying_power[0], -1e-7)
            self.assertLessEqual(il.buying_power[0], il.cash[0] + 1e-7)
            step += 1
        # terminal equity == cash, and cash-initial == realized (ledger's own invariant already asserts)
        self.assertAlmostEqual(float(il.cash[0]), float(il.last_equity[0]), places=6)
        self.assertGreater(il.fees[0], 0.0, "fees should accrue from spread/slippage")

    def test_fees_scale_with_cost_multiplier(self):
        s = make_session(np.full((40, 1), 100.0), volume=1e9)
        fees = {}
        for mult in (1, 2):
            il = L.IntLedger(s, C, [50000.0], mult, True)
            step = 0
            while not il.done:
                d = enter_action(0, 0) if step == 0 else (enter_action(0, 3) if step == 3 else 0)
                if not il.mask()[0][d]:
                    d = 0
                step_int(il, d, [0.5, 0.5, 0.5, 1.0])
                step += 1
            fees[mult] = il.fees[0]
        self.assertGreater(fees[2], fees[1] * 1.5, "2x cost multiplier should roughly double fees")

    # ---- missing instruments --------------------------------------------------------
    def test_missing_mark_for_held_raises(self):
        prices = np.full((30, 2), 100.0)
        s = make_session(prices)
        il = L.IntLedger(s, C, [10000.0], 1, True)
        step_int(il, enter_action(0, 0), [0.5, 0.5, 0.5, 1.0])
        step_int(il, 0, [0, 0, 0, 1.0])                          # let it fill
        self.assertGreater(int(il.units[0, 0]), 0)
        s.bars[il.t - 1, 0, 3] = np.nan                          # knock out the mark for a held symbol
        with self.assertRaises(ValueError):
            il._mark(il._price(il.t - 1, 3))

    def test_untradable_symbol_not_bought(self):
        s = make_session(np.full((30, 2), 100.0))
        s.present[:, 1] = False                                  # S1 never tradable
        il = L.IntLedger(s, C, [10000.0], 1, True)
        m = il.mask()[0]
        # no buy action available for the untradable symbol
        for kind in range(L.ACTIONS):
            self.assertFalse(m[enter_action(1, kind)], f"untradable symbol action {kind} unexpectedly allowed")

    # ---- pending-order one-minute delay ---------------------------------------------
    def test_pending_order_delay(self):
        s = make_session(np.full((30, 1), 100.0), volume=1e9)
        il = L.IntLedger(s, C, [10000.0], 1, True)
        before = int(il.units[0, 0])
        step_int(il, enter_action(0, 0), [0.5, 0.5, 0.5, 1.0])   # queue buy at t
        self.assertEqual(int(il.units[0, 0]), before, "order executed same minute (no delay)")
        step_int(il, 0, [0, 0, 0, 1.0])                          # executes at next open
        self.assertGreater(int(il.units[0, 0]), 0, "delayed order never executed")

    # ---- drawdown halt --------------------------------------------------------------
    def test_drawdown_halt_blocks_and_liquidates(self):
        # A single symbol is capped at max_weight (0.2), so a crash on one name cannot breach the
        # 0.15 drawdown limit. Build ~0.95 exposure across 5 names, then crash all of them.
        T = 60
        N = 5
        prices = np.full((T, N), 100.0)
        prices[30:, :] = 55.0                                    # -45% crash across the whole book
        s = make_session(prices, volume=1e9)
        il = L.IntLedger(s, C, [10000.0], 1, True)
        step = 0
        while not il.done:
            # enter one fresh name every other minute until the crash
            d = 0
            if step < 20 and step % 2 == 0:
                sym = step // 2
                if sym < N:
                    d = enter_action(sym, 0)
            if not il.mask()[0][d]:
                d = 0
            step_int(il, d, [1.0, 0.5, 0.5, 1.0])               # max size per name
            step += 1
        self.assertTrue(bool(il.halted[0]), "drawdown halt never triggered on -45% book crash")
        self.assertGreaterEqual(int(il.risk_events[0]), 1)
        self.assertEqual(int(il.units.sum()), 0, "halted account not flat")

    # ---- protective exits -----------------------------------------------------------
    def test_protective_stop_fires(self):
        T = 40
        prices = np.full((T, 1), 100.0)
        prices[15:, 0] = 90.0                                    # drop past a tight stop
        s = make_session(prices, volume=1e9)
        il = L.IntLedger(s, C, [10000.0], 1, True)
        step = 0
        while not il.done:
            d = enter_action(0, 0) if step == 0 else 0
            if not il.mask()[0][d]:
                d = 0
            step_int(il, d, [0.5, 0.05, 0.9, 1.0])               # tight stop (param1 small)
            step += 1
        self.assertGreater(sum(il.exit_events[k] for k in ("stop", "trail", "target")), 0,
                           "no protective exit recorded on a sharp drop")

    # ---- participation / exposure / buying power ------------------------------------
    def test_participation_cap(self):
        s = make_session(np.full((30, 1), 100.0), volume=1000.0)  # tiny volume
        il = L.IntLedger(s, C, [1_000_000.0], 1, True)
        step_int(il, enter_action(0, 0), [1.0, 0.5, 0.5, 1.0])    # wants huge size
        step_int(il, 0, [0, 0, 0, 1.0])
        cap_units = il._to_units(np.array([[1000.0 * C["participation"]]]))[0, 0]
        self.assertLessEqual(int(il.units[0, 0]), int(cap_units),
                             "participation cap exceeded")

    def test_exposure_cap(self):
        s = make_session(np.full((40, 5), 100.0), volume=1e9)
        il = L.IntLedger(s, C, [100000.0], 1, True)
        step = 0
        while step < 12 and not il.done:
            d = enter_action(step % 5, 0)
            if not il.mask()[0][d]:
                d = 0
            step_int(il, d, [1.0, 0.5, 0.5, 1.0])                # try to max out each symbol
            e = il._mark(il._price(il.t - 1, 3))[0]
            exposure = (il.shares()[0] * il._price(il.t - 1, 3)).sum() / e
            # The cap is causal: buys are sized pre-fill on t-1 marks, so fees/impact produce a tiny
            # post-fill overshoot (identical behaviour to V11.1). Assert no gross violation.
            self.assertLessEqual(exposure, C["max_exposure"] + 0.01, "exposure grossly exceeded")
            step += 1

    def test_overflow_and_invalid_capital(self):
        s = make_session(np.full((10, 1), 100.0))
        il = L.IntLedger(s, C, [10000.0], 1, True)
        with self.assertRaises(OverflowError):
            il._to_units(np.array([[1e14]]))                      # 1e14 shares * 1e6 > INT64 max
        with self.assertRaises(ValueError):
            L.IntLedger(s, C, [-5.0], 1, True)

    # ---- resume / determinism -------------------------------------------------------
    def test_determinism(self):
        s = make_session(100 + np.cumsum(np.full((50, 3), 0.01), axis=0))
        def run():
            il = L.IntLedger(s, C, [10000.0, 50000.0], [1, 2], [True, False])
            rng = np.random.default_rng(0); step = 0; eq = None
            while not il.done:
                m = il.mask()
                d = np.zeros(il.B, np.int64)
                for b in range(il.B):
                    valid = np.flatnonzero(m[b])
                    nonhold = valid[valid > 0]
                    if nonhold.size and rng.random() < 0.5:
                        d[b] = int(nonhold[step % nonhold.size])
                u = np.tile([0.3, 0.5, 0.5, 1.0], (il.B, 1))
                q = il.target(d, u)
                il.executing_action = il.pending_action.copy(); il.executing_params = il.pending_params.copy()
                _, _, info = il.advance(q, d, u); eq = info["equity"]; step += 1
            return eq
        np.testing.assert_array_equal(run(), run())

    # ---- different batch sizes (fp64-agnostic ledger level) -------------------------
    def test_batch_split_equivalence(self):
        s = make_session(100 + np.cumsum(np.full((50, 4), 0.01), axis=0))
        configs = [(10000, 1, True), (50000, 2, False), (821, 1, True), (250000, 1, True)]
        decisions = {}
        # a fixed decision schedule independent of batching
        sched = {0: enter_action(0, 0), 2: enter_action(1, 0), 4: enter_action(2, 0)}
        def drive(sub, idx):
            il = L.IntLedger(s, C, [a for a, _, _ in sub], [k for _, k, _ in sub], [f for _, _, f in sub])
            step = 0; eq = None
            while not il.done:
                d = np.array([sched.get(step, 0) for _ in sub], np.int64)
                d = np.where([il.mask()[b][d[b]] for b in range(len(sub))], d, 0)
                u = np.tile([0.2, 0.5, 0.5, 1.0], (len(sub), 1))
                q = il.target(d, u)
                il.executing_action = il.pending_action.copy(); il.executing_params = il.pending_params.copy()
                _, _, info = il.advance(q, d, u); eq = info["equity"]; step += 1
            return {idx[i]: eq[i] for i in range(len(sub))}
        full = drive(configs, list(range(4)))
        half1 = drive(configs[:2], [0, 1]); half2 = drive(configs[2:], [2, 3])
        for i in range(4):
            ref = full[i]; got = (half1 | half2)[i]
            self.assertAlmostEqual(ref, got, places=9, msg=f"batch split changed account {i}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
