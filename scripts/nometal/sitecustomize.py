"""Interpreter-startup shim: force ``_cengine_native`` to resolve to the CPU-only
(Metal-disabled) build at ``$CENGINE_NOMETAL_DIR`` before anything imports it.

Runs during ``site`` initialization (before pytest/conftest and any test import),
so injecting the module into ``sys.modules`` wins over both the editable
scikit-build meta_path finder and the site-packages copy — without mutating the
shared venv. Used by scripts/check_nometal_build.sh to exercise the Linux ARM64
non-Metal path on a macOS Metal host (Workstream C regression coverage).
"""
import glob
import importlib.util
import os
import sys

_dir = os.environ.get("CENGINE_NOMETAL_DIR")
if _dir:
    _sos = glob.glob(os.path.join(_dir, "_cengine_native*.so")) or \
        glob.glob(os.path.join(_dir, "**", "_cengine_native*.so"), recursive=True)
    if _sos:
        _spec = importlib.util.spec_from_file_location("_cengine_native", _sos[0])
        _mod = importlib.util.module_from_spec(_spec)
        sys.modules["_cengine_native"] = _mod
        _spec.loader.exec_module(_mod)
