"""In-session ATPI shadow runtime service (M9.11, directive §53/§54/§56).

One bounded shadow-inference pass over a symbol set, journaling an immutable prediction per symbol
BEFORE outcomes are known. Advisory/shadow-only: it has **no** order/broker/router surface, is
fail-isolated per symbol, and is driven by a DETACHED, stop-driven loop in `MarketEngine` that runs
the body in a thread executor (never on the event loop, never on the order/protection path).
"""
from __future__ import annotations

import time
from typing import Callable, Optional

MAX_SHADOW_SYMBOLS_DEFAULT = 60


def _default_loader(symbol: str, timeframe: str = "5Min"):
    from cengine.lakehouse.temporal_datasets import load_bars_fresh
    return load_bars_fresh(symbol, timeframe)


class ATPIRuntimeService:
    """Runs shadow inference + immutable prediction journaling. Emits NO orders."""

    def __init__(self, *, symbols, model, journal_path, loader: Optional[Callable] = None,
                 now_ns_fn: Optional[Callable] = None, timeframe: str = "5Min",
                 max_symbols: int = MAX_SHADOW_SYMBOLS_DEFAULT) -> None:
        self.symbols = list(symbols)
        self.model = model
        self.journal_path = journal_path
        self.timeframe = timeframe
        self.max_symbols = int(max_symbols)
        self._loader = loader or _default_loader
        self._now = now_ns_fn or (lambda: time.time_ns())
        self.last_summary: dict = {}
        # NOTE: deliberately no submit/execute/broker/order_manager/router attribute.

    def run_once(self) -> dict:
        from cengine.alpha.temporal.shadow_inference import journal_recommendation
        summary = {"journaled": 0, "errors": 0, "orders_submitted": 0, "by_disposition": {},
                   "symbols_considered": 0}
        for sym in self.symbols[:self.max_symbols]:
            summary["symbols_considered"] += 1
            try:
                bars = self._loader(sym, self.timeframe)
                if not bars or len(bars.get("c", [])) == 0:
                    continue
                bars.setdefault("symbol", sym)
                rec = self.model.recommend(bars, now_ns=self._now())
                journal_recommendation(rec, self.journal_path)
                summary["journaled"] += 1
                disp = rec.recommendation
                summary["by_disposition"][disp] = summary["by_disposition"].get(disp, 0) + 1
            except Exception:  # noqa: BLE001 — per-symbol failure isolated; never perturbs the engine
                summary["errors"] += 1
        self.last_summary = summary
        return summary
