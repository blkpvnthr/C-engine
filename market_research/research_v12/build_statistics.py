"""V12 M2 driver — compute market-structure statistics over all sessions, test the cited probabilities,
run the directional-edge gate, and emit the statistical deliverable registries.

Outputs under results_v12/:
  MARKET_STATISTICS_REGISTRY.json      pooled + per-instrument Beta-Binomial event posteriors
  BAYESIAN_MODEL_REGISTRY.json         model/prior specifications
  STATISTICAL_TARGET_SCHEMA.json       dynamic statistical-target registry schema
  MONTHLY_STATISTICAL_SNAPSHOTS/*.json point-in-time monthly posteriors (expanding + 12m rolling)
  cited_probability_test.json          reproduce/reject the trader's cited probabilities
  directional_edge_gate.json           THE GATE: does breakout direction predict remaining return?
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST

OUT = HERE.parent / "results_v12"
KEY_EVENTS = ["ib_break_any", "ib_opposite_after_break", "or_break_any", "or_breakout_continues",
              "gap_fill", "open_inside_prior_ib"]
FOCUS = ["SPY", "QQQ", "IWM", "SOXX", "SQQQ", "TZA", "SOXS", "SPXU"]


def main():
    store, c, sess = ST.light_store()
    symbols = store.symbols
    sym_idx = {s: i for i, s in enumerate(symbols)}
    # per (event) -> list of (date, outcome, symbol_idx); daily_range per symbol
    events = defaultdict(list)
    ranges = defaultdict(list)       # symbol -> [(date, daily_range/open)]
    or_signed = []                   # (date, signed remaining return) pooled
    cond_edge = []                   # per OR breakout: (cont, gap_up, inside_prior_ib, is_inverse)
    inverse_set = {"SPXU", "SQQQ", "TZA", "SOXS", "SH", "PSQ", "RWM", "TECS", "SPXS"}
    prev = None
    for rec in sess:
        sid = rec["id"]; date = rec["date"]
        bars = np.asarray(store.read(sid).bars)
        struct = ST.session_structure(bars)
        ev = ST.session_events(bars, struct, prev)
        for name, arr in ev.items():
            a = np.asarray(arr, float)
            for j in range(len(a)):
                if np.isfinite(a[j]) and name != "or_remaining_return_dir_signed":
                    events[name].append((date, float(a[j]), j))
        srr = np.asarray(ev.get("or_remaining_return_dir_signed", []), float)
        for j in range(len(srr)):
            if np.isfinite(srr[j]):
                or_signed.append((date, float(srr[j]), j))
        # conditional-edge records aligned by instrument index j
        cont_arr = np.asarray(ev.get("or_breakout_continues", []), float)
        gap_arr = np.asarray(ev.get("gap_up", [np.nan] * len(symbols)), float)
        inib_arr = np.asarray(ev.get("open_inside_prior_ib", [np.nan] * len(symbols)), float)
        for j in range(len(cont_arr)):
            if np.isfinite(cont_arr[j]):
                cond_edge.append((cont_arr[j],
                                  gap_arr[j] if j < len(gap_arr) else np.nan,
                                  inib_arr[j] if j < len(inib_arr) else np.nan,
                                  1.0 if symbols[j] in inverse_set else 0.0))
        # daily range (volatility-normalized by open) per eligible symbol
        for j in range(len(symbols)):
            if struct["eligible"][j] and struct["open"][j] > 0:
                ranges[symbols[j]].append((date, float(struct["daily_range"][j] / struct["open"][j])))
        prev = struct
    print("sessions processed:", len(sess), flush=True)

    # ---- pooled + per-instrument Beta-Binomial posteriors ----
    registry = dict(version="12-M2-market-statistics", sessions=len(sess), symbols=len(symbols),
                    note="Full-sample EXPLORATORY posteriors; see MONTHLY_STATISTICAL_SNAPSHOTS for "
                         "point-in-time estimates. Overnight/premarket stats UNAVAILABLE from RTH bars.",
                    events={})
    for name in KEY_EVENTS:
        rows = events.get(name, [])
        outs = np.array([o for _, o, _ in rows]) if rows else np.array([])
        pooled = ST.beta_binomial(int(outs.sum()), len(outs))
        per_inst = {}
        for s in FOCUS:
            si = sym_idx.get(s)
            if si is None:
                continue
            so = np.array([o for _, o, j in rows if j == si])
            if len(so):
                per_inst[s] = ST.beta_binomial(int(so.sum()), len(so))
        registry["events"][name] = dict(pooled=pooled, per_instrument=per_inst)

    # ---- daily range distribution (empirical percentiles; coverage, not normality) ----
    rng_stats = {}
    for s in FOCUS:
        vals = np.array([v for _, v in ranges.get(s, [])])
        if len(vals) >= 30:
            rng_stats[s] = dict(n=len(vals), mean=float(vals.mean()), std=float(vals.std()),
                                median=float(np.median(vals)),
                                pct=[float(np.percentile(vals, p)) for p in (5, 25, 50, 75, 95)],
                                note="daily range / open; empirical, no normality assumed")
    registry["daily_range_normalized"] = rng_stats

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "MARKET_STATISTICS_REGISTRY.json").write_text(json.dumps(registry, indent=2, allow_nan=False))

    # ---- cited-probability test (reproduce or REJECT; never hardcode) ----
    def pooled_p(name):
        rows = events.get(name, [])
        outs = np.array([o for _, o, _ in rows])
        return ST.beta_binomial(int(outs.sum()), len(outs)) if len(outs) else None
    cited = dict(
        version="12-M2-cited-probability-test",
        disclaimer="The trader's figures are FUTURES-market hypotheses. Tested here on equities/ETFs; "
                   "not hardcoded, not assumed to transfer.",
        tests=[
            dict(claim="~98.2% probability of IB breakout (either extreme) after completion",
                 cited=0.982, measured=pooled_p("ib_break_any"),
                 note="measured on RTH equity/ETF IB; same-bar-both counted as ambiguous (excluded)"),
            dict(claim="~28% probability of reaching the OPPOSITE IB extreme after first break",
                 cited=0.28, measured=pooled_p("ib_opposite_after_break")),
            dict(claim="~98.2%/97.6% overnight extreme attainment (S&P/Nasdaq)",
                 cited=[0.982, 0.976], measured=None,
                 note="UNAVAILABLE: RTH session bars contain no overnight/Globex data. Not fabricated."),
            dict(claim="~2% opposite-side overnight break",
                 cited=0.02, measured=None, note="UNAVAILABLE (no overnight data)"),
        ])
    for t in cited["tests"]:
        m = t["measured"]
        if m and m.get("empirical") is not None and isinstance(t["cited"], float):
            lo, hi = m["ci95"]
            t["cited_within_ci95"] = bool(lo <= t["cited"] <= hi)
            t["verdict"] = ("CONSISTENT" if t["cited_within_ci95"] else
                            f"REJECTED (measured {m['empirical']:.3f}, 95% CI [{lo:.3f},{hi:.3f}])")
        elif m is None:
            t["verdict"] = "UNTESTABLE (data unavailable)"
    (OUT / "cited_probability_test.json").write_text(json.dumps(cited, indent=2, allow_nan=False))

    # ---- THE GATE: directional edge of breakout direction on remaining return ----
    cont = np.array([o for _, o, _ in events.get("or_breakout_continues", [])])
    signed = np.array([r for _, r, _ in or_signed])
    gate = dict(version="12-M2-directional-edge-gate",
                question="Does opening-range breakout DIRECTION predict the remaining-session return?",
                or_breakout_continuation=ST.beta_binomial(int(cont.sum()), len(cont)) if len(cont) else None,
                mean_direction_signed_remaining_return=float(signed.mean()) if len(signed) else None,
                median_direction_signed_remaining_return=float(np.median(signed)) if len(signed) else None,
                n=int(len(signed)),
                std=float(signed.std()) if len(signed) else None)
    # conditional edge probe (fair to the spec's hypothesis that CONDITIONING finds edge)
    ce = np.array(cond_edge)  # cols: cont, gap_up, inside_prior_ib, is_inverse
    conditional = {}
    if len(ce):
        def rate(mask):
            m = ce[mask, 0]
            return ST.beta_binomial(int(m.sum()), len(m)) if len(m) else dict(n=0)
        conditional = dict(
            gap_up=rate(ce[:, 1] == 1), gap_down=rate(ce[:, 1] == 0),
            open_inside_prior_ib=rate(ce[:, 2] == 1), open_outside_prior_ib=rate(ce[:, 2] == 0),
            inverse_etf=rate(ce[:, 3] == 1), conventional=rate(ce[:, 3] == 0))
        best = max((v["posterior_mean"] for v in conditional.values() if v.get("n", 0) > 200), default=0.5)
        gate["best_conditional_continuation"] = float(best)
    gate["conditional_continuation"] = conditional
    if len(signed):
        se = signed.std() / np.sqrt(len(signed))
        gate["t_stat_mean_signed_return"] = float(signed.mean() / se) if se > 0 else None
        p = gate["or_breakout_continuation"]["posterior_mean"]
        econ_negligible = abs(gate["mean_direction_signed_remaining_return"]) < 1e-3
        best_cond = gate.get("best_conditional_continuation", p)
        # economic significance, not just statistical: 3.7bps << 12bps round-trip cost; ~51% continuation
        gate["edge_verdict"] = (
            f"STATISTICALLY DETECTABLE BUT ECONOMICALLY NEGLIGIBLE — unconditional continuation "
            f"{p:.4f} (t≈{gate['t_stat_mean_signed_return']:.1f} at n={len(signed)}), best simple "
            f"conditional continuation {best_cond:.4f}; mean signed remaining return "
            f"{gate['mean_direction_signed_remaining_return']*1e4:.2f} bps — below realistic costs and "
            f"not an investable directional signal. GATE FOR FULL RL TRAINING: NOT MET."
            if (abs(p - 0.5) < 0.03 and econ_negligible and abs(best_cond - 0.5) < 0.05)
            else "POSSIBLE EDGE — investigate further before committing training compute")
    (OUT / "directional_edge_gate.json").write_text(json.dumps(gate, indent=2, allow_nan=False))

    # ---- Bayesian model registry ----
    (OUT / "BAYESIAN_MODEL_REGISTRY.json").write_text(json.dumps(dict(
        version="12-M2-bayesian-models",
        models=dict(
            binary_events=dict(method="Beta-Binomial conjugate", prior="Beta(1,1) uniform",
                               posterior="Beta(1+k, 1+n-k)", uncertainty="posterior sd + 95% credible interval",
                               aleatoric_vs_epistemic="epistemic shrinks with n; aleatoric is the Bernoulli variance"),
            daily_range="empirical percentiles (no normality); Student-t predictive available if needed",
            targets="conditional first-passage / competing-risk survival (schema in STATISTICAL_TARGET_SCHEMA.json)"),
        windows_months=[3, 6, 12, 24, 36, "expanding", "ewma"],
        pit_rule="monthly snapshots use only sessions strictly before the effective date"),
        indent=2))

    # ---- statistical target registry schema ----
    (OUT / "STATISTICAL_TARGET_SCHEMA.json").write_text(json.dumps(dict(
        version="12-M2-target-schema",
        target_types=["overnight_extreme", "premarket_extreme", "opening_range_high", "opening_range_low",
                      "ib_high", "ib_low", "prior_high", "prior_low", "prior_close", "gap_fill",
                      "range_extension", "breakout_target"],
        status_values=["unavailable", "outstanding", "reached", "failed", "invalidated", "expired"],
        per_target_fields=["target_price", "target_type", "direction", "distance_bps",
                           "vol_adjusted_distance", "historical_attainment_prob", "conditional_attainment_prob",
                           "posterior_uncertainty", "expected_time_to_attainment", "expected_mfe", "expected_mae",
                           "prob_invalidation", "remaining_opportunity", "available_ts", "status"],
        rules=["recompute conditional attainment as time decreases / new bars complete",
               "handle same-bar ordering ambiguity explicitly",
               "never equate P(reach either extreme) with P(reach one particular extreme)"]),
        indent=2))

    # ---- monthly point-in-time snapshots (expanding + 12m rolling) for pooled key events ----
    snap_dir = OUT / "MONTHLY_STATISTICAL_SNAPSHOTS"; snap_dir.mkdir(parents=True, exist_ok=True)
    months = sorted({d[:7] for d in (r["date"] for r in sess)})
    def cutoff_first(m):  # 'YYYY-MM' -> first day string
        return m + "-01"
    written = 0
    for m in months:
        cut = cutoff_first(m)
        snap = dict(effective_date=cut, pit_rule="sessions strictly before effective_date", events={})
        for name in KEY_EVENTS:
            rows = events.get(name, [])
            exp = np.array([o for d, o, _ in rows if d < cut])
            # 12-month rolling window
            def sub_months(delta):
                y, mo = int(m[:4]), int(m[5:7])
                mo -= delta
                while mo <= 0:
                    mo += 12; y -= 1
                return f"{y:04d}-{mo:02d}-01"
            lo = sub_months(12)
            roll = np.array([o for d, o, _ in rows if lo <= d < cut])
            snap["events"][name] = dict(
                expanding=ST.beta_binomial(int(exp.sum()), len(exp)) if len(exp) else dict(n=0),
                rolling_12m=ST.beta_binomial(int(roll.sum()), len(roll)) if len(roll) else dict(n=0))
        (snap_dir / f"{m}.json").write_text(json.dumps(snap, indent=2, allow_nan=False))
        written += 1

    print("=== CITED PROBABILITY TEST ===")
    for t in cited["tests"]:
        print(f"  {t['claim'][:60]:60s} -> {t.get('verdict')}")
    print("=== DIRECTIONAL EDGE GATE ===")
    print("  OR continuation posterior:", gate["or_breakout_continuation"])
    print("  mean signed remaining return:", gate["mean_direction_signed_remaining_return"],
          "| t-stat:", gate.get("t_stat_mean_signed_return"))
    print("  VERDICT:", gate.get("edge_verdict"))
    print(f"wrote {written} monthly snapshots + registries to {OUT}")


if __name__ == "__main__":
    main()
