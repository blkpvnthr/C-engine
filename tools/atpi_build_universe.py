#!/usr/bin/env python3
"""M9 — build the FRESH (never-consumed) research universe + register the data-role firewall.

Directive §2 (user M9 authorization): register data roles BEFORE acquiring/inspecting/processing
new data. Newly acquired symbols must share NO symbol with the consumed M7/M8 populations, and
roles (development / validation / calibration / instrument_generalization /
sealed_independent_certification) plus a reserved forward chronological period are frozen here so
they cannot be retrofitted to accommodate results.

Deterministic (stable sha256 bucketing + sorted strided sampling) — reproducible:

    python tools/atpi_build_universe.py

Writes:
  reports/atpi/data_role_registry.json   — the firewall (roles, consumed set, frozen date splits, rules)
  reports/atpi/acquire_stage_a.txt       — fresh symbols to acquire (one per line)
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "atpi"
OUT.mkdir(parents=True, exist_ok=True)

# The 31 permanently-consumed symbols (M7 sealed holdout + M8 dev 1Min + M8 26-cohort 5Min).
CONSUMED = {
    "AAPL", "MSFT", "NVDA", "SPY", "QQQ",                       # 5 core (M7/M8, 1Min)
    "AMD", "AMZN", "DIA", "DOG", "GLD", "GOOGL", "IWM", "META", "PLTR", "PSQ",
    "SDS", "SH", "SMH", "SOXL", "SOXS", "SOXX", "SQQQ", "TLT", "TQQQ", "TSLA",
    "UPRO", "XLE", "XLF", "XLK", "XLP", "XLV",                  # 26 cohort (M8 §26, 5Min)
}

# Frozen chronological splits (ISO dates) — set BEFORE any evaluation (§25/§50).
FROZEN_SPLITS = {
    "TRAIN": ["2020-01-01", "2024-06-30"],
    "DEVELOPMENT_VALIDATION": ["2024-07-01", "2025-06-30"],
    "CALIBRATION": ["2025-07-01", "2025-12-31"],
    "INDEPENDENT_HOLDOUT": ["2026-01-01", "2026-11-27"],   # reserved forward slice (sealed cohort only)
    "embargo_days": 3,
}

ROLES = ("development", "validation", "calibration",
         "instrument_generalization", "sealed_independent_certification")


def _parse(path: Path) -> list[str]:
    syms = []
    for line in path.read_text().splitlines():
        line = line.strip().upper()
        if not line or line.startswith("#"):
            continue
        # sp500.txt may be "SYMBOL,Name,Sector" style or bare symbols; take the first token
        tok = line.split(",")[0].split()[0].strip()
        if tok and tok.replace(".", "").replace("-", "").isalnum() and len(tok) <= 6:
            syms.append(tok)
    return syms


def _role_for(sym: str) -> str:
    h = int(hashlib.sha256(sym.encode()).hexdigest(), 16) % 100
    if h < 18:
        return "sealed_independent_certification"
    if h < 36:
        return "instrument_generalization"
    if h < 52:
        return "calibration"
    if h < 72:
        return "validation"
    return "development"


def main() -> int:
    etfs = _parse(ROOT / "data" / "configured_etfs.txt")
    sp = _parse(ROOT / "data" / "sp500.txt")

    fresh_etfs = sorted(s for s in dict.fromkeys(etfs) if s not in CONSUMED)
    fresh_eq_all = sorted(s for s in dict.fromkeys(sp) if s not in CONSUMED and s not in set(fresh_etfs))

    # diverse strided equity sample (~60) spread across the sorted constituent list
    target_eq = 60
    stride = max(1, len(fresh_eq_all) // target_eq)
    fresh_eq = fresh_eq_all[::stride][:target_eq]

    cohort = sorted(dict.fromkeys(fresh_etfs + fresh_eq))

    roles: dict[str, list[str]] = {r: [] for r in ROLES}
    for s in cohort:
        roles[_role_for(s)].append(s)

    registry = {
        "report": "atpi_m9_data_role_registry",
        "principle": "Registered BEFORE acquisition/processing; roles & date splits frozen (§2/§25/§50). "
                     "Fresh symbols share no symbol with the consumed M7/M8 populations.",
        "frozen_gate_fingerprint": "22136c42daa0c109",
        "consumed_excluded": sorted(CONSUMED),
        "stage_a_cohort": cohort,
        "stage_a_size": len(cohort),
        "sources": ["data/configured_etfs.txt", "data/sp500.txt (as_of 2026-11-22, verifiable)"],
        "roles": roles,
        "role_sizes": {r: len(v) for r, v in roles.items()},
        "frozen_chronological_splits": FROZEN_SPLITS,
        "independence_rules": [
            "sealed_independent_certification symbols are NEVER read during training, selection, "
            "calibration, feature selection, pattern discovery, or hyperparameter search",
            "INDEPENDENT_HOLDOUT forward period (2026-01-01+) is reserved; the sealed cohort's Gate G "
            "test is the ONLY read of (sealed symbols x forward period)",
            "instrument_generalization symbols are withheld from fitting; used only for the "
            "cross-sectional generalization arm at evaluation time (development evidence, not certification)",
            "correlated-instrument overlap does not confer full independence — run BOTH cross-sectional "
            "and chronological generalization tests",
            "every holdout access is logged via certification/holdout.HoldoutSeal; audit() must show 0 double-touch",
        ],
        "acquisition": {
            "feed": "sip", "adjustment": "raw", "timeframes": ["5Min", "1Min"],
            "start": "2020-01-01",
            "note": "Algo Trader Plus subscription (existing); no new paid services. Bounded/resumable "
                    "via cengine.lakehouse.historical; idempotent (content-hashed parts + high-water checkpoints).",
        },
    }
    (OUT / "data_role_registry.json").write_text(json.dumps(registry, indent=2))
    (OUT / "acquire_stage_a.txt").write_text("\n".join(cohort) + "\n")

    print(f"fresh Stage-A cohort: {len(cohort)} symbols (consumed excluded: {len(CONSUMED)})")
    print("  fresh ETFs:", len(fresh_etfs), "| fresh equities (strided):", len(fresh_eq))
    print("  role sizes:", {r: len(v) for r, v in roles.items()})
    print("  sealed cert cohort:", roles["sealed_independent_certification"][:12], "...")
    print("  wrote reports/atpi/data_role_registry.json + acquire_stage_a.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
