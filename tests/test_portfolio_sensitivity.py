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
from statarb.metadata import SymbolDay
from statarb.portfolio import walk_forward_portfolio
from statarb.universe_sensitivity import universe_sensitivity


class PortfolioSensitivityTests(unittest.TestCase):
    def setUp(self):
        a,b=synthetic(130,42),synthetic(130,8)
        self.names=['X','Y','Z','W']
        self.rows=[(first.date,[first.x,first.y,second.x,second.y]) for first,second in zip(a,b)]
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.costs=Costs(commission_bps=3,annual_borrow_bps=300,impact_bps_at_full_volume=100)
        self.metadata={(day,name):SymbolDay(True,True,1,0,1,volume=10000) for day,_ in self.rows for name in self.names}
        self.candidates=[{'x':'X','y':'Y','alpha':10,'beta':1.2,'distance':.001,'status':'ok'},
                         {'x':'Z','y':'W','alpha':10,'beta':1.2,'distance':.002,'status':'ok'}]

    def test_portfolio_scenarios_match_direct_run_and_reuse_screens(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates) as screen:
            report=universe_sensitivity(self.names,self.rows,80,25,self.config,self.costs,[1,10],[1],[1],
                         metadata=self.metadata,screen_method='distance',max_distance=1,
                         portfolio_pairs=2,allocation_method='inverse_volatility')
            self.assertEqual(screen.call_count,2)
            direct,details,folds,_=walk_forward_portfolio(self.names,self.rows,80,25,self.config,self.costs,
                         metadata=self.metadata,screen_method='distance',max_distance=1,
                         max_pairs=2,allocation_method='inverse_volatility')
        self.assertEqual(report['engine'],'portfolio')
        self.assertEqual(report['allocation_method'],'inverse_volatility')
        self.assertEqual(report['scenarios'][0]['metrics'],metrics(direct,10000))
        self.assertEqual(report['scenarios'][0]['folds'],folds)
        self.assertAlmostEqual(report['scenarios'][0]['trades']['closed_net_pnl'],direct[-1]['equity']-10000)
        small,large=report['scenarios']
        self.assertGreater(small['metrics']['impact_cost'],0)
        self.assertGreater(large['metrics']['impact_cost']/large['initial_cash'],small['metrics']['impact_cost']/small['initial_cash'])
        self.assertEqual(len(details),100)

    def test_one_pair_metrics_match_existing_universe_grid(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            regular=universe_sensitivity(self.names,self.rows,80,25,self.config,self.costs,[1],[1],[1],
                                        metadata=self.metadata,screen_method='distance',max_distance=1)
            portfolio=universe_sensitivity(self.names,self.rows,80,25,self.config,self.costs,[1],[1],[1],
                                          metadata=self.metadata,screen_method='distance',max_distance=1,portfolio_pairs=1)
        self.assertEqual(regular['scenarios'][0]['metrics'],portfolio['scenarios'][0]['metrics'])
        with self.assertRaises(ValueError):
            universe_sensitivity(self.names,self.rows,80,25,self.config,self.costs,[1],[1],[1],portfolio_pairs=0)
        with self.assertRaisesRegex(ValueError,'requires portfolio_pairs'):
            universe_sensitivity(self.names,self.rows,80,25,self.config,self.costs,[1],[1],[1],allocation_method='inverse_volatility')

    def test_insolvent_sleeve_is_identified(self):
        high=Costs(annual_borrow_bps=100_000_000)
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            report=universe_sensitivity(self.names,self.rows,80,25,self.config,high,[1],[1],[0,1],
                                        screen_method='distance',max_distance=1,portfolio_pairs=2)
        self.assertEqual(report['scenarios'][0]['status'],'ok')
        failed=report['scenarios'][1]
        self.assertEqual(failed['status'],'insolvent')
        self.assertIn(failed['error']['pair_id'],('1:1','1:2'))
        self.assertIn((failed['error']['x'],failed['error']['y']),(('X','Y'),('Z','W')))
        self.assertEqual(failed['error']['fold'],1)

    def test_cli_portfolio_mode_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'wide.csv'); output=os.path.join(d,'sensitivity.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*values] for day,values in self.rows)
            cmd=[sys.executable,'-m','statarb.universe_sensitivity','--csv',source,'--formation','80',
                 '--test-size','25','--lookback','10','--entry','1.2','--screen-method','distance','--max-distance','1',
                 '--portfolio-pairs','2','--pair-selection','max_cardinality','--allocation','inverse_volatility','--max-sleeve-fraction','.3','--capital-scales','1','2',
                 '--fee-scales','1','--borrow-scales','1','--output',output]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(output) as f: data=json.load(f)
            self.assertEqual((data['engine'],data['portfolio_pairs'],data['allocation_method']),('portfolio',2,'inverse_volatility'))
            self.assertEqual(data['scenario_count'],2)
            self.assertEqual(data['pair_selection'],'max_cardinality')
            self.assertEqual(data['max_sleeve_fraction'],.3)
            self.assertTrue(all(s['folds'][0]['reserve_cash']>0 for s in data['scenarios']))
            self.assertTrue(all(len(s['folds'][0]['selected_pairs'])==2 for s in data['scenarios']))
            self.assertNotEqual(subprocess.run(cmd[:-1]+[source],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
