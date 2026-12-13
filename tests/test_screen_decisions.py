import copy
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
from statarb.portfolio import walk_forward_portfolio
from statarb.universe import walk_forward_universe


class ScreenDecisionTests(unittest.TestCase):
    def setUp(self):
        a,b=synthetic(105,42),synthetic(105,8); self.names=['X','Y','Z','W','V']
        self.data=[(u.date,[u.x,u.y,v.x,v.y,75+i*.03]) for i,(u,v) in enumerate(zip(a,b))]
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        def candidate(x,y,score,half=3,beta=1,status='ok'):
            return dict(x=x,y=y,alpha=10,beta=beta,distance=score,half_life_bars=half,status=status)
        self.candidates=[candidate('X','Y',.001),candidate('X','Z',.002),
                         candidate('X','W',2,beta=0),candidate('X','V',None,status='failed: fit'),
                         candidate('Y','Z',.003,half=None),candidate('Y','W',.004,half=.5),
                         candidate('Y','V',.005,half=10),candidate('Z','W',2),candidate('Z','V',.006)]
        self.options=dict(screen_method='distance',max_distance=1,min_half_life=1,max_half_life=5)

    def test_reasons_ranks_and_selection_do_not_mutate_cached_results(self):
        source=copy.deepcopy(self.candidates); cache={}
        with patch('statarb.universe.distance_screen',return_value=self.candidates) as screen:
            _,folds,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,Costs(),_screen_cache=cache,**self.options)
            _,_,portfolio,_=walk_forward_portfolio(self.names,self.data,80,25,self.cfg,Costs(),
                                                     max_pairs=2,_screen_cache=cache,**self.options)
            self.assertEqual(screen.call_count,1)
        self.assertEqual(self.candidates,source)
        info={(c['x'],c['y']):c for c in folds[0]['candidates']}
        self.assertEqual(info[('X','Y')]['selection_status'],'selected')
        self.assertEqual(info[('X','Y')]['eligible_rank'],1)
        self.assertEqual(info[('X','Z')]['selection_status'],'not_selected')
        self.assertEqual(info[('X','Z')]['selection_reason'],'lower_rank')
        self.assertEqual(info[('X','Z')]['eligible_rank'],2)
        self.assertEqual(info[('X','W')]['eligibility_reasons'],['invalid_hedge_ratio','screen_score_above_threshold'])
        self.assertEqual(info[('X','V')]['eligibility_reasons'],['screen_failed'])
        self.assertEqual(info[('Y','Z')]['eligibility_reasons'],['half_life_undefined'])
        self.assertEqual(info[('Y','W')]['eligibility_reasons'],['half_life_below_min'])
        self.assertEqual(info[('Y','V')]['eligibility_reasons'],['half_life_above_max'])
        self.assertEqual(info[('Z','W')]['eligibility_reasons'],['screen_score_above_threshold'])
        self.assertFalse(info[('Z','W')]['eligible'])
        self.assertIsNone(info[('Z','W')]['eligible_rank'])
        pinfo={(c['x'],c['y']):c for c in portfolio[0]['screen_candidates']}
        self.assertEqual(pinfo[('X','Z')]['selection_reason'],'symbol_overlap')
        self.assertEqual(pinfo[('X','Z')]['selection_conflicts'],[{'x':'X','y':'Y','eligible_rank':1}])
        self.assertEqual(pinfo[('Z','V')]['selection_status'],'selected')
        self.assertEqual(info[('Z','V')]['selection_status'],'not_selected')
        self.assertEqual([p['selected']['selection_status'] for p in portfolio[0]['selected_pairs']],['selected','selected'])

    def test_greedy_pair_limit_explains_later_candidates(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            _,_,folds,_=walk_forward_portfolio(self.names,self.data,80,25,self.cfg,Costs(),
                                               max_pairs=1,**self.options)
        decisions={(c['x'],c['y']):c for c in folds[0]['screen_candidates']}
        self.assertEqual(decisions[('X','Z')]['selection_reason'],'pair_limit_reached')
        self.assertEqual(decisions[('Z','V')]['selection_reason'],'pair_limit_reached')
        self.assertEqual(decisions[('Z','V')]['selection_conflicts'],[])
        self.assertEqual(decisions[('X','W')]['selection_reason'],'screen_ineligible')

    def test_cli_exposes_decisions(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); daily=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*values] for day,values in self.data)
            cmd=[sys.executable,'-m','statarb.universe','--csv',source,'--formation','80','--test-size','25',
                 '--lookback','10','--screen-method','distance','--max-distance','1','--output',daily,'--report',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: info=json.load(f)
            candidates=info['folds'][0]['candidates']
            self.assertTrue(all('eligibility_reasons' in c and 'selection_status' in c and 'selection_reason' in c for c in candidates))
            selected=info['folds'][0]['selected']
            self.assertEqual(selected['selection_status'],'selected')
            self.assertEqual(selected['eligible_rank'],1)


if __name__=='__main__': unittest.main()
