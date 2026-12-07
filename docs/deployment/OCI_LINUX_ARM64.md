# C-Engine — OCI Linux ARM64 Deployment (Ubuntu 24.04 / Python 3.11)

Reproducible install, service management, and upgrade procedure for the C-Engine
trading runtime on an Oracle Cloud (OCI) **ARM64 / AArch64** instance.

| Target | Value |
| --- | --- |
| OS | Ubuntu 24.04 LTS (ARM64 / AArch64) |
| CPU / RAM / swap | 3 cores / 17 GiB / 4 GiB |
| Python | **3.11** (see FinVADER note below) |
| Repository | `/opt/cengine` |
| Virtualenv | `/opt/cengine/.venv` |
| Service user | `ubuntu` |
| Credentials | `/opt/cengine/.env` (mode `0600`, never committed) |

The native extension builds **CPU-only** on Linux — Apple Metal is absent and
`xcrun metal` is not found, so `CENGINE_COMPILE_METAL` defaults OFF. The discovery
pipeline runs on the validated CPU reference path (`screen_market_cpu`,
`technical_features_cpu`, `market_breadth_cpu`, `compact_entry_candidates_cpu`,
`rank_scores_cpu`); GPU acceleration is simply not applicable and certification
reports the Metal checks `NOT_APPLICABLE` rather than failing.

> **FinVADER / Python 3.11 requirement.** The sentiment tier depends on
> `finvader` (1.0.4), which declares `Requires-Python: ">=3.8,<3.12"` — it has **no
> wheel for Python 3.12+** and will fail to install there. Ubuntu 24.04 ships
> Python 3.12 by default, so the deployment **must** use Python 3.11 (matching the
> project's `requires-python = ">=3.11"`). Install it explicitly (`deadsnakes` PPA
> or `uv`/`pyenv`) and build the venv from that interpreter.

---

## 1. Reproducible install

```bash
# --- system toolchain (as ubuntu, with sudo) --------------------------------
sudo apt-get update
sudo apt-get install -y git cmake ninja-build build-essential \
     software-properties-common
# Python 3.11 (Ubuntu 24.04 default is 3.12 — FinVADER needs <3.12)
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt-get update
sudo apt-get install -y python3.11 python3.11-venv python3.11-dev

# --- repository ------------------------------------------------------------
sudo mkdir -p /opt/cengine && sudo chown ubuntu:ubuntu /opt/cengine
git clone <your-remote> /opt/cengine
cd /opt/cengine

# --- virtualenv + build the CPU-only native extension ----------------------
python3.11 -m venv /opt/cengine/.venv
source /opt/cengine/.venv/bin/activate
python -m pip install --upgrade pip pybind11 scikit-build-core
# Editable install triggers the CMake/pybind11 native build (Metal auto-OFF).
pip install -e '.[dev,scan,learning,research,sentiment]'

# --- credentials (never committed; mode 0600) ------------------------------
install -m 600 /dev/null /opt/cengine/.env
$EDITOR /opt/cengine/.env   # ALPACA_API_KEY/SECRET_KEY (acct01), *_KEY2 (acct02), ALPACA_TRADING_BASE_URL
```

### Verify the build before installing services

```bash
cd /opt/cengine
python -c "import _cengine_native as n; print('metal_available=', n.metal_available)"   # -> False on Linux
python scripts/verify_native_portability.py        # CPU contract + backend-aware certification
pytest -q -m "not live"                            # full offline regression suite
```

`verify_native_portability.py` must print `OK: native portability verified` with
`backend : cpu` and `metal/parity=not_applicable/not_applicable`.

---

## 2. Services

Three systemd units (templates in `deploy/systemd/`, rendered to
`/etc/systemd/system/` by `scripts/cengine_systemd.sh`):

| Unit | Runs | Mode | Default |
| --- | --- | --- | --- |
| `cengine-runtime` | `python -m cengine.runtime run` | research + governance, **no orders** | enabled on `enable` |
| `cengine-account01` | `trade.py --paper` | **paper** (primary) | enabled on `enable` |
| `cengine-account02` | `trade2.py --live` | **live** (secondary) | **INERT / gated** |

Independence is preserved exactly as on macOS: distinct identities, per-account
credentials (`CENGINE_ACCOUNT`, fail-closed, no fallback), own logs, own
lifecycle, own state/persistence namespaces, own writable `HOME`/cache dirs, and
the engine's single-instance lock + exclusive ownership lease prevent duplicate
execution. Each unit sets `PYTHONPATH=/opt/cengine` (cwd-independent imports),
repo-local `HOME`/`XDG_CACHE_HOME`/`NLTK_DATA` (so matplotlib/HuggingFace/NLTK
work under `ProtectHome=yes`/`ProtectSystem=strict`), and bounded BLAS/OpenMP
threads for the 3-vCPU box (research = 2, each trader = 1). Research yields CPU to
the traders (`CPUWeight` 30 vs 100) and every unit is memory-bounded (`MemoryMax`
4 + 6 + 6 GiB = 16 GiB < 17 GiB, with 4 GiB swap headroom) so no service can
starve the order path.

### Install → enable → activate (three separate phases)

```bash
# 1. INSTALL — render units, create+chown runtime dirs, pre-provision NLTK data.
#    Does NOT enable or start anything. Fatal if the venv interpreter or any unit
#    template is missing.
sudo scripts/cengine_systemd.sh install  --confirm
# 2. ENABLE — boot persistence for runtime + account01 only (account02 never).
sudo scripts/cengine_systemd.sh enable   --confirm
# 3. START  — start runtime + account01 (paper).
sudo scripts/cengine_systemd.sh start    --confirm

     scripts/cengine_systemd.sh status                # read-only
     scripts/cengine_systemd.sh validate              # offline readiness — FATAL on failure, never trades
     scripts/cengine_systemd.sh preflight             # pre-cutover: no stray/Mac runtime, lease check
     scripts/cengine_systemd.sh logs account01        # journalctl -u cengine-account01
sudo scripts/cengine_systemd.sh restart  --confirm
sudo scripts/cengine_systemd.sh stop     --confirm
```

Every mutating command requires `--confirm`; the script only ever touches
`cengine-*.service` units. Installation chowns `logs/`, `state/`, `data/runtime/`
and the repo-local `HOME`/cache/`NLTK_DATA` dirs to the service user so a `sudo`
install never leaves them root-owned and unwritable.

### account02 LIVE activation (operator opt-in only)

account02 is installed **disabled** and additionally gated by a
`ConditionPathExists` sentinel, so installing, enabling, or even
`systemctl start`-ing it is a no-op until an operator explicitly authorizes it.
`activate-live` first runs a **read-only live endpoint + broker-identity
verification** (`scripts/verify_account_endpoint.py`) and refuses to authorize
unless `ALPACA_TRADING_BASE_URL` is the live endpoint and the secondary
credentials authenticate to the **expected** live account:

```bash
# Only after successful paper validation, reconciliation + explicit authorization.
# Optionally pin the expected broker account number:
export CENGINE_ACCOUNT02_EXPECTED_ACCOUNT=<live-account-number>
sudo scripts/cengine_systemd.sh activate-live   --confirm   # verifies endpoint+identity, writes sentinel, enables+starts
sudo scripts/cengine_systemd.sh deactivate-live --confirm   # stop + disable + remove sentinel
```

`trade.py` independently refuses `--live` unless `ALPACA_TRADING_BASE_URL` is the
live endpoint — live execution requires the sentinel, live credentials, AND the
identity check.

### Rollback

```bash
sudo scripts/cengine_systemd.sh rollback --confirm   # stop + disable + remove all 3 units (keeps logs/state/data)
```

---

## 3. OCI upgrade (pull → rebuild native extension → verify)

```bash
cd /opt/cengine
sudo scripts/cengine_systemd.sh stop --confirm        # quiesce (releases ownership leases)
git fetch origin && git checkout main && git pull --ff-only

source /opt/cengine/.venv/bin/activate
# REQUIRED: recompile the native extension (CMake/pybind11) against the new source.
pip install -e '.[dev,scan,learning,research,sentiment]'
# Force a clean native rebuild if cached: rm -rf build/ _skbuild/ && pip install -e . --no-build-isolation

# ---- post-install verification (MUST pass before restart) ----
python -c "import _cengine_native as n; assert n.metal_available is False"
python scripts/verify_native_portability.py
pytest -q -m "not live"

sudo scripts/cengine_systemd.sh install --confirm     # re-render units + re-chown dirs (safe to re-run)
sudo scripts/cengine_systemd.sh start   --confirm     # runtime + account01 (paper); already enabled
     scripts/cengine_systemd.sh status
```

Restart account02 (if it was live) only after the above verification, a fresh
reconciliation, and a fresh explicit `activate-live --confirm` (re-runs the live
endpoint/identity check).

---

## 4. Logging & troubleshooting

```bash
journalctl -u cengine-runtime   -f          # live tail
journalctl -u cengine-account01 -n 200
journalctl -u cengine-account02 --since today
systemctl status cengine-account01
```

- **`_cengine_native` import error / missing `screen_market_cpu`** → native
  extension not rebuilt after pull: re-run `pip install -e .` and
  `scripts/verify_native_portability.py`.
- **`native.module NOT_CERTIFIED`** → a required CPU export is missing (hard
  failure). Rebuild; do not start services.
- **account02 won't start** → expected unless `state/account02/LIVE_AUTHORIZED`
  exists (`activate-live --confirm`) and `ALPACA_TRADING_BASE_URL` is live.
- **Memory pressure** → confirm `MemoryMax` ceilings with
  `systemctl show -p MemoryMax cengine-account01`; the three units are sized to
  fit 17 GiB + 4 GiB swap.

---

## 5. Historical data recovery (1-minute bar gaps)

`scripts/oci_data_recovery.sh` reconciles the acquisition universe against the
canonical trading universe (`universe.txt`), refreshes missing historical 1Min
bars via the supported Alpaca **SIP** path, and validates the lakehouse. It is
**append-only and checkpoint-resumable** — existing data, models and checkpoints
are preserved; nothing is deleted. Indicator warm-up then happens automatically
on engine (re)start from the now-complete lakehouse.

```bash
scripts/oci_data_recovery.sh                 # DRY-RUN: gap report + universe reconcile (read-only)
scripts/oci_data_recovery.sh --confirm       # + fetch missing 1Min bars, then validate DuckDB + quality
#   optional: --start 2026-11-15T00:00:00Z   (defaults to ~21 days back, covering the 6-16 day gaps)
```

The symbols file parses identically to the trading engine (`universe.txt`'s
quoted comma-separated form, one-per-line, or comma-separated all work) — the
canonical universe is no longer mis-read as a single token.

Prevents decisions on stale data: the engine's `ExecutionEligibility`/feed-age
gates refuse to act on insufficient or stale bars, and the re-run gap report must
show the canonical universe fully covered before the paper instance is started.

### Duplicate idempotency & reversible remediation (bars + event streams)

Two duplicate classes are handled, both idempotent on read and reversibly
remediated on disk:

* **market_bars** — natural key `(symbol_id, timeframe, event_timestamp_ns)`.
* **bronze event streams** — `event_id`, now **account-aware** (the id includes
  account + symbol, so the same logical event on two accounts never collides and
  symbol-distinct decisions no longer alias). The ingestion sink is idempotent
  (identical re-persists skipped) and quarantines true `event_id` conflicts.

Reads are idempotent via the DuckDB dedup views, and `cengine.lakehouse quality`
reports `bar_key_uniqueness` + per-dataset `pk_uniqueness`. Physical compaction is
reversible (originals backed up, never deleted; source journals untouched):

```bash
scripts/lakehouse_remediate_bars.py                   # DRY-RUN: duplicate bars
scripts/lakehouse_remediate_bars.py --confirm         # compact (reversible)   / --restore <run_tag>
scripts/lakehouse_remediate_events.py                 # DRY-RUN: duplicate event_ids per dataset
scripts/lakehouse_remediate_events.py --confirm       # dedup + quarantine conflicts (reversible) / --restore <run_tag>
```

After remediation, `cengine.lakehouse quality` exits 0 with no bypass flag.

## 6. Operational acceptance

`scripts/oci_acceptance.sh` runs every acceptance check that does not place an
order (native certification, systemd unit verification, lakehouse validation,
**read-only broker positions/orders for BOTH accounts**, offline readiness, and
the endpoint/identity + lease preflight), then prints the operator-gated runtime
steps. It exits non-zero if any automatable check fails.

```bash
scripts/oci_acceptance.sh        # read-only + offline battery; no services started, no live order
```

Account01 execution state is recovered from the migrated journal on engine start
(`execution_recovery` in the journal); account02 broker positions are reconciled
**without inventing strategy ownership** (`PositionBook.replace_from_broker` keeps
the unattributed residual as a fixed baseline). account02 is activated LIVE only
after successful reconciliation and explicit authorization.

## 7. Consolidated OCI deployment sequence (cengine-oci-deploy-v2)

Run as `ubuntu` on the OCI box, in order. Nothing places a live order until the
final `activate-live` (which re-verifies the live endpoint + identity read-only).

```bash
cd /opt/cengine

# -- 1. FAST-FORWARD SYNCHRONIZATION ------------------------------------------
git fetch origin && git checkout main && git pull --ff-only     # -> cengine-oci-deploy-v2

# -- 2. PYTHON INTERPRETER ACCESSIBILITY (ProtectHome correction) --------------
#    If the venv's base interpreter lives under /home (e.g. pyenv), either rebuild
#    the venv from a system interpreter (preferred, no home dependency):
#        python3.11 -m venv /opt/cengine/.venv && source .venv/bin/activate
#        pip install -e '.[dev,scan,learning,research,sentiment]'
#    or rely on the installer's auto BindReadOnlyPaths drop-in (step 6), which
#    exposes only the interpreter read-only while keeping ProtectHome=yes.
python -c "import sys; print('base_prefix:', sys.base_prefix)"   # confirm NOT under /home for the simplest config

# -- 3. DEPENDENCY UPDATES ONLY WHERE NECESSARY + native recompile -------------
source /opt/cengine/.venv/bin/activate
pip install -e '.[dev,scan,learning,research,sentiment]'         # recompiles the CPU-only native ext

# -- 4. LAKEHOUSE REMEDIATION (dry-run, then confirmed repair if needed) -------
scripts/lakehouse_remediate_bars.py                              # DRY-RUN: report duplicate bars
scripts/lakehouse_remediate_bars.py --confirm                    # only if duplicates found (reversible)
scripts/lakehouse_remediate_events.py                            # DRY-RUN: report duplicate event_ids
scripts/lakehouse_remediate_events.py --confirm                  # dedup + quarantine conflicts (reversible)
#   => after this, `python -m cengine.lakehouse quality` exits 0 with NO bypass flag

# -- 5. NATIVE CERTIFICATION ---------------------------------------------------
python scripts/verify_native_portability.py                      # backend=cpu, all 26 CPU symbols
pytest -q -m "not live"                                          # full offline regression suite

# -- 6. BROKER IDENTITY + RECONCILIATION CHECKS (read-only) + NO-MAC preflight -
#    On the Mac first: scripts/uninstall_runtime_service.sh ;
#                      scripts/account02_service.sh shutdown --confirm
scripts/cengine_systemd.sh preflight                             # local procs + per-account endpoint/identity/lease
CENGINE_ACCOUNT=account01 python trade.py --status               # account01 broker positions/orders (read-only)
python trade2.py --status                                        # account02 broker positions/orders (read-only)

# -- 7. SYSTEMD INSTALL + NAMESPACE VERIFICATION -------------------------------
sudo scripts/cengine_systemd.sh install --confirm                # render + chown + interpreter drop-in (no start)
sudo scripts/cengine_systemd.sh enable  --confirm                # boot persistence: runtime + account01 only
systemctl cat cengine-runtime cengine-account01 cengine-account02 | \
  grep -E 'CENGINE_ACCOUNT|WorkingDirectory|EnvironmentFile|ConditionPathExists'   # verify per-account namespaces

# -- 8. OPERATIONAL ACCEPTANCE (read-only + offline; propagates data-quality errors)
scripts/oci_acceptance.sh

# -- 9. PERSISTENT RESEARCH + PAPER SERVICE ACTIVATION -------------------------
sudo scripts/cengine_systemd.sh start --confirm                  # runtime (research) + account01 (paper)
scripts/cengine_systemd.sh status
journalctl -u cengine-account01 -n 200 | grep -E 'RECONCIL|READY|execution_recovery'
journalctl -u cengine-account01 -f                               # bars -> candidates -> risk gate -> paper fills

# -- 10. SEPARATE, EXPLICITLY-AUTHORIZED LIVE SERVICE ACTIVATION ---------------
#    Only after successful reconciliation + explicit production authorization:
export CENGINE_ACCOUNT02_EXPECTED_ACCOUNT=<live-account-number>
sudo scripts/cengine_systemd.sh activate-live --confirm          # re-verifies live endpoint+identity, then starts

# -- 11. RESTART + REBOOT VERIFICATION ----------------------------------------
sudo systemctl restart cengine-runtime cengine-account01 && scripts/cengine_systemd.sh status
sudo reboot
#    after reboot: enabled services auto-start; account02 stays gated by its sentinel.
scripts/cengine_systemd.sh status                                # runtime + account01 active; account02 per authorization
```

Rollback at any point: `sudo scripts/cengine_systemd.sh rollback --confirm`
(stops/disables/removes units + drop-ins; keeps `logs/`, `state/`, `data/`).
