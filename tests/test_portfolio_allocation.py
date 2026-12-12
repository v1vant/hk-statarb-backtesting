import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.metadata import SymbolDay
from statarb.portfolio import capped_weights, formation_relative_volatility, walk_forward_portfolio


class PortfolioAllocationTests(unittest.TestCase):
    def setUp(self):
        a,b=synthetic(130,42),synthetic(130,8)
        self.names=['X','Y','Z','W']
        self.rows=[(first.date,[first.x,first.y,second.x,second.y]) for first,second in zip(a,b)]
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.costs=Costs(3,10,5,300)
        self.candidates=[{'x':'X','y':'Y','alpha':10,'beta':1.2,'distance':.001,'status':'ok'},
                         {'x':'Z','y':'W','alpha':10,'beta':1.2,'distance':.002,'status':'ok'}]

    def test_weights_are_inverse_volatility_and_use_only_formation(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            rows,details,folds,_=walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,
                          screen_method='distance',max_distance=1,allocation_method='inverse_volatility')
            changed=[(day,list(values)) for day,values in self.rows]; changed[80][1][1]*=1.01
            _,_,other,_=walk_forward_portfolio(self.names,changed,80,25,self.cfg,self.costs,
                          screen_method='distance',max_distance=1,allocation_method='inverse_volatility')
        first=folds[0]['selected_pairs']; altered=other[0]['selected_pairs']
        self.assertEqual([p['allocation_weight'] for p in first],[p['allocation_weight'] for p in altered])
        v0,v1=[p['formation_volatility'] for p in first]
        self.assertAlmostEqual(first[0]['allocation_weight']/first[1]['allocation_weight'],max(v1,.0001)/max(v0,.0001))
        self.assertAlmostEqual(sum(p['initial_cash'] for p in first),10000)
        self.assertAlmostEqual(sum(p['allocation_weight'] for p in first),1)
        for row in rows:
            self.assertAlmostEqual(row['equity'],sum(p['equity'] for p in details if p['date']==row['date']))

    def test_sleeve_caps_redistribute_or_hold_cash(self):
        for actual,expected in zip(capped_weights([.9,.1],.6),(.6,.4)):
            self.assertAlmostEqual(actual,expected)
        self.assertEqual(capped_weights([.5,.5],.3),[.3,.3])
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            rows,details,folds,_=walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,
                                  screen_method='distance',max_distance=1,max_sleeve_fraction=.3)
        first=folds[0]
        self.assertAlmostEqual(first['reserve_cash'],4000)
        self.assertTrue(all(p['allocation_weight']<=.3 for p in first['selected_pairs']))
        self.assertAlmostEqual(sum(p['initial_cash'] for p in first['selected_pairs'])+first['reserve_cash'],10000)
        for row in rows:
            parts=[p for p in details if p['date']==row['date']]
            self.assertAlmostEqual(row['equity'],sum(p['equity'] for p in parts)+row['reserve_cash'])
            self.assertAlmostEqual(row['cash'],sum(p['cash'] for p in parts)+row['reserve_cash'])
        self.assertAlmostEqual(folds[1]['initial_cash'],rows[24]['equity'])
        for value in (0,-1,1.01,True,float('nan')):
            with self.assertRaises(ValueError):
                walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,
                                       screen_method='distance',max_sleeve_fraction=value)

    def test_split_adjustment_and_floor(self):
        split=[(day,[v[0] if i<40 else v[0]/2,*v[1:]]) for i,(day,v) in enumerate(self.rows)]
        metadata={(day,name):SymbolDay(True,True,1,0,2 if name=='X' and i==40 else 1)
                  for i,(day,_) in enumerate(self.rows) for name in self.names}
        for strategy in ('spread','ratio'):
            plain=formation_relative_volatility(self.names,self.rows[:80],self.candidates[0],None,strategy)
            adjusted=formation_relative_volatility(self.names,split[:80],self.candidates[0],metadata,strategy)
            self.assertAlmostEqual(plain,adjusted)
        for method,floor in (('unknown',.001),('equal',0),('inverse_volatility',float('nan'))):
            with self.assertRaises(ValueError):
                walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,
                                       screen_method='distance',allocation_method=method,volatility_floor=floor)
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            _,_,folds,_=walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,
                                screen_method='distance',max_distance=1,allocation_method='inverse_volatility',volatility_floor=100)
        self.assertEqual([p['allocation_weight'] for p in folds[0]['selected_pairs']],[.5,.5])

    def test_cli_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); out=os.path.join(d,'portfolio.csv')
            pairs=os.path.join(d,'pairs.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*values] for day,values in self.rows)
            cmd=[sys.executable,'-m','statarb.portfolio','--csv',source,'--screen-method','distance','--max-distance','1',
                 '--formation','80','--test-size','25','--lookback','10','--entry','1.2',
                 '--allocation','inverse_volatility','--volatility-floor','.0001',
                 '--output',out,'--pair-daily',pairs,'--report',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(info['allocation_method'],'inverse_volatility')
            self.assertTrue(all(p['formation_volatility'] is not None for f in info['folds'] for p in f['selected_pairs']))


if __name__=='__main__': unittest.main()
