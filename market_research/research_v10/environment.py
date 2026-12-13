"""Batched long-only cash-account replay; FP64 ledger, no brokerage connectivity."""
import numpy as np
import torch

class ReplayEnv:
    def __init__(self,session,c,equity,device='cpu',cost_multiplier=1.,fractional=True,peak=None,account_initial=None):
        self.s=session;self.c=c;self.device=torch.device(device); self.cash=np.atleast_1d(np.asarray(equity,dtype='float64')).copy(); self.initial=self.cash.copy(); self.account_initial=self.initial.copy() if account_initial is None else np.broadcast_to(account_initial,self.initial.shape).astype('float64'); self.buying_power=self.cash.copy(); self.B=len(self.cash);self.N=len(session.symbols)
        if not np.isfinite(self.cash).all() or (self.cash<=0).any():raise ValueError('invalid capital')
        self.mult=np.broadcast_to(cost_multiplier,(self.B,)).astype('float64');self.frac=np.broadcast_to(fractional,(self.B,)).astype(bool)
        if not np.isfinite(self.mult).all() or (self.mult<0).any():raise ValueError('invalid cost multiplier')
        self.qty=np.zeros((self.B,self.N));self.basis=self.qty.copy();self.realized=np.zeros(self.B);self.peak=self.cash.copy() if peak is None else np.maximum(self.cash,peak);self.dd=1-self.cash/self.peak;self.maxdd=self.dd.copy();self.halted=self.dd>=c['drawdown_limit'];self.fees=np.zeros(self.B);self.turnover=np.zeros(self.B);self.trades=np.zeros(self.B,dtype=int);self.rejected=np.zeros(self.B,dtype=int);self.reward_total=np.zeros(self.B);self.terminal_exposure=np.zeros(self.B);self.terminal_turnover=np.zeros(self.B);self.risk_events=np.zeros(self.B,dtype=int)
        self.delay=int(c['execution_delay_minutes']);self.terminal=len(session.t)-1;self.steps=np.flatnonzero(session.present.any(axis=1));self.steps=self.steps[self.steps+self.delay<self.terminal];self.i=0;
        if np.any(np.diff(self.steps)<=self.delay):raise ValueError('overlapping execution intervals')
        self.done=not len(self.steps);self.last_equity=self.cash.copy()
    @property
    def t(self):return int(self.steps[self.i]) if not self.done else self.terminal
    def _price(self,t,col):
        a=self.s.bars[t,:,col];return np.where(np.isfinite(a)&(a>0),a,0.)
    def _mark(self,p):
        if np.any((self.qty>1e-12)&(p[None,:]<=0)):raise ValueError('missing market mark for held instrument')
        return self.cash+(self.qty*p).sum(1)
    def _risk(self,e):
        self.peak=np.maximum(self.peak,e);self.dd=np.maximum(0,1-e/self.peak);self.maxdd=np.maximum(self.maxdd,self.dd);trigger=self.dd>=self.c['drawdown_limit'];self.risk_events+=trigger&~self.halted;self.halted|=trigger
    def _risk_path(self,start,end):
        # Completed minute marks only; no fill-price or high/low look-ahead.
        if end<=start:return
        p=self.s.bars[start:end,:,3];valid=np.isfinite(p)&(p>0)
        if np.any((~valid).any(axis=0)&(self.qty>1e-12).any(axis=0)):raise ValueError('missing minute mark for held instrument')
        e=self.cash[:,None]+self.qty@np.where(valid,p,0.).T
        peaks=np.maximum.accumulate(np.concatenate([self.peak[:,None],e],axis=1),axis=1)[:,1:];dd=np.maximum(0,1-e/peaks);self.peak=peaks[:,-1];self.dd=dd[:,-1];self.maxdd=np.maximum(self.maxdd,dd.max(axis=1));trigger=(dd>=self.c['drawdown_limit']).any(axis=1);self.risk_events+=trigger&~self.halted;self.halted|=trigger
    def observe(self):
        if self.done:raise RuntimeError('episode finished')
        t=self.t;p=self._price(t-1,3);e=self._mark(p);v=self.s.bars[t-1,:,4];pos=self.qty*p; trad=self.s.present[t]&(p>0)&np.isfinite(v)&(v>0)
        def tensor(a):return torch.as_tensor(a,dtype=torch.float32,device=self.device)
        x=tensor(self.s.x[t]);mask=tensor(self.s.mask[t]);market=torch.cat((x,mask),dim=-1).unsqueeze(0).expand(self.B,-1,-1)
        asset=tensor(np.stack([pos/e[:,None],self.qty, np.broadcast_to(p,(self.B,self.N)),np.broadcast_to(np.where(np.isfinite(v),v,0),(self.B,self.N)),np.broadcast_to(trad,(self.B,self.N)),(p[None,:]-self.basis)*self.qty/e[:,None],np.zeros_like(self.qty)],axis=-1))
        global_state=tensor(np.stack([np.log(self.account_initial),np.log(e),self.cash/e,self.dd,pos.sum(1)/e,self.fees/self.initial,self.buying_power/e,self.realized/self.initial,np.full(self.B,t/390),self.halted.astype(float),self.frac.astype(float),self.mult,np.full(self.B,self.c['max_weight']),np.full(self.B,self.c['max_exposure']),np.full(self.B,self.c['min_order_dollars'])/e],axis=1))
        return {'market':market,'asset_state':asset,'portfolio':global_state,'tradable':torch.as_tensor(trad,device=self.device).expand(self.B,-1),'timestamp_ns':int(self.s.t[t])}
    def _lot(self,q):
        # Decimal quantization must never increase the original FP64 quantity.
        q=np.maximum(q,0.)
        return np.minimum(q,np.where(self.frac[:,None],np.floor(q*1e6)/1e6,np.floor(q)))
    def _execute(self,desired,p,known_volume,terminal=False):
        # IOC; all sizing/participation references are known at decision time, except actual fill open and available cash.
        if not np.isfinite(self.qty).all() or (self.qty<0).any():raise ArithmeticError('invalid pre-execution holdings')
        if not np.isfinite(self.cash).all() or not np.isfinite(self.buying_power).all() or (self.cash<0).any() or (self.buying_power<0).any():raise ArithmeticError('invalid pre-execution cash or buying power')
        if not np.isfinite(desired).all() or (desired<0).any():raise ValueError('invalid desired holdings')
        prev=self.qty.copy(); valid=p>0; volume=np.where(np.isfinite(known_volume)&(known_volume>0),known_volume,0.); cap=volume[None,:]*self.c['participation'];delta=desired-prev
        # Scheduled terminal liquidation assumes unlimited available liquidity at final open (explicit stress assumption).
        sell=np.minimum(np.maximum(-delta,0),prev);buy=np.maximum(delta,0)
        if not terminal:sell=self._lot(np.minimum(sell,cap));buy=self._lot(np.minimum(buy,cap))
        else:buy[:]=0
        # Clamp after rounding as well: accumulated fractional lots can be
        # one ULP below the nominal decimal lot.
        sell=np.minimum(sell,prev)
        def rate(q):
            if not np.isfinite(q).all() or (q<0).any():raise ArithmeticError('invalid execution quantity before impact calculation')
            ratio=q/np.maximum(volume[None,:],1.); return np.minimum(.95,self.mult[:,None]*(self.c['half_spread_bps']+self.c['slippage_bps']+self.c['impact_bps']*np.sqrt(ratio))/1e4)
        fee_rate=self.mult[:,None]*self.c['commission_bps']/1e4
        sell=np.where(valid,sell,0.);buy=np.where(valid,buy,0.)
        if terminal and np.any((prev>1e-12)&~valid):raise ValueError('missing scheduled liquidation bar')
        if not terminal:sell=np.where((sell*p>=self.c['min_order_dollars'])|(sell>=prev-1e-10),sell,0.)
        sp=p*(1-rate(sell)); proceeds=sell*sp;sf=proceeds*fee_rate;self.cash+=(proceeds-sf).sum(1);
        if self.c.get('reuse_sale_proceeds',False):self.buying_power+=(proceeds-sf).sum(1)
        self.realized+=((sp-self.basis)*sell-sf).sum(1); self.qty-=sell
        self.fees+=(sell*(p-sp)+sf).sum(1)
        bp=p*(1+rate(buy)); total=(buy*bp*(1+fee_rate)).sum(1); scale=np.clip(self.buying_power/np.maximum(total,1e-30),0.,1.);buy=self._lot(buy*scale[:,None]);buy=np.where(buy*p>=self.c['min_order_dollars'],buy,0.);bp=p*(1+rate(buy));cost=buy*bp;bf=cost*fee_rate
        new=self.qty+buy;self.basis=np.divide(self.basis*self.qty+cost+bf,new,out=np.zeros_like(new),where=new>0);self.qty=new;self.cash-=(cost+bf).sum(1);self.buying_power-=(cost+bf).sum(1);self.fees+=(buy*(bp-p)+bf).sum(1)
        turnover=((sell+buy)*p).sum(1);self.turnover+=turnover;self.trades+=((sell>0)|(buy>0)).sum(1);self.rejected+=(np.abs(delta-(buy-sell))>1e-5).sum(1)
        if terminal:self.terminal_turnover+=turnover
        if (self.buying_power< -1e-7).any() or (self.buying_power>self.cash+1e-7).any() or (self.cash< -1e-7).any() or (self.qty<0).any() or not all(np.isfinite(z).all() for z in (self.cash,self.buying_power,self.qty,self.basis,self.realized,self.fees,self.turnover)):raise ArithmeticError('ledger invariant failure')
        self.cash=np.maximum(self.cash,0);self.buying_power=np.maximum(self.buying_power,0);return turnover
    def step(self,action,return_observation=True):
        if self.done:raise RuntimeError('episode finished')
        t=self.t; p=self._price(t-1,3);e=self._mark(p);self._risk(e);v=self.s.bars[t-1,:,4];a=np.asarray(action.detach().cpu() if isinstance(action,torch.Tensor) else action,dtype='float64');
        if a.shape!=(self.B,self.N) or not np.isfinite(a).all():raise ValueError('invalid action')
        # Long-only target weights; unobserved holdings are held, not silently zeroed. Risk halt requests liquidation.
        trad=self.s.present[t]&(p>0)&np.isfinite(v)&(v>0);a=np.clip(a,0,self.c['max_weight']);fixed=np.where(trad,0,self.qty*p).sum(1)/e;budget=np.maximum(0,self.c['max_exposure']-fixed);a=np.where(trad,a,0.);a*=np.minimum(1,budget/np.maximum(a.sum(1),1e-30))[:,None]
        target=np.where(trad,self._lot(np.divide(a*e[:,None],p,out=np.zeros_like(a),where=p>0)),self.qty);target[self.halted]=0
        # Execution open is deliberately one minute later than feature timestamp by default.
        self._risk_path(t,t+self.delay);target[self.halted]=0;fill=self._price(t+self.delay,0);turn=self._execute(target,fill,v);self.i+=1
        self._risk_path(t+self.delay,self.terminal if self.i==len(self.steps) else self.t)
        if self.i==len(self.steps):
            # Terminal liquidation scheduled at session start; uses prior completed bar volume only for impact.
            pt=self._price(self.terminal,0);et=self._mark(pt);self._risk(et);self.terminal_exposure=(self.qty*pt).sum(1)/et;turn+=self._execute(np.zeros_like(self.qty),pt,self.s.bars[self.terminal-1,:,4],terminal=True);self.done=True;next_e=self.cash.copy();
            if not np.allclose(next_e-self.initial,self.realized,rtol=1e-8,atol=1e-5):raise ArithmeticError('terminal P&L reconciliation failed')
        else:next_e=self._mark(self._price(self.t-1,3))
        self._risk(next_e);reward=np.log(next_e/self.last_equity)-self.c['drawdown_penalty']*self.dd-self.c['turnover_penalty']*turn/self.last_equity;self.last_equity=next_e;self.reward_total+=reward
        info={'equity':next_e.copy(),'cash':self.cash.copy(),'buying_power':self.buying_power.copy(),'drawdown':self.dd.copy(),'turnover':turn.copy(),'halted':self.halted.copy()}
        return (None if self.done or not return_observation else self.observe()),reward,self.done,info

def random_equity(n,rng,low=500,high=1_000_000):return np.exp(rng.uniform(np.log(low),np.log(high),n))
