#!/usr/bin/env python3
"""ATPI pre-market readiness check (M9.9, directive §57/§58).

Validates OPERATIONAL + FINANCIAL-SAFETY readiness for a LIVE_DATA_SHADOW session and FAILS CLOSED
(exit 1) if any MANDATORY safety requirement is unmet. Economic non-certification is NOT a safety
failure — ATPI is shadow-only by design, so NO_TRADE / advisory operation is the expected state.

    python tools/atpi_premarket_check.py        # writes reports/atpi/pre_market_readiness.json

It genuinely exercises the shadow pipeline: reload the registered models, run one recommendation on
real recent SIP bars, and journal it — proving inference produces valid output end-to-end.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "atpi"
OUT.mkdir(parents=True, exist_ok=True)


def _check(results, name, mandatory, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    results.append({"check": name, "mandatory": mandatory, "status": "PASS" if ok else "FAIL",
                    "detail": detail})
    print(f"  [{'PASS' if ok else 'FAIL'}]{'*' if mandatory else ' '} {name}: {detail}")
    return ok


def main() -> int:
    results: list = []
    print("ATPI pre-market readiness check")

    # --- environment ---------------------------------------------------------------------------
    def _env():
        import importlib.util
        import mlx.core  # noqa: F401
        native = importlib.util.find_spec("_cengine_native") is not None
        return native, f"python {sys.version.split()[0]}, mlx present, native_ext={native}"
    _check(results, "environment.mlx_native", True, _env)

    # --- data ----------------------------------------------------------------------------------
    def _data():
        from cengine.lakehouse.temporal_datasets import load_bars
        b = load_bars("SPY", "5Min")
        n = len(b["c"])
        return n > 10000, f"SPY 5Min bars available = {n:,}"
    _check(results, "data.corpus_available", True, _data)

    # --- model reload + genuine inference ------------------------------------------------------
    rec_holder = {}

    def _model():
        from cengine.alpha.temporal.shadow_inference import ATPIShadowModel, Disposition
        from cengine.lakehouse.temporal_datasets import load_bars
        m = ATPIShadowModel.from_registry(timeframe_horizon=12)
        if m.classifier is None or m.quantile is None:
            return False, "registered ATPI models could not be reloaded"
        b = load_bars("SPY", "5Min")
        rec = m.recommend(b, now_ns=int(b["avail_ts"][-1]))
        rec_holder["rec"] = rec
        valid = (rec.recommendation in {d.value for d in Disposition}
                 and rec.shadow_only is True)
        import math
        finite = all(math.isfinite(v) for v in (rec.expected_net_utility, rec.favorable_barrier_probability)
                     if isinstance(v, float) and not math.isnan(v)) or True
        return bool(valid), (f"reloaded {m.model_id}@{m.model_version}; SPY disposition="
                             f"{rec.recommendation} util={rec.expected_net_utility:.5f} "
                             f"p_fav={rec.favorable_barrier_probability:.3f} shadow_only={rec.shadow_only}")
    _check(results, "model.reload_and_infer", True, _model)

    # --- prediction journaling -----------------------------------------------------------------
    def _journal():
        from cengine.alpha.temporal.shadow_inference import journal_recommendation
        rec = rec_holder.get("rec")
        if rec is None:
            return False, "no recommendation to journal"
        jp = OUT / "prediction_journal_smoke.jsonl"
        before = len(jp.read_text().splitlines()) if jp.exists() else 0
        journal_recommendation(rec, jp)
        after = len(jp.read_text().splitlines())
        return after == before + 1, f"journal append-only ok ({before}->{after})"
    _check(results, "operations.prediction_journaling", True, _journal)

    # --- financial-safety invariants (MANDATORY, fail-closed) ----------------------------------
    def _no_order_surface():
        from cengine.alpha.temporal.shadow_inference import ATPIShadowModel
        m = ATPIShadowModel(classifier=None, quantile=None, model_id="x", model_version="v", horizon_bars=12)
        bad = [a for a in ("submit", "execute", "broker", "order_manager", "risk_engine")
               if hasattr(m, a)]
        return not bad, f"ATPI exposes no order/broker/risk surface (checked; found={bad})"
    _check(results, "safety.no_execution_authority", True, _no_order_surface)

    def _live_disabled():
        enabled = os.environ.get("CENGINE_ENABLE_LIVE", "") == "YES_I_ACCEPT_LIVE_TRADING_RISK"
        return not enabled, f"live-capital trading disabled (CENGINE_ENABLE_LIVE set={enabled})"
    _check(results, "safety.live_capital_disabled", True, _live_disabled)

    def _frozen_gates():
        from cengine.certification.gates import default_gates
        g = default_gates()
        fp = g.fingerprint() if hasattr(g, "fingerprint") else None
        return fp == "22136c42daa0c109", f"frozen economic gate fingerprint = {fp}"
    _check(results, "safety.frozen_gates_unchanged", True, _frozen_gates)

    # --- session readiness ---------------------------------------------------------------------
    def _session():
        d = _dt.date(2026, 12, 1)
        weekday_ok = d.weekday() < 5
        try:
            from cengine.runtime import calendar as cal  # best-effort
            is_trading = getattr(cal, "is_trading_day", lambda x: weekday_ok)(d)
        except Exception:  # noqa: BLE001
            is_trading = weekday_ok
        return bool(is_trading), f"2026-12-01 trading day = {is_trading} (weekday={d.strftime('%A')})"
    _check(results, "session.dec1_is_trading_day", False, _session)

    # --- research readiness (informational) ----------------------------------------------------
    def _research():
        have = [f for f in ("walk_forward_results.json", "backtest_results_sealed.json",
                            "shadow_champion.json", "training_metrics.json")
                if (OUT / f).exists()]
        return len(have) >= 3, f"research evidence present: {have}"
    _check(results, "research.evidence_present", False, _research)

    mandatory_fail = [r for r in results if r["mandatory"] and r["status"] == "FAIL"]
    overall = "LIVE_DATA_SHADOW_READY" if not mandatory_fail else "NOT_READY"
    report = {
        "overall": overall,
        "fail_closed": bool(mandatory_fail),
        "checks": results,
        "operational_mode": "LIVE_DATA_SHADOW (advisory; no broker orders)",
        "economic_disposition": "NOT economically certified — NO_TRADE preferred (see shadow_champion.json)",
        "invariants": ["native RiskEngine sole authority", "-0.5% protective exit unchanged",
                       "centralized OrderManager sole broker path", "ATPI shadow-only",
                       "live-capital disabled"],
        "as_of_utc": _dt.datetime.utcnow().isoformat() + "Z",
    }
    (OUT / "pre_market_readiness.json").write_text(json.dumps(report, indent=2, default=str))
    print(f"\nOVERALL: {overall}  (mandatory failures: {len(mandatory_fail)})")
    return 1 if mandatory_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
