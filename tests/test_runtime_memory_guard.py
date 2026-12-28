"""Continuous-runtime memory recycle guard.

The off-session research dispatch allocates memory Python does not return to the OS; left
unbounded in the long-lived runtime it grew past the cgroup ceiling and was SIGKILLed by the OOM
killer in a tight restart loop (observed: 229 restarts). The guard bounds RSS with a CLEAN,
checkpoint-flushing exit for systemd to recycle BEFORE the OOM-kill. Disabled when the soft limit
is 0 (default); enabled via CENGINE_RUNTIME_MEM_SOFT_MB.
"""
import asyncio

import cengine.runtime.service as svc_mod
from cengine.runtime.service import ContinuousRuntimeConfig, ContinuousRuntimeService


def _svc(tmp_path, limit_mb):
    cfg = ContinuousRuntimeConfig(
        tick_interval_s=0.001, memory_soft_limit_mb=limit_mb,
        lock_path=str(tmp_path / "t.lock"), checkpoint_path=str(tmp_path / "c.json"))
    return ContinuousRuntimeService(cfg)


def test_should_recycle_when_rss_exceeds_soft_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(svc_mod, "_process_rss_mb", lambda: 9000)
    assert _svc(tmp_path, 8000)._should_recycle() is True


def test_should_not_recycle_below_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(svc_mod, "_process_rss_mb", lambda: 4000)
    assert _svc(tmp_path, 8000)._should_recycle() is False


def test_guard_disabled_when_limit_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(svc_mod, "_process_rss_mb", lambda: 99999)
    assert _svc(tmp_path, 0)._should_recycle() is False


def test_rss_reader_is_nonnegative():
    assert svc_mod._process_rss_mb() >= 0


def test_run_loop_recycles_cleanly_and_reports(tmp_path, monkeypatch):
    # Over the soft limit -> the loop exits on the first tick with recycle=True (so __main__ exits
    # non-zero for a systemd restart) rather than running to max_ticks.
    monkeypatch.setattr(svc_mod, "_process_rss_mb", lambda: 9000)
    svc = _svc(tmp_path, 8000)
    monkeypatch.setattr(svc, "governance_tick", lambda now_ns: {"ok": True})  # skip heavy certs
    monkeypatch.setattr(svc, "dispatch", lambda plan, now_ns: {})             # skip heavy research
    result = asyncio.run(svc.run(max_ticks=10))
    assert result["recycle"] is True
    assert result["ticks"] == 1


def test_run_loop_does_not_recycle_when_healthy(tmp_path, monkeypatch):
    monkeypatch.setattr(svc_mod, "_process_rss_mb", lambda: 1000)
    svc = _svc(tmp_path, 8000)
    monkeypatch.setattr(svc, "governance_tick", lambda now_ns: {"ok": True})
    monkeypatch.setattr(svc, "dispatch", lambda plan, now_ns: {})
    result = asyncio.run(svc.run(max_ticks=3))
    assert result.get("recycle") is False
    assert result["ticks"] == 3
