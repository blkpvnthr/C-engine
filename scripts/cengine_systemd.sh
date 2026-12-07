#!/usr/bin/env bash
# ============================================================================
# cengine_systemd.sh — install / operate the C-Engine Linux (OCI) systemd stack
# ----------------------------------------------------------------------------
# Linux/OCI analog of scripts/install_runtime_service.sh + account02_service.sh.
# Manages exactly three system units and NOTHING else:
#     cengine-runtime.service     research + governance (no live orders)
#     cengine-account01.service   trade.py  PAPER  (primary)
#     cengine-account02.service   trade2.py LIVE   (secondary, operator-gated)
#
# Installation, enablement and activation are SEPARATE phases:
#   sudo scripts/cengine_systemd.sh install        --confirm   # render units + dirs/ownership (NO enable, NO start)
#   sudo scripts/cengine_systemd.sh enable         --confirm   # boot-persistence for runtime + account01
#   sudo scripts/cengine_systemd.sh start          --confirm   # start runtime + account01 (paper)
#        scripts/cengine_systemd.sh status                     # read-only status (no --confirm)
#        scripts/cengine_systemd.sh validate                   # offline readiness (no orders) — FATAL on failure
#        scripts/cengine_systemd.sh preflight                  # pre-cutover checks (no Mac runtime / leases)
#        scripts/cengine_systemd.sh logs [runtime|account01|account02]
#   sudo scripts/cengine_systemd.sh restart        --confirm   # restart runtime + account01
#   sudo scripts/cengine_systemd.sh stop           --confirm   # stop all three
#   sudo scripts/cengine_systemd.sh activate-live  --confirm   # verify live endpoint+identity, AUTHORIZE + start account02
#   sudo scripts/cengine_systemd.sh deactivate-live --confirm  # stop + de-authorize account02
#   sudo scripts/cengine_systemd.sh rollback       --confirm   # stop/disable/remove units (keep logs+state)
#
# Every MUTATING action requires --confirm. account02 LIVE activation requires
# --confirm AND a passing live endpoint/identity check AND writes an explicit
# authorization sentinel; nothing goes live by merely installing or enabling.
# This script only ever touches cengine-*.service units.
# ============================================================================
set -euo pipefail

REPO="${CENGINE_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)}"
SVC_USER="${CENGINE_SERVICE_USER:-ubuntu}"
SVC_GROUP="${CENGINE_SERVICE_GROUP:-${SVC_USER}}"
VENV_PY="${CENGINE_VENV_PYTHON:-${REPO}/.venv/bin/python}"
UNIT_DIR="/etc/systemd/system"
TEMPLATE_DIR="${REPO}/deploy/systemd"
UNITS=(cengine-runtime cengine-account01 cengine-account02)
SAFE_UNITS=(cengine-runtime cengine-account01)   # runtime + paper; NEVER account02
LIVE_SENTINEL="${REPO}/state/account02/LIVE_AUTHORIZED"
# Writable runtime dirs (owned by the service user) created on install.
RUNTIME_DIRS=(
  "${REPO}/logs/account01" "${REPO}/logs/account02"
  "${REPO}/state/account01" "${REPO}/state/account02"
  "${REPO}/data/runtime/logs"
  "${REPO}/.home" "${REPO}/.cache" "${REPO}/.nltk_data"
)

cmd="${1:-}"; confirm="${2:-}"

_die()  { echo "FATAL: $*" >&2; exit 1; }
_require_confirm() {
  if [ "${confirm}" != "--confirm" ]; then
    echo "REFUSED: '${cmd}' is a mutating operation; re-run with --confirm." >&2
    echo "  sudo scripts/cengine_systemd.sh ${cmd} --confirm" >&2
    exit 2
  fi
}

# Deployment resources + interpreter are MANDATORY; missing => fatal (never a
# silent degrade). Readiness failures below are likewise fatal.
_require_resources() {
  [ -d "${REPO}" ]        || _die "repository not found: ${REPO}"
  [ -x "${VENV_PY}" ]     || _die "venv interpreter missing/not executable: ${VENV_PY} (set CENGINE_VENV_PYTHON)"
  [ -d "${TEMPLATE_DIR}" ] || _die "systemd templates missing: ${TEMPLATE_DIR}"
  local u
  for u in "${UNITS[@]}"; do
    [ -f "${TEMPLATE_DIR}/${u}.service" ] || _die "missing unit template: ${TEMPLATE_DIR}/${u}.service"
  done
}

_render() {
  local name="$1" src="${TEMPLATE_DIR}/$1.service" dst="${UNIT_DIR}/$1.service"
  sed -e "s#__REPO__#${REPO}#g" \
      -e "s#__VENV_PYTHON__#${VENV_PY}#g" \
      -e "s#__USER__#${SVC_USER}#g" \
      -e "s#__GROUP__#${SVC_GROUP}#g" \
      "${src}" > "${dst}"
  echo "rendered ${dst}"
}

# Defect 2: under ProtectHome=yes, /home and /root are masked. If the venv's BASE
# interpreter (sys.base_prefix) or the real python binary lives under a home path
# (e.g. a pyenv-built venv), the service cannot start. Expose ONLY those paths
# read-only via a drop-in — keeping ProtectHome=yes (no hardening weakened). If
# the interpreter lives under /opt (the documented layout), no drop-in is made.
_interpreter_access_dropins() {
  local base real realdir p
  base="$("${VENV_PY}" -c 'import sys;print(sys.base_prefix)' 2>/dev/null || true)"
  real="$(readlink -f "${VENV_PY}" 2>/dev/null || echo "${VENV_PY}")"
  realdir="$(dirname "${real}")"
  local binds=""
  for p in "${base}" "${realdir}"; do
    case "${p}" in
      /home/*|/root/*) case " ${binds} " in *" ${p} "*) : ;; *) binds="${binds} ${p}" ;; esac ;;
    esac
  done
  binds="$(echo "${binds}" | sed 's/^ *//;s/ *$//')"
  if [ -n "${binds}" ]; then
    for u in "${UNITS[@]}"; do
      mkdir -p "${UNIT_DIR}/${u}.service.d"
      {
        echo "[Service]"
        echo "# Auto-generated (cengine_systemd.sh install): the venv base interpreter"
        echo "# lives under a ProtectHome=yes-masked path; expose it read-only so the"
        echo "# interpreter resolves without weakening ProtectHome. Preferred permanent"
        echo "# fix: rebuild the venv from /usr/bin/python3.11 (no home dependency)."
        echo "BindReadOnlyPaths=${binds}"
      } > "${UNIT_DIR}/${u}.service.d/10-interpreter-access.conf"
    done
    echo "NOTE: base interpreter under home; wrote BindReadOnlyPaths drop-ins for: ${binds}"
    echo "      (preferred permanent fix: rebuild the venv from /usr/bin/python3.11)"
  else
    # Clean up any stale drop-in if the interpreter was relocated out of home.
    for u in "${UNITS[@]}"; do rm -f "${UNIT_DIR}/${u}.service.d/10-interpreter-access.conf"; done
  fi
}

case "${cmd}" in
  install)
    _require_confirm
    _require_resources
    # Create runtime dirs and hand ownership to the service user: a privileged
    # (root/sudo) install would otherwise leave them root-owned and the
    # User=ubuntu services could not write (item 4).
    mkdir -p "${RUNTIME_DIRS[@]}"
    chown -R "${SVC_USER}:${SVC_GROUP}" \
      "${REPO}/logs" "${REPO}/state" "${REPO}/data/runtime" \
      "${REPO}/.home" "${REPO}/.cache" "${REPO}/.nltk_data"
    # Best-effort NLTK corpora pre-provisioning into the hardening-safe NLTK_DATA
    # (no-op if nltk is not installed). Keeps sentiment tiers working under
    # ProtectHome/ProtectSystem where ~/nltk_data is inaccessible (item 6).
    if "${VENV_PY}" -c "import nltk" >/dev/null 2>&1; then
      sudo -u "${SVC_USER}" env NLTK_DATA="${REPO}/.nltk_data" \
        "${VENV_PY}" -m nltk.downloader -d "${REPO}/.nltk_data" punkt stopwords vader_lexicon \
        >/dev/null 2>&1 || echo "note: NLTK corpora pre-download skipped (offline or not required)"
    fi
    for u in "${UNITS[@]}"; do _render "${u}"; done
    _interpreter_access_dropins
    systemctl daemon-reload
    echo "INSTALLED units (not enabled, not started). account02 is INERT (LIVE, gated)."
    echo "Next: sudo scripts/cengine_systemd.sh enable --confirm && sudo scripts/cengine_systemd.sh start --confirm"
    ;;
  enable)
    _require_confirm
    # Boot persistence for the safe services only; account02 is never enabled here.
    systemctl enable "${SAFE_UNITS[@]/%/.service}"
    echo "Enabled at boot: ${SAFE_UNITS[*]} (account02 stays disabled/gated)."
    ;;
  start)
    _require_confirm
    systemctl start "${SAFE_UNITS[@]/%/.service}"
    echo "Started runtime + account01 (paper). account02 remains gated."
    ;;
  stop)
    _require_confirm
    systemctl stop cengine-account02.service cengine-account01.service cengine-runtime.service 2>/dev/null || true
    echo "Stopped all cengine services. Logs + state preserved."
    ;;
  restart)
    _require_confirm
    systemctl restart "${SAFE_UNITS[@]/%/.service}"
    echo "Restarted runtime + account01."
    ;;
  status)
    for u in "${UNITS[@]}"; do
      echo "===== ${u} ====="
      systemctl --no-pager --full status "${u}.service" 2>/dev/null | head -12 || true
      echo
    done
    echo "account02 live-authorized: $([ -f "${LIVE_SENTINEL}" ] && echo YES || echo no)"
    ;;
  validate)
    # Offline readiness only — never submits an order. FATAL on any failure.
    _require_resources
    echo "== native portability verification =="
    "${VENV_PY}" "${REPO}/scripts/verify_native_portability.py" || _die "native portability verification failed"
    echo "== runtime status =="
    (cd "${REPO}" && "${VENV_PY}" -m cengine.runtime status) || _die "runtime status failed"
    echo "== account01 offline validate =="
    (cd "${REPO}" && CENGINE_ACCOUNT=account01 "${VENV_PY}" trade.py --validate) || _die "account01 offline validate failed"
    echo "== account02 offline validate =="
    (cd "${REPO}" && "${VENV_PY}" trade2.py --validate) || _die "account02 offline validate failed"
    echo "OK: offline readiness validated"
    ;;
  preflight)
    # Pre-cutover checks before transferring execution ownership to OCI (item 10).
    echo "== local stray trading processes (must be none here) =="
    pgrep -af "trade2?\.py|cengine\.runtime" || echo "  none"
    echo "== broker ownership leases (read-only) =="
    (cd "${REPO}" && "${VENV_PY}" scripts/verify_account_endpoint.py --preflight) || \
      echo "  (lease/endpoint check reported issues — review before cutover)"
    echo "REMINDER: on the Mac, confirm no C-Engine LaunchAgent/process is active:"
    echo "  launchctl list | grep -E 'com\\.cengine|com\\.quantumquant'  # expect empty after unload"
    echo "  scripts/uninstall_runtime_service.sh ; scripts/account02_service.sh shutdown --confirm"
    ;;
  logs)
    svc="${2:-runtime}"
    journalctl -u "cengine-${svc}.service" -n 200 --no-pager
    ;;
  activate-live)
    _require_confirm
    _require_resources
    [ -f "${UNIT_DIR}/cengine-account02.service" ] || _die "install first (unit not rendered)"
    echo "== verifying account02 LIVE endpoint + broker identity (read-only) =="
    (cd "${REPO}" && "${VENV_PY}" scripts/verify_account_endpoint.py --account account02 --require-live) \
      || _die "account02 live endpoint/identity verification FAILED — not authorizing"
    echo "!! AUTHORIZING account02 for LIVE execution. This can place REAL orders." >&2
    mkdir -p "$(dirname "${LIVE_SENTINEL}")"
    chown "${SVC_USER}:${SVC_GROUP}" "$(dirname "${LIVE_SENTINEL}")" 2>/dev/null || true
    printf 'live authorized at %s by %s\n' "$(date -u +%FT%TZ)" "${SUDO_USER:-${USER:-?}}" > "${LIVE_SENTINEL}"
    chown "${SVC_USER}:${SVC_GROUP}" "${LIVE_SENTINEL}" 2>/dev/null || true
    systemctl enable cengine-account02.service
    systemctl start cengine-account02.service
    echo "account02 LIVE authorized + started. Verify: scripts/cengine_systemd.sh status"
    ;;
  deactivate-live)
    _require_confirm
    systemctl stop cengine-account02.service 2>/dev/null || true
    systemctl disable cengine-account02.service 2>/dev/null || true
    rm -f "${LIVE_SENTINEL}"
    echo "account02 de-authorized + stopped. Sentinel removed; logs/state kept."
    ;;
  rollback|uninstall)
    _require_confirm
    for u in cengine-account02 cengine-account01 cengine-runtime; do
      systemctl stop "${u}.service" 2>/dev/null || true
      systemctl disable "${u}.service" 2>/dev/null || true
      rm -f "${UNIT_DIR}/${u}.service"
      rm -rf "${UNIT_DIR}/${u}.service.d"
    done
    rm -f "${LIVE_SENTINEL}"
    systemctl daemon-reload
    echo "Rolled back: all cengine units stopped/disabled/removed. logs/ + state/ + data/ kept."
    ;;
  *)
    echo "usage: $0 {install|enable|start|stop|restart|status|validate|preflight|logs|activate-live|deactivate-live|rollback} [--confirm]" >&2
    exit 64
    ;;
esac
