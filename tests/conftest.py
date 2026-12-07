"""Test-suite isolation fixtures (OCI v2.1 — eliminate test-environment contamination).

Some entrypoints mutate the process environment via direct ``os.environ[...] =``
assignment (not monkeypatch) — notably ``trade.main`` / ``apply_instance_selection``
set ``ALPACA_TRADING_BASE_URL`` and account-scoped paths. Without restoration those
leak into later tests, making gate-less venue construction fail (the live URL
leaks without the live gates) and redirecting ``CENGINE_LAKEHOUSE_ROOT`` so
genuine-data tests see the wrong lakehouse. This autouse fixture snapshots and
restores ``os.environ`` around every test, so no test can contaminate another's
environment regardless of how it mutates it. Monkeypatch-based env changes are
already auto-restored; this additionally catches raw ``os.environ`` writes.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_os_environ():
    snapshot = dict(os.environ)
    try:
        yield
    finally:
        # Restore to the exact pre-test environment (add-backs + removals).
        for key in list(os.environ.keys()):
            if key not in snapshot:
                del os.environ[key]
        for key, value in snapshot.items():
            if os.environ.get(key) != value:
                os.environ[key] = value
