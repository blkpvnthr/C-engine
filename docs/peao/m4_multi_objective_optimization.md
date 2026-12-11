# PEAO-M4 — Constrained Multi-Objective Optimization

**Status: IMPLEMENTATION COMPLETE + genuine-data run. The optimizer correctly REJECTED all
candidates on the no-edge baseline strategy at every equity level — a valid negative, exactly
as the directive requires. No profitability improvement is claimed.**

Modules: `cengine/peao/objective.py`, `cengine/peao/optimizer.py`.
Tests: `tests/test_peao_objective.py` (7), `tests/test_peao_optimizer.py` (6) — **13 passing**.
Artifact: `reports/peao/m4_optimization.json`. Closes gap **G1** (equity-conditioned objective).

---

## 1. The objective (directive §7)

`compute_objective` scalarizes the directive's objective, prioritizing **sustainable net equity
growth** and penalizing drawdown, execution cost, turnover, policy instability, and estimation
uncertainty:

```
score = w_growth·net_growth + w_downside·downside_adjusted + w_efficiency·capital_efficiency
      − w_drawdown·|max_drawdown| − w_cost·execution_cost − w_turnover·turnover
      − w_instability·policy_instability − w_uncertainty·estimation_uncertainty
```

Weights are configurable (`ObjectiveWeights`) but **never override the hard gates**. Components
are fractional/normalized units; `normalize_minmax` is provided for incommensurate custom
metrics. A self-contained `pareto_frontier` (non-dominated set) is included — the `pmtde/m4`
version lives on another branch and PEAO stays importable on `main`.

## 2. The optimizer (directive §7)

`optimize_policy(candidates, evaluator, weights, baseline_label, gate)`:

- **Deterministic baseline first**, then each candidate is evaluated by an injected `evaluator`
  (the M3 lab in production) and **gated** — `Gate(max_drawdown_limit=0.25, min_sample=30)`,
  mirroring `cengine/optimization/economic.EconomicScoreConfig`.
- A challenger is selected only if it **passes every gate** *and* **strictly beats the baseline
  score**; otherwise the baseline is retained (**conservative fallback**); if even the baseline
  gates out, **nothing is selected**.
- Every candidate's evaluation (score, gates, reasons) is recorded for champion/challenger review.
- Deterministic; submits no orders; promotes nothing to live (M7 operator gate).

### Proven falsifiable behavior (unit tests)

| Scenario | Correct selection | Proven |
|---|---|---|
| Strategy with edge | aggressive (fuller participation) | ✓ |
| **Losing strategy** | **conservative (aggressive blows drawdown gate)** | ✓ |
| Challenger passes gates but worse than baseline | baseline retained (fallback) | ✓ |
| Candidate with <30 samples | gated out | ✓ |
| All candidates catastrophic | nothing selected | ✓ |

This is the M3 lesson encoded: the optimizer **never maximizes participation into losses**.

## 3. Genuine-data run (`reports/peao/m4_optimization.json`)

Optimizing baseline (whole-share) vs the M2 equity-conditioned policy over the genuine M3
results (SPY/QQQ/AAPL/MSFT/NVDA, 2025 H1, breakout baseline):

| equity | baseline whole-share | equity-conditioned | selected |
|---:|---|---|:--:|
| \$821 | FAIL — insufficient_sample (0 trades) | FAIL — drawdown −39% > 25% | **None** |
| \$10,000 | FAIL — drawdown −40.5% > 25% | FAIL — drawdown −40.3% > 25% | **None** |

**The constrained optimizer rejected the entire no-edge strategy at every equity level.** A high
participation/trade count cannot buy past the drawdown gate; the small account's zero-activity
baseline cannot even be evaluated. No winner was manufactured — this is the correct, honest
outcome and it matches the M3 valid-negative.

## 4. Conclusion

- **ACCEPT** the optimization framework: correct gate discipline, deterministic, conservative by
  construction, and demonstrably refuses to reward participation in losses.
- **On the current baseline strategy: REJECT** — no equity-conditioned policy is admissible OOS.
  The genuine value of equity conditioning (the M1/M3 mechanical-fairness fix) can only be
  demonstrated on a strategy that *has* measured edge; absent one, PEAO must not claim a profit
  improvement, and it does not.
- **Remaining optimization work** (bounded Bayesian/evolutionary search over the policy
  coefficients, bootstrap CIs on the objective, Pareto-front reporting, Monte Carlo stress) is
  wired through the same `evaluator` + `Gate` contract and reuses `cengine/optimization`'s
  `search`/`validation`/`economic` discipline — to be exercised once an edge-bearing baseline or
  genuine execution lifecycles exist (M6/M7).
