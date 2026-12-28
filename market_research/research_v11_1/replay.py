"""Indexed prioritized replay. Immutable market tensors stored once per session."""
import numpy as np
from model import ACTIONS,PARAMS,ASSET,GLOBAL
class Replay:
    def __init__(self,capacity,n,seed):
        self.capacity=capacity;self.n=n;self.rng=np.random.default_rng(seed);self.pos=0;self.size=0;self.leaves=1<<(capacity-1).bit_length();self.tree=np.zeros(2*self.leaves,np.float64);self.max_priority=1.;self.meta=np.zeros((capacity,6),np.int32);self.scalar=np.zeros((capacity,PARAMS+1),np.float32);self.asset=np.zeros((capacity,2,n,ASSET),np.float32);self.port=np.zeros((capacity,2,GLOBAL),np.float32);self.mask=np.zeros((capacity,2,1+ACTIONS*n),bool)
    def priority(self,i,p):
        j=self.leaves+i;delta=p-self.tree[j];
        while j:self.tree[j]+=delta;j//=2
    def add(self,sid,t,nt,o,no,d,u,r,done):
        i=self.pos;self.meta[i]=sid,t,nt,d,int(done),0;self.scalar[i,:PARAMS]=u;self.scalar[i,PARAMS]=r;self.asset[i]=o['asset'],no['asset'];self.port[i]=o['portfolio'],no['portfolio'];self.mask[i]=o['action_mask'],no['action_mask'];self.priority(i,self.max_priority);self.pos=(i+1)%self.capacity;self.size=min(self.capacity,self.size+1)
    def sample(self,k,beta=.4):
        vals=(np.arange(k)+self.rng.random(k))*self.tree[1]/k;idx=np.ones(k,dtype=int)
        while idx[0]<self.leaves:
            l=idx*2;right=vals>=self.tree[l];vals-=np.where(right,self.tree[l],0);idx=l+right
        idx-=self.leaves;p=self.tree[idx+self.leaves]/self.tree[1];w=(self.size*p)**(-beta);return idx,(w/w.max()).astype(np.float32)
    def update(self,ids,errors):
        for i,e in zip(ids,errors):
            p=float((abs(e)+1e-5)**.6);self.max_priority=max(self.max_priority,p);self.priority(int(i),p)
    def state_dict(self):return {k:v for k,v in vars(self).items() if k!='rng'}|{'rng_state':self.rng.bit_generator.state}
    def restore(self,d):
        for k,v in d.items():
            if k!='rng_state':setattr(self,k,v)
        self.rng.bit_generator.state=d['rng_state']
