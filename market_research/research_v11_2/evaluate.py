"""M0/M1: read-only V11.1 checkpoint import, batched policy inference, original FP64 ledgers."""
import argparse, hashlib, itertools, json, os, sys, time, re
from pathlib import Path
import numpy as np
import torch

HERE=Path(__file__).resolve().parent

def digest(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(8*1024*1024),b''):h.update(b)
    return h.hexdigest()

def read(p):return json.loads(p.read_text())
def atomic(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+'.tmp')
    with tmp.open('w') as f:json.dump(obj,f,allow_nan=False);f.flush();os.fsync(f.fileno())
    os.replace(tmp,p)

def bind(root):
    sys.dont_write_bytecode=True
    sys.path.insert(0,str(root/'research_v11_1'))
    from data import Store
    from model import DDQN, Actor
    from env import TradingEnv, MinuteLedger
    from numerical import install_stable_lot
    install_stable_lot(MinuteLedger)
    from atlas import Atlas
    from trade_analysis import enable, round_trips, TradeReport, posterior
    return Store,DDQN,Actor,TradingEnv,Atlas,enable,round_trips,TradeReport,posterior

class Policy:
    def __init__(self,q,actor,device):self.q=q;self.actor=actor;self.device=device
    @torch.no_grad()
    def act(self,x,obs):
        # Transfer a single market slice, expand across independent portfolio states.
        x=x.unsqueeze(0).expand(len(obs),-1,-1).contiguous()
        a=torch.as_tensor(np.stack([o['asset'] for o in obs]),device=self.device)
        g=torch.as_tensor(np.stack([o['portfolio'] for o in obs]),device=self.device)
        mask=torch.as_tensor(np.stack([o['action_mask'] for o in obs]).astype(bool),device=self.device)
        if not mask.any(1).all().item():raise ArithmeticError('empty action mask')
        values=self.q(x,(a,g));d=values.masked_fill(~mask,-1e9).argmax(1)
        u,_=self.actor(x,(a,g),d,True)
        d=d.cpu().numpy();u=u.cpu().numpy()
        if not np.isfinite(u).all() or not np.isfinite(values.cpu().numpy()).all():raise ArithmeticError('nonfinite policy output')
        return d,u

def _simulate(session,c,policy,configs,equities,peaks,api,batch_size,trace=False,audit_all=False):
    _,_,_,Env,Atlas,enable,round_trips,_,_=api
    t0=time.perf_counter();atlas=Atlas(c.get('atlas_command'),c['deadband'])
    envs=[Env(session,c,e,k,f,atlas,peak=p) for (_,k,f),e,p in zip(configs,equities,peaks)]
    obs=[e.reset()[0] for e in envs]; audits=[audit_all or (a in c['trade_audit_accounts'] and k==1 and f) for a,k,f in configs]
    for e,flag in zip(envs,audits):
        if flag:enable(e.ledger)
    totals=np.zeros(len(envs));info=[None]*len(envs);traces=[[] for _ in envs];done=False;calls=0;infer=ledger=0.
    market=torch.as_tensor(np.array(session.x),device=policy.device)
    while not done:
        t=envs[0].ledger.t
        # A hold-only mask makes the original actor output exactly zero. Still execute the original ledger, including pending orders and risk checks.
        active=[i for i,o in enumerate(obs) if np.count_nonzero(o['action_mask'])>1];ds=np.zeros(len(envs),np.int64);us=np.zeros((len(envs),4),np.float32)
        start=time.perf_counter()
        for offset in range(0,len(active),batch_size):
            ix=active[offset:offset+batch_size];d,u=policy.act(market[t],[obs[i] for i in ix]);ds[ix]=d;us[ix]=u;calls+=1
        infer+=time.perf_counter()-start;start=time.perf_counter();flags=[]
        for i,e in enumerate(envs):
            obs[i],r,flag,_,info[i]=e.step({'decision':int(ds[i]),'params':us[i]});totals[i]+=r;flags.append(flag)
            if trace:traces[i].append((int(ds[i]),us[i].tolist(),info[i]['equity'],info[i]['fills']))
        if len(set(flags))!=1:raise ArithmeticError('session clocks diverged')
        done=flags[0];ledger+=time.perf_counter()-start
    rows=[]
    for i,(e,k,f) in enumerate(configs):
        l=envs[i].ledger;v=info[i];initial=equities[i]
        if not np.isclose(totals[i],v['equity']/initial-1,atol=1e-8):raise ArithmeticError('daily reward mismatch')
        if np.any(l.qty!=0):raise ArithmeticError('terminal inventory not flat')
        row=dict(exit_events=l.exit_events,session=None,equity=initial,cost=k,fractional=f,net_return=float(totals[i]),final_equity=v['equity'],fees=v['fees'],fills=v['fills'],max_drawdown=float(l.maxdd[0]),peak=float(l.peak[0]))
        fills=l.audit_fills if audits[i] else None
        if fills is not None:round_trips(fills,v['equity']-initial,c.get('factor_groups'))
        rows.append({'daily':row,'audit_fills':fills})
    return rows,traces,dict(seconds=time.perf_counter()-t0,inference_seconds=infer,ledger_seconds=ledger,policy_calls=calls)

def simulate(session,c,policy,configs,equities,peaks,api,batch_size,trace=False,audit_all=False):
    # V11.1 starts each day flat and carries the portfolio high-water mark.
    # A previously halted account cannot trade for this entire day; all marks are cash.
    # Use the unchanged ledger constructor to determine the halt rather than a rounded threshold.
    if trace:return _simulate(session,c,policy,configs,equities,peaks,api,batch_size,trace,audit_all)
    _,_,_,Env,_,_,_,_,_=api
    start=time.perf_counter();rows=[None]*len(configs);active=[]
    for i,(a,k,f) in enumerate(configs):
        env=Env(session,c,equities[i],k,f,None,peak=peaks[i]);env.reset();l=env.ledger
        if not l.halted[0]:active.append(i);continue
        assert not l.qty.any() and not l.pending_change.any() and not l.pending_action
        e=float(equities[i]);row=dict(exit_events=l.exit_events,session=None,equity=e,cost=k,fractional=f,net_return=0.,final_equity=e,fees=0.,fills=0,max_drawdown=float(l.maxdd[0]),peak=float(l.peak[0]))
        rows[i]={'daily':row,'audit_fills':[] if audit_all or (a in c['trade_audit_accounts'] and k==1 and f) else None}
    perf=dict(inference_seconds=0.,ledger_seconds=0.,policy_calls=0)
    if active:
        rr,_,perf=_simulate(session,c,policy,[configs[i] for i in active],[equities[i] for i in active],[peaks[i] for i in active],api,batch_size,False,audit_all)
        for i,r in zip(active,rr):rows[i]=r
    perf.update(seconds=time.perf_counter()-start,halted_flat_skipped=len(configs)-len(active))
    return rows,[[] for _ in configs],perf

def is_terminal_dust(fill):
    q = abs(float(fill['amount']))
    price = abs(float(fill['price']))
    cost = abs(float(fill.get('execution_cost', 0)))
    commission = abs(float(fill.get('commission', 0)))

    return (
        bool(fill.get('terminal', False))
        and q <= 1e-12
        and q * price <= 1e-8
        and cost + commission <= 1e-8
    )

def parity(session,c,policy,configs,api,batch_size):
    equities=[float(a) for a,_,_ in configs]
    # Scalar reference uses the original unbatched forward path even for hold-only states.
    # Force all masks through Policy.act by using independent original Learner.act-equivalent calls below.
    _,_,_,Env,Atlas,enable,round_trips,_,_=api
    refs=[];traces=[];start=time.perf_counter()
    for (a,k,f),e in zip(configs,equities):
        env=Env(session,c,e,k,f,Atlas(c.get('atlas_command'),c['deadband']),peak=e);o,_=env.reset();enable(env.ledger);done=False;tr=[];total=0.
        while not done:
            d,u=policy.act(torch.as_tensor(np.array(o['market']),device=policy.device),[o]);o,r,done,_,info=env.step({'decision':int(d[0]),'params':u[0]});total+=r;tr.append((int(d[0]),u[0].tolist(),info['equity'],info['fills']))
        round_trips(env.ledger.audit_fills,info['equity']-e,c.get('factor_groups'));refs.append((info,env.ledger.audit_fills,env.ledger.exit_events,total));traces.append(tr)
    scalar=time.perf_counter()-start
    rows,bt,perf=simulate(session,c,policy,configs,equities,equities,api,batch_size,True,True)
    for i,((ref,rf,events,total),row) in enumerate(zip(refs,rows)):
        a=traces[i];b=bt[i];assert len(a)==len(b)
        scalar_dust = sum(is_terminal_dust(f) for f in rf)
        batch_dust = sum(
            is_terminal_dust(f) for f in row['audit_fills']
        )

        if scalar_dust or batch_dust:
            print(
                'TERMINAL DUST',
                configs[i],
                scalar_dust,
                batch_dust,
                flush=True
            )

        for j,(x,y) in enumerate(zip(a,b)):
            scalar_count = x[3]
            batch_count = y[3]

            if j == len(a)-1:
                scalar_count -= scalar_dust
                batch_count -= batch_dust

            if x[0]!=y[0] or scalar_count!=batch_count:
                print("PARITY DIAGNOSTIC", flush=True)
                print("Configuration:", configs[i], flush=True)
                print("Step:", j, flush=True)
                print("Scalar:", x, flush=True)
                print("Batched:", y, flush=True)
                print("Scalar fills:", json.dumps(rf, default=str), flush=True)
                print("Batched fills:", json.dumps(row['audit_fills'], default=str), flush=True)
                raise ArithmeticError(f'parity action/fill mismatch config={configs[i]} step={j}: {x} vs {y}')
            np.testing.assert_allclose(x[1],y[1],rtol=0,atol=2e-5)
            np.testing.assert_allclose(x[2],y[2],rtol=1e-7,atol=0.01)
        z=row['daily']
        assert z['exit_events']==events
        assert (
            z['fills']-batch_dust
            == ref['fills']-scalar_dust
        )
        np.testing.assert_allclose([z['final_equity'],z['fees']],[ref['equity'],ref['fees']],rtol=1e-7,atol=.01)
        af = [
            f for f in row['audit_fills']
            if not is_terminal_dust(f)
        ]
        rf = [f for f in rf if not is_terminal_dust(f)]
        assert len(af)==len(rf)
        for x,y in zip(af,rf):
            assert (x['symbol'],x['timestamp_ns'],x['terminal'])==(y['symbol'],y['timestamp_ns'],y['terminal'])
            np.testing.assert_allclose(x['amount'],y['amount'],rtol=2e-5,atol=2e-6)
    # Verify the flat-halt fast path against the full original minute ledger.
    halted_peaks=[e/(1-c['drawdown_limit'])+e*.01 for e in equities]
    slow,_,_=_simulate(session,c,policy,configs,equities,halted_peaks,api,batch_size,True,True)
    fast,_,_=simulate(session,c,policy,configs,equities,halted_peaks,api,batch_size,False,True)
    if slow!=fast:raise ArithmeticError('flat halted-account shortcut parity failed')
    return dict(scalar_seconds=scalar,batched_seconds=perf['seconds'],speedup=scalar/perf['seconds'],configs=len(configs),**{k:v for k,v in perf.items() if k!='seconds'})

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--checkpoint',type=Path);p.add_argument('--control-log',type=Path);p.add_argument('--batch-size',type=int,default=44);p.add_argument('--parity-only',action='store_true');p.add_argument('--parity-sessions',type=int,default=2);p.add_argument('--cpu-test',action='store_true');p.add_argument('--no-pyfolio',action='store_true');args=p.parse_args()
    if args.batch_size<1 or args.parity_sessions<1:raise ValueError('positive batch and parity sizes required')
    if args.cpu_test and not args.parity_only:raise ValueError('CPU only for parity diagnostics')
    device='cpu' if args.cpu_test else 'mps'
    if device=='mps' and (not torch.backends.mps.is_available() or os.getenv('PYTORCH_ENABLE_MPS_FALLBACK')=='1'):raise RuntimeError('MPS required without fallback')
    torch.set_num_threads(1);root=HERE.parent;source=args.source.resolve();out=args.output.resolve();ck=(args.checkpoint or source/'checkpoint.pt').resolve()
    if out==source or source in out.parents or out in source.parents:raise ValueError('output must be separate from original run')
    manifest=read(source/'manifest.json');c=manifest['config'];sessions=read(source/'sessions.json');history=read(source/'train.json');rl=read(source/'forecast_registry.json')['rl_sessions']
    hashes={p.name:digest(p) for p in (root/'research_v11_1').glob('*.py')}
    if hashes!=manifest['code_hashes']:raise ValueError('original V11.1 source differs from checkpoint manifest; restore original source before benchmarking')
    if c.get('atlas_command'):raise ValueError('external ATLAS is not supported by M0/M1')
    if not (source/'market_store').is_dir():raise FileNotFoundError('original market_store is required, not just checkpoint backup')
    api=bind(root);Store,DDQN,Actor,_,_,_,_,Report,posterior=api
    store=Store(root,c,source);store.sessions=sessions;store.symbols=manifest['symbols'];store.fingerprint=manifest['fingerprint']
    print('Reading trusted local checkpoint (pickle)',flush=True)
    z=torch.load(ck,map_location='cpu',weights_only=False,mmap=True)
    if z['config']!=c or z['sessions']!=sessions or z['fingerprint']!=store.fingerprint or z['episodes_completed']!=len(history) or len(history)!=c['episodes']:raise ValueError('checkpoint provenance or training completion mismatch')
    n=len(store.symbols);d=store.market(rl[0],5).shape[-1];q=DDQN(d,n,c['width']).to(device);actor=Actor(d,n,c['width']).to(device);q.load_state_dict(z['models']['q'],strict=True);actor.load_state_dict(z['models']['actor'],strict=True);updates=z['updates'];del z
    # Original evaluation leaves online models in train mode (no dropout); preserve this for kernel parity.
    policy=Policy(q,actor,device);configs=list(itertools.product(c['eval_accounts'],c['cost_multipliers'],c['eval_fractional']))
    print('Imported',len(history),'episodes',updates,'updates;',len(configs),'portfolio scenarios',flush=True)
    # Hash the actual cache inputs as well as code and model. These are current-content hashes, not a historical cache attestation.
    selected=[s for s in sessions if s['phase'] in ('validation','evaluation')];inputs={}
    for rec in selected:
        folder=store.cache/str(rec['id']);names=['base.npy','bars.npy','t.npy','present.npy','anchors.npy','continuous.npy']+(['prior0.npz','prior1.npz'] if c['use_prior_features'] else [])
        for name in names:inputs[f"{rec['id']}/{name}"]=digest(folder/name)
    identity=dict(version='11.2-M0-M1',source=str(source),checkpoint_sha256=digest(ck),fingerprint=store.fingerprint,config=c,source_hashes=hashes,ledger_hashes={p.name:digest(p) for p in (root/'research_v10').glob('*.py')},evaluator_sha256=digest(Path(__file__)),numerical_sha256=digest(HERE/'numerical.py'),input_hashes=inputs,session_registry_sha256=digest(source/'sessions.json'),source_manifest_sha256=digest(source/'manifest.json'),forecast_registry_sha256=digest(source/'forecast_registry.json'),device=device,torch_version=str(torch.__version__),batch_size=args.batch_size,configs=[list(x) for x in configs],updates=updates,control_log_sha256=digest(args.control_log) if args.control_log else None)
    out.mkdir(parents=True,exist_ok=True);mp=out/'manifest.json'
    if mp.exists() and read(mp)!=identity:raise ValueError('output provenance mismatch; use new output directory')
    atomic(mp,identity)
    parity_ids=[s['id'] for s in selected if s['phase']=='validation'][:args.parity_sessions]
    if not parity_ids or not any(s['phase']=='evaluation' for s in selected):raise ValueError('both validation and evaluation sessions required')
    pp=out/'parity.json';results=read(pp) if pp.exists() else []
    if [r['session'] for r in results]!=parity_ids:
        results=[]
        for sid in parity_ids:
            result=parity(store.episode(sid),c,policy,configs,api,args.batch_size);result['session']=sid;results.append(result);print('PARITY PASS',result,flush=True)
        atomic(pp,results)
    else:print('Reusing parity results for identical input manifest',flush=True)
    if args.parity_only:return
    start=time.monotonic();allrows=[]
    for phase in ('validation','evaluation'):
        ids=[r['id'] for r in selected if r['phase']==phase];equities=[float(a) for a,_,_ in configs];peaks=equities.copy();days=[[] for _ in configs]
        for j,sid in enumerate(ids):
            path=out/'sessions'/phase/f'{sid}.json'
            if path.exists():
                saved=read(path);rows=saved['rows'];perf=saved['performance']
                if saved['session']!=sid or len(rows)!=len(configs):raise ValueError('invalid session recovery record')
            else:
                rows,_,perf=simulate(store.episode(sid),c,policy,configs,equities,peaks,api,args.batch_size)
                for row in rows:row['daily']['session']=sid
                atomic(path,dict(session=sid,rows=rows,performance=perf))
            for i,row in enumerate(rows):
                r=row['daily'];assert r['session']==sid and r['equity']==equities[i] and r['cost']==configs[i][1] and r['fractional']==configs[i][2];equities[i]=r['final_equity'];peaks[i]=r['peak'];days[i].append(r)
            print(f'{phase} {j+1}/{len(ids)} portfolios={len(configs)} halted_skipped={perf.get("halted_flat_skipped",0)} session={sid} seconds={perf["seconds"]:.2f} inference={perf["inference_seconds"]:.2f} ledger={perf["ledger_seconds"]:.2f} elapsed={time.monotonic()-start:.1f}',flush=True)
            if device=='mps' and torch.mps.driver_allocated_memory()>c['memory_gib']*2**30:raise MemoryError('MPS budget exceeded')
        for i,(a,k,f) in enumerate(configs):
            allrows.append(dict(phase=phase,initial=a,cost=k,fractional=f,final=equities[i],net_return=equities[i]/a-1,mean_daily_pnl_pct=100*float(np.mean([r['net_return'] for r in days[i]])),bayesian=posterior([r['net_return'] for r in days[i]],seed=c['seed'],draws=c['bayesian_draws']),daily=days[i]))
        atomic(out/'economic_registry.json',allrows)
    if args.control_log:
        references={}
        for line in args.control_log.read_text().splitlines():
            m=re.fullmatch(r'(validation|evaluation) (\d+(?:\.\d+)?) (\d+(?:\.\d+)?) (True|False) ([0-9.eE+-]+)',line.strip())
            if not m:continue
            phase,a,k,f,e=m.groups();key=(phase,float(a),float(k),f=='True');value=float(e)
            if key in references and references[key]!=value:raise ValueError('ambiguous control log: duplicate scenario with different equity')
            references[key]=value
        if not references:raise ValueError('control log has no original scenario results')
        comparisons=[]
        for row in allrows:
            key=(row['phase'],float(row['initial']),float(row['cost']),row['fractional'])
            if key in references:
                ref=references[key];actual=row['final'];tol=.01+1e-7*abs(ref)
                comparisons.append(dict(scenario=list(key),reference=ref,actual=actual,delta=actual-ref,tolerance=tol,passed=abs(actual-ref)<=tol))
        atomic(out/'control_comparison.json',dict(compared=len(comparisons),reference_count=len(references),rows=comparisons))
        if len(comparisons)!=len(references) or not all(x['passed'] for x in comparisons):raise ArithmeticError('full-run control parity failed; see control_comparison.json')
    # Reconstruct original reports from persisted actual fills, independently of simulation.
    for phase in ('validation','evaluation'):
        ids=[r['id'] for r in selected if r['phase']==phase]
        for i,(a,k,f) in enumerate(configs):
            if a not in c['trade_audit_accounts'] or k!=1 or not f:continue
            report=Report(out/'rl_trade_audit'/phase/f'{a}_{k}_{f}',c.get('factor_groups'))
            for sid in ids:
                row=read(out/'sessions'/phase/f'{sid}.json')['rows'][i];r=row['daily'];report.add(row['audit_fills'],r['final_equity']-r['equity'],sessions[sid]['date'],r['equity'])
            report.finish()
            if not args.no_pyfolio:
                import pyfolio as pf
                report.native(pf)
    atomic(out/'COMPLETE.json',dict(complete=True,status='exploratory_not_certified',fresh_evaluation=False,live_execution=False,scenarios=len(allrows),seconds_this_invocation=time.monotonic()-start,pyfolio_requested=not args.no_pyfolio));print('Results:',out,flush=True)

if __name__=='__main__':main()
