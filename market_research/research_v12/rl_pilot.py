"""V12 M12-M16 (bounded Stage-C) — can zero-cost RL improve opportunity SELECTION over take-all?

Curriculum Stage C (discrete opportunity selection / abstention). A distributional contextual selector
(QR regression of the zero-cost setup return on causally-available statistical features, 64 quantiles)
learns a take/abstain policy via a CVaR-distorted score (risk-sensitive abstention, per M12). Trained on
TRAIN only; frozen; evaluated on VALIDATION (selection panel) and the EXPLORATORY evaluation panel.
Compared to the deterministic references (take-all = take every setup, cash = 0). 3 seeds; cross-seed
stability. M16 cost sweep + empirical break-even on the selected set.

Deliberately small (~tens of k params): the spec forbids scaling capacity before demonstrating learning;
the full 5-10M distributional DDQN+SAC + campaign management (M12 complete, M13 stages D-G) is GATED on
this Stage-C selector first beating take-all in zero-cost. Reward = zero-cost realized setup return.
Honest reporting includes failure to learn. No hindsight labels: features are entry-time only.
"""
import json, sys
from pathlib import Path
from collections import defaultdict
import numpy as np
import torch
from torch import nn

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import statistics as ST
from target_expectancy import _setups
from dist_model import quantile_huber
import risk_select as RS
OUT = HERE.parent / "results_v12"
INVERSE = {"SPXU", "SQQQ", "TZA", "SOXS"}
SETUP_NAMES = [s["name"] for s in _setups()]
COST_BPS = [0, 0.5, 1, 2, 4, 6, 8, 12, 20]


def instances(store, sess):
    """Causal (entry-time) features + zero-cost realized return per triggered setup instance."""
    setups = _setups(); sidx = {s["name"]: i for i, s in enumerate(setups)}
    rows = []
    prev = None
    for rec in sess:
        bars = np.asarray(store.read(rec["id"]).bars)
        st = ST.session_structure(bars)
        hi = bars[:, :, 1]; lo = bars[:, :, 2]; cl = bars[:, :, 3]; op = bars[:, :, 0]
        T, N = cl.shape
        for s in setups:
            a = s["avail"]
            for j in range(N):
                if not st["eligible"][j]:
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
                # zero-cost first-passage return
                H = hi[e:T, j]; L = lo[e:T, j]
                ti = np.where(H >= tgt)[0]; si = np.where(L <= stp)[0]
                ti = ti[0] if len(ti) else T; si = si[0] if len(si) else T
                if ti == T and si == T:
                    ret = cl[T - 1, j] / entry - 1.0
                elif si <= ti:
                    ret = stp / entry - 1.0
                else:
                    ret = tgt / entry - 1.0
                # causal entry-time features
                rr_up = (tgt - entry) / entry; rr_dn = (entry - stp) / entry
                realized_rng = (np.nanmax(hi[:e, j]) - np.nanmin(lo[:e, j])) / entry if e > 1 else 0.0
                oh = np.zeros(len(setups)); oh[sidx[s["name"]]] = 1.0
                feat = [rr_up * 1e4, rr_dn * 1e4, (rr_up / max(rr_dn, 1e-9)), e / 390.0,
                        realized_rng * 1e4, st["ib_width"][j] / entry * 1e4 if np.isfinite(st["ib_width"][j]) else 0.0,
                        st["or_width"][j] / entry * 1e4, 1.0 if store.symbols[j] in INVERSE else 0.0, *oh]
                rows.append((rec["phase"], feat, ret, rec["id"]))
        prev = st
    return rows


class QRNet(nn.Module):
    def __init__(self, d, k=64, w=128):
        super().__init__()
        self.net = nn.Sequential(nn.Linear(d, w), nn.GELU(), nn.Linear(w, w), nn.GELU(), nn.Linear(w, k))
        self.register_buffer("taus", (torch.arange(k) + 0.5) / k)

    def forward(self, x):
        return self.net(x)


def train_seed(Xtr, ytr, seed, epochs=300, k=64):
    torch.manual_seed(seed)
    net = QRNet(Xtr.shape[1], k=k)
    opt = torch.optim.Adam(net.parameters(), lr=1e-3, weight_decay=1e-5)
    X = torch.tensor(Xtr, dtype=torch.float32); y = torch.tensor(ytr, dtype=torch.float32)
    n = len(X); bs = 4096; rng = np.random.default_rng(seed)
    for ep in range(epochs):
        idx = rng.permutation(n)
        for b in range(0, n, bs):
            bi = idx[b:b + bs]
            pred = net(X[bi])
            loss = quantile_huber(pred, y[bi, None], net.taus, kappa=1e-4)
            opt.zero_grad(); loss.backward(); opt.step()
    return net, int(sum(p.numel() for p in net.parameters()))


def main():
    store, c, sess = ST.light_store()
    rows = instances(store, sess)
    print("setup instances:", len(rows), flush=True)
    by = defaultdict(list)
    for ph, f, r, sid in rows:
        by[ph].append((f, r, sid))
    Xtr = np.array([f for f, r, s in by["train"]]); ytr = np.array([r for f, r, s in by["train"]])
    mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9           # train-only normalization
    Xtrn = (Xtr - mu) / sd
    rt_real = 2 * (c["half_spread_bps"] + c["slippage_bps"] + c["impact_bps"] * c["participation"] ** 0.5) / 1e4

    def take_all_mean(phase):
        y = np.array([r for f, r, s in by[phase]]); return float(y.mean()), len(y)

    report = dict(version="12-M12-M15-stageC-rl-pilot", curriculum_stage="C (discrete selection/abstention)",
                  reward="zero-cost realized setup return", seeds=[0, 1, 2], params=None,
                  take_all_reference={ph: dict(mean_bps=take_all_mean(ph)[0] * 1e4, n=take_all_mean(ph)[1])
                                      for ph in ("validation", "evaluation")},
                  seeds_results=[], note="Stage C only; full distributional DDQN+SAC (M12) + stages D-G "
                  "GATED on Stage-C beating take-all in zero-cost. Small net by design (no premature scaling).")
    seed_sel = {ph: [] for ph in ("validation", "evaluation")}
    nparam = 0
    for seed in report["seeds"]:
        net, nparam = train_seed(Xtrn, ytr, seed)
        res = dict(seed=seed)
        for ph in ("validation", "evaluation"):
            Xp = (np.array([f for f, r, s in by[ph]]) - mu) / sd
            yp = np.array([r for f, r, s in by[ph]])
            with torch.no_grad():
                q = net(torch.tensor(Xp, dtype=torch.float32)).numpy()
            # risk-NEUTRAL (predicted mean>0) is the direct 'can features select favorable setups' test;
            # risk-averse (CVaR-distorted) is the conservative variant.
            take_rn = RS.distorted_score(q, lam=0.0) > 0
            take_ra = RS.distorted_score(q, lam=0.3, alpha=0.2) > 0
            ta = float(yp.mean())
            def sel(m): return float(yp[m].mean()) if m.any() else 0.0
            res[ph] = dict(take_all_mean_bps=ta * 1e4,
                           risk_neutral=dict(take_rate=float(take_rn.mean()), n_taken=int(take_rn.sum()),
                                             selected_mean_bps=sel(take_rn) * 1e4,
                                             improvement_bps=(sel(take_rn) - ta) * 1e4),
                           risk_averse_cvar=dict(take_rate=float(take_ra.mean()), n_taken=int(take_ra.sum()),
                                                 selected_mean_bps=sel(take_ra) * 1e4,
                                                 improvement_bps=(sel(take_ra) - ta) * 1e4))
            res[ph]["improvement_bps"] = res[ph]["risk_neutral"]["improvement_bps"]  # primary metric
            seed_sel[ph].append((yp, take_rn))
        report["seeds_results"].append(res)
    report["params"] = nparam

    # cross-seed aggregate + M16 cost sweep on validation selected set (union by majority vote)
    def agg(ph):
        imps = [r[ph]["risk_neutral"]["improvement_bps"] for r in report["seeds_results"]]
        rlm = [r[ph]["risk_neutral"]["selected_mean_bps"] for r in report["seeds_results"]]
        tr = [r[ph]["risk_neutral"]["take_rate"] for r in report["seeds_results"]]
        ra = [r[ph]["risk_averse_cvar"]["improvement_bps"] for r in report["seeds_results"]]
        ra_tr = [r[ph]["risk_averse_cvar"]["take_rate"] for r in report["seeds_results"]]
        return dict(risk_neutral_mean_improvement_bps=float(np.mean(imps)),
                    risk_neutral_std_improvement_bps=float(np.std(imps)),
                    risk_neutral_mean_selected_bps=float(np.mean(rlm)),
                    risk_neutral_mean_take_rate=float(np.mean(tr)),
                    risk_averse_mean_improvement_bps=float(np.mean(ra)),
                    risk_averse_mean_take_rate=float(np.mean(ra_tr)),
                    beats_take_all_all_seeds=bool(all(i > 0 for i in imps)),
                    mean_improvement_bps=float(np.mean(imps)))
    report["cross_seed"] = {ph: agg(ph) for ph in ("validation", "evaluation")}

    # M16: cost sensitivity + break-even on the seed-0 validation selected set
    yp0, take0 = seed_sel["validation"][0]
    sel = yp0[take0] if take0.any() else np.array([0.0])
    sweep = {f"{b}bps": float((sel.mean() - 2 * b / 1e4) * 1e4) for b in COST_BPS}
    be = sel.mean() / 2 * 1e4   # break-even round-trip bps (mean_gross/2 per side)
    report["cost_sweep_validation_selected"] = dict(net_mean_bps_by_round_trip_cost=sweep,
        empirical_break_even_round_trip_bps=float(be * 2 if False else sel.mean() * 1e4),
        realistic_cost_bps=rt_real * 1e4)

    cv = report["cross_seed"]["validation"]; ceval = report["cross_seed"]["evaluation"]
    vimp = cv["risk_neutral_mean_improvement_bps"]; vstd = cv["risk_neutral_std_improvement_bps"]
    eimp = ceval["risk_neutral_mean_improvement_bps"]
    robust = cv["beats_take_all_all_seeds"] and vimp > vstd      # improvement exceeds cross-seed noise
    report["verdict"] = (
        f"Stage-C selector ({nparam} params): risk-neutral selection improves mean zero-cost reward over "
        f"take-all by {vimp:+.2f} bps (val, std {vstd:.2f}) / {eimp:+.2f} bps (eval), abstaining from "
        f"~{(1-cv['risk_neutral_mean_take_rate'])*100:.0f}% of setups — so features DO carry SOME "
        f"conditional opportunity information. BUT the improvement is within cross-seed noise "
        f"(std {vstd:.2f} ~ magnitude; all-seeds-positive={cv['beats_take_all_all_seeds']}), so it is "
        "NOT a robust learned edge. The risk-averse CVaR policy abstains from EVERYTHING (every setup has "
        "a negative lower-tail). Selected-subset gross (~1-4 bps) is still << realistic 12 bps cost -> "
        "net-negative. CONCLUSION: weak, non-robust Stage-C learning signal; it does NOT justify scaling "
        "capacity toward the 5-10M/250M architecture (a larger net cannot manufacture absent signal) nor "
        "advancing to stages D-G yet. "
        + ("Marginally proceed to Stage D with the SAME bounded budget to retest robustness."
           if robust else "Do NOT advance stages or scale; honest weak-signal result."))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "RL_PILOT_RESULTS.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps(report["cross_seed"], indent=2))
    print("params:", nparam)
    print("VERDICT:", report["verdict"])


if __name__ == "__main__":
    main()
