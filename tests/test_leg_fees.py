import csv
from dataclasses import asdict
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest, metrics
from statarb.data import synthetic
from statarb.fees import TaxRate, TaxSchedule
from statarb.sensitivity import scale_costs
from statarb.universe import walk_forward_universe

class LegFeeTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,13),Bar('2020-01-07',10,13),Bar('2020-01-08',10,13)]
        self.config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)
        self.x=TaxSchedule((TaxRate('2020-01-01',2,7),TaxRate('2020-01-08',5,11)))
        self.y=TaxSchedule((TaxRate('2020-01-01',3,20),TaxRate('2020-01-08',4,6)))

    def test_per_leg_entry_exit_costs_and_reconciliation(self):
        costs=Costs(commission_bps=2,slippage_bps=3,x_tax_schedule=self.x,y_tax_schedule=self.y)
        rows=backtest(self.bars,0,1,self.config,costs,self.history,liquidate=True)
        x=10000/23; y=13000/23
        self.assertAlmostEqual(rows[0]['tax_x'],x*2/10000)
        self.assertAlmostEqual(rows[0]['tax_y'],y*20/10000)
        self.assertAlmostEqual(rows[2]['tax_x'],x*11/10000)
        self.assertAlmostEqual(rows[2]['tax_y'],y*4/10000)
        for r in rows:
            self.assertAlmostEqual(r['tax'],r['tax_x']+r['tax_y'])
            self.assertAlmostEqual(r['fees'],r['tax']+r['execution_cost'])
        self.assertAlmostEqual(rows[-1]['equity'],1000-sum(r['fees'] for r in rows))
        self.assertAlmostEqual(metrics(rows,1000)['tax_x'],sum(r['tax_x'] for r in rows))

    def test_fallback_precedence_and_coverage(self):
        common=TaxSchedule((TaxRate('2020-01-01',8,9),))
        costs=Costs(tax_bps=15,tax_schedule=common,x_tax_schedule=self.x)
        self.assertEqual(costs.tax_rates('2020-01-06','x'),(2,7))
        self.assertEqual(costs.tax_rates('2020-01-06','y'),(8,9))
        self.assertEqual(Costs(tax_bps=15,x_tax_schedule=self.x).tax_rates('2020-01-06','y'),(15,15))
        late=TaxSchedule((TaxRate('2020-02-01',1,1),))
        with self.assertRaisesRegex(ValueError,'does not cover'):
            backtest(self.bars,0,1,self.config,Costs(x_tax_schedule=late),self.history)
        # An unused common schedule does not restrict two covered leg overrides.
        rows=backtest(self.bars,0,1,self.config,Costs(tax_schedule=late,x_tax_schedule=self.x,y_tax_schedule=self.y),self.history)
        self.assertEqual(len(rows),3)
        with self.assertRaises(ValueError): Costs(x_tax_schedule=self.x).rate
        with self.assertRaises(ValueError): Costs(x_tax_schedule=self.x).trade_costs('2020-01-06',1,2,3)

    def test_fee_grid_scales_each_schedule_and_universe_refuses_fixed_legs(self):
        base=Costs(commission_bps=2,annual_borrow_bps=100,x_tax_schedule=self.x,y_tax_schedule=self.y)
        costs=scale_costs(base,2,.5)
        self.assertEqual(costs.tax_rates('2020-01-06','x'),(4,14))
        self.assertEqual(costs.tax_rates('2020-01-06','y'),(6,40))
        self.assertEqual(costs.annual_borrow_bps,50)
        bars=synthetic(30)
        with self.assertRaisesRegex(ValueError,'fixed leg-specific'):
            walk_forward_universe(['X','Y'],[(b.date,[b.x,b.y]) for b in bars],20,5,Config(),base)

    def test_both_cli_commands_record_and_use_schedules(self):
        with tempfile.TemporaryDirectory() as directory:
            xp=os.path.join(directory,'x.csv'); yp=os.path.join(directory,'y.csv'); daily=os.path.join(directory,'daily.csv'); grid=os.path.join(directory,'grid.json')
            for path,rate in ((xp,10),(yp,0)):
                with open(path,'w',newline='') as f:
                    w=csv.writer(f); w.writerow(['effective_date','buy_bps','sell_bps']); w.writerow(['2019-01-01',rate,rate])
            cmd=[sys.executable,'-m','statarb','--fee-schedule-x',xp,'--fee-schedule-y',yp,'--output',daily]
            result=json.loads(subprocess.run(cmd,check=True,capture_output=True,text=True).stdout)
            self.assertEqual(result['costs']['x_tax_schedule']['rates'][0]['buy_bps'],10)
            self.assertGreater(result['metrics']['tax_x'],0)
            self.assertEqual(result['metrics']['tax_y'],0)
            cmd=[sys.executable,'-m','statarb.sensitivity','--fee-schedule-x',xp,'--fee-schedule-y',yp,'--fee-scales','1','--borrow-scales','0','--output',grid]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(grid) as f: report=json.load(f)
            self.assertEqual(len(report['fee_schedule_x_sha256']),64)
            self.assertEqual(report['scenarios'][0]['metrics']['tax_y'],0)
            self.assertGreater(report['scenarios'][0]['metrics']['tax_x'],0)
            cmd=[sys.executable,'-m','statarb','--fee-schedule-x',xp,'--output',xp]
            self.assertNotEqual(subprocess.run(cmd,capture_output=True,text=True).returncode,0)
            with open(xp) as f: self.assertIn('effective_date',f.readline())

if __name__=='__main__': unittest.main()
