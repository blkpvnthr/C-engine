"""Manual order preview (validation/estimate, no mutation) and the account-scoped
request inbox that the lease-owning engine drains through its existing
``CandidateRouter.route → OrderManager.submit`` chokepoint.

The gateway NEVER submits to the broker itself (that would create a competing writer
and violate the single-writer lease). It validates + previews, and — only when
enabled and explicitly confirmed — appends an idempotent request to the inbox. The
engine-side consumer (opt-in, default-off) is what actually routes the order through
risk/eligibility/idempotency/reconciliation. See docs for the consumer contract.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Optional

from .accounts import AccountRuntime
from .models import (
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderSubmitRequest,
    PreviewCheck,
)
from .sources import BrokerReader, SourceUnavailable

_VALID_TYPES = {"market", "limit", "stop", "stop_limit"}
_VALID_TIF = {"day", "gtc", "opg", "cls", "ioc", "fok"}
_VALID_SIDES = {"buy", "sell"}


def _is_fractional(qty: Optional[float]) -> bool:
    return qty is not None and abs(qty - round(qty)) > 1e-9


def preview_order(
    account: AccountRuntime,
    broker: BrokerReader,
    req: OrderPreviewRequest,
) -> OrderPreviewResponse:
    """Validate and estimate an order without touching the broker's order endpoints."""
    checks: list[PreviewCheck] = []
    warnings: list[str] = []

    def check(name: str, ok: bool, detail: str) -> bool:
        checks.append(PreviewCheck(name=name, ok=ok, detail=detail))
        return ok

    symbol = (req.symbol or "").upper().strip()
    side = (req.side or "").lower().strip()

    hard_ok = True
    hard_ok &= check("account_configured", account.configured,
                     "account has broker credentials" if account.configured
                     else "account is not configured")
    hard_ok &= check("symbol", bool(symbol), f"symbol={symbol or '(empty)'}")
    hard_ok &= check("side", side in _VALID_SIDES, f"side must be one of {sorted(_VALID_SIDES)}")

    has_qty = req.qty is not None and req.qty > 0
    has_notional = req.notional is not None and req.notional > 0
    hard_ok &= check("quantity", has_qty ^ has_notional,
                     "exactly one of qty (shares) or notional ($) must be positive")

    otype = (req.type or "market").lower().strip()
    hard_ok &= check("order_type", otype in _VALID_TYPES, f"type must be one of {sorted(_VALID_TYPES)}")
    if otype in ("limit", "stop_limit"):
        hard_ok &= check("limit_price", bool(req.limit_price and req.limit_price > 0),
                         "limit_price required for limit/stop_limit")
    if otype in ("stop", "stop_limit"):
        hard_ok &= check("stop_price", bool(req.stop_price and req.stop_price > 0),
                         "stop_price required for stop/stop_limit")

    tif = (req.time_in_force or "day").lower().strip()
    hard_ok &= check("time_in_force", tif in _VALID_TIF, f"tif must be one of {sorted(_VALID_TIF)}")

    fractional = _is_fractional(req.qty) or has_notional

    # Asset tradability / fractionability.
    fractionable: Optional[bool] = None
    tradable = False
    try:
        asset = broker.asset(symbol) if symbol else {}
        tradable = bool(asset.get("tradable"))
        fractionable = bool(asset.get("fractionable"))
        hard_ok &= check("tradable", tradable, f"{symbol} tradable={tradable}")
        if fractional:
            hard_ok &= check("fractionable", bool(fractionable),
                             f"{symbol} fractionable={fractionable} (fractional/notional order)")
            hard_ok &= check("fractional_constraints", otype in ("market", "limit") and tif == "day",
                             "fractional/notional orders must be market|limit with tif=day")
    except SourceUnavailable as exc:
        tradable = False
        hard_ok &= check("tradable", False, f"could not verify asset: {exc}")

    if req.extended_hours:
        hard_ok &= check("extended_hours", otype == "limit" and tif == "day",
                         "extended-hours requires a limit order with tif=day")

    # Price / value estimate (best-effort; never fabricated beyond the stated source).
    est_price: Optional[float] = None
    if otype in ("limit", "stop_limit") and req.limit_price:
        est_price = float(req.limit_price)
    else:
        est_price = broker.latest_trade_price(symbol) if symbol else None
        if est_price is None:
            warnings.append("live price unavailable; estimate omitted (market data stale)")

    est_value: Optional[float] = None
    if has_notional:
        est_value = float(req.notional)
    elif has_qty and est_price is not None:
        est_value = round(float(req.qty) * est_price, 2)

    # Buying power / position availability.
    buying_power: Optional[float] = None
    try:
        acct = broker.account()
        buying_power = float(acct.get("buying_power")) if acct.get("buying_power") else None
    except SourceUnavailable:
        warnings.append("buying power unavailable")

    if side == "buy" and est_value is not None and buying_power is not None:
        hard_ok &= check("buying_power", est_value <= buying_power,
                         f"est_value ${est_value:,.2f} vs buying_power ${buying_power:,.2f}")
    elif side == "sell":
        try:
            positions = {p["symbol"]: p for p in broker.positions()}
            held = abs(float(positions.get(symbol, {}).get("qty", 0.0)))
            if has_qty:
                hard_ok &= check("position_available", req.qty <= held + 1e-9,
                                 f"sell qty {req.qty} vs held {held}")
            else:
                check("position_available", held > 0, f"held {held} (notional sell)")
        except SourceUnavailable:
            warnings.append("position availability unavailable")

    return OrderPreviewResponse(
        account=account.account_id,
        environment=account.environment,
        symbol=symbol,
        side=side,
        tradable=tradable,
        fractionable=fractionable,
        estimated_price=est_price,
        estimated_value=est_value,
        buying_power=buying_power,
        checks=checks,
        acceptable=hard_ok,
        requires_live_confirmation=not account.is_paper,
        warnings=warnings,
    )


class ManualOrderInbox:
    """Append-only, idempotent, account-scoped request inbox (JSONL).

    Written by the gateway, drained by the lease-owning engine. Idempotency is by
    ``idempotency_key`` → stable ``request_id``; a duplicate enqueue is a no-op that
    returns the original id. The engine consumer must likewise treat ``request_id`` as
    an idempotency token so a redelivery never double-submits.
    """

    def __init__(self, account: AccountRuntime) -> None:
        self._account = account
        self._path: Path = account.inbox_path

    @property
    def path(self) -> Path:
        return self._path

    def _request_id(self, idempotency_key: str) -> str:
        digest = hashlib.sha256(
            f"{self._account.account_id}:{idempotency_key}".encode()
        ).hexdigest()
        return f"mo_{digest[:24]}"

    def _existing_ids(self) -> set[str]:
        if not self._path.exists():
            return set()
        ids: set[str] = set()
        try:
            with self._path.open("r", encoding="utf-8") as handle:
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

    def enqueue(self, req: OrderSubmitRequest) -> tuple[str, bool]:
        """Append a request; returns (request_id, newly_enqueued)."""
        request_id = self._request_id(req.idempotency_key)
        if request_id in self._existing_ids():
            return request_id, False
        record = {
            "request_id": request_id,
            "account": self._account.account_id,
            "idempotency_key": req.idempotency_key,
            "enqueued_ns": time.time_ns(),
            "status": "enqueued",
            "order": {
                "symbol": req.symbol.upper().strip(),
                "side": req.side.lower().strip(),
                "qty": req.qty,
                "notional": req.notional,
                "type": req.type.lower().strip(),
                "time_in_force": req.time_in_force.lower().strip(),
                "limit_price": req.limit_price,
                "stop_price": req.stop_price,
                "extended_hours": req.extended_hours,
            },
            "source": "dashboard-order-editor",
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic-ish append with fsync so the engine never reads a torn line.
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return request_id, True

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            with self._path.open("r", encoding="utf-8") as handle:
                lines = handle.readlines()[-limit:]
        except OSError:
            return []
        out: list[dict[str, Any]] = []
        for line in lines:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out
