import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest
from statarb.nested import prepare_candidates


class EntryImbalanceTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,13,x_open=10,y_open=13),
                   Bar('2020-01-07',10,13,x_open=10,y_open=13),
                   Bar('2020-01-08',10,13,x_open=10,y_open=13)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,lot_x=10,lot_y=10)

    def test_lot_rounded_imbalance_gates_entire_entry(self):
        limited=backtest(self.bars,0,1,replace(self.cfg,max_entry_imbalance=.1),Costs(),self.history)
        self.assertAlmostEqual(limited[0]['entry_imbalance'],120/920)
        self.assertEqual(limited[0]['reject_reason'],'entry_imbalance')
        self.assertEqual((limited[0]['state'],limited[0]['turnover']),(0,0))
        permitted=backtest(self.bars,0,1,replace(self.cfg,max_entry_imbalance=.14),Costs(),self.history)
        self.assertEqual((permitted[0]['qx'],permitted[0]['qy']),(40,-40))
        self.assertAlmostEqual(permitted[0]['entry_imbalance'],120/920)

    def test_sizing_prices_not_future_fill_control_the_decision(self):
        cfg=replace(self.cfg,fill_at='open',max_entry_imbalance=.14)
        baseline=backtest(self.bars,0,1,cfg,Costs(),self.history)
        changed=[replace(self.bars[0],y_open=30,y=31),*self.bars[1:]]
        other=backtest(changed,0,1,cfg,Costs(),self.history)
        self.assertEqual(baseline[0]['entry_imbalance'],other[0]['entry_imbalance'])
        self.assertEqual(baseline[0]['state'],other[0]['state'])
        self.assertNotEqual(baseline[0]['equity'],other[0]['equity'])

    def test_ratio_neutrality_negative_beta_and_invalid_limits(self):
        cfg=replace(self.cfg,strategy='ratio',lot_x=None,lot_y=None,max_entry_imbalance=0)
        rows=backtest(self.bars,0,1,cfg,Costs(),self.history)
        self.assertEqual(rows[0]['state'],-1)
        self.assertLess(rows[0]['entry_imbalance'],1e-12)
        rows=backtest(self.bars,0,-1,replace(self.cfg,max_entry_imbalance=.99),Costs(),self.history)
        self.assertEqual(rows[0]['reject_reason'],'entry_imbalance')
        self.assertEqual(rows[0]['entry_imbalance'],1)
        for value in (-.1,1.1,True,float('nan')):
            with self.assertRaises(ValueError): replace(self.cfg,max_entry_imbalance=value)

    def test_cli_and_nested_candidate_record_limit(self):
        spec={'id':'s','strategy':'spread','signal_mode':'reversion','lookback':3,'entry':1,'exit':.1,
              'max_entry_imbalance':.1}
        self.assertEqual(prepare_candidates([spec],self.cfg)[0][1].max_entry_imbalance,.1)
        with tempfile.TemporaryDirectory() as d:
            out=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            cmd=[sys.executable,'-m','statarb','--max-entry-imbalance','.1','--output',out,'--report',report]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as f: self.assertEqual(json.load(f)['config']['max_entry_imbalance'],.1)


if __name__=='__main__': unittest.main()
