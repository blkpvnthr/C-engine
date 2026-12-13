"""Exact small binary QUBO reference; optional external solver JSON contract."""
import json, subprocess, itertools
import numpy as np
from model import ACTIONS
class Atlas:
    def __init__(self,command=None,deadband=.0005):self.command=command;self.deadband=deadband;self.calls=0;self.external_calls=0
    def __call__(self,ledger,q,action):
        self.calls+=1
        if ledger.halted[0]:return np.zeros_like(q)
        # Keep DDQN action semantics. Candidate choices are hold or accept SAC change.
        # QUBO balances closeness to proposal against turnover; no invented quantum result.
        p=ledger._price(ledger.t-1,3);e=ledger._mark(p)[0];delta=(q-ledger.qty)*p/e;mag=float(np.abs(delta).sum());
        if action==0 or mag==0:return q
        if action and (action-1)%ACTIONS in (2,3,4):return q # exit must not be blocked by deadband
        Q=np.array([[self.deadband*mag-mag**2]],float);bits=np.array([int(Q[0,0]<0)])
        if self.command:
            payload={'Q':Q.tolist(),'convention':'minimize x^T Q x','initial_bits':bits.tolist()};out=json.loads(subprocess.run(self.command,input=json.dumps(payload),text=True,capture_output=True,check=True,timeout=5).stdout);b=np.asarray(out['bits']);
            if b.shape!=(1,) or not np.isin(b,[0,1]).all() or float(b@Q@b)>float(bits@Q@bits)+1e-10:raise ValueError('ATLAS result fails classical reference')
            bits=b;self.external_calls+=1
        return q if bits[0] else ledger.qty.copy()
