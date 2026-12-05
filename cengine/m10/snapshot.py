"""Reproducible research snapshots over the shared read-only lakehouse (M10.9).

Read-only access alone does not guarantee a reproducible dataset while the live
engine is actively writing. A :class:`SnapshotManifest` freezes the EXACT eligible
partition inventory (paths + sizes + mtimes + optional checksums + a dataset
fingerprint + row count), detects actively-written (not-yet-stable) partitions and
excludes them, and supports an explicit availability cutoff — so a research run is
reproducible and never reads a half-written file.

NEVER mutates the shared lakehouse (no compaction/migration/vacuum/delete/write).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from glob import glob
from typing import Optional

import duckdb

SNAPSHOT_SCHEMA_VERSION = "m10-research-snapshot-1.0.0"
DEFAULT_MIN_STABLE_AGE_NS = 10 * 1_000_000_000  # 10s: a partition untouched this long is "stable"


@dataclass(frozen=True, slots=True)
class PartitionRef:
    path: str
    size: int
    mtime_ns: int
    sha256: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SnapshotManifest:
    snapshot_id: str
    schema_version: str
    created_ns: int
    lakehouse_root: str
    dataset: str
    glob_pattern: str
    file_count: int
    row_count: Optional[int]
    cutoff_ns: Optional[int]
    fingerprint: str
    excluded_unstable: int
    files: tuple[PartitionRef, ...]
    notes: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["files"] = [asdict(f) for f in self.files]
        return d


def dataset_glob(root: str, dataset: str) -> str:
    return os.path.join(root, dataset, "**", "*.parquet")


def list_partitions(root: str, dataset: str) -> list[str]:
    """Sorted list of parquet partition paths for a lakehouse dataset (read-only)."""
    return sorted(glob(dataset_glob(root, dataset), recursive=True))


def partition_ref(path: str, *, compute_checksum: bool = False) -> PartitionRef:
    st = os.stat(path)
    checksum = None
    if compute_checksum:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        checksum = h.hexdigest()
    return PartitionRef(path=path, size=st.st_size, mtime_ns=st.st_mtime_ns, sha256=checksum)


def split_stable(paths: list[str], *, now_ns: int,
                 min_stable_age_ns: int = DEFAULT_MIN_STABLE_AGE_NS
                 ) -> tuple[list[str], list[str]]:
    """Partition paths into (stable, unstable). Unstable = modified too recently to be
    trusted as a complete, no-longer-written file."""
    stable, unstable = [], []
    for p in paths:
        try:
            age = now_ns - os.stat(p).st_mtime_ns
        except OSError:
            continue
        (stable if age >= min_stable_age_ns else unstable).append(p)
    return stable, unstable


def compute_fingerprint(refs: tuple[PartitionRef, ...]) -> str:
    """Deterministic fingerprint of a partition set (path|size|mtime|sha256, sorted)."""
    h = hashlib.sha256()
    for r in sorted(refs, key=lambda x: x.path):
        h.update(f"{r.path}|{r.size}|{r.mtime_ns}|{r.sha256 or ''}\n".encode())
    return h.hexdigest()


def build_snapshot(
    root: str,
    dataset: str,
    *,
    snapshot_id: Optional[str] = None,
    now_ns: Optional[int] = None,
    min_stable_age_ns: int = DEFAULT_MIN_STABLE_AGE_NS,
    compute_checksums: bool = False,
    cutoff_ns: Optional[int] = None,
    count_rows: bool = True,
    con: Optional[duckdb.DuckDBPyConnection] = None,
    notes: str = "",
) -> SnapshotManifest:
    """Freeze a reproducible snapshot of ``<root>/<dataset>`` (read-only).

    Excludes partitions modified within ``min_stable_age_ns`` (actively written).
    Row count is computed over EXACTLY the frozen files (not a re-glob). When
    ``cutoff_ns`` is given and the dataset has an ``availability_timestamp_ns``
    column, rows are counted with that point-in-time cutoff applied.
    """
    now = now_ns if now_ns is not None else time.time_ns()
    all_paths = list_partitions(root, dataset)
    stable, unstable = split_stable(all_paths, now_ns=now, min_stable_age_ns=min_stable_age_ns)
    refs = tuple(partition_ref(p, compute_checksum=compute_checksums) for p in stable)
    fingerprint = compute_fingerprint(refs)
    sid = snapshot_id or f"{dataset.replace('/', '_')}-{fingerprint[:16]}"

    row_count: Optional[int] = None
    if count_rows and stable:
        owns = con is None
        con = con or duckdb.connect()
        try:
            cols = [r[0] for r in con.execute(
                "describe select * from read_parquet(?, hive_partitioning=true)",
                [stable]).fetchall()]
            if cutoff_ns is not None and "availability_timestamp_ns" in cols:
                row_count = con.execute(
                    "select count(*) from read_parquet(?, hive_partitioning=true) "
                    "where availability_timestamp_ns <= ?", [stable, cutoff_ns]).fetchone()[0]
            else:
                row_count = con.execute(
                    "select count(*) from read_parquet(?, hive_partitioning=true)",
                    [stable]).fetchone()[0]
        finally:
            if owns:
                con.close()

    return SnapshotManifest(
        snapshot_id=sid,
        schema_version=SNAPSHOT_SCHEMA_VERSION,
        created_ns=now,
        lakehouse_root=root,
        dataset=dataset,
        glob_pattern=dataset_glob(root, dataset),
        file_count=len(refs),
        row_count=row_count,
        cutoff_ns=cutoff_ns,
        fingerprint=fingerprint,
        excluded_unstable=len(unstable),
        files=refs,
        notes=notes,
    )


def write_manifest(manifest: SnapshotManifest, out_dir: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{manifest.snapshot_id}.json")
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(manifest.to_dict(), fh, indent=2, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)  # atomic publish
    return path


def load_manifest(path: str) -> SnapshotManifest:
    with open(path) as fh:
        d = json.load(fh)
    files = tuple(PartitionRef(**f) for f in d.pop("files", []))
    return SnapshotManifest(files=files, **d)


def verify_snapshot(manifest: SnapshotManifest, *, check_checksums: bool = False
                    ) -> tuple[bool, list[str]]:
    """Confirm every frozen partition still exists with the recorded size (and checksum
    if requested). Returns (ok, problems)."""
    problems: list[str] = []
    for ref in manifest.files:
        if not os.path.exists(ref.path):
            problems.append(f"missing: {ref.path}")
            continue
        st = os.stat(ref.path)
        if st.st_size != ref.size:
            problems.append(f"size changed: {ref.path} ({st.st_size} != {ref.size})")
        if check_checksums and ref.sha256 is not None:
            if partition_ref(ref.path, compute_checksum=True).sha256 != ref.sha256:
                problems.append(f"checksum changed: {ref.path}")
    return (not problems, problems)
