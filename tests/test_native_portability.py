"""Linux ARM64 / Metal-disabled portability regression (Workstream C).

Guards the invariant that the native ``_cengine_native`` extension exports the
FULL CPU opportunity-discovery contract on EVERY platform — with or without the
Apple Metal runtime — and that certification is backend-aware: a CPU-only build
(Linux ARM64, or macOS built with ``-DCENGINE_COMPILE_METAL=OFF``) certifies its
CPU substrate and reports the GPU checks NOT_APPLICABLE, never falsely CERTIFIED
and never failing merely because a GPU is absent.

These tests adapt to whichever backend the loaded module was built with, so the
same file is meaningful on the OCI Linux ARM64 CPU-only build and on the macOS
Metal build. The backend-aware certification cases use an injected fake module,
so they exercise the CPU-only code path even on a Metal host.
"""

from __future__ import annotations

import sys
import types

import pytest

import _cengine_native as native
from cengine.certification.contracts import CertificationVerdict
from cengine.certification.native_cert import (
    _OPTIONAL_NATIVE_METAL,
    _REQUIRED_NATIVE_CPU,
    _certify_gpu_cpu_parity,
    _certify_metal_runtime,
    _certify_native_module,
)

# The platform-independent CPU discovery contract that MUST exist everywhere.
_CPU_CONTRACT = (
    "screen_market_cpu", "technical_features_cpu", "market_breadth_cpu",
    "compact_entry_candidates_cpu", "rank_scores_cpu",
    "ScreeningInput", "ScreeningOutput", "TechFeatures", "BreadthCounters",
    "RankInput", "RankParams", "RankOutput",
    "SCREEN_ENTRY_QUALIFIED", "SCREEN_TECHNICAL_EXIT", "SCREEN_DATA_INVALID",
    "TECH_CLOSE", "TECH_DMI", "TECH_ADX", "TECH_VWAP", "TECH_SMA", "TECH_BB",
)
# Device-dependent symbols that exist only on a Metal build.
_METAL_CONTRACT = ("MetalRuntime", "MetalError", "KernelRegistry", "RuntimeTelemetry")


def test_cpu_discovery_contract_exported_on_every_platform():
    """The entire CPU contract is present regardless of Metal availability.

    This is the exact export set that was missing on the Linux ARM64 build when
    the whole binding registration was enclosed in ``#if CENGINE_WITH_METAL``.
    """
    missing = [s for s in _CPU_CONTRACT if not hasattr(native, s)]
    assert not missing, f"CPU discovery contract incomplete: missing {missing}"


def test_core_risk_substrate_exported_on_every_platform():
    for sym in ("RiskEngine", "DiscoveryEngine", "RiskRequest",
                "evaluate_emergency_exit", "clamp_emergency_threshold"):
        assert hasattr(native, sym), f"required core symbol absent: {sym}"


def test_metal_symbols_present_iff_metal_available():
    """Metal device bindings exist exactly when the build advertises Metal."""
    metal = bool(getattr(native, "metal_available", False))
    for sym in _METAL_CONTRACT:
        assert hasattr(native, sym) == metal, (
            f"{sym} present={hasattr(native, sym)} but metal_available={metal}")


def test_cpu_screening_oracle_qualifies_uptrend():
    """A clean uptrend input is ENTRY_QUALIFIED via the CPU oracle."""
    inp = native.ScreeningInput(
        price=101.0, previous_close_1m=100.0, di_plus_5m=30.0, di_minus_5m=10.0,
        session_vwap=99.0, sma20_5m=98.0, bb_middle_5m=97.0,
        valid_market=1, valid_direction=1, valid_1m=1,
        valid_vwap=1, valid_sma=1, valid_bb=1)
    out = native.screen_market_cpu([inp])
    assert len(out) == 1
    assert out[0].flags & native.SCREEN_ENTRY_QUALIFIED
    assert out[0].momentum_1m_pct > 0.0


def test_cpu_market_breadth_and_compaction():
    flags = [native.SCREEN_ENTRY_QUALIFIED, 0, native.SCREEN_ENTRY_QUALIFIED]
    breadth = native.market_breadth_cpu(flags)
    assert breadth.total == 3
    assert breadth.entry_qualified == 2
    ids, total = native.compact_entry_candidates_cpu(flags, 10)
    assert total == 2
    assert sorted(ids) == [0, 2]


def test_cpu_ranking_oracle_runs():
    ri = native.RankInput(rs=0.5, order_flow=0.6, has_rs=1, eligible=1)
    out = native.rank_scores_cpu([ri], native.RankParams())
    assert len(out) == 1
    assert out[0].eligible == 1
    assert out[0].total_score >= 0.0


def test_cpu_technical_features_runs():
    n_bars = 40
    closes = [100.0 + i * 0.5 for i in range(n_bars)]
    highs = [c + 0.3 for c in closes]
    lows = [c - 0.3 for c in closes]
    vols = [1000.0] * n_bars
    feats = native.technical_features_cpu(
        closes, highs, lows, vols, [n_bars], 1, n_bars, 14, 20)
    assert len(feats) == 1
    assert feats[0].valid & native.TECH_CLOSE
    assert feats[0].last_close == pytest.approx(closes[-1])


# --------------------------------------------------------------------------- #
# Backend-aware certification — driven with an injected fake native module so
# the CPU-only path is exercised even on a Metal host.
# --------------------------------------------------------------------------- #

def _make_fake_native(*, metal_available: bool, drop: tuple = (),
                      with_metal_runtime: bool = False):
    fake = types.ModuleType("_cengine_native")
    fake.metal_available = metal_available
    for sym in _REQUIRED_NATIVE_CPU:
        if sym in drop:
            continue
        setattr(fake, sym, object())
    if with_metal_runtime:
        for sym in _OPTIONAL_NATIVE_METAL:
            setattr(fake, sym, object())
    return fake


def test_cert_cpu_only_build_is_certified(monkeypatch):
    """A complete CPU-only build certifies native.module and reports the GPU
    checks NOT_APPLICABLE (never falsely CERTIFIED, never a hard failure)."""
    fake = _make_fake_native(metal_available=False)
    monkeypatch.setitem(sys.modules, "_cengine_native", fake)
    mod = _certify_native_module()
    assert mod.verdict == CertificationVerdict.CERTIFIED
    assert mod.metrics["backend"] == "cpu"
    assert mod.metrics["metal_available"] is False
    assert _certify_metal_runtime().verdict == CertificationVerdict.NOT_APPLICABLE
    assert _certify_gpu_cpu_parity().verdict == CertificationVerdict.NOT_APPLICABLE


def test_cert_missing_required_cpu_symbol_fails(monkeypatch):
    """A missing REQUIRED CPU export is a hard safety failure on every platform."""
    fake = _make_fake_native(metal_available=False, drop=("screen_market_cpu",))
    monkeypatch.setitem(sys.modules, "_cengine_native", fake)
    res = _certify_native_module()
    assert res.verdict == CertificationVerdict.NOT_CERTIFIED
    assert "screen_market_cpu" in res.metrics["missing_cpu"]


def test_cert_metal_build_missing_runtime_is_inconsistent(monkeypatch):
    """A build advertising Metal but missing MetalRuntime is a failed build."""
    fake = _make_fake_native(metal_available=True, with_metal_runtime=False)
    monkeypatch.setitem(sys.modules, "_cengine_native", fake)
    res = _certify_native_module()
    assert res.verdict == CertificationVerdict.NOT_CERTIFIED
    assert "MetalRuntime" in res.metrics["missing_metal"]
