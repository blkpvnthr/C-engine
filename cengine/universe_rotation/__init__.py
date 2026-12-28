"""Fundamental-screen universe rotator.

Produces a trading universe of fixed leveraged-ETF anchors plus the top-N stocks that pass a
fundamental screen (market cap / P/E / EPS growth, cached) and are re-ranked every cycle by
intraday PnL% + volume and proximity to their 52-week high. Pure screen/rank logic lives in
``screener``; the engine-side periodic task lives in ``coordinator``; the yfinance data adapter
lives in ``yfinance_provider``. Default-off; wired through the trade.py composition root.
"""
