import csv
import math
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest, fit_ols, metrics
from statarb.data import read_csv, synthetic

class CorporateActionTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)

    def test_dividend_long_credit_short_debit_and_ex_day_entry(self):
        bars=[Bar('2020-01-06',10,13,x_dividend=10,y_dividend=10),
              Bar('2020-01-07',9.5,11.7,x_dividend=.5,y_dividend=1.3),
              Bar('2020-01-08',9.5,11.7)]
        rows=backtest(bars,0,1,self.config,Costs(),self.history)
        shares=1000/23
        self.assertEqual(rows[0]['dividend'],0) # bought or sold on the ex-date: no entitlement
        self.assertAlmostEqual(rows[1]['dividend'],shares*.5-shares*1.3)
        self.assertAlmostEqual(rows[1]['equity'],1000)
        self.assertAlmostEqual(metrics(rows,1000)['dividends'],shares*(.5-1.3))

    def test_split_preserves_economics_and_signal_path(self):
        baseline=[Bar('2020-01-06',10,13),Bar('2020-01-07',10,13),Bar('2020-01-08',10,13)]
        split=[baseline[0],Bar('2020-01-07',5,13,x_split=2),Bar('2020-01-08',5,13)]
        for strategy in ('spread','ratio'):
            from dataclasses import replace
            cfg=replace(self.config,strategy=strategy)
            orig=backtest(baseline,0,1,cfg,Costs(),self.history)
            changed=backtest(split,0,1,cfg,Costs(),self.history)
            for a,b in zip(orig,changed):
                self.assertAlmostEqual(a['equity'],b['equity'])
                self.assertEqual(a['state'],b['state'])
                if a['z'] is not None: self.assertAlmostEqual(a['z'],b['z'])
            self.assertAlmostEqual(changed[1]['qx'],orig[1]['qx']*2)
            self.assertEqual(changed[1]['turnover'],orig[1]['turnover'])

    def test_entry_on_split_date_scales_hedge_shares(self):
        baseline=[Bar('2020-01-06',10,13),Bar('2020-01-07',10,13),Bar('2020-01-08',10,13)]
        split=[Bar('2020-01-06',5,13,x_split=2),Bar('2020-01-07',5,13),Bar('2020-01-08',5,13)]
        a=backtest(baseline,0,1,self.config,Costs(),self.history)
        b=backtest(split,0,1,self.config,Costs(),self.history)
        self.assertEqual(a[0]['state'],-1)
        self.assertAlmostEqual(b[0]['qx'],2*a[0]['qx'])
        self.assertAlmostEqual(b[0]['qy'],a[0]['qy'])
        self.assertAlmostEqual(b[0]['turnover'],a[0]['turnover'])
        self.assertAlmostEqual(b[0]['equity'],a[0]['equity'])

    def test_split_and_dividend_same_day_is_per_post_split_share(self):
        bars=[Bar('2020-01-06',10,13),Bar('2020-01-07',4.75,13,x_split=2,x_dividend=.25),Bar('2020-01-08',4.75,13)]
        rows=backtest(bars,0,1,self.config,Costs(),self.history)
        self.assertAlmostEqual(rows[1]['dividend'],2*(1000/23)*.25)
        self.assertAlmostEqual(rows[1]['equity'],1000)

    def test_fit_formation_uses_causal_split_adjustment(self):
        normal=[Bar('2020-01-01',10,30),Bar('2020-01-02',11,32),Bar('2020-01-03',12,34),Bar('2020-01-06',13,36)]
        split=[normal[0],normal[1],Bar('2020-01-03',6,34,x_split=2),Bar('2020-01-06',6.5,36)]
        for left,right in zip(fit_ols(normal),fit_ols(split)):
            self.assertAlmostEqual(left,right)

    def test_cli_walkforward_split_matches_unsplit_economics(self):
        with tempfile.TemporaryDirectory() as directory:
            paths=[os.path.join(directory,name) for name in ('normal.csv','split.csv')]
            bars=synthetic(300)
            for path,split in zip(paths,(False,True)):
                with open(path,'w',newline='') as f:
                    writer=csv.writer(f); writer.writerow(['date','x','y','x_split'])
                    for i,bar in enumerate(bars):
                        writer.writerow([bar.date,bar.x/2 if split and i>=225 else bar.x,bar.y,2 if split and i==225 else 1])
            outputs=[]
            for i,path in enumerate(paths):
                output=os.path.join(directory,f'out{i}.csv')
                subprocess.run([sys.executable,'-m','statarb','--csv',path,'--formation','200',
                                '--walk-forward-bars','50','--entry','1.2','--exit','.3',
                                '--commission-bps','0','--tax-bps','0','--slippage-bps','0',
                                '--borrow-bps','0','--output',output],check=True,capture_output=True,text=True)
                with open(output,newline='') as f: outputs.append(list(csv.DictReader(f)))
            self.assertEqual(len(outputs[0]),100)
            for normal,split in zip(*outputs):
                self.assertEqual(normal['state'],split['state'])
                self.assertAlmostEqual(float(normal['equity']),float(split['equity']))
            self.assertEqual(float(outputs[1][25]['x_split']),2)

    def test_csv_actions_and_invalid_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'prices.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_dividend','y_dividend','x_split','y_split'])
                for i in range(1,4): w.writerow([f'2020-01-0{i}',10,10,.2,0,2 if i==2 else 1,1])
            rows=read_csv(path)
            self.assertEqual((rows[1].x_dividend,rows[1].x_split),(.2,2))
        for bad in (Bar('2020-01-01',10,10,x_split=0),Bar('2020-01-01',10,10,y_dividend=-1),Bar('2020-01-01',10,10,x_dividend=math.nan)):
            with self.assertRaises(ValueError): backtest([bad,*self.history[1:]],0,1,self.config)

if __name__=='__main__': unittest.main()
