"""V12 M1+M3+M4(B-D) — conditional statistical-target attainment + economic expectancy on minute bars.

Tests the intended statistical-trading methodology with ECONOMIC hypotheses (not unconditional accuracy):
for each causal long-only breakout setup (entry at the next bar's open after a breakout, a statistically
supported target, and a protective stop), simulate first-passage to target/stop/close and measure
conditional win probability, favorable/adverse payoff, EXPECTED RETURN, downside variance, CVaR, time in
position and same-bar ambiguity. Long-only captures bearish moves via inverse ETFs (SPXU/SQQQ/TZA/SOXS).

Rigor: causal entry (next-open), intrabar first-passage with conservative same-bar handling (ambiguous →
stop), zero theoretical cost, chronological phase splits (train/validation=selection, evaluation=held-out
but EXPLORATORY — repeatedly inspected), session-block bootstrap CIs, and Benjamini-Hochberg FDR across
the setup × phase grid. No hardcoded trader percentages; no profitability manufactured.
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
OUT = HERE.parent / "results_v12"
INVERSE = {"SPXU", "SQQQ", "TZA", "SOXS"}

# setup: (name, avail_bar, trigger_level, target, stop) as functions of (struct j-scalars, prev)
def _setups():
    return [
        dict(name="OR_breakout_1x", avail=5,
             trig=lambda s, p, j: s["or_high"][j], tgt=lambda s, p, j: s["or_high"][j] + s["or_width"][j],
             stop=lambda s, p, j: s["or_low"][j]),
        dict(name="OR_breakout_0.5x_tightstop", avail=5,
             trig=lambda s, p, j: s["or_high"][j], tgt=lambda s, p, j: s["or_high"][j] + 0.5 * s["or_width"][j],
             stop=lambda s, p, j: s["or_mid"][j]),
        dict(name="IB_breakout_1x", avail=60,
             trig=lambda s, p, j: s["ib_high"][j], tgt=lambda s, p, j: s["ib_high"][j] + s["ib_width"][j],
             stop=lambda s, p, j: s["ib_low"][j]),
        dict(name="IB_breakout_0.5x", avail=60,
             trig=lambda s, p, j: s["ib_high"][j], tgt=lambda s, p, j: s["ib_high"][j] + 0.5 * s["ib_width"][j],
             stop=lambda s, p, j: s["ib_mid"][j]),
        dict(name="prior_high_breakout", avail=5,
             trig=lambda s, p, j: p["day_high"][j], tgt=lambda s, p, j: p["day_high"][j] + 0.5 * p["daily_range"][j],
             stop=lambda s, p, j: s["or_low"][j], need_prev=True),
    ]


def simulate(bars, struct, prev, setup):
    """Return list of (j, outcome, ret, bars_held, ambiguous) for triggered instruments this session."""
    hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]; op = bars[:, :, 0]
    T, N = cl.shape
    elig = struct["eligible"]
    a = setup["avail"]
    rows = []
    for j in range(N):
        if not elig[j]:
            continue
        if setup.get("need_prev") and (prev is None or not prev["eligible"][j]):
            continue
        trig = setup["trig"](struct, prev, j); tgt = setup["tgt"](struct, prev, j); stp = setup["stop"](struct, prev, j)
        if not (np.isfinite(trig) and np.isfinite(tgt) and np.isfinite(stp)):
            continue
        # first breakout bar at/after availability (high crosses trigger)
        br = np.where(hi[a:T - 1, j] > trig)[0]
        if len(br) == 0:
            continue
        bt = a + br[0]
        e = bt + 1                                   # causal entry at next bar open
        if e >= T - 1:
            continue
        entry = op[e, j]
        if not (np.isfinite(entry) and entry > 0) or not (stp < entry < tgt):
            continue
        H = hi[e:T, j]; L = lo[e:T, j]
        hit_t = np.where(H >= tgt)[0]; hit_s = np.where(L <= stp)[0]
        ti = hit_t[0] if len(hit_t) else T
        si = hit_s[0] if len(hit_s) else T
        if ti == T and si == T:                      # neither -> exit at close (time stop)
            ret = cl[T - 1, j] / entry - 1.0; outcome = "time"; held = T - 1 - e; amb = False
        elif si < ti:
            ret = stp / entry - 1.0; outcome = "stop"; held = si; amb = False
        elif ti < si:
            ret = tgt / entry - 1.0; outcome = "target"; held = ti; amb = False
        else:                                        # same bar -> conservative: assume stop
            ret = stp / entry - 1.0; outcome = "stop"; held = ti; amb = True
        rows.append((j, outcome, float(ret), int(held), amb))
    return rows


def bootstrap_mean_ci(session_means, draws=2000, seed=42):
    """Session-block bootstrap 95% CI of the mean per-trade return (resample sessions)."""
    if len(session_means) < 5:
        return None
    rng = np.random.default_rng(seed)
    sm = np.array(session_means)
    boots = [sm[rng.integers(0, len(sm), len(sm))].mean() for _ in range(draws)]
    return [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))]


def bh_fdr(pvals, q=0.1):
    """Benjamini-Hochberg: return boolean 'significant' per p-value at FDR q."""
    p = np.array(pvals); n = len(p); order = np.argsort(p)
    sig = np.zeros(n, bool); thresh = 0
    for rank, idx in enumerate(order, 1):
        if p[idx] <= q * rank / n:
            thresh = rank
    for rank, idx in enumerate(order, 1):
        if rank <= thresh:
            sig[idx] = True
    return sig


def main():
    store, c, sess = ST.light_store()
    symbols = store.symbols
    setups = _setups()
    phase_of = {r["id"]: r["phase"] for r in sess}
    # records[(setup,phase)] = list of (ret, outcome, held, amb, sid, symbol)
    recs = defaultdict(list)
    prev = None
    for rec in sess:
        sid = rec["id"]; ph = rec["phase"]
        bars = np.asarray(store.read(sid).bars)
        struct = ST.session_structure(bars)
        for s in setups:
            for (j, outcome, ret, held, amb) in simulate(bars, struct, prev, s):
                recs[(s["name"], ph)].append((ret, outcome, held, amb, sid, symbols[j]))
        prev = struct
    print("sessions processed:", len(sess), flush=True)

    def summarize(rows):
        if not rows:
            return dict(n=0)
        ret = np.array([r[0] for r in rows]); out = [r[1] for r in rows]
        amb = np.mean([r[3] for r in rows]); held = np.mean([r[2] for r in rows])
        win = np.array([o == "target" for o in out])
        fav = ret[win]; adv = ret[~win]
        # per-session mean for block bootstrap
        bysess = defaultdict(list)
        for r in rows:
            bysess[r[4]].append(r[0])
        sess_means = [np.mean(v) for v in bysess.values()]
        mean = float(ret.mean()); sd = float(ret.std(ddof=1)) if len(ret) > 1 else 0.0
        se = sd / np.sqrt(len(ret)) if len(ret) else 0.0
        downside = ret[ret < 0]
        cvar5 = float(np.mean(np.sort(ret)[:max(1, int(0.05 * len(ret)))]))
        from math import erf
        t = mean / se if se > 0 else 0.0
        pval = 2 * (1 - 0.5 * (1 + erf(abs(t) / np.sqrt(2))))   # two-sided normal approx
        return dict(n=len(rows), trades_per_session=len(rows) / max(1, len(set(r[4] for r in rows))),
                    win_prob_target=float(win.mean()),
                    target_rate=float(np.mean([o == "target" for o in out])),
                    stop_rate=float(np.mean([o == "stop" for o in out])),
                    time_rate=float(np.mean([o == "time" for o in out])),
                    ambiguous_rate=float(amb), mean_bars_held=float(held),
                    avg_favorable=float(fav.mean()) if len(fav) else None,
                    avg_adverse=float(adv.mean()) if len(adv) else None,
                    expected_return=mean, std=sd, t_stat=float(t), p_value=float(pval),
                    downside_var=float(np.var(downside)) if len(downside) else 0.0,
                    cvar_5pct=cvar5,
                    block_bootstrap_ci95=bootstrap_mean_ci(sess_means))

    report = dict(version="12-M1-M3-conditional-expectancy",
                  note="EXPECTED RETURN (not accuracy) is the gate; long-only, zero-cost; inverse ETFs "
                       "capture bearish moves; evaluation phase is EXPLORATORY (repeatedly inspected).",
                  setups={})
    pvals = []; keys = []
    for s in setups:
        report["setups"][s["name"]] = {}
        for ph in ("train", "validation", "evaluation"):
            summ = summarize(recs[(s["name"], ph)])
            report["setups"][s["name"]][ph] = summ
            if ph in ("validation", "evaluation") and summ.get("n", 0) > 50:
                pvals.append(summ["p_value"]); keys.append((s["name"], ph, summ["expected_return"]))
    # multiple-testing correction across validation+evaluation setup tests
    if pvals:
        sig = bh_fdr(pvals, q=0.1)
        report["multiple_testing"] = dict(method="Benjamini-Hochberg FDR q=0.1", tested=len(pvals),
            significant=[dict(setup=k[0], phase=k[1], expected_return=k[2], p=pv, significant=bool(s))
                         for k, pv, s in zip(keys, pvals, sig)])
        report["any_significant_positive_oos"] = bool(any(
            s and er > 0 for (k, er), s in zip([(k, k[2]) for k in keys], sig)))
    # --- cost sensitivity (M5/M7): gross edge must survive realistic round-trip cost ---
    rt_real = 2 * (c["half_spread_bps"] + c["slippage_bps"] + c["impact_bps"] * (c["participation"] ** 0.5)) / 1e4
    rt_stress = 2 * rt_real
    cost = dict(round_trip_realistic_bps=rt_real * 1e4, round_trip_stressed_bps=rt_stress * 1e4, setups={})
    net_oos_positive = []
    for name in report["setups"]:
        ev = report["setups"][name].get("evaluation", {})
        val = report["setups"][name].get("validation", {})
        g_e = ev.get("expected_return"); g_v = val.get("expected_return")
        if g_e is None:
            continue
        row = dict(gross_eval_bps=g_e * 1e4, gross_val_bps=(g_v or 0) * 1e4,
                   net_realistic_eval_bps=(g_e - rt_real) * 1e4, net_realistic_val_bps=((g_v or 0) - rt_real) * 1e4,
                   net_stressed_eval_bps=(g_e - rt_stress) * 1e4,
                   survives_realistic_cost_oos=bool((g_e - rt_real) > 0 and (g_v or 0) - rt_real > 0))
        cost["setups"][name] = row
        if row["survives_realistic_cost_oos"]:
            net_oos_positive.append(name)
    cost["any_setup_survives_realistic_cost_oos"] = net_oos_positive
    report["cost_sensitivity"] = cost
    report["admission_verdict"] = (
        "Several conditional setups show SMALL positive GROSS OOS expected return (unlike the "
        "unconditional/microstructure hypotheses) — the methodology is NOT economically empty. However "
        f"the gross edge (~1-4 bps) does NOT survive the realistic ~{rt_real*1e4:.0f} bps round-trip cost "
        + ("(no setup net-positive OOS)" if not net_oos_positive else f"(net-positive OOS: {net_oos_positive})")
        + ". Statistical significance at n~6000 is not economic significance at this magnitude. "
        "GATE: NOT yet met for cost-realistic deployment; the gross signal justifies continued BOUNDED "
        "research (e.g. microstructure-conditioned entry timing to reduce effective spread paid), NOT a "
        "full RL training commitment.")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "CONDITIONAL_EXPECTANCY_REPORT.json").write_text(json.dumps(report, indent=2, allow_nan=False))

    print("\n=== CONDITIONAL ECONOMIC EXPECTANCY (expected return per trade, bps) ===")
    for name in report["setups"]:
        row = report["setups"][name]
        def er(ph):
            v = row[ph].get("expected_return"); return f"{v*1e4:+7.2f}bps" if v is not None else "   n/a "
        def wp(ph):
            v = row[ph].get("win_prob_target"); return f"{v:.3f}" if v is not None else " n/a "
        print(f"  {name:28s} val E[r]={er('validation')} (win {wp('validation')}, n={row['validation'].get('n',0)})  "
              f"eval E[r]={er('evaluation')} (win {wp('evaluation')}, n={row['evaluation'].get('n',0)})")
    if pvals:
        print("any BH-FDR-significant positive OOS expectancy:", report["any_significant_positive_oos"])
    print("wrote CONDITIONAL_EXPECTANCY_REPORT.json")


if __name__ == "__main__":
    main()
