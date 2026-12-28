"""PF2 — persistent position lifecycle state machine.

A deterministic, replay-able, RECOMMENDATION-ONLY annotation layer over :class:`PositionLedger`. It
submits no orders and never touches the native RiskEngine. It classifies where a position is in the
profit-funded lifecycle (tester → confirm → scale → harvest → pullback → reload → recover → reduce →
close) so later milestones (sizing, harvesting, reloading, RL) can condition on a stable state.

Design decision: an EXECUTED fill is reality and always updates the state (a fill can never be an
"illegal transition"; the ledger alone guards economic validity). Only discretionary CONTROL SIGNALS
(evidence/risk driven) are checked against the legal-transition rules. Independent risk directives
(``invalidate``, ``mandatory_exit``) win from any active state, like the exit-side state machine.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, fields

from .events import (
    Dividend,
    Fill,
    LifecycleSignal,
    ResolveQuarantine,
    Split,
    UnsupportedCorporateAction,
)
from .ledger import PositionLedger


class LifecycleState(enum.Enum):
    CANDIDATE = "candidate"
    TESTER = "tester"
    CONFIRMING = "confirming"
    SCALING = "scaling"
    CORE_HOLDING = "core_holding"
    PROFIT_HARVESTING = "profit_harvesting"
    PULLBACK_MONITORING = "pullback_monitoring"
    RELOADING = "reloading"
    CAPITAL_RECOVERED = "capital_recovered"
    REDUCING = "reducing"
    LIQUIDATING = "liquidating"
    CLOSED = "closed"
    INVALIDATED = "invalidated"


_S = LifecycleState

# Discretionary signal → the set of states it is legal from. invalidate/mandatory_exit are handled
# separately (legal from ANY active state).
_SIGNAL_LEGAL_FROM: dict[str, set[LifecycleState]] = {
    "confirm": {_S.TESTER},
    "core": {_S.TESTER, _S.CONFIRMING, _S.SCALING, _S.PROFIT_HARVESTING, _S.PULLBACK_MONITORING,
             _S.RELOADING, _S.REDUCING, _S.CAPITAL_RECOVERED},
    "pullback": {_S.CORE_HOLDING, _S.PROFIT_HARVESTING, _S.CAPITAL_RECOVERED},
    "reload_arm": {_S.PULLBACK_MONITORING},
}
_SIGNAL_TARGET: dict[str, LifecycleState] = {
    "confirm": _S.CONFIRMING,
    "core": _S.CORE_HOLDING,
    "pullback": _S.PULLBACK_MONITORING,
    "invalidate": _S.INVALIDATED,
    "mandatory_exit": _S.LIQUIDATING,
}

_TERMINAL = {_S.CLOSED}


@dataclass(frozen=True, slots=True)
class Transition:
    from_state: LifecycleState
    to_state: LifecycleState
    reason: str
    sequence: int


class PositionLifecycle:
    """Position lifecycle state machine wrapping a :class:`PositionLedger`."""

    def __init__(self, symbol: str, *, adjusted_data: bool = False) -> None:
        self.symbol = symbol
        self.ledger = PositionLedger(symbol, adjusted_data=adjusted_data)
        self._state = LifecycleState.CANDIDATE
        self._reload_armed = False
        self.history: list[Transition] = []
        self._applied: dict[str, tuple] = {}
        self._last_sequence: int | None = None

    @classmethod
    def from_events(
        cls, symbol: str, events, *, adjusted_data: bool = False
    ) -> "PositionLifecycle":
        lc = cls(symbol, adjusted_data=adjusted_data)
        for ev in events:
            lc.apply(ev)
        return lc

    @property
    def state(self) -> LifecycleState:
        return self._state

    @property
    def capital_recovered(self) -> bool:
        """Derived: net sale proceeds have recovered the full outlay while exposure remains. A
        recovered position is NOT risk-free — remaining exposure stays subject to risk limits."""
        led = self.ledger
        return (led.remaining_quantity.units > 0
                and led.total_net_sale_proceeds_ticks >= led.total_purchase_expenditure_ticks
                and led.total_purchase_expenditure_ticks > 0)

    # ------------------------------------------------------------------ fold
    def apply(self, event) -> None:
        fingerprint = self._fingerprint(event)
        prior = self._applied.get(event.event_id)
        if prior is not None:
            if prior == fingerprint:
                return  # idempotent no-op
            raise ValueError(f"event_id {event.event_id!r} reapplied with different content")
        if self._last_sequence is not None and event.sequence <= self._last_sequence:
            raise ValueError(f"event sequence {event.sequence} <= last {self._last_sequence}")

        if isinstance(event, Fill):
            self.ledger.apply(event)
            self._on_fill(event)
        elif isinstance(event, LifecycleSignal):
            self._on_signal(event)
        elif isinstance(event, (Split, Dividend, UnsupportedCorporateAction, ResolveQuarantine)):
            self.ledger.apply(event)
            if self.ledger.is_closed and self._state not in _TERMINAL:
                self._transition(LifecycleState.CLOSED, "closed_by_corp_action", event.sequence)
        else:
            raise TypeError(f"unsupported event type {type(event).__name__}")

        self._applied[event.event_id] = fingerprint
        self._last_sequence = event.sequence

    @staticmethod
    def _fingerprint(event) -> tuple:
        content = {f.name: getattr(event, f.name) for f in fields(event)}
        return (type(event).__name__, tuple(sorted(content.items())))

    # --------------------------------------------------------- fill effects
    def _on_fill(self, fill: Fill) -> None:
        if self.ledger.is_closed:
            self._transition(LifecycleState.CLOSED, "full_liquidation", fill.sequence)
            self._reload_armed = False
            return
        if fill.side == "buy":
            if self._state is LifecycleState.CANDIDATE:
                self._transition(LifecycleState.TESTER, "entry_fill", fill.sequence)
            elif self._reload_armed:
                self._transition(LifecycleState.RELOADING, "reload_fill", fill.sequence)
                self._reload_armed = False
            else:
                self._transition(LifecycleState.SCALING, "add_fill", fill.sequence)
        else:  # partial sell
            avg = self.ledger.ordinary_average_cost_ticks
            profitable = avg is not None and fill.price_ticks > avg
            target = LifecycleState.PROFIT_HARVESTING if profitable else LifecycleState.REDUCING
            reason = "harvest_fill" if profitable else "reduce_fill"
            self._transition(target, reason, fill.sequence)

    # ------------------------------------------------------ signal effects
    def _on_signal(self, sig: LifecycleSignal) -> None:
        if self._state in _TERMINAL:
            raise IllegalTransition(f"signal {sig.signal!r} on terminal state {self._state.value}")

        if sig.signal in ("invalidate", "mandatory_exit"):
            self._transition(_SIGNAL_TARGET[sig.signal], sig.reason or sig.signal, sig.sequence)
            return

        legal_from = _SIGNAL_LEGAL_FROM[sig.signal]
        if self._state not in legal_from:
            raise IllegalTransition(
                f"signal {sig.signal!r} illegal from {self._state.value}")

        if sig.signal == "reload_arm":
            self._reload_armed = True
            self.history.append(Transition(self._state, self._state, sig.reason or "reload_arm",
                                            sig.sequence))
            return
        self._transition(_SIGNAL_TARGET[sig.signal], sig.reason or sig.signal, sig.sequence)

    def _transition(self, to_state: LifecycleState, reason: str, sequence: int) -> None:
        self.history.append(Transition(self._state, to_state, reason, sequence))
        self._state = to_state


class IllegalTransition(Exception):
    """A discretionary control signal was not legal from the current lifecycle state."""
