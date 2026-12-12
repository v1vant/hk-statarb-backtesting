import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.audit import audit, read_sessions
from statarb.data import synthetic
from statarb.metadata import SymbolDay

class DataAuditTests(unittest.TestCase):
    def setUp(self):
        self.names=['0005.HK','0011.HK']
        self.data=[('2024-01-01',[10,20]),('2024-01-02',[10,20]),('2024-01-03',[10,None]),
                   ('2024-01-05',[40,20]),('2024-01-06',[None,20]),('2024-01-07',[40,20])]

    def test_missing_stale_return_and_pair_overlap(self):
        result=audit(self.names,self.data,stale_bars=3,return_threshold=.25,pair=self.names)
        self.assertEqual(result['symbols']['0005.HK']['missing'],1)
        self.assertEqual(result['symbols']['0011.HK']['coverage'],5/6)
        self.assertEqual(result['pair_overlap']['observations'],4)
        self.assertTrue(any(f['type']=='identical_close_run' and f['symbol']=='0005.HK' and f['length']==3 for f in result['flags']))
        self.assertTrue(any(f['type']=='missing_run' and f['symbol']=='0011.HK' and f['length']==1 for f in result['flags']))
        self.assertTrue(any(f['type']=='large_return' and f['symbol']=='0005.HK' and f['return']==3 for f in result['flags']))
        # No return is calculated across an explicit missing quote.
        self.assertEqual(result['symbols']['0011.HK']['large_return_count'],0)

    def test_calendar_gap_breaks_return_and_stale_sequences(self):
        calendar=['2024-01-01','2024-01-02','2024-01-03','2024-01-04','2024-01-05','2024-01-07']
        result=audit(self.names,self.data,expected_sessions=calendar,stale_bars=3)
        self.assertEqual(result['missing_sessions'],['2024-01-04'])
        self.assertEqual(result['unexpected_sessions'],['2024-01-06'])
        self.assertFalse(any(f['type']=='large_return' and f['symbol']=='0005.HK' for f in result['flags']))
        self.assertEqual(result['expected_session_count'],6)

    def test_split_and_dividend_are_applied_to_return_flags(self):
        data=[('2024-01-01',[100,50]),('2024-01-02',[50,50]),('2024-01-03',[49,50]),('2024-01-04',[49,50])]
        metadata={(day,name):SymbolDay(True,True,1,0,1) for day,_ in data for name in self.names}
        metadata[(data[1][0],self.names[0])]=SymbolDay(True,True,1,0,2)
        metadata[(data[2][0],self.names[0])]=SymbolDay(True,True,1,1,1)
        raw=audit(self.names,data,return_threshold=.25)
        actions=audit(self.names,data,metadata=metadata,return_threshold=.25)
        self.assertEqual(raw['symbols'][self.names[0]]['large_return_count'],1)
        self.assertEqual(actions['symbols'][self.names[0]]['large_return_count'],0)
        self.assertTrue(actions['uses_action_metadata'])

    def test_rejects_invalid_inputs_and_all_missing_date(self):
        changed=[(d,list(v)) for d,v in self.data]; changed[3][1][:]=[None,None]
        result=audit(self.names,changed)
        self.assertTrue(any(f['type']=='all_prices_missing' and f['date']=='2024-01-05' for f in result['flags']))
        for kwargs in ({'stale_bars':1},{'return_threshold':0},{'pair':['0005.HK','0005.HK']}, {'expected_sessions':['2024-01-02','2024-01-01']}):
            with self.assertRaises(ValueError): audit(self.names,self.data,**kwargs)
        changed[2][1][0]=float('nan')
        with self.assertRaises(ValueError): audit(self.names,changed)

    def test_cli_json_and_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            data=os.path.join(directory,'data.csv'); calendar=os.path.join(directory,'calendar.csv'); report=os.path.join(directory,'audit.json')
            bars=synthetic(30)
            with open(data,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date','X','Y'])
                for i,b in enumerate(bars): writer.writerow([b.date,b.x,'' if i==3 else b.y])
            with open(calendar,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date']); writer.writerows([[b.date] for b in bars])
            self.assertEqual(len(read_sessions(calendar)),30)
            proc=subprocess.run([sys.executable,'-m','statarb.audit','--csv',data,'--expected-sessions',calendar,'--pair','X','Y','--output',report],check=True,capture_output=True,text=True)
            result=json.loads(proc.stdout)
            with open(report) as f: self.assertEqual(json.load(f),result)
            self.assertEqual(result['symbols']['Y']['missing'],1)
            self.assertEqual(result['pair_overlap']['observations'],29)
            self.assertEqual(len(result['input_sha256']),64)
            proc=subprocess.run([sys.executable,'-m','statarb.audit','--csv',data,'--output',data],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            with open(data) as f: self.assertIn('date',f.readline())

if __name__=='__main__': unittest.main()
