import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest
from statarb.nested import nested_walk_forward, prepare_candidates
from statarb.data import synthetic


class TakeProfitTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,10,x_open=10,y_open=13),
                   Bar('2020-01-07',10,14,x_open=10,y_open=14),
                   Bar('2020-01-08',10,14,x_open=10,y_open=14)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,fill_at='open',take_profit=.1)

    def test_target_uses_prior_close_and_gap_changes_realized_profit(self):
        rows=backtest(self.bars,0,1,self.cfg,Costs(),self.history)
        self.assertEqual(rows[0]['state'],-1)
        self.assertGreater(rows[0]['equity'],1100)
        self.assertEqual(rows[1]['exit_reason'],'take_profit')
        self.assertAlmostEqual(rows[1]['prior_trade_return'],rows[0]['equity']/1000-1)
        self.assertLess(rows[1]['equity'],1000)  # exit gap can erase the gain
        altered=list(self.bars); altered[1]=replace(altered[1],y=15,y_open=15)
        other=backtest(altered,0,1,self.cfg,Costs(),self.history)
        self.assertEqual(rows[1]['prior_trade_return'],other[1]['prior_trade_return'])
        self.assertEqual(other[1]['exit_reason'],'take_profit')
        self.assertNotEqual(rows[1]['equity'],other[1]['equity'])

    def test_recall_and_fold_end_take_priority(self):
        bars=list(self.bars); bars[1]=replace(bars[1],y_recall=True)
        self.assertEqual(backtest(bars,0,1,self.cfg,Costs(),self.history)[1]['exit_reason'],'borrow_recall')
        bars=[replace(self.bars[0],y=13),replace(self.bars[1],y=10,y_open=13),self.bars[2]]
        self.assertEqual(backtest(bars,0,1,self.cfg,Costs(),self.history,liquidate=True)[-1]['exit_reason'],'fold_end')

    def test_fees_reduce_gain_and_invalid_targets(self):
        free=backtest(self.bars,0,1,self.cfg,Costs(),self.history)
        costly=backtest(self.bars,0,1,self.cfg,Costs(commission_bps=100),self.history)
        self.assertAlmostEqual(free[1]['prior_trade_return']-costly[1]['prior_trade_return'],.01)
        for value in (0,-1,True,float('nan'),float('inf')):
            with self.assertRaises(ValueError): replace(self.cfg,take_profit=value)
        self.assertEqual(replace(self.cfg,take_profit=2).take_profit,2)

    def test_nested_candidate_uses_profit_target_out_of_sample(self):
        spec={'id':'r','strategy':'ratio','signal_mode':'reversion','lookback':10,
              'entry':1.2,'exit':.3,'take_profit':.00001}
        rows,folds,_=nested_walk_forward(synthetic(150),80,20,25,Config(initial_cash=10000),Costs(),
                                          [spec],objective='total_return',min_trades=0)
        self.assertTrue(all(f['selected']=='r' for f in folds))
        self.assertTrue(any(r['exit_reason']=='take_profit' for r in rows))

    def test_candidate_and_cli_report(self):
        spec={'id':'s','strategy':'spread','signal_mode':'reversion','lookback':3,
              'entry':1,'exit':.1,'take_profit':.05}
        self.assertEqual(prepare_candidates([spec],self.cfg)[0][1].take_profit,.05)
        with tempfile.TemporaryDirectory() as d:
            output=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            cmd=[sys.executable,'-m','statarb','--take-profit','.05','--output',output,'--report',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(info['config']['take_profit'],.05)


if __name__=='__main__': unittest.main()
