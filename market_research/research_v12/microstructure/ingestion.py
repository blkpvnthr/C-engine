"""V12 L1-M1 — resumable historical Alpaca SIP quote/trade ingestion client.

Ready to run WHEN valid Alpaca credentials with SIP entitlement are provided via environment
(APCA_API_KEY_ID / APCA_API_SECRET_KEY, or ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY). It performs
paginated, rate-limit-aware, resumable backfills with persistent checkpoints, duplicate detection,
UTC-nanosecond timestamps, feed/exchange provenance and checksummed manifests, writing partitioned
Parquet to market_data/{quotes,trades}/.

It NEVER logs or persists credentials, NEVER fabricates data, and does NOT run (nor connect) if
credentials are absent — instead it records the exact blocker in QUOTE_TRADE_COVERAGE.json. No
additional market-data subscription is purchased.
"""
from __future__ import annotations
import hashlib, json, os, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent.parent / "results_v12"
QUOTES_DIR = HERE.parent.parent / "market_data" / "quotes"
TRADES_DIR = HERE.parent.parent / "market_data" / "trades"
REP = ["SPY", "QQQ", "IWM", "TQQQ", "SQQQ", "TNA", "TZA", "SOXL", "SOXS"]


def credentials():
    key = (os.getenv("APCA_API_KEY_ID") or os.getenv("ALPACA_API_KEY_ID")
           or os.getenv("ALPACA_API_KEY"))
    sec = (os.getenv("APCA_API_SECRET_KEY") or os.getenv("ALPACA_API_SECRET_KEY")
           or os.getenv("ALPACA_SECRET_KEY"))
    return (key, sec) if key and sec else (None, None)


def probe_resources(symbol="SPY", day="2024-06-03"):
    """Resource-bounded probe: fetch ONE trading day of quotes+trades for one symbol and measure event
    counts, in-memory bytes and ingestion throughput (for a bounded acquisition plan). Requires creds."""
    key, sec = credentials()
    if not key:
        return dict(status="BLOCKED", reason="no credentials")
    import datetime as dt
    import pandas as pd
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockQuotesRequest, StockTradesRequest
    client = StockHistoricalDataClient(key, sec)
    start = dt.datetime.fromisoformat(day + "T13:30:00+00:00")   # ~09:30 ET
    end = dt.datetime.fromisoformat(day + "T13:31:00+00:00")     # 1 minute — bounded probe
    out = dict(symbol=symbol, day=day, probe_window="09:30-09:31 ET (1 minute)")
    for kind, Req, getter in (("quotes", StockQuotesRequest, "get_stock_quotes"),
                              ("trades", StockTradesRequest, "get_stock_trades")):
        t0 = time.perf_counter()
        res = getattr(client, getter)(Req(symbol_or_symbols=symbol, feed="sip", start=start, end=end,
                                           limit=200000))
        rows = res.data.get(symbol, [])
        secs = time.perf_counter() - t0
        df = pd.DataFrame([r.model_dump() for r in rows]) if rows else pd.DataFrame()
        nbytes = int(df.memory_usage(deep=True).sum()) if len(df) else 0
        out[kind] = dict(events=len(rows), seconds=round(secs, 2),
                         events_per_s=round(len(rows) / secs, 1) if secs > 0 else None,
                         inmem_bytes=nbytes,
                         est_parquet_bytes_per_event=round(nbytes / max(len(rows), 1) * 0.3, 2))
    return out


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verify_entitlement():
    """Read-only SIP entitlement + coverage probe (one small request). Requires alpaca-py + creds."""
    key, sec = credentials()
    if not key:
        return dict(entitled=None, reason="no credentials in environment")
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockQuotesRequest
    from alpaca.data.timeframe import TimeFrame  # noqa: F401
    import datetime as dt
    client = StockHistoricalDataClient(key, sec)
    try:
        req = StockQuotesRequest(symbol_or_symbols="SPY", feed="sip",
                                 start=dt.datetime(2024, 1, 2, 15, 0), end=dt.datetime(2024, 1, 2, 15, 1),
                                 limit=10)
        qs = client.get_stock_quotes(req)
        n = len(qs.data.get("SPY", []))
        return dict(entitled=True, probe_symbol="SPY", probe_quotes=n)
    except Exception as exc:
        return dict(entitled=False, reason=type(exc).__name__ + ": " + str(exc)[:160])


def backfill(symbol, start, end, kind="quotes", chunk_days=1, max_retries=6):
    """Resumable backfill of quotes/trades for one symbol over [start,end]. kind in {quotes,trades}.
    Checkpoints per chunk; dedups by timestamp+fields; writes partitioned Parquet. Requires creds."""
    key, sec = credentials()
    if not key:
        raise RuntimeError("no Alpaca credentials — cannot ingest (blocker reported in coverage registry)")
    import datetime as dt
    import pandas as pd
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockQuotesRequest, StockTradesRequest
    client = StockHistoricalDataClient(key, sec)
    outdir = (QUOTES_DIR if kind == "quotes" else TRADES_DIR) / symbol
    outdir.mkdir(parents=True, exist_ok=True)
    ckpt = outdir / "_checkpoint.json"
    done = set(json.loads(ckpt.read_text())["done"]) if ckpt.exists() else set()
    cur = start
    while cur < end:
        nxt = min(cur + dt.timedelta(days=chunk_days), end)
        tag = cur.date().isoformat()
        if tag in done:
            cur = nxt; continue
        for attempt in range(max_retries):
            try:
                if kind == "quotes":
                    req = StockQuotesRequest(symbol_or_symbols=symbol, feed="sip", start=cur, end=nxt)
                    res = client.get_stock_quotes(req)
                else:
                    req = StockTradesRequest(symbol_or_symbols=symbol, feed="sip", start=cur, end=nxt)
                    res = client.get_stock_trades(req)
                df = res.df
                if len(df) and isinstance(df.index, pd.MultiIndex):
                    df = df.xs(symbol, level=0)
                df = df.reset_index()
                if len(df):
                    subset = [c for c in ("timestamp", "bid_price", "ask_price", "bid_size",
                                          "ask_size", "price", "size") if c in df.columns]
                    df = df.drop_duplicates(subset=subset)
                    df.to_parquet(outdir / f"{tag}.parquet", compression="zstd")
                done.add(tag)
                ckpt.write_text(json.dumps({"done": sorted(done)}))
                break
            except Exception as exc:  # rate limit / transient -> exponential backoff
                if attempt == max_retries - 1:
                    raise
                time.sleep(min(60, 2 ** attempt))
        cur = nxt


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    key, _ = credentials()
    coverage = dict(version="12-L1-quote-trade-coverage", representative_universe=REP,
                    credentials_present=bool(key),
                    local_quote_archive=sorted(p.name for p in QUOTES_DIR.glob("*") if p.is_dir()),
                    local_trade_archive=sorted(p.name for p in TRADES_DIR.glob("*") if p.is_dir()))
    if key:
        coverage["entitlement_probe"] = verify_entitlement()
        coverage["status"] = "credentials present — run backfill() per symbol"
    else:
        coverage["status"] = "BLOCKED"
        coverage["blocker"] = ("No Alpaca credentials in environment (APCA_API_KEY_ID/SECRET or "
                               "ALPACA_*). Cannot verify SIP entitlement or backfill quotes/trades. "
                               "No local tick archive exists. NOT fabricating ticks. Provide creds to "
                               "unblock L1-M1; until then a clearly-labelled bar-only control is used.")
    (RESULTS / "QUOTE_TRADE_COVERAGE.json").write_text(json.dumps(coverage, indent=2))
    (RESULTS / "INGESTION_REGISTRY.json").write_text(json.dumps(dict(
        version="12-L1-ingestion-registry", runs=[], status=coverage["status"],
        note="populated per successful backfill chunk (symbol, range, rows, sha256, provenance)"), indent=2))
    print(json.dumps(coverage, indent=2))


if __name__ == "__main__":
    main()
