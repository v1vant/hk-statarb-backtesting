import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.merge_csv import merge
from statarb.screen import read_universe


class MergeCSVTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.a=os.path.join(self.tmp.name,'a.csv'); self.b=os.path.join(self.tmp.name,'b.csv')
        self.calendar=['2024-01-02','2024-01-03','2024-01-04','2024-01-05']
        self.write(self.a,[['2024-01-02',10,11,100],['2024-01-03',11,12,0],['2024-01-05',13,14,300]])
        self.write(self.b,[['2024-01-02',20,21,200],['2024-01-04',22,23,220],['2024-01-05',23,24,230]])
        self.entries=[('0005.HK',self.a),('0011.HK',self.b)]

    def write(self,path,rows):
        with open(path,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','open','close','volume']); w.writerows(rows)

    def test_calendar_and_union_preserve_missing_and_zero_volume(self):
        names,results,missing=merge(self.entries,expected_sessions=self.calendar,require_opens=True,require_volumes=True)
        self.assertEqual(names,['0005.HK','0011.HK'])
        self.assertEqual(results['close'][1],('2024-01-03',[12,None]))
        self.assertEqual(results['close'][2],('2024-01-04',[None,23]))
        self.assertEqual(results['volume'][1],('2024-01-03',[0,None]))
        self.assertEqual(missing['0011.HK']['close'],1)
        self.assertEqual(merge(self.entries)[1]['close'],results['close'])
        extended=self.calendar+['2024-01-08']
        _,output,_=merge(self.entries,expected_sessions=extended)
        self.assertEqual(output['close'][-1],('2024-01-08',[None,None]))
        with self.assertRaisesRegex(ValueError,'outside'):
            merge(self.entries,expected_sessions=self.calendar[:-1])

    def test_invalid_files_and_duplicate_symbols(self):
        for entries in ([('X',self.a),('X',self.b)],[('X',self.a),('Y',self.a)]):
            with self.assertRaises(ValueError): merge(entries)
        for rows in ([['2024-01-02',10,11,100],['2024-01-02',11,12,100]],
                     [['2024-01-02',10,11,-1]], [['2024-01-02',10,0,100]],
                     [['2024-01-02',10,'nan',100]]):
            self.write(self.a,rows)
            with self.assertRaises(ValueError): merge(self.entries,require_volumes=True)

    def test_custom_vendor_columns_and_declared_adjusted_basis(self):
        for path,offset in ((self.a,0),(self.b,10)):
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['Date','Open','Close','Adj Close','Volume'])
                w.writerows([[day,10+offset,11+offset,9+offset,100] for day in self.calendar])
        mapping={'date':'Date','open':'Open','close':'Adj Close','volume':'Volume'}
        _,rows,_=merge(self.entries,require_opens=True,require_volumes=True,column_map=mapping)
        self.assertEqual(rows['close'][0][1],[9,19])
        self.assertEqual(rows['open'][0][1],[10,20])
        for invalid in ({'date':'Date','open':'Open','close':'Date','volume':'Volume'},
                        {'date':'Date','close':'Adj Close'},
                        {'date':'Date','open':'Open','close':' Adj Close','volume':'Volume'}):
            with self.assertRaises(ValueError): merge(self.entries,column_map=invalid)
        out=os.path.join(self.tmp.name,'wide.csv'); report=os.path.join(self.tmp.name,'report.json')
        cmd=[sys.executable,'-m','statarb.merge_csv','--symbol','0005.HK',self.a,'--symbol','0011.HK',self.b,
             '--source','synthetic','--price-basis','vendor-adjusted','--date-column','Date',
             '--close-column','Adj Close','--open-column','Open','--volume-column','Volume',
             '--output',out,'--manifest',report]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(report) as f: info=json.load(f)
        self.assertEqual(info['column_map'],mapping)
        self.assertEqual(info['price_basis'],'vendor-adjusted')
        self.assertEqual(read_universe(out)[1][0][1],[9,19])
        bad=cmd[:]; bad[bad.index('Adj Close')]='missing'
        self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)

    def test_cli_outputs_manifest_and_downstream_audit(self):
        path=lambda name:os.path.join(self.tmp.name,name)
        source=path('wide.csv'); opens=path('opens.csv'); volumes=path('volumes.csv'); manifest=path('manifest.json')
        calendar=path('sessions.csv'); audit=path('audit.json')
        with open(calendar,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date']); w.writerows([day] for day in self.calendar)
        cmd=[sys.executable,'-m','statarb.merge_csv','--symbol','0005.HK',self.a,'--symbol','0011.HK',self.b,
             '--expected-sessions',calendar,'--source','synthetic','--price-basis','raw',
             '--output',source,'--opens',opens,'--volumes',volumes,'--manifest',manifest]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(manifest) as f: report=json.load(f)
        self.assertEqual(report['symbols'],['0005.HK','0011.HK'])
        self.assertEqual(report['missing']['0005.HK']['volume'],1)
        self.assertEqual(len(report['inputs'][0]['sha256']),64)
        names,data=read_universe(source,allow_missing=True)
        self.assertEqual(names,report['symbols'])
        self.assertIsNone(data[1][1][1]); self.assertIsNone(data[2][1][0])
        result=subprocess.run([sys.executable,'-m','statarb.audit','--csv',source,
                               '--expected-sessions',calendar,'--output',audit],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(audit) as f: checked=json.load(f)
        self.assertEqual(checked['missing_sessions'],[])
        self.assertEqual(checked['symbols']['0005.HK']['missing'],1)
        bad=cmd[:]; bad[bad.index(source)]=self.a
        self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
