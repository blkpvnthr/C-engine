"""V13 M9 — RL training-gate decision (reproducible, reads the M7/M6 evidence; makes no new claims).

The RL allocator is a capital allocator, not an alpha source (CLAUDE.md). It may be trained ONLY on a
signal that demonstrably beats the equal-weight-of-same-universe SELECTION hurdle out-of-sample net of
cost (an ACCEPT in M7), or on a forward-CERTIFIED candidate (M8 PASS). This module reads the frozen
evidence and emits the gate status; it never relaxes a threshold to open the gate.
"""
from __future__ import annotations
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "results_v13"


def decide():
    fal = json.loads((OUT / "FALSIFICATION_RESULTS.json").read_text())
    opt = json.loads((OUT / "OPTIONS_VRP_RESULTS.json").read_text()) if (OUT / "OPTIONS_VRP_RESULTS.json").exists() else {}
    cands = fal.get("candidates", {})
    accepts = [n for n, c in cands.items() if c.get("verdict") == "ACCEPT"]
    quarantine = [n for n, c in cands.items() if c.get("verdict") == "QUARANTINE"]
    rejects = [n for n, c in cands.items() if c.get("verdict") == "REJECT"]
    gate_open = len(accepts) > 0
    decision = dict(
        version="13-M9-rl-gate",
        rl_training_gate=("OPEN" if gate_open else "CLOSED"),
        rationale=(
            "No candidate beats the equal-weight-of-same-universe selection hurdle out-of-sample with a "
            "bootstrap CI clearing zero, and no selective candidate beats a random same-breadth placebo. "
            "Strategies that beat cap-weighted SPY do so via the equal-weight/diversification tilt "
            "(placebo-degenerate, regime-dependent) — portfolio construction, not selection alpha. The "
            "options VRP is positive but statistically insignificant on ~26 cycles (NEED-MORE-DATA). "
            "Training an RL 'allocator' on a signal that does not beat equal-weight would fit noise; the "
            "gate stays CLOSED until an M7 ACCEPT or an M8 forward PASS exists."
            if not gate_open else
            "At least one candidate cleared the M7 selection hurdle OOS; RL training authorized on: "
            + ", ".join(accepts)),
        accepts=accepts, quarantine=quarantine, rejects=rejects,
        options_vrp=dict(verdict="NEED-MORE-DATA",
                         p_two=opt.get("stats", {}).get("p_two"),
                         n_cycles=opt.get("stats", {}).get("n_cycles")),
        promotion_path="M7 ACCEPT  OR  M8 forward-certify PASS (>=24 forward months, excess-vs-EW CI_lo>0) "
                       "-> human approval -> (separate) live admission. No automatic promotion.")
    (OUT / "RL_GATE.json").write_text(json.dumps(decision, indent=2))
    return decision


if __name__ == "__main__":
    d = decide()
    print("=== V13 M9 RL TRAINING GATE:", d["rl_training_gate"], "===")
    print("  ACCEPT:", d["accepts"] or "(none)")
    print("  QUARANTINE:", d["quarantine"])
    print("  REJECT:", d["rejects"])
    print("  options VRP:", d["options_vrp"])
    print("  ->", d["rationale"][:300], "...")
