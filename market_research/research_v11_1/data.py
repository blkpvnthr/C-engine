import json, hashlib
from pathlib import Path
from types import SimpleNamespace
from functools import lru_cache
import numpy as np
import pandas as pd
import exchange_calendars as xc
from features import features,targets,F,premarket,PRE
from env import ReplayEnv # establishes V10 source path
from replay import Replay # local replay; V10 replay loaded explicitly below
import importlib.util
spec=importlib.util.spec_from_file_location('v10_source',Path(__file__).resolve().parent.parent/'research_v10'/'replay.py');v10=importlib.util.module_from_spec(spec);spec.loader.exec_module(v10)
PARTS={'train':('2023-08-10','2024-12-06'),'validation':('2024-12-09','2025-12-10'),'evaluation':('2025-12-11','2026-12-10')}
class Store:
    def __init__(self,root,c,out):
        self.root=root;self.c=c;self.out=out;self.sessions=[];self.cache=out/'market_store';self.cache.mkdir(exist_ok=True);self.symbols=[];self.fingerprint=None
    def prepare(self):
        run,key,schema,cm=v10.verify(self.root,self.c);self.fingerprint=key;self.symbols=schema['symbols'];cal=xc.get_calendar('XNYS');bars={}
        for s in self.symbols:
            d=v10.bars_for(self.root,s,cm);idx=d.index.tz_convert('America/New_York');m=(idx.hour*60+idx.minute>=240)&(idx.hour*60+idx.minute<960);bars[s]=(v10.ns(d.index[m]),d.to_numpy(dtype='float64')[m]);print('Verified',s,flush=True)
        if sum(t.nbytes+a.nbytes for t,a in bars.values())>self.c["memory_gib"]*2**30/2:raise MemoryError("raw market data exceeds half budget")
        for phase,(start,end) in PARTS.items():
            # Exact prior representations on their native sparse timestamps only.
            old=[]
            if self.c['use_prior_features']:
                for rep in ('raw','refit_qubo_8'):
                    obs,_=v10.load_shards(run,key,schema,rep,phase);old.append(obs)
            dates=cal.sessions_in_range(start,end)
            if self.c.get('max_sessions'):dates=dates[:self.c['max_sessions']]
            for date in dates:
                op=cal.session_open(date).value;cl=cal.session_close(date).value;grid=np.arange(op,cl,v10.MIN,dtype=np.int64);T=len(grid);N=len(self.symbols);b=np.full((T,N,5),np.nan);pre=np.zeros((N,PRE),np.float32);prev=np.zeros(N)
                for j,s in enumerate(self.symbols):
                    tt,a=bars[s];i,e=np.searchsorted(tt,[op,cl]);loc=(tt[i:e]-op)//v10.MIN
                    if np.any((tt[i:e]-op)%v10.MIN):raise ValueError('off-minute timestamp')
                    b[loc,j]=a[i:e]
                    pm=op-330*v10.MIN;pi=np.searchsorted(tt,pm);pp=cal.previous_session(date);pc=cal.session_close(pp).value;pv=np.searchsorted(tt,pc-v10.MIN);prev[j]=a[pv,3] if pv<len(tt) and tt[pv]==pc-v10.MIN else 0;pre[j]=premarket(a[pi:i],prev[j])
                # Retrospective complete-session universe restriction inherited from earlier research.
                complete=np.isfinite(b).all((0,2));b[:,~complete]=np.nan
                if not complete.any() or T<=61:continue
                x,valid=features(b,pre,prev);x[:,~complete]=0;present=np.zeros_like(valid);present[1:]=valid[:-1];sid=len(self.sessions);folder=self.cache/str(sid);folder.mkdir(exist_ok=True)
                np.save(folder/'base.npy',x);np.save(folder/'bars.npy',b);np.save(folder/'t.npy',grid);np.save(folder/'present.npy',present)
                # Sparse prior values + masks, stored at original timestamps. No future interpolation.
                if old:
                    for k,(rep,dim) in enumerate(zip(old,(304,8))):
                        times=[];assets=[];values=[];masks=[]
                        for j,s in enumerate(self.symbols):
                            if s not in rep or not complete[j]:continue
                            tt,a,m=rep[s];i,e=np.searchsorted(tt,[op,cl]);loc=(tt[i:e]-op)//v10.MIN;times.extend(loc);assets.extend([j]*len(loc));values.extend(a[i:e]);masks.extend(m[i:e])
                        np.savez_compressed(folder/f'prior{k}.npz',t=np.asarray(times,int),j=np.asarray(assets,int),x=np.asarray(values,np.float32).reshape(-1,dim),m=np.asarray(masks,bool).reshape(-1,dim))
                self.sessions.append({'id':sid,'date':str(date)[:10],'phase':phase,'minutes':T,'eligible':int(complete.sum())})
            del old
        (self.out/'sessions.json').write_text(json.dumps(self.sessions,indent=2));self.read.cache_clear()
    @lru_cache(maxsize=12)
    def read(self,sid):
        f=self.cache/str(sid);b=np.load(f/'bars.npy',mmap_mode='r');x=np.load(f/'base.npy',mmap_mode='r');t=np.load(f/'t.npy',mmap_mode='r');p=np.load(f/'present.npy',mmap_mode='r');return SimpleNamespace(bars=b,x=x,t=t,present=p,symbols=self.symbols,date=self.sessions[sid]['date'])
    @lru_cache(maxsize=8)
    def prior(self,sid):
        f=self.cache/str(sid);T=self.sessions[sid]['minutes'];N=len(self.symbols);out=np.zeros((T,N,624),np.float32)
        for k,(dim,offset) in enumerate(((304,0),(8,608))):
            with np.load(f/f'prior{k}.npz',allow_pickle=False) as z:out[z['t'],z['j'],offset:offset+dim]=z['x'];out[z['t'],z['j'],offset+dim:offset+2*dim]=z['m']
        return out
    def market(self,sid,t):
        s=self.read(sid);parts=[np.asarray(s.x[t])];
        if self.c['use_prior_features']:parts.append(self.prior(sid)[t])
        f=self.cache/str(sid)/'anchors.npy'
        if f.exists():
            a=self.anchors(sid);parts.extend([a[0] if t>=5 and self.c.get('opening_anchor',True) else np.zeros_like(a[0]),a[1] if t>=60 and self.c.get('ib_anchor',True) else np.zeros_like(a[1])])
        
        d=self.cache/str(sid)/'continuous.npy'
        if d.exists():parts.append(self.dynamic(sid)[t])
        return np.concatenate(parts,-1).astype(np.float32)
    @lru_cache(maxsize=12)
    def anchors(self,sid):return np.load(self.cache/str(sid)/'anchors.npy',mmap_mode='r')
    @lru_cache(maxsize=12)
    def dynamic(self,sid):return np.load(self.cache/str(sid)/'continuous.npy',mmap_mode='r')
    def episode(self,sid):
        s=self.read(sid);return SimpleNamespace(**(vars(s)|{'x':np.stack([self.market(sid,t) for t in range(len(s.t))])}))
