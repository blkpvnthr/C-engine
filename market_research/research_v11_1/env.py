"""Minute queue on the patched V10 ledger. No broker API."""
import numpy as np
from types import SimpleNamespace
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent/'research_v10'))
from environment import ReplayEnv
from model import ACTIONS,PARAMS,ASSET,GLOBAL
try:import gymnasium as gym
except ImportError:gym=None

from trade_analysis import FillAudit, enable

class MinuteLedger(FillAudit, ReplayEnv):
    def __init__(self,s,c,equity,cost=1.,fractional=True,peak=None):
        stub=SimpleNamespace(t=s.t,symbols=s.symbols,present=np.zeros_like(s.present),bars=s.bars)
        super().__init__(stub,c,[equity],'cpu',cost,fractional,peak=peak);self.s=s;self.steps=np.arange(5,len(s.t)-1);self.i=0;self.done=False;self.pending=self.qty.copy();self.pending_volume=np.zeros(self.N);self.pending_change=np.zeros_like(self.qty,dtype=bool);self.pending_action=0;self.pending_params=np.zeros(PARAMS);self.age=np.zeros(self.N);self.high=np.zeros(self.N);self.low=np.zeros(self.N);self.stop=np.zeros(self.N);self.target_distance=np.zeros(self.N);self.trail=np.zeros(self.N);self.last_equity=self.initial.copy();self.last_fill=np.zeros(self.N);self.forced=np.zeros(self.N,bool);self.exit_events={'stop':0,'target':0,'trail':0,'ambiguous':0,'risk':0}
    def state(self):
        t=self.t;p=self._price(t-1,3);e=self._mark(p)[0];pos=self.qty[0]*p;v=np.nan_to_num(self.s.bars[t-1,:,4]);trad=self.s.present[t];held=self.qty[0]>0;ref=np.maximum(self.basis[0],1e-12);pp=self.pending_params;pj=(self.pending_action-1)//ACTIONS if self.pending_action else -1;pending_attr=np.zeros((self.N,5));
        if pj>=0:pending_attr[pj,:4]=pp;pending_attr[pj,4]=((self.pending_action-1)%ACTIONS+1)/ACTIONS
        a=np.stack([pos/e,np.log1p(self.qty[0]),np.log1p(p),np.log1p(v),trad,(p-self.basis[0])*self.qty[0]/e,(self.pending[0]-self.qty[0])*p/e*self.pending_change[0],np.log1p(self.pending_volume),self.age/390,np.where(held,np.maximum(0,self.high/ref-1),0),np.where(held,np.maximum(0,1-self.low/ref),0),self.stop,self.target_distance,self.trail,self.forced,self.pending_change[0],*pending_attr.T],-1).astype('float32');g=np.array([np.log(self.initial[0]),np.log(e),self.cash[0]/e,self.dd[0],pos.sum()/e,self.fees[0]/self.initial[0],self.buying_power[0]/e,self.realized[0]/self.initial[0],t/390,self.halted[0],self.frac[0],self.mult[0],self.c['max_weight'],self.c['max_exposure'],self.c['min_order_dollars']/e],np.float32);return a,g
    def mask(self):
        a,g=self.state();valid=self.s.present[self.t];held=self.qty[0]>0;buy=valid&(g[6]>0)&(a[:,0]<self.c['max_weight']-1e-6)&(g[4]<self.c['max_exposure']-1e-6)&~self.halted[0]&~self.forced
        if self.t>=self.terminal-1 or self.pending_action or self.halted[0] or self.forced.any():return np.r_[True,np.zeros(ACTIONS*self.N,dtype=bool)]
        return np.r_[True,np.stack([buy&~held,buy&held,valid&held,valid&held,valid&held],-1).ravel()]
    def target(self,action,u):
        a,g=self.state();w=a[:,0].astype('float64');p=self._price(self.t-1,3);e=self._mark(p)[0];q=self.qty.copy()
        if action:
            j,k=divmod(action-1,ACTIONS);old=w[j];room=max(0,min(self.c['max_weight']-old,self.c['max_exposure']-w.sum(),g[6]));new=old+u[0]*room if k<2 else old*(1-u[0]) if k==2 else 0. if k==3 else old
            if k!=4:q[0,j]=self._lot(np.array([[new*e/max(p[j],1e-12)]]))[0,0]
        if self.halted[0]:q[:]=0
        q[0,self.forced]=0
        return q
    def _apply_settings(self,j,params):
        self.stop[j]=(.001+.019*params[1]);self.target_distance[j]=(.001+.029*params[2]);self.trail[j]=(.001+.019*params[3]) if params[3]<.95 else 0.
    def _update_trade_state(self,t,before,fill):
        held=self.qty[0]>0;new=held&(before[0]<=0);self.high[new]=fill[new];self.low[new]=fill[new];self.age[new]=0
        if self.pending_action:
            j,k=divmod(self.pending_action-1,ACTIONS)
            if held[j] and ((k<2 and self.qty[0,j]>before[0,j]) or k==4):self._apply_settings(j,self.pending_params)
        closed=~held;self.high[closed]=0;self.low[closed]=0;self.age[closed]=0;self.stop[closed]=0;self.target_distance[closed]=0;self.trail[closed]=0;self.forced[closed]=False
        # Only completed bars can trigger a future exit. Conservative: both hits => ambiguous, no fictional fill.
        bar=self.s.bars[t];hi=bar[:,1];lo=bar[:,2];self.high[held]=np.maximum(self.high[held],hi[held]);self.low[held]=np.minimum(self.low[held],lo[held]);self.age[held]+=1;basis=self.basis[0];st=held&(self.stop>0)&(lo<=basis*(1-self.stop));tg=held&(self.target_distance>0)&(hi>=basis*(1+self.target_distance));tr=held&(self.trail>0)&(lo<=self.high*(1-self.trail));fresh=~self.forced;amb=st&tg&fresh;self.exit_events['ambiguous']+=int(amb.sum());self.exit_events['stop']+=int((st&~tg&fresh).sum());self.exit_events['target']+=int((tg&~st&fresh).sum());self.exit_events['trail']+=int((tr&~st&~tg&fresh).sum());self.forced|=st|tg|tr
    def advance(self,target,action,params):
        t=self.t;old=self.last_equity.copy();v=self.s.bars[t-1,:,4];turn=np.zeros(1);before=self.qty.copy();fill=self._price(t,0);fees0=self.fees.copy()
        # Previous decision (t-1) executes at t open, with t-2 volume. Forced exits observed at t are delayed to t+1.
        q=np.where(self.pending_change,self.pending,self.qty);q[self.halted]=0
        # Enforce causal target exposure at execution on positive deltas only, using last completed marks.
        mark=self._price(t-1,3);e=self._mark(mark)[0];buy=np.maximum(q-self.qty,0);sell=np.minimum(q,self.qty);room=np.maximum(0,self.c['max_weight']*e-sell*mark);buy=np.minimum(buy,np.divide(room,mark,out=np.zeros_like(room),where=mark>0));budget=max(0,self.c['max_exposure']*e-float((sell*mark).sum()));buy*=min(1,budget/max(float((buy*mark).sum()),1e-30));q=sell+buy
        if self.halted[0]:q[:]=0
        self.audit_execution_index=t
        if np.any(q!=self.qty):turn+=self._execute(q,fill,self.pending_volume if self.pending_action or self.pending_change.any() else v)
        self.last_fill=(self.qty-before)[0];self.pending_change=np.abs(target-before)>1e-12;self.pending=target.copy();self.pending_volume=np.where(np.isfinite(v)&(v>=0),v,0.0);self.pending_action=action;old_action=self.pending_action;old_params=self.pending_params.copy()
        # Apply settings belonging to the action just executed (not current proposal).
        # saved by TradingEnv before advance; keep separate from new order.
        self.pending_action,self.pending_params=self.executing_action,self.executing_params
        self._update_trade_state(t,before,fill);self.pending_action=old_action;self.pending_params=params.copy()
        self._risk_path(t,t+1);self.i+=1
        if self.i==len(self.steps):
            self.pending_change[:]=False;self.pending_action=0;prev=self.qty.copy();turn+=self._execute(np.zeros_like(self.qty),self._price(self.terminal,0),self.s.bars[self.terminal-1,:,4],terminal=True);self.last_fill+=(self.qty-prev)[0];self.done=True;e=self.cash.copy()
            if not np.allclose(e-self.initial,self.realized,atol=1e-5,rtol=1e-8):raise ArithmeticError('terminal reconciliation')
        else:e=self._mark(self._price(self.t-1,3))
        self._risk(e);self.last_equity=e;reward=float((e-old)[0]/self.initial[0]);self.reward_total+=reward;return reward,self.done,{'equity':float(e[0]),'turnover':float(turn[0]),'fees':float(self.fees[0]),'step_fees':float((self.fees-fees0)[0]),'drawdown':float(self.dd[0]),'fills':int(self.trades[0])}

class TradingEnv(gym.Env if gym else object):
    def __init__(self,session,c,equity=10000,cost=1.,fractional=True,optimizer=None,peak=None):
        self.session=session;self.c=c;self.equity=equity;self.cost=cost;self.fractional=fractional;self.optimizer=optimizer;self.N=len(session.symbols);self.peak=peak
        if gym:
            self.action_space=gym.spaces.Dict({'decision':gym.spaces.Discrete(1+ACTIONS*self.N),'params':gym.spaces.Box(0,1,(PARAMS,),np.float32)});self.observation_space=gym.spaces.Dict({'market':gym.spaces.Box(-np.inf,np.inf,session.x.shape[1:],np.float32),'asset':gym.spaces.Box(-np.inf,np.inf,(self.N,ASSET),np.float32),'portfolio':gym.spaces.Box(-np.inf,np.inf,(GLOBAL,),np.float32),'action_mask':gym.spaces.MultiBinary(1+ACTIONS*self.N)})
    def obs(self):
        a,g=self.ledger.state();return {'market':self.session.x[self.ledger.t], 'asset':a,'portfolio':g,'action_mask':self.ledger.mask().astype(np.int8)}
    def reset(self,*,seed=None,options=None):
        if gym:super().reset(seed=seed)
        self.ledger=MinuteLedger(self.session,self.c,self.equity,self.cost,self.fractional,self.peak);return self.obs(),{}
    def step(self,action):
        d=int(action['decision']);u=np.asarray(action['params'],dtype=np.float64)
        if u.shape!=(PARAMS,) or not np.isfinite(u).all() or (u<0).any() or (u>1).any() or not 0<=d<1+ACTIONS*self.N or not self.ledger.mask()[d]:raise ValueError('invalid masked action')
        q=self.ledger.target(d,u);proposal=q.copy()
        if self.optimizer:q=self.optimizer(self.ledger,q,d)
        if q.shape!=proposal.shape or not np.isfinite(q).all() or (q<0).any() or (q>np.maximum(proposal,self.ledger.qty)+1e-10).any() or (q<np.minimum(proposal,self.ledger.qty)-1e-10).any():raise ValueError('invalid optimizer result')
        self.ledger.executing_action=self.ledger.pending_action;self.ledger.executing_params=self.ledger.pending_params.copy();r,done,info=self.ledger.advance(q,d,u);info.update(proposed_qty=proposal,optimized_qty=q,executed_delta=self.ledger.last_fill.copy())
        if done:
            a=np.zeros((self.N,ASSET),np.float32);g=np.zeros(GLOBAL,np.float32);mask=np.zeros(1+ACTIONS*self.N,np.int8);mask[0]=1;o={'market':self.session.x[-1],'asset':a,'portfolio':g,'action_mask':mask}
        else:o=self.obs()
        return o,r,done,False,info
