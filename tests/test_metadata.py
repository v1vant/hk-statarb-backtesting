import csv
from dataclasses import replace
import os
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from statarb import Bar, Config, Costs, fit_ols
from statarb.data import synthetic
from statarb.metadata import SymbolDay, read_metadata
from statarb.universe import walk_forward_universe

class MetadataTests(unittest.TestCase):
    def setUp(self):
        bars=synthetic(140)
        self.names=['X','Y','Z']
        self.data=[(b.date,[b.x,b.y,75+i*.02]) for i,b in enumerate(bars)]
        self.meta={(day,name):SymbolDay(True,True,1,0,1) for day,_ in self.data for name in self.names}
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)

    @staticmethod
    def select(names,training):
        if 'X' not in names or 'Y' not in names: return []
        ix,iy=names.index('X'),names.index('Y')
        bars=[Bar(day,values[ix],values[iy]) for day,values in training]
        a,b=fit_ols(bars)
        return [dict(x='X',y='Y',observations=len(bars),alpha=a,beta=b,
                     p_value=.001,p_adjusted_bh=.003,status='ok')]

    def run_universe(self,data,meta):
        with patch('statarb.universe.screen',side_effect=self.select):
            return walk_forward_universe(self.names,data,80,25,self.config,Costs(),metadata=meta)

    def test_formation_membership_and_future_metadata_isolation(self):
        day=self.data[10][0]
        self.meta[(day,'Z')]=replace(self.meta[(day,'Z')],eligible=False)
        rows,folds,_=self.run_universe(self.data,self.meta)
        self.assertEqual(folds[0]['eligible_symbols'],['X','Y'])
        changed=dict(self.meta)
        day=self.data[110][0]
        changed[(day,'X')]=replace(changed[(day,'X')],eligible=False,shortable=False)
        altered,newfolds,_=self.run_universe(self.data,changed)
        self.assertEqual(rows[:30],altered[:30])
        self.assertEqual(folds[0],newfolds[0])
        # An ineligible observation in a subsequent formation sample removes X.
        self.assertNotIn('X',newfolds[2]['eligible_symbols'])

    def test_test_period_shortability_and_entry_eligibility(self):
        for day,_ in self.data[80:]:
            for name in ('X','Y'):
                self.meta[(day,name)]=replace(self.meta[(day,name)],shortable=False)
        rows,_,_=self.run_universe(self.data,self.meta)
        self.assertTrue(any(r['reject_reason']=='short_unavailable' for r in rows))
        self.assertTrue(all(r['turnover']==0 for r in rows))
        for day,_ in self.data[80:]:
            self.meta[(day,'X')]=replace(self.meta[(day,'X')],eligible=False)
        rows,_,_=self.run_universe(self.data,self.meta)
        self.assertTrue(any(r['reject_reason']=='entry_ineligible' for r in rows))

    def test_daily_lot_and_split_adjustment(self):
        # Restrict both test legs to enormous lots; all signals must be rejected.
        for day,_ in self.data[80:]:
            for name in ('X','Y'):
                self.meta[(day,name)]=replace(self.meta[(day,name)],lot=100000)
        rows,_,_=self.run_universe(self.data,self.meta)
        self.assertTrue(any(r['reject_reason']=='below_board_lot' for r in rows))
        self.assertTrue(all(r['turnover']==0 for r in rows))
        # Split raw x once in formation and once in the first test fold.
        original={(day,name):SymbolDay(True,True,1,0,1) for day,_ in self.data for name in self.names}
        splitmeta=dict(original)
        for index in (30,90):
            day=self.data[index][0]
            splitmeta[(day,'X')]=replace(splitmeta[(day,'X')],split=2)
        changed=[(day,[values[0]/(2 if i>=30 else 1)/(2 if i>=90 else 1),*values[1:]]) for i,(day,values) in enumerate(self.data)]
        normal,folds,_=self.run_universe(self.data,original)
        adjusted,splitfolds,_=self.run_universe(changed,splitmeta)
        for a,b in zip(normal,adjusted):
            self.assertEqual(a['state'],b['state'])
            if a['z'] is not None:
                self.assertAlmostEqual(a['z'],b['z'],places=7)
        # Whole-share lot rounding can produce slightly different hedge sizes.
        self.assertAlmostEqual(folds[0]['selected']['beta'],splitfolds[0]['selected']['beta'])

    def test_dividends_reach_universe_accounting(self):
        rows,_,_=self.run_universe(self.data,self.meta)
        index=next(i for i in range(1,24) if rows[i-1]['state'] != 0)
        day=self.data[80+index][0]
        metadata=dict(self.meta)
        metadata[(day,'Y')]=replace(metadata[(day,'Y')],dividend=.5)
        result,_,_=self.run_universe(self.data,metadata)
        self.assertAlmostEqual(result[index]['dividend'],rows[index-1]['qy']*.5)

    def test_cli_reads_metadata_and_records_hash(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as directory:
            source=os.path.join(directory,'prices.csv'); meta=os.path.join(directory,'meta.csv')
            output=os.path.join(directory,'out.csv'); report=os.path.join(directory,'report.json')
            subprocess.run([sys.executable,'-m','examples.make_synthetic_universe','--output',source,'--metadata-output',meta],check=True,capture_output=True,text=True)
            proc=subprocess.run([sys.executable,'-m','statarb.universe','--csv',source,'--metadata',meta,'--max-q','1','--signal-mode','momentum','--max-holding-bars','3','--cooldown-bars','2','--stop-z','3','--output',output,'--report',report],check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(proc.stdout)['folds'],5)
            with open(report) as f: result=json.load(f)
            self.assertEqual(len(result['metadata_sha256']),64)
            self.assertEqual(result['config']['signal_mode'],'momentum')
            self.assertEqual(result['config']['max_holding_bars'],3)
            self.assertEqual(result['config']['cooldown_bars'],2)
            self.assertEqual(result['metadata_path'],meta)
            self.assertTrue(any(fold['selected'] for fold in result['folds']))
            with open(output,newline='') as f: self.assertEqual(len(list(csv.DictReader(f))),300)

    def test_metadata_reader_requires_complete_unique_records(self):
        names=['X','Y']; data=self.data[:3]
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'metadata.csv')
            rows=[[day,name,'1','false',100,0,1] for day,_ in data for name in names]
            def write(records):
                with open(path,'w',newline='') as f:
                    writer=csv.writer(f); writer.writerow(['date','symbol','eligible','shortable','lot','dividend','split']); writer.writerows(records)
            write(rows)
            records=read_metadata(path,names,data)
            self.assertFalse(records[(data[0][0],'X')].shortable)
            write(rows[:-1])
            with self.assertRaisesRegex(ValueError,'missing metadata'): read_metadata(path,names,data)
            write(rows+[rows[0]])
            with self.assertRaisesRegex(ValueError,'duplicate metadata'): read_metadata(path,names,data)
            bad=[list(r) for r in rows]; bad[0][4]=0; write(bad)
            with self.assertRaisesRegex(ValueError,'invalid metadata'): read_metadata(path,names,data)

if __name__=='__main__': unittest.main()
