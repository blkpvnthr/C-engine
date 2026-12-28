import copy, json, os, time
from pathlib import Path
import numpy as np
import torch
import torch.nn.functional as F
from model import Forecast,DDQN,Actor,Critic,PARAMS,ACTIONS,parameter_mask
from features import targets,H,F as BASE
from replay import Replay
from env import TradingEnv
from atlas import Atlas

def tensor(x,device):return torch.as_tensor(x,device=device)
def atomic_save(obj,path):
    tmp=Path(str(path)+'.tmp');torch.save(obj,tmp);os.replace(tmp,path)

def pretrain(store,c,device,out):
    # Chronological split: early training sessions fit forecaster; later training sessions are RL episodes.
    train=[s['id'] for s in store.sessions if s['phase']=='train'];cut=max(1,int(len(train)*c['forecast_train_fraction']));fit=train[:cut];rl=train[cut:];
    if not rl:raise ValueError('not enough training sessions for disjoint forecast and RL fit')
    model=Forecast(BASE,c['forecast_width']).to(device);opt=torch.optim.AdamW(model.parameters(),lr=c['lr']);rng=np.random.default_rng(c['seed']);history=[]
    for ep in range(c['forecast_epochs']):
        losses=[]
        for sid in rng.permutation(fit):
            s=store.read(int(sid));
            for t in (5,60,int(rng.integers(6,len(s.t)-1))):
                x=tensor(np.array(s.x[t:t+1]),device);labels=[tensor(a[None],device) for a in targets(s.bars,t)];loss=model.loss(x,labels);opt.zero_grad();loss.backward();torch.nn.utils.clip_grad_norm_(model.parameters(),1);opt.step();losses.append(float(loss.detach().cpu()))
        history.append(float(np.mean(losses)));print('forecast epoch',ep,history[-1],flush=True)
    model.eval();metrics={}
    with torch.no_grad():
        for rec in store.sessions:
            sid=rec['id'];s=store.read(sid);a=[]
            for t in (5,60):
                x=tensor(np.array(s.x[t:t+1]),device);outputs=model(x);summary=model.summary(outputs,len(s.t)-t)[0].cpu().numpy();summary[~s.present[t]]=0;a.append(summary);r,cls,m,event,et,sm=targets(s.bars,t);d,v,q,b,h=outputs;p=d.softmax(-1)[0].cpu().numpy();truth=np.where(r[...,0]>.0005,2,np.where(r[...,0]<-.0005,0,1));key=f"{rec['phase']}_{t}";z=metrics.setdefault(key,{'count':0,'correct':0,'brier_sum':0.,'velocity_abs_bps_sum':0.,'barrier_correct':0,'quantile_coverage_sum':0.,'survival_brier_sum':0.,'survival_count':0});z['count']+=int(m.sum());z['correct']+=int(((p.argmax(-1)==truth)&m).sum());z['brier_sum']+=float((((p-np.eye(3)[truth])**2).sum(-1)*m).sum());z['velocity_abs_bps_sum']+=float((np.abs(v[0].cpu().numpy()-r[...,1]*10000)*m).sum());z['barrier_correct']+=int(((b[0].argmax(-1).cpu().numpy()==cls)&m[...,None]).sum());qq=q[0].cpu().numpy();tar=r[...,[0,2,3]]*100;z['quantile_coverage_sum']+=float((((tar>=qq[...,1])&(tar<=qq[...,-2]))*m[...,None]).sum());surv=torch.cumprod(h.softmax(-1)[0,...,0],dim=1).cpu().numpy();ticks=np.arange(1,391)[None,:,None];known=(ticks<=et[:,None,:])|((event[:,None,:]>0)&(ticks>et[:,None,:]));known=known&sm[:,None,:]&(ticks<=len(s.t)-t);actual=(ticks<et[:,None,:])|((event[:,None,:]==0)&(ticks==et[:,None,:]));z['survival_brier_sum']+=float((((surv-actual)**2)*known).sum());z['survival_count']+=int(known.sum())
            np.save(store.cache/str(sid)/'anchors.npy',np.stack(a))
            # Dynamic direction/velocity forecasts from completed minute observations; same frozen forecaster.
            dyn=np.zeros((len(s.t),len(store.symbols),len(H)*4),np.float32)
            for i in range(5,len(s.t),32):
                xx=tensor(np.array(s.x[i:i+32]),device);dd,vv=model.direction_only(xx);z=torch.cat([dd.softmax(-1).flatten(2),vv/100],-1).cpu().numpy();dyn[i:i+len(z)]=np.where(s.present[i:i+len(z),:,None],z,0)
            np.save(store.cache/str(sid)/'continuous.npy',dyn)
    atomic_save(model.state_dict(),out/'forecast.pt');(out/'forecast_registry.json').write_text(json.dumps({'fit_sessions':fit,'rl_sessions':rl,'fit_through':store.sessions[fit[-1]]['date'],'loss':history,'metrics_raw_sums':metrics,'warning':'fit partition metrics in-sample; forecasts for RL and evaluation frozen'},indent=2));return rl,model

class Learner:
    def __init__(self,store,c,device,rl):
        self.s=store;self.c=c;self.device=device;self.rl=rl;self.rng=np.random.default_rng(c['seed']);n=len(store.symbols);d=store.market(rl[0],5).shape[-1];w=c['width'];self.q=DDQN(d,n,w).to(device);self.qt=copy.deepcopy(self.q).eval();self.actor=Actor(d,n,w).to(device);self.c1=Critic(d,n,w).to(device);self.c2=Critic(d,n,w).to(device);self.t1=copy.deepcopy(self.c1).eval();self.t2=copy.deepcopy(self.c2).eval();self.qo=torch.optim.AdamW(self.q.parameters(),lr=c['lr']);self.ao=torch.optim.AdamW(self.actor.parameters(),lr=c['lr']);self.co=torch.optim.AdamW(list(self.c1.parameters())+list(self.c2.parameters()),lr=c['lr']);self.replay=Replay(c['replay_capacity'],n,c['seed']);self.updates=0;self.steps=0;self.episodes_completed=0;self.atlas=Atlas(c.get('atlas_command'),c['deadband']);self.params=sum(p.numel() for m in (self.q,self.actor,self.c1,self.c2) for p in m.parameters())
    def obs(self,o):return tensor(o['market'][None],self.device),(tensor(o['asset'][None],self.device),tensor(o['portfolio'][None],self.device))
    @torch.no_grad()
    def act(self,o,training):
        x,p=self.obs(o);valid=np.flatnonzero(o['action_mask']);eps=max(.05,1-self.steps/max(1,self.c['epsilon_steps']));d=int(self.rng.choice(valid)) if training and self.rng.random()<eps else int(self.q(x,p).masked_fill(~tensor(o['action_mask'][None].astype(bool),self.device),-1e9).argmax(1).item());u,_=self.actor(x,p,tensor(np.array([d]),self.device),not training);return d,u[0].cpu().numpy()
    def update(self):
        if self.replay.size<max(self.c['warmup'],self.c['batch']):return
        ids,weights=self.replay.sample(self.c['batch'],min(1,.4+.6*self.steps/max(1,self.c['epsilon_steps'])));m=self.replay.meta[ids];x=tensor(np.stack([self.s.market(int(s),int(t)) for s,t in m[:,:2]]),self.device);nx=tensor(np.stack([self.s.market(int(s),int(t)) for s,t in m[:,[0,2]]]),self.device);a=tensor(self.replay.asset[ids],self.device);g=tensor(self.replay.port[ids],self.device);p=(a[:,0],g[:,0]);np_=(a[:,1],g[:,1]);mask=tensor(self.replay.mask[ids,1],self.device);d=tensor(m[:,3].astype(np.int64),self.device);done=tensor(m[:,4].astype(np.float32),self.device);scalar=tensor(self.replay.scalar[ids],self.device);u=scalar[:,:PARAMS];r=scalar[:,PARAMS];w=tensor(weights,self.device);r=r*100;gamma=self.c['gamma'];alpha=self.c['entropy_alpha']
        with torch.no_grad():
            nd=self.q(nx,np_).masked_fill(~mask,-1e9).argmax(1);qtar=r+gamma*(1-done)*self.qt(nx,np_).gather(1,nd[:,None]).squeeze(1);nu,lp=self.actor(nx,np_,nd);entropy=parameter_mask(nd).any(-1);nu=nu*parameter_mask(nd);ctar=r+gamma*(1-done)*(torch.minimum(self.t1(nx,np_,nd,nu),self.t2(nx,np_,nd,nu))-alpha*lp*entropy)
        q=self.q(x,p).gather(1,d[:,None]).squeeze(1);ql=(F.smooth_l1_loss(q,qtar,reduction='none')*w).mean();self.qo.zero_grad();ql.backward();torch.nn.utils.clip_grad_norm_(self.q.parameters(),1);self.qo.step();active=parameter_mask(d).any(-1);u=u*parameter_mask(d);v1=self.c1(x,p,d,u);v2=self.c2(x,p,d,u);cl=((F.smooth_l1_loss(v1,ctar,reduction='none')+F.smooth_l1_loss(v2,ctar,reduction='none'))*w).mean();self.co.zero_grad();cl.backward();torch.nn.utils.clip_grad_norm_(list(self.c1.parameters())+list(self.c2.parameters()),1);self.co.step()
        if active.any():
            for net in (self.c1,self.c2):net.requires_grad_(False)
            uu,lp=self.actor(x,p,d);al=((alpha*lp-torch.minimum(self.c1(x,p,d,uu),self.c2(x,p,d,uu)))*active).sum()/active.sum();self.ao.zero_grad();al.backward();torch.nn.utils.clip_grad_norm_(self.actor.parameters(),1);self.ao.step()
            for net in (self.c1,self.c2):net.requires_grad_(True)
        self.replay.update(ids,(q.detach()-qtar).abs().cpu().numpy()+.5*(v1.detach()-ctar).abs().cpu().numpy());self.updates+=1
        with torch.no_grad():
            for src,dst in ((self.c1,self.t1),(self.c2,self.t2)):
                for s,t in zip(src.parameters(),dst.parameters()):t.lerp_(s,self.c['tau'])
            if self.updates%self.c['target_interval']==0:self.qt.load_state_dict(self.q.state_dict())
    def episode(self,sid,equity,cost,frac,training,atlas=True,peak=None,trade_report=None):
        env=TradingEnv(self.s.episode(sid),self.c,equity,cost,frac,self.atlas if atlas else None,peak=peak);o,_=env.reset();total=0;done=False
        if trade_report is not None:
            from trade_analysis import enable
            enable(env.ledger)
        while not done:
            t=env.ledger.t;d,u=self.act(o,training);no,r,done,_,info=env.step({'decision':d,'params':np.asarray(u,np.float32)});total+=r
            if training:
                self.replay.add(sid,t,env.ledger.t,o,no,d,u,r,done);self.steps+=1
                if self.steps%self.c['update_every']==0:self.update()
            o=no
        if not np.isclose(total,info['equity']/equity-1,atol=1e-8):raise ArithmeticError('daily reward identity')
        if trade_report is not None:trade_report.add(env.ledger.audit_fills,info['equity']-equity,env.session.date,equity)
        return {'exit_events':env.ledger.exit_events,'session':sid,'equity':equity,'cost':cost,'fractional':frac,'net_return':total,'final_equity':info['equity'],'fees':info['fees'],'fills':info['fills'],'max_drawdown':float(env.ledger.maxdd[0]),'peak':float(env.ledger.peak[0])}
    def checkpoint(self,path):
        atomic_save({'models':{k:getattr(self,k).state_dict() for k in ('q','qt','actor','c1','c2','t1','t2')},'optimizers':{k:getattr(self,k).state_dict() for k in ('qo','ao','co')},'replay':self.replay.state_dict(),'steps':self.steps,'updates':self.updates,'episodes_completed':self.episodes_completed,'rng':self.rng.bit_generator.state,'torch_rng':torch.get_rng_state(),'mps_rng':torch.mps.get_rng_state() if self.device=='mps' else None,'fingerprint':self.s.fingerprint,'sessions':self.s.sessions,'config':self.c},path)
    def restore(self,path):
        z=torch.load(path,map_location='cpu',weights_only=False);assert z['fingerprint']==self.s.fingerprint and z['sessions']==self.s.sessions and z['config']==self.c,'checkpoint provenance mismatch'
        for k,v in z['models'].items():getattr(self,k).load_state_dict(v)
        for k,v in z['optimizers'].items():getattr(self,k).load_state_dict(v)
        self.replay.restore(z['replay']);self.steps=z['steps'];self.updates=z['updates'];self.episodes_completed=z['episodes_completed'];self.rng.bit_generator.state=z['rng'];torch.set_rng_state(z['torch_rng']);
        if self.device=='mps' and z.get('mps_rng') is not None:torch.mps.set_rng_state(z['mps_rng'])
