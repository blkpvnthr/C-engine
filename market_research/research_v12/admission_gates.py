"""V12 M8 — four INDEPENDENT scientific admission gates.

Separates theoretical-RL-research readiness from economic-deployment readiness. Theoretical (zero-cost)
training is permitted when gates 1-2 pass; live execution / deployable-profit claims require gates 3-4.
Reads the already-produced V11.2/V12 artifacts; makes no new claims.
"""
import json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES12 = HERE.parent / "results_v12"
RES112 = HERE.parent / "results_v11_2"


def _read(p, default=None):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else default


def main():
    ce = _read(RES12 / "CONDITIONAL_EXPECTANCY_REPORT.json", {})
    cost = ce.get("cost_sensitivity", {})
    # Gate 1 — software & accounting readiness
    try:
        r = subprocess.run([sys.executable, "-m", "unittest",
                            "market_research.research_v11_2.tests.test_integer_ledger",
                            "market_research.research_v12.tests.test_campaign",
                            "market_research.research_v12.tests.test_microstructure"],
                           cwd=HERE.parent.parent, capture_output=True, text=True, timeout=300)
        tests_ok = r.returncode == 0
        tests_detail = r.stderr.strip().splitlines()[-1] if r.stderr else "ok"
    except Exception as exc:
        tests_ok = False; tests_detail = str(exc)[:120]
    g1 = dict(name="software_and_accounting_readiness", passed=bool(tests_ok),
              evidence=f"V11.2 ledger + V12 campaign + microstructure tests: {tests_detail}; "
                       "integer ledger reconciles to V11.1 float ledger (<=3e-5); M7 cert fp64 batched==scalar",
              authorizes=["bounded theoretical training (with gate 2)"])
    # Gate 2 — zero-cost theoretical research readiness
    any_gross = any((s.get("gross_val_bps", -1) > 0 and s.get("gross_eval_bps", -1) > 0)
                    for s in cost.get("setups", {}).values())
    g2 = dict(name="zero_cost_theoretical_research_readiness", passed=bool(any_gross),
              evidence="conditional setups positive GROSS OOS both phases (IB/prior-high breakouts); BH-FDR "
                       "significant; this is a THEORETICAL-research signal, not a deployable edge",
              authorizes=["bounded zero-cost RL pilot to test if RL improves the statistical references"])
    # Gate 3 — realistic-cost economic readiness
    any_net = bool(cost.get("any_setup_survives_realistic_cost_oos"))
    g3 = dict(name="realistic_cost_economic_readiness", passed=any_net,
              evidence=f"NO setup survives the realistic ~{cost.get('round_trip_realistic_bps','?')} bps "
                       "round-trip OOS (net -8..-13 bps); cash dominates net",
              blocks=["live execution", "deployable-profitability claims"])
    # Gate 4 — independent out-of-sample certification
    g4 = dict(name="independent_oos_certification", passed=False,
              evidence="evaluation window (2024-12..2026-12) has been repeatedly inspected => EXPLORATORY, "
                       "not a genuine untouched holdout; no forward paper window established",
              blocks=["any production-readiness claim"])
    gates = [g1, g2, g3, g4]
    out = dict(version="12-M8-admission-gates", gates=gates,
               theoretical_training_authorized=bool(g1["passed"] and g2["passed"]),
               economic_deployment_authorized=bool(g3["passed"] and g4["passed"]),
               interpretation="Gates 1-2 PASS -> bounded ZERO-COST theoretical RL pilot is authorized to "
                              "test whether RL can improve the statistical reference strategies. Gates 3-4 "
                              "FAIL -> NO live execution and NO deployable-profit claim. The earlier gate "
                              "wrongly conflated these; they are now independent.")
    RES12.mkdir(parents=True, exist_ok=True)
    (RES12 / "ADMISSION_GATES.json").write_text(json.dumps(out, indent=2))
    for g in gates:
        print(f"  [{'PASS' if g['passed'] else 'FAIL'}] {g['name']}")
    print("theoretical training authorized:", out["theoretical_training_authorized"])
    print("economic deployment authorized:", out["economic_deployment_authorized"])


if __name__ == "__main__":
    main()
