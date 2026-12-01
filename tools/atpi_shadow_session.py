#!/usr/bin/env python3
"""ATPI standalone LIVE_DATA_SHADOW session runner (M9.11, directive §3/§55 Mode A).

A READ-ONLY shadow process: it reloads the frozen ATPI shadow models and periodically runs inference
on the genuine SIP bars already flowing into the shared bronze lakehouse (written by the live engine),
journaling an IMMUTABLE prediction per eligible symbol BEFORE outcomes are known. It opens NO broker
connection, submits NO orders, reconciles NO account state, and holds NO risk authority — so it runs
safely ALONGSIDE the production trade.py engine without competing on the order path or account state.

This complements the in-engine ATPI path (which `python trade.py` auto-runs). Use this when a separate
engine instance is already live on the account (as today), to collect genuine forward evidence without
starting a second routing engine.

    python tools/atpi_shadow_session.py --duration-s 75     # bounded verification
    python tools/atpi_shadow_session.py --until-close        # run through the regular session

The selected model is FROZEN for the session; NO_TRADE remains the economically preferred policy.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import signal
import time
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def _seconds_to_close() -> float:
    now = _dt.datetime.now(tz=ET)
    close = now.replace(hour=16, minute=0, second=0, microsecond=0)
    return max(0.0, (close - now).total_seconds())


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="atpi_shadow_session")
    p.add_argument("--interval-s", type=float, default=30.0)
    p.add_argument("--duration-s", type=float, default=75.0, help="bounded run length (default verification)")
    p.add_argument("--until-close", action="store_true", help="run until 16:00 ET")
    p.add_argument("--max-symbols", type=int, default=60)
    args = p.parse_args(argv)

    from cengine.alpha.temporal.runtime_service import ATPIRuntimeService
    from cengine.alpha.temporal.shadow_inference import ATPIShadowModel
    from cengine.lakehouse.config import LakehouseConfig
    from cengine.lakehouse.temporal_datasets import available_symbols

    model = ATPIShadowModel.from_registry(timeframe_horizon=12)
    if model.classifier is None or model.quantile is None:
        print("no registered ATPI shadow model — nothing to run"); return 2
    syms = list(available_symbols("5Min"))[: args.max_symbols]
    journal = LakehouseConfig.from_env().root / "atpi_predictions.jsonl"
    svc = ATPIRuntimeService(symbols=syms, model=model, journal_path=journal,
                             timeframe="5Min", max_symbols=args.max_symbols)
    duration = _seconds_to_close() if args.until_close else args.duration_s
    print(f"ATPI LIVE_DATA_SHADOW session: model={model.model_version} symbols={len(syms)} "
          f"journal={journal} duration={duration:.0f}s interval={args.interval_s:.0f}s "
          f"(READ-ONLY; no broker, no orders)")

    stop = {"v": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(v=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(v=True))

    t_end = time.monotonic() + duration
    cycles, total = 0, {"RECOMMEND": 0, "ABSTAIN": 0, "STALE": 0, "INSUFFICIENT_DATA": 0,
                        "INVALID": 0, "OUT_OF_DISTRIBUTION": 0, "MODEL_UNAVAILABLE": 0}
    while not stop["v"] and time.monotonic() < t_end:
        s = svc.run_once()
        cycles += 1
        for k, v in s.get("by_disposition", {}).items():
            total[k] = total.get(k, 0) + v
        rec = s.get("by_disposition", {}).get("RECOMMEND", 0)
        print(f"  cycle {cycles}: journaled={s['journaled']} dispositions={s['by_disposition']} "
              f"errors={s['errors']} orders={s['orders_submitted']}")
        if rec:
            print(f"    NOTE: {rec} RECOMMEND disposition(s) — advisory only; native RiskEngine + "
                  f"maturity gates still govern any execution (ATPI never routes).")
        # sleep in short slices so SIGINT is responsive
        slept = 0.0
        while slept < args.interval_s and not stop["v"] and time.monotonic() < t_end:
            time.sleep(min(1.0, args.interval_s - slept)); slept += 1.0

    print(f"session ended: cycles={cycles} totals={total} (orders_submitted=0; shadow-only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
