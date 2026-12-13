"""Chronological signed forward-return regression and exact TreeSHAP contributions."""
import json,csv
import numpy as np
from features import WINDOWS,RATIO_WINDOWS,F

def base_names():
    a=[f'{w}m_{k}' for w in WINDOWS for k in ('return_pct','range_pct','body','upper_wick','lower_wick','close_location','log_volume','intrabar_volatility')]
    a += [f'anchor{w}_{k}' for w in (5,60) for k in ('return_pct','range_pct','body','upper_wick','lower_wick','close_location','distance_high','distance_low')]
    a += ['bar_valid','session_fraction','opening_valid','ib_valid']+[f'premarket_{k}' for k in ('return','range','distance_high','distance_low','vwap_proxy_distance','log_volume','coverage','gap','valid','previous_close_valid','opening_gap','opening_gap_valid')]
    a += [f'first_minute_{i}_{k}' for i in range(1,6) for k in ('return','range','volume')]+[f'ewma_{k}_{alpha}' for k in ('return','range') for alpha in (.5,.1,.02)]
    a += [f'candle_{w}_{k}' for w in RATIO_WINDOWS for k in ('ratio','ratio_pow5','alternate_pow5','valid')];assert len(a)==F;return a

def benchmark(store,c,out):
    import lightgbm as lgb
    from pathlib import Path
    from data import v10
    from features import H
    rng=np.random.default_rng(c['seed']);results=[];importance=[];base=base_names();full_names=[];by={}
    # All 1,534 upstream factors, at native OOF times only, with verified source hashes.
    if c['use_prior_features']:
        run=store.root/'results_v9_1'/c['v9_1_run'];up=store.root/'results_v9'/Path(v10.load(run/'manifest.json')['source']).name
        full_names=v10.load(up/'feature_registry.json')['features'];audit=v10.load(run/'shard_audit.json')['records'];dates={s['date']:s['id'] for s in store.sessions};symbols={s:i for i,s in enumerate(store.symbols)}
        for rec in audit:
            if rec['phase']=='pretrain':continue
            p=up/'oof'/rec['shard'];v10.require(v10.sha(p)==rec['source_hash'],'OOF factor hash mismatch')
            with np.load(p,allow_pickle=False) as z:
                t=z['t'];x=z['x'];sym=str(z['symbol']);v10.require(str(z['fingerprint'])==store.fingerprint and int(z['fit_end'])<t[0] and x.shape==(len(t),len(full_names)),'OOF provenance')
                import pandas as pd
                days=pd.to_datetime(t,unit='ns',utc=True).tz_convert('America/New_York').strftime('%Y-%m-%d')
                for day in np.unique(days):
                    if day not in dates or sym not in symbols:continue
                    sid=dates[day];s=store.read(sid);ii=np.flatnonzero(days==day);loc=(t[ii]-s.t[0])//v10.MIN;j=symbols[sym];ok=(loc>=5)&(loc<len(s.t));loc=loc[ok];ii=ii[ok];pick=rng.choice(len(ii),min(len(ii),c.get('lightgbm_oof_rows_per_asset_day',8)),replace=False);by.setdefault(sid,[]).append((loc[pick],j,x[ii[pick]].astype(np.float32)))
    for scope in ('opening','ib','continuous','all_oof'):
        if scope=='all_oof' and not full_names:continue
        names=base+(full_names if scope=='all_oof' else []);names=[f'f{i:04d}' for i in range(len(names))];display=base+(['upstream_'+f for f in full_names] if scope=='all_oof' else [])
        for horizon in c['lightgbm_horizons']:
            datasets={p:([],[]) for p in ('train','validation','evaluation')}
            for rec in store.sessions:
                sid=rec['id'];s=store.read(sid);T=len(s.t);phase=rec['phase'];delay=c['execution_delay_minutes']
                if scope=='all_oof':
                    blocks=by.get(sid,[]);rows=[(t,np.full(len(t),j),x) for t,j,x in blocks]
                else:
                    ts=np.array([5] if scope=='opening' else [60] if scope=='ib' else list(range(5,T,5)));tt,jj=np.meshgrid(ts,np.arange(len(store.symbols)),indexing='ij');rows=[(tt.ravel(),jj.ravel(),None)]
                for t,j,extra in rows:
                    e=np.full_like(t,T-1) if horizon==0 else t+delay+horizon;ok=(e<T)&(t+delay<e)&(t>=5);t,j,e=t[ok],j[ok],e[ok];extra=extra[ok] if extra is not None else None
                    ok=s.present[t,j]&np.isfinite(s.bars[e,j,0])&np.isfinite(s.bars[t+delay,j,0]);t,j,e=t[ok],j[ok],e[ok];extra=extra[ok] if extra is not None else None
                    if not len(t):continue
                    # deterministic per-session row cap, fixed before outcome inspection
                    ix=rng.choice(len(t),min(len(t),c['lightgbm_rows_per_block']),replace=False);t,j,e=t[ix],j[ix],e[ix];x=np.asarray(s.x[t,j]);x=np.concatenate([x,extra[ix]],axis=1) if extra is not None else x;y=np.log(s.bars[e,j,0]/s.bars[t+delay,j,0])*10000;datasets[phase][0].append(x);datasets[phase][1].append(y)
            data={p:(np.concatenate(x),np.concatenate(y)) for p,(x,y) in datasets.items() if x}
            if len(data)!=3:continue
            # bounded final sample size; chronological split retained
            for p,(x,y) in data.items():
                if len(y)>c['lightgbm_max_rows']:
                    ix=rng.choice(len(y),c['lightgbm_max_rows'],replace=False);data[p]=(x[ix],y[ix])
            del datasets
            x,y=data['train'];vx,vy=data['validation'];x=np.ascontiguousarray(x,dtype=np.float32);y=np.ascontiguousarray(y,dtype=np.float32);vx=np.ascontiguousarray(vx,dtype=np.float32);vy=np.ascontiguousarray(vy,dtype=np.float32);print('LightGBM initializing',scope,horizon,x.shape,x.dtype,flush=True);m=lgb.train(dict(objective='regression',metric='l2',learning_rate=.05,num_leaves=31,min_data_in_leaf=20,verbosity=-1,num_threads=1,seed=c['seed'],deterministic=True,force_col_wise=True),lgb.Dataset(x,label=y,feature_name=names,params={'num_threads':1}),num_boost_round=c['lightgbm_rounds'],valid_sets=[lgb.Dataset(vx,label=vy,reference=None,feature_name=names,params={'num_threads':1})],callbacks=[lgb.early_stopping(15,verbose=False)]);m.save_model(str(out/f'lgb_{scope}_{horizon}.txt'))
            for p in ('validation','evaluation'):
                xx,yy=data[p];pred=m.predict(xx,num_threads=1);mse=float(np.mean((pred-yy)**2));baseline=float(np.mean((yy-y.mean())**2));row=dict(scope=scope,horizon=horizon,partition=p,rows=len(yy),rmse_bps=mse**.5,skill=1-mse/baseline if baseline else None,direction_accuracy=float(np.mean(np.sign(pred)==np.sign(yy))),trees=m.best_iteration);results.append(row)
                ix=rng.choice(len(yy),min(len(yy),c['shap_rows']),replace=False);sh=m.predict(xx[ix],pred_contrib=True,num_threads=1);err=float(np.max(abs(sh.sum(1)-pred[ix])));assert err<1e-4,'TreeSHAP additivity failure';row['shap_additivity_error']=err
                for f,ab,sg in zip(display,np.abs(sh[:,:-1]).mean(0),sh[:,:-1].mean(0)):importance.append([scope,horizon,p,f,float(ab),float(sg),len(ix)])
            print('LightGBM',scope,horizon,results[-1],flush=True)
    (out/'lightgbm_registry.json').write_text(json.dumps(results,indent=2));
    with open(out/'shap_forward_returns.csv','w') as f:w=csv.writer(f);w.writerow(['scope','horizon_minutes','partition','feature','mean_abs_shap_bps','mean_shap_bps','rows']);w.writerows(importance)
