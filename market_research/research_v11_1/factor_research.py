"""Cross-sectional factor screen and independent economic replay. Simulation only.
No factor evaluation outcomes enter RL observations or alter its training universe.
"""
import json, warnings
from types import SimpleNamespace
import numpy as np
import pandas as pd
from scipy.stats import rankdata, norm
from lightgbm_benchmark import base_names
from data import v10
from environment import ReplayEnv
from trade_analysis import FillAudit,enable,TradeReport,posterior
class AuditedReplay(FillAudit,ReplayEnv):pass

PHASES=('train','validation','evaluation')
SCOPES=('opening','ib','continuous','all_oof')
MODES=('top_equal','top_factor','bottom_equal','universe_equal','long_short_gross')

def mean(x,axis=0):
    x=np.asarray(x,float);n=np.isfinite(x).sum(axis=axis);return np.divide(np.nansum(x,axis=axis),n,out=np.full(np.shape(n),np.nan,dtype=float),where=n>0)

def corr(a,b,axis=1,min_assets=10):
    valid=np.isfinite(a)&np.isfinite(b);n=valid.sum(axis=axis,keepdims=True)
    a=np.where(valid,a,np.nan);b=np.where(valid,b,np.nan);a=np.where(valid,a- np.expand_dims(mean(a,axis),axis),0);b=np.where(valid,b-np.expand_dims(mean(b,axis),axis),0)
    den=np.sqrt((a*a).sum(axis=axis)*(b*b).sum(axis=axis));return np.divide((a*b).sum(axis=axis),den,out=np.full_like(den,np.nan,dtype=float),where=(den>0)&(n.squeeze(axis)>=min_assets))

def factor_panel(x,y,min_assets=10,q=5):
    """x T,N,F; y T,N; exact Spearman on pairwise finite asset sets; midrank buckets.
    Tied ranks never split arbitrarily. Quantile statistics require all q buckets.
    """
    ok=np.isfinite(x)&np.isfinite(y[:,:,None]);a=np.where(ok,x,np.nan);b=np.where(ok,y[:,:,None],np.nan)
    rx=rankdata(a,axis=1,nan_policy='omit');ry=rankdata(b,axis=1,nan_policy='omit');ic=corr(rx,ry,min_assets=min_assets)
    n=ok.sum(1);bins=np.where(ok,np.minimum(q-1,np.floor((rx-.5)/np.maximum(n[:,None,:],1)*q)),-1)
    qr=[];counts=[]
    for k in range(q):
        hit=bins==k;cnt=hit.sum(1);counts.append(cnt);qr.append(np.divide(np.where(hit,b,0).sum(1),cnt,out=np.full(cnt.shape,np.nan),where=cnt>0))
    qs=np.stack(qr,-1);good=(n>=min_assets)&(np.stack(counts,-1)>0).all(-1);qs=np.where(good[:,:,None],qs,np.nan)
    return ic,qs,rx,bins,good

def persistence(a,b,min_assets,q=5):
    """Rank correlation and entry turnover on common observed assets."""
    if a.shape!=b.shape:raise ValueError('persistence shape')
    ok=np.isfinite(a)&np.isfinite(b);ra=rankdata(np.where(ok,a,np.nan),axis=0,nan_policy='omit');rb=rankdata(np.where(ok,b,np.nan),axis=0,nan_policy='omit');ac=corr(ra[None],rb[None],min_assets=min_assets)[0];n=ok.sum(0)
    ba=np.floor((ra-.5)/np.maximum(n,1)*q);bb=np.floor((rb-.5)/np.maximum(n,1)*q);turn=[]
    for k in range(q):
        old=ba==k;new=bb==k;cnt=new.sum(0);turn.append(np.divide((new&~old).sum(0),cnt,out=np.full(cnt.shape,np.nan),where=(cnt>0)&(n>=min_assets)&old.any(0)))
    return ac,np.stack(turn,-1)

def forward(s,ts,h,delay):
    """Decision at completed-bar timestamp t. Entry open t+delay.
    Fixed exit open entry+h, or final scheduled liquidation open for close.
    No cross-session returns and no price forward filling.
    """
    ts=np.asarray(ts,int);entry=ts+delay;end=np.full_like(ts,len(s.t)-1) if h==0 else entry+h;valid=(ts>=1)&(entry<end)&(end<len(s.t));out=np.full((len(ts),len(s.symbols)),np.nan)
    if valid.any():
        p=s.bars[entry[valid],:,0];z=s.bars[end[valid],:,0];ok=(p>0)&(z>0)&np.isfinite(p)&np.isfinite(z)&s.present[ts[valid]];out[valid]=np.divide(z,p,out=np.full_like(p,np.nan),where=ok)-1
    return out

def native(s,ts):
    x=np.array(s.x[ts],dtype=np.float32);x[~s.present[ts]]=np.nan
    names=base_names();idx={f:i for i,f in enumerate(names)}
    for j,f in enumerate(names):
        # Exclude unavailable anchors, premkt and ratio placeholders; keep mask columns themselves.
        if f.startswith('anchor60_'):x[ts<60,:,j]=np.nan
        if f.startswith('anchor5_') or f.startswith('first_minute_'):x[ts<5,:,j]=np.nan
        if f.startswith('candle_') and not f.endswith('_valid'):
            mask=idx['_'.join(f.split('_')[:2])+'_valid'];x[:,:,j]=np.where(x[:,:,mask]>0,x[:,:,j],np.nan)
        if f.startswith('premarket_') and f not in ('premarket_valid','premarket_previous_close_valid','premarket_opening_gap_valid'):
            m='premarket_opening_gap_valid' if f=='premarket_opening_gap' else 'premarket_previous_close_valid' if f=='premarket_gap' else 'premarket_valid';x[:,:,j]=np.where(x[:,:,idx[m]]>0,x[:,:,j],np.nan)
    return x

class OOF:
    """Verified native timestamps. One partition in memory, never imputed."""
    def __init__(self,store,c,phase):
        self.by={};self.names=[];self.bytes=0
        if not c['use_prior_features']:return
        run=store.root/'results_v9_1'/c['v9_1_run'];from pathlib import Path
        up=store.root/'results_v9'/Path(v10.load(run/'manifest.json')['source']).name;self.names=['upstream_'+f for f in v10.load(up/'feature_registry.json')['features']];audit=v10.load(run/'shard_audit.json')['records'];dates={s['date']:s['id'] for s in store.sessions if s['phase']==phase};syms={s:i for i,s in enumerate(store.symbols)}
        for rec in audit:
            if rec['phase']!=phase:continue
            p=up/'oof'/rec['shard'];v10.require(v10.sha(p)==rec['source_hash'],'factor OOF hash mismatch')
            with np.load(p,allow_pickle=False) as z:
                t=z['t'];x=z['x'].astype(np.float32,copy=False);sym=str(z['symbol']);v10.require(str(z['fingerprint'])==store.fingerprint and str(z['phase'])==phase and sym==p.stem.split('_',1)[1] and int(z['fit_end'])<t[0] and len(t)==rec['rows'] and t.dtype==np.int64 and np.all(np.diff(t)>0) and x.shape==(len(t),len(self.names)),'factor OOF provenance')
            if sym not in syms:continue
            days=pd.to_datetime(t,unit='ns',utc=True).tz_convert('America/New_York').strftime('%Y-%m-%d').to_numpy();bound=np.r_[0,np.flatnonzero(days[1:]!=days[:-1])+1,len(days)]
            for i,e in zip(bound[:-1],bound[1:]):
                if days[i] not in dates:continue
                sid=dates[days[i]];s=store.read(sid);tt=t[i:e];loc=(tt-s.t[0])//v10.MIN;v10.require(np.all((tt-s.t[0])%v10.MIN==0) and np.all((loc>=5)&(loc<len(s.t))),'invalid OOF grid');j=syms[sym];self.by.setdefault(sid,[]).append((loc,j,x[i:e]))
            self.bytes+=x.nbytes+t.nbytes
            if self.bytes>c['memory_gib']*2**30/3:raise MemoryError('OOF factor partition exceeds one third of memory budget')
    def panel(self,sid,s):
        b=self.by.get(sid,[])
        if not b:return np.empty(0,int),np.empty((0,len(s.symbols),len(self.names)+len(base_names())),np.float32)
        ts=np.unique(np.concatenate([t for t,j,x in b]));x=np.full((len(ts),len(s.symbols),len(self.names)),np.nan,np.float32);seen=np.zeros(x.shape[:2],bool)
        for t,j,a in b:
            i=np.searchsorted(ts,t);v10.require(not seen[i,j].any(),'duplicate OOF timestamp');seen[i,j]=True;x[i,j]=a
        x[~s.present[ts]]=np.nan;x[~np.isfinite(x)]=np.nan;return ts,np.concatenate([native(s,ts),x],axis=-1)

def panels(store,sid,oof,c):
    s=store.read(sid);T=len(s.t)
    for scope,ts in [('opening',np.array([5])),('ib',np.array([60])),('continuous',np.arange(5,T,c['factor_stride']))]:
        ts=ts[ts<T];yield scope,ts,native(s,ts),base_names()
    if oof.names:
        ts,x=oof.panel(sid,s);yield 'all_oof',ts,x,base_names()+oof.names

def bh(p):
    p=np.asarray(p,float);res=np.full_like(p,np.nan);ix=np.flatnonzero(np.isfinite(p));order=ix[np.argsort(p[ix])];res[order]=np.minimum(1,np.minimum.accumulate((p[order]*len(order)/np.arange(1,len(order)+1))[::-1])[::-1]);return res

def daily_stats(a,lag=5):
    """Session-level HAC uncertainty; time gaps not compressed."""
    a=np.asarray(a,float);n=np.isfinite(a).sum(0);m=mean(a);z=np.where(np.isfinite(a),a-m,0);var=(z*z).sum(0)
    for k in range(1,min(lag,len(a)-1)+1):var+=2*(1-k/(lag+1))*(z[k:]*z[:-k]).sum(0)
    se=np.divide(np.sqrt(np.maximum(var,0)),n,out=np.full_like(m,np.nan),where=n>1);stat=np.divide(m,se,out=np.full_like(m,np.nan),where=se>0);p=2*norm.sf(abs(stat));sd=np.sqrt(mean(np.where(np.isfinite(a),(a-m)**2,np.nan)));return m,se,p,sd,n

def scan(store,c,phase,oof):
    acc={};prev={};minimum=c['factor_min_assets'];q=c['factor_quantiles'];delay=c['execution_delay_minutes'];hs=c['factor_horizons'];sessions=[s for s in store.sessions if s['phase']==phase]
    for rec in sessions:
        sid=rec['id'];s=store.read(sid)
        for scope,ts,x,names in panels(store,sid,oof,c):
            if not len(ts):continue
            ac=[];turn=[];last=prev.get(scope) if scope in ('opening','ib') else None
            for row in x:
                if last is not None:
                    a,b=persistence(last,row,minimum,q);ac.append(a);turn.append(b)
                last=row
            prev[scope]=last.copy();pa=mean(ac) if ac else np.full(len(names),np.nan);pt=mean(turn) if turn else np.full((len(names),q),np.nan)
            for h in hs:
                y=forward(s,ts,h,delay);ic,qr,*_=factor_panel(x,y,minimum,q);key=(scope,h);z=acc.setdefault(key,{'names':names,'ids':[],'ic':[],'qr':[],'ac':[],'turn':[],'count':[]});z['ids'].append(sid);z['ic'].append(mean(ic));z['qr'].append(mean(qr));z['ac'].append(pa);z['turn'].append(pt);z['count'].append(np.isfinite(ic).sum(0))
        if len(sessions)>10 and (sid+1)%50==0:print('factor screen',phase,sid,flush=True)
    rows=[];series={}
    for (scope,h),z in acc.items():
        # Keep gaps in the session axis for HAC and block bootstrap.
        full_ids=np.array([r['id'] for r in sessions]);a=np.full((len(full_ids),len(z['names'])),np.nan);a[np.searchsorted(full_ids,z['ids'])]=np.asarray(z['ic']);m,se,p,sd,n=daily_stats(a);qr=mean(z['qr']);ac=mean(z['ac']);turn=mean(z['turn']);pos=mean(np.where(np.isfinite(a),a>0,np.nan));counts=np.sum(z['count'],axis=0)
        for i,f in enumerate(z['names']):
            row=dict(phase=phase,scope=scope,horizon=h,index=i,factor=f,mean_ic=m[i],ic_std=sd[i],ic_ir=m[i]/sd[i] if sd[i]>0 else np.nan,ic_positive_fraction=pos[i],ic_se_hac=se[i],ic_ci_low=m[i]-1.96*se[i],ic_ci_high=m[i]+1.96*se[i],p_value=p[i],sessions=int(n[i]),timestamps=int(counts[i]),rank_autocorrelation=ac[i],quantile_spread=qr[i,-1]-qr[i,0]);row.update({f'q{k+1}_return':qr[i,k] for k in range(q)});row.update({f'q{k+1}_turnover':turn[i,k] for k in range(q)});rows.append(row)
        series[(scope,h)]=(full_ids,a)
    df=pd.DataFrame(rows)
    if len(df):df['fdr_q']=bh(df.p_value)
    return df,series

def shortlist(df,c):
    z=df[(df.sessions>=c['factor_min_sessions'])&np.isfinite(df.mean_ic)&np.isfinite(df.quantile_spread)].copy();z['score']=z.mean_ic.abs();z=z.sort_values(['score','factor'],ascending=[False,True]);out=[]
    for scope in SCOPES:
        a=z[(z.scope==scope)&(z.horizon.isin(c['factor_economic_horizons']))];seen=set()
        # Ensure a fixed horizon is represented in native Alphalens analysis.
        fixed=a[a.horizon>0];a=pd.concat([fixed.head(1),a]).drop_duplicates(['factor','horizon'])
        for _,r in a.iterrows():
            if r.factor in seen:continue
            seen.add(r.factor);out.append(dict(scope=scope,horizon=int(r.horizon),index=int(r['index']),factor=r.factor,sign=1 if r.mean_ic>=0 else -1,train_ic=float(r.mean_ic),train_fdr_q=None if not np.isfinite(r.fdr_q) else float(r.fdr_q)))
            if len(seen)>=c['factor_top_per_scope']:break
    return out

def schedule(ts,h,T,delay):
    """Nonoverlapping theoretical entry/exit pairs; 0 is final open, not close print."""
    out=[];last=-1
    for t in ts:
        e=int(t)+delay;z=T-1 if h==0 else e+h
        if e<=last or z>=T or e>=z:continue
        # V10 decisions must be separated by > delay; skip 1m in executable suite.
        if h and h<=delay:continue
        out.append((int(t),z));last=z+delay
        if h==0:break
    return out

def weights(f,mode,q=5,groups=None):
    f=np.asarray(f,float);ok=np.isfinite(f);w=np.zeros_like(f);n=ok.sum()
    if not n:return w
    if mode=='universe_equal':w[ok]=1/n;return w
    if mode=='group_neutral_gross':
        if groups is None:raise ValueError('group mapping required')
        groups=np.asarray(groups);active=0
        for g in np.unique(groups[ok]):
            ix=ok&(groups==g);z=f[ix]-f[ix].mean();den=np.abs(z).sum()
            if den>0:w[ix]=z/den;active+=1
        return w/active if active else w
    ranks=rankdata(f,nan_policy='omit');b=np.floor((ranks-.5)/n*q);top=b==q-1;bottom=b==0
    if mode=='long_short_gross':
        if top.any() and bottom.any():w[top]=.5/top.sum();w[bottom]=-.5/bottom.sum()
    elif mode=='factor_weighted_gross':
        w[ok]=f[ok]-f[ok].mean();den=np.abs(w).sum();w=w/den if den else w
    elif mode=='top_factor':
        z=np.where(top,np.maximum(f-np.nanmin(f),0),0);w=z/z.sum() if z.sum()>0 else w
    else:
        hit=bottom if mode=='bottom_equal' else top
        if hit.any():w[hit]=1/hit.sum()
    return w

def bootstrap(a,seed,rep=400,block=5):
    a=np.asarray(a,float);n=len(a)
    if np.isfinite(a).sum()<block*2:return [None,None]
    rng=np.random.default_rng(seed);ix=(rng.integers(0,n,(rep,int(np.ceil(n/block)),1))+np.arange(block))%n;v=mean(a[ix.reshape(rep,-1)[:,:n]],axis=1);v=v[np.isfinite(v)];return np.quantile(v,[.025,.975]).tolist() if len(v) else [None,None]

def gross_path(f,y,mode,minimum,q,groups=None):
    # Exclude incomplete cross-sections rather than pretending an unknown return is zero.
    ok=np.isfinite(f);w=weights(f,mode,q,groups)
    if ok.sum()<minimum or not np.any(w) or not np.isfinite(y[w!=0]).all():return 0.,False
    return float(w@np.nan_to_num(y)),True

def replay_factor_batch(s,ts,x,spec,c,configs,capital,peak,reports):
    """One vector ledger for every capital/cost/precision/weighting combination."""
    delay=c['execution_delay_minutes'];T=len(s.t);h=spec['horizon'];pairs=schedule(ts,h,T,delay);lookup={int(t):i for i,t in enumerate(ts)};actions={};present=np.zeros_like(s.present);minimum=c['factor_min_assets'];q=c['factor_quantiles'];n=len(s.symbols);B=len(configs)
    for t,z in pairs:
        f=spec['sign']*x[lookup[t],:,spec['index']];ok=np.isfinite(f)&s.present[t];f=np.where(ok,f,np.nan);w={mode:weights(f,mode,q) if ok.sum()>=minimum else np.zeros(n) for mode in set(z[0] for z in configs)};actions[t]=np.stack([np.maximum(w[mode],0)*c['max_exposure'] for mode,_,_,_ in configs]);present[t]=s.present[t]
        exit_t=z-delay
        if z<T-1:actions[exit_t]=np.zeros((B,n));present[exit_t]=s.present[exit_t]
    stub=SimpleNamespace(t=s.t,symbols=s.symbols,present=present,bars=s.bars);env=AuditedReplay(stub,c,capital,'cpu',[z[2] for z in configs],[z[3] for z in configs],peak=peak)
    if reports:enable(env);env.audit_accounts=set(reports)
    while not env.done:env.step(actions[env.t],return_observation=False)
    results=[]
    for k in range(B):
        end=float(env.cash[k]);start=capital[k]
        if k in reports:reports[k].add([f for f in env.audit_fills if f['account']==k],end-start,s.date,start)
        results.append(dict(net_return=end/start-1,final_equity=end,peak=float(env.peak[k]),max_drawdown=float(env.maxdd[k]),fees=float(env.fees[k]),turnover=float(env.turnover[k]),fills=int(env.trades[k]),partial_or_rejected=int(env.rejected[k]),halted=bool(env.halted[k])))
    return results

def replay_factor(s,ts,x,spec,c,capital,cost,frac,mode,peak,trade_report=None):
    return replay_factor_batch(s,ts,x,spec,c,[(mode,capital,cost,frac)],[capital],[peak],{0:trade_report} if trade_report is not None else {})[0]

def native_alphalens(frame,h,q,al,minimum=5,groups=None):
    """Use official Alphalens API on exact, precomputed execution-aligned returns.
    No get_clean_factor_and_forward_returns: row-based offsets would cross sessions.
    Fixed-duration horizons only; variable close returns stay in the custom screen.
    """
    if h==0:return {'status':'variable_session_close_custom_only'}
    if frame.empty:return {'status':'no_observations'}
    period=f'{h}m';f=frame.copy().rename(columns={'forward':period});f=f.set_index(['date','asset']).sort_index();f=f.replace([np.inf,-np.inf],np.nan).dropna(subset=['factor',period]);
    if f.index.has_duplicates:raise ValueError('duplicate native factor panel rows')
    if groups is not None:f['group']=pd.Categorical(f.index.get_level_values('asset').map(groups))
    original_rows=len(f)
    def buckets(s):
        if len(s)<minimum:return pd.Series(np.nan,index=s.index)
        try:return pd.qcut(s,q,labels=False,duplicates='raise')+1
        except ValueError:return pd.Series(np.nan,index=s.index)
    f['factor_quantile']=f.groupby(level='date')['factor'].transform(buckets);f=f.dropna(subset=['factor_quantile']);f['factor_quantile']=f.factor_quantile.astype(int)
    if f.empty:return {'status':'no_valid_equal_quantiles'}
    ic=al.performance.factor_information_coefficient(f);r,se=al.performance.mean_return_by_quantile(f,demeaned=False,group_adjust=False);fr=al.performance.factor_returns(f,demeaned=True,group_adjust=False,equal_weight=False);ac=al.performance.factor_rank_autocorrelation(f,period=1);turn={str(k):al.performance.quantile_turnover(f.factor_quantile,k,period=1).mean() for k in range(1,q+1)}
    group_result={}
    if groups is not None:
        gic=al.performance.factor_information_coefficient(f,group_adjust=True);gfr=al.performance.factor_returns(f,demeaned=True,group_adjust=True,equal_weight=False);group_result={'group_adjusted_mean_ic':float(gic[period].mean()),'group_neutral_mean_forward_return':float(gfr[period].mean())}
    return {'status':'computed','rows':len(f),'original_rows':original_rows,**group_result,'mean_ic':float(ic[period].mean()),'quantile_mean':{str(k):float(v) for k,v in r[period].items()},'factor_weighted_mean_forward_return':float(fr[period].mean()),'rank_autocorrelation_previous_observation':float(ac.mean()),'quantile_turnover_previous_observation':{k:float(v) for k,v in turn.items()},'note':'Alphalens native qcut may drop tied cross-sections; rolling previous-observation lag may bridge sessions. Returns are gross, not compounded across overlapping horizons.'}

def pyfolio_stats(daily,benchmark,pf):
    r=pd.Series(daily,dtype=float).sort_index();b=pd.Series(benchmark,dtype=float).reindex(r.index);r.index=pd.to_datetime(r.index,utc=True);b.index=r.index
    if not len(r):return {}
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',RuntimeWarning);stats=pf.timeseries.perf_stats(r,factor_returns=b)
    return {str(k):float(v) if np.isfinite(v) else None for k,v in stats.items()}

def analyze_portfolios(store,c,phase,oof,selected,al,pf,audit_dir=None):
    """Frozen training shortlist. Gross forward cohort arithmetic vs actual daily ledger."""
    if not selected:return [],[],[]
    mapping=c.get('factor_groups');groups=None if mapping is None else np.array([mapping[s] for s in store.symbols]);gross_modes=('top_equal','top_factor','bottom_equal','universe_equal','long_short_gross','factor_weighted_gross')+(('group_neutral_gross',) if groups is not None else ());exec_modes=gross_modes[:4];configs=[(m,float(a),float(cost),bool(f)) for m in exec_modes for a in c['factor_accounts'] for cost in c['factor_costs'] for f in c['factor_fractional']];q=c['factor_quantiles'];minimum=c['factor_min_assets'];delay=c['execution_delay_minutes'];by_scope={scope:[(i,z) for i,z in enumerate(selected) if z['scope']==scope] for scope in SCOPES};states={(i,k):{'equity':a,'peak':a,'daily':{},'details':[]} for i in range(len(selected)) for k,(m,a,cost,f) in enumerate(configs)};gross={(i,m):{} for i in range(len(selected)) for m in gross_modes};events={(i,m):0 for i in range(len(selected)) for m in gross_modes};native_rows={i:[] for i in range(len(selected))}
    audits={}
    if audit_dir is not None and phase!='train':
        for i in range(len(selected)):
            for k,(mode,capital,cost,frac) in enumerate(configs):
                if mode in ('top_equal','top_factor') and capital in c['trade_audit_accounts'] and cost==1 and frac:
                    audits[i,k]=TradeReport(audit_dir/phase/f'factor_{i}_config_{k}',mapping)
    for rec in store.sessions:
        if rec['phase']!=phase:continue
        sid=rec['id'];date=rec['date'];s=store.read(sid)
        for scope,ts,x,names in panels(store,sid,oof,c):
            for i,spec in by_scope[scope]:
                if names[spec['index']]!=spec['factor']:raise ValueError('factor schema changed')
                h=spec['horizon'];y=forward(s,ts,h,delay);f=spec['sign']*x[:,:,spec['index']];pairs=schedule(ts,h,len(s.t),delay);idx={int(t):j for j,t in enumerate(ts)};jj=[idx[t] for t,z in pairs]
                # Fixed horizon Alphalens gets all cross-sections; bounded shortlist only.
                if h and phase!='train' and len(ts):
                    tt,aa=np.where(np.isfinite(f)&np.isfinite(y));native_rows[i].append(pd.DataFrame({'date':pd.to_datetime(s.t[ts[tt]],unit='ns',utc=True),'asset':np.asarray(s.symbols)[aa],'factor':f[tt,aa],'forward':y[tt,aa]}))
                for mode in gross_modes:
                    rr=[gross_path(f[j],y[j],mode,minimum,q,groups) for j in jj];gross[i,mode][date]=float(np.prod([1+z for z,ok in rr])-1);events[i,mode]+=sum(ok for z,ok in rr)
                batch=replay_factor_batch(s,ts,x,spec,c,configs,[states[i,k]['equity'] for k in range(len(configs))],[states[i,k]['peak'] for k in range(len(configs))],{k:audits[i,k] for k in range(len(configs)) if (i,k) in audits})
                for k,r in enumerate(batch):
                    z=states[i,k];z['equity']=r['final_equity'];z['peak']=r['peak'];z['daily'][date]=r['net_return'];z['details'].append(dict(date=date,**r))
    # Include cash days for no native OOF observations or no eligible trades.
    dates=[r['date'] for r in store.sessions if r['phase']==phase];native_report=[];gross_report=[];economic=[]
    for i,spec in enumerate(selected):
        if phase!='train':
            frame=pd.concat(native_rows[i],ignore_index=True) if native_rows[i] else pd.DataFrame();native_report.append(dict(phase=phase,**spec,**native_alphalens(frame,spec['horizon'],q,al,minimum,mapping)))
        bench={d:gross[i,'universe_equal'].get(d,0.) for d in dates}
        for mode in gross_modes:
            daily={d:gross[i,mode].get(d,0.) for d in dates};gross_report.append(dict(phase=phase,**spec,mode=mode,events=events[i,mode],net_return=None,gross_return=float(np.prod(1+np.array(list(daily.values())))-1),mean_daily_return=float(np.mean(list(daily.values()))),pyfolio=pyfolio_stats(daily,bench,pf),daily=daily,executable=False))
        for k,(mode,capital,cost,frac) in enumerate(configs):
            z=states[i,k];daily={d:z['daily'].get(d,0.) for d in dates};control=next(j for j,v in enumerate(configs) if v==('universe_equal',capital,cost,frac));b={d:states[i,control]['daily'].get(d,0.) for d in dates};details=z['details'];economic.append(dict(phase=phase,**spec,mode=mode,initial_equity=capital,cost_multiplier=cost,fractional=frac,final_equity=z['equity'],net_return=z['equity']/capital-1,mean_daily_pnl_pct=100*float(np.mean(list(daily.values()))),fees=sum(r['fees'] for r in details),turnover=sum(r['turnover'] for r in details),fills=sum(r['fills'] for r in details),partial_or_rejected=sum(r['partial_or_rejected'] for r in details),max_drawdown=max((r['max_drawdown'] for r in details),default=0.),risk_halt_sessions=sum(r['halted'] for r in details),pyfolio=pyfolio_stats(daily,b,pf),daily=daily))
    for (i,k),report in audits.items():
        dump(report.path/'configuration.json',dict(phase=phase,**selected[i],mode=configs[k][0],initial_equity=configs[k][1],cost_multiplier=configs[k][2],fractional=configs[k][3]));report.finish();report.native(pf)
    for row in economic:
        row['bayesian']=posterior(row['daily'],benchmark=next(z['daily'] for z in economic if z['mode']=='universe_equal' and z['factor']==row['factor'] and z['scope']==row['scope'] and z['horizon']==row['horizon'] and z['initial_equity']==row['initial_equity'] and z['cost_multiplier']==row['cost_multiplier'] and z['fractional']==row['fractional']),seed=c['seed'],draws=c['bayesian_draws']) if row['phase']!='train' and row['initial_equity'] in c['trade_audit_accounts'] else {'status':'not_selected'}
    return native_report,gross_report,economic

def clean(v):
    if isinstance(v,dict):return {str(k):clean(x) for k,x in v.items()}
    if isinstance(v,(tuple,list)):return [clean(x) for x in v]
    if isinstance(v,np.generic):return clean(v.item())
    if isinstance(v,float) and not np.isfinite(v):return None
    return v

def dump(p,v):p.write_text(json.dumps(clean(v),indent=2,allow_nan=False))

def run(store,c,out):
    # Fail closed: these are required libraries, not silently substituted.
    import alphalens as al
    import pyfolio as pf
    from importlib.metadata import version
    mapping=c.get('factor_groups')
    if mapping is not None and (set(store.symbols)-set(mapping) or any(not isinstance(mapping[s],str) or not mapping[s].strip() for s in store.symbols)):raise ValueError('factor_groups must map every universe symbol to a nonempty group label')
    dest=out/'factor_research';dest.mkdir(exist_ok=False);selected=[];allrows=[];native_report=[];gross=[];economic=[];ci=[]
    for phase in PHASES:
        oof=OOF(store,c,phase);df,series=scan(store,c,phase,oof);df.to_csv(dest/f'factor_screen_{phase}.csv',index=False);allrows.append(df)
        for (scope,h),(ids,a) in series.items():np.savez_compressed(dest/f'ic_daily_{phase}_{scope}_{h}.npz',sessions=ids,ic=a,features=df[(df.scope==scope)&(df.horizon==h)].factor.to_numpy(dtype=str))
        if phase=='train':
            selected=shortlist(df,c);dump(dest/'training_shortlist.json',selected)
            if not selected:raise ValueError('no eligible training factors; inspect training screen before RL')
        for spec in selected:
            key=(spec['scope'],spec['horizon']);a=series.get(key)
            if a is not None:ci.append(dict(phase=phase,**spec,ic_block_bootstrap_95=bootstrap(a[1][:,spec['index']],c['seed'])))
        a,b,d=analyze_portfolios(store,c,phase,oof,selected,al,pf,dest/'trade_audit');native_report+=a;gross+=b;economic+=d;del oof,series;print('factor phase complete',phase,'shortlist',len(selected),flush=True)
    registry=pd.concat(allrows,ignore_index=True)
    shap=out/'shap_forward_returns.csv'
    if shap.exists():
        sh=pd.read_csv(shap).rename(columns={'partition':'phase','horizon_minutes':'horizon','feature':'factor','rows':'shap_rows'})
        registry=registry.merge(sh[['phase','scope','horizon','factor','mean_abs_shap_bps','mean_shap_bps','shap_rows']],on=['phase','scope','horizon','factor'],how='left',validate='one_to_one')
    registry.to_csv(dest/'factor_registry.csv',index=False)
    registry[['phase','scope','horizon','factor','mean_ic','ic_se_hac','ic_ci_low','ic_ci_high','fdr_q','sessions']].to_csv(dest/'ic_decay.csv',index=False)
    registry[['phase','scope','factor','rank_autocorrelation']].drop_duplicates().to_csv(dest/'factor_autocorrelation.csv',index=False)
    registry[['phase','scope','horizon','factor','quantile_spread']+[f'q{k+1}_return' for k in range(c['factor_quantiles'])]].to_csv(dest/'quantile_returns.csv',index=False)
    registry[['phase','scope','factor']+[f'q{k+1}_turnover' for k in range(c['factor_quantiles'])]].drop_duplicates().to_csv(dest/'quantile_turnover.csv',index=False)
    dump(dest/'alphalens_registry.json',native_report);dump(dest/'gross_portfolios.json',gross);dump(dest/'economic_factor_registry.json',economic);dump(dest/'shortlist_ic_bootstrap.json',ci)
    reports=dest/'pyfolio_reports';reports.mkdir();metrics=[]
    for kind,rows in [('gross',gross),('net',economic)]:
        for row in rows:
            metrics.append({'kind':kind,**{k:v for k,v in row.items() if k not in ('daily','pyfolio','bayesian')},**{'pyfolio_'+k:v for k,v in row['pyfolio'].items()}})
    pd.DataFrame(metrics).to_csv(reports/'performance_summary.csv',index=False)
    dump(dest/'COMPLETE.json',dict(complete=True,status='exploratory_not_certified',fingerprint=store.fingerprint,alphalens=version('alphalens-reloaded'),pyfolio=version('pyfolio-reloaded'),selected=len(selected),screen_rows=sum(len(d) for d in allrows),economic_configurations=len(economic),fresh_evaluation=False,scope='factor research only; no evaluation-derived RL inputs',horizon_zero='final scheduled liquidation open',quantiles='midrank bins, tied groups not split',native_alphalens='shortlisted fixed horizons on precomputed labels',warnings=['retrospective complete-session universe','no short execution','gross forward cohort returns exclude all costs','group-neutral gross analysis requires user-supplied mapping; no group-neutral execution','factor selection on training IC, not SHAP or validation PnL','factor research does not automatically prune or augment RL inputs']))

def preflight():
    """Fail early if either native library is missing/incompatible, before loading data."""
    try:
        import alphalens as al
        import pyfolio as pf
    except ImportError as exc:
        raise RuntimeError('Install alphalens-reloaded and pyfolio-reloaded from requirements.txt before starting V11.1') from exc
    dates=pd.date_range('2024-01-02',periods=12,freq='B',tz='UTC');f=pd.DataFrame([(d,str(j),float(j),j*.0001) for d in dates for j in range(20)],columns=['date','asset','factor','forward']);r=native_alphalens(f,5,5,al,10)
    if r['status']!='computed' or not np.isclose(r['mean_ic'],1):raise RuntimeError('native Alphalens compatibility test failed')
    z=pyfolio_stats({str(d):.001*(i%3-1) for i,d in enumerate(dates)},{str(d):.0002*(i%2) for i,d in enumerate(dates)},pf)
    if not z:raise RuntimeError('native Pyfolio compatibility test failed')
