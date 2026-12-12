import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest
from statarb.data import synthetic
from statarb.nested import prepare_candidates
from statarb.walkforward import walk_forward


class SignalLagTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.test=[Bar('2020-01-06',10,11,x_open=10,y_open=13),
                   Bar('2020-01-07',10,11,x_open=10,y_open=11),
                   Bar('2020-01-08',10,11,x_open=10,y_open=11)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)

    def test_lag_queues_generated_signals_and_sizing_uses_recent_close(self):
        for fill in ('open','close'):
            base=backtest(self.test,0,1,replace(self.cfg,fill_at=fill),Costs(),self.history)
            delayed=backtest(self.test,0,1,replace(self.cfg,fill_at=fill,signal_lag=2),Costs(),self.history)
            self.assertEqual(base[0]['state'],-1)
            self.assertEqual(base[0]['signal_date'],'2020-01-03')
            self.assertEqual(delayed[0]['state'],0)
            self.assertIsNone(delayed[0]['z'])
            self.assertEqual(delayed[0]['signal_date'],'')
            self.assertEqual(delayed[1]['signal_date'],'2020-01-03')
            self.assertEqual(delayed[1]['z'],base[0]['z'])
            self.assertEqual(delayed[1]['state'],-1)
            self.assertEqual(delayed[1]['sizing_date'],'2020-01-06')
            self.assertEqual(delayed[1]['sizing_y'],11)
            changed=[replace(self.test[0],y=12),*self.test[1:]]
            modified=backtest(changed,0,1,replace(self.cfg,fill_at=fill,signal_lag=2),Costs(),self.history)
            self.assertEqual(delayed[1]['z'],modified[1]['z'])
            self.assertEqual(modified[1]['sizing_y'],12)

    def test_lag_must_be_positive_and_is_reset_each_fold(self):
        for value in (0,-1,1.5,True):
            with self.assertRaises(ValueError): replace(self.cfg,signal_lag=value)
        bars=synthetic(130)
        cfg=Config(lookback=10,entry=1.2,exit=.3,signal_lag=3)
        rows,folds,_=walk_forward(bars,80,25,cfg,Costs())
        for fold in folds:
            foldrows=[r for r in rows if r['fold']==fold['fold']]
            self.assertEqual([r['state'] for r in foldrows[:2]],[0,0])
            self.assertTrue(all(r['z'] is None and r['signal_date']=='' for r in foldrows[:2]))

    def test_candidate_override_and_cli_report(self):
        spec={'id':'delay','strategy':'spread','signal_mode':'reversion','lookback':3,
              'entry':1,'exit':.1,'signal_lag':2}
        self.assertEqual(prepare_candidates([spec],self.cfg)[0][1].signal_lag,2)
        with tempfile.TemporaryDirectory() as d:
            out=os.path.join(d,'out.csv'); report=os.path.join(d,'report.json')
            result=subprocess.run([sys.executable,'-m','statarb','--signal-lag','2','--output',out,'--report',report],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['signal_lag'],2)
            with open(report) as f: self.assertEqual(json.load(f)['config']['signal_lag'],2)


if __name__=='__main__': unittest.main()
