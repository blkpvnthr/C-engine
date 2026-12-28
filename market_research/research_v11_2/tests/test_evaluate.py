import sys,unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np,torch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from evaluate import bind,Policy,parity,simulate,atomic,read
ROOT=Path(__file__).resolve().parents[2]
class Test(unittest.TestCase):
    def test_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'x.json';atomic(p,{'x':1});self.assertEqual(read(p),{'x':1})
            with self.assertRaises(ValueError):atomic(p,{'x':float('nan')})
            self.assertEqual(read(p),{'x':1})
    def test_parity(self):
        torch.set_num_threads(1);torch.manual_seed(42);api=bind(ROOT)
        _,Q,A,*_=api
        import json
        c=json.loads((ROOT/'research_v11_1'/'config.json').read_text());n=3;T=72;rng=np.random.default_rng(11);p=100*np.exp(np.cumsum(rng.normal(0,.001,(T,n)),axis=0));o=np.vstack([p[:1],p[:-1]]);b=np.stack([o,np.maximum(o,p)*1.001,np.minimum(o,p)*.999,p,np.full_like(p,100000)],-1);b[:,2]=np.nan;present=np.ones((T,n),bool);present[:,2]=False;x=rng.normal(size=(T,n,8)).astype(np.float32);x[:,2]=0;s=SimpleNamespace(bars=b,x=x,t=np.arange(T,dtype=np.int64)*60000000000,present=present,symbols=['A','B','C'],date='2024-01-01');policy=Policy(Q(8,n,16),A(8,n,16),'cpu');configs=[(821,1,True),(10000,2,False),(500,1,True)]
        result=parity(s,c,policy,configs,api,3);self.assertEqual(result['configs'],3)
        rows,_,_=simulate(s,c,policy,configs,[821.,10000.,500.],[1000.,12000.,600.],api,3)
        for row,e in zip(rows,[821,10000,500]):self.assertEqual(row['daily']['final_equity'],e);self.assertEqual(row['daily']['fills'],0)
if __name__=='__main__':unittest.main()
