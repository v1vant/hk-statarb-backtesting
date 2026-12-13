import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.nested import nested_walk_forward, prepare_candidates
from statarb.nested_universe import nested_universe
from statarb.nested_portfolio import nested_portfolio


class NestedDefaultsTests(unittest.TestCase):
    def test_defaults_overrides_and_scores_match_direct_api(self):
        bars=synthetic(130)
        data=[(b.date,[b.x,b.y]) for b in bars]
        specs=[{'id':'default','strategy':'ratio','signal_mode':'reversion','lookback':10,'entry':1.2,'exit':.3},
               {'id':'override','strategy':'ratio','signal_mode':'reversion','lookback':10,'entry':1.2,'exit':.3,
                'take_profit':None,'signal_scale':'standard','signal_lag':1,'max_trade_loss':.2}]
        base=Config(signal_scale='mad',signal_lag=2,max_entry_imbalance=.9,max_trade_loss=.5,take_profit=.00001,dividend_withholding=.2)
        costs=Costs(3,10.85,5,300)
        options=dict(objective='total_return',min_trades=0)
        _,fixed,_=nested_walk_forward(bars,80,20,25,base,costs,specs,**options)
        _,universe,_=nested_universe(['X','Y'],data,80,20,25,base,costs,specs,
                                      screen_method='distance',max_distance=1,**options)
        _,_,portfolio,_=nested_portfolio(['X','Y'],data,80,20,25,base,costs,specs,
                                          screen_method='distance',max_distance=1,max_pairs=1,**options)
        expected={ident:asdict(config) for ident,config in prepare_candidates(specs,base)}
        self.assertEqual(expected['default']['take_profit'],.00001)
        self.assertIsNone(expected['override']['take_profit'])
        self.assertNotEqual(fixed[0]['candidates'][0]['score'],fixed[0]['candidates'][1]['score'])
        with tempfile.TemporaryDirectory() as directory:
            def path(name): return os.path.join(directory,name)
            pair=path('pair.csv'); wide=path('wide.csv'); candidate=path('candidates.json')
            for target,header in ((pair,['date','x','y']),(wide,['date','X','Y'])):
                with open(target,'w',newline='') as f:
                    writer=csv.writer(f); writer.writerow(header); writer.writerows([day,*values] for day,values in data)
            with open(candidate,'w') as f: json.dump(specs,f)
            for module,source,reference in [('statarb.nested',pair,fixed),('statarb.nested_universe',wide,universe),
                                             ('statarb.nested_portfolio',wide,portfolio)]:
                output=path(module+'.csv'); report=path(module+'.json')
                cmd=[sys.executable,'-m',module,'--csv',source,'--candidates',candidate,
                     '--formation','80','--validation','20','--test-size','25','--objective','total_return',
                     '--min-trades','0','--signal-scale','mad','--signal-lag','2','--max-entry-imbalance','.9',
                     '--max-trade-loss','.5','--take-profit','.00001','--dividend-withholding','.2','--output',output,'--report',report]
                if module!='statarb.nested': cmd+=['--screen-method','distance','--max-distance','1']
                if module=='statarb.nested_portfolio': cmd+=['--max-pairs','1','--pair-daily',path('sleeves.csv')]
                proc=subprocess.run(cmd,capture_output=True,text=True)
                self.assertEqual(proc.returncode,0,f'{module}: {proc.stderr}')
                with open(report) as f: info=json.load(f)
                self.assertEqual(info['effective_candidate_configs'],expected)
                for actual,wanted in zip(info['folds'][0]['candidates'],reference[0]['candidates']):
                    self.assertEqual(actual['id'],wanted['id'])
                    self.assertEqual(actual['status'],wanted['status'])
                    self.assertEqual(actual['score'],wanted['score'])


if __name__=='__main__': unittest.main()
