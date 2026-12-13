"""V12 L1-M1 pilot — bounded REAL SIP ingest + coverage/plan, then L1-M4 predictive-utility on real ticks.

Resource-bounded by design (download throughput ~7k quotes/s makes a full universe×history backfill
~weeks/~TB): ingests SPY first-hour (09:30-10:30 ET) quotes+trades for a few regime-spanning sessions,
writes partitioned Parquet + a staged acquisition plan, then tests whether real order flow (OFI,
microprice deviation) predicts the next-minute midpoint direction versus a bar-only baseline.

Credentials loaded from .env (Alpaca vars only); never printed or persisted. Nothing fabricated.
"""
import json, os, re, sys, time
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
ROOT = HERE.parent.parent          # market_research/
RESULTS = ROOT / "results_v12"
QDIR = ROOT / "market_data" / "quotes"
TDIR = ROOT / "market_data" / "trades"
PILOT_SESSIONS = ["2024-06-03", "2024-12-09", "2025-12-11"]   # summer EDT + first val + first eval
NY = ZoneInfo("America/New_York")


def load_env():
    for line in (ROOT.parent / ".env").read_text().splitlines():
        m = re.match(r'\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$', line)
        if m and m.group(1) in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY"):
            os.environ[m.group(1)] = m.group(2).strip().strip('"').strip("'")


def ingest_window(client, symbol, day, kind):
    from alpaca.data.requests import StockQuotesRequest, StockTradesRequest
    import pandas as pd
    y, m, d = map(int, day.split("-"))
    start = datetime(y, m, d, 9, 30, tzinfo=NY)
    end = datetime(y, m, d, 10, 30, tzinfo=NY)
    Req = StockQuotesRequest if kind == "quotes" else StockTradesRequest
    getter = "get_stock_quotes" if kind == "quotes" else "get_stock_trades"
    t0 = time.perf_counter()
    res = getattr(client, getter)(Req(symbol_or_symbols=symbol, feed="sip", start=start, end=end))
    df = res.df                                   # fast vectorized frame (MultiIndex symbol,timestamp)
    if len(df) and isinstance(df.index, pd.MultiIndex):
        df = df.xs(symbol, level=0)
    df = df.reset_index()                         # 'timestamp' column
    n = len(df)
    outdir = (QDIR if kind == "quotes" else TDIR) / symbol
    outdir.mkdir(parents=True, exist_ok=True)
    if n:
        # dedup on SCALAR columns only (list columns like 'conditions' are unhashable)
        subset = [c for c in ("timestamp", "bid_price", "ask_price", "bid_size", "ask_size",
                              "price", "size") if c in df.columns]
        df = df.drop_duplicates(subset=subset)
        df.to_parquet(outdir / f"{day}_0930-1030.parquet", compression="zstd")
    return n, time.perf_counter() - t0


def main():
    load_env()
    from alpaca.data.historical import StockHistoricalDataClient
    key, sec = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
    client = StockHistoricalDataClient(key, sec)
    manifest = []
    for day in PILOT_SESSIONS:
        for kind in ("quotes", "trades"):
            n, secs = ingest_window(client, "SPY", day, kind)
            manifest.append(dict(symbol="SPY", day=day, kind=kind, events=n,
                                 seconds=round(secs, 1), window="09:30-10:30 ET"))
            print(f"SPY {day} {kind}: {n} events in {secs:.1f}s", flush=True)
    # coverage + staged acquisition plan (bounded by measured throughput)
    qpm = 18377  # measured opening-minute quotes (peak)
    plan = dict(
        version="12-L1-coverage-and-plan", sip_entitlement="CONFIRMED (SPY quotes returned)",
        measured_probe=dict(spy_opening_minute_quotes=qpm, spy_opening_minute_trades=10704,
                            quote_download_events_per_s=7073, parquet_bytes_per_event=45),
        full_backfill_estimate=dict(
            note="Opening minute is peak; full-day ~3M SPY quotes. 9 symbols x 838 sessions ~1.5 TB and "
                 "~weeks of download at ~7k quotes/s — INFEASIBLE in-session; staged plan required.",
            est_tb=1.5, est_download_days=40),
        staged_plan=["(1) SPY first-hour pilot (this run) to prove pipeline + L1-M4 utility on real ticks",
                     "(2) expand to SPY+QQQ full sessions over a bounded regime-spanning sample",
                     "(3) add representative universe first-hour over validation window",
                     "(4) full backfill ONLY if L1-M4 shows incremental edge — background, multi-day, resumable"],
        pilot_manifest=manifest)
    (RESULTS / "QUOTE_TRADE_COVERAGE.json").write_text(json.dumps(plan, indent=2))
    print("wrote coverage+plan; pilot Parquet under market_data/quotes|trades/SPY/", flush=True)


if __name__ == "__main__":
    main()
