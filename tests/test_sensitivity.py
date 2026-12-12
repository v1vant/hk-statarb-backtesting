import csv
from dataclasses import asdict
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Config, Costs
from statarb.core import metrics
from statarb.data import synthetic
from statarb.fees import TaxRate, TaxSchedule
from statarb.sensitivity import run_sensitivity, scale_costs
from statarb.walkforward import walk_forward

class SensitivityTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(130)
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.costs=Costs(3,10,5,300)

    def test_scale_applies_to_both_sides_and_borrow_separately(self):
        schedule=TaxSchedule((TaxRate('2020-01-01',3,7),TaxRate('2021-01-01',5,11)))
        base=Costs(2,99,4,100,schedule)
        costs=scale_costs(base,2,.5)
        self.assertEqual((costs.commission_bps,costs.tax_bps,costs.slippage_bps,costs.annual_borrow_bps),(4,198,8,50))
        self.assertEqual(costs.tax_rates('2020-01-02'),(6,14))
        self.assertEqual(costs.tax_rates('2021-01-01'),(10,22))
        self.assertEqual(base.tax_rates('2020-01-02'),(3,7))
        with self.assertRaises(ValueError): scale_costs(base,-1,1)
        with self.assertRaises(ValueError): scale_costs(base,1,float('nan'))

    def test_base_scenario_matches_direct_walkforward(self):
        result=run_sensitivity(self.bars,80,25,self.config,self.costs,[0,1,2],[0,1])
        self.assertEqual(result['scenario_count'],6)
        scenario=next(s for s in result['scenarios'] if s['fee_scale']==1 and s['borrow_scale']==1)
        rows,folds,tail=walk_forward(self.bars,80,25,self.config,self.costs)
        self.assertEqual(scenario['status'],'ok')
        self.assertEqual(scenario['metrics'],metrics(rows,10000,252))
        self.assertEqual(scenario['folds'],folds)
        self.assertEqual(scenario['untested_tail_bars'],tail)
        zero=result['scenarios'][0]
        self.assertEqual((zero['metrics']['fees'],zero['metrics']['borrow']),(0,0))
        self.assertGreater(scenario['metrics']['fees'],0)
        self.assertGreater(scenario['metrics']['borrow'],0)
        self.assertGreater(scenario['trades']['closed_trades'],0)

    def test_insolvent_scenarios_not_dropped(self):
        result=run_sensitivity(self.bars,80,25,self.config,Costs(3,10,5,100_000_000),[0,1],[0,1])
        self.assertEqual([s['status'] for s in result['scenarios']],['ok','insolvent','ok','insolvent'])
        for scenario in result['scenarios']:
            if scenario['status']=='insolvent':
                self.assertIn(scenario['error']['stage'],('before_fill','after_fill_or_mark'))
                self.assertLessEqual(scenario['error']['equity'],0)
                self.assertNotIn('metrics',scenario)

    def test_validation_rejects_duplicates_and_missing_open(self):
        for fee,borrow in (([1,1],[1]),([], [1]),([1],[-1])):
            with self.assertRaises(ValueError): run_sensitivity(self.bars,80,25,self.config,self.costs,fee,borrow)
        from dataclasses import replace
        bars=list(self.bars); bars[80]=replace(bars[80],x_open=None)
        with self.assertRaisesRegex(ValueError,'open fills require'):
            run_sensitivity(bars,80,25,replace(self.config,fill_at='open'),self.costs,[1],[1])

    def test_numeric_overflow_is_not_misreported_as_insolvency(self):
        with self.assertRaisesRegex(ValueError,'non-finite equity'):
            run_sensitivity(self.bars,80,25,self.config,Costs(commission_bps=1e308),[1],[0])

    def test_cli_report_and_input_protection(self):
        with tempfile.TemporaryDirectory() as directory:
            out=os.path.join(directory,'report.json')
            proc=subprocess.run([sys.executable,'-m','statarb.sensitivity','--fee-scales','0','1','--borrow-scales','1','--fill-at','open','--output',out],check=True,capture_output=True,text=True)
            result=json.loads(proc.stdout)
            with open(out) as f: self.assertEqual(json.load(f),result)
            self.assertEqual(result['scenario_count'],2)
            self.assertEqual(result['config']['fill_at'],'open')
            self.assertTrue(all(s['status']=='ok' for s in result['scenarios']))
            data=os.path.join(directory,'prices.csv')
            with open(data,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date','x','y']); writer.writerows([[b.date,b.x,b.y] for b in self.bars])
            p=subprocess.run([sys.executable,'-m','statarb.sensitivity','--csv',data,'--output',data],capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            with open(data) as f: self.assertIn('date',f.readline())

if __name__=='__main__': unittest.main()
