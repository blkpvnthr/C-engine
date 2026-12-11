# PEAO-M9 — OCI & Native Computational Performance

**Status: LOCAL HOT-PATH BENCHMARKS COMPLETE (PEAO is non-blocking). OCI host inspection and
resource budgets are EXTERNAL and honestly not measured here.**

Artifact: `reports/peao/m9_benchmarks.json`.

## 1. Measured hot-path latency (this dev host)

| Operation | Latency | Notes |
|---|---:|---|
| `EquityConditionedPolicy.resolve` | **0.97 µs** | per policy lookup |
| `recommends_fractional` | 1.79 µs | includes the constraint-impact calc |
| `build_equity_observation` | 0.37 µs | RL observation |
| inner `quantity_for` (reference) | 0.054 µs | the raw engine sizing call |
| shadow-**OFF** `quantity_for` | 0.099 µs | **+0.045 µs** vs raw — negligible |
| shadow-**ON** `quantity_for` | 3.16 µs | includes the recommendation record |
| attribution over 11,276 records | 3.45 ms | one-shot, off the trading loop |

## 2. Trading-loop impact

The baseline regression's perf test measures a simulated-broker trading-loop median of **~2.5 ms**.
PEAO policy lookup (0.97 µs) is **~0.04% of that budget — roughly a 2,600× headroom** — and the
shadow decorator in its default-OFF state adds ~0.045 µs (statistical noise). **PEAO policy lookup
is non-blocking on the trading loop.** Optimization itself (M4 search, M3 sweeps) runs
asynchronously off-loop under the M7 scheduler/trigger logic and never sits in the order path.

## 3. What is external / not measured (honest)

- **OCI ARM64 host** CPU/memory headroom, the `cengine-account01/02/runtime/gateway` systemd
  service contracts, and live host resource pressure — require inspecting the production host and
  are out of scope for this local run (directive §12 says to inspect the real host before setting
  budgets; that host is not reachable here).
- **Bounded worker pools / CPU budgets / backpressure / job queue** for the async optimizer — the
  decision logic exists (M7 `triggers`), but a production worker-pool with memory-aware scheduling
  and graceful cancellation on the OCI host is remaining work.
- **Native/CPU numerical parity** for any Metal-accelerated PEAO path — PEAO's current components
  are pure-Python/numpy (no new native kernels), so the existing Metal-gating parity contract is
  untouched; no new parity surface was introduced.

## 4. Conclusion

On the measurable axes, PEAO is comfortably non-blocking and adds no meaningful trading-loop
latency in its default-OFF and shadow modes. The OCI deployment budgets, systemd integration, and
async worker-pool hardening are the genuine remaining M9 work and depend on the production host.
