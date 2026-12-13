"""V12 M7 — Bayesian strategy selection: Gaussian Thompson sampling vs baselines (offline replay).

Arms = the admitted statistical setups + an explicit CASH arm (reward 0). Offline chronological bandit
replay: each trading day, each policy picks one arm; the chosen arm's realized zero-cost daily mean return
is revealed and (for learning policies) folded into that arm's posterior. Gaussian Thompson uses a
Normal-Inverse-Gamma posterior per arm (returns are real-valued, not binary). Compared to cash, uniform,
empirical best-so-far, and UCB. Tests whether a Bayesian selector beats CASH on net — honest either way;
exploration is confined to this historical replay. Chronological train→test; no look-ahead.
"""
import json, sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from edge_decay import daily_series
OUT = HERE.parent / "results_v12"
RT = None   # realistic round-trip cost filled from config


class NIGArm:
    def __init__(self, mu0=0.0, k0=0.01, a0=2.0, b0=1e-4):
        self.mu0, self.k0, self.a0, self.b0 = mu0, k0, a0, b0
        self.n = 0; self.sum = 0.0; self.sumsq = 0.0

    def update(self, x):
        self.n += 1; self.sum += x; self.sumsq += x * x

    def _post(self):
        n = self.n
        if n == 0:
            return self.mu0, self.k0, self.a0, self.b0
        xbar = self.sum / n; kn = self.k0 + n; mun = (self.k0 * self.mu0 + self.sum) / kn
        an = self.a0 + n / 2; ss = self.sumsq - n * xbar ** 2
        bn = self.b0 + 0.5 * ss + 0.5 * self.k0 * n * (xbar - self.mu0) ** 2 / kn
        return mun, kn, an, bn

    def sample_mean(self, rng):
        mun, kn, an, bn = self._post()
        var = 1.0 / rng.gamma(an, 1.0 / bn)
        return rng.normal(mun, np.sqrt(var / kn))

    def mean(self):
        return self.sum / self.n if self.n else self.mu0

    def ucb(self):
        if self.n == 0:
            return 1e9
        mun, kn, an, bn = self._post()
        return self.mean() + 2 * np.sqrt(bn / (an * kn))


def run(net_cost=0.0, seed=0):
    store, c, sess = ST.light_store()
    series = daily_series(store, sess)
    arms = sorted(series)
    # build per-date reward table (chronological), applying net cost to non-cash fills
    all_dates = sorted({d for a in arms for d, _, _ in series[a]})
    table = {a: {d: r - net_cost for d, r, _ in series[a]} for a in arms}
    rng = np.random.default_rng(seed)
    ts = {a: NIGArm() for a in arms}; ucb = {a: NIGArm() for a in arms}
    cum = {"thompson": [], "cash": [], "uniform": [], "empirical_bestsofar": [], "ucb": []}
    emp = {a: NIGArm() for a in arms}
    for d in all_dates:
        avail = [a for a in arms if d in table[a]]
        if not avail:
            for k in cum: cum[k].append(0.0)
            continue
        # thompson: sample each arm mean; compare to cash(0); pick best
        samp = {a: ts[a].sample_mean(rng) for a in avail}
        pick = max(samp, key=samp.get)
        r_ts = table[pick][d] if samp[pick] > 0 else 0.0           # cash if best sample <= 0
        if samp[pick] > 0:
            ts[pick].update(table[pick][d])
        cum["thompson"].append(r_ts)
        cum["cash"].append(0.0)
        cum["uniform"].append(float(np.mean([table[a][d] for a in avail])))
        # empirical best-so-far (uses only past means -> causal)
        be = max(avail, key=lambda a: emp[a].mean() if emp[a].n else 0.0)
        cum["empirical_bestsofar"].append(table[be][d] if (emp[be].mean() > 0 if emp[be].n else False) else 0.0)
        for a in avail: emp[a].update(table[a][d])
        # ucb
        bu = max(avail, key=lambda a: ucb[a].ucb())
        cum["ucb"].append(table[bu][d] if (ucb[bu].mean() > 0 if ucb[bu].n else True) else 0.0)
        ucb[bu].update(table[bu][d])
    return {k: np.array(v) for k, v in cum.items()}, all_dates


def summarize(cum, dates, label):
    out = {}
    cut = int(len(dates) * 0.6)
    for pol, r in cum.items():
        test = r[cut:]
        out[pol] = dict(mean_daily_bps=float(r.mean() * 1e4), test_mean_daily_bps=float(test.mean() * 1e4),
                        cumulative_pct=float((r.sum()) * 100))
    return out


def main():
    store, c, sess = ST.light_store()
    rt = 2 * (c["half_spread_bps"] + c["slippage_bps"] + c["impact_bps"] * c["participation"] ** 0.5) / 1e4
    report = dict(version="12-M7-thompson-strategy-selection",
                  arms="5 statistical setups + explicit cash", method="Gaussian Thompson (NIG per arm) "
                  "vs cash/uniform/empirical-best-so-far/UCB; offline chronological replay; 3 seeds",
                  zero_cost={}, realistic_cost={})
    for name, nc in (("zero_cost", 0.0), ("realistic_cost", rt)):
        accum = None
        for seed in (0, 1, 2):
            cum, dates = run(net_cost=nc, seed=seed)
            s = summarize(cum, dates, name)
            if accum is None:
                accum = {p: {k: [] for k in v} for p, v in s.items()}
            for p, v in s.items():
                for k, val in v.items():
                    accum[p][k].append(val)
        report[name] = {p: {k: float(np.mean(vs)) for k, vs in v.items()} for p, v in accum.items()}
    zc = report["zero_cost"]; rc = report["realistic_cost"]
    report["verdict"] = (
        f"ZERO-COST: Thompson test mean {zc['thompson']['test_mean_daily_bps']:+.2f} bps/day vs cash 0 vs "
        f"uniform {zc['uniform']['test_mean_daily_bps']:+.2f}. "
        f"REALISTIC-COST ({rt*1e4:.0f}bps): Thompson test {rc['thompson']['test_mean_daily_bps']:+.2f} bps "
        f"vs cash 0. " + (
            "At realistic cost the Bayesian selector does NOT beat cash on the held-out test period "
            "(cash arm dominates) — consistent with no durable edge; the selector correctly abstains much "
            "of the time but cannot manufacture positive net expectancy. RL training gate stays CLOSED."
            if rc["thompson"]["test_mean_daily_bps"] <= 0.05 else
            "Thompson beats cash net on the test period — investigate robustly (forward holdout) before admission."))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "STRATEGY_SELECTION_BENCHMARK.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print("ZERO-COST test mean bps/day:", {p: round(report["zero_cost"][p]["test_mean_daily_bps"], 2) for p in report["zero_cost"]})
    print("REALISTIC-COST test mean bps/day:", {p: round(report["realistic_cost"][p]["test_mean_daily_bps"], 2) for p in report["realistic_cost"]})
    print("VERDICT:", report["verdict"])


if __name__ == "__main__":
    main()
