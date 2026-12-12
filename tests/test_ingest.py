import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.data import synthetic
from statarb.ingest import read_long, convert
from statarb.metadata import read_metadata
from statarb.screen import read_universe

class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path=os.path.join(self.directory.name,'input.csv')
        bars=synthetic(100)
        self.rows=[]
        for b in reversed(bars):
            self.rows.extend([[b.date,'0011.HK',b.y,1,1,100,0,1],
                              [b.date,'0005.HK',b.x,1,1,400,0,1]])
        self.columns=['date','symbol','close','eligible','shortable','lot','dividend','split']
        self.write(self.rows)
    def write(self,rows):
        with open(self.path,'w',newline='') as f:
            writer=csv.writer(f); writer.writerow(self.columns); writer.writerows(rows)
    def test_complete_conversion_sorts_and_preserves_symbols_and_metadata(self):
        days,names,records=read_long(self.path,True)
        prices,metadata,missing=convert(days,names,records,require_metadata=True)
        self.assertEqual(names,['0005.HK','0011.HK'])
        self.assertEqual(days,sorted(days)); self.assertEqual(len(prices),100)
        self.assertEqual(len(metadata),200); self.assertEqual(missing,0)
        self.assertEqual(metadata[0]['lot'],400)
    def test_no_filling_and_no_fabrication_of_metadata(self):
        self.write(self.rows[:-1])
        days,names,records=read_long(self.path,True)
        with self.assertRaisesRegex(ValueError,'missing price'): convert(days,names,records)
        prices,_,missing=convert(days,names,records,allow_missing=True)
        self.assertEqual(missing,1)
        self.assertIsNone(prices[0]['0005.HK'])
        with self.assertRaisesRegex(ValueError,'missing metadata record'):
            convert(days,names,records,allow_missing=True,require_metadata=True)
        data=[list(row) for row in self.rows]; data[-1][2]=''; self.write(data)
        days,names,records=read_long(self.path,True)
        _,meta,missing=convert(days,names,records,allow_missing=True,require_metadata=True)
        self.assertEqual((len(meta),missing),(200,1))
    def test_duplicate_invalid_data_and_wrong_price_basis_rejected(self):
        self.write(self.rows+[self.rows[0]])
        with self.assertRaisesRegex(ValueError,'duplicate'): read_long(self.path)
        for val in ('nan',0,-1):
            data=[list(row) for row in self.rows]; data[0][2]=val; self.write(data)
            with self.assertRaises(ValueError): read_long(self.path)
        self.write(self.rows)
        out=os.path.join(self.directory.name,'wide.csv'); meta=os.path.join(self.directory.name,'meta.csv')
        p=subprocess.run([sys.executable,'-m','statarb.ingest','--csv',self.path,'--output',out,'--metadata-output',meta,'--source','test','--price-basis','vendor-adjusted'],capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0); self.assertFalse(os.path.exists(out))
        p=subprocess.run([sys.executable,'-m','statarb.ingest','--csv',self.path,'--output',self.path,'--source','test','--price-basis','raw'],capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0)
        self.assertEqual(len(read_long(self.path)[2]),200)
    def test_command_output_works_with_existing_data_readers(self):
        out=os.path.join(self.directory.name,'wide.csv'); meta=os.path.join(self.directory.name,'meta.csv'); manifest=os.path.join(self.directory.name,'manifest.json')
        p=subprocess.run([sys.executable,'-m','statarb.ingest','--csv',self.path,'--output',out,'--metadata-output',meta,'--manifest',manifest,'--source','synthetic fixture','--price-basis','raw'],check=True,capture_output=True,text=True)
        report=json.loads(p.stdout)
        self.assertEqual(report['source'],'synthetic fixture'); self.assertEqual(len(report['input_sha256']),64)
        with open(manifest) as f: self.assertEqual(json.load(f),report)
        names,rows=read_universe(out)
        self.assertEqual(names,['0005.HK','0011.HK'])
        metadata=read_metadata(meta,names,rows)
        self.assertEqual(metadata[(rows[0][0],'0005.HK')].lot,400)
        try: import statsmodels
        except ImportError: return
        result=os.path.join(self.directory.name,'result.csv'); detail=os.path.join(self.directory.name,'report.json')
        subprocess.run([sys.executable,'-m','statarb.universe','--csv',out,'--metadata',meta,'--formation','40','--test-size','20','--max-q','1','--output',result,'--report',detail],check=True,capture_output=True,text=True)
        with open(result,newline='') as f: self.assertEqual(len(list(csv.DictReader(f))),60)

if __name__=='__main__': unittest.main()
