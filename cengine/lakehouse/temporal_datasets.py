"""ATPI temporal datasets (M9.2, directive §7/§9).

Loads the genuine bronze ``market_bars`` corpus into the canonical ``bars`` dict used across the
alpha/temporal code (float prices from ticks/price_scale, ascending de-duplicated event timestamps,
point-in-time availability), and (later) builds versioned ATPI gold temporal datasets.

Only self-describing historical bars (``timeframe`` column present) are loaded; the newer live-engine
partitions that dropped ``timeframe`` are NOT silently assumed to be 1Min (M9.0 schema-evolution
finding) and are excluded here until canonically normalised.
"""
from __future__ import annotations

import datetime as _dt
from functools import lru_cache
from typing import Optional

import numpy as np

from cengine.lakehouse.config import LakehouseConfig

TEMPORAL_DATASETS_VERSION = "atpi-temporal-datasets-1.0.0"


def _bars_glob(config: Optional[LakehouseConfig]) -> str:
    cfg = config or LakehouseConfig.from_env()
    return str(cfg.bronze / "market_bars" / "**" / "*.parquet")


def _iso_to_ns(iso: str) -> int:
    d = _dt.datetime.fromisoformat(str(iso))
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    return int(d.timestamp() * 1_000_000_000)


def _connect():
    import duckdb
    return duckdb.connect()


def load_bars(symbol: str, timeframe: str = "5Min", *, start: Optional[str] = None,
              end: Optional[str] = None, config: Optional[LakehouseConfig] = None) -> dict:
    """Return a ``bars`` dict for one (symbol, timeframe), ascending, de-duplicated, float prices.

    Keys: ``o,h,l,c`` (float price), ``v`` (float volume), ``ts`` (int64 event ns, the bar OPEN),
    ``avail_ts`` (int64 availability ns, the bar CLOSE), ``vwap`` (float, NaN if absent),
    ``n`` (int trade_count), plus scalar ``symbol`` / ``timeframe``. Empty arrays if no rows.
    """
    glob = _bars_glob(config)
    rd = f"read_parquet('{glob}', hive_partitioning=true, union_by_name=true)"
    where = ["timeframe = ?", "symbol_id = ?"]
    params: list = [timeframe, str(symbol).upper().strip()]
    if start is not None:
        where.append("event_timestamp_ns >= ?"); params.append(_iso_to_ns(start))
    if end is not None:
        where.append("event_timestamp_ns < ?"); params.append(_iso_to_ns(end))
    q = (f"SELECT event_timestamp_ns, availability_timestamp_ns, bar_open_ticks, bar_high_ticks, "
         f"bar_low_ticks, bar_close_ticks, volume, trade_count, vwap_ticks, price_scale "
         f"FROM {rd} WHERE {' AND '.join(where)} ORDER BY event_timestamp_ns")
    con = _connect()
    try:
        rows = con.execute(q, params).fetchall()
    except Exception:  # noqa: BLE001 — corpus may be absent/partial; caller treats empty as "no data"
        rows = []
    finally:
        con.close()

    empty = {"o": np.empty(0), "h": np.empty(0), "l": np.empty(0), "c": np.empty(0),
             "v": np.empty(0), "ts": np.empty(0, dtype=np.int64), "avail_ts": np.empty(0, dtype=np.int64),
             "vwap": np.empty(0), "n": np.empty(0, dtype=np.int64),
             "symbol": str(symbol).upper().strip(), "timeframe": timeframe}
    if not rows:
        return empty

    arr = np.array(rows, dtype=object)
    ts = arr[:, 0].astype(np.int64)
    # de-duplicate on event timestamp (keep first); corpus is certified dup-free but guard anyway
    _, keep = np.unique(ts, return_index=True)
    keep.sort()
    arr = arr[keep]
    ts = ts[keep]
    scale = arr[:, 9].astype(np.float64)
    return {
        "o": arr[:, 2].astype(np.float64) / scale,
        "h": arr[:, 3].astype(np.float64) / scale,
        "l": arr[:, 4].astype(np.float64) / scale,
        "c": arr[:, 5].astype(np.float64) / scale,
        "v": arr[:, 6].astype(np.float64),
        "ts": ts,
        "avail_ts": arr[:, 1].astype(np.int64),
        "vwap": np.array([(x / s) if x is not None else np.nan
                          for x, s in zip(arr[:, 8], scale)], dtype=np.float64),
        "n": np.array([int(x) if x is not None else 0 for x in arr[:, 7]], dtype=np.int64),
        "symbol": str(symbol).upper().strip(),
        "timeframe": timeframe,
    }


@lru_cache(maxsize=16)
def available_symbols(timeframe: str = "5Min", config_root: Optional[str] = None) -> tuple:
    """Return the sorted tuple of symbols present in the self-describing corpus for a timeframe."""
    cfg = LakehouseConfig.from_env() if config_root is None else None
    glob = (f"{config_root}/bronze/market_bars/**/*.parquet" if config_root
            else str(cfg.bronze / "market_bars" / "**" / "*.parquet"))
    rd = f"read_parquet('{glob}', hive_partitioning=true, union_by_name=true)"
    con = _connect()
    try:
        rows = con.execute(
            f"SELECT DISTINCT symbol_id FROM {rd} WHERE timeframe = ? ORDER BY 1", [timeframe]
        ).fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    finally:
        con.close()
    return tuple(r[0] for r in rows)
