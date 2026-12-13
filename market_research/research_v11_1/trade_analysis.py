"""Audited fill reconstruction from unchanged V10 ledger; long-only FIFO lots.
All costs embedded in effective transaction price. No hypothetical closure rows.
"""
from collections import defaultdict, deque
import gzip,json
import numpy as np
import pandas as pd

class FillAudit:
    def _execute(self,desired,p,known_volume,terminal=False):
        if not getattr(self,'audit_enabled',False):return super()._execute(desired,p,known_volume,terminal=terminal)
        before=self.qty.copy();cash=self.cash.copy();fees=self.fees.copy();t=self.terminal if terminal else getattr(self,'audit_execution_index',self.t+self.delay)
        result=super()._execute(desired,p,known_volume,terminal=terminal)
        delta=self.qty-before;volume=np.where(np.isfinite(known_volume)&(known_volume>0),known_volume,0.);q=np.abs(delta)
        rate=np.minimum(.95,self.mult[:,None]*(self.c['half_spread_bps']+self.c['slippage_bps']+self.c['impact_bps']*np.sqrt(q/np.maximum(volume[None,:],1.)))/1e4)
        price=p[None,:]*(1+np.sign(delta)*rate);commission=q*price*self.mult[:,None]*self.c['commission_bps']/1e4
        effective=price*(1+np.sign(delta)*self.mult[:,None]*self.c['commission_bps']/1e4)
        cost=q*np.abs(price-p[None,:])+commission
        np.testing.assert_allclose(self.cash-cash,-(delta*effective).sum(1),rtol=1e-8,atol=1e-6)
        np.testing.assert_allclose(self.fees-fees,cost.sum(1),rtol=1e-8,atol=1e-6)
        for i,j in zip(*np.nonzero(delta)):
            if hasattr(self,'audit_accounts') and i not in self.audit_accounts:continue
            self.audit_fills.append(dict(account=int(i),symbol=self.s.symbols[j],timestamp_ns=int(self.s.t[t]),amount=float(delta[i,j]),price=float(price[i,j]),effective_price=float(effective[i,j]),commission=float(commission[i,j]),execution_cost=float(cost[i,j]),terminal=bool(terminal)))
        return result

def enable(env):
    env.audit_enabled=True;env.audit_fills=[];return env

def round_trips(fills,expected_pnl=None,groups=None):
    lots=defaultdict(deque);rows=[];campaigns=[];active={};seq=0
    for f in fills:
        key=(f['account'],f['symbol']);q=f['amount'];p=f['effective_price'];t=f['timestamp_ns'];book=lots[key]
        if q>0:
            if key not in active:
                seq+=1;active[key]=dict(campaign=seq,symbol=f['symbol'],opened=t,pnl=0.,entry_notional=0.,terminal=False)
            a=active[key];a['entry_notional']+=q*p;book.append([q,p,t]);continue
        remaining=-q

        # Ignore only economically negligible numerical dust
        # when the corresponding campaign is already closed.
        if not book and key not in active:
            if 0 <= remaining <= 1e-10 and abs(remaining*p) <= 1e-7:
                continue
            raise ArithmeticError(
                f"Unmatched sell: {key}, quantity={remaining}, "
                f"price={p}, timestamp={t}"
            )

        if key not in active:
            raise ArithmeticError(
                f"FIFO book exists without active campaign: {key}"
            )

        while remaining>1e-10:
            if not book:raise ArithmeticError('unmatched sell in FIFO audit')
            lot=book[0];m=min(remaining,lot[0]);pnl=m*(p-lot[1]);a=active[key];a['pnl']+=pnl;a['terminal']|=f['terminal'];rows.append(dict(campaign=a['campaign'],symbol=f['symbol'],group=(groups or {}).get(f['symbol'],'unmapped'),opened=lot[2],closed=t,quantity=m,entry_price=lot[1],exit_price=p,pnl=pnl,return_pct=100*(p/lot[1]-1),duration_minutes=(t-lot[2])/60e9,terminal=f['terminal']));remaining-=m;lot[0]-=m
            if lot[0]<=1e-10:book.popleft()
        if not book:
            a=active.pop(key);a.update(closed=t,duration_minutes=(t-a['opened'])/60e9,return_pct=100*a['pnl']/a['entry_notional'],group=(groups or {}).get(f['symbol'],'unmapped'));campaigns.append(a)
    if any(lots.values()) or active:raise ArithmeticError('open lots at session close')
    if expected_pnl is not None:np.testing.assert_allclose(sum(r['pnl'] for r in rows),expected_pnl,rtol=1e-8,atol=1e-5)
    return rows,campaigns

class TradeReport:
    """Stream audit rows to disk; retain campaign aggregates only."""
    def __init__(self,path,groups=None):
        self.path=path;path.mkdir(parents=True,exist_ok=True);self.groups=groups;self.campaigns=[];self.matches=0;self.fills=0;self.sessions=0;self.daily={};self.nav={};self.initial=None
        for name in ('transactions','round_trips','campaigns'):
            with gzip.open(self.path/(name+'.jsonl.gz'),'wt'):pass
    def add(self,fills,pnl,date,initial):
        if self.initial is None:self.initial=float(initial)
        self.daily[date]=pnl/initial;self.nav[date]=initial+pnl
        rows,campaigns=round_trips(fills,pnl,self.groups);self.matches+=len(rows);self.fills+=len(fills);self.sessions+=1;self.campaigns.extend(campaigns)
        for name,data in [('transactions',fills),('round_trips',rows),('campaigns',campaigns)]:
            with gzip.open(self.path/(name+'.jsonl.gz'),'at') as f:
                for row in data:f.write(json.dumps(dict(date=date,**row))+'\n')
    def finish(self):
        a=self.campaigns;p=np.array([r['pnl'] for r in a]);wins=p[p>0];loss=p[p<0];by={}
        for name in ('symbol','group'):
            z=defaultdict(list)
            for r in a:z[r[name]].append(r['pnl'])
            by[name]={k:dict(trades=len(v),pnl=float(sum(v)),win_rate=float(np.mean(np.array(v)>0)),mean_pnl=float(np.mean(v)),gross_profit=float(sum(x for x in v if x>0)),gross_loss=float(-sum(x for x in v if x<0))) for k,v in z.items()}
        positive=sorted([v['pnl'] for v in by['symbol'].values() if v['pnl']>0],reverse=True);s=sum(positive)
        result=dict(fills=self.fills,fifo_matches=self.matches,flat_to_flat_campaigns=len(a),sessions=self.sessions,campaigns_per_session=len(a)/max(1,self.sessions),win_rate=float(np.mean(p>0)) if len(p) else None,profit_factor=float(wins.sum()/-loss.sum()) if len(loss) else None,net_pnl=float(p.sum()),mean_pnl=float(p.mean()) if len(p) else None,median_duration_minutes=float(np.median([r['duration_minutes'] for r in a])) if a else None,terminal_campaigns=sum(r['terminal'] for r in a),top_two_profitable_symbol_share=sum(positive[:2])/s if s else None,by=by)
        (self.path/'bayesian_student_t.json').write_text(json.dumps(student_t_posterior(self.daily),indent=2,allow_nan=False))
        (self.path/'round_trip_summary.json').write_text(json.dumps(result,indent=2,allow_nan=False));return result
    def native(self,pf):
        """Native Pyfolio extraction and tear sheet on actual closed transactions only."""
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        with gzip.open(self.path/'transactions.jsonl.gz','rt') as f:rows=[json.loads(l) for l in f]
        if not rows:
            result={'status':'no_trades'};(self.path/'pyfolio_round_trip_status.json').write_text(json.dumps(result));return result
        frame=pd.DataFrame(rows);frame['dt']=pd.to_datetime(frame.timestamp_ns,unit='ns',utc=True);tx=frame.set_index('dt')[['symbol','amount','effective_price']].rename(columns={'effective_price':'price'}).sort_index()
        returns=pd.Series(self.daily,dtype=float).sort_index();returns.index=pd.to_datetime(returns.index,utc=True)
        nav=pd.Series(self.nav,dtype=float).sort_index();nav.index=pd.to_datetime(nav.index,utc=True)
        positions=pd.DataFrame(0.,index=nav.index,columns=sorted(frame.symbol.unique()));positions['cash']=nav
        bod=nav.shift(1);bod.iloc[0]=self.initial
        try:
            trips=pf.round_trips.extract_round_trips(tx,portfolio_value=bod);trips.to_csv(self.path/'pyfolio_round_trips.csv',index=False)
        except Exception as exc:
            result={'status':'native_extraction_failed','error':str(exc),'note':'reconciled FIFO output remains available'};(self.path/'pyfolio_round_trip_status.json').write_text(json.dumps(result,indent=2));plt.close('all');return result
        # Pyfolio may coalesce fills, so its match count can differ from FIFO.
        # No artificial closing transactions: actual ledger already flat at every close.
        result={'status':'computed','native_rows':len(trips),'note':'no synthetic closes needed; ledger flat at every session close'}
        try:
            fig=pf.create_round_trip_tear_sheet(returns,positions,tx,sector_mappings=self.groups,estimate_intraday=False,return_fig=True)
            if fig is not None:fig.savefig(self.path/'pyfolio_round_trip.png',dpi=130,bbox_inches='tight');result['tear_sheet']='saved'
            else:result['tear_sheet']='no_figure'
        except Exception as exc:result['tear_sheet']='failed';result['error']=str(exc)
        (self.path/'pyfolio_round_trip_status.json').write_text(json.dumps(result,indent=2));plt.close('all');return result

def posterior(daily,benchmark=None,seed=42,draws=4000):
    """Exact normal-inverse-gamma posterior (iid model); separate block Bayesian bootstrap.
    Priors fixed in daily-return units. No claim of independent trading opportunities.
    """
    x=np.asarray(list(daily.values()) if isinstance(daily,dict) else daily,float);x=x[np.isfinite(x)];n=len(x)
    if n<10:return {'status':'insufficient_sessions','n':n}
    if np.ptp(x)==0:return {'status':'degenerate_constant_returns','n':n,'daily_mean':float(x[0])}
    rng=np.random.default_rng(seed);m=x.mean();k0=.01;k=k0+n;a=2+n/2;b=1e-4+.5*((x-m)**2).sum()+.5*k0*n/k*m*m;var=1/rng.gamma(a,1/b,draws);mu=rng.normal(n*m/k,np.sqrt(var/k));sh=np.sqrt(252)*mu/np.sqrt(var)
    def stats(v):return dict(mean=float(v.mean()),median=float(np.median(v)),credible_95=np.quantile(v,[.025,.975]).tolist(),prob_positive=float(np.mean(v>0)))
    blocks=[x[i:i+5] for i in range(0,n,5)];w=rng.dirichlet(np.ones(len(blocks)),draws);length=np.array([len(z) for z in blocks]);den=w@length;bm=(w@np.array([z.sum() for z in blocks]))/den;second=(w@np.array([(z*z).sum() for z in blocks]))/den;bsd=np.sqrt(np.maximum(second-bm*bm,1e-20));result=dict(status='computed',n=n,draws=draws,model='normal_inverse_gamma_iid',prior=dict(mu0=0,kappa0=k0,alpha0=2,beta0=.0001),daily_mean=stats(mu),annualized_sharpe=stats(sh),posterior_predictive_daily_return=stats(rng.normal(mu,np.sqrt(var))),block_bayesian_bootstrap=dict(block_sessions=5,mean=stats(bm),annualized_sharpe=stats(np.sqrt(252)*bm/bsd)),limitations='iid posterior and nonoverlapping block bootstrap sensitivity; no fresh validation; zero risk-free rate; not PyMC Student-t')
    if benchmark is not None:
        y=np.asarray(list(benchmark.values()) if isinstance(benchmark,dict) else benchmark,float)
        if y.shape==x.shape and np.isfinite(y).all() and np.std(y)>0:
            X=np.column_stack([np.ones(n),y]);P0=np.diag([.01,.01]);P=P0+X.T@X;cov=np.linalg.inv(P);coef=cov@X.T@x;bb=1e-4+.5*(x@x-coef@P@coef);vv=1/rng.gamma(2+n/2,1/bb,draws);beta=coef+rng.normal(size=(draws,2))@np.linalg.cholesky(cov).T*np.sqrt(vv[:,None]);result['alpha_beta']=dict(daily_alpha=stats(beta[:,0]),beta=stats(beta[:,1]),model='conjugate normal regression')
    return result


def student_t_posterior(daily,seed=42,draws=4000,df=5):
    from scipy.special import logsumexp
    x=np.asarray(list(daily.values()),float);n=len(x)
    if n<10 or not np.isfinite(x).all():return {'status':'insufficient_or_invalid_sessions','n':n}
    if np.ptp(x)==0:return {'status':'degenerate_constant_returns','n':n}
    spread=max(np.std(x),1e-5);center=np.median(x);mu=np.linspace(center-5*spread,center+5*spread,201);ls=np.linspace(np.log(max(spread/30,1e-7)),np.log(spread*15),151);scale=np.exp(ls);lp=-.5*(mu[:,None]/.05)**2-.5*(scale[None,:]/.05)**2+ls[None,:]-n*ls[None,:]
    for r in x:lp-=.5*(df+1)*np.log1p(((r-mu[:,None])/scale[None,:])**2/df)
    pr=np.exp(lp-logsumexp(lp));boundary=float(pr[[0,-1],:].sum()+pr[:,[0,-1]].sum());rng=np.random.default_rng(seed);i,j=np.unravel_index(rng.choice(pr.size,draws,p=pr.ravel()),pr.shape);m=mu[i];sd=scale[j]*np.sqrt(df/(df-2));sh=np.sqrt(252)*m/sd
    def summary(v):return {'median':float(np.median(v)),'credible_95':np.quantile(v,[.025,.975]).tolist(),'prob_positive':float(np.mean(v>0))}
    return dict(status='computed' if boundary<.01 else 'grid_boundary_warning',n=n,df=df,draws=draws,boundary_mass=boundary,model='Student-t fixed df, grid posterior',prior='Normal(0,0.05) daily location; HalfNormal(0.05) daily scale',daily_mean=summary(m),annualized_sharpe=summary(sh),posterior_predictive_daily_return=summary(m+scale[j]*rng.standard_t(df,draws)))
