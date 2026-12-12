import csv
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest, metrics
from statarb.data import synthetic
from statarb.sensitivity import scale_costs


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10,x_volume=100,y_volume=100),
                      Bar('2020-01-02',10,10,x_volume=100,y_volume=100),
                      Bar('2020-01-03',10,13,x_volume=100,y_volume=100)]
        self.bars=[Bar('2020-01-06',10,13,x_volume=100,y_volume=100),
                   Bar('2020-01-07',10,13,x_volume=100,y_volume=100),
                   Bar('2020-01-08',10,13,x_volume=100,y_volume=100)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,max_holding_bars=1)
        self.costs=Costs(impact_bps_at_full_volume=100)

    def test_entry_and_exit_costs_and_accounting(self):
        rows=backtest(self.bars,0,1,self.cfg,self.costs,self.history)
        quantity=1000/23
        expected=1000*.01*math.sqrt(quantity/100)
        self.assertAlmostEqual(rows[0]['impact_cost'],expected)
        self.assertAlmostEqual(rows[1]['impact_cost'],expected)
        self.assertAlmostEqual(rows[0]['fees'],rows[0]['tax']+rows[0]['execution_cost'])
        self.assertAlmostEqual(rows[1]['equity'],1000-2*expected)
        self.assertAlmostEqual(metrics(rows,1000)['impact_cost'],2*expected)
        with self.assertRaises(ValueError): _=self.costs.rate

    def test_only_prior_volume_controls_impact_and_split_units(self):
        rows=backtest(self.bars,0,1,self.cfg,self.costs,self.history)
        changed=[replace(self.bars[0],x_volume=400,y_volume=400),*self.bars[1:]]
        other=backtest(changed,0,1,self.cfg,self.costs,self.history)
        self.assertEqual(rows[0]['impact_cost'],other[0]['impact_cost'])
        self.assertAlmostEqual(other[1]['impact_cost'],rows[1]['impact_cost']/2)
        split=[replace(self.bars[0],y=6.5,y_split=2),replace(self.bars[1],y=6.5),replace(self.bars[2],y=6.5)]
        split_result=backtest(split,0,1,self.cfg,self.costs,self.history)
        self.assertAlmostEqual(split_result[0]['impact_cost'],rows[0]['impact_cost'])

    def test_missing_volume_fails_closed_and_cost_scaling(self):
        history=[*self.history[:-1],replace(self.history[-1],y_volume=0)]
        with self.assertRaisesRegex(ValueError,'positive prior volume'):
            backtest(self.bars,0,1,self.cfg,self.costs,history)
        self.assertEqual(scale_costs(self.costs,2,1).impact_bps_at_full_volume,200)
        self.assertEqual(scale_costs(self.costs,0,1).impact_bps_at_full_volume,0)
        with self.assertRaises(ValueError): Costs(impact_bps_at_full_volume=-1)

    def test_cli_report_and_complete_volume_requirement(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); out=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_volume','y_volume'])
                for b in synthetic(130): w.writerow([b.date,b.x,b.y,100000,100000])
            cmd=[sys.executable,'-m','statarb','--csv',source,'--formation','80','--lookback','10',
                 '--entry','1.2','--impact-bps','100','--output',out,'--report',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: summary=json.load(f)
            self.assertEqual(summary['costs']['impact_bps_at_full_volume'],100)
            self.assertGreater(summary['metrics']['impact_cost'],0)
            no_data=subprocess.run([sys.executable,'-m','statarb','--impact-bps','10','--output',out],capture_output=True,text=True)
            self.assertNotEqual(no_data.returncode,0)
            self.assertIn('requires x_volume and y_volume',no_data.stderr)


if __name__=='__main__': unittest.main()
