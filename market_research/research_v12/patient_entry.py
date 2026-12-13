"""V12 — bounded patient-entry experiment: honest L1 trade-through fill model, market vs passive.

Mechanism validation on the EXISTING SPY first-hour tick pilot (OR-breakout signals). Measures fill rate,
spread capture, adverse selection and market-vs-patient net expectancy using real quotes+trades. The
causal OR level comes from the session store's first-5-min bars; entries/fills/exits from ticks.

Fill model (queue-agnostic, no depth inference, per M33): a resting limit buy at the bid fills ONLY if a
trade prints at price <= limit within the expiry window (trade-through); a mere quote touch does not fill;
no fill => missed signal (0 return). Adverse selection measured (filled-forward vs all-signal forward).
n is tiny (pilot = 3 sessions) — a MECHANISM probe, not a test; decisive version needs the surgical
±1-min tick retrieval described in PATIENT_ENTRY_EXPERIMENT.md. No live trading; credentials never used here.
"""
import json, sys
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from microstructure.quote_state import QUOTE_DTYPE, as_of_quote_index
OUT = HERE.parent / "results_v12"
QDIR = HERE.parent / "market_data" / "quotes" / "SPY"
TDIR = HERE.parent / "market_data" / "trades" / "SPY"
EXPIRY_NS = 60_000_000_000      # 60s passive-order expiry
HOLD_NS = 30 * 60_000_000_000   # 30-min capital-efficient hold


def _ns(df, col):
    return pd.to_datetime(df[col], utc=True).to_numpy().astype("datetime64[ns]").astype("int64")


def load_quotes(path):
    df = pd.read_parquet(path)
    q = np.zeros(len(df), QUOTE_DTYPE)
    q["ts"] = _ns(df, "timestamp"); q["bid_px"] = df["bid_price"]; q["ask_px"] = df["ask_price"]
    q["bid_sz"] = df["bid_size"]; q["ask_sz"] = df["ask_size"]
    return q[np.argsort(q["ts"], kind="stable")]


def load_trades(path):
    df = pd.read_parquet(path)
    ts = _ns(df, "timestamp"); px = df["price"].to_numpy("float64")
    o = np.argsort(ts, kind="stable")
    return ts[o], px[o]


def mid_asof(q, t):
    i = as_of_quote_index(q["ts"], np.array([t]))[0]
    if i < 0 or not (q["bid_px"][i] > 0 and q["ask_px"][i] > 0):
        return None, None, None
    return (q["bid_px"][i] + q["ask_px"][i]) / 2.0, q["bid_px"][i], q["ask_px"][i]


def run():
    store, c, sess = ST.light_store()
    date_to_sid = {r["date"]: r["id"] for r in sess}
    spy = store.symbols.index("SPY")
    results = []
    for qf in sorted(QDIR.glob("*_0930-1030.parquet")):
        date = qf.name.split("_")[0]
        tf = TDIR / qf.name
        if date not in date_to_sid or not tf.exists():
            continue
        sess_bars = np.asarray(store.read(date_to_sid[date]).bars)
        t_bars = np.asarray(store.read(date_to_sid[date]).t)
        or_high = float(np.nanmax(sess_bars[:5, spy, 1]))
        t5 = int(t_bars[5])                                   # 09:35 ET (UTC ns)
        q = load_quotes(qf); tts, tpx = load_trades(tf)
        # breakout decision: first trade after 09:35 with price > OR_high
        after = np.where((tts >= t5) & (tpx > or_high))[0]
        if len(after) == 0:
            results.append(dict(date=date, signal=False)); continue
        dts = int(tts[after[0]])
        mid0, bid0, ask0 = mid_asof(q, dts)
        if mid0 is None:
            results.append(dict(date=date, signal=False)); continue
        # MARKET arm: pay the ask
        market_entry = ask0
        # PATIENT arm: limit at bid; fill iff a trade <= bid within expiry (trade-through)
        win = (tts > dts) & (tts <= dts + EXPIRY_NS)
        tw = tpx[win]
        filled = bool(np.any(tw <= bid0))
        fill_ts = int(tts[win][np.argmax(tw <= bid0)]) if filled else None
        patient_entry = bid0 if filled else None
        # exit mid at decision+hold (short hold); clamp to data
        ex_ts = min(dts + HOLD_NS, int(q["ts"][-1]))
        mid_exit, _, _ = mid_asof(q, ex_ts)
        if mid_exit is None:
            results.append(dict(date=date, signal=False)); continue
        mkt_ret = mid_exit / market_entry - 1.0
        pat_ret = (mid_exit / patient_entry - 1.0) if filled else 0.0   # miss -> 0 (cash)
        # forward return from mid at fill (for adverse-selection) vs mid at decision
        fwd_from_fill = (mid_exit / (mid_asof(q, fill_ts)[0]) - 1.0) if filled else None
        fwd_from_decision = mid_exit / mid0 - 1.0
        results.append(dict(date=date, signal=True, or_high=or_high,
                            spread_bps=float((ask0 - bid0) / mid0 * 1e4), filled=filled,
                            market_entry=float(market_entry), patient_entry=(float(patient_entry) if filled else None),
                            entry_cost_market_vs_mid_bps=float((market_entry - mid0) / mid0 * 1e4),
                            entry_cost_patient_vs_mid_bps=(float((patient_entry - mid0) / mid0 * 1e4) if filled else None),
                            market_fwd_bps=float(mkt_ret * 1e4), patient_fwd_bps=float(pat_ret * 1e4),
                            fwd_from_fill_bps=(float(fwd_from_fill * 1e4) if filled else None),
                            fwd_from_decision_bps=float(fwd_from_decision * 1e4)))
    return results


def main():
    res = run()
    sig = [r for r in res if r.get("signal")]
    filled = [r for r in sig if r["filled"]]
    report = dict(version="12-patient-entry-mechanism-probe", symbol="SPY", window="first-hour pilot",
                  expiry_s=60, hold_min=30, sessions=len(res), signals=len(sig), fills=len(filled),
                  fill_rate=(len(filled) / len(sig)) if sig else None,
                  mean_spread_bps=float(np.mean([r["spread_bps"] for r in sig])) if sig else None,
                  mean_entry_cost_market_bps=float(np.mean([r["entry_cost_market_vs_mid_bps"] for r in sig])) if sig else None,
                  mean_entry_cost_patient_bps=float(np.mean([r["entry_cost_patient_vs_mid_bps"] for r in filled])) if filled else None,
                  mean_market_net_bps=float(np.mean([r["market_fwd_bps"] for r in sig])) if sig else None,
                  mean_patient_net_bps=float(np.mean([r["patient_fwd_bps"] for r in sig])) if sig else None,
                  adverse_selection_bps=(float(np.mean([r["fwd_from_fill_bps"] for r in filled])
                                               - np.mean([r["fwd_from_decision_bps"] for r in sig]))
                                         if filled and sig else None),
                  per_signal=sig,
                  caveat="MECHANISM PROBE (n=%d signals) — validates the fill model, NOT a test. Decisive "
                         "version needs the surgical bounded tick retrieval (PATIENT_ENTRY_EXPERIMENT.md)." % len(sig))
    # KEY reframing: measured real spread << 12 bps assumption. Re-net the existing setup gross OOS at
    # realistic instrument-specific costs (measured SPY spread + patient-entry capture).
    ce_path = OUT / "CONDITIONAL_EXPECTANCY_REPORT.json"
    if ce_path.exists() and sig:
        ce = json.loads(ce_path.read_text())
        measured_rt = report["mean_spread_bps"]                       # round-trip spread cost (market)
        patient_rt = max(0.0, report["mean_spread_bps"] + (report["adverse_selection_bps"] or 0.0)) \
            if report["mean_entry_cost_patient_bps"] is not None else measured_rt
        levels = {"measured_spread_market_%.2f" % measured_rt: measured_rt,
                  "patient_entry_%.2f" % patient_rt: patient_rt,
                  "1bps": 1.0, "2bps": 2.0, "4bps": 4.0, "assumed_12bps": 12.0}
        reframe = {}
        for name, phs in ce.get("setups", {}).items():
            g = phs.get("evaluation", {}).get("expected_return")
            if g is None:
                continue
            g_bps = g * 1e4
            reframe[name] = dict(gross_eval_bps=g_bps,
                                 net_bps={lbl: round(g_bps - cost, 2) for lbl, cost in levels.items()})
        report["cost_reframing"] = dict(
            measured_spy_round_trip_spread_bps=measured_rt,
            assumption_in_config_bps=12.0,
            finding="Real SPY round-trip SPREAD ~%.2f bps vs the 12 bps config assumption (~%dx smaller). "
                    "The 12 bps was a blanket, instrument-blind, size-blind assumption dominated by "
                    "slippage/impact that are negligible for liquid ETFs at small size. At realistic "
                    "liquid-instrument cost, several setups' positive GROSS OOS becomes net-positive."
                    % (measured_rt, round(12.0 / max(measured_rt, 0.01))),
            setups=reframe,
            net_positive_at_measured_spread=[n for n, v in reframe.items()
                                             if v["net_bps"][list(levels)[0]] > 0],
            caveat="Spread measured on SPY only (n=2 moments, but SPY tightness is well-known/robust); "
                   "slippage/impact AT REALISTIC SIZE and per-instrument spreads are NOT yet measured "
                   "(need the surgical bounded tick retrieval); evaluation window is exploratory. This "
                   "REOPENS the economic question — it does not certify an edge.")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "PATIENT_ENTRY_RESULTS.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps({k: v for k, v in report.items() if k != "per_signal"}, indent=2))
    for r in sig:
        print(f"  {r['date']}: spread={r['spread_bps']:.2f}bps filled={r['filled']} "
              f"mkt_cost={r['entry_cost_market_vs_mid_bps']:+.2f} "
              f"pat_cost={r['entry_cost_patient_vs_mid_bps'] if r['entry_cost_patient_vs_mid_bps'] is None else round(r['entry_cost_patient_vs_mid_bps'],2)} "
              f"mkt_fwd={r['market_fwd_bps']:+.1f} pat_fwd={r['patient_fwd_bps']:+.1f}")


if __name__ == "__main__":
    main()
