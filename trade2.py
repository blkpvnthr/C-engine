#!/usr/bin/env python3
"""Secondary C-Engine trading instance — account02 entry point (M10.3).

Runs the SAME canonical C-Engine runtime as ``trade.py``, bound to the secondary
Alpaca account via ``CENGINE_ACCOUNT=account02`` (credentials ``ALPACA_API_KEY2`` /
``ALPACA_SECRET_KEY2``). This is NOT a subprocess wrapper around ``trade.py`` and
NOT a duplicated trading engine: it pins the immutable instance identity and
delegates straight into the shared runtime, so both instances inherit every future
improvement to the one codebase.

    python3 trade.py      # account01 (primary)   -> ALPACA_API_KEY / ALPACA_SECRET_KEY
    python3 trade2.py     # account02 (secondary) -> ALPACA_API_KEY2 / ALPACA_SECRET_KEY2

Account02 credentials resolve fail-closed with ZERO fallback to the primary pair
(see ``cengine.instance_config``); missing ``ALPACA_API_KEY2`` / ``ALPACA_SECRET_KEY2``
aborts startup. The brokerage environment (paper vs live) is determined by the
validated secondary endpoint + the same live-trading gates as the primary — there
is no separate paper/shadow/live implementation. Modes mirror ``trade.py``:

    python3 trade2.py            # paper (default)
    python3 trade2.py --status   # read-only account02 snapshot
    python3 trade2.py --validate # offline readiness

The account identity is pinned here and CANNOT be redirected by argv or a stray
``CENGINE_ACCOUNT`` in the environment/.env — this entry point is always account02.
"""

from __future__ import annotations

import os

from cengine.instance_config import ACCOUNT02


def main(argv: list[str] | None = None) -> int:
    # Pin the immutable secondary-account identity BEFORE delegating, so every
    # credential and namespace resolution inside the shared runtime targets
    # account02 from the very first step. Overwrite unconditionally: neither argv
    # nor a shared .env may point this entry at a different account.
    os.environ["CENGINE_ACCOUNT"] = ACCOUNT02

    import trade  # imported after the identity is pinned; shares the one runtime

    return trade.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
