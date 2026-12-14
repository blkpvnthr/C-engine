"""Explicit permission tiers for the operational gateway (fail-closed).

Permissions are derived from the Supabase user's ``app_metadata`` and are deliberately
coarse. READ gates every observability surface; PAPER_ORDER / LIVE_ORDER gate manual
order submission to paper vs live accounts (each still also gated by the gateway-wide
``enable_order_submission`` / ``allow_live_order_submission`` switches); ADMIN gates
administrative operations. Unknown or malformed claims parse to the empty set — never
to "all" — so a missing claim can only ever reduce access.
"""

from __future__ import annotations

from enum import Enum


class Permission(str, Enum):
    READ = "read"
    PAPER_ORDER = "paper_order"
    LIVE_ORDER = "live_order"
    ADMIN = "admin"


_BY_VALUE = {p.value: p for p in Permission}


def parse_permissions(raw: object) -> frozenset[Permission]:
    """Parse an ``app_metadata`` permission claim into known permissions.

    Fail-closed: a non-sequence, empty, or fully-unrecognized claim yields an empty
    set. Unknown entries are dropped, never widened.
    """
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset()
    out: set[Permission] = set()
    for item in raw:
        key = str(item).strip().lower()
        perm = _BY_VALUE.get(key)
        if perm is not None:
            out.add(perm)
    return frozenset(out)
