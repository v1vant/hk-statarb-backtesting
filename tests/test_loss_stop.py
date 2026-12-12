import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest
from statarb.nested import prepare_candidates


class TradeLossStopTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,16,x_open=10,y_open=13),
                   Bar('2020-01-07',10,20,x_open=10,y_open=20),
                   Bar('2020-01-08',10,20,x_open=10,y_open=20)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,fill_at='open',max_trade_loss=.1)

    def test_stop_uses_prior_close_and_gap_can_exceed_threshold(self):
        rows=backtest(self.bars,0,1,self.cfg,Costs(),self.history)
        self.assertEqual(rows[0]['state'],-1)
        self.assertEqual(rows[1]['exit_reason'],'trade_loss_stop')
        self.assertAlmostEqual(rows[1]['prior_trade_return'],(rows[0]['equity']/1000)-1)
        self.assertLess(rows[1]['equity'],900)
        altered=[self.bars[0],replace(self.bars[1],y_open=21,y=21),self.bars[2]]
        changed=backtest(altered,0,1,self.cfg,Costs(),self.history)
        self.assertEqual(changed[1]['prior_trade_return'],rows[1]['prior_trade_return'])
        self.assertEqual(changed[1]['exit_reason'],'trade_loss_stop')
        self.assertNotEqual(changed[1]['equity'],rows[1]['equity'])

    def test_entry_fees_count_and_recall_has_priority(self):
        bars=[replace(b,y=13,y_open=13) for b in self.bars]
        cfg=replace(self.cfg,max_trade_loss=.005)
        rows=backtest(bars,0,1,cfg,Costs(commission_bps=100),self.history)
        self.assertEqual(rows[1]['exit_reason'],'trade_loss_stop')
        self.assertAlmostEqual(rows[1]['prior_trade_return'],-.01)
        bars[1]=replace(bars[1],y_recall=True)
        rows=backtest(bars,0,1,cfg,Costs(commission_bps=100),self.history)
        self.assertEqual(rows[1]['exit_reason'],'borrow_recall')

    def test_close_mode_and_invalid_controls(self):
        bars=[replace(self.bars[0],y=13),replace(self.bars[1],y=16),self.bars[2]]
        rows=backtest(bars,0,1,replace(self.cfg,fill_at='close'),Costs(),self.history)
        self.assertEqual(rows[1]['state'],-1)
        self.assertEqual(rows[2]['exit_reason'],'trade_loss_stop')
        for value in (0,1,-.1,True,float('nan')):
            with self.assertRaises(ValueError): replace(self.cfg,max_trade_loss=value)

    def test_candidate_and_cli_report(self):
        spec={'id':'s','strategy':'spread','signal_mode':'reversion','lookback':3,
              'entry':1,'exit':.1,'max_trade_loss':.05}
        self.assertEqual(prepare_candidates([spec],self.cfg)[0][1].max_trade_loss,.05)
        with tempfile.TemporaryDirectory() as d:
            out=os.path.join(d,'out.csv'); report=os.path.join(d,'report.json')
            cmd=[sys.executable,'-m','statarb','--max-trade-loss','.05','--output',out,'--report',report]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as f: self.assertEqual(json.load(f)['config']['max_trade_loss'],.05)


if __name__=='__main__': unittest.main()
