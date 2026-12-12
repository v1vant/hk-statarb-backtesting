import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.data import synthetic
from statarb.metadata import read_metadata


class UniverseCutoffTests(unittest.TestCase):
    def test_metadata_cutoff_ignores_future_values_but_requires_complete_prefix(self):
        bars=synthetic(4); names=['X','Y']; observations=[(b.date,[b.x,b.y]) for b in bars[:3]]
        with tempfile.TemporaryDirectory() as d:
            path=os.path.join(d,'meta.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','eligible','shortable','lot','dividend','split'])
                for b in bars[:3]:
                    for name in names: w.writerow([b.date,name,1,1,100,0,1])
                w.writerow([bars[3].date,'X','bad','bad','bad','bad','bad'])
            self.assertEqual(len(read_metadata(path,names,observations,end_date=bars[2].date)),6)
            with self.assertRaises(ValueError): read_metadata(path,names,observations)
            with self.assertRaises(ValueError): read_metadata(path,names,observations,end_date='invalid')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','eligible','shortable','lot','dividend','split'])
                for b in bars[:3]: w.writerow([b.date,'X',1,1,100,0,1])
            with self.assertRaisesRegex(ValueError,'missing metadata'):
                read_metadata(path,names,observations,end_date=bars[2].date)

    def test_cli_cutoff_excludes_future_prices_opens_and_metadata(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        bars=synthetic(125)
        with tempfile.TemporaryDirectory() as d:
            prices=os.path.join(d,'prices.csv'); opens=os.path.join(d,'opens.csv'); meta=os.path.join(d,'meta.csv')
            out=os.path.join(d,'results.csv'); report=os.path.join(d,'report.json')
            def write(bad):
                with open(prices,'w',newline='') as p, open(opens,'w',newline='') as o, open(meta,'w',newline='') as m:
                    pw,ow,mw=csv.writer(p),csv.writer(o),csv.writer(m)
                    pw.writerow(['date','X','Y']); ow.writerow(['date','X','Y'])
                    mw.writerow(['date','symbol','eligible','shortable','lot','dividend','split'])
                    for i,b in enumerate(bars):
                        pw.writerow([b.date,'bad' if bad and i>=120 else b.x,b.y])
                        ow.writerow([b.date,b.x_open,'bad' if bad and i>=120 else b.y_open])
                        for n in ('X','Y'): mw.writerow([b.date,n,'bad' if bad and i>=120 else 1,1,1,0,1])
            cmd=[sys.executable,'-m','statarb.universe','--csv',prices,'--opens',opens,'--fill-at','open',
                 '--metadata',meta,'--formation','80','--test-size','20','--lookback','10','--max-q','1',
                 '--end-date',bars[119].date,'--output',out,'--report',report]
            write(False); subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(out,newline='') as f: original=list(csv.DictReader(f))
            with open(report) as f: report1=json.load(f)
            write(True); subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(out,newline='') as f: self.assertEqual(original,list(csv.DictReader(f)))
            with open(report) as f: report2=json.load(f)
            self.assertEqual(report1['folds'],report2['folds'])
            self.assertEqual(report2['input_end'],bars[119].date)
            self.assertEqual(report2['end_date'],bars[119].date)
            self.assertNotEqual(report1['input_sha256'],report2['input_sha256'])
            self.assertNotEqual(report1['metadata_sha256'],report2['metadata_sha256'])


if __name__=='__main__': unittest.main()
