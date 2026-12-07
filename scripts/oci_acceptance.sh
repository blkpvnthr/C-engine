#!/usr/bin/env bash
# ============================================================================
# oci_acceptance.sh — OCI operational acceptance battery (read-only + offline)
# ----------------------------------------------------------------------------
# Runs every acceptance check that can be executed WITHOUT placing an order, and
# then prints the operator-gated runtime steps. Read-only broker calls only
# (positions/orders/account identity via GET). Exits non-zero if any automatable
# check fails. Does NOT start services or go live.
#
#   scripts/oci_acceptance.sh
# ============================================================================
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${REPO}"
PY="${CENGINE_VENV_PYTHON:-${REPO}/.venv/bin/python}"
UNIT_DIR="/etc/systemd/system"
fails=0
_check() { # name, command...
  local name="$1"; shift
  echo "-- ${name}"
  if "$@"; then echo "   PASS: ${name}"; else echo "   FAIL: ${name}"; fails=$((fails+1)); fi
}

echo "===== OCI operational acceptance (read-only / offline) ====="

_check "native portability + backend-aware certification" \
  "${PY}" scripts/verify_native_portability.py

echo "-- systemd unit validation"
if command -v systemd-analyze >/dev/null 2>&1 && ls "${UNIT_DIR}"/cengine-*.service >/dev/null 2>&1; then
  if systemd-analyze verify "${UNIT_DIR}"/cengine-runtime.service \
        "${UNIT_DIR}"/cengine-account01.service \
        "${UNIT_DIR}"/cengine-account02.service; then
    echo "   PASS: systemd units verify"
  else
    echo "   FAIL: systemd units verify"; fails=$((fails+1))
  fi
else
  echo "   SKIP: units not installed or systemd-analyze unavailable (run after install)"
fi

_check "runtime governance status (read-only)" \
  "${PY}" -m cengine.runtime status
_check "lakehouse DuckDB views + counts" \
  "${PY}" -m cengine.lakehouse warehouse
_check "lakehouse data-quality profile" \
  "${PY}" -m cengine.lakehouse quality

echo "-- broker positions + open orders (read-only), BOTH accounts"
_check "account01 broker snapshot (--status)" \
  bash -c "CENGINE_ACCOUNT=account01 '${PY}' trade.py --status"
_check "account02 broker snapshot (--status)" \
  bash -c "'${PY}' trade2.py --status"

_check "account01 offline readiness (--validate)" \
  bash -c "CENGINE_ACCOUNT=account01 '${PY}' trade.py --validate"
_check "account02 offline readiness (--validate)" \
  bash -c "'${PY}' trade2.py --validate"

_check "endpoint/identity + lease preflight" \
  "${PY}" scripts/verify_account_endpoint.py --preflight

echo "-- resource containment (if installed)"
if ls "${UNIT_DIR}"/cengine-*.service >/dev/null 2>&1; then
  for u in cengine-runtime cengine-account01 cengine-account02; do
    systemctl show -p MemoryMax -p CPUWeight "${u}.service" 2>/dev/null | sed "s/^/   ${u} /" || true
  done
else
  echo "   SKIP: units not installed"
fi

echo
echo "===== automatable checks: $([ ${fails} -eq 0 ] && echo ALL PASS || echo "${fails} FAILED") ====="
echo "Operator-gated runtime steps (perform in order; none place a live order until activate-live):"
cat <<'STEPS'
  1. sudo scripts/cengine_systemd.sh install --confirm && ... enable --confirm && ... start --confirm
  2. Observe account01 (paper) startup in the journal:
       journalctl -u cengine-account01 -n 200 | grep -E 'RECONCIL|READY|execution_recovery'
     - confirms broker reconcile + account01 execution-state recovery from the migrated journal.
  3. Observe market-data ingestion, candidate generation, risk evaluation and PAPER fills:
       journalctl -u cengine-account01 -f   # watch bars in -> decisions -> risk gate -> paper fills
  4. Validate graceful shutdown + crash recovery:
       sudo systemctl stop cengine-account01     # SIGTERM flush/reconcile/lease-release within 30s
       sudo systemctl kill -s SIGKILL cengine-account01 ; sleep 35 ; systemctl is-active cengine-account01  # auto-restart
  5. account02 LIVE (only after reconciliation + explicit authorization):
       export CENGINE_ACCOUNT02_EXPECTED_ACCOUNT=<live-account-number>
       sudo scripts/cengine_systemd.sh activate-live --confirm   # verifies live endpoint+identity first
STEPS
[ ${fails} -eq 0 ] || exit 1
