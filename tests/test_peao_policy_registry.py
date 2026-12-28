"""PEAO-M2 policy registry (directive §5 PolicyRegistry; §7/§11 persist durably & atomically).

Each account maintains an independently-versioned policy; the registry persists them durably
and atomically and must prevent cross-account contamination and survive restart. These tests
use a real temp directory (no mocks) so the durability/isolation contract is exercised for real.
"""

from __future__ import annotations

from cengine.peao.policy import (
    EquityConditionedPolicy,
    MandatoryConstraints,
    PolicyCoefficients,
)
from cengine.peao.policy_registry import PolicyRegistry


def _policy(account_id: str, weight_small: float = 0.20) -> EquityConditionedPolicy:
    return EquityConditionedPolicy(
        account_id=account_id,
        version=0,  # registry assigns the authoritative version
        created_ns=123,
        coefficients=PolicyCoefficients(weight_small=weight_small),
        constraints=MandatoryConstraints(),
    )


def test_register_assigns_incrementing_versions_per_account(tmp_path) -> None:
    reg = PolicyRegistry(root=tmp_path)
    v1 = reg.register(_policy("account01"))
    v2 = reg.register(_policy("account01"))
    assert v1.version == 1
    assert v2.version == 2
    assert reg.active("account01").version == 2
    assert len(reg.history("account01")) == 2


def test_accounts_are_isolated(tmp_path) -> None:
    reg = PolicyRegistry(root=tmp_path)
    reg.register(_policy("account01", weight_small=0.20))
    reg.register(_policy("account01", weight_small=0.18))
    reg.register(_policy("account02", weight_small=0.10))
    # account02 has its own independent version counter and never sees account01's values.
    assert reg.active("account02").version == 1
    assert reg.active("account02").coefficients.weight_small == 0.10
    assert reg.active("account01").version == 2
    assert reg.active("account01").coefficients.weight_small == 0.18


def test_active_is_none_for_unknown_account(tmp_path) -> None:
    reg = PolicyRegistry(root=tmp_path)
    assert reg.active("account02") is None
    assert reg.history("account02") == []


def test_durable_across_restart(tmp_path) -> None:
    reg = PolicyRegistry(root=tmp_path)
    reg.register(_policy("account01", weight_small=0.17))
    reg.register(_policy("account02", weight_small=0.09))
    # A fresh registry over the same root recovers prior state exactly.
    reg2 = PolicyRegistry(root=tmp_path)
    assert reg2.active("account01").version == 1
    assert reg2.active("account01").coefficients.weight_small == 0.17
    assert reg2.active("account02").coefficients.weight_small == 0.09
    # Version counter continues, not resets.
    v2 = reg2.register(_policy("account01"))
    assert v2.version == 2


def test_register_leaves_no_partial_temp_files(tmp_path) -> None:
    reg = PolicyRegistry(root=tmp_path)
    reg.register(_policy("account01"))
    leftovers = list(tmp_path.rglob("*.tmp")) + list(tmp_path.rglob("*.tmp.*"))
    assert leftovers == []


def test_round_trip_preserves_policy_fields(tmp_path) -> None:
    reg = PolicyRegistry(root=tmp_path)
    original = _policy("account01", weight_small=0.19)
    reg.register(original)
    recovered = reg.active("account01")
    assert recovered.account_id == "account01"
    assert recovered.created_ns == 123
    assert recovered.coefficients.weight_small == 0.19
    assert recovered.constraints.max_position_weight == 0.20
    # Resolves identically to a freshly-constructed policy with the same version.
    assert recovered.resolve(821.0) == original.__class__(
        account_id="account01", version=1, created_ns=123,
        coefficients=PolicyCoefficients(weight_small=0.19),
        constraints=MandatoryConstraints(),
    ).resolve(821.0)
