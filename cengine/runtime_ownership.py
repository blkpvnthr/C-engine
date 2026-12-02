"""Account-scoped runtime ownership (directive §9).

A cooperative, local guard that prevents two C-Engine runtimes from operating the
SAME brokerage account + journal simultaneously, while allowing the same binary to
run DIFFERENT accounts concurrently (the lock is keyed by account). It is NOT a
claim of exclusivity against external or uncooperative applications -- it is a
best-effort mutual-exclusion for cooperating C-Engine instances on one host.

Robustness:
* ownership is identified by (account, pid, process-start token), never by PID
  alone -- a reused PID carries a different start token and is treated as "not the
  owner", so a dead owner whose PID was recycled is correctly reclaimed;
* a live owner must also heartbeat; a stale heartbeat (even with a live PID) is
  reclaimable so a wedged process cannot hold the account hostage forever;
* writes are atomic (tmp + fsync + os.replace) so no reader sees a torn record.

The pure functions (``try_acquire``/``try_heartbeat``/``try_release``) take an
injected clock and liveness predicate so they are deterministic and testable; the
``RuntimeOwnershipGuard`` wraps them with the real process identity for engine use.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import tempfile
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Callable, Optional

# Default: an owner that has not heartbeat within this window is reclaimable.
DEFAULT_STALE_AFTER_NS = 30_000_000_000  # 30s


def account_key(endpoint: str, key_id: str) -> str:
    """Stable, non-secret account scope key from endpoint + API key id.

    Includes the endpoint so paper and live (or two accounts) never collide, and
    hashes the key id so the lock file name/contents never leak a credential.

    LEGACY: keyed by the API KEY id, so two *different* keys that authenticate the
    SAME brokerage account resolve to different keys (the T3 bypass). Retained for
    backward compatibility with already-written locks (e.g. the live account01
    runtime); new runtimes should prefer :func:`account_ownership_key`, which keys
    on the verified brokerage account number instead (M10 §1).
    """
    digest = hashlib.sha256(f"{endpoint}|{key_id}".encode("utf-8")).hexdigest()
    return digest[:16]


def canonical_environment(trading_base_url: str) -> str:
    """Canonical brokerage-environment token for a trading endpoint (M10 §1).

    Collapses endpoint aliases (trailing slash, a ``/v2`` suffix, case) so they
    cannot be used to bypass ownership, and maps the two known Alpaca hosts to the
    stable tokens ``"paper"`` / ``"live"``. An unknown endpoint falls back to its
    normalized scheme+host so distinct endpoints still differ.
    """
    url = (trading_base_url or "").strip().rstrip("/")
    if url.endswith("/v2"):
        url = url[: -len("/v2")].rstrip("/")
    low = url.lower()
    if low == "https://paper-api.alpaca.markets":
        return "paper"
    if low == "https://api.alpaca.markets":
        return "live"
    return low or "unknown"


def account_ownership_key(account_number: str, environment: str) -> str:
    """Stable, non-secret ownership key from the VERIFIED brokerage account number
    and canonical environment (M10 §1).

    Independent of which API key authenticated, so two different keys for the SAME
    account collapse to one key (preventing the T3 concurrent-ownership bypass).
    ``environment`` may be a canonical token (``"paper"``/``"live"``) or a full
    endpoint URL (canonicalized here). The account number is hashed so the lock
    file name/contents never expose it.
    """
    env = (
        canonical_environment(environment)
        if ("://" in environment or "/" in environment)
        else (environment or "unknown").strip().lower()
    )
    digest = hashlib.sha256(f"acct:{account_number.strip()}|{env}".encode("utf-8")).hexdigest()
    return digest[:16]


def find_active_conflict(
    lock_paths,
    *,
    now_ns: int,
    stale_after_ns: int,
    is_alive: Callable[["OwnershipRecord"], bool],
) -> "Optional[OwnershipRecord]":
    """Return the first lock among ``lock_paths`` held by a LIVE, fresh owner.

    Used to respect pre-migration (legacy-format) ownership records: a running
    account01 runtime that holds a key-id-based lock must block a new
    account-number-keyed acquisition for the same account. Dead/stale/missing
    records are ignored (reclaimable).
    """
    for path in lock_paths:
        existing = read_record(path)
        if existing is None:
            continue
        alive = bool(is_alive(existing))
        heartbeat_fresh = (now_ns - existing.heartbeat_ns) <= stale_after_ns
        if alive and heartbeat_fresh:
            return existing
    return None


@dataclass(frozen=True, slots=True)
class OwnershipPlan:
    """The resolved ownership identity for a runtime (M10 §1).

    ``mismatch`` is non-empty when the verified brokerage account does not match the
    instance's configured expected account — the caller MUST fail closed and not
    acquire. ``keyed_by`` records whether ownership is keyed on the verified account
    number (preferred) or the legacy API-key id (fallback when the account number
    could not be verified).
    """

    lock_path: Path
    account_key: str
    legacy_lock_paths: tuple[Path, ...]
    keyed_by: str
    mismatch: str = ""


def plan_ownership(
    *,
    lock_dir: Path | str,
    endpoint: str,
    key_id: str,
    account_number: "Optional[str]",
    expected_account_number: "Optional[str]" = None,
) -> OwnershipPlan:
    """Decide the ownership lock path + key for a runtime (pure, testable).

    * With a verified ``account_number``: key on the account number + canonical
      environment, and treat the legacy API-key-id lock as a RESPECTED legacy path
      (an active legacy owner — e.g. the live account01 runtime — blocks acquisition
      and is never rewritten). If ``expected_account_number`` is set and differs,
      return a ``mismatch`` so the caller fails closed.
    * Without a verified account number (fetch unavailable): fall back to the legacy
      API-key-id key (preserving pre-M10 behavior) with no legacy cross-check.
    """
    lock_dir = Path(lock_dir)
    legacy_key = account_key(endpoint, key_id)
    legacy_lock = lock_dir / f"runtime-ownership-{legacy_key}.json"
    if account_number:
        if expected_account_number and account_number != expected_account_number:
            return OwnershipPlan(
                lock_path=legacy_lock,
                account_key=legacy_key,
                legacy_lock_paths=(),
                keyed_by="account_number",
                mismatch=(
                    "verified brokerage account does not match the configured "
                    "expected account"
                ),
            )
        key = account_ownership_key(account_number, canonical_environment(endpoint))
        return OwnershipPlan(
            lock_path=lock_dir / f"runtime-ownership-acct-{key}.json",
            account_key=key,
            legacy_lock_paths=(legacy_lock,),
            keyed_by="account_number",
        )
    return OwnershipPlan(
        lock_path=legacy_lock,
        account_key=legacy_key,
        legacy_lock_paths=(),
        keyed_by="api_key_legacy",
    )


@dataclass(frozen=True, slots=True)
class OwnershipRecord:
    account_key: str
    owner_pid: int
    owner_token: str
    hostname: str
    journal_path: str
    started_ns: int
    heartbeat_ns: int

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_dict(cls, d: dict) -> "OwnershipRecord":
        return cls(
            account_key=str(d["account_key"]),
            owner_pid=int(d["owner_pid"]),
            owner_token=str(d["owner_token"]),
            hostname=str(d.get("hostname", "")),
            journal_path=str(d.get("journal_path", "")),
            started_ns=int(d.get("started_ns", 0)),
            heartbeat_ns=int(d.get("heartbeat_ns", 0)),
        )


@dataclass(frozen=True, slots=True)
class AcquireResult:
    acquired: bool
    reason: str  # fresh | reclaimed_dead | reclaimed_stale | conflict_live_owner
    existing: Optional[OwnershipRecord] = None


def _write_atomic(lock_path: Path, record: OwnershipRecord) -> None:
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(lock_path.parent), prefix=".own-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(record.to_json())
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, lock_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def read_record(lock_path: Path | str) -> Optional[OwnershipRecord]:
    try:
        text = Path(lock_path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    try:
        return OwnershipRecord.from_dict(json.loads(text))
    except (ValueError, KeyError, TypeError):
        return None  # torn/corrupt record -> treat as absent (reclaimable)


def try_acquire(
    lock_path: Path | str,
    record: OwnershipRecord,
    *,
    now_ns: int,
    stale_after_ns: int,
    is_alive: Callable[[OwnershipRecord], bool],
) -> AcquireResult:
    """Attempt to acquire account ownership. Never raises on an ordinary conflict."""
    lock_path = Path(lock_path)
    existing = read_record(lock_path)
    stamped = replace(record, heartbeat_ns=now_ns)

    if existing is None:
        _write_atomic(lock_path, stamped)
        return AcquireResult(True, "fresh", None)

    # Re-acquiring our own lock (same token) is just a fresh heartbeat/takeover.
    if existing.owner_token == record.owner_token:
        _write_atomic(lock_path, stamped)
        return AcquireResult(True, "fresh", existing)

    alive = bool(is_alive(existing))
    heartbeat_fresh = (now_ns - existing.heartbeat_ns) <= stale_after_ns

    if alive and heartbeat_fresh:
        return AcquireResult(False, "conflict_live_owner", existing)

    reason = "reclaimed_stale" if alive else "reclaimed_dead"
    _write_atomic(lock_path, stamped)
    return AcquireResult(True, reason, existing)


def try_heartbeat(lock_path: Path | str, *, owner_token: str, now_ns: int) -> bool:
    """Refresh the heartbeat iff the lock is still held by ``owner_token``."""
    existing = read_record(lock_path)
    if existing is None or existing.owner_token != owner_token:
        return False
    _write_atomic(lock_path, replace(existing, heartbeat_ns=now_ns))
    return True


def try_release(lock_path: Path | str, *, owner_token: str) -> bool:
    """Remove the lock iff it is held by ``owner_token``. No-op otherwise."""
    existing = read_record(lock_path)
    if existing is None or existing.owner_token != owner_token:
        return False
    try:
        os.remove(lock_path)
        return True
    except OSError:
        return False


# --------------------------------------------------------------- runtime glue
def current_process_token() -> str:
    """A token that identifies THIS process instance, resistant to PID reuse.

    Uses the process creation time when available (via psutil) so a recycled PID is
    recognised as a different process. Degrades to a pid-only token when psutil is
    unavailable (documented: PID-reuse detection is then best-effort)."""
    pid = os.getpid()
    try:
        import psutil  # type: ignore

        create_time = psutil.Process(pid).create_time()
        return f"{socket.gethostname()}:{pid}:{create_time:.3f}"
    except Exception:  # noqa: BLE001 - psutil optional / platform differences
        return f"{socket.gethostname()}:{pid}"


def _default_is_owner_alive(record: OwnershipRecord) -> bool:
    """True iff the recorded owner process is alive AND is the same instance.

    os.kill(pid, 0) checks liveness; when psutil is available the create-time in the
    token is re-verified so a reused PID is not mistaken for the original owner. On a
    different host we cannot verify, so we conservatively treat it as alive (a remote
    owner is not ours to reclaim)."""
    if record.hostname and record.hostname != socket.gethostname():
        return True  # cannot adjudicate another host; do not steal its lock
    try:
        os.kill(record.owner_pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # alive but owned by another uid
    except OSError:
        return False
    # PID is alive; verify it is the same process instance when we can.
    try:
        import psutil  # type: ignore

        create_time = psutil.Process(record.owner_pid).create_time()
        token = f"{socket.gethostname()}:{record.owner_pid}:{create_time:.3f}"
        return token == record.owner_token
    except Exception:  # noqa: BLE001
        return True  # best-effort: PID alive, cannot disprove identity


class RuntimeOwnershipGuard:
    """Engine-facing wrapper: builds this process's record and manages the lock."""

    def __init__(
        self,
        *,
        lock_path: Path | str,
        account_key: str,
        journal_path: str,
        stale_after_ns: int = DEFAULT_STALE_AFTER_NS,
        now_fn: Callable[[], int] = time.time_ns,
        is_alive: Callable[[OwnershipRecord], bool] = _default_is_owner_alive,
        legacy_lock_paths: "tuple[Path | str, ...]" = (),
    ) -> None:
        self._lock_path = Path(lock_path)
        self._account_key = account_key
        self._journal_path = journal_path
        self._stale_after_ns = stale_after_ns
        self._now_fn = now_fn
        self._is_alive = is_alive
        # M10 §1: legacy (pre-migration) lock paths for the SAME account. An active
        # owner holding one of these (e.g. the live account01 runtime on its
        # key-id-based lock) must block this acquisition; never rewrite/remove them.
        self._legacy_lock_paths = tuple(Path(p) for p in legacy_lock_paths)
        self._token = current_process_token()
        now = now_fn()
        self._record = OwnershipRecord(
            account_key=account_key,
            owner_pid=os.getpid(),
            owner_token=self._token,
            hostname=socket.gethostname(),
            journal_path=journal_path,
            started_ns=now,
            heartbeat_ns=now,
        )

    @property
    def owner_token(self) -> str:
        return self._token

    def acquire(self) -> AcquireResult:
        # First honor any active legacy-format owner for the same account
        # (compatibility / migration safety): a running pre-migration instance must
        # never be displaced, and its account must not be double-owned.
        if self._legacy_lock_paths:
            legacy = find_active_conflict(
                self._legacy_lock_paths, now_ns=self._now_fn(),
                stale_after_ns=self._stale_after_ns, is_alive=self._is_alive,
            )
            if legacy is not None:
                return AcquireResult(False, "conflict_legacy_owner", legacy)
        return try_acquire(
            self._lock_path, self._record, now_ns=self._now_fn(),
            stale_after_ns=self._stale_after_ns, is_alive=self._is_alive,
        )

    def heartbeat(self) -> bool:
        return try_heartbeat(self._lock_path, owner_token=self._token, now_ns=self._now_fn())

    def release(self) -> bool:
        return try_release(self._lock_path, owner_token=self._token)

    def diagnostics(self) -> dict:
        existing = read_record(self._lock_path)
        return {
            "lock_path": str(self._lock_path),
            "account_key": self._account_key,
            "self_pid": os.getpid(),
            "self_token": self._token,
            "held": existing is not None,
            "held_by_self": bool(existing and existing.owner_token == self._token),
            "owner_pid": existing.owner_pid if existing else None,
            "owner_heartbeat_ns": existing.heartbeat_ns if existing else None,
        }
