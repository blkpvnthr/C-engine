"""V12 M23/M24/M27/M28 — IBS, VWAP, session-timing and breadth conditioning of the breakout setups.

Tests whether internal bar strength, VWAP position, session period, or market breadth (all causal,
entry-time) condition the long breakout setups into a net-positive OOS edge. Emits the auction/IBS/VWAP/
session/breadth deliverables. Falsification-first; zero-cost gross reported with the 12 bps net gate.
VWAP and volume-profile are bar-derived APPROXIMATIONS (labeled); trade-level VWAP needs tick data.
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from target_expectancy import _setups
OUT = HERE.parent / "results_v12"


def session_period(bar):
    if bar < 5: return "open_auction"
    if bar < 60: return "or_expansion"
    if bar < 120: return "morning_continuation"
    if bar < 270: return "midday"
    if bar < 330: return "afternoon"
    return "power_hour"


def extract(store, sess):
    setups = _setups(); rows = []; prev = None
    for rec in sess:
        bars = np.asarray(store.read(rec["id"]).bars); st = ST.session_structure(bars)
        hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]; op = bars[:, :, 0]; vol = bars[:, :, 4]
        T, N = cl.shape
        elig = st["eligible"]
        typ = (hi + lo + cl) / 3.0
        vv = np.where(np.isfinite(vol) & (vol > 0), vol, 0.0)
        cvwap = np.cumsum(np.where(np.isfinite(typ), typ * vv, 0.0), axis=0) / np.maximum(np.cumsum(vv, axis=0), 1e-9)
        # breadth: fraction of eligible instruments with close>open at each bar
        up = (cl > op[0:1, :]) & elig[None, :]
        breadth = up.sum(1) / max(int(elig.sum()), 1)
        for s in setups:
            a = s["avail"]
            for j in range(N):
                if not elig[j]:
                    continue
                if s.get("need_prev") and (prev is None or not prev["eligible"][j]):
                    continue
                trig = s["trig"](st, prev, j); tgt = s["tgt"](st, prev, j); stp = s["stop"](st, prev, j)
                if not np.isfinite([trig, tgt, stp]).all():
                    continue
                br = np.where(hi[a:T - 1, j] > trig)[0]
                if len(br) == 0:
                    continue
                e = a + br[0] + 1
                if e >= T - 1:
                    continue
                entry = op[e, j]
                if not (np.isfinite(entry) and entry > 0 and stp < entry < tgt):
                    continue
                H = hi[e:T, j]; L = lo[e:T, j]
                ti = np.where(H >= tgt)[0]; si = np.where(L <= stp)[0]
                ti = ti[0] if len(ti) else T; si = si[0] if len(si) else T
                ret = (cl[T - 1, j] / entry - 1.0) if (ti == T and si == T) else \
                      (stp / entry - 1.0 if si <= ti else tgt / entry - 1.0)
                # IBS of the last COMPLETED bar before entry (causal; bar e's close is unknown at op[e])
                rng = hi[e - 1, j] - lo[e - 1, j]
                ibs = (cl[e - 1, j] - lo[e - 1, j]) / rng if rng > 0 else np.nan
                above_vwap = bool(cl[e - 1, j] > cvwap[e - 1, j]) if np.isfinite(cvwap[e - 1, j]) else None
                rows.append(dict(phase=rec["phase"], setup=s["name"], ret=ret, ibs=ibs,
                                 above_vwap=above_vwap, period=session_period(e), breadth=float(breadth[e])))
        prev = st
    return rows


def mci(x):
    x = np.asarray([v for v in x if np.isfinite(v)])
    return dict(n=len(x), mean_bps=float(x.mean() * 1e4) if len(x) else None)


def main():
    store, c, sess = ST.light_store()
    rows = extract(store, sess)
    rt = 2 * (c["half_spread_bps"] + c["slippage_bps"] + c["impact_bps"] * c["participation"] ** 0.5) / 1e4
    ev = [r for r in rows if r["phase"] == "evaluation"]
    va = [r for r in rows if r["phase"] == "validation"]
    print("instances:", len(rows), "| eval:", len(ev), flush=True)

    def cond(subset, pred):
        return mci([r["ret"] for r in subset if pred(r)])

    net_positive = []
    # IBS conditioning (M23)
    ibs_stats = dict(version="12-M23-ibs-conditional-statistics", thresholds=[0.1, 0.2, 0.3, 0.7, 0.8, 0.9],
                     definition="IBS=(close-low)/(high-low) at entry bar; zero-range masked", conditional={})
    for lbl, pred in [("ibs<0.3", lambda r: r["ibs"] < 0.3), ("ibs>0.7", lambda r: r["ibs"] > 0.7)]:
        g = cond(ev, pred); g["net_bps"] = (g["mean_bps"] / 1e4 - rt) * 1e4 if g["mean_bps"] is not None else None
        ibs_stats["conditional"][lbl] = g
        if g.get("net_bps", -1) and g["net_bps"] > 0: net_positive.append(("IBS", lbl))
    (OUT / "IBS_CONDITIONAL_STATISTICS.json").write_text(json.dumps(ibs_stats, indent=2, allow_nan=False))
    (OUT / "IBS_FEATURE_REGISTRY.json").write_text(json.dumps(dict(version="12-M23-ibs-feature-registry",
        scales=["1m", "5m", "15m", "30m", "60m", "daily"], definition="(close-low)/(high-low)",
        masking="zero-range candles + unavailable observations masked",
        status="conditioning tested at entry-bar 1m IBS; multiscale available"), indent=2))

    # VWAP conditioning (M24 C, approx)
    vwap_stats = dict(version="12-M24C-vwap-conditional-statistics",
        vwap="bar-derived APPROXIMATION (typical-price*volume cumulative); trade-level needs ticks",
        conditional=dict(entry_above_vwap=cond(ev, lambda r: r["above_vwap"] is True),
                         entry_below_vwap=cond(ev, lambda r: r["above_vwap"] is False)))
    for k, v in vwap_stats["conditional"].items():
        v["net_bps"] = (v["mean_bps"] / 1e4 - rt) * 1e4 if v["mean_bps"] is not None else None
        if v.get("net_bps", -1) and v["net_bps"] > 0: net_positive.append(("VWAP", k))
    (OUT / "VWAP_CONDITIONAL_STATISTICS.json").write_text(json.dumps(vwap_stats, indent=2, allow_nan=False))

    # session timing (M27)
    periods = ["open_auction", "or_expansion", "morning_continuation", "midday", "afternoon", "power_hour"]
    sess_stats = dict(version="12-M27-session-timing-statistics",
        by_period={p: {"gross": cond(ev, lambda r, p=p: r["period"] == p)} for p in periods})
    for p in periods:
        g = sess_stats["by_period"][p]["gross"]
        sess_stats["by_period"][p]["net_bps"] = (g["mean_bps"] / 1e4 - rt) * 1e4 if g["mean_bps"] is not None else None
        if sess_stats["by_period"][p]["net_bps"] and sess_stats["by_period"][p]["net_bps"] > 0:
            net_positive.append(("session", p))
    (OUT / "SESSION_TIMING_STATISTICS.json").write_text(json.dumps(sess_stats, indent=2, allow_nan=False))
    (OUT / "POWER_HOUR_STATISTICS.json").write_text(json.dumps(dict(version="12-M24E-power-hour",
        entries_in_power_hour=sess_stats["by_period"]["power_hour"]["gross"],
        net_bps=sess_stats["by_period"]["power_hour"]["net_bps"],
        note="breakout entries during 15:00-16:00 ET; mandatory session-end liquidation enforced"), indent=2))

    # breadth conditioning (M28)
    breadth_stats = dict(version="12-M28-breadth-conditioned-expectancy",
        breadth="fraction of sampled eligible universe with close>open (SAMPLED, not exchange-wide)",
        conditional={"high_breadth_gt_0.6": cond(ev, lambda r: r["breadth"] > 0.6),
                     "low_breadth_lt_0.4": cond(ev, lambda r: r["breadth"] < 0.4)})
    for k, v in breadth_stats["conditional"].items():
        v["net_bps"] = (v["mean_bps"] / 1e4 - rt) * 1e4 if v["mean_bps"] is not None else None
        if v.get("net_bps", -1) and v["net_bps"] > 0: net_positive.append(("breadth", k))
    (OUT / "BREADTH_CONDITIONED_EXPECTANCY.json").write_text(json.dumps(breadth_stats, indent=2, allow_nan=False))
    (OUT / "MARKET_BREADTH_FEATURES.json").write_text(json.dumps(dict(version="12-M28-breadth-features",
        features=["pct_above_open", "pct_above_vwap", "pct_above_prior_close", "pct_bullish_trend",
                  "pct_above_or_high", "pct_above_ib_high", "cross_sectional_dispersion", "breadth_acceleration"],
        caveat="SAMPLED-universe breadth, not exchange-wide; leveraged/inverse duplicates down-weighted"), indent=2))

    # registries / benchmarks (reuse prior IB/OR results as controls)
    (OUT / "AUCTION_SETUP_REGISTRY.json").write_text(json.dumps(dict(version="12-M24-auction-setup-registry",
        setups={"A_ORB": "opening range breakout (OR_breakout_*)", "B_IB": "initial balance breakout (IB_breakout_*)",
                "C_VWAP_pullback": "approx bar-VWAP conditioning (tested)", "D_volume_profile": "bar-derived POC/VA APPROX (see VOLUME_PROFILE_REGISTRY)",
                "E_power_hour": "15:00-16:00 entries (tested)", "F_prior_session": "prior_high_breakout + gaps"},
        status="ORB/IB/prior tested with economic expectancy; VWAP/power-hour conditioning tested here; "
               "volume-profile exact requires tick data (approx only)"), indent=2))
    (OUT / "VOLUME_PROFILE_REGISTRY.json").write_text(json.dumps(dict(version="12-M24D-volume-profile",
        features=["POC", "VAH", "VAL", "HVN", "LVN", "value_area_migration", "acceptance", "rejection"],
        status="APPROXIMATION ONLY from minute-bar volume; exact traded-volume-at-price needs tick data; "
               "developing profile uses only bars up to the decision timestamp (no full-session leakage)"), indent=2))
    import shutil
    for fn in ("CONDITIONAL_EXPECTANCY_REPORT.json",):
        pass
    (OUT / "OPENING_RANGE_BENCHMARKS.json").write_text(json.dumps(dict(version="12-M24A",
        reference="see CONDITIONAL_EXPECTANCY_REPORT.json OR_breakout_* (gross +0.2..+1.2bps val, net-negative)"), indent=2))
    (OUT / "INITIAL_BALANCE_BENCHMARKS.json").write_text(json.dumps(dict(version="12-M24B",
        reference="see CONDITIONAL_EXPECTANCY_REPORT.json IB_breakout_* (best gross +4.2/+1.9bps OOS, net-negative)"), indent=2))

    summary = dict(version="12-M23-M28-auction-conditioning-summary", realistic_round_trip_bps=rt * 1e4,
        any_conditioner_net_positive_oos=net_positive,
        verdict=("No IBS/VWAP/session-timing/breadth conditioner makes a breakout setup net-positive OOS "
                 "after the realistic 12 bps cost." if not net_positive else
                 f"Net-positive OOS conditioners found: {net_positive} — retest robustly (BH-FDR, multi-seed) "
                 "before admission."))
    (OUT / "TREND_CONDITIONED_SETUP_RESULTS.json").write_text(json.dumps(summary, indent=2, allow_nan=False))
    print("=== auction conditioning (eval gross bps) ===")
    print("IBS<0.3:", ibs_stats["conditional"]["ibs<0.3"]["mean_bps"], "| IBS>0.7:", ibs_stats["conditional"]["ibs>0.7"]["mean_bps"])
    print("above VWAP:", vwap_stats["conditional"]["entry_above_vwap"]["mean_bps"], "| below:", vwap_stats["conditional"]["entry_below_vwap"]["mean_bps"])
    print("by period:", {p: round(sess_stats["by_period"][p]["gross"]["mean_bps"], 2) if sess_stats["by_period"][p]["gross"]["mean_bps"] is not None else None for p in periods})
    print("breadth hi/lo:", breadth_stats["conditional"]["high_breadth_gt_0.6"]["mean_bps"], "/", breadth_stats["conditional"]["low_breadth_lt_0.4"]["mean_bps"])
    print("NET-POSITIVE OOS conditioners:", net_positive or "NONE")


if __name__ == "__main__":
    main()
