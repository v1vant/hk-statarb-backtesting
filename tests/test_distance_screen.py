import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.metadata import SymbolDay
from statarb.screen import distance_screen
from statarb.universe import walk_forward_universe


class DistanceScreenTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(120)
        self.names=['X','Y','Z']
        self.rows=[(b.date,[b.x,2*b.x,b.y]) for b in self.bars]
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)

    def test_normalized_distance_and_tie_order(self):
        result=distance_screen(self.names,self.rows[:80])
        self.assertEqual((result[0]['x'],result[0]['y']),('X','Y'))
        self.assertAlmostEqual(result[0]['distance'],0)
        self.assertAlmostEqual(result[0]['beta'],2)
        self.assertTrue(all('p_value' not in row for row in result))
        identical=[(day,[values[0],2*values[0],3*values[0]]) for day,values in self.rows[:80]]
        ordered=distance_screen(self.names,identical)
        self.assertEqual((ordered[0]['x'],ordered[0]['y']),('X','Y'))

    def test_walk_forward_causality_threshold_and_failed_fit(self):
        rows,folds,_=walk_forward_universe(self.names,self.rows,80,20,self.config,Costs(),screen_method='distance',max_distance=.001)
        self.assertEqual((folds[0]['selected']['x'],folds[0]['selected']['y']),('X','Y'))
        self.assertIsNone(folds[0]['fdr_method'])
        changed=[(day,list(values)) for day,values in self.rows]
        changed[80][1][2]*=1.1
        altered,other,_=walk_forward_universe(self.names,changed,80,20,self.config,Costs(),screen_method='distance',max_distance=.001)
        self.assertEqual(folds[0]['candidates'],other[0]['candidates'])
        self.assertEqual(rows[:20],altered[:20])
        flat=[(day,[1,2,3]) for day,_ in self.rows]
        result=distance_screen(self.names,flat[:80])
        self.assertTrue(all(row['status'].startswith('failed:') for row in result))
        cash,folds,_=walk_forward_universe(self.names,flat,80,20,self.config,Costs(),screen_method='distance')
        self.assertTrue(all(fold['selected'] is None for fold in folds))
        self.assertTrue(all(row['turnover']==0 for row in cash))
        with self.assertRaises(ValueError): walk_forward_universe(self.names,self.rows,80,20,self.config,Costs(),screen_method='distance',max_distance=-1)

    def test_split_adjustment_in_formation(self):
        split_rows=[(day,[v[0] if i<40 else v[0]/2,v[1],v[2]]) for i,(day,v) in enumerate(self.rows)]
        metadata={(day,name):SymbolDay(True,True,1,0,2 if name=='X' and i==40 else 1)
                  for i,(day,_) in enumerate(self.rows) for name in self.names}
        _,folds,_=walk_forward_universe(self.names,split_rows,80,20,self.config,Costs(),metadata=metadata,screen_method='distance')
        candidate=next(r for r in folds[0]['candidates'] if (r['x'],r['y'])==('X','Y'))
        self.assertAlmostEqual(candidate['distance'],0)
        self.assertAlmostEqual(candidate['beta'],2)

    def test_cli_runs_without_optional_statsmodels(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); out=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date',*self.names]); writer.writerows([day,*values] for day,values in self.rows)
            cmd=[sys.executable,'-m','statarb.universe','--csv',source,'--formation','80','--test-size','20',
                 '--lookback','10','--screen-method','distance','--max-distance','.001','--output',out,'--report',report]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: data=json.load(f)
            self.assertEqual(data['screen_method'],'distance')
            self.assertEqual(data['max_distance'],.001)
            self.assertIsNone(data['fdr_method'])
            self.assertTrue(all(f['selected'] is not None for f in data['folds']))


if __name__=='__main__': unittest.main()
