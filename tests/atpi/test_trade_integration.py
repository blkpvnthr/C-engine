"""M9.11 — integrated trade.py ATPI wiring + genuine cold-load inference (directive §1/§2).

Verifies the ATPI shadow layer is wired into the MarketEngine composition (detached tasks, teardown
cancellation, dashboard, fail-isolation) and that the shadow pipeline cold-loads registered models
and produces + journals genuine predictions. Shadow-only: no order path is touched.
"""
from __future__ import annotations

import glob as _glob
import inspect

import pytest

import trade


def test_marketengine_has_atpi_hooks():
    for m in ("_run_atpi_shadow", "_run_atpi_research", "_build_atpi_service",
              "_run_atpi_research_sync", "_atpi_dashboard_stats"):
        assert hasattr(trade.MarketEngine, m), m


def test_atpi_detached_and_teardown_wired():
    src_init = inspect.getsource(trade.MarketEngine.run)
    # created as DETACHED tasks and NOT added to the FIRST_COMPLETED `tasks` list
    assert "atpi-shadow" in src_init and "atpi-research" in src_init
    assert "self._atpi_task = asyncio.create_task" in src_init
    # teardown cancels them
    assert "atpi_task" in src_init and "atpi_research_task" in src_init


def test_atpi_gated_by_env_flag():
    src = inspect.getsource(trade.MarketEngine.__init__)
    assert 'os.environ.get("CENGINE_ATPI"' in src          # default-on, env-gated
    assert "self._atpi_enabled" in src


def test_atpi_research_sync_is_offsession_only():
    src = inspect.getsource(trade.MarketEngine._run_atpi_research)
    assert "is_regular_session" in src                      # research never runs during RTH
    src2 = inspect.getsource(trade.MarketEngine._build_atpi_service)
    # build has no order/broker surface references
    for forbidden in ("OrderManager", "router.submit", "venue.submit"):
        assert forbidden not in src2


_HAS_DATA = bool(_glob.glob("data/lakehouse/bronze/market_bars/**/*.parquet", recursive=True))


@pytest.mark.skipif(not _HAS_DATA, reason="local corpus not present")
def test_cold_load_from_registry_infers_and_journals(tmp_path):
    from cengine.alpha.temporal.runtime_service import ATPIRuntimeService
    from cengine.alpha.temporal.shadow_inference import ATPIShadowModel, Disposition
    from cengine.learning.supervised.mlx_models import mlx_is_available
    if not mlx_is_available():
        pytest.skip("MLX not available")
    model = ATPIShadowModel.from_registry(timeframe_horizon=12)
    if model.classifier is None or model.quantile is None:
        pytest.skip("no registered ATPI models")
    jp = tmp_path / "atpi_predictions.jsonl"
    svc = ATPIRuntimeService(symbols=["SPY", "AAPL"], model=model, journal_path=jp,
                             timeframe="5Min", max_symbols=10)
    summary = svc.run_once()
    assert summary["orders_submitted"] == 0                 # ATPI never submits orders
    assert summary["symbols_considered"] == 2
    # at least one genuine prediction journaled with a valid disposition
    assert summary["journaled"] >= 1
    valid = {d.value for d in Disposition}
    assert all(k in valid for k in summary["by_disposition"])
    assert jp.exists() and len(jp.read_text().strip().splitlines()) >= 1
