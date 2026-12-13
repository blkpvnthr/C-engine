"""V10 historical replay and fixed-policy economic benchmarks; no brokerage APIs."""
import argparse, datetime, itertools, json, os, time, uuid, gzip, csv
from pathlib import Path
import numpy as np
import torch
from replay import Market, verify, load, sha, require
from environment import ReplayEnv
from policies import policy_grid, RidgePolicy
ROOT=Path(__file__).resolve().parent

def dump(p,v):
    def conv(x):
        if isinstance(x,np.ndarray):return x.tolist()
        if isinstance(x,np.generic):return x.item()
        raise TypeError(type(x))
    p=Path(p);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(v,indent=2,default=conv,allow_nan=False));tmp.replace(p)

def gzip_write(p,v):
    with gzip.open(p,'wt',encoding='utf-8',compresslevel=3) as f:json.dump(v,f,separators=(',',':'),allow_nan=False)

def require_mps():
    if os.environ.get('PYTORCH_ENABLE_MPS_FALLBACK','0')!='0' or not torch.backends.mps.is_available():raise RuntimeError('MPS required; unset PYTORCH_ENABLE_MPS_FALLBACK')
    return torch.device('mps')

def check(c):
    for k in ['participation','max_weight','max_exposure','drawdown_limit']:
        require(0<c[k]<=1,'invalid '+k)
    for k in ['commission_bps','half_spread_bps','slippage_bps','impact_bps','min_order_dollars','drawdown_penalty','turnover_penalty']:
        require(np.isfinite(c[k]) and c[k]>=0,'invalid '+k)
    require(int(c['execution_delay_minutes'])==c['execution_delay_minutes'] and 1<=c['execution_delay_minutes']<=4,'execution delay must be 1..4 minutes')
    require(c['fresh_evaluation'] is False,'existing snapshot is not fresh')
    require(set(c['partitions'])<={'train','validation','evaluation'},'invalid partition')
    if 'ridge_5m' in c['strategies']:require(c['partitions'][0]=='train' and c['ridge_penalty']>0 and c['ridge_warmup_sessions']>0 and c['ridge_refit_sessions']>0,'ridge requires training first and positive settings')

def configs(c):
    return [dict(strategy=s,starting_equity=e,cost_multiplier=m,fractional=f) for s,e,m,f in itertools.product(c['strategies'],c['accounts'],c['cost_multipliers'],[True,False] if c.get('compare_whole_shares',True) else [c['fractional']])]

def summarize(rows,initial):
    equity=np.array([r['equity'] for r in rows]); previous=np.r_[initial,equity[:-1]]; r=equity/previous-1; sd=r.std(ddof=1) if len(r)>1 else 0.; downside=np.sqrt(np.mean(np.minimum(r,0)**2));
    return dict(sessions=len(r),initial_equity=initial,final_equity=float(equity[-1]),net_return=float(equity[-1]/initial-1),daily_sharpe=float(np.sqrt(252)*r.mean()/sd) if sd>1e-12 else None,daily_sortino=float(np.sqrt(252)*r.mean()/downside) if downside>1e-12 else None,max_drawdown=max(x['max_drawdown'] for x in rows),execution_cost=sum(x['execution_cost'] for x in rows),turnover_dollars=sum(x['turnover'] for x in rows),terminal_turnover_dollars=sum(x['terminal_turnover'] for x in rows),fills=sum(x['fills'] for x in rows),partial_or_rejected=sum(x['partial_or_rejected'] for x in rows),risk_halt_sessions=sum(x['halted'] for x in rows),reward=sum(x['reward'] for x in rows))

def run(root,c,device):
    check(c);start=time.perf_counter();run,key,schema,cm=verify(root,c);market=Market(root,run,key,schema,cm,c['memory_gib']);out=root/'results_v10'/(datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+uuid.uuid4().hex[:6]);out.mkdir(parents=True);cfg=configs(c);B=len(cfg);initial=np.array([x['starting_equity'] for x in cfg],float);cost=np.array([x['cost_multiplier'] for x in cfg]);frac=np.array([x['fractional'] for x in cfg]);dump(out/'manifest.json',dict(version='10.0',source=str(run),fingerprint=key,config=c,backend=str(device),ledger='cpu_fp64',configurations=cfg,code={p.name:sha(p) for p in ROOT.glob('*.py')},status='exploratory_not_certified',scope='limited_smoke' if c['max_sessions_per_partition'] else 'full_configured_history'))
    registry={};hashes={};coverage={};ref_grids={};ridge_registry={};regimes={}
    dump(out/'environment_schema.json',dict(symbols=schema['symbols'],representations=schema['feature_names'],market='[batch,asset,2*k]; standardized feature values then availability mask',asset_state=['position_weight','shares','last_completed_close','last_completed_minute_volume','tradable','unrealized_pnl_over_equity','open_order_shares_ioc_zero'],portfolio=['log_starting_account_equity','log_current_equity','cash_over_equity','drawdown','gross_exposure','session_execution_cost_over_session_start_equity','buying_power_over_equity','session_realized_pnl_over_session_start_equity','session_time_fraction','risk_halted','fractional_enabled','cost_multiplier','max_target_weight','max_target_exposure','min_order_dollars_over_equity'],action='[batch,asset] long-only target weights; clipped and normalized',execution='delayed opening print, no broker',terminal='daily flat at scheduled last-minute open; uncapped terminal liquidity assumption',reward='log equity ratio minus drawdown and optional turnover penalties'))
    regime_enabled=c.get('regimes_enabled',True)
    if regime_enabled:
        thresholds=np.asarray(load(run/'regime_registry.json')['thresholds'],float);require(thresholds.shape==(2,) and np.isfinite(thresholds).all() and thresholds[0]<thresholds[1],'invalid volatility regime thresholds')
        with np.load(run/'scaler.npz',allow_pickle=False) as sc:
            j=list(sc['features']).index('1m_std_return');vol_mu=float(sc['mean'][j]);vol_sd=float(sc['sd'][j])
    for rep in c['representations']:
        registry[rep]={};hashes[rep]={};coverage[rep]={};regimes[rep]={};vol_idx=schema['feature_names'][rep].index('1m_std_return') if regime_enabled else None;ridge=RidgePolicy(schema['candidates'][rep]['k'],c,device) if 'ridge_5m' in c['strategies'] else None
        for part in c['partitions']:
            print('Replay',rep,part,flush=True);equity=initial.copy();peak=equity.copy();history=[[] for _ in cfg]; dates=[];grid_hash=[];obs_count=0;regcount=np.zeros(4,int);regret=np.zeros((4,B));regturn=np.zeros((4,B));regreward=np.zeros((4,B))
            for session in market.sessions(rep,part,c['max_sessions_per_partition']):
                dates.append(session.date);grid_hash.append(__import__('hashlib').sha256(session.present.tobytes()).hexdigest());obs_count+=int(session.present.sum());scores=policy_grid(session,schema['feature_names'][rep],c,device);
                if ridge is not None:scores['ridge_5m']=ridge.scores(session)
                env=ReplayEnv(session,c,equity,device,cost,frac,peak,initial);require(not env.done,'empty actionable session');
                # RL API smoke check on actual first session for each configuration group.
                if len(dates)==1:
                    ob=env.observe();require(ob['market'].shape==(B,len(schema['symbols']),2*schema['candidates'][rep]['k']),'observation shape mismatch');require(bool(torch.isfinite(ob['portfolio']).all().item()),'invalid portfolio tensor')
                while not env.done:
                    a=np.stack([scores[x['strategy']][env.t] for x in cfg]);old=env.last_equity.copy();g=3
                    if regime_enabled:
                        tt=env.t;valid=session.present[tt]&session.mask[tt,:,vol_idx];v=session.x[tt,valid,vol_idx]*vol_sd+vol_mu
                        if len(v):g=int(np.digitize(np.median(v),thresholds))
                    _,reward,_,info=env.step(a,return_observation=False);regcount[g]+=1;regret[g]+=np.log(info['equity']/old);regturn[g]+=info['turnover'];regreward[g]+=reward
                equity=env.cash.copy();peak=env.peak.copy()
                if ridge is not None and part=='train':ridge.update(session)
                for i in range(B):history[i].append(dict(date=session.date,equity=float(equity[i]),max_drawdown=float(env.maxdd[i]),execution_cost=float(env.fees[i]),turnover=float(env.turnover[i]),terminal_turnover=float(env.terminal_turnover[i]),fills=int(env.trades[i]),partial_or_rejected=int(env.rejected[i]),halted=bool(env.halted[i]),reward=float(env.reward_total[i])))
                if torch.device(device).type=='mps' and torch.mps.driver_allocated_memory()>c['memory_gib']*2**30:raise MemoryError('MPS allocation exceeds budget')
                if len(dates)%50==0:print(rep,part,len(dates),'sessions',flush=True)
            if ridge is not None and part=='train':
                ridge.fit();ridge_registry[rep]=dict(training_rows=ridge.n,training_sessions=ridge.days,fit_through=ridge.last_fit,available=ridge.beta is not None,objective='5-minute execution-open return; train-only')
                if ridge.beta is not None:np.savez_compressed(out/f'{rep}_ridge.npz',beta=ridge.beta,fit_through=ridge.last_fit,features=np.array(schema['feature_names'][rep]),fingerprint=key)
                dump(out/'ridge_registry.json',ridge_registry)
            require(bool(dates),'no sessions for '+part);signature=(dates,grid_hash);require(part not in ref_grids or ref_grids[part]==signature,'representation replay grids differ');ref_grids[part]=signature;coverage[rep][part]=dict(sessions=len(dates),first=dates[0],last=dates[-1],instrument_observations=obs_count);hashes[rep][part]=market.hashes;registry[rep][part]=[dict(configuration=x,**summarize(h,x['starting_equity'])) for x,h in zip(cfg,history)];gzip_write(out/f'{rep}_{part}_daily.json.gz',history);
            if regime_enabled:
                regimes[rep][part]=dict(decisions=regcount,configurations=[dict(configuration=x,log_return_sum=regret[:,i],turnover_dollars=regturn[:,i],reward_sum=regreward[:,i]) for i,x in enumerate(cfg)]);dump(out/'regime_registry.json',dict(order=['low','moderate','high','unknown'],classification='decision-time cross-sectional median of available 1m_std_return; thresholds inherited from v9.1; not identical to instrument-level supervised regimes',thresholds=thresholds,results=regimes))
            dump(out/'economic_registry.json',registry);dump(out/'coverage.json',coverage)
    with open(out/'benchmark_summary.csv','w',newline='') as f:
        rows=[dict(representation=rep,partition=part,**r['configuration'],**{k:v for k,v in r.items() if k!='configuration'}) for rep,parts in registry.items() for part,records in parts.items() for r in records];writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    dump(out/'input_hashes.json',hashes);dump(out/'runtime_registry.json',dict(seconds=time.perf_counter()-start,backend=str(device),ledger='cpu_fp64',configurations_per_representation=B,representations=len(c['representations']),partitions=len(c['partitions'])));dump(out/'COMPLETE.json',dict(complete=True,status='exploratory_not_certified',fingerprint=key,fresh_evaluation=False,live_execution=False,scope='limited_smoke' if c['max_sessions_per_partition'] else 'full_configured_history'));print('Results:',out,flush=True);return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',default=str(ROOT/'config.json'));p.add_argument('--smoke',action='store_true',help='run three sessions per partition, not full research');a=p.parse_args();c=load(a.config)
    if a.smoke:c['max_sessions_per_partition']=3
    run(ROOT.parent,c,require_mps())
if __name__=='__main__':main()
