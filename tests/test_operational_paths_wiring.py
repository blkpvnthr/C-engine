"""M8.1/M8.3 (#3,#4,#6): every mutable/shared path site is routed through the
operational root, writer and readers agree, and nothing is written inside the
immutable source/release directory when an operational root is configured.

These run the real modules in SUBPROCESSES so module-level path constants are
captured under a freshly-set CENGINE_OPERATIONAL_ROOT — i.e. exactly as a staged
release behaves, WITHOUT relying on any pytest configuration (M8.3 #9)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent


def _probe(snippet: str, operational_root: str | None) -> dict:
    """Run `snippet` in a clean subprocess rooted at the worktree; it must print one
    JSON object. Optionally set CENGINE_OPERATIONAL_ROOT (as a staged release would)."""
    env = dict(os.environ)
    env.pop("CENGINE_OPERATIONAL_ROOT", None)
    if operational_root is not None:
        env["CENGINE_OPERATIONAL_ROOT"] = operational_root
    prog = (
        "import json\n"
        "import trade\n"                  # trade's top-of-file bootstrap drops the editable finder
        "import operational_paths, universe\n"
        "from market_scan import scanner\n"
        "from cengine.dynamic_universe import baseline\n"
        + snippet
    )
    out = subprocess.run([sys.executable, "-c", prog], cwd=str(WORKTREE), env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, f"subprocess failed:\nSTDOUT{out.stdout}\nSTDERR{out.stderr}"
    return json.loads(out.stdout.strip().splitlines()[-1])


_EMIT = (
    "print(json.dumps({\n"
    "  'source_root': str(operational_paths.SOURCE_ROOT),\n"
    "  'operational_root': str(operational_paths.OPERATIONAL_ROOT),\n"
    "  'universe_universe_txt': str(universe.UNIVERSE_TXT),\n"
    "  'trade_universe_path': str(trade.UNIVERSE_PATH),\n"
    "  'scanner_default_universe': str(scanner.DEFAULT_UNIVERSE_PATH),\n"
    "  'scanner_live_context': str(scanner._live_context_path('paper')),\n"
    "  'baseline_txt': str(baseline.BASELINE_TXT),\n"
    "  'membership_cache': str(operational_paths.operational_path('data','membership_snapshot.json')),\n"
    "  'warmup_progress': str(operational_paths.operational_path('data','warmup_progress.json')),\n"
    "  'reports': str(operational_paths.operational_path('reports')),\n"
    "}))\n"
)


def test_backward_compatible_paths_equal_source_root_without_override():
    # M8.3 #1: no override -> every path is exactly where it is today (source tree).
    r = _probe(_EMIT, operational_root=None)
    assert r["operational_root"] == r["source_root"]
    assert r["universe_universe_txt"] == str(Path(r["source_root"]) / "universe.txt")
    assert r["membership_cache"] == str(Path(r["source_root"]) / "data" / "membership_snapshot.json")


def test_writer_and_readers_agree_on_universe_path():
    # M8.3 #3: the scanner publishes and the engine reads the SAME universe.txt.
    r = _probe(_EMIT, operational_root=None)
    assert (r["universe_universe_txt"] == r["trade_universe_path"]
            == r["scanner_default_universe"])


def test_all_mutable_paths_follow_the_operational_root(tmp_path):
    # M8.3 #2/#4: with an explicit operational root every mutable/shared path moves there.
    opsroot = str(tmp_path / "op")
    r = _probe(_EMIT, operational_root=opsroot)
    resolved = str(Path(opsroot).resolve())
    assert r["operational_root"] == resolved
    for key in ("universe_universe_txt", "trade_universe_path", "scanner_default_universe",
                "scanner_live_context", "baseline_txt", "membership_cache",
                "warmup_progress", "reports"):
        assert r[key].startswith(resolved), f"{key}={r[key]} not under operational root"


def test_no_mutable_path_is_written_inside_the_source_release_dir(tmp_path):
    # M8.3 #6: when source and operational roots differ, NOTHING resolves inside the
    # immutable source/release directory -> the release needs no runtime writes.
    opsroot = str(tmp_path / "op")
    r = _probe(_EMIT, operational_root=opsroot)
    src = r["source_root"]
    assert r["source_root"] != r["operational_root"]
    for key in ("universe_universe_txt", "scanner_live_context", "baseline_txt",
                "membership_cache", "warmup_progress", "reports"):
        assert not r[key].startswith(src), f"{key}={r[key]} would write inside the release"


def test_per_account_state_and_ownership_remain_isolated():
    # M8.3 #5: the operational-root change must NOT collapse per-account state into a
    # shared path. account01 vs account02 resolve to distinct journal/state/market-data/
    # lock locations, and those locations are governed by the per-account *2 env scheme —
    # independent of CENGINE_OPERATIONAL_ROOT (which this refactor deliberately leaves out
    # of the per-account runtime paths).
    from cengine.instance_config import resolve_instance_config

    env = {
        "ALPACA_API_KEY": "k1", "ALPACA_SECRET_KEY": "s1",
        "ALPACA_API_KEY2": "k2", "ALPACA_SECRET_KEY2": "s2",
        "CENGINE_OPERATIONAL_ROOT": "/some/immutable/release",  # must not leak into these
    }
    a1 = resolve_instance_config("account01", env)
    a2 = resolve_instance_config("account02", env)

    assert a1.journal_path != a2.journal_path
    assert a1.state_dir != a2.state_dir
    assert a1.market_data_root != a2.market_data_root
    assert a1.ownership_lock_dir != a2.ownership_lock_dir
    assert "account02" in a2.journal_path and "account02" in a2.state_dir
    # The per-account runtime paths do not inherit the operational-root override.
    for p in (a1.journal_path, a2.journal_path, a1.state_dir, a2.state_dir,
              a1.ownership_lock_dir, a2.ownership_lock_dir):
        assert "/some/immutable/release" not in p


def test_canonical_universe_round_trip_under_operational_root(tmp_path):
    # M8.3 #3: a published universe update is visible to the reader through the
    # operational root (write via write_canonical_universe, read via load_canonical_universe).
    opsroot = tmp_path / "op"
    opsroot.mkdir()
    snippet = (
        "syms = universe.write_canonical_universe(['SPY','QQQ','AAPL'])\n"
        "back = universe.load_canonical_universe()\n"
        "print(json.dumps({'written': syms, 'read': back, "
        "'path': str(universe.UNIVERSE_TXT)}))\n"
    )
    r = _probe(snippet, operational_root=str(opsroot))
    assert r["read"] == ["SPY", "QQQ", "AAPL"]
    assert r["path"].startswith(str(opsroot.resolve()))
    assert (opsroot / "universe.txt").exists()  # the file really landed in the operational root
