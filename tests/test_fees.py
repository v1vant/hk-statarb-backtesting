import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest, metrics
from statarb.fees import TaxRate, TaxSchedule, read_schedule

class FeeScheduleTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,13),Bar('2020-01-07',10,13),Bar('2020-01-08',10,13)]
        self.config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)
        self.schedule=TaxSchedule((TaxRate('2020-01-01',1,10),TaxRate('2020-01-08',20,2)))

    def test_asymmetric_entry_and_exit_rates_effective_on_trade_date(self):
        costs=Costs(commission_bps=2,slippage_bps=3,tax_schedule=self.schedule)
        rows=backtest(self.bars,0,1,self.config,costs,self.history,liquidate=True)
        x=10000/23; y=13000/23
        self.assertAlmostEqual(rows[0]['buy_notional'],x)
        self.assertAlmostEqual(rows[0]['sell_notional'],y)
        self.assertAlmostEqual(rows[0]['tax'],(x+10*y)/10000)
        self.assertAlmostEqual(rows[0]['execution_cost'],.5)
        self.assertAlmostEqual(rows[2]['buy_notional'],y)
        self.assertAlmostEqual(rows[2]['sell_notional'],x)
        self.assertAlmostEqual(rows[2]['tax'],(20*y+2*x)/10000)
        self.assertAlmostEqual(rows[2]['execution_cost'],.5)
        self.assertAlmostEqual(rows[-1]['equity'],1000-sum(r['fees'] for r in rows))
        self.assertAlmostEqual(metrics(rows,1000)['tax'],rows[0]['tax']+rows[2]['tax'])

    def test_fails_closed_on_missing_coverage_and_bad_schedules(self):
        with self.assertRaisesRegex(ValueError,'does not cover'):
            backtest(self.bars,0,1,self.config,Costs(tax_schedule=TaxSchedule((TaxRate('2020-02-01',1,1),))),self.history)
        for entries in ((),(TaxRate('2020-01-01',1,1),TaxRate('2020-01-01',2,2))):
            with self.assertRaises(ValueError): TaxSchedule(entries)
        for day,buy,sell in [('2020-1-01',1,1),('2020-01-01',-1,1),('2020-01-01',1,float('nan'))]:
            with self.assertRaises(ValueError): TaxRate(day,buy,sell)

    def test_future_rate_change_cannot_affect_previous_fills(self):
        altered=TaxSchedule((self.schedule.rates[0],TaxRate('2020-01-08',999,999)))
        first=backtest(self.bars,0,1,self.config,Costs(tax_schedule=self.schedule),self.history,liquidate=True)
        second=backtest(self.bars,0,1,self.config,Costs(tax_schedule=altered),self.history,liquidate=True)
        self.assertEqual(first[:2],second[:2])
        self.assertGreater(second[-1]['fees'],first[-1]['fees'])

    def test_schedule_csv_and_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'schedule.csv'); output=os.path.join(directory,'results.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['effective_date','buy_bps','sell_bps'])
                w.writerow(['2019-01-01',3,5]); w.writerow(['2020-12-01',4,7])
            self.assertEqual(read_schedule(path).at('2020-12-01').sell_bps,7)
            proc=subprocess.run([sys.executable,'-m','statarb','--fee-schedule',path,'--output',output],capture_output=True,text=True,check=True)
            self.assertGreater(json.loads(proc.stdout)['metrics']['tax'],0)
            with open(output,newline='') as f: row=next(csv.DictReader(f))
            self.assertIn('buy_notional',row); self.assertIn('tax',row)
            proc=subprocess.run([sys.executable,'-m','statarb','--fee-schedule',path,'--output',path],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertEqual(read_schedule(path).at('2020-12-01').sell_bps,7)

if __name__=='__main__': unittest.main()
