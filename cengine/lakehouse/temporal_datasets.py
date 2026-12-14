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
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import numpy as np

import operational_paths
from cengine.lakehouse.config import LakehouseConfig

TEMPORAL_DATASETS_VERSION = "atpi-temporal-datasets-1.0.0"
GOLD_TEMPORAL_SCHEMA_VERSION = "atpi-gold-temporal-1.0.0"
_ET = ZoneInfo("America/New_York")
_REGISTRY = operational_paths.operational_path("reports", "atpi", "data_role_registry.json")

# Fallback frozen splits (mirror reports/atpi/data_role_registry.json; registry is source of truth).
_FALLBACK_SPLITS = {
    "TRAIN": ("2020-01-01", "2024-06-30"),
    "DEVELOPMENT_VALIDATION": ("2024-07-01", "2025-06-30"),
    "CALIBRATION": ("2025-07-01", "2025-12-31"),
    "INDEPENDENT_HOLDOUT": ("2026-01-01", "2026-11-27"),
}
# ordered most-recent-first so boundary dates resolve deterministically
_SPLIT_ORDER = ("INDEPENDENT_HOLDOUT", "CALIBRATION", "DEVELOPMENT_VALIDATION", "TRAIN")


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


# ----------------------------------------------------------------------------------------------
# M9.2 — dataset assembly (frozen splits + roles + per-decision features/sequences/labels)
# ----------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _frozen_splits() -> dict:
    try:
        reg = json.loads(_REGISTRY.read_text())
        fs = reg["frozen_chronological_splits"]
        return {k: (fs[k][0], fs[k][1]) for k in _SPLIT_ORDER if k in fs}
    except Exception:  # noqa: BLE001
        return dict(_FALLBACK_SPLITS)


@lru_cache(maxsize=1)
def _roles() -> dict:
    try:
        reg = json.loads(_REGISTRY.read_text())
        out = {}
        for role, syms in reg.get("roles", {}).items():
            for s in syms:
                out[s] = role
        for s in reg.get("consumed_excluded", []):
            out.setdefault(s, "consumed")
        return out
    except Exception:  # noqa: BLE001
        return {}


def decision_split(ts_ns: int, splits: Optional[dict] = None) -> str:
    """Map a decision timestamp (ns) to its FROZEN chronological split by ET calendar date."""
    sp = splits or _frozen_splits()
    d = _dt.datetime.fromtimestamp(int(ts_ns) / 1e9, tz=_ET).date().isoformat()
    for name in _SPLIT_ORDER:
        if name in sp and sp[name][0] <= d <= sp[name][1]:
            return name
    return "none"


def role_for(symbol: str) -> str:
    return _roles().get(str(symbol).upper().strip(), "unregistered")


def build_symbol_dataset(symbol: str, timeframe: str = "5Min", *, horizon_bars: int, window: int,
                         decision_stride: int = 1, warmup: int = 120,
                         favorable_barrier: float = 0.01, adverse_barrier: float = 0.005,
                         protective_stop: float = 0.005, cost_frac: float = 0.0004,
                         config: Optional[LakehouseConfig] = None) -> Optional[dict]:
    """Per-decision-bar dataset for one (symbol, timeframe): features, sequences, path labels, splits.

    Decision at bar ``e`` (info available at its close); execution at ``e+1`` open. Only rows with a
    fully-finite feature window AND a resolvable (non-censored) forward horizon are kept.
    """
    from cengine.alpha.temporal.path_outcomes import compute_path_outcomes
    from cengine.alpha.temporal.sequences import atpi_bar_features, build_sequences

    bars = load_bars(symbol, timeframe, config=config)
    n = len(bars["c"])
    if n < warmup + window + horizon_bars + 2:
        return None
    names, X = atpi_bar_features(bars)
    lo = max(warmup, window - 1)
    hi = n - horizon_bars - 1                          # need exec(e+1)+horizon within range
    if hi <= lo:
        return None
    ends = np.arange(lo, hi, max(1, decision_stride), dtype=np.int64)
    # keep rows whose decision-bar feature vector is finite
    ends = ends[np.all(np.isfinite(X[ends]), axis=1)]
    if len(ends) == 0:
        return None
    seq, ends, seq_valid = build_sequences(X, window, end_indices=ends)
    ends = ends[seq_valid]; seq = seq[seq_valid]
    if len(ends) == 0:
        return None
    lab = compute_path_outcomes(bars, ends, horizon_bars=horizon_bars,
                                favorable_barrier=favorable_barrier, adverse_barrier=adverse_barrier,
                                protective_stop=protective_stop, cost_frac=cost_frac)
    keep = lab["valid"].astype(bool)
    ends = ends[keep]; seq = seq[keep]
    if len(ends) == 0:
        return None

    decision_ts = bars["avail_ts"][ends].astype(np.int64)      # info available at the decision bar close
    first_barrier = lab["first_barrier"][keep]
    barrier_code = np.where(first_barrier == "favorable", 1,
                            np.where(first_barrier == "adverse", 0, 2)).astype(np.int64)
    split = np.array([decision_split(int(t)) for t in decision_ts], dtype=object)
    return {
        "symbol": np.array([symbol] * len(ends), dtype=object),
        "feature_names": names,
        "X_feat": X[ends],
        "X_seq": seq,
        "decision_idx": ends.astype(np.int64),
        "decision_ts": decision_ts,
        "exec_ts": lab["exec_ts"][keep].astype(np.int64),
        "exec_price": lab["exec_price"][keep],
        "split": split,
        "role": np.array([role_for(symbol)] * len(ends), dtype=object),
        "y_fwd_return_gross": lab["fwd_return_gross"][keep],
        "y_fwd_return_net": lab["fwd_return_net"][keep],
        "y_mae": lab["mae"][keep],
        "y_mfe": lab["mfe"][keep],
        "y_fav_first": (barrier_code == 1).astype(np.int64),
        "y_barrier_code": barrier_code,
        "y_stop_hit": lab["stop_hit"][keep].astype(np.int64),
        "y_resolved_net": lab["resolved_net_return"][keep],
        "session_crossed": lab["session_crossed"][keep].astype(np.int64),
    }


_STACK_KEYS = ("symbol", "X_feat", "X_seq", "decision_idx", "decision_ts", "exec_ts", "exec_price",
               "split", "role", "y_fwd_return_gross", "y_fwd_return_net", "y_mae", "y_mfe",
               "y_fav_first", "y_barrier_code", "y_stop_hit", "y_resolved_net", "session_crossed")


def build_atpi_dataset(symbols, timeframe: str = "5Min", *, horizon_bars: int, window: int,
                       decision_stride: int = 1, **kw) -> dict:
    """Stack ``build_symbol_dataset`` across symbols into one dataset (shared feature schema)."""
    parts = []
    names = None
    for s in symbols:
        ds = build_symbol_dataset(s, timeframe, horizon_bars=horizon_bars, window=window,
                                  decision_stride=decision_stride, **kw)
        if ds is None:
            continue
        names = ds["feature_names"]
        parts.append(ds)
    if not parts:
        return {"feature_names": (), "decision_ts": np.empty(0, np.int64)}
    out = {"feature_names": names, "timeframe": timeframe, "horizon_bars": horizon_bars,
           "window": window}
    for k in _STACK_KEYS:
        arrs = [p[k] for p in parts]
        out[k] = np.concatenate(arrs, axis=0)
    return out


def persist_gold(dataset: dict, dataset_id: str, *, source_feed: str = "sip",
                 config: Optional[LakehouseConfig] = None) -> dict:
    """Persist the per-decision rows (flat features + labels + metadata) to gold parquet + manifest.

    Sequences are reconstructable from the per-bar feature matrix, so gold stores the flat decision
    rows; the manifest carries the dataset-level contract fields (§9).
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    cfg = config or LakehouseConfig.from_env()
    out_dir = cfg.gold / "atpi_temporal" / dataset_id
    out_dir.mkdir(parents=True, exist_ok=True)
    names = list(dataset["feature_names"])
    n = len(dataset["decision_ts"])
    cols = {f"feat_{nm}": dataset["X_feat"][:, i] for i, nm in enumerate(names)}
    for k in ("symbol", "decision_idx", "decision_ts", "exec_ts", "exec_price", "split", "role",
              "y_fwd_return_gross", "y_fwd_return_net", "y_mae", "y_mfe", "y_fav_first",
              "y_barrier_code", "y_stop_hit", "y_resolved_net", "session_crossed"):
        cols[k] = dataset[k]
    cols["schema_version"] = np.array([GOLD_TEMPORAL_SCHEMA_VERSION] * n, dtype=object)
    cols["source_feed"] = np.array([source_feed] * n, dtype=object)
    table = pa.table({k: pa.array(list(v)) for k, v in cols.items()})
    part = out_dir / "part-0000.parquet"
    pq.write_table(table, part)
    checksum = hashlib.sha256(part.read_bytes()).hexdigest()
    manifest = {
        "dataset_id": dataset_id,
        "schema_version": GOLD_TEMPORAL_SCHEMA_VERSION,
        "feature_version": __import__("cengine.alpha.temporal.sequences",
                                      fromlist=["ATPI_FEATURE_VERSION"]).ATPI_FEATURE_VERSION,
        "path_label_version": __import__("cengine.alpha.temporal.path_outcomes",
                                         fromlist=["PATH_OUTCOMES_VERSION"]).PATH_OUTCOMES_VERSION,
        "source_feed": source_feed,
        "timeframe": dataset.get("timeframe"),
        "observation_window": dataset.get("window"),
        "prediction_horizon_bars": dataset.get("horizon_bars"),
        "execution_assumption": "long entry at next-bar open + cost_frac; conservative stop-before-target fill",
        "rows": n,
        "feature_names": names,
        "instruments": sorted(set(map(str, dataset["symbol"].tolist()))),
        "splits_present": sorted(set(map(str, dataset["split"].tolist()))),
        "roles_present": sorted(set(map(str, dataset["role"].tolist()))),
        "part_file": str(part),
        "checksum": checksum,
        "provenance": "genuine SIP bronze market_bars via cengine.lakehouse.temporal_datasets",
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
    return manifest


# ----------------------------------------------------------------------------------------------
# M9.11 — in-session fresh loader: historical self-describing bars + live (schema-evolved) bars
# ----------------------------------------------------------------------------------------------
_TF_SECONDS = {"1Min": 60, "5Min": 300, "15Min": 900, "30Min": 1800, "1Hour": 3600, "1Day": 86400}


def _resample_live_to_tf(symbol: str, timeframe: str, live_lookback_days: int,
                         config: Optional[LakehouseConfig]) -> Optional[dict]:
    """Read live (schema-evolved, no-`timeframe`) bars for a symbol and resample to ``timeframe``.

    The live engine writes genuine bars (with open+ts) to bronze under partitions that dropped the
    ``timeframe`` column (M9.0 finding). We read those, floor event timestamps to the target interval,
    and aggregate OHLCV. The most recent (possibly in-progress) bucket is dropped to keep
    completed-bar semantics. Returns None on any failure (caller degrades to historical-only).
    """
    tf_s = _TF_SECONDS.get(timeframe, 300)
    bucket_ns = tf_s * 1_000_000_000
    glob = _bars_glob(config)
    rd = f"read_parquet('{glob}', hive_partitioning=true, union_by_name=true)"
    con = _connect()
    try:
        rows = con.execute(
            f"SELECT event_timestamp_ns, availability_timestamp_ns, bar_open_ticks, bar_high_ticks, "
            f"bar_low_ticks, bar_close_ticks, volume, price_scale FROM {rd} "
            f"WHERE timeframe IS NULL AND symbol_id = ? ORDER BY event_timestamp_ns", [symbol]
        ).fetchall()
    except Exception:  # noqa: BLE001
        return None
    finally:
        con.close()
    if not rows:
        return None
    arr = np.array(rows, dtype=object)
    ts = arr[:, 0].astype(np.int64)
    scale = arr[:, 7].astype(np.float64)
    o = arr[:, 2].astype(np.float64) / scale
    h = arr[:, 3].astype(np.float64) / scale
    low = arr[:, 4].astype(np.float64) / scale
    c = arr[:, 5].astype(np.float64) / scale
    v = arr[:, 6].astype(np.float64)
    bucket = (ts // bucket_ns) * bucket_ns
    out_ts, out_o, out_h, out_l, out_c, out_v = [], [], [], [], [], []
    uniq = np.unique(bucket)
    if len(uniq) <= 1:
        return None
    for b in uniq[:-1]:                                   # drop the last (possibly incomplete) bucket
        m = bucket == b
        out_ts.append(int(b)); out_o.append(float(o[m][0])); out_h.append(float(h[m].max()))
        out_l.append(float(low[m].min())); out_c.append(float(c[m][-1])); out_v.append(float(v[m].sum()))
    ts_arr = np.asarray(out_ts, dtype=np.int64)
    return {"o": np.asarray(out_o), "h": np.asarray(out_h), "l": np.asarray(out_l),
            "c": np.asarray(out_c), "v": np.asarray(out_v), "ts": ts_arr,
            "avail_ts": ts_arr + bucket_ns, "symbol": symbol, "timeframe": timeframe}


def _merge_bars(base: dict, extra: dict) -> dict:
    """Append ``extra`` bars strictly after ``base``'s last timestamp; keep ascending + deduped."""
    if base is None or len(base.get("c", [])) == 0:
        return extra
    cut = int(base["ts"][-1])
    keep = extra["ts"] > cut
    if not np.any(keep):
        return base
    out = {}
    for k in ("o", "h", "l", "c", "v", "ts", "avail_ts"):
        out[k] = np.concatenate([np.asarray(base[k]), np.asarray(extra[k])[keep]])
    out["vwap"] = base.get("vwap", np.full(len(base["c"]), np.nan))
    out["vwap"] = np.concatenate([np.asarray(out["vwap"]), np.full(int(keep.sum()), np.nan)])
    out["n"] = base.get("n", np.zeros(len(base["c"]), dtype=np.int64))
    out["n"] = np.concatenate([np.asarray(out["n"]), np.zeros(int(keep.sum()), dtype=np.int64)])
    out["symbol"] = base.get("symbol"); out["timeframe"] = base.get("timeframe")
    return out


def load_bars_fresh(symbol: str, timeframe: str = "5Min", *, live_lookback_days: int = 4,
                    config: Optional[LakehouseConfig] = None) -> dict:
    """Historical self-describing bars + live (resampled) bars for in-session shadow inference.

    Fail-safe: any error in the live path returns the historical series unchanged, so a shadow
    consumer always gets a valid (if possibly stale) series. Staleness is handled downstream by the
    inference freshness contract.
    """
    base = load_bars(symbol, timeframe, config=config)
    try:
        live = _resample_live_to_tf(symbol, timeframe, live_lookback_days, config)
        if live is not None:
            base = _merge_bars(base, live)
    except Exception:  # noqa: BLE001
        pass
    return base
