import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest
from statarb.nested import prepare_candidates


class RobustSignalTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar(f'2020-01-0{i+1}',10,10+spread) for i,spread in enumerate([0,0,1,2,10])]
        self.test=[Bar('2020-01-06',10,20),Bar('2020-01-07',10,11),Bar('2020-01-08',10,11)]
        self.cfg=Config(lookback=5,entry=2.5,exit=.5,initial_cash=1000)

    def test_known_median_mad_and_different_signal(self):
        standard=backtest(self.test,0,1,self.cfg,Costs(),self.history)
        robust=backtest(self.test,0,1,replace(self.cfg,signal_scale='mad'),Costs(),self.history)
        self.assertLess(standard[0]['z'],2.5)
        self.assertEqual(standard[0]['state'],0)
        self.assertAlmostEqual(robust[0]['z'],9/1.482602218505602)
        self.assertEqual(robust[0]['state'],-1)
        momentum=backtest(self.test,0,1,replace(self.cfg,signal_scale='mad',signal_mode='momentum'),Costs(),self.history)
        self.assertEqual(momentum[0]['state'],1)

    def test_zero_mad_no_signal_and_causal(self):
        zero=[replace(bar,y=11 if i<4 else 12) for i,bar in enumerate(self.history)]
        result=backtest(self.test,0,1,replace(self.cfg,signal_scale='mad'),Costs(),zero)
        self.assertIsNone(result[0]['z'])
        self.assertEqual(result[0]['state'],0)
        original=backtest(self.test,0,1,replace(self.cfg,signal_scale='mad'),Costs(),self.history)
        altered=[replace(self.test[0],y=21),*self.test[1:]]
        revised=backtest(altered,0,1,replace(self.cfg,signal_scale='mad'),Costs(),self.history)
        for key in ('z','state','qx','qy','sizing_x','sizing_y'):
            self.assertEqual(original[0][key],revised[0][key])
        with self.assertRaises(ValueError): replace(self.cfg,signal_scale='invalid')

    def test_candidate_override_and_cli(self):
        spec={'id':'robust','strategy':'spread','signal_mode':'reversion','lookback':5,
              'entry':2.5,'exit':.5,'signal_scale':'mad'}
        self.assertEqual(prepare_candidates([spec],self.cfg)[0][1].signal_scale,'mad')
        with tempfile.TemporaryDirectory() as d:
            output=os.path.join(d,'out.csv'); report=os.path.join(d,'report.json')
            proc=subprocess.run([sys.executable,'-m','statarb','--signal-scale','mad','--output',output,
                                 '--report',report],capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads(proc.stdout)['signal_scale'],'mad')
            with open(report) as f: self.assertEqual(json.load(f)['config']['signal_scale'],'mad')


if __name__=='__main__': unittest.main()
