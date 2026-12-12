import csv
from dataclasses import replace
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest
from statarb.data import synthetic
from statarb.trades import trade_ledger
from statarb.walkforward import walk_forward

class RelativeMomentumTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar(f'2020-01-0{i}',10,10 if i<5 else 13) for i in range(1,6)]
        self.test=[Bar(f'2020-01-{i:02d}',10,y) for i,y in enumerate([13,10,10,10],6)]
        self.cfg=Config(lookback=5,entry=1.1,exit=.1,initial_cash=1000)

    def test_both_models_trade_opposite_directions_from_reversion(self):
        for strategy in ('spread','ratio'):
            for negative in (False,True):
                history=self.history if not negative else [replace(b,y=20-b.y) for b in self.history]
                bars=self.test if not negative else [replace(b,y=20-b.y) for b in self.test]
                cfg=replace(self.cfg,strategy=strategy)
                rev=backtest(bars,0,1,cfg,Costs(commission_bps=100),history)
                mom=backtest(bars,0,1,replace(cfg,signal_mode='momentum'),Costs(commission_bps=100),history)
                self.assertEqual(rev[0]['state'],1 if negative else -1)
                self.assertEqual(mom[0]['state'],-1 if negative else 1)
                self.assertAlmostEqual(rev[0]['turnover'],mom[0]['turnover'])
                self.assertAlmostEqual(rev[0]['fees'],mom[0]['fees'])
                self.assertEqual(mom[2]['state'],0)
                self.assertEqual(mom[2]['exit_reason'],'signal')

    def test_momentum_stop_is_causal_and_takes_priority_on_gap(self):
        bars=[replace(self.test[0],y=2),*self.test[1:]]
        cfg=replace(self.cfg,signal_mode='momentum',stop_z=1.5)
        rows=backtest(bars,0,1,cfg,Costs(),self.history)
        self.assertEqual(rows[0]['state'],1)
        self.assertEqual(rows[1]['state'],0)
        self.assertEqual(rows[1]['exit_reason'],'z_stop')
        changed=list(bars); changed[1]=replace(changed[1],y=5)
        other=backtest(changed,0,1,cfg,Costs(),self.history)
        self.assertEqual(rows[1]['z'],other[1]['z'])
        self.assertEqual(other[1]['exit_reason'],'z_stop')

    def test_momentum_short_leg_respects_availability(self):
        bars=[replace(b,x_shortable=False) for b in self.test]
        momentum=backtest(bars,0,1,replace(self.cfg,signal_mode='momentum'),Costs(),self.history)
        reversion=backtest(bars,0,1,self.cfg,Costs(),self.history)
        self.assertEqual(momentum[0]['reject_reason'],'short_unavailable')
        self.assertEqual(momentum[0]['state'],0)
        self.assertEqual(reversion[0]['state'],-1)  # y, not x, is short

    def test_short_momentum_stop_on_adverse_gap(self):
        history=[replace(b,y=20-b.y) for b in self.history]
        bars=[replace(self.test[0],y=18),*self.test[1:]]
        rows=backtest(bars,0,1,replace(self.cfg,signal_mode='momentum',stop_z=1.5),Costs(),history)
        self.assertEqual(rows[0]['state'],-1)
        self.assertEqual(rows[1]['exit_reason'],'z_stop')
        self.assertEqual(rows[1]['state'],0)

    def test_walkforward_and_trade_ledger(self):
        config=replace(self.cfg,signal_mode='momentum',max_holding_bars=5)
        rows,folds,_=walk_forward(synthetic(150),80,25,config,Costs(3,10,5,300))
        trades=trade_ledger(rows)
        self.assertTrue(trades)
        self.assertAlmostEqual(sum(t['net_pnl'] for t in trades),rows[-1]['equity']-1000)
        self.assertTrue(all(t['status']=='closed' for t in trades))
        with self.assertRaises(ValueError): replace(config,signal_mode='invalid')

    def test_command_line_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            for strategy in ('spread','ratio'):
                out=os.path.join(directory,strategy+'.csv')
                result=subprocess.run([sys.executable,'-m','statarb','--strategy',strategy,'--signal-mode','momentum','--walk-forward-bars','63','--output',out],check=True,capture_output=True,text=True)
                self.assertEqual(json.loads(result.stdout)['signal_mode'],'momentum')
                with open(out,newline='') as f: rows=list(csv.DictReader(f))
                self.assertEqual(len(rows),300)
                self.assertTrue(any(float(row['turnover'])>0 for row in rows))
                self.assertEqual(rows[-1]['state'],'0')

if __name__=='__main__': unittest.main()
