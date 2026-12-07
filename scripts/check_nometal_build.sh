#!/usr/bin/env bash
# ============================================================================
# check_nometal_build.sh — build _cengine_native with Metal DISABLED and verify
# the CPU discovery contract + backend-aware certification + the affected test
# suite pass on the non-Metal path (Workstream C regression).
#
# Faithfully exercises the SAME preprocessor path Linux ARM64 uses
# (-DCENGINE_COMPILE_METAL=OFF), so it is meaningful on macOS ("where practical")
# and on Linux. Run from the repo root:  scripts/check_nometal_build.sh
# ============================================================================
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${REPO}"
PY="${CENGINE_VENV_PYTHON:-${REPO}/.venv/bin/python}"
BUILD_DIR="${REPO}/build-nometal"
SHIM_DIR="${REPO}/scripts/nometal"

echo "== configure (Metal DISABLED) =="
cmake -S "${REPO}" -B "${BUILD_DIR}" -G Ninja \
  -DCENGINE_COMPILE_METAL=OFF \
  -DCENGINE_BUILD_PYTHON=ON \
  -DPython_EXECUTABLE="${PY}" \
  -Dpybind11_DIR="$("${PY}" -c 'import pybind11; print(pybind11.get_cmake_dir())')"

echo "== build _cengine_native (CPU-only) =="
cmake --build "${BUILD_DIR}" --target _cengine_native

echo "== verify portability contract against the Metal-off module =="
PYTHONPATH="${SHIM_DIR}" CENGINE_NOMETAL_DIR="${BUILD_DIR}" \
  "${PY}" "${REPO}/scripts/verify_native_portability.py"

echo "== run the Metal-off regression test set against the CPU-only module =="
PYTHONPATH="${SHIM_DIR}" CENGINE_NOMETAL_DIR="${BUILD_DIR}" \
  "${PY}" -m pytest -q -p no:cacheprovider \
    tests/test_native_portability.py \
    tests/test_certification_operational.py \
    tests/test_continuous_runtime.py \
    tests/test_full_discovery_path.py \
    tests/test_gpu_discovery.py \
    tests/test_gpu_scanner_bridge.py \
    tests/test_regime_strategy_pipeline.py

echo "OK: Metal-disabled build passes the CPU discovery + certification regression"
