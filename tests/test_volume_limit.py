import csv
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest
from statarb.data import read_csv, synthetic
from statarb.universe import walk_forward_universe


class VolumeLimitTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10,x_volume=100,y_volume=100),
                      Bar('2020-01-02',10,10,x_volume=100,y_volume=100),
                      Bar('2020-01-03',10,13,x_volume=100,y_volume=50)]
        self.bars=[Bar('2020-01-06',10,13,x_open=10,y_open=13,x_volume=10000,y_volume=10000),
                   Bar('2020-01-07',10,13,x_open=10,y_open=13,x_volume=0,y_volume=0),
                   Bar('2020-01-08',10,13,x_open=10,y_open=13,x_volume=0,y_volume=0)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,max_volume_fraction=.5)

    def test_rejects_entire_pair_using_only_previous_volume(self):
        for fill in ('open','close'):
            cfg=replace(self.cfg,fill_at=fill)
            result=backtest(self.bars,0,1,cfg,Costs(),self.history)
            self.assertEqual(result[0]['reject_reason'],'volume_limit')
            self.assertEqual((result[0]['qx'],result[0]['qy'],result[0]['turnover']),(0,0,0))
            changed=[replace(self.bars[0],x_volume=0,y_volume=0),*self.bars[1:]]
            self.assertEqual(backtest(changed,0,1,cfg,Costs(),self.history)[0],result[0])
            history=[*self.history[:-1],replace(self.history[-1],y_volume=100)]
            accepted=backtest(self.bars,0,1,cfg,Costs(),history)
            self.assertEqual(accepted[0]['state'],-1)

    def test_split_adjustment_and_exits_are_not_volume_limited(self):
        history=[*self.history[:-1],replace(self.history[-1],y_volume=100)]
        bars=[replace(self.bars[0],y=6.5,y_open=6.5,y_split=2),
              replace(self.bars[1],y=6.5,y_open=6.5),replace(self.bars[2],y=6.5,y_open=6.5)]
        rows=backtest(bars,0,1,replace(self.cfg,max_holding_bars=1),Costs(),history)
        self.assertEqual(rows[0]['state'],-1)
        self.assertEqual(rows[1]['state'],0)
        self.assertEqual(rows[1]['exit_reason'],'max_holding')
        self.assertGreater(rows[1]['turnover'],0)

    def test_missing_volume_and_invalid_values(self):
        history=[*self.history[:-1],replace(self.history[-1],x_volume=None)]
        rows=backtest(self.bars,0,1,self.cfg,Costs(),history)
        self.assertEqual(rows[0]['reject_reason'],'volume_unavailable')
        for fraction in (0,-.1,1.1,float('nan'),True):
            with self.assertRaises(ValueError): replace(self.cfg,max_volume_fraction=fraction)
        with self.assertRaises(ValueError): backtest([replace(self.bars[0],x_volume=-1),*self.bars[1:]],0,1,self.cfg,Costs(),self.history)
        data=[(b.date,[b.x,b.y]) for b in synthetic(30)]
        with self.assertRaisesRegex(ValueError,'complete per-symbol volume metadata'):
            walk_forward_universe(['X','Y'],data,20,5,self.cfg,Costs())

    def test_cli_reads_volume_and_records_constraint(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'pair.csv'); output=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_volume','y_volume'])
                for b in synthetic(130): w.writerow([b.date,b.x,b.y,0,0])
            self.assertEqual(read_csv(source)[0].x_volume,0)
            cmd=[sys.executable,'-m','statarb','--csv',source,'--formation','80','--lookback','10',
                 '--entry','1.2','--max-volume-fraction','.1','--output',output,'--report',report]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(output,newline='') as f: rows=list(csv.DictReader(f))
            self.assertTrue(any(r['reject_reason']=='volume_limit' for r in rows))
            self.assertTrue(all(float(r['turnover'])==0 for r in rows))
            import json
            with open(report) as f: self.assertEqual(json.load(f)['config']['max_volume_fraction'],.1)


    def test_nested_and_sensitivity_commands_pass_the_constraint(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'pair.csv'); candidates=os.path.join(d,'candidates.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_volume','y_volume'])
                for b in synthetic(130): w.writerow([b.date,b.x,b.y,0,0])
            with open(candidates,'w') as f:
                json.dump([{'id':'s','strategy':'spread','signal_mode':'reversion',
                            'lookback':10,'entry':1.2,'exit':.3}],f)
            out=os.path.join(d,'daily.csv'); report=os.path.join(d,'nested.json')
            nested=[sys.executable,'-m','statarb.nested','--csv',source,'--candidates',candidates,
                    '--formation','80','--validation','20','--test-size','25','--objective','total_return',
                    '--max-volume-fraction','.1','--output',out,'--report',report]
            subprocess.run(nested,check=True,capture_output=True,text=True)
            with open(report) as f: nested_report=json.load(f)
            self.assertEqual(nested_report['base_config']['max_volume_fraction'],.1)
            self.assertTrue(all(fold['selected'] is None for fold in nested_report['folds']))
            sensitivity=os.path.join(d,'sensitivity.json')
            cmd=[sys.executable,'-m','statarb.sensitivity','--csv',source,'--formation','80',
                 '--test-size','25','--lookback','10','--entry','1.2','--max-volume-fraction','.1',
                 '--fee-scales','1','--borrow-scales','1','--output',sensitivity]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(sensitivity) as f: result=json.load(f)
            self.assertEqual(result['config']['max_volume_fraction'],.1)
            self.assertEqual(result['scenarios'][0]['metrics']['turnover'],0)


if __name__=='__main__': unittest.main()
