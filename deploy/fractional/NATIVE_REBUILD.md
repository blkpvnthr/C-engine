# Box Native Rebuild — fractional-shares `_cengine_native` (OCI ARM64)

**Purpose.** The OCI host `cengine` runs an `_cengine_native` extension built from
`origin/main`, which predates the native fractional-quantity risk contract
(commit **`539da6e`** — "Workstream B (§7-10): native C++ fractional-quantity risk
contract", *not* reachable from `origin/main`). Its `RiskRequest` has **no**
`quantity_nanos` and **no** `long_only` field. Before fractional trading can go
live on the box, the box's `_cengine_native` must be rebuilt from the
`feature/fractional-shares` native source so those fields exist and the native
RiskEngine remains the sole pre-trade authority over fractional size.

This runbook covers the **native rebuild only** — the safe, reversible
prerequisite. It does **not** enable fractional trading by itself; that is a
separate, explicitly-gated activation (§8). Every box command is run **by the
operator** (SSH to a live-trading host is the operator's switch); nothing here is
executed automatically.

---

## 0. Safety contract (read first)

- **Backward-compatible by construction.** The new native defaults
  `quantity_nanos = 0` and `long_only = false`. With `quantity_nanos == 0` the
  engine uses the integer `quantity` exactly as before, so a box running the new
  `.so` with the gate **OFF** is **byte-identical** to today. Installing the
  rebuilt native therefore carries no behavioural change on its own.
- **`CENGINE_FRACTIONAL` stays OFF** through this entire runbook. Fractional is
  only exercised in §8, and only on **account01 (paper)** first.
- **account02 is LIVE real money and is NOT touched.** No step restarts it. The
  restart command used here (`cengine_systemd.sh restart`) targets only
  `SAFE_UNITS = {cengine-runtime, cengine-account01}`. Going fractional on
  account02 is a later decision gated behind `activate-live` and an explicit
  operator authorization after a paper soak.
- **Risk authority is preserved.** The rebuild changes only how size is
  *expressed* (nano-units); the C++ RiskEngine remains the sole approver. No risk
  threshold, exposure limit, or circuit breaker is altered.
- **The live checkout is not overwritten.** We stage source into a scratch dir
  and swap only the compiled `.so`. The running Python source under
  `/opt/cengine` is left alone (fractional Python code is deployed separately in
  §8, and is itself gated OFF by default).

If any verification step (§4, §6) fails, **stop** and roll back (§9). Do not
restart a trading unit against an unverified native module.

---

## 1. Source provenance

| Item | Value |
|---|---|
| Branch | `feature/fractional-shares` @ `643ad78` (LOCAL — **not pushed**) |
| Native contract commit | `539da6e` (not on `origin/main`) |
| Native source files | `bindings/python_bindings.cpp`, `risk/risk_engine.cpp`, `risk/risk_engine.hpp`, `quantity/quantity.hpp`, `CMakeLists.txt` |
| New `RiskRequest` fields | `quantity_nanos` (int64, nano-units, scale 1e9; non-zero authoritative), `long_only` (bool) |
| Build backend | scikit-build-core ≥ 0.10 + pybind11 ≥ 2.12 (CMake + Ninja) |

Because the branch is unpushed, §3 offers two staging paths: push→fetch (operator
decision) **or** rsync of the native subtree.

---

## 2. Pre-flight (read-only — no changes)

Run on the box. These prove the gap and pin down the exact venv + artifact path
so later steps target the right file.

```bash
# 2a. Which interpreter does the live paper unit actually use? (authoritative venv)
systemctl cat cengine-account01 | grep -E 'ExecStart|WorkingDirectory'
#   -> e.g. ExecStart=/opt/cengine/.venv/bin/python trade.py --paper
VENV_PY=/opt/cengine/.venv/bin/python        # set from the line above

# 2b. Where is the CURRENTLY-INSTALLED native .so, and does it LACK the contract?
"$VENV_PY" - <<'PY'
import _cengine_native as n
print("installed .so :", n.__file__)
print("metal_available:", getattr(n, "metal_available", "?"))   # expect False on ARM64/CPU
r = n.RiskRequest()
print("has quantity_nanos:", hasattr(r, "quantity_nanos"))       # expect False (pre-rebuild)
print("has long_only     :", hasattr(r, "long_only"))            # expect False (pre-rebuild)
PY

# 2c. Toolchain present? (build as the SERVICE USER so the ABI matches the venv)
cmake --version && ninja --version && c++ --version
"$VENV_PY" -c "import pybind11,sys; print('pybind11', pybind11.__version__); print('py', sys.version)"
```

Record the installed `.so` path from 2b — it is the **install + backup target**
in §5. On ARM64/Py3.11 it is typically
`.../site-packages/_cengine_native.cpython-311-aarch64-linux-gnu.so`.

If 2b shows `has quantity_nanos: True`, the box native **already** has the
contract — skip to §6 (verify) and §7 (restart); no rebuild is needed.

---

## 3. Stage the fractional native source (scratch — do NOT overwrite the live checkout)

Pick **one** path. Target a scratch dir, e.g. `/opt/cengine-build/fractional`.

**Path A — push + fetch (operator pushes the branch first).**
```bash
# (operator, from the dev machine) git push origin feature/fractional-shares
# then on the box:
sudo install -d -o $USER -g $USER /opt/cengine-build
git clone --no-checkout /opt/cengine /opt/cengine-build/fractional   # local mirror for speed
cd /opt/cengine-build/fractional
git remote set-url origin <origin-url> && git fetch origin feature/fractional-shares
git checkout 643ad78    # detached; scratch tree only
```

**Path B — rsync the native subtree (no push).** From the dev machine, copy only
what the native build needs (leaves the live checkout untouched):
```bash
# from the worktree root on the dev machine:
rsync -av --relative \
  CMakeLists.txt bindings/ risk/ quantity/ cmake/ pyproject.toml scripts/ \
  cengine@... :/opt/cengine-build/fractional/
# (include cmake/ and any other dirs CMakeLists.txt references; scripts/ brings
#  check_nometal_build.sh + verify_native_portability.py + the nometal shim)
```

After staging, confirm the contract source is present:
```bash
grep -l quantity_nanos /opt/cengine-build/fractional/risk/risk_engine.hpp \
                       /opt/cengine-build/fractional/bindings/python_bindings.cpp
```

---

## 4. Build Metal-OFF into a scratch build dir

The box is CPU-only (no Metal), so build exactly the Metal-disabled path. The
repo's `scripts/check_nometal_build.sh` already encodes this; run it against the
**service venv** so the resulting ABI matches:

```bash
cd /opt/cengine-build/fractional
CENGINE_VENV_PYTHON="$VENV_PY" scripts/check_nometal_build.sh
```

That script configures `-DCENGINE_COMPILE_METAL=OFF -DCENGINE_BUILD_PYTHON=ON`,
builds the `_cengine_native` target into `build-nometal/`, runs the portability
verifier, and runs the CPU/certification regression test set. If it prints
`OK: Metal-disabled build passes ...`, the module is good.

Equivalent explicit build if you prefer to drive CMake directly:
```bash
cmake -S /opt/cengine-build/fractional -B /opt/cengine-build/fractional/build-nometal -G Ninja \
  -DCENGINE_COMPILE_METAL=OFF -DCENGINE_BUILD_PYTHON=ON \
  -DPython_EXECUTABLE="$VENV_PY" \
  -Dpybind11_DIR="$("$VENV_PY" -c 'import pybind11; print(pybind11.get_cmake_dir())')"
cmake --build /opt/cengine-build/fractional/build-nometal --target _cengine_native
```

Locate the freshly-built artifact:
```bash
NEW_SO=$(ls /opt/cengine-build/fractional/build-nometal/_cengine_native*.so \
         /opt/cengine-build/fractional/build-nometal/**/_cengine_native*.so 2>/dev/null | head -1)
echo "built: $NEW_SO"
```

---

## 5. Verify the built module IN ISOLATION (before touching the venv)

Use the repo's startup shim to load the scratch `.so` as `_cengine_native`
without mutating the venv, and prove the contract + CPU oracle:

```bash
cd /opt/cengine-build/fractional
PYTHONPATH=scripts/nometal CENGINE_NOMETAL_DIR=build-nometal \
  "$VENV_PY" scripts/verify_native_portability.py        # expects "OK: native portability verified"

# explicit fractional-contract probe against the SCRATCH module:
PYTHONPATH=scripts/nometal CENGINE_NOMETAL_DIR=build-nometal "$VENV_PY" - <<'PY'
import _cengine_native as n
r = n.RiskRequest()
assert hasattr(r, "quantity_nanos"), "quantity_nanos missing — wrong source built"
assert hasattr(r, "long_only"), "long_only missing — wrong source built"
r.quantity_nanos = 2_500_000_000            # 2.5 shares in nano-units
r.long_only = True
assert r.quantity_nanos == 2_500_000_000
print("OK: scratch native exposes quantity_nanos + long_only; metal_available =",
      getattr(n, "metal_available", "?"))
PY
```

Both must pass. The verifier also confirms certification is backend-aware
(CPU → GPU checks `NOT_APPLICABLE`, never a failure for missing Metal).

---

## 6. Backup + install the new `.so` into the service venv

```bash
# OLD_SO = the installed path recorded in §2b
OLD_SO=$("$VENV_PY" -c "import _cengine_native,os;print(_cengine_native.__file__)")
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
cp -av "$OLD_SO" "$OLD_SO.bak.$STAMP"        # rollback artifact — keep it
cp -av "$NEW_SO" "$OLD_SO"                    # atomic-enough: same dir, overwrite in place
```

Post-install verification **against the venv** (gate still OFF → must stay
CERTIFIED and whole-share identical):
```bash
cd /opt/cengine    # the live checkout
scripts/cengine_systemd.sh validate
#   runs verify_native_portability.py (venv module) + account01 + account02 OFFLINE validates.
#   Expect: "OK: offline readiness validated". No orders are placed by validate.
"$VENV_PY" -c "import _cengine_native as n; r=n.RiskRequest(); print('contract on venv:', hasattr(r,'quantity_nanos'), hasattr(r,'long_only'))"
```

`validate` runs an **offline** account02 check too, but does **not** start or
restart account02 — it only confirms the live unit can load, which the new native
must not break.

---

## 7. Restart account01 (paper) on the new native — still whole-share

With the gate OFF the behaviour is unchanged; this step confirms the running
paper engine loads the new native cleanly on the box.

```bash
sudo /opt/cengine/scripts/cengine_systemd.sh restart --confirm   # runtime + account01 ONLY
scripts/cengine_systemd.sh status
journalctl -u cengine-account01 -n 40 --no-pager                 # expect clean warm-up, no native import error
```

`restart` never touches `cengine-account02`. account02 keeps running its current
process untouched.

**Checkpoint:** box now runs the fractional-capable native with fractional OFF.
This is the "native-rebuild-ready" state the preparation targets. Stop here unless
you are ready to begin the gated paper activation in §8.

---

## 8. (GATED, SEPARATE) Activate fractional on account01 paper

Do this **only** after §7 is clean and you explicitly choose to begin the paper
soak. Two things flip fractional on: the **Python-layer** fractional code and the
**gate env**. Keep it scoped to account01 (paper) via a reversible systemd
drop-in — do **not** edit the unit file.

```bash
# 8a. Deploy the fractional Python source to the live checkout (gate still default-OFF).
#     Use the project's normal release/rsync flow for /opt/cengine from
#     feature/fractional-shares @643ad78. (Whole-share path stays byte-identical
#     because CENGINE_FRACTIONAL is unset until 8b.)

# 8b. Add a reversible drop-in that sets the gate for account01 ONLY:
sudo install -d /etc/systemd/system/cengine-account01.service.d
sudo tee /etc/systemd/system/cengine-account01.service.d/fractional.conf >/dev/null <<'EOF'
[Service]
Environment=CENGINE_FRACTIONAL=1
Environment=CENGINE_LONG_ONLY=1
EOF
sudo systemctl daemon-reload
sudo /opt/cengine/scripts/cengine_systemd.sh restart --confirm   # paper only

# 8c. Confirm the gate is live and watch for a fractional (sub-share) fill in the journal.
systemctl show cengine-account01 -p Environment | tr ' ' '\n' | grep -E 'CENGINE_FRACTIONAL|CENGINE_LONG_ONLY'
journalctl -u cengine-account01 -f    # look for a decimal order quantity being accepted/filled
```

Soak on paper. account02 (live) stays on whole-share until a separate, explicit
operator decision.

---

## 9. Rollback

**Native only (undo §6/§7):**
```bash
cp -av "$OLD_SO.bak.$STAMP" "$OLD_SO"            # restore the pre-rebuild .so
cd /opt/cengine && scripts/cengine_systemd.sh validate
sudo scripts/cengine_systemd.sh restart --confirm
```

**Fractional activation only (undo §8, keep the new native):**
```bash
sudo rm /etc/systemd/system/cengine-account01.service.d/fractional.conf
sudo systemctl daemon-reload
sudo /opt/cengine/scripts/cengine_systemd.sh restart --confirm
```

Because the new native is backward-compatible, you can leave it installed and
roll back only the gate — the box returns to exact whole-share behaviour.

---

## 10. account02 (LIVE) — explicitly out of scope

account02 is live real money and is the **operator's switch**. This runbook never
starts, restarts, or reconfigures it. Taking account02 fractional would require,
in order: a clean account01 paper soak (§8), an explicit operator authorization,
the same native already installed in the venv account02 uses, and then the normal
`activate-live` path — none of which is performed here.
```
