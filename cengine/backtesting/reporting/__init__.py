"""PF10 reporting: financial-metrics engine, equity schema/recorder, charts, and tear sheets.

Pure analytics over persisted simulation artifacts; isolated from the simulation hot path and from
live execution. Metrics are validated against independent deterministic fixtures.
"""
from __future__ import annotations

from . import charts, equity, metrics, schemas, tearsheet

__all__ = ["metrics", "schemas", "equity", "charts", "tearsheet"]
