#!/usr/bin/env bash
#
# C-Engine account02 LaunchAgent management (M10 Stage 9 / §12).
#
#   scripts/account02_service.sh install   --confirm   # render + place the plist (INERT)
#   scripts/account02_service.sh activate  --confirm   # launchctl load  (operator opt-in)
#   scripts/account02_service.sh status                # read-only status (no --confirm)
#   scripts/account02_service.sh shutdown  --confirm   # launchctl unload (graceful stop)
#   scripts/account02_service.sh rollback  --confirm   # unload + remove plist (keep logs/data)
#
# Every MUTATING action requires --confirm: nothing loads, starts, stops or removes the
# service without an explicit operator flag. This script ONLY ever touches the
# com.cengine.account02 label — it never modifies com.cengine.runtime or any
# com.quantumquant.* (the live account01 + legacy qq-trader services).
#
set -euo pipefail

LABEL="com.cengine.account02"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
PLIST_SRC="${REPO}/deploy/launchd/${LABEL}.plist.template"
PLIST_DST="${HOME}/Library/LaunchAgents/${LABEL}.plist"

cmd="${1:-}"
confirm="${2:-}"

_require_confirm() {
  if [ "${confirm}" != "--confirm" ]; then
    echo "REFUSED: '${cmd}' is a mutating operation; re-run with --confirm to proceed." >&2
    echo "  scripts/account02_service.sh ${cmd} --confirm" >&2
    exit 2
  fi
}

_resolve_python() {
  if [ -x "${REPO}/.venv/bin/python" ]; then
    echo "${REPO}/.venv/bin/python"
  else
    command -v python3
  fi
}

case "${cmd}" in
  install)
    _require_confirm
    [ -f "${PLIST_SRC}" ] || { echo "missing template ${PLIST_SRC}" >&2; exit 1; }
    PY="$(_resolve_python)"
    mkdir -p "${REPO}/logs/account02" "${REPO}/state/account02" "${HOME}/Library/LaunchAgents"
    sed -e "s#__REPO__#${REPO}#g" -e "s#__PYTHON__#${PY}#g" "${PLIST_SRC}" > "${PLIST_DST}"
    echo "Installed (INERT, not loaded): ${PLIST_DST}"
    echo "Interpreter : ${PY}"
    echo "WorkingDir  : ${REPO}"
    echo "Next (operator): scripts/account02_service.sh activate --confirm"
    ;;
  activate)
    _require_confirm
    [ -f "${PLIST_DST}" ] || { echo "not installed; run install --confirm first" >&2; exit 1; }
    launchctl load -w "${PLIST_DST}"
    echo "Activated ${LABEL} (launchctl load). Verify: scripts/account02_service.sh status"
    ;;
  status)
    echo "label        : ${LABEL}"
    echo "plist present: $([ -f "${PLIST_DST}" ] && echo yes || echo no)"
    if launchctl list 2>/dev/null | grep -q "${LABEL}"; then
      echo "loaded       : yes"
      launchctl list "${LABEL}" 2>/dev/null | grep -E '"PID"|"LastExitStatus"|"Label"' || true
    else
      echo "loaded       : no"
    fi
    ;;
  shutdown)
    _require_confirm
    launchctl unload -w "${PLIST_DST}" 2>/dev/null || true
    echo "Shutdown requested for ${LABEL} (launchctl unload). Logs/data preserved."
    ;;
  rollback)
    _require_confirm
    launchctl unload -w "${PLIST_DST}" 2>/dev/null || true
    rm -f "${PLIST_DST}"
    echo "Rolled back ${LABEL}: unloaded + plist removed. logs/account02 + state/account02 kept."
    ;;
  *)
    echo "usage: $0 {install|activate|status|shutdown|rollback} [--confirm]" >&2
    exit 64
    ;;
esac
