"""V11 entry point: independent train-session environments with log-uniform capital."""
from pathlib import Path
import numpy as np
from replay import Market,verify,load
from research import ROOT,require_mps,check
from environment import ReplayEnv,random_equity

def training_environments(root=ROOT.parent,representation='refit_qubo_8',batch=32,seed=42,config=None,device=None):
    if batch<1:raise ValueError('batch must be positive')
    root=Path(root);c=load(ROOT/'config.json') if config is None else dict(config);check(c);device=require_mps() if device is None else device
    run,key,schema,cm=verify(root,c)
    if representation not in c['representations']:raise ValueError('unknown representation')
    market=Market(root,run,key,schema,cm,c['memory_gib']);rng=np.random.default_rng(seed)
    for s in market.sessions(representation,'train'):
        capital=random_equity(batch,rng,min(c['accounts']),max(c['accounts']));frac=rng.integers(0,2,batch).astype(bool) if c.get('compare_whole_shares',True) else c['fractional'];cost=rng.choice(c['cost_multipliers'],size=batch)
        env=ReplayEnv(s,c,capital,device,cost,frac)
        if not env.done:yield env
