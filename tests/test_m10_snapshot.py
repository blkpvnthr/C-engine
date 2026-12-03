"""Tests for the M10 reproducible research-snapshot infrastructure (M10.9)."""

from __future__ import annotations

import os

import pyarrow as pa
import pyarrow.parquet as pq

from cengine.m10.snapshot import (
    build_snapshot,
    compute_fingerprint,
    load_manifest,
    partition_ref,
    split_stable,
    verify_snapshot,
    write_manifest,
)

FAR_FUTURE = 10**19  # now_ns far ahead so every file counts as stable


def _write(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), path)


def _dataset(tmp_path, with_avail=False) -> str:
    root = str(tmp_path / "lh")
    base = os.path.join(root, "bronze", "market_bars")
    r1 = [{"symbol_id": "AAA", "x": 1}, {"symbol_id": "AAA", "x": 2}]
    r2 = [{"symbol_id": "BBB", "x": 3}]
    if with_avail:
        r1 = [{"symbol_id": "AAA", "availability_timestamp_ns": 100},
              {"symbol_id": "AAA", "availability_timestamp_ns": 300}]
        r2 = [{"symbol_id": "BBB", "availability_timestamp_ns": 200}]
    _write(os.path.join(base, "trade_date=2026-01-01", "part-0000.parquet"), r1)
    _write(os.path.join(base, "trade_date=2026-01-02", "part-0000.parquet"), r2)
    return root


def test_build_snapshot_counts_and_fingerprint(tmp_path):
    root = _dataset(tmp_path)
    snap = build_snapshot(root, "bronze/market_bars", now_ns=FAR_FUTURE)
    assert snap.file_count == 2
    assert snap.row_count == 3
    assert snap.excluded_unstable == 0
    assert len(snap.fingerprint) == 64
    # deterministic: a second build over unchanged files yields the same fingerprint
    snap2 = build_snapshot(root, "bronze/market_bars", now_ns=FAR_FUTURE)
    assert snap2.fingerprint == snap.fingerprint
    assert snap2.snapshot_id == snap.snapshot_id


def test_unstable_partitions_excluded(tmp_path):
    root = _dataset(tmp_path)
    # now_ns=0 => negative age => every file is "actively written" => excluded
    snap = build_snapshot(root, "bronze/market_bars", now_ns=0)
    assert snap.file_count == 0
    assert snap.excluded_unstable == 2
    assert snap.row_count is None


def test_cutoff_applies_point_in_time(tmp_path):
    root = _dataset(tmp_path, with_avail=True)
    full = build_snapshot(root, "bronze/market_bars", now_ns=FAR_FUTURE)
    assert full.row_count == 3
    cut = build_snapshot(root, "bronze/market_bars", now_ns=FAR_FUTURE, cutoff_ns=200)
    assert cut.row_count == 2  # only availability_timestamp_ns <= 200


def test_manifest_round_trip(tmp_path):
    root = _dataset(tmp_path)
    snap = build_snapshot(root, "bronze/market_bars", now_ns=FAR_FUTURE,
                          compute_checksums=True)
    out = write_manifest(snap, str(tmp_path / "manifests"))
    loaded = load_manifest(out)
    assert loaded.fingerprint == snap.fingerprint
    assert loaded.file_count == 2
    assert all(f.sha256 for f in loaded.files)


def test_verify_detects_size_change(tmp_path):
    root = _dataset(tmp_path)
    snap = build_snapshot(root, "bronze/market_bars", now_ns=FAR_FUTURE)
    ok, problems = verify_snapshot(snap)
    assert ok and not problems
    # mutate a tracked file -> size change detected
    with open(snap.files[0].path, "ab") as fh:
        fh.write(b"xxxx")
    ok2, problems2 = verify_snapshot(snap)
    assert not ok2 and any("size changed" in p for p in problems2)


def test_split_stable_and_fingerprint_helpers(tmp_path):
    p = str(tmp_path / "f.parquet")
    _write(p, [{"a": 1}])
    stable, unstable = split_stable([p], now_ns=FAR_FUTURE, min_stable_age_ns=1)
    assert stable == [p] and not unstable
    ref = partition_ref(p)
    assert compute_fingerprint((ref,)) == compute_fingerprint((ref,))
