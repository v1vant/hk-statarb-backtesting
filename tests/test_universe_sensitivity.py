import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from statarb import Config, Costs, metrics
from statarb.data import synthetic
from statarb.fees import TaxRate, TaxSchedule
from statarb.metadata import SymbolDay
from statarb.screen import distance_screen
from statarb.universe_sensitivity import universe_sensitivity
from statarb.universe import walk_forward_universe


class UniverseSensitivityTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(130)
        self.names=['X','Y']
        self.data=[(b.date,[b.x,b.y]) for b in self.bars]
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.costs=Costs(commission_bps=3,annual_borrow_bps=300,impact_bps_at_full_volume=50)
        self.metadata={(day,name):SymbolDay(True,True,1,0,1,volume=10000)
                       for day,_ in self.data for name in self.names}
        self.fees={'X':TaxSchedule((TaxRate('2019-01-01',2,4),)),
                   'Y':TaxSchedule((TaxRate('2019-01-01',6,8),))}

    def test_grid_reruns_and_reuses_screens_only(self):
        with patch('statarb.universe.distance_screen',wraps=distance_screen) as screen:
            report=universe_sensitivity(self.names,self.data,80,25,self.config,self.costs,[1,10],[0,1],[0,1],
                                        metadata=self.metadata,symbol_fees=self.fees,screen_method='distance',max_distance=1)
        self.assertEqual(report['scenario_count'],8)
        self.assertEqual(screen.call_count,2)
        self.assertTrue(all(s['status']=='ok' for s in report['scenarios']))
        zero=next(s for s in report['scenarios'] if (s['capital_scale'],s['fee_scale'],s['borrow_scale'])==(1,0,0))
        charged=next(s for s in report['scenarios'] if (s['capital_scale'],s['fee_scale'],s['borrow_scale'])==(1,1,1))
        larger=next(s for s in report['scenarios'] if (s['capital_scale'],s['fee_scale'],s['borrow_scale'])==(10,1,1))
        self.assertEqual(zero['metrics']['fees'],0)
        self.assertEqual(zero['metrics']['borrow'],0)
        self.assertGreater(charged['metrics']['impact_cost'],0)
        self.assertGreater(charged['metrics']['borrow'],0)
        self.assertGreater(larger['metrics']['impact_cost']/larger['initial_cash'],charged['metrics']['impact_cost']/charged['initial_cash'])
        self.assertEqual(report['base_symbol_fees']['Y']['rates'][0]['sell_bps'],8)
        self.assertEqual(charged['folds'][0]['selected'],zero['folds'][0]['selected'])
        direct,folds,_=walk_forward_universe(self.names,self.data,80,25,self.config,self.costs,
                                             metadata=self.metadata,symbol_fees=self.fees,
                                             screen_method='distance',max_distance=1)
        self.assertEqual(charged['metrics'],metrics(direct,10000))
        self.assertEqual(charged['folds'],folds)

    def test_validation_and_insolvencies_visible(self):
        for capital,fee,borrow in (([0],[1],[1]),([1,1],[1],[1]),([1],[-1],[1]),([1],[1],[float('nan')]),([1+i/100 for i in range(101)],[1],[1])):
            with self.assertRaises(ValueError):
                universe_sensitivity(self.names,self.data,80,25,self.config,self.costs,capital,fee,borrow,screen_method='distance')
        high=Costs(annual_borrow_bps=100_000_000)
        report=universe_sensitivity(self.names,self.data,80,25,self.config,high,[1],[1],[0,1],screen_method='distance',max_distance=1)
        self.assertEqual(report['scenarios'][0]['status'],'ok')
        self.assertEqual(report['scenarios'][1]['status'],'insolvent')
        self.assertIn('date',report['scenarios'][1]['error'])

    def test_cli_distance_and_input_guard(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'wide.csv'); output=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*v] for day,v in self.data)
            cmd=[sys.executable,'-m','statarb.universe_sensitivity','--csv',source,'--formation','80',
                 '--test-size','25','--lookback','10','--entry','1.2','--screen-method','distance',
                 '--max-distance','1','--capital-scales','1','2','--fee-scales','1','--borrow-scales','1',
                 '--end-date',self.data[-1][0],'--output',output]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(output) as f: report=json.load(f)
            self.assertEqual(report['scenario_count'],2)
            self.assertEqual(report['input_end'],self.data[-1][0])
            self.assertEqual(len(report['input_sha256']),64)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[source],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
