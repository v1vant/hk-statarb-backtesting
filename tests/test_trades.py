import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest
from statarb.data import synthetic
from statarb.trades import trade_ledger, summarize
from statarb.walkforward import walk_forward
from statarb.universe import walk_forward_universe
from unittest.mock import patch
from dataclasses import replace

class TradeLedgerTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,13),Bar('2020-01-07',4.75,11.7,x_split=2,x_dividend=.25,y_dividend=1.3),Bar('2020-01-08',4.75,11.7)]
        self.config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)

    def test_closed_trade_reconciles_with_equity_including_actions(self):
        rows=backtest(self.bars,0,1,self.config,Costs(commission_bps=100,annual_borrow_bps=252),self.history,liquidate=True)
        trades=trade_ledger(rows)
        self.assertEqual(len(trades),1)
        trade=trades[0]
        self.assertEqual((trade['status'],trade['direction'],trade['holding_bars']),('closed',-1,2))
        self.assertEqual(trade['exit_reason'],'fold_end')
        self.assertAlmostEqual(trade['entry_equity'],1000)
        self.assertAlmostEqual(trade['net_pnl'],rows[-1]['equity']-1000)
        self.assertAlmostEqual(trade['fees'],sum(r['fees'] for r in rows))
        self.assertAlmostEqual(trade['borrow'],sum(r['borrow'] for r in rows))
        self.assertAlmostEqual(trade['dividends'],sum(r['dividend'] for r in rows))
        self.assertAlmostEqual(trade['price_pnl'],trade['net_pnl']+trade['fees']+trade['borrow']-trade['dividends'])
        self.assertEqual(summarize(trades)['closed_trades'],1)

    def test_cost_components_reconcile_and_legacy_missing_is_unknown(self):
        history=[replace(b,x_volume=10000,y_volume=10000) for b in self.history]
        bars=[replace(b,x_volume=10000,y_volume=10000) for b in self.bars]
        costs=Costs(commission_bps=100,tax_bps=50,impact_bps_at_full_volume=100)
        rows=backtest(bars,0,1,self.config,costs,history,liquidate=True)
        trade=trade_ledger(rows)[0]
        self.assertGreater(trade['impact_cost'],0)
        for key in ('tax','execution_cost','impact_cost'):
            self.assertAlmostEqual(trade[key],sum(row[key] for row in rows))
            self.assertAlmostEqual(summarize([trade])['closed_'+key],trade[key])
        self.assertAlmostEqual(trade['fees'],trade['tax']+trade['execution_cost'])
        legacy=[dict(row) for row in rows]
        for row in legacy: row.pop('impact_cost')
        old_trade=trade_ledger(legacy)[0]
        self.assertIsNone(old_trade['impact_cost'])
        self.assertIsNone(summarize([old_trade])['closed_impact_cost'])
        self.assertAlmostEqual(old_trade['fees'],trade['fees'])
        damaged=[dict(row) for row in rows]; damaged[1]['impact_cost']=-1
        with self.assertRaisesRegex(ValueError,'invalid cost component'): trade_ledger(damaged)

    def test_open_trade_is_marked_and_not_treated_as_closed(self):
        bars=[Bar('2020-01-06',10,13),Bar('2020-01-07',10,13),Bar('2020-01-08',10,13)]
        rows=backtest(bars,0,1,self.config,Costs(),self.history)
        trades=trade_ledger(rows)
        self.assertEqual(trades[0]['status'],'open')
        self.assertEqual(trades[0]['exit_reason'],'')
        self.assertEqual(summarize(trades)['closed_trades'],0)
        self.assertEqual(summarize(trades)['open_trades'],1)
        self.assertIsNone(summarize(trades)['win_rate'])
        self.assertAlmostEqual(trades[0]['net_pnl'],rows[-1]['equity']-1000)

    def test_multiple_folds_reconcile_with_final_equity(self):
        rows,_,_=walk_forward(synthetic(180),80,25,Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000,max_holding_bars=8),Costs(3,10,5,300))
        trades=trade_ledger(rows)
        self.assertGreater(len(trades),1)
        self.assertTrue(all(t['status']=='closed' for t in trades))
        self.assertAlmostEqual(sum(t['net_pnl'] for t in trades),rows[-1]['equity']-10000)
        self.assertAlmostEqual(sum(t['fees'] for t in trades),sum(r['fees'] for r in rows))
        self.assertTrue(all(t['fold'] for t in trades))

    def test_universe_cash_folds_and_selected_pair_reconcile(self):
        bars=synthetic(160)
        observations=[(b.date,[b.x,b.y,75+i*.02]) for i,b in enumerate(bars)]
        pair={'x':'X','y':'Y','alpha':10,'beta':1.2,'p_adjusted_bh':.001,'status':'ok'}
        with patch('statarb.universe.screen',side_effect=[[pair],[],[pair],[]]):
            rows,folds,_=walk_forward_universe(['X','Y','Z'],observations,80,20,
                                                Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000),Costs())
        ledger=trade_ledger(rows)
        self.assertTrue(ledger)
        self.assertTrue(all((trade['x'],trade['y'])==('X','Y') for trade in ledger))
        self.assertAlmostEqual(sum(trade['net_pnl'] for trade in ledger),rows[-1]['equity']-10000)
        self.assertTrue(all(trade['status']=='closed' for trade in ledger))
        cash=[row for row in rows if row['fold']==2]
        self.assertTrue(all(row['x_price'] is None for row in cash))

    def test_no_trades_has_no_misleading_win_rate(self):
        rows=backtest(self.bars,0,1,Config(lookback=3,entry=5,exit=.1),Costs(),self.history)
        ledger=trade_ledger(rows)
        self.assertEqual(ledger,[])
        self.assertIsNone(summarize(ledger)['win_rate'])
        self.assertIsNone(summarize(ledger)['profit_factor'])

    def test_reject_corrupt_ledger_and_flat_activity(self):
        rows=backtest(self.bars,0,1,self.config,Costs(),self.history,liquidate=True)
        with self.assertRaises(ValueError): trade_ledger([{}])
        altered=[dict(r) for r in rows]; altered[1]['state']=1
        with self.assertRaisesRegex(ValueError,'reversal'): trade_ledger(altered)
        altered=[dict(r) for r in rows]; altered[0]['turnover']=0
        with self.assertRaisesRegex(ValueError,'entry missing'): trade_ledger(altered)
        altered=[dict(rows[-1])]; altered[0]['fees']=1; altered[0]['turnover']=0
        with self.assertRaisesRegex(ValueError,'while flat'): trade_ledger(altered)

    def test_cli_exports_reconciled_ledger_and_guards_input(self):
        with tempfile.TemporaryDirectory() as directory:
            daily=os.path.join(directory,'daily.csv'); ledger=os.path.join(directory,'trades.csv')
            subprocess.run([sys.executable,'-m','statarb','--entry','1.2','--max-holding-bars','5','--output',daily],check=True,capture_output=True,text=True)
            proc=subprocess.run([sys.executable,'-m','statarb.trades','--csv',daily,'--output',ledger],check=True,capture_output=True,text=True)
            report=json.loads(proc.stdout)
            with open(ledger,newline='') as f: rows=list(csv.DictReader(f))
            self.assertGreater(len(rows),0)
            self.assertEqual(report['summary']['closed_trades'],sum(r['status']=='closed' for r in rows))
            proc=subprocess.run([sys.executable,'-m','statarb.trades','--csv',daily,'--output',daily],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            with open(daily) as f: self.assertIn('x_price',f.readline())

if __name__=='__main__': unittest.main()
