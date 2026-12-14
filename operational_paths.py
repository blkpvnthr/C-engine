"""Source vs. operational root separation for immutable-release deployment (M8).

Historically every repository-relative file — the canonical ``universe.txt``, the
``data/`` caches, audit journals, runtime persistence, locks — was anchored to the
one directory that also held the executable source. That is fine for an in-place
``git`` checkout, but it blocks running the engine from an IMMUTABLE, read-only
release directory (``ProtectSystem=strict`` with the release outside
``ReadWritePaths``): the process would try to write inside its own source tree.

This module introduces two explicit roots:

* ``SOURCE_ROOT`` — the executable source (this file's directory). Treated as
  immutable; nothing here is written at runtime.
* ``OPERATIONAL_ROOT`` — the writable root for operational state and shared
  operational configuration. Defaults to ``SOURCE_ROOT`` so a plain checkout keeps
  its exact current behavior; set ``CENGINE_OPERATIONAL_ROOT`` to redirect it at a
  writable location when the source is an immutable release.

It is a TOP-LEVEL module on purpose (not under ``cengine``/``market_data``): those
packages are remapped by the scikit-build-core editable-install meta_path finder, so
a bootstrap that must run *before* any package import has to live outside them.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

# The immutable executable source root (the directory that contains this module and
# ``trade.py``). ``resolve()`` canonicalizes symlinks so comparisons are stable.
SOURCE_ROOT: Path = Path(__file__).resolve().parent

def _resolve_operational_root(environ: "os._Environ[str] | dict[str, str]",
                              source_root: Path) -> Path:
    """Resolve the operational root from the environment. Absent the override it IS the
    source root, so a plain checkout is byte-for-byte unchanged (the M8.1 rule)."""
    return Path(environ.get("CENGINE_OPERATIONAL_ROOT", str(source_root))).resolve()


# The writable operational root. Defaults to the source root when the override is unset.
OPERATIONAL_ROOT: Path = _resolve_operational_root(os.environ, SOURCE_ROOT)


def operational_path(*parts: str) -> Path:
    """A path under the writable operational root (mutable state + shared config)."""
    return OPERATIONAL_ROOT.joinpath(*parts)


def source_path(*parts: str) -> Path:
    """A path under the immutable source root (executable/source assets only)."""
    return SOURCE_ROOT.joinpath(*parts)


def _is_editable_finder(finder: object) -> bool:
    module = type(finder).__module__ or ""
    return module.startswith("_editable_skbc") or "skbuild" in module


def ensure_source_root() -> bool:
    """Make ``SOURCE_ROOT`` the authoritative import source for ``cengine``/
    ``market_data`` when launched from a staged release.

    The repo is installed editable via scikit-build-core, which registers a
    ``sys.meta_path`` finder that hard-maps every ``cengine.*``/``market_data.*``
    module to the checkout where ``pip install -e`` ran. Because meta_path finders run
    before any ``sys.path`` entry, that finder would shadow a release directory's own
    copies — so an engine launched from ``/opt/cengine-releases/<rel>`` would silently
    import the OLD ``/opt/cengine`` code.

    When (and only when) ``cengine`` currently resolves OUTSIDE ``SOURCE_ROOT``, drop
    that editable finder, put ``SOURCE_ROOT`` first on ``sys.path``, and evict any
    already-imported foreign ``cengine.*``/``market_data.*`` modules so a fresh import
    resolves to the release. The compiled ``_cengine_native`` extension and
    ``cengine.metallib`` live directly in site-packages, so native imports still
    resolve after the finder is removed.

    No-op (returns ``False``) in the normal in-place / editable-root case, preserving
    existing behavior. Must be called before any ``cengine.*``/``market_data.*``
    import. Returns ``True`` iff it re-pointed imports.
    """
    src = str(SOURCE_ROOT)
    try:
        spec = importlib.util.find_spec("cengine")
    except (ImportError, ValueError):
        spec = None
    if spec is not None:
        locations = list(getattr(spec, "submodule_search_locations", None) or [])
        origin = locations[0] if locations else (spec.origin or "")
        if origin and os.path.abspath(origin).startswith(src + os.sep):
            return False  # cengine already resolves inside the source root — nothing to do
        if origin and os.path.abspath(origin) == src:
            return False

    # Shadowed by a foreign install (or cengine not yet importable): make SOURCE_ROOT win.
    sys.meta_path[:] = [f for f in sys.meta_path if not _is_editable_finder(f)]
    if src in sys.path:
        sys.path.remove(src)
    sys.path.insert(0, src)
    for name, module in list(sys.modules.items()):
        if name == "cengine" or name.startswith(("cengine.", "market_data")):
            mod_origin = getattr(getattr(module, "__spec__", None), "origin", None) or ""
            if mod_origin and not os.path.abspath(mod_origin).startswith(src):
                del sys.modules[name]
    return True
