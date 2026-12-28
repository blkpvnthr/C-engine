"""Multi-task forecasting and conditional hybrid DDQN/SAC networks."""
import torch
from torch import nn
import torch.nn.functional as F
from features import H,Q,B,MAX_MIN
ACTIONS=5 # enter, increase, reduce, exit, manage
PARAMS=4 # size/partial exit, stop, target, trailing stop
ASSET=21
GLOBAL=15

class Encoder(nn.Module):
    def __init__(self,d,width=128):
        super().__init__();self.net=nn.Sequential(nn.Linear(d,width),nn.LayerNorm(width),nn.GELU(),nn.Linear(width,width),nn.GELU());self.att=nn.MultiheadAttention(width,4,batch_first=True);self.norm=nn.LayerNorm(width)
    def forward(self,x):
        z=self.net(x);a,_=self.att(z,z,z,need_weights=False);return self.norm(z+a)

class Forecast(nn.Module):
    def __init__(self,d,w=128):
        super().__init__();self.enc=Encoder(d,w);self.direction=nn.Linear(w,len(H)*3);self.velocity=nn.Linear(w,len(H));self.quant=nn.Linear(w,len(H)*3*len(Q));self.barrier=nn.Linear(w,len(H)*len(B)*4);self.hazard=nn.Linear(w,MAX_MIN*len(B)*4)
        with torch.no_grad():self.hazard.bias.view(MAX_MIN,len(B),4)[:,:,0].fill_(5.)
    def forward(self,x):
        z=self.enc(x);s=z.shape[:2];q=self.quant(z).reshape(*s,len(H),3,len(Q));base=torch.cat([q[...,:1,:1],F.softplus(q[...,1:,:1])*.1],-2);q=torch.cat([base,base+torch.cumsum(F.softplus(q[...,1:])*.1,-1)],-1);return self.direction(z).reshape(*s,len(H),3),self.velocity(z),q,self.barrier(z).reshape(*s,len(H),len(B),4),self.hazard(z).reshape(*s,MAX_MIN,len(B),4)
    def direction_only(self,x):
        z=self.enc(x);s=z.shape[:2];return self.direction(z).reshape(*s,len(H),3),self.velocity(z)
    def loss(self,x,labels):
        r,c,m,event,time,sm=labels;d,v,q,b,h=self(x);m=m.bool();sm=sm.bool();den=m.sum().clamp_min(1);direction=torch.where(r[...,0]>.0005,2,torch.where(r[...,0]<-.0005,0,1)).long();dl=(F.cross_entropy(d.flatten(0,2),direction.flatten(),reduction='none').reshape_as(m)*m).sum()/den;vl=(F.smooth_l1_loss(v,r[...,1]*10000,reduction='none')*m).sum()/den;tar=r[...,[0,2,3]]*100;err=tar.unsqueeze(-1)-q;levels=torch.tensor(Q,device=x.device);ql=(torch.maximum(levels*err,(levels-1)*err).mean((-1,-2))*m).sum()/den;bl=(F.cross_entropy(b.reshape(-1,4),c.reshape(-1),reduction='none').reshape_as(c).mean(-1)*m).sum()/den
        ticks=torch.arange(1,MAX_MIN+1,device=x.device)[None,None,:,None];risk=(ticks<=time.unsqueeze(-2))&sm.unsqueeze(-2);target=torch.where(ticks==time.unsqueeze(-2),event.unsqueeze(-2),0).expand_as(risk).long();hl=(F.cross_entropy(h.reshape(-1,4),target.reshape(-1),reduction='none').reshape_as(risk)*risk).sum()/risk.sum().clamp_min(1)
        return dl+.1*vl+ql+bl+hl
    @staticmethod
    def summary(outputs,remaining):
        d,v,q,b,h=outputs;p=h.softmax(-1);surv=torch.cumprod(p[...,0],dim=2);idx=[min(i,remaining)-1 for i in (5,15,30,60,120,240,390)];# concise RL projection; full heads separately exported
        return torch.cat([d.softmax(-1).flatten(2),v/100,q[..., [1,4,7]].flatten(2)/100,b.softmax(-1).flatten(2),surv[:,:,idx].flatten(2)],-1)

def parameter_mask(action):
    k=(action-1).clamp_min(0)%ACTIONS;valid=action!=0;return torch.stack([valid&(k<=2),valid&((k<=1)|(k==4)),valid&((k<=1)|(k==4)),valid&((k<=1)|(k==4))],-1)

class StateNet(nn.Module):
    def __init__(self,d,n,w=128):
        super().__init__();self.enc=Encoder(d+ASSET+GLOBAL,w);self.n=n;self.ident=nn.Embedding(n,w)
    def forward(self,x,p):
        a,g=p;z=self.enc(torch.cat([x,a,g[:,None,:].expand(-1,self.n,-1)],-1));return z+self.ident.weight[None,:,:]*.1
class DDQN(nn.Module):
    def __init__(self,d,n,w):
        super().__init__();self.enc=StateNet(d,n,w);self.adv=nn.Linear(w,ACTIONS);self.value=nn.Linear(w,1);self.hold=nn.Linear(w,1)
    def forward(self,x,p):
        z=self.enc(x,p);g=z.mean(1);a=torch.cat([self.hold(g),self.adv(z).flatten(1)],1);return self.value(g)+a-a.mean(1,keepdim=True)
class Actor(nn.Module):
    def __init__(self,d,n,w):
        super().__init__();self.enc=StateNet(d,n,w);self.head=nn.Linear(w,ACTIONS*PARAMS*2)
    def forward(self,x,p,action,det=False):
        z=self.enc(x,p);idx=((action-1).clamp_min(0)//ACTIONS);kind=(action-1).clamp_min(0)%ACTIONS;ar=torch.arange(len(z),device=z.device);v=self.head(z[ar,idx]).reshape(-1,ACTIONS,PARAMS,2)[ar,kind];mu,ls=v.unbind(-1);ls=ls.clamp(-5,1);dist=torch.distributions.Normal(mu,ls.exp());u=mu if det else dist.rsample();y=torch.tanh(u);mask=parameter_mask(action);logp=(dist.log_prob(u)-torch.log(1-y.square()+1e-6)+.693147)*mask;return (y+1)/2*mask,logp.sum(-1)
class Critic(nn.Module):
    def __init__(self,d,n,w):
        super().__init__();self.enc=StateNet(d,n,w);self.head=nn.Sequential(nn.Linear(2*w+ACTIONS+PARAMS+1,w),nn.GELU(),nn.Linear(w,1))
    def forward(self,x,p,a,u):
        z=self.enc(x,p);idx=((a-1).clamp_min(0)//ACTIONS);kind=F.one_hot((a-1).clamp_min(0)%ACTIONS,ACTIONS).float()*(a!=0)[:,None];return self.head(torch.cat([z.mean(1),z[torch.arange(len(z),device=z.device),idx]*(a!=0)[:,None],kind,u*parameter_mask(a),(a==0).float()[:,None]],-1)).squeeze(-1)
