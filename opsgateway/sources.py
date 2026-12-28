"""Read-only data sources backing the gateway (no engine imports, lease-safe).

All access here is strictly read-only and crash-isolated: every source raises
:class:`SourceUnavailable` on any error so the route layer can return an explicit
``unavailable``/``stale`` state instead of fabricating data or propagating failures.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from .accounts import AccountRuntime
from .redaction import redact

NS_PER_S = 1_000_000_000


class SourceUnavailable(RuntimeError):
    """A source could not be read; carries a human-readable reason."""


# --------------------------------------------------------------------------- broker


class BrokerReader:
    """Read-only Alpaca REST client (stdlib urllib), mirroring cengine/execution.py's
    read path. Never mutates; never acquires the writer lease."""

    def __init__(self, account: AccountRuntime, timeout: float = 8.0) -> None:
        self._account = account
        self._timeout = timeout
        self._base = account.trading_base_url.rstrip("/")
        self._data_base = "https://data.alpaca.markets"

    def _headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self._account.api_key,
            "APCA-API-SECRET-KEY": self._account.secret_key,
            "Accept": "application/json",
        }

    def _get(self, url: str) -> Any:
        if not self._account.configured:
            raise SourceUnavailable(f"{self._account.account_id} has no broker credentials")
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise SourceUnavailable(f"broker HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise SourceUnavailable(f"broker unreachable: {type(exc).__name__}") from exc

    def account(self) -> dict[str, Any]:
        return self._get(f"{self._base}/v2/account")

    def positions(self) -> list[dict[str, Any]]:
        data = self._get(f"{self._base}/v2/positions")
        return data if isinstance(data, list) else []

    def orders(self, status: str = "all", limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        url = f"{self._base}/v2/orders?status={status}&limit={limit}&direction=desc&nested=true"
        data = self._get(url)
        return data if isinstance(data, list) else []

    def asset(self, symbol: str) -> dict[str, Any]:
        return self._get(f"{self._base}/v2/assets/{symbol.upper().strip()}")

    def portfolio_history(
        self, period: str = "1M", timeframe: str = "1D", extended_hours: bool = False
    ) -> dict[str, Any]:
        url = (
            f"{self._base}/v2/account/portfolio/history"
            f"?period={period}&timeframe={timeframe}"
            f"&extended_hours={'true' if extended_hours else 'false'}"
        )
        return self._get(url)

    def latest_trade_price(self, symbol: str) -> Optional[float]:
        """Best-effort last trade price from the data API (IEX feed for paper keys)."""
        try:
            data = self._get(
                f"{self._data_base}/v2/stocks/{symbol.upper().strip()}/trades/latest?feed=iex"
            )
            price = (data or {}).get("trade", {}).get("p")
            return float(price) if price is not None else None
        except SourceUnavailable:
            return None

    def snapshots(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """Latest price + daily % change for a set of symbols (one data-API call).

        Returns {symbol: {"price": float|None, "change_pct": float|None, "stale": bool}}.
        Never raises — a missing/unavailable symbol yields nulls (honest, not fabricated).
        """
        syms = [s.upper().strip() for s in symbols if s.strip()][:200]
        if not syms:
            return {}
        # Alpaca's multi-symbol snapshots endpoint accepts only a limited number of symbols per
        # request (~30), so chunk and merge — one oversized request would fail and blank every
        # symbol. A chunk that fails yields nulls only for its own symbols (honest, not fabricated).
        CHUNK = 30
        snaps: dict[str, Any] = {}
        for i in range(0, len(syms), CHUNK):
            batch = syms[i:i + CHUNK]
            try:
                data = self._get(
                    f"{self._data_base}/v2/stocks/snapshots?symbols={','.join(batch)}&feed=iex"
                )
                if isinstance(data, dict):
                    snaps.update(data)
            except SourceUnavailable:
                continue  # this batch's symbols fall through to null snapshots below
        out: dict[str, dict[str, Any]] = {}
        for sym in syms:
            snap = snaps.get(sym) or {}
            last = (snap.get("latestTrade") or {}).get("p")
            daily = snap.get("dailyBar") or {}
            prev = snap.get("prevDailyBar") or {}
            base = daily.get("o") or prev.get("c")
            price = float(last) if last is not None else (float(daily.get("c")) if daily.get("c") else None)
            change_pct = None
            if price is not None and base:
                try:
                    change_pct = round((price - float(base)) / float(base) * 100.0, 2)
                except (TypeError, ValueError, ZeroDivisionError):
                    change_pct = None
            out[sym] = {"price": price, "change_pct": change_pct, "stale": price is None}
        return out


# ------------------------------------------------------------------------ lakehouse


class LakehouseReader:
    """Read-only DuckDB access to the per-account lakehouse (concurrent-safe)."""

    def __init__(self, account: AccountRuntime) -> None:
        self._account = account

    def _connect(self):
        path = self._account.duckdb_path
        if not path.exists():
            raise SourceUnavailable(f"lakehouse DB not found for {self._account.account_id}")
        try:
            import duckdb  # local import: optional at module load
        except ImportError as exc:  # pragma: no cover
            raise SourceUnavailable("duckdb not installed") from exc
        last: Optional[Exception] = None
        for _ in range(3):
            try:
                return duckdb.connect(str(path), read_only=True)
            except Exception as exc:  # noqa: BLE001 - duckdb lock contention is transient
                last = exc
                time.sleep(0.15)
        raise SourceUnavailable(f"duckdb open failed: {type(last).__name__}")

    def tables(self) -> set[str]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT table_name FROM information_schema.tables"
            ).fetchall()
            return {r[0] for r in rows}
        finally:
            con.close()

    def query(self, sql: str, params: Optional[list[Any]] = None) -> list[dict[str, Any]]:
        con = self._connect()
        try:
            cur = con.execute(sql, params or [])
            cols = [d[0] for d in cur.description] if cur.description else []
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        except SourceUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise SourceUnavailable(f"query failed: {type(exc).__name__}: {exc}") from exc
        finally:
            con.close()

    def first_existing(self, *candidates: str) -> Optional[str]:
        present = self.tables()
        for name in candidates:
            if name in present:
                return name
        return None


# -------------------------------------------------------------------------- journal


class JournalReader:
    """Tail the engine's append-only audit JSONL (sub-second freshness).

    Reads the last chunk of the file without loading all 200 MB; records are one JSON
    object per line: ``{sequence, kind, timestamp_ns, payload, sha256}``.
    """

    _KINDS_HEARTBEAT = ("portfolio_metrics", "engine_state", "broker_connectivity", "market_event")

    def __init__(self, account: AccountRuntime) -> None:
        self._account = account

    def tail_records(self, max_lines: int = 500, read_bytes: int = 512_000) -> list[dict[str, Any]]:
        path = self._account.journal_path
        if not path.exists():
            raise SourceUnavailable(f"audit journal not found for {self._account.account_id}")
        try:
            size = path.stat().st_size
            with path.open("rb") as handle:
                if size > read_bytes:
                    handle.seek(size - read_bytes)
                    handle.readline()  # discard partial line
                chunk = handle.read().decode("utf-8", errors="replace")
        except OSError as exc:
            raise SourceUnavailable(f"journal read failed: {type(exc).__name__}") from exc
        out: list[dict[str, Any]] = []
        for line in chunk.splitlines()[-max_lines:]:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def latest_by_kind(self, records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        latest: dict[str, dict[str, Any]] = {}
        for rec in records:
            kind = rec.get("kind")
            if kind:
                latest[kind] = rec  # records are append-order → last wins
        return latest


# ---------------------------------------------------------------------------- host


def _read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError as exc:
        raise SourceUnavailable(f"cannot read {path}") from exc


class HostReader:
    """OCI host + process telemetry from /proc, statvfs, and systemctl (no psutil)."""

    def __init__(self, home: Path) -> None:
        self._home = home

    def loadavg(self) -> tuple[float, float, float]:
        parts = _read_text("/proc/loadavg").split()
        return float(parts[0]), float(parts[1]), float(parts[2])

    def uptime_seconds(self) -> int:
        return int(float(_read_text("/proc/uptime").split()[0]))

    def meminfo(self) -> dict[str, int]:
        info: dict[str, int] = {}
        for line in _read_text("/proc/meminfo").splitlines():
            m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
            if m:
                info[m.group(1)] = int(m.group(2)) * 1024
        return info

    def _cpu_sample(self) -> tuple[int, int]:
        parts = _read_text("/proc/stat").splitlines()[0].split()[1:]
        vals = [int(p) for p in parts]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return idle, total

    def cpu_percent(self, interval: float = 0.15) -> Optional[float]:
        try:
            idle0, total0 = self._cpu_sample()
            time.sleep(interval)
            idle1, total1 = self._cpu_sample()
            dt = total1 - total0
            if dt <= 0:
                return None
            return round(100.0 * (1.0 - (idle1 - idle0) / dt), 1)
        except (SourceUnavailable, ValueError, IndexError):
            return None

    def disk(self) -> tuple[int, int]:
        st = os.statvfs(str(self._home))
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        return total, free

    def hostname(self) -> Optional[str]:
        try:
            return _read_text("/proc/sys/kernel/hostname").strip()
        except SourceUnavailable:
            return None

    def deployed_identity(self) -> tuple[Optional[str], Optional[str]]:
        """(commit, tag) of the deployed checkout at home, best-effort."""
        if not shutil.which("git"):
            return None, None
        commit = tag = None
        try:
            commit = subprocess.run(
                ["git", "-C", str(self._home), "rev-parse", "HEAD"],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip() or None
            tag = subprocess.run(
                ["git", "-C", str(self._home), "describe", "--tags", "--always"],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip() or None
        except (subprocess.SubprocessError, OSError):
            pass
        return commit, tag


# ---------------------------------------------------------------- systemd / process


class SystemdReader:
    """Read-only systemd unit state via ``systemctl show`` (no control operations)."""

    _PROPS = (
        "ActiveState,SubState,MainPID,NRestarts,ExecMainStartTimestampMonotonic,"
        "ExecMainStatus,Result,ActiveEnterTimestampMonotonic"
    )

    def __init__(self) -> None:
        self._available = shutil.which("systemctl") is not None

    def show(self, unit: str) -> dict[str, str]:
        if not self._available:
            raise SourceUnavailable("systemctl not available")
        try:
            proc = subprocess.run(
                ["systemctl", "show", f"{unit}.service", "--property", self._PROPS, "--no-pager"],
                capture_output=True, text=True, timeout=6,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise SourceUnavailable(f"systemctl failed: {type(exc).__name__}") from exc
        out: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            if "=" in line:
                k, _, v = line.partition("=")
                out[k] = v
        return out

    @staticmethod
    def pid_uptime_seconds(pid: int) -> Optional[int]:
        try:
            with open("/proc/uptime", "r", encoding="utf-8") as handle:
                sys_uptime = float(handle.read().split()[0])
            clk_tck = os.sysconf("SC_CLK_TCK")
            with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as handle:
                starttime = int(handle.read().split()[21])
            return int(sys_uptime - (starttime / clk_tck))
        except (OSError, ValueError, IndexError):
            return None

    @staticmethod
    def pid_rss_bytes(pid: int) -> Optional[int]:
        try:
            with open(f"/proc/{pid}/statm", "r", encoding="utf-8") as handle:
                rss_pages = int(handle.read().split()[1])
            return rss_pages * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            return None


# --------------------------------------------------------------- journald streaming


class JournaldSource:
    """Historical + follow access to a unit's journald output (read-only).

    Requires the gateway user to be able to read the journal (the ``ubuntu`` deploy
    user is in ``adm``). Lines are redacted before they leave the process.
    """

    def __init__(self, unit: str) -> None:
        self._unit = f"{unit}.service"
        self._available = shutil.which("journalctl") is not None

    def available(self) -> bool:
        return self._available

    def history(self, lines: int = 300, since: Optional[str] = None) -> list[dict[str, Any]]:
        if not self._available:
            raise SourceUnavailable("journalctl not available")
        cmd = ["journalctl", "-u", self._unit, "-o", "json", "--no-pager", "-n", str(int(lines))]
        if since:
            cmd += ["--since", since]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
        except (subprocess.SubprocessError, OSError) as exc:
            raise SourceUnavailable(f"journalctl failed: {type(exc).__name__}") from exc
        return [self._parse(line) for line in proc.stdout.splitlines() if line.strip()]

    def follow_command(self, after_cursor: Optional[str], lines: int = 50) -> list[str]:
        """Build a ``journalctl -f`` command for streaming (used by the WS layer)."""
        cmd = ["journalctl", "-u", self._unit, "-o", "json", "--no-pager", "-f"]
        if after_cursor:
            cmd += [f"--after-cursor={after_cursor}"]
        else:
            cmd += ["-n", str(int(lines))]
        return cmd

    @staticmethod
    def _parse(raw: str) -> dict[str, Any]:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return {"message": redact(raw), "cursor": None, "ts_ns": None}
        return JournaldSource.normalize(obj)

    @staticmethod
    def normalize(obj: dict[str, Any]) -> dict[str, Any]:
        msg = obj.get("MESSAGE")
        if isinstance(msg, list):  # byte-array form
            try:
                msg = bytes(msg).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                msg = str(msg)
        realtime = obj.get("__REALTIME_TIMESTAMP")
        ts_ns = int(realtime) * 1000 if realtime and str(realtime).isdigit() else None
        return {
            "message": redact(msg or ""),
            "identifier": obj.get("SYSLOG_IDENTIFIER"),
            "pid": obj.get("_PID"),
            "priority": obj.get("PRIORITY"),
            "cursor": obj.get("__CURSOR"),
            "ts_ns": ts_ns,
        }
