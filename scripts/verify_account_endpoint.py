#!/usr/bin/env python3
"""Read-only Alpaca endpoint + broker-identity verification (OCI defect 8 / 10).

Before account02 is authorized for LIVE execution, confirm — WITHOUT submitting
any order — that:
  * the account resolves fail-closed to its own credentials (instance_config),
  * the configured trading endpoint is genuinely the LIVE Alpaca URL (``--require-live``),
  * the three explicit live-trading gates are set (enforced by the venue), and
  * ``GET /v2/account`` returns the EXPECTED, non-blocked brokerage identity.

Modes:
  --account <id> --require-live   assert live endpoint + identity; EXIT 1 on any mismatch.
  --preflight                     read-only report for BOTH accounts (endpoint,
                                  environment, expected, live identity best-effort,
                                  local ownership-lease state). Never fails (exit 0).

No mutation, no order submission. Resolves the repo root dynamically so it runs
from any cwd with no PYTHONPATH.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


def _load_dotenv() -> None:
    """Populate os.environ from <repo>/.env for keys not already set.

    The installer runs this under sudo, where systemd's EnvironmentFile is not in
    effect; load the protected .env so credentials resolve. Already-set env wins
    (so an explicit export or the systemd env is never overridden).
    """
    path = os.path.join(_REPO_ROOT, ".env")
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):]
                if "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except FileNotFoundError:
        pass


def _resolve(account: str):
    from cengine.instance_config import resolve_instance_config
    return resolve_instance_config(account)


def _fetch_identity(cfg):
    """Read-only GET /v2/account via a READ-ONLY venue; returns AccountIdentity.

    read_only=True lets this inspect a LIVE account without arming the three
    live-execution gates (OCI defect 3): inspection places no order, and the
    read-only venue refuses every order-mutating method.
    """
    from cengine.execution import AlpacaExecutionVenue
    venue = AlpacaExecutionVenue(
        api_key=cfg.api_key, secret_key=cfg.secret_key,
        base_url=cfg.trading_base_url, read_only=True)
    return asyncio.run(venue.fetch_account_identity())


def _environment(url: str) -> str:
    from cengine.runtime_ownership import canonical_environment
    try:
        return canonical_environment(url)
    except Exception:  # noqa: BLE001
        return "unknown"


def _lease_state(cfg) -> str:
    """Best-effort read of local ownership lock files (never raises)."""
    from pathlib import Path

    from cengine.runtime_ownership import read_record
    lock_dir = Path(getattr(cfg, "ownership_lock_dir", "") or "")
    if not lock_dir or not lock_dir.exists():
        return "no local lock dir (free)"
    locks = sorted(lock_dir.glob("runtime-ownership-*.json"))
    if not locks:
        return "free (no lock files)"
    out = []
    for p in locks:
        rec = read_record(p)
        if rec is None:
            out.append(f"{p.name}: unreadable")
        else:
            out.append(f"{p.name}: held by token={getattr(rec, 'owner_token', '?')[:12]} "
                       f"pid={getattr(rec, 'pid', '?')}")
    return "; ".join(out)


def _require_live(account: str, expected_override: str | None) -> int:
    from cengine.execution import LIVE_URL
    from cengine.instance_config import InstanceConfigError
    try:
        cfg = _resolve(account)
    except InstanceConfigError as exc:
        print(f"FAIL: credentials/config for {account}: {exc}")
        return 1

    if cfg.trading_base_url.rstrip("/") != LIVE_URL:
        print(f"FAIL: {account} endpoint is {cfg.trading_base_url!r}, not the LIVE URL "
              f"{LIVE_URL!r} — set ALPACA_TRADING_BASE_URL2 to the live endpoint")
        return 1

    expected = expected_override or cfg.expected_account_number or \
        os.environ.get("CENGINE_ACCOUNT02_EXPECTED_ACCOUNT")
    if not expected:
        print(f"FAIL: no expected broker account number for {account}; set "
              f"CENGINE_EXPECTED_ACCOUNT_NUMBER2 (or pass --expected) so identity can be pinned")
        return 1

    try:
        ident = _fetch_identity(cfg)
    except Exception as exc:  # noqa: BLE001 - network/auth failure (read-only; no gates needed)
        print(f"FAIL: live identity fetch for {account} failed: {exc}")
        return 1

    if ident.account_number != str(expected):
        print(f"FAIL: broker identity mismatch for {account}: got {ident.account_number!r}, "
              f"expected {expected!r} — refusing to authorize a different account")
        return 1
    if ident.trading_blocked or ident.account_blocked:
        print(f"FAIL: {account} is blocked (trading_blocked={ident.trading_blocked}, "
              f"account_blocked={ident.account_blocked})")
        return 1

    print(f"OK: {account} LIVE endpoint verified — account={ident.account_number} "
          f"status={ident.status!r} (not blocked); identity matches expected")
    return 0


def _preflight() -> int:
    from cengine.instance_config import InstanceConfigError
    print("== endpoint + identity + lease preflight (read-only) ==")
    for account in ("account01", "account02"):
        try:
            cfg = _resolve(account)
        except InstanceConfigError as exc:
            print(f"  {account}: config unavailable ({exc})")
            continue
        env = _environment(cfg.trading_base_url)
        print(f"  {account}: endpoint={cfg.trading_base_url} environment={env} "
              f"expected_account={cfg.expected_account_number or '<unset>'}")
        print(f"    local ownership lease: {_lease_state(cfg)}")
        try:
            ident = _fetch_identity(cfg)
            print(f"    broker identity: account={ident.account_number} status={ident.status!r} "
                  f"blocked={ident.trading_blocked or ident.account_blocked}")
        except Exception as exc:  # noqa: BLE001
            print(f"    broker identity: unreachable ({type(exc).__name__}: {exc})")
    print("NOTE: a held lease from ANOTHER host (the Mac) is NOT visible here — confirm on the "
          "Mac that no C-Engine process/LaunchAgent is active before cutover.")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Read-only Alpaca endpoint/identity verification")
    p.add_argument("--account", default=os.environ.get("CENGINE_ACCOUNT", "account01"))
    p.add_argument("--require-live", action="store_true",
                   help="assert LIVE endpoint + expected identity; exit 1 on mismatch")
    p.add_argument("--expected", default=None, help="expected broker account number override")
    p.add_argument("--preflight", action="store_true",
                   help="read-only report for both accounts (never fails)")
    args = p.parse_args(argv)
    _load_dotenv()
    if args.preflight:
        return _preflight()
    if args.require_live:
        return _require_live(args.account, args.expected)
    # Default: read-only identity report for the selected account.
    try:
        cfg = _resolve(args.account)
        ident = _fetch_identity(cfg)
        print(f"{args.account}: endpoint={cfg.trading_base_url} "
              f"environment={_environment(cfg.trading_base_url)} "
              f"account={ident.account_number} status={ident.status!r}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: {args.account} endpoint/identity check: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
