"""Engine-side consumer for dashboard manual-order requests (default-OFF).

The ``opsgateway`` operational gateway writes idempotent order requests to an
account-scoped inbox JSONL (``opsgateway/orders.py::ManualOrderInbox``). The
lease-owning engine (``trade.py`` / ``trade2.py``) — the single authorized writer for
its account — drains that inbox through its EXISTING order pipeline, so manual orders
get the identical risk / eligibility / idempotency / reconciliation treatment as
strategy orders. The gateway never touches the broker; this consumer never bypasses
the engine's chokepoint.

Decoupled by design: the actual routing is an injected ``submit`` callable
(``trade.py`` binds it to ``CandidateRouter.route`` building a manual ``TradeCandidate``),
so this module carries no engine or native imports and is unit-testable in isolation.

Idempotency + durability: each processed request's outcome is appended to an
append-only **outbox** beside the inbox; a request whose id already appears in the
outbox is never re-routed — surviving engine restarts. The inbox (gateway-written) and
the outbox (engine-written) are each single-writer, avoiding cross-process write races.

Safety: requests for another account are ignored; a LIVE account refuses to route
unless explicitly authorized (``allow_live``), recording the refusal so it is not
retried. ``submit`` exceptions (e.g. a risk rejection) are captured as an ``error``
outcome, never retried.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional


@dataclass(frozen=True, slots=True)
class ManualOrderRequest:
    request_id: str
    account: str
    symbol: str
    side: str
    qty: Optional[float]
    notional: Optional[float]
    order_type: str
    time_in_force: str
    limit_price: Optional[float]
    stop_price: Optional[float]
    extended_hours: bool


@dataclass(frozen=True, slots=True)
class Outcome:
    request_id: str
    account: str
    status: str  # routed | rejected | error
    detail: str
    ts_ns: int


SubmitFn = Callable[[ManualOrderRequest], Any]


class ManualOrderConsumer:
    def __init__(
        self,
        inbox_path: str | Path,
        account_id: str,
        submit: SubmitFn,
        *,
        is_paper: bool = True,
        allow_live: bool = False,
        outbox_path: Optional[str | Path] = None,
    ) -> None:
        self.inbox_path = Path(inbox_path)
        self.account_id = account_id
        self._submit = submit
        self._is_paper = is_paper
        self._allow_live = allow_live
        self.outbox_path = (
            Path(outbox_path)
            if outbox_path is not None
            else self.inbox_path.with_name(self.inbox_path.name.replace("inbox", "outbox"))
        )

    # ---- parsing -------------------------------------------------------------

    @staticmethod
    def _parse(record: dict[str, Any]) -> Optional[ManualOrderRequest]:
        try:
            order = record.get("order")
            request_id = record.get("request_id")
            account = record.get("account")
            if not (request_id and account and isinstance(order, dict)):
                return None
            symbol = order.get("symbol")
            side = order.get("side")
            if not (symbol and side):
                return None
            return ManualOrderRequest(
                request_id=str(request_id),
                account=str(account),
                symbol=str(symbol),
                side=str(side),
                qty=order.get("qty"),
                notional=order.get("notional"),
                order_type=str(order.get("type") or "market"),
                time_in_force=str(order.get("time_in_force") or "day"),
                limit_price=order.get("limit_price"),
                stop_price=order.get("stop_price"),
                extended_hours=bool(order.get("extended_hours", False)),
            )
        except (TypeError, ValueError):
            return None

    def _inbox_requests(self) -> list[ManualOrderRequest]:
        if not self.inbox_path.exists():
            return []
        out: list[ManualOrderRequest] = []
        try:
            with self.inbox_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    req = self._parse(record)
                    if req is not None:
                        out.append(req)
        except OSError:
            return []
        return out

    def _processed_ids(self) -> set[str]:
        if not self.outbox_path.exists():
            return set()
        ids: set[str] = set()
        try:
            with self.outbox_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ids.add(json.loads(line).get("request_id"))
                    except json.JSONDecodeError:
                        continue
        except OSError:
            return set()
        return {i for i in ids if i}

    def _record(self, outcome: Outcome) -> None:
        self.outbox_path.parent.mkdir(parents=True, exist_ok=True)
        with self.outbox_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(outcome), separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    # ---- drain ---------------------------------------------------------------

    def drain(self) -> list[Outcome]:
        """Process all new, in-scope inbox requests. Returns the outcomes produced."""
        processed = self._processed_ids()
        outcomes: list[Outcome] = []
        for req in self._inbox_requests():
            if req.account != self.account_id:
                continue  # not ours — never route another account's request
            if req.request_id in processed:
                continue  # already handled (idempotent across restarts)
            outcome = self._handle(req)
            self._record(outcome)
            processed.add(req.request_id)
            outcomes.append(outcome)
        return outcomes

    def _handle(self, req: ManualOrderRequest) -> Outcome:
        now = time.time_ns()
        if not self._is_paper and not self._allow_live:
            return Outcome(req.request_id, req.account, "rejected",
                           "live order not authorized (allow_live is off)", now)
        try:
            result = self._submit(req)
        except Exception as exc:  # noqa: BLE001 - any routing failure is a recorded outcome
            return Outcome(req.request_id, req.account, "error", str(exc), now)
        detail = ""
        if isinstance(result, dict):
            detail = str(result.get("client_order_id") or result.get("detail") or "routed")
        return Outcome(req.request_id, req.account, "routed", detail or "routed", now)
