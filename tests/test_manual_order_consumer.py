"""Engine-side consumer for dashboard manual-order requests.

The opsgateway writes idempotent requests to an account-scoped inbox JSONL; the
lease-owning engine drains them through its EXISTING order pipeline (injected here as
``submit``). These tests pin the drain/dedup/account-scope/live-gate contract with a
fake ``submit`` — they NEVER touch a broker and NEVER place a live order.
"""

from __future__ import annotations

import json

import pytest

from manual_order_consumer import ManualOrderConsumer, ManualOrderRequest


def _write_inbox(path, *records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def _req(request_id="mo_abc", account="account01", symbol="SPY", side="buy", qty=2,
         notional=None, otype="market", tif="day", limit=None, stop=None, ext=False):
    return {
        "request_id": request_id, "account": account, "status": "enqueued",
        "order": {"symbol": symbol, "side": side, "qty": qty, "notional": notional,
                  "type": otype, "time_in_force": tif, "limit_price": limit,
                  "stop_price": stop, "extended_hours": ext},
    }


def _consumer(tmp_path, submit, account_id="account01", is_paper=True, allow_live=False):
    return ManualOrderConsumer(
        inbox_path=tmp_path / "manual_order_inbox.jsonl",
        account_id=account_id, submit=submit, is_paper=is_paper, allow_live=allow_live,
    )


def test_drains_enqueued_request_and_routes(tmp_path):
    _write_inbox(tmp_path / "manual_order_inbox.jsonl", _req())
    calls: list[ManualOrderRequest] = []
    consumer = _consumer(tmp_path, lambda r: calls.append(r) or {"client_order_id": "c1"})

    outcomes = consumer.drain()

    assert len(calls) == 1
    assert calls[0].symbol == "SPY" and calls[0].side == "buy" and calls[0].qty == 2
    assert calls[0].order_type == "market" and calls[0].request_id == "mo_abc"
    assert len(outcomes) == 1 and outcomes[0].status == "routed"
    assert consumer.outbox_path.exists()


def test_idempotent_does_not_reroute_processed(tmp_path):
    _write_inbox(tmp_path / "manual_order_inbox.jsonl", _req())
    calls = []
    consumer = _consumer(tmp_path, lambda r: calls.append(r) or {})
    consumer.drain()
    consumer.drain()  # second pass must not re-route
    assert len(calls) == 1


def test_idempotent_across_fresh_consumer_instances(tmp_path):
    # Durability: a NEW consumer (engine restart) must not reprocess from the outbox.
    _write_inbox(tmp_path / "manual_order_inbox.jsonl", _req())
    calls = []
    _consumer(tmp_path, lambda r: calls.append(r)).drain()
    _consumer(tmp_path, lambda r: calls.append(r)).drain()
    assert len(calls) == 1


def test_skips_requests_for_a_different_account(tmp_path):
    _write_inbox(tmp_path / "manual_order_inbox.jsonl", _req(account="account02"))
    calls = []
    consumer = _consumer(tmp_path, lambda r: calls.append(r), account_id="account01")
    outcomes = consumer.drain()
    assert calls == []
    assert outcomes == []  # not ours → not recorded, not routed


def test_live_account_refused_without_authorization(tmp_path):
    _write_inbox(tmp_path / "manual_order_inbox.jsonl", _req())
    calls = []
    consumer = _consumer(tmp_path, lambda r: calls.append(r), is_paper=False, allow_live=False)
    outcomes = consumer.drain()
    assert calls == []  # submit never called for an unauthorized live order
    assert len(outcomes) == 1 and outcomes[0].status == "rejected"
    assert "live" in outcomes[0].detail.lower()
    # and it is recorded so it is never retried
    calls2 = []
    _consumer(tmp_path, lambda r: calls2.append(r), is_paper=False, allow_live=False).drain()
    assert calls2 == []


def test_live_account_allowed_with_authorization(tmp_path):
    _write_inbox(tmp_path / "manual_order_inbox.jsonl", _req())
    calls = []
    consumer = _consumer(tmp_path, lambda r: calls.append(r) or {}, is_paper=False, allow_live=True)
    consumer.drain()
    assert len(calls) == 1


def test_submit_error_recorded_and_not_retried(tmp_path):
    _write_inbox(tmp_path / "manual_order_inbox.jsonl", _req())

    def boom(_r):
        raise RuntimeError("risk rejected")

    consumer = _consumer(tmp_path, boom)
    outcomes = consumer.drain()
    assert len(outcomes) == 1 and outcomes[0].status == "error"
    assert "risk rejected" in outcomes[0].detail
    # not retried
    calls2 = []
    _consumer(tmp_path, lambda r: calls2.append(r)).drain()
    assert calls2 == []


def test_malformed_record_skipped_without_crashing(tmp_path):
    inbox = tmp_path / "manual_order_inbox.jsonl"
    inbox.write_text('{"not":"a valid request"}\n' + json.dumps(_req()) + "\n")
    calls = []
    consumer = _consumer(tmp_path, lambda r: calls.append(r) or {})
    outcomes = consumer.drain()
    assert len(calls) == 1  # the one valid request still processed
    assert any(o.status == "routed" for o in outcomes)


def test_missing_inbox_is_a_noop(tmp_path):
    calls = []
    consumer = _consumer(tmp_path, lambda r: calls.append(r))
    assert consumer.drain() == []
    assert calls == []
