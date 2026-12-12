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
from statarb.screen import read_universe
from statarb.universe import walk_forward_universe

class MissingPriceTests(unittest.TestCase):
    def setUp(self):
        bars=synthetic(140)
        self.names=['X','Y','Z']
        self.data=[(b.date,[b.x,b.y,75+i*.02]) for i,b in enumerate(bars)]
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
    def select(self,names,train):
        self.assertIn('X',names); self.assertIn('Y',names)
        return [dict(x='X',y='Y',alpha=10,beta=1.2,p_value=.001,p_adjusted_bh=.003,status='ok')]
    def test_incomplete_formation_excludes_then_reinstates_symbol(self):
        data=[(day,list(values)) for day,values in self.data]
        data[10][1][2]=None
        with patch('statarb.universe.screen',side_effect=self.select):
            rows,folds,_=walk_forward_universe(self.names,data,80,25,self.cfg,Costs(),allow_missing=True)
        self.assertNotIn('Z',folds[0]['eligible_symbols'])
        self.assertEqual(folds[0]['excluded_symbols']['Z'],['missing_formation_price'])
        self.assertIn('Z',folds[1]['eligible_symbols'])
        self.assertEqual(len(rows),60)
    def test_missing_selected_test_price_fails_instead_of_reselecting(self):
        data=[(day,list(values)) for day,values in self.data]
        data[100][1][1]=None
        with patch('statarb.universe.screen',side_effect=self.select) as mocked:
            with self.assertRaisesRegex(ValueError,'missing test price for selected Y'):
                walk_forward_universe(self.names,data,80,25,self.cfg,Costs(),allow_missing=True)
            self.assertEqual(mocked.call_count,1)
    def test_unrelated_test_gap_does_not_change_prior_fold(self):
        data=[(day,list(values)) for day,values in self.data]
        data[100][1][2]=None
        with patch('statarb.universe.screen',side_effect=self.select):
            orig,folds,_=walk_forward_universe(self.names,self.data,80,25,self.cfg,Costs())
            changed,newfolds,_=walk_forward_universe(self.names,data,80,25,self.cfg,Costs(),allow_missing=True)
        self.assertEqual(orig[:25],changed[:25])
        self.assertEqual(folds[0],newfolds[0])
        self.assertNotIn('Z',newfolds[1]['eligible_symbols'])
    def test_insufficient_formation_symbols_remains_in_cash(self):
        data=[(day,list(values)) for day,values in self.data]
        data[10][1][1]=None; data[11][1][2]=None
        with patch('statarb.universe.screen',side_effect=self.select) as mocked:
            rows,folds,_=walk_forward_universe(self.names,data,80,25,self.cfg,Costs(),allow_missing=True)
        self.assertIsNone(folds[0]['selected'])
        self.assertTrue(all(r['equity']==10000 for r in rows[:25]))
        self.assertEqual(mocked.call_count,2)
    def test_csv_missing_is_explicit_and_invalid_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            path=os.path.join(d,'prices.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','X','Y'])
                for i in range(3): w.writerow([f'2020-01-0{i+1}',10,'' if i==1 else 12])
            with self.assertRaises(ValueError): read_universe(path)
            self.assertIsNone(read_universe(path,allow_missing=True)[1][1][1][1])
            with open(path,'a') as f: f.write('2020-01-04,10,nan\n')
            with self.assertRaises(ValueError): read_universe(path,allow_missing=True)
    def test_cli_sparse_universe(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as d:
            path=os.path.join(d,'data.csv'); output=os.path.join(d,'out.csv'); report=os.path.join(d,'report.json')
            subprocess.run([sys.executable,'-m','examples.make_synthetic_universe','--output',path],check=True,capture_output=True,text=True)
            with open(path,newline='') as f: rows=list(csv.DictReader(f))
            with open(path,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=['date','X','Y','Z']); w.writeheader()
                for row in rows: row['Z']=''; w.writerow(row)
            subprocess.run([sys.executable,'-m','statarb.universe','--csv',path,'--allow-missing','--max-q','1','--output',output,'--report',report],check=True,capture_output=True,text=True)
            with open(report) as f: result=json.load(f)
            self.assertTrue(result['allow_missing'])
            self.assertEqual(result['folds'][0]['eligible_symbols'],['X','Y'])
            self.assertEqual(result['folds'][0]['excluded_symbols']['Z'],['missing_formation_price'])
            self.assertTrue(any(f['selected'] for f in result['folds']))
            # A missing selected-pair test price aborts without writing results.
            for row in rows: row['Z']=''
            rows[210]['Y']=''
            with open(path,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=['date','X','Y','Z']); w.writeheader(); w.writerows(rows)
            missing_out=os.path.join(d,'missing-out.csv'); missing_report=os.path.join(d,'missing-report.json')
            proc=subprocess.run([sys.executable,'-m','statarb.universe','--csv',path,'--allow-missing','--max-q','1','--output',missing_out,'--report',missing_report],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn('missing test price for selected Y',proc.stderr)
            self.assertFalse(os.path.exists(missing_out)); self.assertFalse(os.path.exists(missing_report))

if __name__=='__main__': unittest.main()
