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
#   sudo scripts/cengine_systemd.sh install        --confirm   # render + enable runtime+acct01 (acct02 INERT)
#   sudo scripts/cengine_systemd.sh start          --confirm   # start runtime + account01 (paper)
#        scripts/cengine_systemd.sh status                     # read-only status (no --confirm)
#        scripts/cengine_systemd.sh validate                   # offline readiness (no orders)
#        scripts/cengine_systemd.sh logs [runtime|account01|account02]
#   sudo scripts/cengine_systemd.sh restart        --confirm   # restart runtime + account01
#   sudo scripts/cengine_systemd.sh stop           --confirm   # stop all three
#   sudo scripts/cengine_systemd.sh activate-live  --confirm   # AUTHORIZE + start account02 LIVE
#   sudo scripts/cengine_systemd.sh deactivate-live --confirm  # stop + de-authorize account02
#   sudo scripts/cengine_systemd.sh rollback       --confirm   # stop/disable/remove units (keep logs+state)
#
# Every MUTATING action requires --confirm. account02 LIVE activation requires
# --confirm AND writes an explicit authorization sentinel; nothing goes live by
# merely installing. This script only ever touches cengine-*.service units.
# ============================================================================
set -euo pipefail

REPO="${CENGINE_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)}"
SVC_USER="${CENGINE_SERVICE_USER:-ubuntu}"
SVC_GROUP="${CENGINE_SERVICE_GROUP:-${SVC_USER}}"
VENV_PY="${CENGINE_VENV_PYTHON:-${REPO}/.venv/bin/python}"
UNIT_DIR="/etc/systemd/system"
TEMPLATE_DIR="${REPO}/deploy/systemd"
UNITS=(cengine-runtime cengine-account01 cengine-account02)
LIVE_SENTINEL="${REPO}/state/account02/LIVE_AUTHORIZED"

cmd="${1:-}"; confirm="${2:-}"

_require_confirm() {
  if [ "${confirm}" != "--confirm" ]; then
    echo "REFUSED: '${cmd}' is a mutating operation; re-run with --confirm." >&2
    echo "  sudo scripts/cengine_systemd.sh ${cmd} --confirm" >&2
    exit 2
  fi
}

_render() {
  # Substitute template placeholders into /etc/systemd/system.
  local name="$1" src="${TEMPLATE_DIR}/$1.service" dst="${UNIT_DIR}/$1.service"
  [ -f "${src}" ] || { echo "missing template ${src}" >&2; exit 1; }
  sed -e "s#__REPO__#${REPO}#g" \
      -e "s#__VENV_PYTHON__#${VENV_PY}#g" \
      -e "s#__USER__#${SVC_USER}#g" \
      -e "s#__GROUP__#${SVC_GROUP}#g" \
      "${src}" > "${dst}"
  echo "rendered ${dst}"
}

case "${cmd}" in
  install)
    _require_confirm
    [ -x "${VENV_PY}" ] || echo "WARN: venv python not found at ${VENV_PY} (set CENGINE_VENV_PYTHON)" >&2
    mkdir -p "${REPO}/logs/account01" "${REPO}/logs/account02" \
             "${REPO}/state/account01" "${REPO}/state/account02" \
             "${REPO}/data/runtime/logs"
    for u in "${UNITS[@]}"; do _render "${u}"; done
    systemctl daemon-reload
    # Enable the safe services at boot; account02 stays INERT (disabled + gated).
    systemctl enable cengine-runtime.service cengine-account01.service
    echo "Installed. runtime + account01(PAPER) enabled at boot; account02 INERT (LIVE, gated)."
    echo "Next: sudo scripts/cengine_systemd.sh start --confirm"
    ;;
  start)
    _require_confirm
    systemctl start cengine-runtime.service cengine-account01.service
    echo "Started runtime + account01 (paper). account02 remains gated."
    ;;
  stop)
    _require_confirm
    systemctl stop cengine-account02.service cengine-account01.service cengine-runtime.service 2>/dev/null || true
    echo "Stopped all cengine services. Logs + state preserved."
    ;;
  restart)
    _require_confirm
    systemctl restart cengine-runtime.service cengine-account01.service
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
    # Offline readiness only — never submits an order.
    echo "== native portability verification =="
    "${VENV_PY}" "${REPO}/scripts/verify_native_portability.py" || exit 1
    echo "== runtime status =="
    (cd "${REPO}" && "${VENV_PY}" -m cengine.runtime status) || true
    echo "== account01 offline validate =="
    (cd "${REPO}" && CENGINE_ACCOUNT=account01 "${VENV_PY}" trade.py --validate) || true
    echo "== account02 offline validate =="
    (cd "${REPO}" && "${VENV_PY}" trade2.py --validate) || true
    ;;
  logs)
    svc="${2:-runtime}"
    journalctl -u "cengine-${svc}.service" -n 200 --no-pager
    ;;
  activate-live)
    _require_confirm
    echo "!! AUTHORIZING account02 for LIVE execution. This can place REAL orders." >&2
    [ -f "${UNIT_DIR}/cengine-account02.service" ] || { echo "install first" >&2; exit 1; }
    mkdir -p "$(dirname "${LIVE_SENTINEL}")"
    printf 'live authorized at %s by %s\n' "$(date -u +%FT%TZ)" "${USER:-?}" > "${LIVE_SENTINEL}"
    systemctl enable cengine-account02.service
    systemctl start cengine-account02.service
    echo "account02 LIVE authorized + started. Verify: scripts/cengine_systemd.sh status"
    echo "NOTE: trade.py still refuses --live unless ALPACA_TRADING_BASE_URL is the live endpoint."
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
    done
    rm -f "${LIVE_SENTINEL}"
    systemctl daemon-reload
    echo "Rolled back: all cengine units stopped/disabled/removed. logs/ + state/ + data/ kept."
    ;;
  *)
    echo "usage: $0 {install|start|stop|restart|status|validate|logs|activate-live|deactivate-live|rollback} [--confirm]" >&2
    exit 64
    ;;
esac
