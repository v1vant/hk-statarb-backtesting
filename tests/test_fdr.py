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
from statarb.screen import adjust_bh, adjust_by
from statarb.universe import walk_forward_universe

class MultipleTestingTests(unittest.TestCase):
    def test_known_by_values_and_edges(self):
        pvalues=[.01,.04,.03,.002]
        bh=adjust_bh(pvalues); by=adjust_by(pvalues)
        harmonic=sum(1/i for i in range(1,5))
        for got,expected in zip(by,[.02*harmonic,.04*harmonic,.04*harmonic,.008*harmonic]):
            self.assertAlmostEqual(got,expected)
        self.assertTrue(all(b>=a for a,b in zip(bh,by)))
        self.assertEqual(adjust_by([]),[])
        self.assertEqual(adjust_by([0]),[0])
        self.assertEqual(adjust_by([1,1]),[1,1])
        with self.assertRaises(ValueError): adjust_by([float('nan')])
        with self.assertRaises(ValueError): adjust_by([1.1])

    def test_matches_statsmodels_reference(self):
        try: from statsmodels.stats.multitest import multipletests
        except ImportError: self.skipTest('optional statsmodels not installed')
        for pvalues in ([0,.01,.01,.2,1],[.001,.005,.07,.5,.91,.42],[.00001]):
            for got,expected in zip(adjust_by(pvalues),multipletests(pvalues,method='fdr_by')[1]):
                self.assertAlmostEqual(got,float(expected))

    def setUp(self):
        bars=synthetic(130)
        self.names=['X','Y','Z']
        self.data=[(b.date,[b.x,b.y,80+i*.03]) for i,b in enumerate(bars)]
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.xy={'x':'X','y':'Y','alpha':10,'beta':1.2,'status':'ok','p_adjusted_bh':.03,'p_adjusted_by':.09}
        self.xz={'x':'X','y':'Z','alpha':10,'beta':1.2,'status':'ok','p_adjusted_bh':.04,'p_adjusted_by':.12}

    def test_by_can_reject_when_bh_accepts(self):
        with patch('statarb.universe.screen',return_value=[self.xy,self.xz]):
            bh,bh_folds,_=walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),max_q=.05,fdr_method='bh')
            by,by_folds,_=walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),max_q=.05,fdr_method='by')
        self.assertTrue(all(f['selected']['y']=='Y' for f in bh_folds))
        self.assertTrue(all(f['selected'] is None for f in by_folds))
        self.assertTrue(all(r['equity']==10000 for r in by))
        self.assertTrue(all(f['fdr_method']=='by' for f in by_folds))
        with self.assertRaisesRegex(ValueError,'fdr_method'):
            walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),fdr_method='unknown')

    def test_ties_use_input_pair_order_for_both_methods(self):
        xy=dict(self.xy,p_adjusted_bh=1,p_adjusted_by=1)
        xz=dict(self.xz,p_adjusted_bh=1,p_adjusted_by=1)
        with patch('statarb.universe.screen',return_value=[xz,xy]):
            _,folds,_=walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),max_q=1,fdr_method='by')
        self.assertTrue(all(f['selected']['y']=='Y' for f in folds))

    def test_cli_screener_and_universe_record_adjustments(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as directory:
            source=os.path.join(directory,'data.csv'); screen=os.path.join(directory,'screen.csv'); daily=os.path.join(directory,'daily.csv'); report=os.path.join(directory,'report.json')
            subprocess.run([sys.executable,'-m','examples.make_synthetic_universe','--output',source],check=True,capture_output=True,text=True)
            proc=subprocess.run([sys.executable,'-m','statarb.screen','--csv',source,'--formation-end','2020-10-06','--sort-by','by','--output',screen],check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(proc.stdout)['sort_by'],'by')
            with open(screen,newline='') as f: candidates=list(csv.DictReader(f))
            self.assertEqual(len(candidates),3)
            self.assertEqual([float(c['p_adjusted_by']) for c in candidates],sorted(float(c['p_adjusted_by']) for c in candidates))
            self.assertTrue(all(float(c['p_adjusted_by'])>=float(c['p_adjusted_bh']) for c in candidates))
            subprocess.run([sys.executable,'-m','statarb.universe','--csv',source,'--fdr-method','by','--max-q','1','--output',daily,'--report',report],check=True,capture_output=True,text=True)
            with open(report) as f: result=json.load(f)
            self.assertEqual(result['fdr_method'],'by')
            self.assertTrue(all(f['fdr_method']=='by' for f in result['folds']))
            self.assertTrue(any(f['selected'] for f in result['folds']))
            for fold in result['folds']:
                self.assertTrue(all('p_adjusted_by' in c for c in fold['candidates']))

if __name__=='__main__': unittest.main()
