"""Research-only portfolio optimizer. Alpaca market data only; no trading."""

import argparse

# Initial trust investment principal in US dollars. Edit this value before running.
INITIAL_PRINCIPAL = 150_000.00
OUTPUT_CSV = "irrevocable_trust_allocation.csv"
MAX_VOLATILITY = 0.12
COVARIANCE_SHRINKAGE = 0.20
SHORTFALL_PENALTY = 100.0
import numpy as np
import pandas as pd
import os
from pathlib import Path
from dotenv import load_dotenv
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from scipy.optimize import minimize, linprog

GROUPS = {
    "option_income": ["JEPI", "JEPQ", "SPYI", "QQQI", "DIVO", "GPIX", "GPIQ"],
    "dividend_growth": ["SCHD", "DGRO", "VIG", "VYM"],
    "growth": [
        "ASML",
        "AMAT",
        "TSM",
        "AAPL",
        "ANT",
        "NVDA",
        "MSFT",
        "GOOGL",
        "AMZN",
        "AVGO",
        "META",
        "AMD",
        "TSLA",
        "ADBE",
        "CRM",
        "INTC",
        "QCOM",
        "CSCO",
        "TXN",
        "ORCL",
        "VOO",
        "VGT",
        "XLK",
        "IWM",
        "QQQ",
        "SPY",
        "VTI",
        "SMH",
        "ARKK",
        "MMM",
        "NOC",
        "LMT",
        "BA",
        "RTX",
        "GD",
        "HII",
        "LHX",
        "ITW",
        "EMR",
        "HON",
        "GE",
        "CAT"
    ],
    "gold": ["GLD"],
    "bdc": ["MAIN", "ARCC", "OBDC", "BXSL"],
    "reit": ["O", "VICI", "WPC", "VNQ"],
    "reserve": ["SGOV", "BIL"],
}
CAPS = {
    "option_income": 0.40,
    "dividend_growth": 0.40,
    "growth": 0.55,
    "bdc": 0.20,
    "reit": 0.15,
    "reserve": 0.20,
    "gold": 0.08,
}
GROWTH_MIN = 0.20
GROWTH_POSITION_MAX = 0.05
SEMICONDUCTOR_MAX = 0.20
SEMICONDUCTORS = {"ASML", "AMAT", "TSM", "NVDA", "AVGO", "AMD"}


def pages(session, path, params):
    params = dict(params)
    seen = set()
    while True:
        response = session.get(
            "https://data.alpaca.markets" + path, params=params, timeout=45
        )
        response.raise_for_status()
        payload = response.json()
        yield payload
        token = payload.get("next_page_token")
        if not token:
            break
        if token in seen:
            raise RuntimeError("Repeated pagination token")
        seen.add(token)
        params["page_token"] = token


def acquire(a):
    key = os.getenv("APCA_API_KEY_ID") or os.getenv("ALPACA_API_KEY")
    secret = os.getenv("APCA_API_SECRET_KEY") or os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise SystemExit("Set APCA_API_KEY_ID and APCA_API_SECRET_KEY.")
    groups = {s: g for g, ss in GROUPS.items() for s in ss}
    end = pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(
        None
    ) - pd.Timedelta(days=1)
    start = end - pd.DateOffset(years=a.years) - pd.Timedelta(days=14)
    cutoff = end - pd.Timedelta(days=365)
    with requests.Session() as session:
        session.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
        session.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=5,
                    backoff_factor=1,
                    status_forcelist=[429, 500, 502, 503, 504],
                    allowed_methods=["GET"],
                )
            ),
        )

        def bars(adjustment):
            records = {s: [] for s in groups}
            for page in pages(
                session,
                "/v2/stocks/bars",
                dict(
                    symbols=",".join(groups),
                    timeframe="1Day",
                    start=str(start.date()),
                    end=str(end.date()),
                    adjustment=adjustment,
                    feed=a.feed,
                    limit=10000,
                ),
            ):
                for s, rows in page["bars"].items():
                    if s in records:
                        records[s].extend(rows)
            result = {}
            for s, rows in records.items():
                if not rows:
                    continue
                frame = pd.DataFrame(rows)
                idx = (
                    pd.to_datetime(frame.t, utc=True)
                    .dt.tz_convert("America/New_York")
                    .dt.tz_localize(None)
                    .dt.normalize()
                )
                series = pd.Series(
                    frame.c.to_numpy(dtype=float), index=idx
                ).sort_index()
                result[s] = series[~series.index.duplicated(keep="last")]
            return result

        prices, adjusted = bars("split"), bars("all")
        cash = {s: 0.0 for s in groups}
        seen = set()
        splits = set()
        # Query by process date with a buffer for advance announcements.
        for page in pages(
            session,
            "/v1/corporate-actions",
            dict(
                symbols=",".join(groups),
                types="cash_dividend,forward_split,reverse_split,unit_split",
                start=str((cutoff - pd.Timedelta(days=365)).date()),
                end=str(end.date()),
                limit=1000,
            ),
        ):
            actions = page["corporate_actions"]
            for kind in ("forward_splits", "reverse_splits", "unit_splits"):
                for row in actions.get(kind, []) or []:
                    date = pd.Timestamp(
                        row.get("ex_date")
                        or row.get("effective_date")
                        or row.get("process_date")
                    )
                    if cutoff < date <= end:
                        splits.add(row["symbol"])
            for row in actions.get("cash_dividends", []) or []:
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                date = pd.Timestamp(row["ex_date"])
                if (
                    cutoff < date <= end
                    and not row.get("special", False)
                    and row.get("currency") in (None, "", "USD")
                ):
                    if row["symbol"] in cash:
                        cash[row["symbol"]] += float(row["rate"])
    for s in groups.keys() - prices.keys():
        print(f"Skipping {s}: no historical bars returned; verify ticker and listing")
    valid = {}
    adj = {}
    yields = {}
    for s, h in prices.items():
        if (
            s in splits
            or s not in adjusted
            or h.empty
            or (h <= 0).any()
            or h.index[0] > end - pd.DateOffset(years=a.years)
            or (end - h.index[-1]).days > 7
        ):
            print(f"Skipping {s}: split in yield window or insufficient price history")
            continue
        if cash[s] <= 0 and groups[s] not in ("growth", "gold"):
            print(f"Skipping {s}: no verified recurring cash dividend records")
            continue
        if cash[s] <= 0:
            print(
                f"{s}: no qualifying cash distributions observed; assuming zero yield"
            )
        valid[s] = h
        adj[s] = adjusted[s]
        yields[s] = cash[s] / h.iloc[-1]
    return valid, adj, yields, groups


def risk_models(returns):
    models = {}
    for name, sample in (("63d", returns.tail(63)),
                         ("252d", returns.tail(252)), ("full", returns)):
        c = sample.cov().to_numpy() * 252
        c = (1-COVARIANCE_SHRINKAGE)*c + COVARIANCE_SHRINKAGE*np.diag(np.diag(c))
        models[name] = c + np.eye(len(c))*1e-8
    return models


def optimize_weights(y, g, models, A, b, bounds, yt, gt, cap):
    n = len(y)
    cov = models["full"]
    def linear_start(mat, rhs):
        return linprog(np.zeros(n), A_ub=mat, b_ub=rhs,
                       A_eq=np.ones((1,n)), b_eq=[1.], bounds=bounds, method="highs")
    def solve(start, mat, rhs, objective, jac, risk_cap):
        cons = [{"type":"eq", "fun":lambda w:w.sum()-1, "jac":lambda w:np.ones(n)},
                {"type":"ineq", "fun":lambda w:rhs-mat@w, "jac":lambda w:-mat}]
        for c in models.values():
            cons.append({"type":"ineq", "fun":lambda w,c=c:risk_cap**2-w@c@w,
                         "jac":lambda w,c=c:-2*c@w})
        res = minimize(objective, start, jac=jac, method="SLSQP", bounds=bounds,
                       constraints=cons, options={"maxiter":2000,"ftol":1e-12})
        w = res.x
        valid = (res.success and np.isfinite(w).all() and abs(w.sum()-1)<1e-7
                 and np.min(rhs-mat@w)>=-1e-7
                 and all(lo-1e-7<=v<=hi+1e-7 for v,(lo,hi) in zip(w,bounds))
                 and all(w@c@w<=risk_cap**2+1e-9 for c in models.values()))
        return w if valid else None
    base = linear_start(A,b)
    if not base.success:
        raise RuntimeError("Diversification constraints infeasible or solver failed: "+base.message)
    variance = lambda w: float(w@cov@w)
    gradient = lambda w: 2*cov@w
    safe = solve(base.x,A,b,variance,gradient,cap)
    if safe is None:
        raise RuntimeError("No risk-compliant allocation verified. Check volatility cap and constraints; no allocation exported.")
    hardA, hardb = np.vstack([A,-y,-g]), np.r_[b,-yt,-gt]
    hard = linear_start(hardA,hardb)
    if hard.success:
        w = solve(hard.x,hardA,hardb,variance,gradient,cap)
        if w is not None:
            return w, "TARGETS FEASIBLE WITH VOLATILITY LIMIT"
    def objective(w):
        return variance(w)+SHORTFALL_PENALTY*(max(0,yt-y@w)**2+max(0,gt-g@w)**2)
    def jac(w):
        return gradient(w)-2*SHORTFALL_PENALTY*(max(0,yt-y@w)*y+max(0,gt-g@w)*g)
    w = solve(safe,A,b,objective,jac,cap)
    if w is None:
        raise RuntimeError("Risk-constrained compromise solver failed; no allocation exported.")
    return w, "JOINT TARGETS NOT VERIFIED; RISK-CONSTRAINED COMPROMISE"


def main():
    load_dotenv(Path(__file__).resolve().parent / ".env", override=False)
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--capital", type=float, default=INITIAL_PRINCIPAL)
    ap.add_argument("--yield-target", type=float, default=0.08)
    ap.add_argument("--growth-target", type=float, default=0.08)
    ap.add_argument(
        "--reserve",
        type=float,
        default=0.20,
        help="Fraction of cash income reserved for taxes/expenses",
    )
    ap.add_argument("--years", type=int, default=3)
    ap.add_argument(
        "--output",
        default=str(Path(__file__).resolve().parent / OUTPUT_CSV),
    )
    ap.add_argument(
        "--feed", choices=["iex", "sip"], default=os.getenv("ALPACA_DATA_FEED", "iex")
    )
    ap.add_argument("--max-volatility", type=float, default=MAX_VOLATILITY)
    a = ap.parse_args()
    if not np.isfinite(a.max_volatility) or a.max_volatility <= 0:
        ap.error("Maximum volatility must be positive and finite")
    if (
        a.capital <= 0
        or not 0 <= a.reserve <= 1
        or a.years < 2
        or min(a.yield_target, a.growth_target) < 0
    ):
        ap.error(
            "Positive capital, at least two years, nonnegative targets and reserve in [0,1] required"
        )
    try:
        prices, adjusted, yields, groups = acquire(a)
    except (requests.RequestException, KeyError, ValueError, RuntimeError) as e:
        raise SystemExit(f"Alpaca acquisition failed: {e}") from None
    if not prices:
        raise SystemExit("No usable market data.")
    p = pd.DataFrame(prices).dropna()
    adj = pd.DataFrame(adjusted).reindex(p.index).dropna()
    p = p.loc[adj.index]
    p = p.loc[p.index >= p.index[-1] - pd.DateOffset(years=a.years)]
    adj = adj.loc[p.index]
    if len(p) < 252 * (a.years - 0.2):
        raise SystemExit(
            "Insufficient common history; reduce lookback or revise universe."
        )
    symbols = list(p.columns)
    n = len(symbols)
    y = np.array([yields[s] for s in symbols])
    elapsed = (p.index[-1] - p.index[0]).days / 365.25
    # Alpaca split-adjusted close excludes dividend reinvestment.
    # Shrink historical price CAGR toward zero to reduce extrapolation risk.
    g = ((p.iloc[-1] / p.iloc[0]) ** (1 / elapsed) - 1).to_numpy() * 0.75
    r = adj.pct_change().dropna()
    models = risk_models(r)
    cov = models["full"]
    A = []
    b = []
    for group, cap in CAPS.items():
        mask = np.array([float(groups[s] == group) for s in symbols])
        A.append(mask)
        b.append(cap)
        if group in ("growth", "reserve"):
            A.append(-mask)
            b.append(-(GROWTH_MIN if group == "growth" else 0.05))
    A.append(np.array([float(s in SEMICONDUCTORS) for s in symbols]))
    b.append(SEMICONDUCTOR_MAX)
    A = np.array(A)
    b = np.array(b)
    bounds = [
        (0, GROWTH_POSITION_MAX if groups[s] == "growth" else 0.12) for s in symbols
    ]
    try:
        w, status = optimize_weights(y,g,models,A,b,bounds,a.yield_target,a.growth_target,a.max_volatility)
    except RuntimeError as e:
        raise SystemExit(str(e)) from None
    income = float(y @ w)
    growth = float(g @ w)
    vol = float(np.sqrt(w @ cov @ w))
    gross = a.capital * income
    net = gross * (1 - a.reserve)
    out = pd.DataFrame(
        {
            "ticker": symbols,
            "category": [groups[s] for s in symbols],
            "weight": w,
            "dollars": w * a.capital,
            "reference_price": p.iloc[-1].to_numpy(dtype=float),
            "estimated_shares": w * a.capital / p.iloc[-1].to_numpy(dtype=float),
            "trailing_cash_yield": y,
            "estimated_price_growth": g,
            "annual_cash_estimate": w * a.capital * y,
            "annualized_asset_volatility": np.sqrt(np.diag(cov)),
            "risk_contribution": w * (cov @ w) / vol**2 if vol > 0 else np.zeros(n),
        }
    )
    out = out.sort_values("weight", ascending=False)
    out = out.loc[out.weight > 1e-6].copy()
    output_path = Path(a.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(output_path, index=False, float_format="%.10f")
    print(f"Final portfolio exported: {output_path}")
    print(f"Exported {len(out)} holdings | Allocated: ${out.dollars.sum():,.2f}")
    print(status)
    for name, c in models.items():
        print(f"{name} annualized modeled volatility: {np.sqrt(w@c@w):.2%} (cap {a.max_volatility:.2%})")
    print(f"Diversification ratio (full): {w@np.sqrt(np.diag(cov))/vol:.3f}")
    print(
        out.loc[out.weight > 1e-6].to_string(
            index=False, float_format=lambda x: f"{x:.4f}"
        )
    )
    print(
        f"Cash yield: {income:.2%} | Estimated price growth: {growth:.2%} | Annualized historical volatility: {vol:.2%}"
    )
    print(
        f"Yield shortfall: {max(0,a.yield_target-income):.2%} | Growth shortfall: {max(0,a.growth_target-growth):.2%}"
    )
    print(
        f"Gross annual cash: ${gross:,.2f} | Net after illustrative reserve: ${net:,.2f}"
    )
    print(
        f"Fidelity retention/month: ${net/24:,.2f} | LLC funding/month: ${net/24:,.2f}"
    )
    print(
        "Research estimates only. Cash distributions may include return of capital. No out-of-sample validation or tax classification performed."
    )


if __name__ == "__main__":
    main()
