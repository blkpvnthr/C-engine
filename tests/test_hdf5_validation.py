"""M10.7 / §11 — HDF5 archive integrity, provenance, determinism, account-neutrality.

Writes a small archive via the real DailyHDF5Writer, then validates it. HDF5 is an
archival/replay format; it is NOT enabled in the live runtime here.
"""

from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

from cengine.hdf5_validation import replay_channel, validate_archive
from market_data.alpaca_stream import BarEvent, TradeEvent
from market_data.market_data_store import DailyHDF5Writer

_ET = ZoneInfo("America/New_York")


def _ns(h, mi, sec=0):
    return int(_dt.datetime(2026, 12, 2, h, mi, sec, tzinfo=_ET).timestamp() * 1e9)


def _write_archive(tmp_path):
    w = DailyHDF5Writer(root=tmp_path, provider="alpaca-boats", feed="boats",
                        flush_interval_seconds=0.1)
    w.start()
    for i in range(5):
        ts = _ns(10, 0, i)
        w.submit(BarEvent(symbol="QQQ", timestamp_ns=ts, open_ticks=1000 + i,
                          high_ticks=1010 + i, low_ticks=990 + i, close_ticks=1005 + i,
                          volume=100 + i, trade_count=3, vwap_ticks=1004,
                          sequence=i, received_ns=ts + 1))
    for i in range(3):
        ts = _ns(10, 1, i)
        w.submit(TradeEvent(symbol="QQQ", timestamp_ns=ts, trade_id=i, exchange="BLUE",
                            price_ticks=1005, size=10, conditions=("@",), tape="C",
                            sequence=100 + i, received_ns=ts + 1))
    w.close(drain=True)
    files = list(tmp_path.rglob("market_*.h5"))
    assert len(files) == 1, f"expected one daily file, got {files}"
    return files[0]


def test_archive_integrity_and_provenance(tmp_path):
    path = _write_archive(tmp_path)
    report = validate_archive(path)
    assert report["ok"] is True, report["issues"]
    assert report["provenance"]["provider"] == "alpaca-boats"
    assert report["provenance"]["feed"] == "boats"
    assert "QQQ" in report["symbols"]
    assert report["rows"] >= 8  # 5 bars + 3 trades


def test_archive_is_account_neutral(tmp_path):
    path = _write_archive(tmp_path)
    report = validate_archive(path)
    assert not any("account identity leaked" in i for i in report["issues"])
    assert report["ok"] is True


def test_deterministic_replay(tmp_path):
    path = _write_archive(tmp_path)
    first = replay_channel(path, "QQQ", "bars")
    second = replay_channel(path, "QQQ", "bars")
    assert first == second            # deterministic reconstruction
    assert len(first) == 5


def test_validate_rejects_non_hdf5(tmp_path):
    bad = tmp_path / "not_an_archive.h5"
    bad.write_text("garbage", encoding="utf-8")
    report = validate_archive(bad)
    assert report["ok"] is False
    assert report["issues"]


def test_account_identity_leak_on_nested_group_is_caught(tmp_path):
    # A leaked account attr on a NESTED group (not the file root) must be detected —
    # validation scope covers the whole tree, not just file-level attrs.
    import h5py
    import numpy as np

    path = tmp_path / "market_2026-12-02.h5"
    with h5py.File(path, "w") as f:
        f.attrs["schema_version"] = 2
        f.attrs["provider"] = "alpaca-boats"
        f.attrs["feed"] = "boats"
        f.attrs["price_scale"] = 10000
        f.attrs["trading_date"] = "2026-12-02"
        grp = f.create_group("equities/QQQ")
        grp.attrs["account_key"] = "acct_leaked"  # <-- forbidden, nested
        grp.create_dataset("bars", data=np.array([(1, 10)], dtype=[("timestamp_ns", "i8"),
                                                                   ("close_ticks", "i8")]))
    report = validate_archive(path)
    assert report["ok"] is False
    assert any("account identity leaked" in i and "equities/QQQ" in i for i in report["issues"])
