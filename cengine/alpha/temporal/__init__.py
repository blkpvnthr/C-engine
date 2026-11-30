"""ATPI temporal mathematics (M9) — deterministic OHLCV geometry, candlestick patterns,
multiscale point-in-time sequences, and path-dependent / barrier outcome labelling.

See ``docs/atpi/baseline_assessment.md`` and the directive (M9.1–M9.2, M9.6).
All geometry has a deterministic CPU reference and explicit validity masks; nothing here
fabricates observations, and higher-timeframe features never consume post-decision data.
"""
