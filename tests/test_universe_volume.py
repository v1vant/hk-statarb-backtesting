import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.metadata import SymbolDay, read_metadata
from statarb.universe import walk_forward_universe


class UniverseVolumeTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(110)
        self.names=['X','Y','Z']
        self.rows=[(b.date,[b.x,b.y,b.y*1.1]) for b in self.bars]
        self.metadata={(day,n):SymbolDay(True,True,1,0,1,volume=0 if n=='Y' else 1000000)
                       for day,_ in self.rows for n in self.names}
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000,max_volume_fraction=.1)
        self.selected=[{'x':'X','y':'Z','alpha':11,'beta':1.32,'p_adjusted_bh':.001,'status':'ok'}]

    def test_selected_symbols_use_their_own_prior_volume(self):
        with patch('statarb.universe.screen',return_value=self.selected):
            baseline,folds,_=walk_forward_universe(self.names,self.rows,80,30,self.cfg,Costs(),metadata=self.metadata)
            self.assertTrue(any(r['turnover'] for r in baseline))
            first=next(i for i,r in enumerate(baseline) if r['turnover'])
            previous_day=self.rows[80+first-1][0]
            changed=dict(self.metadata)
            changed[(previous_day,'Z')]=replace(changed[(previous_day,'Z')],volume=0)
            result,other,_=walk_forward_universe(self.names,self.rows,80,30,self.cfg,Costs(),metadata=changed)
        self.assertEqual(folds[0]['selected'],other[0]['selected'])
        self.assertEqual(baseline[:first],result[:first])
        self.assertEqual(result[first]['reject_reason'],'volume_limit')
        self.assertEqual(result[first]['turnover'],0)

    def test_missing_volume_rejected(self):
        metadata=dict(self.metadata); key=next(iter(metadata)); metadata[key]=replace(metadata[key],volume=None)
        with self.assertRaisesRegex(ValueError,'complete per-symbol volume'):
            walk_forward_universe(self.names,self.rows,80,30,self.cfg,Costs(),metadata=metadata)
        for value in (-1,float('nan')):
            with self.assertRaises(ValueError): SymbolDay(True,True,1,0,1,volume=value)

    def test_ingest_and_universe_cli_roundtrip(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as d:
            long=os.path.join(d,'long.csv'); wide=os.path.join(d,'wide.csv'); meta=os.path.join(d,'meta.csv')
            output=os.path.join(d,'results.csv'); report=os.path.join(d,'report.json')
            with open(long,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','close','eligible','shortable','lot','dividend','split','volume'])
                for b in self.bars:
                    for symbol,price in (('X',b.x),('Y',b.y)):
                        w.writerow([b.date,symbol,price,1,1,1,0,1,0])
            subprocess.run([sys.executable,'-m','statarb.ingest','--csv',long,'--output',wide,
                            '--metadata-output',meta,'--source','synthetic','--price-basis','raw'],check=True,capture_output=True,text=True)
            loaded=read_metadata(meta,['X','Y'],[(b.date,[b.x,b.y]) for b in self.bars])
            self.assertTrue(all(m.volume==0 for m in loaded.values()))
            cmd=[sys.executable,'-m','statarb.universe','--csv',wide,'--metadata',meta,'--formation','80',
                 '--test-size','30','--lookback','10','--entry','1.2','--max-q','1','--max-volume-fraction','.1',
                 '--output',output,'--report',report]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as f: result=json.load(f)
            self.assertEqual(result['config']['max_volume_fraction'],.1)
            with open(output,newline='') as f: rows=list(csv.DictReader(f))
            self.assertTrue(any(r['reject_reason']=='volume_limit' for r in rows))
            self.assertTrue(all(float(r['turnover'])==0 for r in rows))


if __name__=='__main__': unittest.main()
