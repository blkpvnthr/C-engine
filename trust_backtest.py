"""Research-only portfolio optimizer. Alpaca market data only; no trading."""

import argparse

# Initial trust investment principal in US dollars. Edit this value before running.
INITIAL_PRINCIPAL = 150_000.00
MAX_VOLATILITY = 0.12
COVARIANCE_SHRINKAGE = 0.20
SHORTFALL_PENALTY = 100.0
BACKTEST_YEARS = 8
REBALANCE_MONTHS = 3
TRADE_COST = 0.001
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
    "dividend_growth": ["SCHD", "DGRO", "VIG"],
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
    start = end - pd.DateOffset(years=max(a.years, BACKTEST_YEARS)) - pd.Timedelta(days=14)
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
        cash = {s: [] for s in groups}
        seen = set()
        splits = {s: [] for s in groups}
        # Query by process date with a buffer for advance announcements.
        for page in pages(
            session,
            "/v1/corporate-actions",
            dict(
                symbols=",".join(groups),
                types="cash_dividend,forward_split,reverse_split,unit_split",
                start=str((start - pd.Timedelta(days=365)).date()),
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
                    if date <= end and row["symbol"] in splits:
                        splits[row["symbol"]].append(date)
            for row in actions.get("cash_dividends", []) or []:
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                date = pd.Timestamp(row["ex_date"])
                if (
                    date <= end
                    and not row.get("special", False)
                    and row.get("currency") in (None, "", "USD")
                ):
                    if row["symbol"] in cash:
                        cash[row["symbol"]].append((date, float(row["rate"])))
    return prices, adjusted, cash, splits, groups


def snapshot(raw, asof, years):
    prices, adjusted, cash, splits, groups = raw
    start = asof - pd.DateOffset(years=years)
    cutoff = asof - pd.Timedelta(days=365)
    # Use only observations through the decision close. Adjusted price ratios
    # cancel later multiplicative adjustments; dividend yield uses adjusted
    # total/price return differences to avoid future split scaling of prices.
    calendar = prices["SPY"].loc[start:asof].index
    valid, adj, yields = {}, {}, {}
    for sym, h in prices.items():
        if sym not in adjusted or any(cutoff < d <= asof for d in splits[sym]):
            continue
        x = h.reindex(calendar)
        z = adjusted[sym].reindex(calendar)
        if x.isna().any() or z.isna().any() or (x<=0).any() or (z<=0).any():
            continue
        # Infer split-normalized cash from the dividend adjustment factor.
        # Only dates with a recorded cash action enter the trailing yield.
        implied = (z.pct_change() - x.pct_change()) * x.shift(1)
        dates = {d for d, rate in cash[sym] if cutoff < d <= asof and rate > 0}
        income = float(implied.loc[implied.index.isin(dates)].clip(lower=0).sum()/x.iloc[-1])
        if income <= 0 and groups[sym] not in ("growth", "gold"):
            continue
        valid[sym], adj[sym], yields[sym] = x,z,income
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


def fit(a, raw, asof):
    prices, adjusted, yields, groups = snapshot(raw, asof, a.years)
    if not prices:
        raise RuntimeError("No usable market data.")
    p = pd.DataFrame(prices).dropna()
    adj = pd.DataFrame(adjusted).reindex(p.index).dropna()
    p = p.loc[adj.index]
    p = p.loc[p.index >= p.index[-1] - pd.DateOffset(years=a.years)]
    adj = adj.loc[p.index]
    if len(p) < 252 * (a.years - 0.2):
        raise RuntimeError(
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
    except RuntimeError as exc:
        counts = {group: sum(groups[s] == group for s in symbols) for group in CAPS}
        capacity = {group: min(CAPS[group], sum(bound[1] for s,bound in zip(symbols,bounds) if groups[s] == group)) for group in CAPS}
        raise RuntimeError(f"{asof.date()}: {exc}; eligible counts={counts}; category capacity={capacity}") from exc
    return symbols, y, g, models, w, status

def backtest(a, raw):
    prices, adjusted, _, _, _ = raw
    calendar = prices["SPY"].index
    first = calendar[0] + pd.DateOffset(years=a.years)
    decisions = calendar[calendar >= first].to_series().groupby(
        ((calendar[calendar >= first].year * 12 + calendar[calendar >= first].month - 1) // REBALANCE_MONTHS)
    ).first().tolist()
    # Decision at close, execute at next session close; first return is after execution.
    daily, folds = [], []
    wealth = a.capital
    holdings = pd.Series(dtype=float)
    bench = np.array([.6,.4])
    for i, decision in enumerate(decisions):
        pos = calendar.get_loc(decision)+1
        if pos >= len(calendar)-1: break
        execution = calendar[pos]
        stop = min(calendar.get_loc(decisions[i+1])+1, len(calendar)-1) if i+1<len(decisions) else len(calendar)-1
        if stop<=pos: continue
        try:
            symbols,y,g,models,w,status = fit(a,raw,decision)
            target = pd.Series(w,index=symbols)
            target = target[target>1e-9]; target /= target.sum()
            ey, eg = float(y@w), float(g@w)
            mv = max(np.sqrt(w@c@w) for c in models.values())
        except RuntimeError as exc:
            print(f"OOS fallback {decision.date()}: {exc}")
            # Explicit defensive fallback: uninvested cash, zero interest.
            # Never relax constraints or use future observations to select assets.
            target = pd.Series(dtype=float)
            status = "CASH FALLBACK: " + str(exc)
            ey = eg = mv = 0.0
        union = target.index.union(holdings.index)
        turnover = float((target.reindex(union,fill_value=0)-holdings.reindex(union,fill_value=0)).abs().sum())
        cost = turnover*TRADE_COST
        holdings = target.copy()
        dates = calendar[pos:stop+1]
        z = pd.DataFrame({sym:adjusted[sym].reindex(dates) for sym in holdings.index}, index=dates)
        p = pd.DataFrame({sym:prices[sym].reindex(dates) for sym in holdings.index}, index=dates)
        benchmarks = pd.DataFrame({sym:adjusted[sym].reindex(dates) for sym in ["SPY","BIL"]})
        if any(frame.isna().any().any() or (frame<=0).any().any() for frame in [z,p,benchmarks]):
            raise RuntimeError(f"Missing held asset or benchmark data in OOS fold {decision.date()}; no silent deletion")
        total, price, br = z.pct_change().iloc[1:],p.pct_change().iloc[1:],benchmarks.pct_change().iloc[1:]
        fold_start=wealth; cash_proxy=0.; price_factor=1.; bench=np.array([.6,.4])
        for j,date in enumerate(total.index):
            rr=total.loc[date]; pr=price.loc[date]; bret=br.loc[date].to_numpy()
            r=float(holdings@rr); pg=float(holdings@pr)
            cash_proxy+=wealth*(r-pg); price_factor*=1+pg
            net=(1+r)*(1-cost if j==0 else 1)-1
            wealth*=1+net
            daily.append(dict(date=date,portfolio=net,SPY=bret[0],balanced=float(bench@bret),wealth=wealth,price_return=pg))
            holdings=holdings*(1+rr)/(1+r)
            bench=bench*(1+bret)/(1+bench@bret)
        folds.append(dict(decision=decision,execution=execution,end=dates[-1],status=status,estimated_yield=ey,estimated_growth=eg,modeled_max_vol=mv,turnover=turnover,cost_fraction=cost,realized_total_return=wealth/fold_start-1,price_return_proxy=price_factor-1,distribution_proxy=cash_proxy))
    if not daily: raise RuntimeError("No out-of-sample periods")
    d=pd.DataFrame(daily).set_index("date"); f=pd.DataFrame(folds)
    if not d.index.is_unique: raise RuntimeError("Overlapping test returns")
    metrics=[]
    for name in ["portfolio","SPY","balanced"]:
        r=d[name]; equity=(1+r).cumprod(); vol=r.std()*np.sqrt(252)
        drawdown=equity/ equity.cummax().clip(lower=1)-1
        metrics.append(dict(strategy=name,CAGR=equity.iloc[-1]**(252/len(r))-1,volatility=vol,max_drawdown=drawdown.min(),sharpe_zero_rf=r.mean()*252/vol if vol else np.nan,ending_value=a.capital*equity.iloc[-1]))
    m=pd.DataFrame(metrics)
    root=Path(a.output).parent
    d.to_csv(root/"trust_oos_daily.csv"); f.to_csv(root/"trust_oos_folds.csv",index=False); m.to_csv(root/"trust_oos_metrics.csv",index=False)
    print(f"OOS: {len(f)} folds, {len(d)} sessions; {d.index[0].date()} to {d.index[-1].date()}")
    print(f"Cash fallback folds: {f.status.str.startswith('CASH FALLBACK').sum()} / {len(f)}")
    print(m.to_string(index=False)); print("Realized full OOS volatility ceiling met:", bool(m.iloc[0].volatility<=a.max_volatility))
    print("Distribution and price-return proxies are not actual cash payments or tax records.")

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
        default=str(Path(__file__).resolve().parent / "trust_allocation.csv"),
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
        raw = acquire(a)
    except (requests.RequestException, KeyError, ValueError, RuntimeError) as e:
        raise SystemExit(f"Alpaca acquisition failed: {e}") from None
    try:
        backtest(a, raw)
        symbols,y,g,models,w,status=fit(a,raw,raw[0]["SPY"].index[-1])
    except (RuntimeError, KeyError, ValueError) as e:
        raise SystemExit(f"Validation/allocation failed: {e}") from None
    cov=models["full"]; n=len(symbols); groups=raw[-1]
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
            "trailing_cash_yield": y,
            "estimated_price_growth": g,
            "annual_cash_estimate": w * a.capital * y,
            "annualized_asset_volatility": np.sqrt(np.diag(cov)),
            "risk_contribution": w * (cov @ w) / vol**2 if vol > 0 else np.zeros(n),
        }
    )
    out = out.sort_values("weight", ascending=False)
    out.to_csv(a.output, index=False)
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
        "Research estimates only. Cash distributions may include return of capital. Walk-forward results are historical simulations; no tax classification performed."
    )


if __name__ == "__main__":
    main()
