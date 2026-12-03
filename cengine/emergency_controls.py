"""Per-account emergency execution controls (G18 / convergence §13).

Independent, account-scoped kill controls: suspend new entries and/or disable execution for
ONE account without affecting another. Because the two instances run as separate processes
each owns its own EmergencyControls, so disabling account02 can never disable account01.

Critically, these controls gate only ELECTIVE new exposure: they expose an eligibility check
that blocks entries but NEVER gates risk-reducing closes, and the independent protective-exit
path (which bypasses the router entirely) is unaffected — emergency disablement reduces risk,
it never strips existing protective orders. The native C++ RiskEngine remains the mandatory
final authority regardless.
"""

from __future__ import annotations

from dataclasses import dataclass

# Exit sides are never gated (consistent with execution_eligibility._EXIT_SIDE_VALUES).
_EXIT_SIDE_VALUES = frozenset({"exit_long", "exit_short"})


def _side_value(side: object) -> str:
    return str(getattr(side, "value", side))


@dataclass(slots=True)
class EmergencyControls:
    """Account-scoped emergency controls (mutable runtime switches)."""

    account_id: str
    _new_entries_allowed: bool = True
    _execution_disabled: bool = False

    @property
    def new_entries_allowed(self) -> bool:
        return self._new_entries_allowed and not self._execution_disabled

    @property
    def execution_disabled(self) -> bool:
        return self._execution_disabled

    def suspend_new_entries(self, reason: str = "") -> None:
        self._new_entries_allowed = False

    def resume_new_entries(self) -> None:
        self._new_entries_allowed = True

    def disable_execution(self, reason: str = "") -> None:
        """Block all new elective exposure (protective exits + reconciliation continue)."""
        self._execution_disabled = True

    def enable_execution(self) -> None:
        self._execution_disabled = False

    def status(self) -> dict:
        return {
            "account_id": self.account_id,
            "new_entries_allowed": self.new_entries_allowed,
            "execution_disabled": self._execution_disabled,
        }

    def eligibility_check(self):
        """An execution-eligibility check: blocks elective entries when disabled/suspended.

        Risk-reducing closes always pass (never gated), so protective risk reduction is
        never blocked by an emergency control.
        """
        def check(symbol: str, side: object, now_ns: int) -> str:
            if _side_value(side) in _EXIT_SIDE_VALUES:
                return ""  # exits never gated
            if self._execution_disabled:
                return "execution_disabled"
            if not self._new_entries_allowed:
                return "new_entries_suspended"
            return ""

        return check
