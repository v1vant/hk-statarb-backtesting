import csv
from dataclasses import replace
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest
from statarb.core import InsolvencyError
from statarb.data import read_csv, synthetic
from statarb.trades import trade_ledger
from statarb.universe import walk_forward_universe
from statarb.walkforward import walk_forward

class OpenFillTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.test=[Bar('2020-01-06',11,15,x_open=10,y_open=13),
                   Bar('2020-01-07',1,50,x_open=12,y_open=16),
                   Bar('2020-01-08',1,50,x_open=1,y_open=50)]
        self.config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,fill_at='open',max_holding_bars=1)

    def test_entry_intraday_exit_overnight_and_ledger(self):
        rows=backtest(self.test,0,1,self.config,Costs(commission_bps=100),self.history)
        q=1000/23
        self.assertEqual(rows[0]['state'],-1)
        self.assertAlmostEqual(rows[0]['equity_before_trade'],1000)
        self.assertAlmostEqual(rows[0]['equity'],1000-10+q*(1-2))
        self.assertEqual(rows[1]['state'],0)
        self.assertAlmostEqual(rows[1]['equity_before_trade'],1000-10+q*(2-3))
        self.assertAlmostEqual(rows[1]['fees'],q*(12+16)*.01)
        expected=1000-10-q-rows[1]['fees']
        self.assertAlmostEqual(rows[1]['equity'],expected)
        changed=list(self.test); changed[1]=replace(changed[1],x=50,y=1)
        other=backtest(changed,0,1,self.config,Costs(commission_bps=100),self.history)
        self.assertAlmostEqual(other[1]['equity'],expected)
        self.assertEqual(other[1]['exit_reason'],'max_holding')
        trade=trade_ledger(rows)[0]
        self.assertAlmostEqual(trade['entry_equity'],1000)
        self.assertEqual((trade['entry_x_price'],trade['entry_y_price']),(10,13))
        self.assertEqual((trade['end_x_price'],trade['end_y_price']),(12,16))
        self.assertAlmostEqual(trade['net_pnl'],expected-1000)

    def test_entry_is_sized_at_prior_close_not_future_open(self):
        b=[replace(self.test[0],x=10,y=26,x_open=10,y_open=26),self.test[1],self.test[2]]
        result=backtest(b,0,1,self.config,Costs(),self.history)
        self.assertAlmostEqual(result[0]['qx'],1000/23)
        self.assertAlmostEqual(result[0]['qy'],-1000/23)
        self.assertAlmostEqual(result[0]['turnover'],1000/23*36)
        self.assertAlmostEqual(result[0]['equity'],1000)

    def test_insolvency_at_open_is_not_hidden_by_later_recovery(self):
        # At the open, transaction costs exceed all capital; a favorable close
        # would otherwise make the end-of-day mark positive again.
        bars=[replace(self.test[0],x=100,y=1), self.test[1], self.test[2]]
        with self.assertRaises(InsolvencyError) as context:
            backtest(bars,0,1,self.config,Costs(commission_bps=20000),self.history)
        self.assertEqual(context.exception.stage,'after_fill')
        self.assertEqual(context.exception.day,'2020-01-06')
        self.assertLess(context.exception.equity,0)

    def test_split_adjusts_prior_close_sizing_and_existing_positions(self):
        split=[Bar('2020-01-06',5,13,x_open=5,y_open=13,x_split=2),
               Bar('2020-01-07',5,13,x_open=5,y_open=13),
               Bar('2020-01-08',5,13,x_open=5,y_open=13)]
        rows=backtest(split,0,1,replace(self.config,max_holding_bars=None),Costs(),self.history)
        self.assertAlmostEqual(rows[0]['qx'],2*1000/23)
        self.assertAlmostEqual(rows[0]['qy'],-1000/23)
        self.assertAlmostEqual(rows[1]['equity'],1000)
        self.assertEqual(rows[1]['turnover'],0)

    def test_open_requires_positive_prices_on_all_test_days(self):
        changed=list(self.test); changed[1]=replace(changed[1],x_open=None)
        with self.assertRaisesRegex(ValueError,'open fills require'): backtest(changed,0,1,self.config,Costs(),self.history)
        changed[1]=replace(changed[1],x_open=-1)
        with self.assertRaisesRegex(ValueError,'open prices'): backtest(changed,0,1,self.config,Costs(),self.history)
        with self.assertRaises(ValueError): Config(fill_at='midday')
        with self.assertRaisesRegex(ValueError,'open fills require open observations'):
            bars=synthetic(30)
            walk_forward_universe(['X','Y'],[(b.date,[b.x,b.y]) for b in bars],20,5,self.config,Costs())

    def test_synthetic_open_example_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            output=os.path.join(directory,'open.csv')
            proc=subprocess.run([sys.executable,'-m','statarb','--fill-at','open','--walk-forward-bars','63','--output',output],check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(proc.stdout)['fill_at'],'open')
            with open(output,newline='') as f: self.assertEqual(len(list(csv.DictReader(f))),300)

    def test_csv_and_walkforward_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'prices.csv'); output=os.path.join(directory,'out.csv'); ledger=os.path.join(directory,'trades.csv')
            bars=synthetic(120)
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_open','y_open'])
                for i,b in enumerate(bars): w.writerow([b.date,b.x,b.y,'' if i<80 else b.x*1.001,'' if i<80 else b.y*.999])
            self.assertIsNone(read_csv(path)[0].x_open)
            proc=subprocess.run([sys.executable,'-m','statarb','--csv',path,'--formation','80','--lookback','10','--entry','1.2','--fill-at','open','--walk-forward-bars','20','--output',output],check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(proc.stdout)['fill_at'],'open')
            subprocess.run([sys.executable,'-m','statarb.trades','--csv',output,'--output',ledger],check=True,capture_output=True,text=True)
            with open(output,newline='') as f: result=list(csv.DictReader(f))
            with open(ledger,newline='') as f: trades=list(csv.DictReader(f))
            self.assertEqual(len(result),40); self.assertTrue(trades)
            self.assertAlmostEqual(sum(float(t['net_pnl']) for t in trades),float(result[-1]['equity'])-1_000_000)

if __name__=='__main__': unittest.main()
