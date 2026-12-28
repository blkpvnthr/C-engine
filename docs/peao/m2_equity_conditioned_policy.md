# PEAO-M2 — Equity-Conditioned Strategy Policies

**Status: IMPLEMENTATION COMPLETE (abstraction + continuous mapping + durable per-account
registry). Coefficients are safe defaults; they are optimized out-of-sample in M4 — M2 makes
no performance claim.**

Modules: `cengine/peao/policy.py`, `cengine/peao/policy_registry.py`.
Tests: `tests/test_peao_policy.py` (7), `tests/test_peao_policy_registry.py` (6) — **13 passing**.
Closes reconciliation gaps **G1** (equity conditioning) and **G7** (policy abstraction); extends
**G2** (per-account) and **G6** (constraint-aware).

---

## 1. The abstraction (directive §5)

`EquityConditionedPolicy` is a per-account, independently-versioned policy that maps a
**continuous** function of portfolio equity onto bounded trading parameters —
explicitly **not** hardcoded account-size tiers (the directive forbids
`equity < $1,000 = Strategy A`). M2 establishes the machinery over the equity axis; later
milestones widen the conditioning domain to the full directive vector (buying power, regime,
execution quality, risk budget, …) and optimize the coefficients.

`resolve(equity) -> ResolvedPolicy` produces concrete parameters:

| Parameter | Mapping (log-equity, $100 → $100k) | Mandatory clamp |
|---|---|---|
| `max_concurrent_positions` | lerp 1 → 10, **non-decreasing** in equity | ≥ 1 |
| `max_position_weight` | lerp 0.20 → 0.05, **non-increasing** in equity | ≤ `MandatoryConstraints.max_position_weight` (0.20) |
| `cash_reserve_fraction` | lerp (default flat 0.0) | ≥ 0 |
| `target_capital_utilization` | `1 − cash_reserve` | ≤ `max_gross_exposure` (1.0) |
| `signal_confidence_threshold` | lerp (default flat 0.5) | — |

`recommends_fractional(equity, typical_price)` is the one economically-grounded behavior,
inherited from the **verified M1 mechanism**: it resolves the per-position weight at `equity`
and returns `True` exactly when whole-share quantization at `typical_price` would exclude the
position or exceed a small cash-drag threshold. So a \$821 account on a \$500 name →
`True` (fractional indicated); a \$100k account → `False`.

### Structural invariants (what the tests prove — not performance)

1. **Continuous** in equity: a \$1 change never jumps a continuous parameter (no tier cliffs).
2. **Monotone where economically unambiguous**: position count ↑, per-position weight ↓ as
   equity grows (small accounts are *forced* to concentrate — fewer feasible whole-share names).
3. **Mandatory-clamped**: a tighter injected hard limit always wins over the mapping.
4. **Fractional grounding**: tied to the M1 constraint model, not a guess.
5. **Deterministic**.

A float-robustness bug was found and fixed under TDD while wiring this: whole-share flooring now
tolerates a float-epsilon shortfall below an exact share boundary (`floor(x + 1e-9)`), so IEEE-754
rounding never silently drops a whole share.

## 2. The registry (directive §5/§7/§11)

`PolicyRegistry(root)` persists each account's versioned policy history under
`<root>/peao/policies/<account_id>.json`:

- **Durable + atomic** — temp-file + `fsync` + `os.replace`; no partial file is ever visible and
  no temp file survives.
- **Account-isolated** — a per-account file and an independent version counter; no account can
  read or clobber another's policy. `account_id` is validated against `^[A-Za-z0-9_-]{1,64}$`
  (no path traversal).
- **Restart recovery** — a fresh registry over the same root recovers prior state exactly and
  continues the version counter.
- **Governance only** — holds candidate/active policies; submits no orders, grants no financial
  authority. Live activation stays an M7 operator gate; PEAO ships default-OFF / shadow-only.

## 3. Boundary

M2 is a pure policy *abstraction and store*. It is **not yet wired** into `trade.py`'s
`QuantityPolicy` seam (that runtime integration is M8, default-OFF behind a per-account feature
flag). The mandatory risk constraints are injected, never redefined — the native C++ `RiskEngine`
remains the sole financial authority. The coefficients here are conservative defaults whose
economic value is unproven until M4 evaluates them out-of-sample on the multi-equity lab (M3).
