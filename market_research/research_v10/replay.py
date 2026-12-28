"""Read-only v9.1 adapter. Bar timestamps are starts; feature timestamps are ends."""
from pathlib import Path
import json, hashlib
import numpy as np
import pandas as pd
import exchange_calendars as xc
MIN=60_000_000_000

def load(p): return json.loads(Path(p).read_text())
def sha(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(4*1024*1024),b''): h.update(b)
    return h.hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def ns(index): return index.as_unit('ns').asi8 if hasattr(index,'as_unit') else index.asi8

def verify(root,c):
    run=root/'results_v9_1'/c['v9_1_run']; m=load(run/'manifest.json'); done=load(run/'COMPLETE.json'); key=m['fingerprint']; schema=load(run/'rl_state_schema.json'); audit=load(run/'shard_audit.json')
    require(done['complete'] and done['fingerprint']==key and done['source_parity'] and audit['parity_pass'] and audit.get('fingerprint',key)==key,'v9.1 provenance/parity failed')
    r6=root/'results_v6'/c['v6_run']; m6=load(r6/'manifest.json'); cm=m6['source_manifest']; require(load(r6/'COMPLETE.json')['complete'] and load(r6/'COMPLETE.json')['fingerprint']==key and m6['fingerprint']==key and hashlib.sha256(json.dumps(cm,sort_keys=True).encode()).hexdigest()==key,'v6 provenance failed')
    require(set(c['representations'])<=set(schema['candidates']),'unknown representation')
    return run,key,schema,cm

def bars_for(root,s,cm):
    p=root/'market_data'/f'{s}.csv'; meta=root/'market_data'/f'{s}.source.json'; h=cm['sources'][s]
    require(sha(p)==h['csv'] and sha(meta)==h['metadata'],f'changed raw source {s}')
    require(load(meta).get('feed')=='sip',f'non-SIP source {s}')
    d=pd.read_csv(p,usecols=['timestamp','open','high','low','close','volume']); require(d.timestamp.astype(str).str.contains(r'(?:Z|[+-]\d{2}:?\d{2})$',regex=True).all(),'naive timestamp')
    d.index=pd.to_datetime(d.pop('timestamp'),utc=True); d=d.sort_index()[['open','high','low','close','volume']]; a=d.to_numpy(dtype='float64'); require(not d.index.has_duplicates and np.isfinite(a).all() and (a[:,:4]>0).all() and (a[:,4]>=0).all() and (a[:,1]>=np.maximum(a[:,0],a[:,3])).all() and (a[:,2]<=np.minimum(a[:,0],a[:,3])).all() and (a[:,1]>=a[:,2]).all(),'invalid OHLCV')
    return d

def load_shards(run,key,schema,rep,partition):
    expected={r['shard']:r for r in load(run/'shard_audit.json')['records'] if r['phase']!='pretrain'}; folds=load(run/'rl_dataset'/'partitions.json')['folds']; fold_expected={f'{i:02d}_{s}.npz':(f['phase'],n,f['fold']) for i,f in enumerate(folds) if f['phase']!='pretrain' for s,n in f['counts'].items()};require(set(expected)==set(fold_expected),'partition manifest coverage mismatch'); folder=run/'rl_dataset'/rep; paths=sorted(folder.glob('*.npz')); require({p.name for p in paths}==set(expected),'shard coverage mismatch')
    k=schema['candidates'][rep]['k']; ids=np.asarray(schema['candidates'][rep]['indices']); out={}; hashes={}; end=load(run/'encoder_provenance.json')['fit_label_end_ns']
    with np.load(run/'scaler.npz',allow_pickle=False) as sc:
        mu=sc['mean'][ids]; sd=sc['sd'][ids]; require(np.isfinite(mu).all() and np.isfinite(sd).all() and (sd>0).all(),'invalid scaler'); require(np.array_equal(sc['features'][ids],schema['feature_names'][rep]),'scaler feature ordering mismatch')
    upstream=Path(load(run/'manifest.json')['source']); upstream=run.parent.parent/'results_v9'/upstream.name
    for p in paths:
        rec=expected[p.name]
        if rec['phase']!=partition: continue
        with np.load(p,allow_pickle=False) as z:
            require(set(z.files)=={'observations','availability','timestamp_ns','symbol','partition','base_fit_label_end_ns','encoder_fit_label_end_ns','fingerprint'},'unexpected shard fields')
            t=z['timestamp_ns']; x=z['observations']; mask=z['availability']; s=str(z['symbol']); phase=str(z['partition']); fit=int(z['base_fit_label_end_ns']); enc=int(z['encoder_fit_label_end_ns'])
            require(s in schema['symbols'] and p.stem.split('_',1)[1]==s and phase==partition and str(z['fingerprint'])==key and len(t)==rec['rows'] and len(t)>0 and t.dtype==np.int64 and np.all(np.diff(t)>0) and fit<t[0] and enc==end and enc<t[0],'shard provenance failed '+p.name)
            fphase,fn,fr=fold_expected[p.name]; days=pd.to_datetime(t,unit='ns',utc=True).tz_convert('America/New_York').strftime('%Y-%m-%d');require(fphase==partition and fn==len(t) and (days>=fr[0]).all() and ((days<=fr[1]) if partition=='train' else (days<fr[1])).all(),'partition date mismatch');
            require(x.shape==mask.shape==(len(t),k) and mask.dtype==np.bool_ and np.isfinite(x).all() and np.all(x[~mask]==0),'invalid observation '+p.name)
            source=upstream/'oof'/p.name; require(sha(source)==rec['source_hash'],'source OOF hash mismatch');
            with np.load(source,allow_pickle=False) as o:
                require(str(o['fingerprint'])==key if 'fingerprint' in o else False,'OOF fingerprint mismatch'); require(str(o['symbol'])==s and str(o['phase'])==phase,'OOF identity mismatch'); raw=o['x'][:,ids]; ref=np.clip(np.nan_to_num((raw-mu)/sd,nan=0,posinf=0,neginf=0),-12,12).astype('float32'); require(np.array_equal(o['t'],t) and int(o['fit_end'])==fit and np.array_equal(np.isfinite(raw),mask) and np.allclose(ref,x,rtol=0,atol=1e-6),'v9.1 export parity failed '+p.name)
            out.setdefault(s,[]).append((t.copy(),x.astype('float32'),mask.copy())); hashes[p.name]=sha(p)
    result={}
    for s,parts in out.items():
        t,x,m=(np.concatenate(v) for v in zip(*parts)); require(np.all(np.diff(t)>0),'overlap '+s); result[s]=(t,x,m)
    return result,hashes

class Market:
    def __init__(self,root,run,key,schema,cm,memory_gib=24):
        self.root=root;self.run=run;self.key=key;self.schema=schema;self.symbols=schema['symbols'];self.cal=xc.get_calendar('XNYS');self.bars={};self.budget=memory_gib*2**30
        for s in self.symbols:
            print('Verify market bars',s,flush=True); d=bars_for(root,s,cm); idx=d.index.tz_convert('America/New_York'); r=(idx.hour*60+idx.minute>=570)&(idx.hour*60+idx.minute<960);self.bars[s]=(ns(d.index[r]),d.to_numpy(dtype='float64')[r])
        self.bar_bytes=sum(t.nbytes+a.nbytes for t,a in self.bars.values());require(self.bar_bytes<self.budget,'raw bars exceed configured memory budget')
    def sessions(self,rep,partition,limit=None):
        obs,hashes=load_shards(self.run,self.key,self.schema,rep,partition); self.hashes=hashes; require(self.bar_bytes+2*sum(t.nbytes+x.nbytes+m.nbytes for t,x,m in obs.values())<self.budget,'estimated loaded arrays exceed memory budget'); k=self.schema['candidates'][rep]['k']; n=len(self.symbols)
        dates=sorted(set().union(*(set(pd.to_datetime(t,unit='ns',utc=True).tz_convert('America/New_York').strftime('%Y-%m-%d')) for t,_,_ in obs.values())))
        if limit: dates=dates[:limit]
        for date in dates:
            require(self.cal.is_session(pd.Timestamp(date)), 'non-session observation'); op=self.cal.session_open(pd.Timestamp(date)).value; cl=self.cal.session_close(pd.Timestamp(date)).value; require(cl-op==390*MIN,'unexpected early-close observation')
            # Only the source observation grid drives actions. No forward filling.
            grid=np.arange(op,cl,MIN,dtype=np.int64); b=np.full((390,n,5),np.nan); x=np.zeros((390,n,k),np.float32); mask=np.zeros_like(x,dtype=bool); present=np.zeros((390,n),bool)
            for j,s in enumerate(self.symbols):
                t,a=self.bars[s]; i=np.searchsorted(t,op); e=np.searchsorted(t,cl); tt=t[i:e]; loc=(tt-op)//MIN; require(np.all((tt-op)%MIN==0),'off-minute bar'); b[loc,j]=a[i:e]
                if s not in obs:continue
                t,a,m=obs[s]; i=np.searchsorted(t,op);e=np.searchsorted(t,cl);tt=t[i:e];loc=(tt-op)//MIN;require(np.all((tt-op)%MIN==0) and np.all(loc>0) and np.all(loc<389),'invalid feature timestamp');require(np.isfinite(b[loc-1,j,3]).all(),'missing completed bar at observation');x[loc,j]=a[i:e];mask[loc,j]=m[i:e];present[loc,j]=True
            if present.any():yield Session(date,grid,b,x,mask,present,self.symbols)

class Session:
    def __init__(self,date,t,bars,x,mask,present,symbols): self.date=date;self.t=t;self.bars=bars;self.x=x;self.mask=mask;self.present=present;self.symbols=symbols
