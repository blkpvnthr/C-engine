"""V13 M6 — bounded volatility-risk-premium probe (SPY short ATM straddle, monthly, held to expiry).

Alpaca options snapshots expose NO implied vol / greeks, so the VRP is measured directly in P&L space:
each month sell the ~30-DTE at-the-money SPY straddle, collect the entry premium, settle at expiry
intrinsic |S_T - K|; net of a conservative one-way entry spread. Mean net P&L > 0 => implied exceeded
realized (positive VRP). HONEST SCOPE: Alpaca options history starts ~2024-06, giving only ~28 monthly
cycles — far too few to FALSIFY a strategy with short-vol's fat left tail, so the verdict is capped at
NEED-MORE-DATA / QUARANTINE no matter the sign. This is a measurement, not a deployable edge, and makes
no claim the RL may train on.
"""
from __future__ import annotations
import json, os, sys, time
from datetime import date, timedelta
from pathlib import Path
import numpy as np
import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import panel as P
OUT = HERE.parent / "results_v13"
DATA = "https://data.alpaca.markets"
ENTRY_SPREAD_FRAC = 0.02   # conservative one-way entry friction as fraction of premium (SPY ATM ~tight)


def _env():
    for line in Path("/Users/blkpvnthr/C-engine/.env").read_text().splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1); os.environ.setdefault(k.strip(), v.strip())
    return {"APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"], "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"]}


def third_friday(y, m):
    d = date(y, m, 1)
    first_fri = d + timedelta(days=(4 - d.weekday()) % 7)
    return first_fri + timedelta(days=14)


def occ(expiry: date, cp: str, strike: float):
    return f"SPY{expiry:%y%m%d}{cp}{int(round(strike*1000)):08d}"


def contract_price_on(h, sym, start, end, sess):
    r = sess.get(f"{DATA}/v1beta1/options/bars", headers=h,
                 params=dict(symbols=sym, timeframe="1Day", start=start, end=end, limit=20), timeout=30)
    if r.status_code != 200:
        return None
    bars = (r.json().get("bars") or {}).get(sym) or []
    return bars[0] if bars else None


def run():
    h = _env(); sess = requests.Session()
    panel = P.load()
    j = panel.symbols.index("SPY")
    spy_close = pd.Series(panel.close[:, j], index=panel.dates).dropna()
    cycles = []
    # monthly entries from 2024-07 to 2026-11 (bounded by options history)
    months = [(y, m) for y in (2024, 2025, 2026) for m in range(1, 13)
              if (y, m) >= (2024, 7) and (y, m) <= (2026, 11)]
    for (y, m) in months:
        entry_candidates = spy_close[(spy_close.index >= pd.Timestamp(y, m, 1))]
        if entry_candidates.empty:
            continue
        entry_dt = entry_candidates.index[0]
        S0 = float(entry_candidates.iloc[0])
        # expiry = third Friday 25-45 days out
        exp = third_friday(y, m)
        if (exp - entry_dt.date()).days < 20:
            ny, nm = (y + (m == 12)), (1 if m == 12 else m + 1)
            exp = third_friday(ny, nm)
        if pd.Timestamp(exp) > spy_close.index[-1]:
            continue
        ST_ser = spy_close[spy_close.index <= pd.Timestamp(exp)]
        if ST_ser.empty:
            continue
        ST = float(ST_ser.iloc[-1]); settle_dt = ST_ser.index[-1]
        start = entry_dt.strftime("%Y-%m-%dT00:00:00Z"); end = (entry_dt + pd.Timedelta(days=4)).strftime("%Y-%m-%dT00:00:00Z")
        # find a strike with both legs priced (nearest dollar, widen if missing)
        got = None
        for dk in (0, 1, -1, 2, -2, 3, -3):
            K = round(S0) + dk
            cb = contract_price_on(h, occ(exp, "C", K), start, end, sess)
            pb = contract_price_on(h, occ(exp, "P", K), start, end, sess)
            if cb and pb:
                got = (K, cb, pb); break
            time.sleep(0.05)
        if not got:
            cycles.append(dict(entry=str(entry_dt.date()), note="no priced ATM straddle found")); continue
        K, cb, pb = got
        premium = float(cb["c"]) + float(pb["c"])           # straddle entry premium (close)
        payoff = abs(ST - K)                                 # short straddle pays this at expiry
        gross = premium - payoff
        net = gross - ENTRY_SPREAD_FRAC * premium            # one-way entry friction; held to expiry (no exit)
        cycles.append(dict(entry=str(entry_dt.date()), expiry=str(exp), settle=str(settle_dt.date()),
                           S0=S0, K=K, ST=ST, premium=round(premium, 2), payoff=round(payoff, 2),
                           gross_pnl=round(gross, 2), net_pnl=round(net, 2),
                           net_ret_pct=round(net / S0 * 100, 3)))
    traded = [c for c in cycles if "net_ret_pct" in c]
    rr = np.array([c["net_ret_pct"] for c in traded]) / 100.0
    n = len(rr)
    stats = {}
    if n >= 2:
        from math import erf, sqrt
        se = rr.std(ddof=1) / sqrt(n); t = rr.mean() / se if se > 0 else 0.0
        stats = dict(n_cycles=n, mean_net_ret_pct=float(rr.mean() * 100), t_stat=float(t),
                     p_two=float(2 * (1 - 0.5 * (1 + erf(abs(t) / sqrt(2))))),
                     win_rate=float((rr > 0).mean()), worst_month_pct=float(rr.min() * 100),
                     best_month_pct=float(rr.max() * 100), ann_mean_pct=float(rr.mean() * 12 * 100))
    report = dict(version="13-M6-options-vrp", instrument="SPY ~30-DTE ATM short straddle, monthly, held to expiry",
                  entry_spread_frac=ENTRY_SPREAD_FRAC, history_limit="Alpaca options ~2024-06+ (bounded)",
                  stats=stats, cycles=cycles,
                  verdict=("NEED-MORE-DATA: " + (
                      f"measured mean net {stats.get('mean_net_ret_pct',0):+.2f}%/cycle "
                      f"(t={stats.get('t_stat',0):+.2f}, p={stats.get('p_two',1):.2f}, win={stats.get('win_rate',0):.0%}, "
                      f"worst={stats.get('worst_month_pct',0):+.1f}%) over only {n} cycles. "
                      "Too few cycles and unmodeled tail/assignment/margin risk to FALSIFY; not a deployable edge, "
                      "RL training gate stays CLOSED for options.") if n else "no option cycles priced"))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "OPTIONS_VRP_RESULTS.json").write_text(json.dumps(report, indent=2))
    print(f"=== V13 M6 SPY short-straddle VRP probe (bounded, {n} monthly cycles) ===")
    if n:
        s = stats
        print(f"  mean net {s['mean_net_ret_pct']:+.2f}%/cycle  ann~{s['ann_mean_pct']:+.1f}%  t={s['t_stat']:+.2f} "
              f"p={s['p_two']:.2f}  win={s['win_rate']:.0%}  worst={s['worst_month_pct']:+.1f}%  best={s['best_month_pct']:+.1f}%")
    print("  VERDICT:", report["verdict"])
    print("  wrote", OUT / "OPTIONS_VRP_RESULTS.json")
    return report


if __name__ == "__main__":
    run()
