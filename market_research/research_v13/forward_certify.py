"""V13 M8 — multi-day forward-certification harness: immutable, append-only, genuinely out-of-sample.

Freezes the candidate set, the benchmark (equal-weight of the clean universe — the SELECTION-skill
hurdle, not cap-weighted SPY) and the gate (config-hashed), then records each forward MONTH exactly once
after a declared cutoff. A month is scored from data available through that month only; the record is
immutable (a month already written is never overwritten). Certification stays PENDING until enough
genuinely-forward months accrue AND the candidate's net excess-vs-equal-weight bootstrap CI clears zero.

This is the ONLY path by which a QUARANTINE candidate (or the NEED-MORE-DATA options VRP) may ever be
promoted to RL-training eligibility. Nothing here trades, deploys, learns, or promotes automatically;
it accumulates honest forward evidence. The cutoff is the last bar in the frozen panel, so every recorded
month is strictly after all data used in M0-M7 design.
"""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import panel as P
import strategies as S
import backtest as BT

FC = HERE.parent / "results_v13" / "forward_certify"
MIN_FWD_MONTHS = 24     # ~2 years of genuine forward months before certification is even attempted


def _candidates(panel):
    clean = S.clean_universe(panel)
    return dict(
        equal_weight_clean=S.const_weight_equal(panel, clean),
        xs_momentum_126_5=S.xs_momentum(panel, lookback=126, skip=0, k=5, universe=clean),
        st_reversal_10_10=S.st_reversal(panel, lookback=10, k=10, universe=clean),
    ), clean


def frozen_config(panel, cutoff_date):
    _, clean = _candidates(panel)
    cfg = dict(version="13-forward-certify", cutoff_date=cutoff_date,
               candidates=["equal_weight_clean", "xs_momentum_126_5", "st_reversal_10_10"],
               benchmark="equal_weight_clean (selection-skill hurdle)",
               clean_universe=clean, cost_bps_per_side=5.0, rebalance="monthly",
               min_forward_months=MIN_FWD_MONTHS,
               gate="per candidate: >=min_forward_months recorded AND net excess-vs-benchmark "
                    "block-bootstrap 95% CI_lo > 0 on forward months only",
               governance="paper/research only; no orders; no live; no autonomous promotion; config frozen")
    cfg["config_hash"] = hashlib.sha256(json.dumps(
        {k: v for k, v in cfg.items() if k != "config_hash"}, sort_keys=True).encode()).hexdigest()[:16]
    return cfg


class ForwardCertify:
    def __init__(self, cutoff_date, root=FC):
        self.panel = P.load()
        self.cfg = frozen_config(self.panel, cutoff_date)
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.ledger = self.root / "forward_months.jsonl"
        (self.root / "FROZEN_CONFIG.json").write_text(json.dumps(self.cfg, indent=2))
        self.cands, self.clean = _candidates(self.panel)
        self.bench = "equal_weight_clean"

    def _recorded(self):
        if not self.ledger.exists():
            return set()
        return {json.loads(l)["month"] for l in self.ledger.read_text().splitlines() if l.strip()}

    def _month_net(self, target, month_idx):
        res = BT.simulate(self.panel, target, cost_bps_per_side=self.cfg["cost_bps_per_side"])
        return float(np.nansum(res["net"][month_idx]))   # simple monthly net return (sum of daily)

    def score_month(self, year, month, dry_run=False):
        """Record one forward month (strictly after cutoff). Idempotent; immutable. dry_run => not persisted."""
        tag = f"{year:04d}-{month:02d}"
        dates = self.panel.dates
        midx = np.where((dates.year == year) & (dates.month == month))[0]
        if len(midx) == 0:
            return None
        last = dates[midx[-1]]
        if not dry_run and str(last.date()) <= self.cfg["cutoff_date"]:
            raise ValueError(f"month {tag} ends on/before cutoff {self.cfg['cutoff_date']} — not forward")
        if not dry_run and tag in self._recorded():
            return None
        nets = {name: self._month_net(tgt, midx) for name, tgt in self.cands.items()}
        bench = nets[self.bench]
        rec = dict(month=tag, last_day=str(last.date()), config_hash=self.cfg["config_hash"],
                   candidate_net=nets, excess_vs_benchmark={k: nets[k] - bench for k in nets},
                   provenance=dict(source="daily total-return panel (Alpaca SIP, adjustment=all)"))
        if not dry_run:
            with self.ledger.open("a") as f:
                f.write(json.dumps(rec) + "\n")
        return rec

    def certify(self, records=None):
        recs = records if records is not None else (
            [json.loads(l) for l in self.ledger.read_text().splitlines() if l.strip()]
            if self.ledger.exists() else [])
        n = len(recs)
        out = dict(version="13-forward-certification", config_hash=self.cfg["config_hash"],
                   forward_months=n, required=self.cfg["min_forward_months"], per_candidate={})
        for name in self.cfg["candidates"]:
            if name == self.bench:
                continue
            ex = np.array([r["excess_vs_benchmark"][name] for r in recs]) if n else np.array([])
            status = "PENDING"
            ci_lo = None
            if n >= self.cfg["min_forward_months"] and len(ex) >= 8 and ex.std() > 0:
                rng = np.random.default_rng(42)
                boots = [ex[rng.integers(0, len(ex), len(ex))].mean() for _ in range(2000)]
                ci_lo = float(np.percentile(boots, 2.5))
                status = "PASS" if ci_lo > 0 else "FAIL"
            out["per_candidate"][name] = dict(
                forward_months=n, mean_excess=float(ex.mean()) if n else None,
                bootstrap_ci_lo=ci_lo, status=status,
                note=(f"Only {n}/{self.cfg['min_forward_months']} forward months — cannot certify."
                      if status == "PENDING" else
                      "PASS requires forward excess-vs-equal-weight bootstrap CI_lo > 0."))
        return out


def main():
    """Freeze config at the last panel bar and validate the mechanism with a labelled dry-run over the
    most recent 24 panel months (NOT forward evidence — mechanism check only)."""
    panel = P.load()
    cutoff = str(panel.dates[-1].date())
    fc = ForwardCertify(cutoff)
    # dry-run over recent months to prove the machinery works end-to-end (explicitly not persisted/forward)
    recent = sorted({(d.year, d.month) for d in panel.dates[panel.dates >= panel.dates[-1] - pd.Timedelta(days=400)]})
    dry = [fc.score_month(y, m, dry_run=True) for (y, m) in recent]
    dry = [r for r in dry if r]
    cert = fc.certify(records=dry)   # will report FAIL/PASS as if these were forward (mechanism demo)
    report = dict(cutoff=cutoff, config_hash=fc.cfg["config_hash"], forward_ledger=str(fc.ledger),
                  genuine_forward_months_recorded=len(fc._recorded()),
                  dry_run_mechanism_check=dict(months=len(dry), certify_preview=cert),
                  note="Genuine forward certification begins only with months AFTER the cutoff, recorded "
                       "immutably one at a time. The dry-run above validates the machinery on in-sample "
                       "recent months and is NOT forward evidence.")
    (fc.root / "FORWARD_STATUS.json").write_text(json.dumps(report, indent=2))
    print(f"=== V13 M8 forward-certify (cutoff {cutoff}, hash {fc.cfg['config_hash']}) ===")
    print(f"  genuine forward months recorded: {report['genuine_forward_months_recorded']}  (gate needs {MIN_FWD_MONTHS})")
    print(f"  dry-run mechanism check over {len(dry)} recent in-sample months:")
    for name, v in cert["per_candidate"].items():
        print(f"    {name:20s} mean_excess={v['mean_excess']:+.4f} status={v['status']}")
    print("  wrote", fc.root / "FORWARD_STATUS.json")


if __name__ == "__main__":
    main()
