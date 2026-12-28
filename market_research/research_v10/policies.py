"""Fixed baseline strategies. No evaluation-period tuning."""
import numpy as np
import torch

def policy_grid(session,features,c,device):
    # Precompute causal price context using only completed bars; future rows never enter earlier calculations.
    close=torch.as_tensor(session.bars[:,:,3],dtype=torch.float32,device=device);prev=torch.cat([torch.full_like(close[:1],float('nan')),close[:-1]],0)
    lag=torch.cat([torch.full_like(prev[:15],float('nan')),prev[:-15]],0); mom=torch.nan_to_num(prev/lag-1,nan=0.,posinf=0.,neginf=0.)
    ret=torch.nan_to_num(prev/torch.cat([torch.full_like(prev[:1],float('nan')),prev[:-1]],0)-1,nan=0.,posinf=0.,neginf=0.);vol=torch.zeros_like(ret)
    for j in range(15):vol[j:]+=ret[:len(ret)-j]**2
    vol=torch.sqrt(vol/15).clamp_min(1e-5);mask=torch.as_tensor(session.present,device=device);x=torch.as_tensor(session.x,device=device);avail=torch.as_tensor(session.mask,device=device)
    one=torch.ones_like(mom);spy=torch.zeros_like(mom)
    if 'SPY' in session.symbols:spy[:,session.symbols.index('SPY')]=1
    activity=one
    if '1m_last_range_pct' in features:
        j=features.index('1m_last_range_pct');activity=torch.where(avail[:,:,j],torch.exp(-x[:,:,j].clamp(-3,3)),one)
    signals={'cash':torch.zeros_like(mom),'spy_intraday':spy,'equal_weight':one,'momentum':torch.relu(mom),'mean_reversion':torch.relu(-mom),'inverse_volatility':1/vol,'feature_activity':activity/vol}
    out={}
    for name,z in signals.items():
        z=torch.where(mask,z,0.);z=z/z.sum(1,keepdim=True).clamp_min(1e-20)*c['max_exposure'];out[name]=z.detach().cpu().numpy()
    return out

class RidgePolicy:
    """Expanding-session 5-minute signed-return baseline, frozen after training.
    MPS sufficient statistics; FP64 host accumulation and solve. No RL training.
    """
    def __init__(self,k,c,device):
        self.k=k;self.c=c;self.device=device;self.d=2*k+1;self.xx=np.zeros((self.d,self.d));self.xy=np.zeros(self.d);self.n=0;self.days=0;self.beta=None;self.last_fit=None;self.last_update=None
    def design(self,s):
        a=torch.as_tensor(s.x,dtype=torch.float32,device=self.device);m=torch.as_tensor(s.mask,dtype=torch.float32,device=self.device);return torch.cat((a,m,torch.ones_like(a[:,:,:1])),dim=-1)
    def scores(self,s):
        if self.beta is None:return np.zeros(s.present.shape,np.float32)
        if self.last_fit>=s.date:raise ValueError('ridge model not causal')
        z=self.design(s)@torch.as_tensor(self.beta,dtype=torch.float32,device=self.device);threshold=2*(self.c['half_spread_bps']+self.c['slippage_bps']+self.c['commission_bps'])/1e4;z=torch.relu(z-threshold);z=torch.where(torch.as_tensor(s.present,device=self.device),z,0.);return (z/z.sum(1,keepdim=True).clamp_min(1e-20)*self.c['max_exposure']).detach().cpu().numpy()
    def update(self,s):
        if self.last_update is not None and s.date<=self.last_update:raise ValueError('ridge training dates must increase')
        delay=self.c['execution_delay_minutes'];h=5;limit=len(s.t)-delay-h; p=s.bars[delay:delay+limit,:,0];q=s.bars[delay+h:delay+h+limit,:,0];valid=s.present[:limit]&np.isfinite(p)&np.isfinite(q)&(p>0)&(q>0);a=self.design(s)[:limit][torch.as_tensor(valid,device=self.device)];y=torch.as_tensor(np.clip(q[valid]/p[valid]-1,-.1,.1),dtype=torch.float32,device=self.device)
        if len(y):self.xx+=(a.T@a).detach().cpu().numpy().astype('float64');self.xy+=(a.T@y).detach().cpu().numpy().astype('float64');self.n+=len(y)
        self.days+=1;self.last_update=s.date
        if self.days>=self.c.get('ridge_warmup_sessions',20) and self.days%self.c.get('ridge_refit_sessions',20)==0:self.fit()
    def fit(self):
        if self.days<self.c.get('ridge_warmup_sessions',20) or self.n<max(100,self.d):return
        lam=self.c.get('ridge_penalty',.05);diag=np.full(self.d,lam*self.n);diag[-1]=1e-8;self.beta=np.linalg.solve((self.xx+self.xx.T)*.5+np.diag(diag),self.xy);self.last_fit=self.last_update
        if not np.isfinite(self.beta).all():raise ValueError('invalid ridge fit')
