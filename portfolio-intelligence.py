#!/usr/bin/env python3
"""Standalone research prototype. No order execution. Python 3.10+."""

import argparse, hashlib, json, time, re, os
from scipy.stats import norm
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlsplit, urljoin
from urllib.robotparser import RobotFileParser
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.covariance import LedoitWolf
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
import requests
from bs4 import BeautifulSoup

UA = "PortfolioResearchBot/1.0"
BENCH = "SPY"
# Edit these settings directly; no command-line arguments are required.
ROOT = Path(__file__).resolve().parent
CAPITAL = 10000
ALIASES = {
    "QQQ": ["Invesco QQQ", "Nasdaq 100"],
    "NVDA": ["Nvidia"],
    "MSFT": ["Microsoft"],
    "AAPL": ["Apple Inc."],
    "AMZN": ["Amazon"],
    "GOOGL": ["Alphabet", "Google"],
    "META": ["Meta Platforms"],
    "TSLA": ["Tesla"],
    "AVGO": ["Broadcom"],
    "JPM": ["JPMorgan"],
    "XOM": ["Exxon Mobil"],
    "V": ["Visa Inc."],
    "UNH": ["UnitedHealth"],
    "COST": ["Costco"],
    "LLY": ["Eli Lilly"],
    "AMD": ["Advanced Micro Devices"],
    "PLTR": ["Palantir"],
    "GLD": ["SPDR Gold Shares"],
    "TLT": ["iShares 20+ Year Treasury Bond"],
    "IWM": ["Russell 2000"],
}
DEFAULT_URLS = [
    "https://www.cnn.com/markets/fear-and-greed",
    "https://www.cnn.com/markets",
    *[
        "https://www.marketwatch.com/market-data" + x
        for x in [
            "",
            "/us?mod=market-data-center",
            "/rates?mod=u.s.-market-data",
            "/futures?mod=rates-market-data",
        ]
    ],
    *[
        "https://finance.yahoo.com/markets/" + x
        for x in [
            "stocks/most-active/",
            "stocks/trending/",
            "stocks/gainers/",
            "stocks/unusual-volume-stocks/?start=0&count=100",
            "stocks/highest-revenue-stocks/",
            "stocks/oversold-stocks/?start=0&count=100",
            "stocks/pink-sheet-stocks/?start=0&count=100",
            "options/most-active/?start=0&count=100",
            "commodities/",
            "bonds/",
            "etfs/most-active/?start=0&count=100",
            "world-indices/",
            "options/highest-open-interest/?start=0&count=100",
            "options/highest-implied-volatility/",
        ]
    ],
    "https://finance.yahoo.com/markets/live/stock-market-today-dow-sp-500-rise-nasdaq-falls-as-nvidia-shares-sink-185835779.html",
    "https://finance.yahoo.com/topic/futures-derivatives/",
    "https://finance.yahoo.com/topic/magnificent-7/",
    "https://markets.businessinsider.com/index/dow_jones",
    "https://www.wsj.com/market-data/stocks",
    "https://www.google.com/finance",
    "https://www.google.com/finance/earnings",
    *[
        "https://www.barchart.com/" + x
        for x in "stocks stocks/signals/top-bottom stocks/signals/direction-strength stocks/signals/direction stocks/sectors/industry-performance stocks/top-100-stocks stocks/market-performance stocks/most-active/volume-advances stocks/signals/new-recommendations stocks/indices/volatility stocks/pre-market-trading stocks/post-market-trading stocks/earnings-within-7-days economy/overview stocks/sectors/stocks-by-sector stocks/performance/percent-change/advances stocks/performance/five-day-gainers/advances?gainers=three_day stocks/performance/five-day-gainers/advances?gainers=four_day stocks/performance/five-day-gainers/advances?gainers=five_day stocks/indices/commodity options/unusual-activity/stocks options/long-call-options-screener options/volume-change/stocks options/options-percent-change/increase options/income-strategies/naked-puts options/volume-leaders/stocks futures/most-active/all futures/heat-map futures/long-term-trends futures futures/single-stock-futures futures/micro-contracts news news/financials/stock-market news/etfs news/financials/interest-rates news/options-news news/dividends news/financials investing-ideas/top-performing-stocks investing-ideas/top-trending-tickers investing-ideas/insider-trading-activity investing-ideas/politician-insider-trading investing-ideas/bullish-moving-averages/stocks investing-ideas/breakout-reversals/bullish investing-ideas/candlestick-patterns/stocks investing-ideas/candlestick-patterns/etfs investing-ideas/penny-stocks investing-ideas/12-26-9D-eMacd-indicator/stocks investing-ideas/warren-buffett-stocks investing-ideas/under-10-stocks/top investing-ideas/up-trending/stocks investing-ideas/best-dividend/stocks investing-ideas/dividend-kings investing-ideas/quantum-computing investing-ideas/standout-stocks investing-ideas/rsi-bullish-divergence/stocks etfs-funds/volume-leaders/advances etfs-funds/signals/top-bottom etfs-funds/signals/direction etfs-funds/signals/direction-strength etfs-funds/top-dividends-etfs etfs-funds/top-100-etfs".split()
    ],
]

# Public-page extraction adapters. No private endpoints or access-control bypass.
ADAPTERS = {
    "cnn.com": ("[data-testid*=fear]", "table", "article"),
    "marketwatch.com": ("table", "bg-quote", "article"),
    "finance.yahoo.com": ("table", "[data-symbol]", "article"),
    "barchart.com": ("table", "[data-symbol]", "article"),
    "markets.businessinsider.com": ("table", "article"),
    "wsj.com": ("table", "article"),
    "www.google.com": ("[data-symbol]", "table", "article"),
}


def extract_structured(soup, url, stamp):
    host = urlsplit(url).hostname
    domain = next((d for d in ADAPTERS if host == d or host.endswith("." + d)), None)
    if domain is None:
        return []
    rows = []
    for selector in ADAPTERS[domain]:
        for node in soup.select(selector):
            if node.name == "table":
                headers = [x.get_text(" ", strip=True) for x in node.select("thead th")]
                for tr in node.select("tr"):
                    cells = [x.get_text(" ", strip=True) for x in tr.select("td")]
                    if not cells:
                        continue
                    fields = (
                        dict(zip(headers, cells)) if len(headers) == len(cells) else {}
                    )
                    symbol = next(
                        (
                            v
                            for k, v in fields.items()
                            if k.lower() in ("symbol", "ticker")
                        ),
                        "",
                    )
                    rows.append(
                        dict(
                            url=url,
                            available_at=stamp,
                            kind="table",
                            symbol=symbol,
                            fields=fields,
                            cells=cells,
                        )
                    )
            else:
                rows.append(
                    dict(
                        url=url,
                        available_at=stamp,
                        kind=selector,
                        symbol=node.get("data-symbol", ""),
                        text=node.get_text(" ", strip=True)[:2000],
                    )
                )
    return rows


def alpaca_prices(symbols):
    key = os.getenv("APCA_API_KEY_ID") or os.getenv("ALPACA_API_KEY")
    secret = os.getenv("APCA_API_SECRET_KEY") or os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Alpaca credentials missing")
    end = pd.Timestamp.now(tz="UTC").normalize()
    start = end - pd.Timedelta(days=1100)
    records = []
    for i in range(0, len(symbols), 50):
        params = dict(
            symbols=",".join(symbols[i : i + 50]),
            timeframe="1Day",
            start=start.isoformat(),
            end=end.isoformat(),
            adjustment="all",
            feed=os.getenv("ALPACA_DATA_FEED", "iex"),
            limit=10000,
        )
        while True:
            response = requests.get(
                "https://data.alpaca.markets/v2/stocks/bars",
                params=params,
                headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
                timeout=40,
            )
            response.raise_for_status()
            payload = response.json()
            for ticker, bars in payload.get("bars", {}).items():
                records.extend((ticker, b["t"], b["c"]) for b in bars)
            token = payload.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
    if not records:
        raise RuntimeError("Alpaca returned no bars")
    frame = pd.DataFrame(records, columns=["ticker", "date", "close"])
    frame["date"] = (
        pd.to_datetime(frame.date, utc=True)
        .dt.tz_convert("America/New_York")
        .dt.tz_localize(None)
        .dt.normalize()
    )
    return frame.pivot(index="date", columns="ticker", values="close").sort_index()


def paired_alpha(a, b, block=21, reps=2000):
    d = (a - b).dropna().to_numpy()
    n = len(d)
    if n < 126:
        return {"status": "insufficient_history", "n": n}
    rng = np.random.default_rng(42)
    offsets = np.arange(block)
    draws = []
    for _ in range(reps):
        idx = (rng.integers(0, n, size=int(np.ceil(n / block)))[:, None] + offsets) % n
        draws.append(d[idx.ravel()[:n]].mean() * 252)
    lo, hi = np.quantile(draws, [0.025, 0.975])
    return {
        "status": "exploratory",
        "n": n,
        "annualized_mean_difference": float(d.mean() * 252),
        "ci95": [float(lo), float(hi)],
        "positive_ci": bool(lo > 0),
    }


def download_prices(aliases, out):
    try:
        p = alpaca_prices(list(dict.fromkeys([BENCH, *aliases])))
        provider = "alpaca"
    except Exception as exc:
        print(
            f"Alpaca unavailable ({type(exc).__name__}); trying Yahoo historical data"
        )
        import yfinance as yf

        raw = yf.download(
            [BENCH, *aliases],
            period="3y",
            auto_adjust=True,
            progress=False,
            threads=False,
        )
        if raw.empty:
            raise RuntimeError("Market data unavailable; no portfolio generated")
        p = raw["Close"].sort_index().dropna(axis=1, how="all")
        provider = "yahoo"
    (out / "price_provider.json").write_text(json.dumps({"provider": provider}))
    # Exclude current potentially incomplete session.
    p = p[p.index.date < datetime.now(timezone.utc).date()]
    p = p.dropna(axis=1)
    missing = sorted(set([BENCH, *aliases]) - set(p.columns))
    (out / "excluded_tickers.json").write_text(json.dumps(missing))
    p.to_csv(out / "prices.csv")
    return p


def acquire(urls, out):
    """Public HTML only; fail closed on robots errors, never bypass access controls."""
    session = requests.Session()
    session.headers["User-Agent"] = UA
    robots = {}
    records = []
    docs = []
    structured = []
    for url in dict.fromkeys(urls):
        row = {"url": url, "collected_at": datetime.now(timezone.utc).isoformat()}
        try:
            p = urlsplit(url)
            origin = f"{p.scheme}://{p.netloc}"
            if p.scheme != "https":
                raise ValueError("HTTPS required")
            if origin not in robots:
                r = session.get(
                    origin + "/robots.txt", timeout=15, allow_redirects=False
                )
                r.raise_for_status()
                if r.status_code != 200:
                    raise ValueError("robots unavailable")
                rp = RobotFileParser()
                rp.parse(r.text.splitlines())
                robots[origin] = rp
            rp = robots[origin]
            if not rp.can_fetch(UA, url):
                raise ValueError("robots disallows access")
            time.sleep(max(2, rp.crawl_delay(UA) or 0))
            print(f"[FETCH] {url}", flush=True)
            r = session.get(
                url,
                timeout=(4, 8),
                allow_redirects=False
            )
            print(f"[HTTP {r.status_code}] {url}", flush=True)
            r.raise_for_status()
            if r.status_code != 200:
                raise ValueError("redirect or non-200 response")
            if "html" not in r.headers.get("Content-Type", ""):
                raise ValueError("not HTML")
            digest = hashlib.sha256(r.content).hexdigest()
            (out / f"{digest}.html").write_bytes(r.content)
            soup = BeautifulSoup(r.content, "html.parser")
            extracted = extract_structured(soup, url, row["collected_at"])
            structured.extend(extracted)
            row.update(
                status="fetched" if extracted else "no_structured_data",
                sha256=digest,
                structured_count=len(extracted),
            )
            # Only explicit article elements; no inference from navigation text.
            for article in soup.select("article"):
                title = article.find(["h1", "h2", "h3"])
                stamp = article.find("time")
                if not title or not stamp or not stamp.get("datetime"):
                    continue
                link = article.find("a", href=True)
                docs.append(
                    dict(
                        text=article.get_text(" ", strip=True),
                        title=title.get_text(" ", strip=True),
                        published_at=stamp["datetime"],
                        collected_at=row["collected_at"],
                        url=urljoin(url, link["href"]) if link else url,
                        source=p.hostname,
                    )
                )
        except Exception as e:
            row.update(status="unavailable", error=str(e))
        records.append(row)
    pd.DataFrame(records).to_csv(out / "sources.csv", index=False)
    (out / "structured.json").write_text(json.dumps(structured, indent=2))
    return docs


def nlp(docs, aliases, asof):
    if not docs:
        return pd.DataFrame(columns=["ticker", "available_at", "signal"])
    from transformers import pipeline
    from sentence_transformers import SentenceTransformer
    import torch

    device = (
        "mps"
        if torch.backends.mps.is_available()
        else "cuda" if torch.cuda.is_available() else "cpu"
    )
    model = pipeline(
        "text-classification",
        model="ProsusAI/finbert",
        device=device,
        top_k=None,
        truncation=True,
    )
    encoder = SentenceTransformer(
        "sentence-transformers/all-MiniLM-L6-v2", device=device
    )
    d = pd.DataFrame(docs)
    d["published_at"] = pd.to_datetime(d.published_at, utc=True, errors="coerce")
    d["collected_at"] = pd.to_datetime(d.collected_at, utc=True, errors="coerce")
    d = d.dropna(subset=["published_at", "collected_at"])
    d["available_at"] = d[["published_at", "collected_at"]].max(axis=1)
    d = d[d.available_at <= asof].sort_values("available_at")
    if d.empty:
        return pd.DataFrame(columns=["ticker", "available_at", "signal"])
    rows = []
    seen = []
    for item in d.itertuples():
        for ticker, names in aliases.items():
            # Score only sentences mentioning the entity, not entire market roundups.
            pattern = (
                r"(?<!\w)(?:" + "|".join(re.escape(x) for x in names) + r")(?!\w)"
                if names
                else r"(?!)"
            )
            sentences = [
                s
                for s in re.split(r"(?<=[.!?])\s+", item.text)
                if re.search(pattern, s, re.I)
            ]
            if not sentences:
                continue
            txt = " ".join(sentences)[:4000]
            emb = encoder.encode(txt, normalize_embeddings=True)
            prior = [v for t, v in seen if t == ticker]
            similarity = max([float(v @ emb) for v in prior], default=0)
            if similarity >= 0.95:
                continue
            seen.append((ticker, emb))
            result = model(txt)[0]
            probs = {x["label"].lower(): x["score"] for x in result}
            rows.append(
                dict(
                    ticker=ticker,
                    available_at=item.available_at,
                    signal=(probs.get("positive", 0) - probs.get("negative", 0))
                    * max(0, 1 - similarity),
                    url=item.url,
                    novelty=1 - similarity,
                )
            )
    return pd.DataFrame(
        rows, columns=["ticker", "available_at", "signal", "url", "novelty"]
    )


def features(prices):
    r = prices.pct_change(fill_method=None)
    f = {}
    for t in prices:
        if t == BENCH:
            continue
        p = prices[t]
        x = pd.DataFrame(index=p.index)
        for k in (5, 20, 63, 126):
            x[f"mom{k}"] = p.pct_change(k, fill_method=None) - prices[BENCH].pct_change(
                k, fill_method=None
            )
        x["vol"] = r[t].rolling(21).std()
        x["trend"] = p / p.rolling(50).mean() - 1
        x["reversal"] = -p.pct_change(5, fill_method=None)
        x["beta"] = r[t].rolling(63).cov(r[BENCH]) / r[BENCH].rolling(63).var()
        x["target"] = p.shift(-5) / p - prices[BENCH].shift(-5) / prices[BENCH]
        x["ticker"] = t
        f[t] = x
    return pd.concat(f.values()).replace([np.inf, -np.inf], np.nan).sort_index()


def forecast(panel, date, tickers, dates):
    i = dates.get_loc(date)
    cutoff = dates[i - 5]
    cols = [c for c in panel if c not in ("target", "ticker")]
    train = panel.loc[panel.index <= cutoff].dropna()
    test = panel.loc[panel.index == date].set_index("ticker").reindex(tickers)
    if len(train) < 100 or test[cols].isna().any().any():
        raise ValueError("insufficient complete training/features")
    a = Ridge(alpha=10).fit(train[cols], train.target)
    b = HistGradientBoostingRegressor(
        max_iter=80, max_leaf_nodes=8, l2_regularization=5, random_state=42
    ).fit(train[cols], train.target)
    return 0.5 * (a.predict(test[cols]) + b.predict(test[cols])) / 5


def optimize(history, views, previous, risk, cap=0.15):
    r = history.to_numpy()
    n = r.shape[1]
    cov = LedoitWolf().fit(r).covariance_
    prior = r.mean(axis=0) * 0.25
    # Absolute views with diagonal uncertainty; all units daily.
    tau = 0.05
    omega = np.diag(np.maximum(np.diag(cov) * 0.25, 1e-8))
    A = np.linalg.inv(tau * cov + np.eye(n) * 1e-10)
    B = np.linalg.inv(omega)
    mu = np.linalg.solve(A + B, A @ prior + B @ views)

    # Empirical CVaR with auxiliary VaR variable, cash allowed.
    def objective(z):
        w = z[:-1]
        q = z[-1]
        losses = -r @ w
        cvar = q + np.maximum(losses - q, 0).mean() / 0.05
        return (
            -mu @ w
            + risk * (w @ cov @ w)
            + risk * 0.1 * cvar
            + 0.0005 * np.abs(w - previous).sum()
        )

    result = minimize(
        objective,
        np.r_[np.zeros(n), 0.0],
        method="SLSQP",
        bounds=[(0, cap)] * n + [(-1, 1)],
        constraints=[{"type": "ineq", "fun": lambda z: 1 - z[:-1].sum()}],
        options={"maxiter": 300, "ftol": 1e-10},
    )
    if not result.success or result.x[:-1].sum() > 1 + 1e-6:
        raise RuntimeError(result.message)
    return result.x[:-1]


def metrics(r):
    wealth = (1 + r).cumprod()
    dd = wealth / wealth.cummax().clip(lower=1) - 1
    return dict(
        cagr=float(wealth.iloc[-1] ** (252 / len(r)) - 1),
        sharpe=float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else None,
        max_drawdown=float(dd.min()),
        total_return=float(wealth.iloc[-1] - 1),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--prices")
    ap.add_argument("--urls")
    ap.add_argument("--aliases")
    ap.add_argument("--documents")
    ap.add_argument("--out", default=str(ROOT / "portfolio_output"))
    ap.add_argument("--capital", type=float, default=CAPITAL)
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--nlp", action="store_true")
    args = ap.parse_args()
    import sys

    automatic = len(sys.argv) == 1
    if automatic:
        args.nlp = True
        args.backtest = True
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    aliases = json.loads(Path(args.aliases).read_text()) if args.aliases else ALIASES
    docs = []
    if args.urls or automatic:
        docs = acquire(
            (
                [
                    x.strip()
                    for x in Path(args.urls).read_text().splitlines()
                    if x.strip() and not x.startswith("#")
                ]
                if args.urls
                else DEFAULT_URLS
            ),
            out,
        )
    # Current screener discoveries are not inserted into historical backtests.
    p = (
        pd.read_csv(args.prices, index_col=0, parse_dates=True).sort_index()
        if args.prices
        else download_prices(aliases, out)
    )
    p = p.apply(pd.to_numeric, errors="raise")
    if (
        BENCH not in p
        or len(p) < 300
        or p.shape[1] < 2
        or p.index.has_duplicates
        or p.isna().any().any()
        or (p <= 0).any().any()
    ):
        raise ValueError(
            "Need SPY and candidate columns, >=300 unique complete positive adjusted daily prices"
        )
    if args.capital <= 0:
        raise ValueError("capital must be positive")
    tickers = p.columns.drop(BENCH)
    panel = features(p)
    returns = p.pct_change(fill_method=None)
    archive = out / "documents.json"
    if automatic and archive.exists():
        docs = json.loads(archive.read_text()) + docs
    docs = list(
        {(d["url"], d["published_at"], d["text"]): d for d in reversed(docs)}.values()
    )
    archive.write_text(json.dumps(docs, indent=2))
    if args.documents:
        docs.extend(json.loads(Path(args.documents).read_text()))
    signals = pd.DataFrame(columns=["ticker", "available_at", "signal"])
    if args.nlp:
        signals = nlp(docs, aliases, pd.Timestamp.now(tz="UTC"))
        signals.to_csv(out / "nlp_signals.csv", index=False)
        if signals.empty:
            print("WARNING: no usable NLP signals; quantitative-only results")

    # NLP is an explicitly experimental live overlay, not a calibrated return forecast.
    def views(date, overlay=False, live=False):
        v = forecast(panel, date, tickers, p.index)
        if overlay and not signals.empty:
            # Daily close cutoff conservatively uses midnight UTC of price date.
            cutoff = (
                pd.Timestamp(date).tz_localize("UTC")
                if pd.Timestamp(date).tzinfo is None
                else pd.Timestamp(date).tz_convert("UTC")
            )
            if live:
                cutoff = pd.Timestamp.now(tz="UTC")
            s = signals[signals.available_at <= cutoff].copy()
            age = (cutoff - s.available_at).dt.total_seconds() / 86400
            s["decayed"] = s.signal * 2 ** (-age / 3)
            v += (
                0.0005
                * s.groupby("ticker")
                .decayed.sum()
                .reindex(tickers, fill_value=0)
                .clip(-1, 1)
                .to_numpy()
            )
        return v

    report = {}
    series_by_key = {}
    for name, risk in [
        ("aggressive", 0.3),
        ("growth", 1.0),
        ("balanced", 3.0),
        ("defensive", 8.0),
    ]:
        w = optimize(
            returns[tickers].iloc[-126:],
            views(p.index[-1], args.nlp, live=True),
            np.zeros(len(tickers)),
            risk,
        )
        pd.DataFrame(
            {
                "ticker": [*tickers, "CASH"],
                "weight": np.r_[w, 1 - w.sum()],
                "dollars": np.r_[w, 1 - w.sum()] * args.capital,
            }
        ).to_csv(out / f"{name}.csv", index=False)
        if args.backtest:
            # Signal at close, execute at next close; returns start following close.
            for overlay in (
                [False, True] if args.nlp and not signals.empty else [False]
            ):
                w = np.zeros(len(tickers))
                daily = []
                dates = []
                pending = None
                for i in range(253, len(p)):
                    rr = returns[tickers].iloc[i].to_numpy()
                    gross = float(w @ rr)
                    w = w * (1 + rr) / (1 + gross)
                    cost = 0.0
                    if pending is not None:
                        cost = 0.001 * np.abs(pending - w).sum()
                        w = pending
                        pending = None
                    daily.append((1 + gross) * (1 - cost) - 1)
                    dates.append(p.index[i])
                    if (i - 253) % 21 == 0 and i + 1 < len(p):
                        pending = optimize(
                            returns[tickers].iloc[i - 125 : i + 1],
                            views(p.index[i], overlay),
                            w,
                            risk,
                        )
                series = pd.Series(daily, index=dates)
                key = name + ("_nlp" if overlay else "_quant")
                series.to_csv(out / f"{key}_backtest.csv")
                report[key] = metrics(series)
                series_by_key[key] = series
    if args.backtest:
        report["SPY"] = metrics(returns[BENCH].iloc[253:])
    comparisons = {}
    for name in ("aggressive", "growth", "balanced", "defensive"):
        a = series_by_key.get(name + "_nlp")
        b = series_by_key.get(name + "_quant")
        if a is None or b is None:
            comparisons[name] = {"status": "no_paired_nlp_backtest"}
            continue
        if signals.empty or signals.available_at.min() > pd.Timestamp(
            a.index[-1], tz="UTC"
        ):
            comparisons[name] = {"status": "no_point_in_time_nlp_history"}
            continue
        first = signals.available_at.min().tz_convert("UTC").tz_localize(
            None
        ).normalize() + pd.Timedelta(days=1)
        comparisons[name] = paired_alpha(
            a.loc[a.index >= first], b.loc[b.index >= first]
        )
    (out / "alpha_validation.json").write_text(json.dumps(comparisons, indent=2))
    (out / "metrics.json").write_text(json.dumps(report, indent=2))
    print(f"Research outputs: {out}")


if __name__ == "__main__":
    main()
