"""PEAO-M8 runtime shadow seam (directive §11).

PEAO integrates into the live decision pipeline in SHADOW mode by default-OFF: it wraps the
existing QuantityPolicy, returns that policy's quantity VERBATIM (zero change to order flow), and
only *records* what the equity-conditioned policy would recommend. A failed shadow computation
must never interrupt trading. Nothing here places or alters an order.
"""

from __future__ import annotations

from cengine.peao.policy import (
    EquityConditionedPolicy, MandatoryConstraints, PolicyCoefficients,
)
from cengine.peao.runtime_shadow import (
    PeaoMode,
    ShadowQuantityPolicy,
    resolve_peao_mode,
)


class _Inner:
    def __init__(self, qty: int) -> None:
        self.qty = qty
        self.calls = 0

    def quantity_for(self, candidate):
        self.calls += 1
        return self.qty


class _Candidate:
    def __init__(self, price: float) -> None:
        self.price = price


def _policy() -> EquityConditionedPolicy:
    return EquityConditionedPolicy("account02", 1, 0, PolicyCoefficients(), MandatoryConstraints())


def _wrap(mode, inner, sink, *, equity=821.0, raising=False):
    def equity_fn():
        if raising:
            raise RuntimeError("boom")
        return equity
    return ShadowQuantityPolicy(
        inner=inner, peao_policy=_policy(), account_id="account02",
        mode=mode, equity_fn=equity_fn,
        typical_price_fn=lambda c: c.price, sink=sink,
    )


def test_off_mode_is_pure_passthrough_and_records_nothing() -> None:
    records = []
    inner = _Inner(7)
    pol = _wrap(PeaoMode.OFF, inner, records.append)
    assert pol.quantity_for(_Candidate(500.0)) == 7
    assert inner.calls == 1
    assert records == []


def test_shadow_mode_returns_inner_quantity_verbatim() -> None:
    records = []
    inner = _Inner(7)
    pol = _wrap(PeaoMode.SHADOW, inner, records.append)
    # The actual engine quantity is UNCHANGED by shadow mode.
    assert pol.quantity_for(_Candidate(500.0)) == 7


def test_shadow_mode_records_peao_recommendation() -> None:
    records = []
    inner = _Inner(7)
    pol = _wrap(PeaoMode.SHADOW, inner, records.append)
    pol.quantity_for(_Candidate(500.0))
    assert len(records) == 1
    rec = records[0]
    assert rec["account_id"] == "account02"
    assert rec["actual_quantity"] == 7
    assert "recommended_fractional" in rec
    assert "resolved_max_position_weight" in rec
    assert rec["recommended_fractional"] is True  # $821 into a $500 name


def test_shadow_failure_never_interrupts_trading() -> None:
    # equity_fn raises -> the shadow calc fails, but the inner quantity is still returned.
    records = []
    inner = _Inner(7)
    pol = _wrap(PeaoMode.SHADOW, inner, records.append, raising=True)
    assert pol.quantity_for(_Candidate(500.0)) == 7  # trading proceeds
    # a best-effort error record may be emitted, but no exception escapes
    assert all("error" in r or "account_id" in r for r in records)


def test_resolve_mode_defaults_off() -> None:
    assert resolve_peao_mode({}, "account02") is PeaoMode.OFF


def test_resolve_mode_shadow_from_env() -> None:
    assert resolve_peao_mode({"CENGINE_PEAO_MODE": "shadow"}, "account02") is PeaoMode.SHADOW


def test_active_is_not_env_selectable_failsafe() -> None:
    # 'active' must never be enabled by an env var — live needs the M7 operator gate.
    assert resolve_peao_mode({"CENGINE_PEAO_MODE": "active"}, "account02") is PeaoMode.OFF


def test_per_account_override() -> None:
    env = {"CENGINE_PEAO_MODE": "off", "CENGINE_PEAO_MODE_ACCOUNT02": "shadow"}
    assert resolve_peao_mode(env, "account02") is PeaoMode.SHADOW
    assert resolve_peao_mode(env, "account01") is PeaoMode.OFF


# ---- trade.py glue (_maybe_wrap_peao_shadow) -------------------------------------------------

class _FakeSnap:
    equity_ticks = 8_210_000  # $821.00 at scale 10000

class _FakeAccount:
    def snapshot(self):
        return _FakeSnap()

class _FakeState:
    account = _FakeAccount()

class _FakeInstance:
    account_id = "account02"


def test_glue_off_mode_returns_same_policy_object(monkeypatch) -> None:
    import trade
    monkeypatch.delenv("CENGINE_PEAO_MODE", raising=False)
    monkeypatch.delenv("CENGINE_PEAO_MODE_ACCOUNT02", raising=False)
    inner = _Inner(3)
    out = trade._maybe_wrap_peao_shadow(inner, _FakeState(), _FakeInstance())
    assert out is inner  # default-OFF: byte-identical, no wrapping


def test_glue_shadow_mode_wraps(monkeypatch) -> None:
    import trade
    from cengine.peao.runtime_shadow import ShadowQuantityPolicy
    monkeypatch.setenv("CENGINE_PEAO_MODE", "shadow")
    inner = _Inner(3)
    out = trade._maybe_wrap_peao_shadow(inner, _FakeState(), _FakeInstance())
    assert isinstance(out, ShadowQuantityPolicy)
    assert out.quantity_for(_Candidate(500.0)) == 3  # engine quantity unchanged
