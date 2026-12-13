"""Causal minute features; separate future-only labels. Bar index = open."""
import numpy as np
H=(1,5,15,30,60,90,120,180,240,300,330,0) # 0 = actual session close
Q=(.01,.05,.10,.25,.5,.75,.90,.95,.99)
B=('10bps','25bps','50bps','100bps','200bps','anchor_high_low','range_0.5','range_1','range_2','atr_0.5','atr_1','atr_1.5','atr_2')
MAX_MIN=390
WINDOWS=(1,5,15,30,60,120)
PRE=12
RATIO_WINDOWS=WINDOWS+(0, -5, -60) # 0=session to date; negative=immutable anchor
F=8*len(WINDOWS)+16+4+PRE+5*3+6+4*len(RATIO_WINDOWS)

def candle_ratio(o,h,l,c):
    """Scale-invariant candle geometry; invalid/flat bars return zeros + mask."""
    o,h,l,c=np.broadcast_arrays(o,h,l,c)
    ok=np.isfinite(o)&np.isfinite(h)&np.isfinite(l)&np.isfinite(c)&(l>0)&(c>0)&(o>0)&(h>l)&(h>=np.maximum(o,c))&(l<=np.minimum(o,c))
    with np.errstate(divide="ignore",invalid="ignore",over="ignore"):
        loc=np.divide(c-l,h-l,out=np.zeros_like(c,dtype=float),where=ok)
        ratio=loc*np.divide(o,c,out=np.zeros_like(c,dtype=float),where=ok)
        fifth=ratio**5
        alternate=loc*np.divide(o,c,out=np.zeros_like(c,dtype=float),where=ok)**5
    ok &= np.isfinite(fifth)&np.isfinite(alternate)&(np.abs(fifth)<1e6)&(np.abs(alternate)<1e6)
    return np.stack([np.where(ok,ratio,0),np.where(ok,fifth,0),np.where(ok,alternate,0),ok],-1)


@np.errstate(invalid='ignore',divide='ignore')
def premarket(a,previous):
    # 04:00–09:30 observed bars, previous regular-session close (if available).
    z=np.zeros(PRE,np.float32)
    if len(a):
        o=a[0,0];p=a[-1,3];hi=a[:,1].max();lo=a[:,2].min();v=a[:,4];vwap=np.sum(a[:,3]*v)/max(v.sum(),1)
        z[:9]=[100*(p/o-1),100*(hi-lo)/o,100*(p-hi)/o,100*(p-lo)/o,100*(p/vwap-1) if vwap>0 else 0,np.log1p(v.sum())/10,len(a)/330,100*(p/previous-1) if previous>0 else 0,1]
    z[9]=float(previous>0);return z

@np.errstate(invalid='ignore',divide='ignore')
def features(b,pre=None,previous=None):
    T,N,_=b.shape;x=np.zeros((T,N,F),np.float32);valid=np.isfinite(b).all(-1)&(b[:,:,3]>0);pre=np.zeros((N,PRE),np.float32) if pre is None else pre.copy();previous=np.zeros(N) if previous is None else previous
    pre[:,10]=np.where((previous>0)&valid[0],100*(b[0,:,0]/previous-1),0);pre[:,11]=valid[0]&(previous>0)
    ew=np.zeros((N,6));
    for t in range(1,T):
        out=[]
        for w in WINDOWS:
            a=b[max(0,t-w):t];ok=valid[max(0,t-w):t].all(0);o=a[0,:,0];c=a[-1,:,3];hi=np.max(a[:,:,1],axis=0);lo=np.min(a[:,:,2],axis=0);r=np.maximum(hi-lo,1e-12)
            z=np.stack([100*(c/o-1),100*(hi-lo)/o,(c-o)/r,(hi-np.maximum(o,c))/r,(np.minimum(o,c)-lo)/r,(c-lo)/r,np.log1p(a[:,:,4].sum(0))/10,100*np.std(np.log(a[:,:,3]/a[:,:,0]),axis=0)],-1);out.append(np.where(ok[:,None],z,0))
        for w in (5,60):
            if t<w:out.append(np.zeros((N,8)));continue
            a=b[:w];o=a[0,:,0];c=a[-1,:,3];hi=a[:,:,1].max(0);lo=a[:,:,2].min(0);r=np.maximum(hi-lo,1e-12);p=b[t-1,:,3]
            z=np.stack([100*(c/o-1),100*(hi-lo)/o,(c-o)/r,(hi-np.maximum(o,c))/r,(np.minimum(o,c)-lo)/r,(c-lo)/r,100*(p-hi)/o,100*(p-lo)/o],-1);out.append(np.where((valid[:w].all(0)&valid[t-1])[:,None],z,0))
        out.append(np.stack([valid[t-1],np.full(N,t/390),valid[:min(t,5)].all(0)&(t>=5),valid[:min(t,60)].all(0)&(t>=60)],-1));out.append(pre)
        first=np.zeros((N,15));
        if t>=5:
            a=b[:5];z=np.stack([100*(a[:,:,3]/a[:,:,0]-1),100*(a[:,:,1]-a[:,:,2])/a[:,:,0],np.log1p(a[:,:,4])/10],-1).transpose(1,0,2).reshape(N,15);first=np.where(valid[:5].all(0)[:,None],z,0)
        out.append(first);bar=b[t-1];ret=np.where(valid[t-1],100*np.log(bar[:,3]/bar[:,0]),0);rng=np.where(valid[t-1],100*(bar[:,1]-bar[:,2])/bar[:,0],0)
        for k,alpha in enumerate((.5,.1,.02)):
            ew[:,k]=(1-alpha)*ew[:,k]+alpha*ret;ew[:,k+3]=(1-alpha)*ew[:,k+3]+alpha*rng
        out.append(ew.copy())
        for w in RATIO_WINDOWS:
            if w<0 and t<abs(w):out.append(np.zeros((N,4)));continue
            a=b[:abs(w)] if w<0 else b[max(0,t-w):t] if w else b[:t]
            z=candle_ratio(a[0,:,0],a[:,:,1].max(0),a[:,:,2].min(0),a[-1,:,3]);out.append(np.where(np.isfinite(a).all((0,2))[:,None],z,0))
        x[t]=np.nan_to_num(np.concatenate(out,-1),nan=0,posinf=0,neginf=0)
    return x,valid

@np.errstate(invalid='ignore',divide='ignore')
def levels(b,t):
    p=b[t-1,:,3];n=len(p);up=np.zeros((n,len(B)));down=up.copy();up[:,:5]=np.array([10,25,50,100,200])/10000;down[:,:5]=up[:,:5];anchor=b[:60 if t>=60 else 5];hi=anchor[:,:,1].max(0);lo=anchor[:,:,2].min(0);span=(hi-lo)/p
    # Structural boundaries only count future touches; if already outside, distance is zero (explicit semantics).
    up[:,5]=np.maximum(0,hi/p-1);down[:,5]=np.maximum(0,1-lo/p)
    for j,k in enumerate((.5,1,2),6):up[:,j]=np.maximum(0,(hi+k*(hi-lo))/p-1);down[:,j]=np.maximum(0,1-(lo-k*(hi-lo))/p)
    past=b[max(0,t-20):t];prev=np.concatenate([past[:1,:,0],past[:-1,:,3]],0);atr=np.maximum(past[:,:,1]-past[:,:,2],np.maximum(abs(past[:,:,1]-prev),abs(past[:,:,2]-prev))).mean(0)/p
    for j,k in enumerate((.5,1,1.5,2),9):up[:,j]=down[:,j]=np.maximum(1e-8,atr*k)
    return up,down

@np.errstate(invalid='ignore',divide='ignore')
def targets(b,t):
    N=b.shape[1];p=b[t-1,:,3];reg=np.zeros((N,len(H),4),np.float32);cls=np.zeros((N,len(H),len(B)),np.int64);mask=np.zeros((N,len(H)),bool);event=np.zeros((N,len(B)),np.int64);etime=np.zeros_like(event);smask=np.zeros_like(event,dtype=bool)
    future=b[t:];good=np.isfinite(future).all(-1)&(future[:,:,3]>0);base=np.isfinite(p)&(p>0)&np.isfinite(b[:t]).all((0,2))
    if not len(future):return reg,cls,mask,event,etime,smask
    up=future[:,:,1]/p-1;dn=1-future[:,:,2]/p;bu,bd=levels(b,t);hh=[h or len(future) for h in H]
    for j in range(len(B)):
        u=up>=bu[:,j];d=dn>=bd[:,j];hit=u|d;first=hit.argmax(0);has=hit.any(0);ix=np.arange(N);ev=np.where(has,np.where(u[first,ix]&d[first,ix],3,np.where(u[first,ix],1,2)),0);duration=np.where(has,first+1,len(future));observed=np.logical_and.accumulate(good,axis=0)[duration-1,ix]&base&np.isfinite(bu[:,j])&np.isfinite(bd[:,j]);event[:,j]=ev;etime[:,j]=duration;smask[:,j]=observed
        for i,h in enumerate(hh):cls[:,i,j]=np.where(has&(first<h),ev,0)
    for i,h in enumerate(hh):
        if h>len(future):continue
        r=np.log(future[h-1,:,3]/p);reg[:,i]=np.nan_to_num(np.stack([r,r/h,np.maximum(0,up[:h].max(0)),np.maximum(0,dn[:h].max(0))],-1),nan=0,posinf=0,neginf=0);mask[:,i]=base&good[:h].all(0)
    return reg,cls,mask,event,etime,smask
