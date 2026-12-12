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
from statarb.universe import walk_forward_universe

class UniverseTests(unittest.TestCase):
    def setUp(self):
        bars=synthetic(155)
        self.names=['X','Y','Z']
        self.observations=[(b.date,[b.x,b.y,75+i*.02]) for i,b in enumerate(bars)]
        self.config=Config(lookback=10, entry=1.2, exit=.3, initial_cash=10000)
        self.costs=Costs(3,10,5,300)

    def selected(self,names,training):
        self.assertEqual(len(training),80)
        return [dict(x='X',y='Y',observations=len(training),alpha=10,beta=1.2,
                     p_value=.001,p_adjusted_bh=.003,status='ok')]

    def test_each_fold_screens_formation_only_and_starts_flat(self):
        with patch('statarb.universe.screen',side_effect=self.selected) as mock:
            rows,folds,tail=walk_forward_universe(self.names,self.observations,80,25,self.config,self.costs)
        self.assertEqual((len(rows),len(folds),tail),(75,3,0))
        for call,fold in zip(mock.call_args_list,folds):
            sample=call.args[1]
            self.assertEqual(sample[-1][0],fold['formation_end'])
            self.assertLess(sample[-1][0],fold['test_start'])
            endrow=next(row for row in rows if row['date']==fold['test_end'])
            self.assertEqual((endrow['qx'],endrow['qy'],endrow['state']),(0,0,0))
        self.assertTrue(any(r['turnover'] for r in rows))
        self.assertAlmostEqual(rows[-1]['equity'],10000*__import__('math').prod(1+f['metrics']['total_return'] for f in folds))

    def test_no_eligible_pair_is_flat_and_tail_reported(self):
        candidates=[dict(x='X',y='Y',beta=1,p_adjusted_bh=.07,status='ok'),
                    dict(x='X',y='Z',beta=-1,p_adjusted_bh=.001,status='ok')]
        with patch('statarb.universe.screen',return_value=candidates):
            rows,folds,tail=walk_forward_universe(self.names,self.observations[:132],80,25,self.config,self.costs)
        self.assertEqual((len(rows),len(folds),tail),(50,2,2))
        self.assertTrue(all(r['equity']==10000 and r['turnover']==0 for r in rows))
        self.assertTrue(all(f['selected'] is None for f in folds))

    def test_future_change_cannot_change_prior_fold(self):
        changed=[(day,list(values)) for day,values in self.observations]
        changed[110][1][1]*=1.8
        with patch('statarb.universe.screen',side_effect=self.selected):
            original,folds,_=walk_forward_universe(self.names,self.observations,80,25,self.config,self.costs)
            altered,newfolds,_=walk_forward_universe(self.names,changed,80,25,self.config,self.costs)
        self.assertEqual(original[:30],altered[:30])
        self.assertEqual(folds[0],newfolds[0])

    def test_real_cli_with_synthetic_universe(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'data.csv'); target=os.path.join(d,'results.csv'); report=os.path.join(d,'report.json'); fees=os.path.join(d,'fees.csv')
            with open(fees,'w') as f: f.write('effective_date,buy_bps,sell_bps\n2019-01-01,3,5\n')
            subprocess.run([sys.executable,'-m','examples.make_synthetic_universe','--output',source],check=True,capture_output=True,text=True)
            proc=subprocess.run([sys.executable,'-m','statarb.universe','--csv',source,'--formation','200','--test-size','63','--max-q','1','--fee-schedule',fees,'--output',target,'--report',report],check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(proc.stdout)['folds'],5)
            with open(report) as f: data=json.load(f)
            self.assertTrue(any(f['selected'] for f in data['folds']))
            self.assertEqual(data['costs']['tax_schedule']['rates'][0]['sell_bps'],5.0)
            self.assertTrue(all(len(f['candidates'])==3 for f in data['folds']))
            with open(target,newline='') as f: self.assertEqual(len(list(csv.DictReader(f))),300)

if __name__=='__main__': unittest.main()
