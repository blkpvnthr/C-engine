#!/usr/bin/env python
"""M10-O Tranche I — read-only brokerage/feed probe (OPERATOR-RUN).

This script is run by the OPERATOR (not the agent) so credentials never pass through the agent or
any tracked file. It resolves credentials from the ENVIRONMENT via the canonical
``resolve_instance_config`` (fail-closed; account02 never falls back to account01) and performs ONLY
read-only verification:

  * Stage A: GET /v2/account (REST, read-only) -> prints MASKED identity (account number last-4,
    status, blocked flags, environment). NEVER prints keys/secrets.
  * Stage B: a minimal, short-lived market-data probe (one symbol, hard timeout, immediate
    disconnect) -> prints feed, auth/subscribe result, event count, data age, execution-grade.

SAFETY: no order endpoint is ever called (read-only REST + a read-only market-data socket). The
Stage-B data probe can hit a per-account connection limit and (on some plans) displace an active
stream — it therefore requires the explicit ``--confirm-data-probe`` flag and should NOT be run with
a credential pair whose live runtime currently holds the market-data connection.

Usage (operator; P=.venv/bin/python, R=reports/m10/operational/tranche1/readonly_probe.py):
  P R --account account01 --stage A
  P R --account account02 --stage A          # live endpoint via ALPACA_TRADING_BASE_URL2
  P R --stage A --compare                    # both accounts, in-process distinctness (masked)
  P R --account account02 --stage B --feed iex --symbol SPY --seconds 8 --confirm-data-probe

The --env-file default loads the authorized .env via the canonical loader. Paste the MASKED output
into reports/m10/operational/tranche1/ (it contains no secrets).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.request

# Import-shadow fix (mirrors the worktree conftest): an editable-install meta_path finder can map
# ``cengine`` to a DIFFERENT checkout. Drop it and put THIS worktree root first so the frozen tree's
# modules win when this script is run standalone by the operator.
_ROOT = str(pathlib.Path(__file__).resolve().parents[4])  # .../m10-canonical
if _ROOT in sys.path:
    sys.path.remove(_ROOT)
sys.path.insert(0, _ROOT)
def _is_editable_finder(f) -> bool:
    mod = type(f).__module__ or ""
    return mod.startswith("_editable_skbc") or "skbuild" in mod


sys.meta_path[:] = [f for f in sys.meta_path if not _is_editable_finder(f)]

# Resolve credentials through the canonical mechanism (fail-closed). No secret is ever printed.
try:
    from cengine.instance_config import resolve_instance_config
    from trade import (
        _load_env_file,  # canonical KEY=VALUE loader (no print, no override, no mirror)
    )
except Exception as exc:  # pragma: no cover - operator environment
    print(f"cannot import canonical credential mechanism: {type(exc).__name__}", file=sys.stderr)
    sys.exit(2)

# Default location of the authorized credential file (loaded programmatically; never printed).
DEFAULT_ENV = "/Users/blkpvnthr/C-engine/.env"


def _mask_number(num: str) -> str:
    if not num:
        return "<none>"
    return f"****{num[-4:]}" if len(num) >= 4 else "****"


def _environment(base_url: str) -> str:
    return "LIVE" if "api.alpaca.markets" in base_url and "paper" not in base_url else "PAPER"


def stage_a(cfg) -> dict:
    """Read-only GET /v2/account. Returns a MASKED summary dict (no secrets)."""
    url = cfg.trading_base_url.rstrip("/") + "/v2/account"
    req = urllib.request.Request(url, method="GET")
    req.add_header("APCA-API-KEY-ID", cfg.api_key)
    req.add_header("APCA-API-SECRET-KEY", cfg.secret_key)
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.load(resp)
    number = str(data.get("account_number", ""))
    summary = {
        "environment": _environment(cfg.trading_base_url),
        "account_number_masked": _mask_number(number),
        "account_number_sha_last6": __import__("hashlib").sha256(number.encode()).hexdigest()[-6:],
        "status": data.get("status"),
        "trading_blocked": data.get("trading_blocked"),
        "account_blocked": data.get("account_blocked"),
        "transfers_blocked": data.get("transfers_blocked"),
        "trade_suspended_by_user": data.get("trade_suspended_by_user"),
        "currency": data.get("currency"),
        "pattern_day_trader": data.get("pattern_day_trader"),
        "has_buying_power": bool(data.get("buying_power")),
        "crypto_status": data.get("crypto_status"),
        "expected_account_number_pin_masked": _mask_number(cfg.expected_account_number or ""),
        "expected_matches": (
            cfg.expected_account_number == number if cfg.expected_account_number else None),
    }
    return summary


def stage_b(cfg, feed: str, symbol: str, seconds: float) -> dict:
    """Minimal short-lived read-only market-data probe (alpaca-py). One symbol, hard timeout."""
    from cengine.feed_registry import is_execution_grade
    result = {"feed": feed, "symbol": symbol, "execution_grade": is_execution_grade(feed),
              "auth": None, "subscribed": None, "events": 0, "error": None}
    try:
        import asyncio

        from alpaca.data.enums import DataFeed
        from alpaca.data.live import StockDataStream

        feed_map = {"iex": DataFeed.IEX, "sip": DataFeed.SIP, "delayed_sip": DataFeed.DELAYED_SIP,
                    "boats": DataFeed.BOATS, "overnight": DataFeed.OVERNIGHT, "otc": DataFeed.OTC}
        feed_enum = feed_map.get(feed)
        if feed_enum is None:
            result["error"] = f"unsupported feed {feed!r}"
            return result
        stream = StockDataStream(cfg.api_key, cfg.secret_key, feed=feed_enum)
        count = {"n": 0}

        async def _h(_data):
            count["n"] += 1

        stream.subscribe_quotes(_h, symbol)
        result["subscribed"] = True

        async def _run():
            task = asyncio.ensure_future(stream._run_forever())
            await asyncio.sleep(seconds)
            await stream.stop_ws()
            task.cancel()

        asyncio.run(_run())
        result["auth"] = True
        result["events"] = count["n"]
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def _distinctness(env) -> dict:
    """Resolve BOTH accounts, call /v2/account for each, compare FULL account numbers IN-PROCESS.
    Prints only masked identifiers + a distinctness boolean (never the full numbers)."""
    out = {"stage": "A-compare"}
    full = {}
    for acct in ("account01", "account02"):
        try:
            cfg = resolve_instance_config(acct, env)
            s = stage_a(cfg)
            # stage_a returns masked fields only; fetch the full number again in-process for the
            # comparison WITHOUT storing it in the report.
            url = cfg.trading_base_url.rstrip("/") + "/v2/account"
            req = urllib.request.Request(url, method="GET")
            req.add_header("APCA-API-KEY-ID", cfg.api_key)
            req.add_header("APCA-API-SECRET-KEY", cfg.secret_key)
            with urllib.request.urlopen(req, timeout=15) as resp:
                full[acct] = str(json.load(resp).get("account_number", ""))
            out[acct] = s
        except Exception as exc:  # noqa: BLE001
            out[acct] = {"error": f"{type(exc).__name__}"}  # redacted (no secret / no host detail)
    if "account01" in full and "account02" in full and full["account01"] and full["account02"]:
        out["distinct"] = full["account01"] != full["account02"]  # full in-process comparison
    else:
        out["distinct"] = None
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", choices=["account01", "account02"])
    ap.add_argument("--stage", required=True, choices=["A", "B"])
    ap.add_argument("--compare", action="store_true",
                    help="Stage A only: resolve BOTH accounts and compare full numbers in-process")
    ap.add_argument("--feed", default="iex")
    ap.add_argument("--symbol", default="SPY")
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--confirm-data-probe", action="store_true")
    ap.add_argument("--env-file", default=DEFAULT_ENV,
                    help="authorized credential file loaded via the canonical loader (not printed)")
    args = ap.parse_args()

    # Programmatically load the authorized credentials (no print, no override of real env).
    if args.env_file and os.path.exists(args.env_file):
        _load_env_file(args.env_file)

    if args.stage == "A" and args.compare:
        print(json.dumps(_distinctness(os.environ), indent=2))
        return 0

    if not args.account:
        print(json.dumps({"error": "--account required unless --compare"}))
        return 2
    try:
        cfg = resolve_instance_config(args.account, os.environ)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"account": args.account,
                          "error": f"credential resolution failed: {exc}"}))
        return 2

    if args.stage == "A":
        out = {"account": args.account, "stage": "A", **stage_a(cfg)}
    else:
        if not args.confirm_data_probe:
            print("Stage B requires --confirm-data-probe (may hit connection limits); "
                  "do NOT run with a key whose live runtime holds the data connection.",
                  file=sys.stderr)
            return 3
        out = {"account": args.account, "stage": "B",
               **stage_b(cfg, args.feed, args.symbol, args.seconds)}
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
