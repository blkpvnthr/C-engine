"""V11 simulation research entry point. No live connectivity."""
import argparse,json,os,time,hashlib,sys
from pathlib import Path
import numpy as np
import torch
from data import Store
from trainer import pretrain,Learner
ROOT=Path(__file__).resolve().parent

def main():
    p=argparse.ArgumentParser();p.add_argument('--factor-only',action='store_true');p.add_argument('--smoke',action='store_true');p.add_argument('--cpu-test',action='store_true');p.add_argument('--config',type=Path,default=ROOT/'config.json');p.add_argument('--seed',type=int);p.add_argument('--resume',type=Path);args=p.parse_args();c=json.loads(args.config.read_text());
    if args.seed is not None:c['seed']=args.seed
    if args.smoke:c.update(max_sessions=4,forecast_epochs=1,episodes=2,warmup=16,batch=8,replay_capacity=4096,update_every=16,width=32,forecast_width=32,eval_accounts=[821,10000],cost_multipliers=[1],use_prior_features=False,lightgbm_horizons=[5,0],lightgbm_rounds=20,lightgbm_max_rows=2000,shap_rows=64,factor_horizons=[5,0],factor_min_assets=5,factor_min_sessions=2,factor_top_per_scope=1,factor_accounts=[821],factor_costs=[1],factor_fractional=[True])
    if args.cpu_test and not args.smoke:raise SystemExit('CPU permitted only for explicit smoke test')
    if not args.cpu_test and not args.factor_only and (os.environ.get('PYTORCH_ENABLE_MPS_FALLBACK')=='1' or not torch.backends.mps.is_available()):raise SystemExit('MPS required; disable fallback')
    # Factor-only research is CPU by design; neural RL still requires MPS.
    from factor_research import preflight
    preflight()
    device='cpu' if args.cpu_test or args.factor_only else 'mps';torch.manual_seed(c['seed']);torch.set_num_threads(4);start=time.monotonic();root=ROOT.parent
    out=args.resume.resolve() if args.resume else root/'results_v11_1'/time.strftime('%Y%m%dT%H%M%SZ',time.gmtime());out.mkdir(parents=True,exist_ok=bool(args.resume));store=Store(root,c,out)
    if args.resume:
        if args.factor_only:raise ValueError('factor-only cannot resume RL checkpoint')
        assert json.loads((out/'factor_research'/'COMPLETE.json').read_text())['complete'],'mandatory factor stage incomplete'
        manifest=json.loads((out/'manifest.json').read_text());assert manifest['config']==c and manifest['code_hashes']=={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in ROOT.glob('*.py')},'resume config/code mismatch';store.sessions=json.loads((out/'sessions.json').read_text());store.symbols=manifest['symbols'];store.fingerprint=manifest['fingerprint'];rl=json.loads((out/'forecast_registry.json').read_text())['rl_sessions'];history=json.loads((out/'train.json').read_text()) if (out/'train.json').exists() else []
    else:
        store.prepare();manifest={'config':c,'fingerprint':store.fingerprint,'symbols':store.symbols,'backend':device,'code_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in ROOT.glob('*.py')},'fresh_evaluation':False,'live_execution':False,'universe_selection':'retrospective complete-session filter'};(out/'manifest.json').write_text(json.dumps(manifest,indent=2));history=[]
        if c.get('lightgbm_enabled'):
            from lightgbm_benchmark import benchmark
            benchmark(store,c,out)
        from factor_research import run as factor_run
        factor_run(store,c,out)
        if args.factor_only:
            print('Factor research results:',out,flush=True);return
        rl,_=pretrain(store,c,device,out)
    agent=Learner(store,c,device,rl)
    if args.resume:agent.restore(out/'checkpoint.pt');history=history[:agent.episodes_completed]
    print('Online trainable RL parameters',agent.params,flush=True)
    # The budget is a guard, not a guarantee of OS memory pressure.
    replay_bytes=sum(v.nbytes for v in vars(agent.replay).values() if isinstance(v,np.ndarray));print('Replay bytes',replay_bytes,flush=True)
    if replay_bytes>c['memory_gib']*2**30/2:raise MemoryError('replay exceeds half memory budget')
    for ep in range(len(history),c['episodes']):
        sid=int(agent.rng.choice(rl));equity=float(np.exp(agent.rng.uniform(np.log(500),np.log(1e6))));result=agent.episode(sid,equity,float(agent.rng.uniform(1,2)),bool(agent.rng.integers(2)),True);history.append(result);print('episode',ep,result,'updates',agent.updates,flush=True)
        if device=='mps' and torch.mps.driver_allocated_memory()+replay_bytes>c['memory_gib']*2**30:raise MemoryError('MPS + replay exceeds configured budget')
        if (ep+1)%c['checkpoint_every']==0 or ep+1==c['episodes']:
            (out/'train.json').write_text(json.dumps(history,indent=2));agent.episodes_completed=len(history);agent.checkpoint(out/'checkpoint.pt')
    # Frozen deterministic policy; compound equity chronologically, no gradient updates.
    from trade_analysis import TradeReport,posterior
    import pyfolio as pf
    rows=[]
    for phase in ('validation','evaluation'):
        ids=[s['id'] for s in store.sessions if s['phase']==phase]
        for initial in c['eval_accounts']:
            for cost in c['cost_multipliers']:
                for frac in c['eval_fractional']:
                    e=float(initial);peak=e;daily=[]
                    audit=TradeReport(out/'rl_trade_audit'/phase/f'{initial}_{cost}_{frac}',c.get('factor_groups')) if initial in c['trade_audit_accounts'] and cost==1 and frac else None
                    for sid in ids:
                        r=agent.episode(sid,e,cost,frac,False,peak=peak,trade_report=audit);e=r['final_equity'];peak=r['peak'];daily.append(r)
                    if audit is not None:audit.finish();audit.native(pf)
                    rows.append({'bayesian':posterior([r['net_return'] for r in daily],seed=c['seed'],draws=c['bayesian_draws']),'phase':phase,'initial':initial,'cost':cost,'fractional':frac,'final':e,'mean_daily_pnl_pct':100*float(np.mean([r['net_return'] for r in daily])),'net_return':e/initial-1,'daily':daily});print(phase,initial,cost,frac,e,flush=True)
    (out/'economic_registry.json').write_text(json.dumps(rows,indent=2));(out/'COMPLETE.json').write_text(json.dumps({'complete':True,'status':'exploratory_not_certified','fingerprint':store.fingerprint,'fresh_evaluation':False,'live_execution':False,'smoke':args.smoke,'seconds':time.monotonic()-start,'trainable_rl_parameters':agent.params,'updates':agent.updates,'atlas_calls':agent.atlas.calls,'external_atlas_calls':agent.atlas.external_calls},indent=2));print('Results:',out,flush=True)
if __name__=='__main__':main()
