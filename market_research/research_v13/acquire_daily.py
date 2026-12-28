"""V13 M0 — daily dividend+split-adjusted bar acquisition for the multi-day horizon.

Pulls DAILY bars (adjustment=all => total-return correct) for the 54-symbol universe from the Alpaca
SIP data REST API, 2016-01-04 -> today, paginating on next_page_token. Writes one parquet per symbol
plus a provenance manifest with per-symbol row counts, date span and SHA-256 integrity hashes. Raw data
is gitignored (regenerable); only the manifest is a tracked deliverable.

Honest scope: adjustment=all applies Alpaca's split AND cash-dividend adjustment, so multi-week holding
returns are total-return (not price-only) — essential and non-negotiable for cross-sectional momentum,
which would otherwise be biased against high-yield instruments (TLT/HYG/LQD/XLU/XLP). The universe,
feed, adjustment and date window are recorded in the manifest; nothing is fabricated or back-filled.

No orders, no live trading, no credential mutation — read-only market-data acquisition.
"""
from __future__ import annotations
import hashlib, json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
DATA = HERE / "daily_data"
DATA_HOST = "https://data.alpaca.markets"
UNIVERSE = ["SPY", "QQQ", "IWM", "DIA", "RSP", "VTI", "XLK", "XLC", "XLY", "XLF", "XLI", "XLE",
            "XLB", "XLV", "XLP", "XLU", "XLRE", "SOXX", "TQQQ", "SQQQ", "UPRO", "SPXU", "SOXL",
            "SOXS", "TNA", "TZA", "RWM", "TECL", "TECS", "TLT", "IEF", "HYG", "LQD", "GLD", "SLV",
            "USO", "UUP", "AAPL", "MSFT", "NVDA", "AMD", "AVGO", "META", "GOOGL", "AMZN", "TSLA",
            "JPM", "GS", "XOM", "CVX", "UNH", "LLY", "CAT", "GE"]
START = "2016-01-01T00:00:00Z"
FEED = "sip"
ADJUSTMENT = "all"   # split + dividend => total return


def _load_env(env_path=Path("/Users/blkpvnthr/C-engine/.env")):
    for line in env_path.read_text().splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def _headers():
    return {"APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
            "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"]}


def fetch_daily(symbols, start=START, end=None, feed=FEED, adjustment=ADJUSTMENT, session=None):
    """Return {symbol: DataFrame(date, open, high, low, close, volume, trade_count, vwap)} total-return adjusted."""
    sess = session or requests.Session()
    end = end or datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
    rows = {s: [] for s in symbols}
    token = None
    while True:
        params = dict(symbols=",".join(symbols), timeframe="1Day", adjustment=adjustment,
                      start=start, end=end, feed=feed, limit=10000)
        if token:
            params["page_token"] = token
        for attempt in range(5):
            r = sess.get(f"{DATA_HOST}/v2/stocks/bars", headers=_headers(), params=params, timeout=60)
            if r.status_code == 200:
                break
            if r.status_code in (429, 500, 502, 503):
                time.sleep(1.5 * (attempt + 1)); continue
            raise RuntimeError(f"Alpaca bars {r.status_code}: {r.text[:300]}")
        j = r.json()
        for sym, bars in (j.get("bars") or {}).items():
            for b in bars:
                rows[sym].append((b["t"], b["o"], b["h"], b["l"], b["c"], b["v"],
                                  b.get("n", 0), b.get("vw", np.nan)))
        token = j.get("next_page_token")
        if not token:
            break
    out = {}
    for s, rs in rows.items():
        if not rs:
            continue
        df = pd.DataFrame(rs, columns=["t", "open", "high", "low", "close", "volume", "trade_count", "vwap"])
        df["date"] = pd.to_datetime(df["t"], utc=True).dt.tz_convert("America/New_York").dt.normalize().dt.tz_localize(None)
        df = df.drop(columns="t").drop_duplicates("date").sort_values("date").reset_index(drop=True)
        out[s] = df[["date", "open", "high", "low", "close", "volume", "trade_count", "vwap"]]
    return out


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def acquire(symbols=UNIVERSE, start=START, feed=FEED, adjustment=ADJUSTMENT):
    _load_env()
    DATA.mkdir(parents=True, exist_ok=True)
    frames = fetch_daily(symbols, start=start, feed=feed, adjustment=adjustment)
    man = dict(version="13-M0-daily-acquisition", feed=feed, adjustment=adjustment, start=start,
               acquired_utc=datetime.now(timezone.utc).isoformat(), universe=symbols, symbols={})
    for s in symbols:
        df = frames.get(s)
        if df is None or df.empty:
            man["symbols"][s] = dict(rows=0, note="NO DATA RETURNED")
            continue
        p = DATA / f"{s}.parquet"
        df.to_parquet(p, index=False)
        man["symbols"][s] = dict(rows=int(len(df)), first=str(df["date"].iloc[0].date()),
                                 last=str(df["date"].iloc[-1].date()), sha256=_sha256(p),
                                 bytes=p.stat().st_size)
    out_man = HERE.parent / "results_v13"
    out_man.mkdir(parents=True, exist_ok=True)
    (out_man / "DAILY_ACQUISITION_MANIFEST.json").write_text(json.dumps(man, indent=2))
    return man


if __name__ == "__main__":
    m = acquire()
    ok = {s: v for s, v in m["symbols"].items() if v.get("rows", 0) > 0}
    bad = {s: v for s, v in m["symbols"].items() if v.get("rows", 0) == 0}
    spans = sorted({(v["first"], v["last"]) for v in ok.values()})
    print(f"acquired {len(ok)}/{len(m['symbols'])} symbols; "
          f"rows range [{min(v['rows'] for v in ok.values())}, {max(v['rows'] for v in ok.values())}]")
    print("common-ish span sample:", spans[:3], "...", spans[-3:])
    if bad:
        print("NO DATA:", list(bad))
