#!/usr/bin/env python3
"""Reversible bronze event-id duplicate remediation (OCI deployment v2.1).

Bronze event-stream datasets key every record on a unique ``event_id``. Duplicate
event_ids arise two ways, handled distinctly and non-destructively:

  * IDENTICAL re-persists (same id, byte-identical row) — collapse to one row.
  * TRUE CONFLICTS (same id, DIFFERENT content) — keep one deterministic
    representative in the main dataset AND copy the full conflicting group into a
    queryable QUARANTINE dataset (reason=event_id_conflict) so nothing is lost.

Either way the main dataset ends with unique event_ids, so the data-quality
``pk_uniqueness`` check passes with no bypass. REVERSIBLE: original part files are
MOVED (never deleted) to <root>/_remediation_backup/<run_tag>/..., with a restore
manifest. Immutable source journals (audit.jsonl, manifests/) are never touched.

  scripts/lakehouse_remediate_events.py                     # DRY-RUN report (read-only)
  scripts/lakehouse_remediate_events.py --confirm           # compact + quarantine (reversible)
  scripts/lakehouse_remediate_events.py --restore <run_tag> # undo a prior --confirm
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

# Every bronze event-stream dataset the pk_uniqueness quality check validates.
_DATASETS = ("engine_decisions", "risk_decisions", "order_events", "fill_events",
             "position_events", "portfolio_decisions", "execution_plans")
_ORDER = "availability_timestamp_ns NULLS LAST, event_timestamp_ns NULLS LAST"


def _cfg():
    from cengine.lakehouse.config import LakehouseConfig
    return LakehouseConfig.from_env()


def _ds_dir(cfg, dataset: str) -> Path:
    return cfg.dataset_path("bronze", dataset)


def _con():
    import duckdb
    return duckdb.connect()


def _dataset_report(con, d: Path) -> dict:
    g = str(d / "**" / "*.parquet").replace("'", "''")
    src = f"read_parquet('{g}', union_by_name=true)"
    total = con.execute(f"SELECT count(*) FROM {src}").fetchone()[0]
    dgroups = con.execute(f"SELECT count(*) FROM (SELECT event_id FROM {src} "
                          f"GROUP BY event_id HAVING count(*)>1)").fetchone()[0]
    conflicts = con.execute(f"SELECT count(*) FROM (SELECT event_id FROM "
                            f"(SELECT DISTINCT * FROM {src}) GROUP BY event_id "
                            f"HAVING count(*)>1)").fetchone()[0]
    return {"rows": int(total), "dup_groups": int(dgroups),
            "conflict_groups": int(conflicts), "identical_groups": int(dgroups) - int(conflicts)}


def _write_part(table, part_dir: Path) -> Path:
    import pyarrow as pa
    import pyarrow.parquet as pq
    part_dir.mkdir(parents=True, exist_ok=True)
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


def _confirm(cfg) -> int:
    run_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = cfg.root / "_remediation_backup" / run_tag / "bronze"
    quarantine_root = cfg.root / "quarantine_events" / run_tag
    manifest = {"run_tag": run_tag, "datasets": []}
    con = _con()
    try:
        total_removed = total_quarantined = 0
        for dataset in _DATASETS:
            dsdir = _ds_dir(cfg, dataset)
            if not dsdir.exists() or not any(dsdir.rglob("*.parquet")):
                continue
            part_dirs = sorted({p.parent for p in dsdir.rglob("*.parquet")})
            ds_entry = {"dataset": dataset, "partitions": []}
            for part_dir in part_dirs:
                g = str(part_dir / "*.parquet").replace("'", "''")
                src = f"read_parquet('{g}', union_by_name=true)"
                dgroups = con.execute(f"SELECT count(*) FROM (SELECT event_id FROM {src} "
                                      f"GROUP BY event_id HAVING count(*)>1)").fetchone()[0]
                if int(dgroups) == 0:
                    continue
                originals = sorted(part_dir.glob("*.parquet"))
                before = con.execute(f"SELECT count(*) FROM {src}").fetchone()[0]
                # Conflict groups (>1 distinct content) -> quarantine the FULL group.
                conflict_ids = [r[0] for r in con.execute(
                    f"SELECT event_id FROM (SELECT DISTINCT * FROM {src}) "
                    f"GROUP BY event_id HAVING count(*)>1").fetchall()]
                if conflict_ids:
                    rel = part_dir.relative_to(_ds_dir(cfg, dataset))
                    qdir = quarantine_root / dataset / rel
                    qtbl = con.sql(
                        f"SELECT *, 'event_id_conflict' AS _quarantine_reason "
                        f"FROM {src} WHERE event_id IN (SELECT UNNEST(?))",
                        params=[conflict_ids]).to_arrow_table()
                    _write_part(qtbl, qdir)
                    total_quarantined += qtbl.num_rows
                # Keep ONE row per event_id (deterministic) in the main dataset.
                kept = con.sql(
                    f"SELECT * FROM {src} QUALIFY row_number() OVER "
                    f"(PARTITION BY event_id ORDER BY {_ORDER}) = 1").to_arrow_table()
                compacted = _write_part(kept, part_dir)
                total_removed += int(before) - kept.num_rows
                bdir = backup_root / dataset / part_dir.relative_to(_ds_dir(cfg, dataset))
                bdir.mkdir(parents=True, exist_ok=True)
                moved = []
                for p in originals:
                    dest = bdir / p.name
                    shutil.move(str(p), str(dest))
                    moved.append({"original": str(p), "backup": str(dest)})
                ds_entry["partitions"].append(
                    {"partition": str(part_dir.relative_to(_ds_dir(cfg, dataset))),
                     "rows_before": int(before), "rows_kept": kept.num_rows,
                     "conflict_ids": len(conflict_ids), "compacted": str(compacted),
                     "moved": moved})
            if ds_entry["partitions"]:
                manifest["datasets"].append(ds_entry)
                kept_total = sum(p["rows_kept"] for p in ds_entry["partitions"])
                print(f"  {dataset}: compacted {len(ds_entry['partitions'])} partition(s), "
                      f"kept {kept_total} unique, conflicts quarantined")
    finally:
        con.close()
    if not manifest["datasets"]:
        print("no duplicate event_ids found — nothing to remediate")
        return 0
    (cfg.root / "_remediation_backup" / run_tag).mkdir(parents=True, exist_ok=True)
    (cfg.root / "_remediation_backup" / run_tag / "manifest.json").write_text(
        json.dumps(manifest, indent=2))
    print(f"OK: event remediation complete. run_tag={run_tag}  removed_dup_rows={total_removed}  "
          f"quarantined_rows={total_quarantined}")
    print(f"    reverse with: scripts/lakehouse_remediate_events.py --restore {run_tag}")
    return 0


def _restore(cfg, run_tag: str) -> int:
    base = cfg.root / "_remediation_backup" / run_tag
    mpath = base / "manifest.json"
    if not mpath.exists():
        print(f"FAIL: no event-remediation manifest for run_tag {run_tag} at {mpath}")
        return 1
    manifest = json.loads(mpath.read_text())
    for ds in manifest["datasets"]:
        for part in ds["partitions"]:
            compacted = Path(part["compacted"])
            if compacted.exists():
                compacted.unlink()
            for m in part["moved"]:
                shutil.move(m["backup"], m["original"])
        print(f"  restored {ds['dataset']}: {len(ds['partitions'])} partition(s)")
    # Remove this run's quarantine copies (they were additive, not moved).
    qroot = cfg.root / "quarantine_events" / run_tag
    if qroot.exists():
        shutil.rmtree(qroot)
    print(f"OK: restored run_tag={run_tag} (datasets returned to pre-remediation state)")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Reversible bronze event-id duplicate remediation")
    p.add_argument("--confirm", action="store_true", help="compact + quarantine (reversible)")
    p.add_argument("--restore", metavar="RUN_TAG", default=None, help="undo a prior --confirm")
    args = p.parse_args(argv)
    cfg = _cfg()
    if args.restore:
        return _restore(cfg, args.restore)
    con = _con()
    try:
        any_dup = False
        for dataset in _DATASETS:
            d = _ds_dir(cfg, dataset)
            if not d.exists() or not any(d.rglob("*.parquet")):
                continue
            rep = _dataset_report(con, d)
            flag = "" if rep["dup_groups"] == 0 else "  <-- DUPLICATES"
            print(f"  {dataset:20s} rows={rep['rows']:>8d} dup_groups={rep['dup_groups']:>5d} "
                  f"(identical={rep['identical_groups']}, conflict={rep['conflict_groups']}){flag}")
            any_dup = any_dup or rep["dup_groups"] > 0
    finally:
        con.close()
    if not args.confirm:
        print("DRY-RUN: re-run with --confirm to compact + quarantine (reversible)."
              if any_dup else "DRY-RUN: no duplicate event_ids — nothing to remediate.")
        return 0
    return _confirm(cfg)


if __name__ == "__main__":
    sys.exit(main())
