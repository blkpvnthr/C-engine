# §5 — Native Fractional-Quantity Risk Contract: Audit

**Verdict:** the profit-funded fractional path is risk-correct for the invariants that matter, with
one honestly-documented boundary that requires a native C++ change (out of scope here). No parallel
risk authority was introduced; the native C++ `RiskEngine` remains the sole pre-trade RISK evaluator.

## What the native interface actually accepts

Probed the compiled `_cengine_native` extension directly:

| field | type | meaning |
|-------|------|---------|
| `RiskRequest.quantity` | **`int`** (int64) | a whole-SHARE count |
| `RiskAccountState.position` | `int64` | whole shares |
| `max_order_quantity`, `max_long_position`, … | `uint64`/`int64` | whole shares |
| `_cengine_native.Quantity` (QUANTITY_SCALE = 1e9) | fixed-point | **exists (M11.4) but NOT wired into `RiskRequest`** |

**Conclusion:** the native risk intent is integer-shares. A *true* fractional native intent would
require wiring the existing native `Quantity` into `RiskRequest.quantity` and the engine's
position/limit arithmetic, then recompiling the extension. That is a native/production change and is
explicitly **out of scope** for this directive ("Do not deploy changes to active production
services"; "Preserve the native C++ RiskEngine as the sole authoritative risk evaluator"). It is
recorded here as the single remaining blocker for native fractional representation.

## Where each fractional invariant is actually enforced

| invariant | enforcement | fractional-exact? | evidence |
|-----------|-------------|-------------------|----------|
| Buying power | native engine via notional-equivalent 1-share intent (notional = frac×price) | yes, at equal notional | `test_fractional_gate.py` |
| Exposure cap | native engine (same device) + PEAO weight gate (§2) | yes, at equal notional | `test_fractional_gate.py`, `test_lifecycle_peao.py` |
| Price collar / staleness | native engine (quantity-independent) | yes | `test_risk_gate.py` |
| **Oversell / long-only** | **Python authority: `long_only_violation` + `PositionLedger`** | **yes, sub-share granular** | `test_fractional_risk_contract.py` |
| Partial liquidation remainder | `PositionLedger` fixed-point | yes, exact nanos | `test_fractional_risk_contract.py` |
| Quantity-dependent per-share cost | CTE / fill model (notional-based) | yes | `test_counterfactual.py` |

The notional-equivalent device is **exact** for buying-power, exposure, collar and staleness because
those are notional/price/time quantities, invariant to how the same notional is split into shares.
It is **not** a vehicle for sub-share *oversell* detection (a 1-share proxy cannot represent a 0.3-
share sell against a 0.5-share position) — but oversell/long-only is not delegated to the native
engine anyway: it is enforced fractional-exact by the shared `long_only_violation` invariant and the
authoritative `PositionLedger`, both of which operate on fixed-point `Quantity`. In the lifecycle
episode, sells are constructed as a fraction of (or the whole of) the current remaining quantity, so
oversell cannot arise by construction; the ledger is the belt-and-suspenders guarantee.

## Parity

Whole-share orders flow through the native engine unchanged (byte-identical to the pre-fractional
path — `test_fractional_gate.py::test_whole_quantity_path_unchanged_when_no_fractional`). Fractional
orders reduce to a whole-share-equivalent notional intent, so there is no second risk code path to
keep in parity — the native engine evaluates one representation.

## Update — native fractional contract IMPLEMENTED (Workstream B, local Apple Silicon build)

The blocker below is **RESOLVED** for local development. The native `RiskRequest`/`RiskAccountState`/
`RiskResult` now carry optional fixed-point nano-unit fields (`quantity_nanos`, `position_nanos`,
`projected_position_nanos`) plus an optional `long_only` flag; all default to 0/false so **every
existing whole-share caller is byte-identical** (the whole-share code path is untouched and a
dispatched `validate_fractional` path runs only when a fractional field is set). The fractional path
computes notional and projected position in 128-bit integer intermediates (**no floating point**),
applies quantity/notional/position limits in nano-units, and enforces optional native long-only /
oversell rejection. Rebuilt locally (`pip install -e .`, exit 0). Verified by
`tests/test_native_fractional_risk.py`: whole-share backward compatibility, exact fractional
accounting, **Python/C++ differential parity** (int shares == same quantity in nanos), long-only
oversell rejection, and fractional buying-power limits. The notional-equivalent device is retained
only as a fallback; the certified fractional contract is now the native nano-unit path.

- Deployment: the rebuilt binary is **local only** — NOT deployed to active OCI services (production
  isolation preserved; recovery tag `pre-native-fractional-local`).

## Remaining work

- Rewire `SimulatedRiskGate` / `NativeRiskAdapter` to pass `quantity_nanos` through to the native
  engine (replace the notional-equivalent device in the simulation path with the native contract).
- Benchmark on Apple Silicon + validate Linux ARM64 portability in an isolated build.
- Concurrent pending-order fractional reservations (part of the §6 minute-level kernel).
