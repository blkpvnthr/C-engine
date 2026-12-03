# Stage 8 — Concurrency, Fault-Injection & Soak Results (convergence §12)

**Nature of evidence:** MOCKED / in-process deterministic integration over the real
isolation primitives. **This is engineering validation, NOT live-provider validation** — no
network, no brokerage, no real two-OS-process soak. Live-provider concurrency (real SIP/BOATS
sockets, two launchd processes) remains operator-gated (G12/G13 live).

**Suite:** `tests/multi_account/test_stage8_concurrency.py` — 10 tests, all passing.
**Measured (this harness, Python 3.11, single host):**
| test | duration |
|---|---|
| soak loop (4000 idempotent DuckDB writes: 2000 + 2000 replay) | 2.77s |
| concurrent writes to two separate account DBs (2 threads × 100) | 0.14s |
| independent DuckDBs + cross-account write rejection | 0.08s |
| restart recovery after reopen | 0.02s |
| (remaining 6 logic tests) | < 0.02s each |
| **total** | **3.33s** |
**Observed failures:** 0. Soak event volume: 2000 inserted + 2000 idempotent-skipped (count stable at 2000).

## Scenarios validated
| Scenario | Result |
|---|---|
| Distinct brokerage accounts (two InstanceConfigs) | isolated creds/paths/db ✅ |
| Same account via different API keys | one ownership lock → 2nd excluded (`conflict_live_owner`) ✅ |
| Different accounts concurrent ownership | both acquire ✅ |
| Independent per-account DuckDBs | writes isolated; cross-account write rejected (ValueError) ✅ |
| Concurrent writes to separate account DBs | 2 threads, separate files, no contention/corruption ✅ |
| Feed entitlement asymmetry | acct01 SIP, acct02 IEX fallback (both execution-grade) ✅ |
| Transition fault injection | verify-step failure → fail-closed SUSPENDED; healthy transition recovers ✅ |
| Duplicate / out-of-order events | aggregator deterministic; dup suppressed; time-ordered OHLCV ✅ |
| Interrupted persistence → restart recovery | reopen → `ambiguous_submissions()`=[open1], `is_known` survives ✅ |
| Idempotent soak (restartability) | 4000 writes → count stable 2000 ✅ |

## Not yet executed here (documented, next)
- Metal GPU resource contention under two concurrent processes (covered by audit §5.12
  analysis — analytics-only, CPU fallback — but not exercised in this mocked suite).
- Overnight session rollover + DST across a live two-process soak (trade-date logic unit-
  tested in `test_overnight.py`; end-to-end soak needs the live runtime).
- Real two-OS-process launch (`trade.py` + `trade2.py`) — operator-gated activation.

Reassessment: the previously-passed isolation gates (G4/G5/G6) hold under this integrated
harness; G13/G19 remain PARTIAL pending live two-process + Metal-contention evidence.
