"""Alpaca Trading API adapter with paper trading as the enforced default."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from cengine.portfolio import (
    AccountSnapshot,
    AccountState,
    BrokerOrder,
    BrokerPosition,
    PositionBook,
)
from market_data.alpaca_stream import DEFAULT_PRICE_SCALE as PRICE_SCALE
from order_manager import ExecutionAck, ExecutionUpdate, OrderIntent, OrderStatus, Side, TimeInForce
from cengine.quantity import QUANTITY_SCALE, Quantity

_LOGGER = logging.getLogger("cengine.execution")

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"


class ExecutionConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    """Verified brokerage account identity from a read-only ``GET /v2/account`` (M10 §1).

    ``account_number`` is the stable brokerage identifier used to (a) pin an
    instance to its expected account and assert the two instances resolve to
    DISTINCT accounts, and (b) key runtime ownership independently of the API key.
    It is a non-secret account identifier (not a credential).
    """

    account_number: str
    status: str = ""
    trading_blocked: bool = False
    account_blocked: bool = False


def trading_base_url() -> str:
    url = os.environ.get("ALPACA_TRADING_BASE_URL", PAPER_URL).rstrip("/")
    _validate_base_url(url)
    return url


def _validate_base_url(url: str) -> None:
    if url == LIVE_URL:
        gates = (
            os.environ.get("CENGINE_ENABLE_LIVE") == "YES_I_ACCEPT_LIVE_TRADING_RISK",
            os.environ.get("CENGINE_LIVE_CONFIRMATION") == "LIVE_ORDERS_MAY_LOSE_MONEY",
            os.environ.get("CENGINE_LIVE_RECONCILIATION_CERTIFIED")
            == "PAPER_REPLAY_AND_BROKER_STATE_AGREE",
        )
        if not all(gates):
            raise ExecutionConfigurationError(
                "live endpoint blocked; all three explicit live-trading gates are required"
            )
    elif url != PAPER_URL:
        raise ExecutionConfigurationError(
            "trading endpoint must be the Alpaca paper URL or explicitly gated live URL"
        )


def _validate_base_url_readonly(url: str) -> None:
    """Endpoint check for a READ-ONLY venue (account/positions/orders GET only).

    Read-only inspection submits no order, so it does NOT require the three
    live-execution gates — it only requires a genuine Alpaca endpoint. This lets
    an operator inspect a LIVE account before authorizing live execution without
    first arming the execution gates (OCI deployment defect 3). The read-only
    venue still refuses every order-mutating method.
    """
    if url not in (PAPER_URL, LIVE_URL):
        raise ExecutionConfigurationError(
            "trading endpoint must be the Alpaca paper or live URL"
        )


class AlpacaExecutionVenue:
    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        base_url: Optional[str] = None,
        on_update: Optional[Callable[[ExecutionUpdate], Awaitable[None]]] = None,
        account_state: Optional[AccountState] = None,
        position_book: Optional[PositionBook] = None,
        read_only: bool = False,
    ) -> None:
        self.api_key = api_key or os.environ.get("ALPACA_API_KEY", "")
        self.secret_key = secret_key or os.environ.get("ALPACA_SECRET_KEY", "")
        # NOTE: a read-only venue sets base_url explicitly (never falls back to the
        # gate-enforcing trading_base_url()) so live inspection needs no live gates.
        self.base_url = (base_url or ("" if read_only else trading_base_url())).rstrip("/")
        self.read_only = bool(read_only)
        if self.read_only:
            if not self.base_url:
                self.base_url = PAPER_URL
            _validate_base_url_readonly(self.base_url)
        else:
            _validate_base_url(self.base_url)
        if not self.api_key or not self.secret_key:
            raise ExecutionConfigurationError("Alpaca credentials are required")
        self.on_update = on_update
        self.account_state = account_state
        self.position_book = position_book
        # M10 §1: the verified brokerage account number, captured on the first
        # account sync / identity fetch. None until then. Non-secret identifier.
        self.account_number: Optional[str] = None
        self._sequence = 0
        self._reported_fill_nanos: dict[str, int] = {}
        self._reported_fill_notional_ticks: dict[str, int] = {}

    async def fetch_account_identity(self) -> AccountIdentity:
        """Read-only ``GET /v2/account`` → verified :class:`AccountIdentity` (M10 §1).

        Used at startup to pin the instance to its expected account and to key
        runtime ownership on the brokerage account number. Makes no mutation and
        submits no order.
        """
        data = await self._request("GET", "/v2/account")
        account_number = str(data.get("account_number", "") or "")
        if account_number:
            self.account_number = account_number
        return AccountIdentity(
            account_number=account_number,
            status=str(data.get("status", "") or ""),
            trading_blocked=bool(data.get("trading_blocked", False)),
            account_blocked=bool(data.get("account_blocked", False)),
        )

    async def sync_account(self) -> AccountSnapshot:
        data = await self._request("GET", "/v2/account")
        # M10 §1: capture the verified brokerage account number (non-secret) for
        # identity pinning and ownership keying.
        _acct_no = str(data.get("account_number", "") or "")
        if _acct_no:
            self.account_number = _acct_no
        equity_ticks = self._price_to_ticks(data["equity"])
        # Intraday P/L = current equity - prior-session close ("last_equity").
        # Both come straight from the broker API; 0 if last_equity is absent.
        last_equity = data.get("last_equity")
        intraday_pnl_ticks = (
            equity_ticks - self._price_to_ticks(last_equity)
            if last_equity not in (None, "")
            else 0
        )
        snapshot = AccountSnapshot(
            cash_ticks=self._price_to_ticks(data["cash"]),
            buying_power_ticks=self._price_to_ticks(data["buying_power"]),
            equity_ticks=equity_ticks,
            realized_pnl_ticks=0,
            updated_ns=time.time_ns(),
            intraday_pnl_ticks=intraday_pnl_ticks,
        )
        if self.account_state is not None:
            self.account_state.replace_from_broker(snapshot)
        return snapshot

    async def startup_reconcile(
        self,
    ) -> tuple[AccountSnapshot, tuple[BrokerPosition, ...], tuple[BrokerOrder, ...]]:
        account, raw_positions, raw_orders = await asyncio.gather(
            self.sync_account(),
            self._request("GET", "/v2/positions"),
            self._request("GET", "/v2/orders?status=open&nested=false&limit=500"),
        )
        positions = tuple(self._broker_position(item) for item in raw_positions)
        orders = tuple(self._broker_order(item) for item in raw_orders)
        if self.position_book is not None:
            self.position_book.replace_from_broker(positions, orders, time.time_ns())
            # Reconcile TO the broker: adopt any broker-reported open order the engine does not yet
            # track (e.g. one it placed before a restart). Without this, a periodic reconcile
            # fail-closed on 'unowned broker open orders' and crash-looped the engine. Adopted
            # orders are surfaced at WARNING so genuinely-external orders stay visible.
            adopted = self.position_book.adopt_broker_orders()
            if adopted:
                _LOGGER.warning(
                    "startup reconcile adopted %d untracked broker open order(s): %s",
                    len(adopted), adopted)
            self.position_book.assert_consistent()
        return account, positions, orders

    def _require_writable(self, op: str) -> None:
        if self.read_only:
            raise ExecutionConfigurationError(
                f"venue is read-only; {op} is disabled (inspection-only instance)"
            )

    async def submit(self, intent: OrderIntent) -> ExecutionAck:
        self._require_writable("order submission")
        if intent.fractional_quantity is not None:
            # Alpaca accepts a decimal `qty` up to 9 dp (exactly the Quantity scale); fractional
            # orders MUST be time_in_force=day. The exact fractional size is authoritative.
            if intent.time_in_force is not TimeInForce.DAY:
                raise ValueError("fractional orders require time_in_force=day")
            qty_str = intent.fractional_quantity.to_string()
        else:
            qty_str = str(intent.quantity)
        payload: dict[str, Any] = {
            "symbol": intent.symbol,
            "qty": qty_str,
            "side": intent.side.value,
            "type": intent.order_type.value,
            "time_in_force": intent.time_in_force.value,
            "client_order_id": intent.client_order_id,
        }
        if intent.limit_price_ticks is not None:
            payload["limit_price"] = self._ticks_to_price(intent.limit_price_ticks)
        if intent.stop_price_ticks is not None:
            payload["stop_price"] = self._ticks_to_price(intent.stop_price_ticks)
        data = await self._request("POST", "/v2/orders", payload)
        return ExecutionAck(intent.client_order_id, str(data["id"]), time.time_ns())

    async def cancel(self, *, client_order_id: str, venue_order_id: str) -> None:
        self._require_writable("order cancellation")
        await self._request("DELETE", f"/v2/orders/{venue_order_id}")

    async def replace(
        self,
        venue_order_id: str,
        *,
        quantity: Optional[int] = None,
        limit_price_ticks: Optional[int] = None,
        stop_price_ticks: Optional[int] = None,
    ) -> dict[str, Any]:
        self._require_writable("order replacement")
        payload: dict[str, Any] = {}
        if quantity is not None:
            if quantity <= 0:
                raise ValueError("quantity must be positive")
            payload["qty"] = str(quantity)
        if limit_price_ticks is not None:
            payload["limit_price"] = self._ticks_to_price(limit_price_ticks)
        if stop_price_ticks is not None:
            payload["stop_price"] = self._ticks_to_price(stop_price_ticks)
        if not payload:
            raise ValueError("replacement fields are required")
        return await self._request("PATCH", f"/v2/orders/{venue_order_id}", payload)

    async def status(self, venue_order_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/v2/orders/{venue_order_id}")

    async def reconcile_status(self, venue_order_id: str) -> ExecutionUpdate:
        data = await self.status(venue_order_id)
        self._sequence += 1
        status_map = {
            "new": OrderStatus.SUBMITTED,
            "accepted": OrderStatus.SUBMITTED,
            "partially_filled": OrderStatus.PARTIALLY_FILLED,
            "filled": OrderStatus.FILLED,
            "canceled": OrderStatus.CANCELED,
            "expired": OrderStatus.EXPIRED,
            "rejected": OrderStatus.REJECTED,
        }
        raw = str(data["status"])
        if raw not in status_map:
            raise RuntimeError(f"unsupported Alpaca order status {raw!r}")
        # Parse the broker's cumulative fill EXACTLY (Alpaca reports up to 9 dp) and track it
        # in nano-units — no silently-truncated shares. The whole-share fields are the
        # toward-zero floor, which equals the exact value for an integer fill (so the
        # whole-share path is byte-identical); a fractional fill additionally carries exact
        # nanos. M11.4.
        filled_q = Quantity.parse(str(data.get("filled_qty") or "0"))
        cumulative_nanos = filled_q.units
        previous_nanos = self._reported_fill_nanos.get(venue_order_id, 0)
        if cumulative_nanos < previous_nanos:
            raise RuntimeError("broker cumulative fill moved backwards")
        delta_nanos = cumulative_nanos - previous_nanos
        cumulative_whole = filled_q.whole_shares_toward_zero()
        previous_whole = Quantity.from_units(previous_nanos).whole_shares_toward_zero()
        fill_delta_whole = cumulative_whole - previous_whole
        fractional_fill = not filled_q.is_integral

        price = data.get("filled_avg_price")
        price_ticks = self._price_to_ticks(price) if price else None
        cumulative_notional = (
            filled_q.notional_ticks(price_ticks) if price_ticks and cumulative_nanos else 0
        )
        previous_notional = self._reported_fill_notional_ticks.get(venue_order_id, 0)
        # Per-unit price of the delta in ticks: delta_notional / delta_shares via exact
        # integer math (delta_nanos = delta_shares * QUANTITY_SCALE). For an integer fill this
        # reduces exactly to the previous `delta_notional // fill_delta`.
        delta_price = (
            (cumulative_notional - previous_notional) * QUANTITY_SCALE // delta_nanos
            if delta_nanos else None
        )
        update = ExecutionUpdate(
            client_order_id=str(data["client_order_id"]),
            venue_order_id=str(data["id"]),
            status=status_map[raw],
            event_ns=time.time_ns(),
            cumulative_filled_quantity=cumulative_whole,
            last_fill_quantity=fill_delta_whole,
            last_fill_price_ticks=delta_price,
            reason=str(data.get("rejected_at") or ""),
            venue_sequence=self._sequence,
            cumulative_filled_nanos=cumulative_nanos if fractional_fill else None,
            last_fill_nanos=delta_nanos if fractional_fill else None,
        )
        self._reported_fill_nanos[venue_order_id] = cumulative_nanos
        self._reported_fill_notional_ticks[venue_order_id] = cumulative_notional
        if self.on_update is not None:
            await self.on_update(update)
        return update

    @staticmethod
    def _broker_position(item: dict[str, Any]) -> BrokerPosition:
        """Map one Alpaca ``/v2/positions`` entry to a BrokerPosition, preserving the EXACT
        fractional size. Alpaca reports ``qty`` as a decimal string (e.g. "2.5"); parsing it through
        Quantity captures the exact nano-units while the int ``quantity`` stays the toward-zero whole
        share (byte-identical for whole-share positions)."""
        qty = Quantity.parse(str(item["qty"]))
        return BrokerPosition(
            symbol=str(item["symbol"]).upper(),
            quantity=qty.whole_shares_toward_zero(),
            average_entry_price_ticks=AlpacaExecutionVenue._price_to_ticks(item["avg_entry_price"]),
            quantity_nanos=qty.units,
        )

    @staticmethod
    def _broker_order(data: dict[str, Any]) -> BrokerOrder:
        return BrokerOrder(
            client_order_id=str(data["client_order_id"]),
            venue_order_id=str(data["id"]),
            symbol=str(data["symbol"]).upper(),
            side=Side(str(data["side"])),
            quantity=int(float(data["qty"])),
            filled_quantity=int(float(data.get("filled_qty") or 0)),
            status=str(data["status"]),
        )

    @staticmethod
    def _ticks_to_price(ticks: int) -> str:
        # Internal ticks use the market-data scale (DEFAULT_PRICE_SCALE = 10_000,
        # $0.0001/tick), consistent with QuoteEvent ticks + the native RiskEngine.
        # Formatted to penny precision (Alpaca's increment for >= $1 equities).
        if ticks <= 0:
            raise ValueError("price ticks must be positive")
        return f"{ticks / PRICE_SCALE:.2f}"

    @staticmethod
    def _price_to_ticks(price: Any) -> int:
        from decimal import ROUND_HALF_UP, Decimal

        return int((Decimal(str(price)) * PRICE_SCALE).to_integral_value(
            rounding=ROUND_HALF_UP))

    async def _request(
        self, method: str, path: str, payload: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        def call() -> dict[str, Any]:
            body = None if payload is None else json.dumps(payload).encode()
            req = urllib.request.Request(
                self.base_url + path,
                data=body,
                method=method,
                headers={
                    "APCA-API-KEY-ID": self.api_key,
                    "APCA-API-SECRET-KEY": self.secret_key,
                    "Content-Type": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as response:
                    raw = response.read()
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                raise RuntimeError(f"Alpaca {method} {path} failed: {exc.code} {detail}") from exc
            return {} if not raw else json.loads(raw)

        return await asyncio.to_thread(call)
