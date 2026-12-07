#!/usr/bin/env python3
"""Standalone native-portability verifier (no pytest).

Asserts that the currently-importable ``_cengine_native`` exposes the full CPU
opportunity-discovery contract and that certification is backend-aware. Used for:
  * OCI post-install verification after a native rebuild,
  * the `cengine_systemd.sh validate` offline readiness check,
  * the Metal-disabled build regression (scripts/check_nometal_build.sh).

Exit 0 on success, 1 on any failure. Works on Linux ARM64 (CPU-only build) and
macOS (Metal build): the GPU checks adapt to the loaded backend and are never a
failure merely because Metal is absent.
"""
from __future__ import annotations

import os
import sys

# Resolve the repository root dynamically (parent of this script's directory) and
# put it FIRST on sys.path, so `import _cengine_native` and `import cengine...`
# resolve regardless of the current working directory or a PYTHONPATH export.
# This permanently removes the `PYTHONPATH=/opt/cengine` invocation workaround.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_CPU_CONTRACT = (
    "screen_market_cpu", "technical_features_cpu", "market_breadth_cpu",
    "compact_entry_candidates_cpu", "rank_scores_cpu",
    "ScreeningInput", "ScreeningOutput", "TechFeatures", "BreadthCounters",
    "RankInput", "RankParams", "RankOutput",
    "SCREEN_ENTRY_QUALIFIED", "SCREEN_TECHNICAL_EXIT", "SCREEN_DATA_INVALID",
    "TECH_CLOSE", "TECH_DMI", "TECH_ADX", "TECH_VWAP", "TECH_SMA", "TECH_BB",
)
_CORE = ("RiskEngine", "DiscoveryEngine", "RiskRequest",
         "evaluate_emergency_exit", "clamp_emergency_threshold")
_METAL = ("MetalRuntime", "MetalError", "KernelRegistry", "RuntimeTelemetry")


def _fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    raise SystemExit(1)


def main() -> int:
    try:
        import _cengine_native as native
    except Exception as exc:  # noqa: BLE001
        _fail(f"_cengine_native import failed: {exc}")

    metal = bool(getattr(native, "metal_available", False))
    print(f"native module : {getattr(native, '__file__', '?')}")
    print(f"backend       : {'metal' if metal else 'cpu'} (metal_available={metal})")

    missing = [s for s in (_CPU_CONTRACT + _CORE) if not hasattr(native, s)]
    if missing:
        _fail(f"required CPU/core exports missing: {missing}")
    print(f"CPU contract  : all {len(_CPU_CONTRACT) + len(_CORE)} required symbols present")

    for s in _METAL:
        if hasattr(native, s) != metal:
            _fail(f"{s} present={hasattr(native, s)} inconsistent with metal_available={metal}")
    print(f"metal symbols : consistent with metal_available={metal}")

    # Functional CPU oracle smoke test.
    inp = native.ScreeningInput(
        price=101.0, previous_close_1m=100.0, di_plus_5m=30.0, di_minus_5m=10.0,
        session_vwap=99.0, sma20_5m=98.0, bb_middle_5m=97.0,
        valid_market=1, valid_direction=1, valid_1m=1,
        valid_vwap=1, valid_sma=1, valid_bb=1)
    out = native.screen_market_cpu([inp])
    if not (out and (out[0].flags & native.SCREEN_ENTRY_QUALIFIED)):
        _fail("screen_market_cpu did not qualify a clean uptrend")
    breadth = native.market_breadth_cpu([out[0].flags])
    if breadth.entry_qualified != 1:
        _fail(f"market_breadth_cpu miscounted: {breadth.entry_qualified}")
    print("cpu oracle    : screen_market_cpu + market_breadth_cpu functional")

    # Backend-aware certification.
    try:
        from cengine.certification.contracts import CertificationVerdict
        from cengine.certification.native_cert import (
            _certify_gpu_cpu_parity,
            _certify_metal_runtime,
            _certify_native_module,
        )
    except Exception as exc:  # noqa: BLE001
        _fail(f"certification import failed: {exc}")

    mod = _certify_native_module()
    if mod.verdict != CertificationVerdict.CERTIFIED:
        _fail(f"native.module not certified: {mod.summary}")
    mr = _certify_metal_runtime().verdict
    pp = _certify_gpu_cpu_parity().verdict
    expect = (CertificationVerdict.CERTIFIED if metal else CertificationVerdict.NOT_APPLICABLE)
    if mr != expect or pp != expect:
        _fail(f"GPU checks verdicts {mr}/{pp} != expected {expect} for backend "
              f"{'metal' if metal else 'cpu'}")
    print(f"certification : native.module CERTIFIED; metal/parity={mr.value}/{pp.value}")

    print("OK: native portability verified")
    return 0


if __name__ == "__main__":
    sys.exit(main())
