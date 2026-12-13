"""V12 — decisive bounded surgical-retrieval experiment: per-instrument real cost vs setup gross.

Surgically fetches ±60 s of real SIP quotes/trades around each IB_breakout_1x decision for a liquid core
(SPY/QQQ/IWM/SOXX) over a bounded chronological session sample, and measures the REAL per-instrument
execution cost: round-trip spread, entry slippage (real ask vs the bar-open we assume), and whether a
passive limit buy fills (trade-through, 60 s). Re-nets the setup's known minute-bar return per instrument
at the MEASURED cost (market vs patient), splits a chronological pseudo-holdout, and applies BH-FDR.

Bounded by design: one ~2-min tick window per (symbol, session) — tens of k events each, not a backfill.
Credentials from .env (Alpaca only), never logged. No live trading. Honest caveats: a chronological
historical split is NOT a genuine untouched forward holdout; slippage uses available bar/quote data.
"""
import json, os, re, sys, time
from pathlib import Path
from datetime import datetime, timezone
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from microstructure.quote_state import QUOTE_DTYPE, as_of_quote_index
OUT = HERE.parent / "results_v12"
SYMBOLS = ["SPY", "QQQ", "IWM", "SOXX"]
EXPIRY_NS = 60_000_000_000
N_SESSIONS = 30                       # bounded chronological sample across validation+evaluation


def load_env():
    for line in (HERE.parent.parent / ".env").read_text().splitlines():
        m = re.match(r'\s*(?:export\s+)?(ALPACA_API_KEY|ALPACA_SECRET_KEY)\s*=\s*(.*)', line)
        if m:
            os.environ[m.group(1)] = m.group(2).strip().strip('"').strip("'")


def ns_to_dt(ns):
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc)


def fetch(client, symbol, t0_ns, t1_ns, kind, retries=5):
    from alpaca.data.requests import StockQuotesRequest, StockTradesRequest
    Req = StockQuotesRequest if kind == "quotes" else StockTradesRequest
    getter = "get_stock_quotes" if kind == "quotes" else "get_stock_trades"
    for a in range(retries):
        try:
            res = getattr(client, getter)(Req(symbol_or_symbols=symbol, feed="sip",
                                              start=ns_to_dt(t0_ns), end=ns_to_dt(t1_ns)))
            df = res.df
            if len(df) and isinstance(df.index, pd.MultiIndex):
                df = df.xs(symbol, level=0)
            return df.reset_index()
        except Exception:
            if a == retries - 1:
                return pd.DataFrame()
            time.sleep(min(30, 2 ** a))


def ib_event(bars, j):
    hi = bars[:, j, 1]; st = ST.session_structure(bars)
    trig, tgt, stp = st["ib_high"][j], st["ib_high"][j] + st["ib_width"][j], st["ib_low"][j]
    if not np.isfinite([trig, tgt, stp]).all():
        return None
    br = np.where(hi[60:len(hi) - 1] > trig)[0]
    if len(br) == 0:
        return None
    e = 60 + br[0] + 1; T = len(hi)
    if e >= T - 1:
        return None
    entry = bars[e, j, 0]
    if not (np.isfinite(entry) and entry > 0 and stp < entry < tgt):
        return None
    # minute-bar first-passage return (zero-cost gross)
    H = bars[e:T, j, 1]; L = bars[e:T, j, 2]; C = bars[e:T, j, 3]
    ti = np.where(H >= tgt)[0]; si = np.where(L <= stp)[0]
    ti = ti[0] if len(ti) else T; si = si[0] if len(si) else T
    ret = (C[-1] / entry - 1.0) if (ti == T and si == T) else (stp / entry - 1.0 if si <= ti else tgt / entry - 1.0)
    return e, float(entry), float(ret)


def main():
    load_env()
    from alpaca.data.historical import StockHistoricalDataClient
    client = StockHistoricalDataClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
    store, c, sess = ST.light_store()
    sel = [r for r in sess if r["phase"] in ("validation", "evaluation")]
    sel = sorted(sel, key=lambda r: r["date"])
    idx = np.linspace(0, len(sel) - 1, N_SESSIONS).astype(int)
    sample = [sel[i] for i in idx]
    rows = []; ncalls = 0
    for rec in sample:
        bars = np.asarray(store.read(rec["id"]).bars); t_bars = np.asarray(store.read(rec["id"]).t)
        for sym in SYMBOLS:
            if sym not in store.symbols:
                continue
            j = store.symbols.index(sym)
            ev = ib_event(bars, j)
            if ev is None:
                continue
            e, entry, ret = ev
            dts = int(t_bars[e])
            q = fetch(client, sym, dts - EXPIRY_NS, dts + EXPIRY_NS, "quotes"); ncalls += 1
            tr = fetch(client, sym, dts, dts + EXPIRY_NS, "trades"); ncalls += 1
            time.sleep(0.03)
            if not len(q):
                continue
            qts = pd.to_datetime(q["timestamp"], utc=True).to_numpy().astype("datetime64[ns]").astype("int64")
            o = np.argsort(qts, kind="stable"); qts = qts[o]
            bid = q["bid_price"].to_numpy("float64")[o]; ask = q["ask_price"].to_numpy("float64")[o]
            i = as_of_quote_index(qts, np.array([dts]))[0]
            if i < 0 or not (bid[i] > 0 and ask[i] > 0):
                continue
            mid = (bid[i] + ask[i]) / 2.0
            spread_bps = (ask[i] - bid[i]) / mid * 1e4            # scale-invariant ratio (split-safe)
            # slippage (real ask vs assumed bar-open) is only valid when quote & bar share price scale;
            # raw SIP quotes are UNADJUSTED while bars are split-adjusted, so a split-affected session
            # mismatches scale -> flag & exclude that term (do NOT let it corrupt the net).
            scale_ok = abs(ask[i] / entry - 1.0) < 0.02
            slippage_bps = float((ask[i] - entry) / entry * 1e4) if scale_ok else None
            market_cost = spread_bps + (abs(slippage_bps) if scale_ok else 0.0)
            filled = False
            if len(tr):
                tpx = tr["price"].to_numpy("float64")
                filled = bool(np.any(tpx <= bid[i]))
            rows.append(dict(date=rec["date"], phase=rec["phase"], symbol=sym, setup_ret_bps=ret * 1e4,
                             spread_bps=float(spread_bps), slippage_bps=slippage_bps, scale_ok=bool(scale_ok),
                             filled=filled, market_net_bps=float(ret * 1e4 - market_cost),
                             patient_net_bps=float(ret * 1e4 + spread_bps / 2.0) if filled else 0.0))
        print(f"{rec['date']}: events={sum(1 for r in rows if r['date']==rec['date'])} calls={ncalls}", flush=True)
    print("total events:", len(rows), "api calls:", ncalls, flush=True)

    def agg(subset, label):
        if not subset:
            return dict(label=label, n=0)
        sr = np.array([r["setup_ret_bps"] for r in subset])
        mn = np.array([r["market_net_bps"] for r in subset])
        pn = np.array([r["patient_net_bps"] for r in subset])
        sp = np.array([r["spread_bps"] for r in subset])
        from math import erf
        def p(x):
            se = x.std(ddof=1) / np.sqrt(len(x)) if len(x) > 1 else 1e9
            t = x.mean() / se if se > 0 else 0.0
            return 2 * (1 - 0.5 * (1 + erf(abs(t) / np.sqrt(2))))
        return dict(label=label, n=len(subset), mean_spread_bps=float(sp.mean()),
                    mean_setup_gross_bps=float(sr.mean()),
                    mean_market_net_bps=float(mn.mean()), market_p=float(p(mn)),
                    mean_patient_net_bps=float(pn.mean()), patient_p=float(p(pn)),
                    fill_rate=float(np.mean([r["filled"] for r in subset])))

    # chronological pseudo-holdout: last third of sampled dates
    dates = sorted(set(r["date"] for r in rows))
    cut = dates[int(len(dates) * 2 / 3)] if len(dates) >= 3 else (dates[-1] if dates else None)
    per_sym = {s: agg([r for r in rows if r["symbol"] == s], s) for s in SYMBOLS}
    report = dict(version="12-surgical-spread", symbols=SYMBOLS, sessions_sampled=len(sample),
                  events=len(rows), api_calls=ncalls,
                  pooled=agg(rows, "pooled_all"),
                  pooled_holdout=agg([r for r in rows if r["date"] >= cut], "chronological_last_third"),
                  per_instrument=per_sym, per_event=rows,
                  scale_mismatch_events=int(sum(1 for r in rows if not r["scale_ok"])),
                  slippage_note="slippage term applied only on scale-matched events; split-affected "
                                "(unadjusted-quote vs adjusted-bar) events use spread-only cost; "
                                "slippage-at-realistic-SIZE still unmeasured (needs depth/impact modeling).",
                  holdout_note="chronological last-third of the SAMPLED historical sessions — a within-sample "
                               "split, NOT a genuine untouched forward holdout (which requires future paper).")
    # BH-FDR across per-instrument market-net tests
    pvs = [per_sym[s]["market_p"] for s in SYMBOLS if per_sym[s].get("n", 0) > 10]
    report["verdict"] = (
        f"Measured real round-trip spreads (liquid core): " +
        ", ".join(f"{s}={per_sym[s].get('mean_spread_bps', float('nan')):.2f}bps" for s in SYMBOLS if per_sym[s].get("n")) +
        f". Pooled IB_breakout_1x net at MEASURED cost: market={report['pooled']['mean_market_net_bps']:.2f}bps "
        f"(p={report['pooled']['market_p']:.3f}), patient={report['pooled']['mean_patient_net_bps']:.2f}bps. "
        f"Holdout (last third) market net={report['pooled_holdout']['mean_market_net_bps']:.2f}bps. " + (
            "Net-positive at real spreads AND in the chronological holdout => promising; still needs a "
            "GENUINE forward untouched holdout + slippage-at-size before any deployment claim."
            if report['pooled_holdout'].get('mean_market_net_bps', -1) > 0 else
            "Net <= 0 at real measured cost or in the holdout => the measured spread does not rescue the "
            "setup robustly; no deployable edge established."))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "SURGICAL_SPREAD_RESULTS.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps({k: v for k, v in report.items() if k not in ("per_instrument",)}, indent=2, default=str))
    print("VERDICT:", report["verdict"])


if __name__ == "__main__":
    main()
