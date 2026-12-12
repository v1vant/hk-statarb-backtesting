import csv
from dataclasses import replace
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest
from statarb.data import synthetic
from statarb.walkforward import walk_forward

class RiskControlTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar(f'2020-01-0{i}',10,10 if i<5 else 13) for i in range(1,6)]
        self.bars=[Bar(f'2020-01-{i:02d}',10,y) for i,y in enumerate([18,26,34,42,50,58,66],6)]
        self.base=Config(lookback=5,entry=1.1,exit=.1,initial_cash=10000)

    def test_adverse_z_stop_uses_prior_close_and_charges_exit(self):
        cfg=replace(self.base,stop_z=1.5)
        rows=backtest(self.bars,0,1,cfg,Costs(commission_bps=100),self.history)
        self.assertEqual(rows[0]['state'],-1)
        self.assertEqual(rows[1]['exit_reason'],'z_stop')
        self.assertEqual(rows[1]['state'],0)
        self.assertGreater(rows[1]['fees'],0)
        changed=list(self.bars); changed[1]=replace(changed[1],y=30)
        modified=backtest(changed,0,1,cfg,Costs(commission_bps=100),self.history)
        self.assertEqual(rows[1]['z'],modified[1]['z'])
        self.assertEqual(modified[1]['exit_reason'],'z_stop')

    def test_long_adverse_stop(self):
        history=[replace(b,y=20-b.y) for b in self.history]
        bars=[replace(b,y=y) for b,y in zip(self.bars,[2,1,1,1,1,1,1])]
        rows=backtest(bars,0,1,replace(self.base,stop_z=1.5),Costs(),history)
        self.assertEqual(rows[0]['state'],1)
        self.assertEqual(rows[1]['state'],0)
        self.assertEqual(rows[1]['exit_reason'],'z_stop')

    def test_maximum_holding_and_two_full_cooldown_bars(self):
        cfg=replace(self.base,max_holding_bars=1,cooldown_bars=2)
        rows=backtest(self.bars,0,1,cfg,Costs(),self.history)
        self.assertEqual([r['state'] for r in rows[:5]],[-1,0,0,0,-1])
        self.assertEqual(rows[1]['exit_reason'],'max_holding')
        self.assertEqual([rows[2]['reject_reason'],rows[3]['reject_reason']],['cooldown','cooldown'])
        self.assertEqual(rows[4]['reject_reason'],'')

    def test_default_controls_preserve_behavior_and_invalid_controls_fail(self):
        plain=backtest(self.bars[:3],0,1,self.base,Costs(),self.history)
        explicit=backtest(self.bars[:3],0,1,replace(self.base,stop_z=None,max_holding_bars=None,cooldown_bars=0),Costs(),self.history)
        self.assertEqual(plain,explicit)
        for changes in ({'stop_z':1.1},{'stop_z':float('inf')},{'max_holding_bars':0},{'max_holding_bars':1.5},{'cooldown_bars':-1},{'cooldown_bars':True}):
            with self.assertRaises(ValueError): replace(self.base,**changes)

    def test_scheduled_fold_exit_and_cli(self):
        rows,folds,_=walk_forward(synthetic(150),80,25,replace(self.base,max_holding_bars=3,cooldown_bars=1),Costs())
        for fold in folds:
            last=next(r for r in rows if r['date']==fold['test_end'])
            self.assertEqual(last['state'],0)
            if last['turnover']: self.assertEqual(last['exit_reason'],'fold_end')
        with tempfile.TemporaryDirectory() as directory:
            out=os.path.join(directory,'result.csv')
            subprocess.run([sys.executable,'-m','statarb','--max-holding-bars','3','--cooldown-bars','1','--stop-z','3','--entry','1.2','--output',out],check=True,capture_output=True,text=True)
            with open(out,newline='') as f: records=list(csv.DictReader(f))
            self.assertTrue(any(row['exit_reason']=='max_holding' for row in records))

if __name__=='__main__': unittest.main()
