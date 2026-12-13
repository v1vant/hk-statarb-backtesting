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
from statarb.diagnostics import residual_persistence
from statarb.screen import distance_screen
from statarb.universe import walk_forward_universe
from statarb.portfolio import walk_forward_portfolio
from statarb.nested_universe import nested_universe
from statarb.nested_portfolio import nested_portfolio
from statarb.universe_sensitivity import universe_sensitivity


class ScreenHalfLifeTests(unittest.TestCase):
    def setUp(self):
        a,b=synthetic(130,42),synthetic(130,8)
        self.names=['X','Y','Z','W']
        self.data=[(u.date,[u.x,u.y,v.x,v.y]) for u,v in zip(a,b)]
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.costs=Costs(3,10,5,300)
        self.specs=[dict(id='ratio',strategy='ratio',signal_mode='reversion',lookback=10,entry=1.2,exit=.3)]
        self.candidates=[dict(x='X',y='Y',alpha=10,beta=1.2,distance=.001,status='ok',half_life_bars=12),
                         dict(x='Z',y='W',alpha=10,beta=1.2,distance=.002,status='ok',half_life_bars=3)]
        self.options=dict(screen_method='distance',max_distance=1,max_half_life=5)

    def test_screen_estimate_matches_independent_residual_regression(self):
        result=distance_screen(self.names,self.data[:80])
        pair=next(c for c in result if c['x']=='X' and c['y']=='Y')
        values=[v[1]-pair['alpha']-pair['beta']*v[0] for _,v in self.data[:80]]
        phi,half,status=residual_persistence(values)
        self.assertEqual(pair['persistence_status'],status)
        self.assertAlmostEqual(pair['ar1_phi'],phi)
        self.assertAlmostEqual(pair['half_life_bars'],half)
        constant=[(day,[v[0],2*v[0]]) for day,v in self.data[:80]]
        exact=distance_screen(['X','Y'],constant)[0]
        self.assertEqual(exact['persistence_status'],'zero_variance')
        self.assertIsNone(exact['half_life_bars'])

    def test_filter_across_universe_portfolio_nested_and_sensitivity(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            _,uf,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,**self.options)
            _,_,pf,_=walk_forward_portfolio(self.names,self.data,80,25,self.cfg,self.costs,**self.options)
            _,nf,_=nested_universe(self.names,self.data,80,20,25,self.cfg,self.costs,self.specs,
                                    objective='total_return',min_trades=0,**self.options)
            _,_,npf,_=nested_portfolio(self.names,self.data,80,20,25,self.cfg,self.costs,self.specs,
                                       objective='total_return',min_trades=0,**self.options)
            grid=universe_sensitivity(self.names,self.data,80,25,self.cfg,self.costs,[1],[1],[1],**self.options)
        for pair in (uf[0]['selected'],pf[0]['selected_pairs'][0]['selected'],
                     nf[0]['outer_screen']['selected'],npf[0]['selected_pairs'][0]['selected'],
                     grid['scenarios'][0]['folds'][0]['selected']):
            self.assertEqual((pair['x'],pair['y']),('Z','W'))
        self.assertEqual(grid['max_half_life'],5)
        self.assertEqual(uf[0]['candidates'][0]['half_life_bars'],12)
        with self.assertRaises(ValueError):
            walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,
                                  screen_method='distance',max_half_life=float('nan'))

    def test_lower_bound_and_inclusive_limits_across_runners(self):
        options=dict(screen_method='distance',max_distance=1,min_half_life=5,max_half_life=12)
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            _,uf,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,**options)
            _,_,pf,_=walk_forward_portfolio(self.names,self.data,80,25,self.cfg,self.costs,**options)
            _,nf,_=nested_universe(self.names,self.data,80,20,25,self.cfg,self.costs,self.specs,
                                    objective='total_return',min_trades=0,**options)
            _,_,npf,_=nested_portfolio(self.names,self.data,80,20,25,self.cfg,self.costs,self.specs,
                                       objective='total_return',min_trades=0,**options)
            grid=universe_sensitivity(self.names,self.data,80,25,self.cfg,self.costs,[1],[1],[1],**options)
            at_boundary=dict(options,min_half_life=3,max_half_life=3)
            _,boundary,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,**at_boundary)
            _,empty,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,
                                             **dict(options,min_half_life=13,max_half_life=None))
        for pair in (uf[0]['selected'],pf[0]['selected_pairs'][0]['selected'],nf[0]['outer_screen']['selected'],
                     npf[0]['selected_pairs'][0]['selected'],grid['scenarios'][0]['folds'][0]['selected']):
            self.assertEqual((pair['x'],pair['y']),('X','Y'))
        self.assertEqual(boundary[0]['selected']['half_life_bars'],3)
        self.assertIsNone(empty[0]['selected'])
        self.assertEqual(grid['min_half_life'],5)
        missing=[dict(self.candidates[0],half_life_bars=None),self.candidates[1]]
        with patch('statarb.universe.distance_screen',return_value=missing):
            _,filtered,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,
                                                screen_method='distance',max_distance=1,min_half_life=1)
        self.assertEqual(filtered[0]['selected']['x'],'Z')
        for invalid in (0,-1,float('inf'),True):
            with self.assertRaises(ValueError):
                walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,
                                      screen_method='distance',min_half_life=invalid)
        with self.assertRaisesRegex(ValueError,'must not exceed'):
            walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,
                                  screen_method='distance',min_half_life=6,max_half_life=5)

    def test_filter_is_formation_only_and_cache_is_threshold_independent(self):
        changed=[(day,list(values)) for day,values in self.data]
        changed[80][1][1]*=1.01
        options=dict(screen_method='distance',max_distance=1,max_half_life=100)
        _,first,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,**options)
        _,second,_=walk_forward_universe(self.names,changed,80,25,self.cfg,self.costs,**options)
        self.assertEqual(first[0]['candidates'],second[0]['candidates'])
        self.assertEqual(first[0]['selected'],second[0]['selected'])
        cache={}
        with patch('statarb.universe.distance_screen',return_value=self.candidates) as screen:
            _,loose,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,
                                            screen_method='distance',max_distance=1,max_half_life=20,_screen_cache=cache)
            _,strict,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,
                                             screen_method='distance',max_distance=1,max_half_life=5,_screen_cache=cache)
            self.assertEqual(screen.call_count,2)  # two formation windows, reused across thresholds
        self.assertEqual(loose[0]['selected']['x'],'X')
        self.assertEqual(strict[0]['selected']['x'],'Z')

    def test_cli_records_filter_and_screen_diagnostics(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); daily=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*v] for day,v in self.data)
            cmd=[sys.executable,'-m','statarb.universe','--csv',source,'--screen-method','distance',
                 '--max-distance','1','--max-half-life','100','--min-half-life','.000001','--formation','80','--test-size','25',
                 '--lookback','10','--output',daily,'--report',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(info['max_half_life'],100)
            self.assertEqual(info['min_half_life'],.000001)
            self.assertIn('persistence_status',info['folds'][0]['candidates'][0])
            self.assertTrue(all(f['selected'] is None or f['selected']['half_life_bars']<=100 for f in info['folds']))


if __name__=='__main__': unittest.main()
