#!/usr/bin/env python3
"""Reversible market_bars duplicate-row remediation (OCI deployment defect 4).

Re-ingesting historical 1Min bars across differently-composed, content-hashed
Parquet parts (checkpoint reset / earlier --start) can leave row-level DUPLICATES
of the natural bar key (symbol_id, timeframe, event_timestamp_ns). The DuckDB
consumption view already dedups these for every reader; this tool physically
COMPACTS the affected partitions, reversibly.

  scripts/lakehouse_remediate_bars.py                    # DRY-RUN: report duplicates (read-only)
  scripts/lakehouse_remediate_bars.py --confirm          # compact affected partitions (reversible)
  scripts/lakehouse_remediate_bars.py --restore <run_tag>  # undo a prior --confirm

Reversibility: on --confirm, original part files are MOVED (never deleted) into
<root>/_remediation_backup/<run_tag>/..., alongside a restore manifest. --restore
moves them back and removes the compacted parts. Journals and other datasets are
never touched. Resolves the repo root dynamically (no PYTHONPATH needed).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_KEY = ("symbol_id", "timeframe", "event_timestamp_ns")
_ORDER = "availability_timestamp_ns DESC NULLS LAST, receipt_timestamp_ns DESC NULLS LAST"


def _cfg():
    from cengine.lakehouse.config import LakehouseConfig
    return LakehouseConfig.from_env()


def _market_bars_dir(cfg) -> Path:
    return cfg.dataset_path("bronze", "market_bars")


def _affected_partitions(mb: Path):
    """Return {partition_dir: dup_group_count} for partitions with duplicate keys."""
    import duckdb
    con = duckdb.connect()
    affected = {}
    try:
        for d in sorted({p.parent for p in mb.rglob("*.parquet")}):
            g = str(d / "*.parquet").replace("'", "''")
            key = ", ".join(_KEY)
            dup = con.execute(
                f"SELECT count(*) FROM (SELECT {key} FROM read_parquet('{g}', "
                f"union_by_name=true) GROUP BY {key} HAVING count(*) > 1)").fetchone()[0]
            if int(dup) > 0:
                affected[d] = int(dup)
    finally:
        con.close()
    return affected


def _report(mb: Path) -> dict:
    import duckdb
    con = duckdb.connect()
    try:
        g = str(mb / "**" / "*.parquet").replace("'", "''")
        total = con.execute(
            f"SELECT count(*) FROM read_parquet('{g}', union_by_name=true)").fetchone()[0]
        distinct = con.execute(
            f"SELECT count(*) FROM (SELECT DISTINCT {', '.join(_KEY)} "
            f"FROM read_parquet('{g}', union_by_name=true))").fetchone()[0]
    finally:
        con.close()
    return {"total_rows": int(total), "distinct_keys": int(distinct),
            "duplicate_rows": int(total) - int(distinct)}


def _dedup_table(part_dir: Path):
    """Return the deduplicated Arrow table for one partition (latest row per key)."""
    import duckdb
    con = duckdb.connect()
    try:
        g = str(part_dir / "*.parquet").replace("'", "''")
        return con.sql(
            f"SELECT * FROM read_parquet('{g}', union_by_name=true) "
            f"QUALIFY row_number() OVER (PARTITION BY {', '.join(_KEY)} "
            f"ORDER BY {_ORDER}) = 1").to_arrow_table()
    finally:
        con.close()


def _write_part(table, part_dir: Path) -> Path:
    """Write one content-hashed compacted part into part_dir (atomic)."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="zstd")
    data = sink.getvalue().to_pybytes()
    name = f"part-{hashlib.sha256(data).hexdigest()[:16]}.parquet"
    final = part_dir / name
    tmp = part_dir / (name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, final)
    return final


def _confirm(cfg, mb: Path) -> int:
    affected = _affected_partitions(mb)
    if not affected:
        print("no duplicate bar keys found — nothing to remediate")
        return 0
    run_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = cfg.root / "_remediation_backup" / run_tag / "bronze" / "market_bars"
    manifest = {"run_tag": run_tag, "dataset": "bronze/market_bars", "partitions": []}
    for part_dir, dups in affected.items():
        rel = part_dir.relative_to(mb)
        originals = sorted(part_dir.glob("*.parquet"))
        table = _dedup_table(part_dir)             # dedup BEFORE moving originals
        compacted = _write_part(table, part_dir)   # new part lives alongside originals
        bdir = backup_root / rel
        bdir.mkdir(parents=True, exist_ok=True)
        moved = []
        for p in originals:                        # move ORIGINALS to backup (reversible)
            dest = bdir / p.name
            shutil.move(str(p), str(dest))
            moved.append({"original": str(p), "backup": str(dest)})
        manifest["partitions"].append(
            {"partition": str(rel), "dup_groups": dups, "rows_kept": table.num_rows,
             "compacted": str(compacted), "moved": moved})
        print(f"  compacted {rel}: {len(originals)} parts -> 1 ({table.num_rows} rows), "
              f"{dups} dup groups; originals backed up")
    mpath = cfg.root / "_remediation_backup" / run_tag / "manifest.json"
    mpath.write_text(json.dumps(manifest, indent=2))
    print(f"OK: remediation complete. run_tag={run_tag}")
    print(f"    reverse with: scripts/lakehouse_remediate_bars.py --restore {run_tag}")
    return 0


def _restore(cfg, run_tag: str) -> int:
    mpath = cfg.root / "_remediation_backup" / run_tag / "manifest.json"
    if not mpath.exists():
        print(f"FAIL: no remediation manifest for run_tag {run_tag} at {mpath}")
        return 1
    manifest = json.loads(mpath.read_text())
    for part in manifest["partitions"]:
        compacted = Path(part["compacted"])
        if compacted.exists():
            compacted.unlink()
        for m in part["moved"]:
            shutil.move(m["backup"], m["original"])
        print(f"  restored {part['partition']}: {len(part['moved'])} originals back, "
              f"compacted part removed")
    print(f"OK: restored run_tag={run_tag} (lakehouse returned to pre-remediation state)")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Reversible market_bars duplicate remediation")
    p.add_argument("--confirm", action="store_true", help="compact affected partitions")
    p.add_argument("--restore", metavar="RUN_TAG", default=None, help="undo a prior --confirm")
    args = p.parse_args(argv)
    cfg = _cfg()
    mb = _market_bars_dir(cfg)
    if args.restore:
        return _restore(cfg, args.restore)
    if not mb.exists() or not any(mb.rglob("*.parquet")):
        print(f"market_bars dataset is empty/absent: {mb}")
        return 0
    rep = _report(mb)
    print(f"market_bars: total_rows={rep['total_rows']} distinct_keys={rep['distinct_keys']} "
          f"duplicate_rows={rep['duplicate_rows']}")
    if not args.confirm:
        if rep["duplicate_rows"]:
            aff = _affected_partitions(mb)
            print(f"DRY-RUN: {len(aff)} partition(s) have duplicates. Re-run with --confirm "
                  f"to compact (reversible).")
        else:
            print("DRY-RUN: no duplicates — nothing to remediate.")
        return 0
    return _confirm(cfg, mb)


if __name__ == "__main__":
    sys.exit(main())
