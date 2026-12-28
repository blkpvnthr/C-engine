"""PEAO — Portfolio Equity Adaptive Optimizer.

A strictly-additive, default-OFF, shadow-only extension that makes C-Engine's existing
Milestone 6B optimization platform *equity-conditioned* and *account-scoped*. See
``docs/peao/m0_architecture_reconciliation.md`` for the full audit and the invariants this
package preserves:

* the native C++ ``RiskEngine`` remains the sole financial authority — PEAO submits no orders;
* the production -0.5% protective exit is untouched and non-tunable;
* per-account isolation (``cengine.instance_config``) is never weakened;
* nothing promotes to live without the Milestone 7 certification + explicit operator approval;
* no data/outcome/return/broker-response is ever fabricated — ``INSUFFICIENT_DATA`` is a
  first-class, honest result.

PEAO builds on, and never duplicates, ``cengine.optimization`` (meta-optimizer),
``cengine.learning`` (offline-RL + champion/challenger), the ``cengine.portfolio_*`` stack,
and ``cengine.alpha.portfolio_replay`` (backtest harness).
"""

from __future__ import annotations

PEAO_VERSION = "peao-0.1.0"

__all__ = ["PEAO_VERSION"]
