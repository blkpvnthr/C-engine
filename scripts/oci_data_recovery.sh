#!/usr/bin/env bash
# ============================================================================
# oci_data_recovery.sh — historical 1-minute bar gap recovery (OCI Linux ARM64)
# ----------------------------------------------------------------------------
# Reconciles the acquisition universe against the canonical trading universe,
# refreshes missing historical 1Min bars via the supported Alpaca SIP path, and
# validates the lakehouse. PRESERVES existing data/models/checkpoints: the
# historical ingestion is checkpoint-resumable and append-only; this script
# never deletes.
#
#   scripts/oci_data_recovery.sh                      # DRY-RUN: gap + universe reconcile report only
#   scripts/oci_data_recovery.sh --confirm            # + fetch missing 1Min bars (mutating) + validate
#   scripts/oci_data_recovery.sh --confirm --start 2026-11-15T00:00:00Z
#
# Fetch is SIP-only (no IEX fallback for historical). Indicator warm-up happens
# on engine (re)start from the now-complete lakehouse; live-feed (SIP primary,
# BOATS/IEX fallback) config is verified by `trade.py --validate`.
# ============================================================================
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${REPO}"
PY="${CENGINE_VENV_PYTHON:-${REPO}/.venv/bin/python}"
UNIVERSE_FILE="${CENGINE_UNIVERSE_FILE:-${REPO}/universe.txt}"
TIMEFRAME="1Min"

confirm=""
# Default start ~21 days back (covers the reported 6-16 day gaps); GNU date (Linux).
START="$(date -u -d '21 days ago' +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || true)"
while [ $# -gt 0 ]; do
  case "$1" in
    --confirm) confirm="yes"; shift ;;
    --start)   START="$2"; shift 2 ;;
    *) echo "usage: $0 [--confirm] [--start ISO8601]" >&2; exit 64 ;;
  esac
done
[ -x "${PY}" ] || { echo "FATAL: venv interpreter missing: ${PY}" >&2; exit 1; }

echo "== [1/5] acquisition gap report (read-only) =="
"${PY}" -m cengine.runtime status || echo "  (runtime status unavailable)"

echo "== [2/5] universe reconcile: canonical trading universe vs lakehouse 1Min =="
"${PY}" - "${UNIVERSE_FILE}" "${TIMEFRAME}" <<'PY'
import sys
from universe import load_canonical_universe
from cengine.certification.datasource import cached_inventory
uni_path, tf = sys.argv[1], sys.argv[2]
canon = set(load_canonical_universe(uni_path))
inv = cached_inventory()
have = set(inv.symbols(tf)) if getattr(inv, "available", False) else set()
missing = sorted(canon - have)
print(f"  canonical={len(canon)}  in_lakehouse({tf})={len(have)}  missing={len(missing)}")
if missing:
    print("  MISSING:", ", ".join(missing))
PY

if [ -z "${confirm}" ]; then
  echo "== DRY-RUN complete. Re-run with --confirm to fetch missing ${TIMEFRAME} bars. =="
  exit 0
fi

[ -n "${START}" ] || { echo "FATAL: --start required (GNU date unavailable to default it)" >&2; exit 1; }
echo "== [3/5] fetch missing ${TIMEFRAME} bars via Alpaca SIP (append-only, checkpointed) =="
echo "   universe=${UNIVERSE_FILE}  start=${START}  feed=sip"
"${PY}" -m cengine.lakehouse historical \
  --symbols-file "${UNIVERSE_FILE}" \
  --timeframe "${TIMEFRAME}" \
  --start "${START}" \
  --feed sip

echo "== [4/5] validate lakehouse (DuckDB views + data quality + dedup) =="
"${PY}" -m cengine.lakehouse warehouse
# Duplicate idempotency (bars + event streams): report first (read-only). The
# consumption views already dedup reads; physical compaction is reversible and
# operator-gated. Event remediation also quarantines true event_id conflicts.
"${PY}" scripts/lakehouse_remediate_bars.py || true
"${PY}" scripts/lakehouse_remediate_events.py || true
echo "   to physically compact duplicates (reversible):"
echo "     scripts/lakehouse_remediate_bars.py --confirm"
echo "     scripts/lakehouse_remediate_events.py --confirm   # dedup + quarantine event_id conflicts"
# Data-quality is a REPORT here (non-fatal); operational acceptance enforces it.
CENGINE_QUALITY_ALLOW_FAILURES=1 "${PY}" -m cengine.lakehouse quality || true

echo "== [5/5] re-report gaps (should be closed) + feed-config validation =="
"${PY}" -m cengine.runtime status || true
echo "   verify live-feed (SIP primary + BOATS/IEX fallback) config via account validate:"
CENGINE_ACCOUNT=account01 "${PY}" trade.py --validate || echo "   (review account01 --validate output)"
echo "OK: historical recovery complete. Indicator warm-up will run on engine (re)start."
