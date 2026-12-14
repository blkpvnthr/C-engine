"""M8.1/M8.3: source vs operational root separation + release import isolation."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import operational_paths as op


# --- M8.3 #1: backward compatibility without the override -------------------

def test_operational_root_defaults_to_source_root_without_override():
    src = Path("/opt/cengine-releases/p0-continuity")
    assert op._resolve_operational_root({}, src) == src.resolve()


def test_module_level_default_equals_source_root_in_plain_checkout(monkeypatch):
    # In this checkout no override is set, so the two roots coincide (unchanged behavior).
    monkeypatch.delenv("CENGINE_OPERATIONAL_ROOT", raising=False)
    assert op._resolve_operational_root(os.environ, op.SOURCE_ROOT) == op.SOURCE_ROOT


# --- M8.3 #2: correct resolution with separate source and operational dirs ---

def test_operational_root_follows_override(tmp_path):
    opsroot = tmp_path / "op"
    src = tmp_path / "release"
    resolved = op._resolve_operational_root({"CENGINE_OPERATIONAL_ROOT": str(opsroot)}, src)
    assert resolved == opsroot.resolve()
    assert resolved != src.resolve()


def test_operational_and_source_helpers_anchor_to_their_roots():
    assert op.source_path("universe.txt") == op.SOURCE_ROOT / "universe.txt"
    assert op.operational_path("data", "x.json") == op.OPERATIONAL_ROOT / "data" / "x.json"


# --- M8.3 #9: runtime imports resolve to the staged release (no pytest cfg) ---

def test_ensure_source_root_is_noop_when_cengine_already_local():
    # Under this worktree cengine already resolves inside SOURCE_ROOT, so the bootstrap
    # must not disturb anything and must report that it changed nothing.
    assert op.ensure_source_root() is False


def test_ensure_source_root_drops_foreign_finder_and_repoints(monkeypatch):
    # Simulate a foreign editable install: cengine resolves OUTSIDE SOURCE_ROOT and an
    # editable-skbuild meta_path finder is present. ensure_source_root must drop that
    # finder and make SOURCE_ROOT win — WITHOUT relying on any pytest configuration.
    class _ForeignEditableFinder:
        pass
    # Give the fake finder a module name the dropper recognizes.
    _ForeignEditableFinder.__module__ = "_editable_skbc_cengine"
    sentinel = _ForeignEditableFinder()

    foreign_origin = "/some/other/checkout/cengine/__init__.py"

    class _Spec:
        origin = foreign_origin
        submodule_search_locations = ["/some/other/checkout/cengine"]

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: _Spec() if name == "cengine" else None)
    monkeypatch.setattr(sys, "meta_path", [sentinel, *[f for f in sys.meta_path if f is not sentinel]])

    changed = op.ensure_source_root()

    assert changed is True
    assert all(not op._is_editable_finder(f) for f in sys.meta_path)  # foreign finder gone
    assert sys.path[0] == str(op.SOURCE_ROOT)  # release wins on sys.path


def test_native_extension_not_shadowed_by_source_root_module():
    # The compiled extension lives in site-packages, never in the source tree, so the
    # finder-drop cannot break it. Assert there is no _cengine_native source file under
    # SOURCE_ROOT masquerading as the compiled module.
    for pattern in ("_cengine_native.py",):
        assert not (op.SOURCE_ROOT / "cengine" / pattern).exists()
