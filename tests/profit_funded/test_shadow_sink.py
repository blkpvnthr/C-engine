"""§3 — production PositionLedger shadow seam: default-off, provenance-honest, account-isolated."""
from __future__ import annotations

from types import SimpleNamespace

from cengine.profit_funded import MONEY_SCALE
from cengine.profit_funded import shadow_sink as ss
from cengine.quantity import Quantity


def _t(d):
    return int(round(d * MONEY_SCALE))


def _fresh():
    reg = ss.ShadowLedgerRegistry()
    return reg


def test_default_off_is_noop(monkeypatch):
    monkeypatch.delenv("CENGINE_PF_SHADOW_LEDGER", raising=False)
    ss.REGISTRY.clear()
    order = SimpleNamespace(symbol="AAPL", side=SimpleNamespace(value="buy"))
    acc = SimpleNamespace(client_order_id="o1", incremental_quantity=10, fill_price_ticks=_t(10),
                          event_ns=1)
    ss.record_shadow_fill("account01", order, acc)
    assert ss.REGISTRY.ledger("account01", "AAPL") is None  # nothing recorded while disabled


def test_enabled_records_fills(monkeypatch):
    monkeypatch.setenv("CENGINE_PF_SHADOW_LEDGER", "1")
    ss.REGISTRY.clear()
    order = SimpleNamespace(symbol="AAPL", side=SimpleNamespace(value="buy"))
    for i, (q, px) in enumerate([(6, 10.0), (4, 20.0)]):  # two partial fills -> weighted avg
        ss.record_shadow_fill("account01", order,
                              SimpleNamespace(client_order_id="o1", incremental_quantity=q,
                                              fill_price_ticks=_t(px), event_ns=i + 1))
    led = ss.REGISTRY.ledger("account01", "AAPL")
    assert led.remaining_quantity == Quantity.from_shares(10)
    assert led.remaining_cost_basis_ticks == _t(6 * 10 + 4 * 20)  # $140


def test_idempotent_on_event_id():
    reg = _fresh()
    for _ in range(3):
        reg.record("a", "AAPL", "buy", 10, _t(10), event_id="same")
    assert reg.ledger("a", "AAPL").remaining_quantity == Quantity.from_shares(10)


def test_campaign_close_then_reset_no_carryover():
    reg = _fresh()
    reg.record("a", "AAPL", "buy", 10, _t(10), event_id="b1")
    reg.record("a", "AAPL", "sell", 10, _t(12), event_id="s1")   # closes campaign
    reg.record("a", "AAPL", "buy", 5, _t(11), event_id="b2")     # fresh campaign
    led = reg.ledger("a", "AAPL")
    assert led.remaining_quantity == Quantity.from_shares(5)
    assert led.cumulative_net_realized_ticks == 0   # no carryover into the new campaign


def test_account_isolation():
    reg = _fresh()
    reg.record("account01", "AAPL", "buy", 10, _t(10), event_id="x1")
    reg.record("account02", "AAPL", "buy", 3, _t(10), event_id="y1")
    assert reg.ledger("account01", "AAPL").remaining_quantity == Quantity.from_shares(10)
    assert reg.ledger("account02", "AAPL").remaining_quantity == Quantity.from_shares(3)


def test_provenance_incomplete_for_preexisting_position():
    reg = _fresh()
    # first observed fill for a flat symbol is a SELL -> pre-existing holding, no honest avg
    reg.record("a", "AAPL", "sell", 5, _t(50), event_id="s0")
    assert reg.provenance_incomplete("a", "AAPL")
    led = reg.ledger("a", "AAPL")
    assert led is None or led.remaining_quantity.units == 0   # not fabricated
