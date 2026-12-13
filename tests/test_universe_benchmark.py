import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Bar, Costs
from statarb.benchmark import buy_and_hold
from statarb.fees import TaxRate, TaxSchedule
from statarb.metadata import SymbolDay
from statarb.universe_benchmark import read_weights, universe_benchmark


class UniverseBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.names=['X','Y','Z']
        self.data=[('2024-01-02',[10,20,None]),('2024-01-03',[5,18,None]),('2024-01-04',[6,20,None])]
        self.metadata={(day,name):SymbolDay(True,True,1,0,1) for day,_ in self.data for name in self.names}
        self.metadata[('2024-01-03','X')]=SymbolDay(True,True,1,.5,2,dividend_withholding=.4)
        self.metadata[('2024-01-03','Y')]=SymbolDay(True,True,1,1,1,dividend_withholding=.1)
        self.costs=Costs(commission_bps=100,tax_bps=100)

    def test_matches_fixed_pair_benchmark_including_actions_and_exit(self):
        rows,holdings=universe_benchmark(self.names,self.data,1000,self.costs,symbols=['X','Y'],
                                         metadata=self.metadata,liquidate=True,dividend_withholding=.2)
        bars=[Bar(day,values[0],values[1],x_split=2 if i==1 else 1,x_dividend=.5 if i==1 else 0,
                  y_dividend=1 if i==1 else 0,x_dividend_withholding=.4 if i==1 else None,
                  y_dividend_withholding=.1 if i==1 else None)
              for i,(day,values) in enumerate(self.data)]
        reference=buy_and_hold(bars,1000,.5,self.costs,liquidate=True,dividend_withholding=.2)
        for a,b in zip(rows,reference):
            for key in ('equity','cash','fees','dividend','dividend_withholding'):
                self.assertAlmostEqual(a[key],b[key])
        self.assertEqual(len(holdings),6)
        self.assertTrue(all(h['shares']==0 for h in holdings[-2:]))
        for row in rows:
            self.assertAlmostEqual(row['equity'],sum(h['equity'] for h in holdings if h['date']==row['date']))

    def test_fixed_weights_match_pair_benchmark_and_validate_inputs(self):
        weights={'X':.75,'Y':.25}
        rows,holdings=universe_benchmark(self.names,self.data,1000,self.costs,weights=weights,
                                         metadata=self.metadata,liquidate=True,dividend_withholding=.2)
        bars=[Bar(day,values[0],values[1],x_split=2 if i==1 else 1,x_dividend=.5 if i==1 else 0,
                  y_dividend=1 if i==1 else 0,x_dividend_withholding=.4 if i==1 else None,
                  y_dividend_withholding=.1 if i==1 else None)
              for i,(day,values) in enumerate(self.data)]
        reference=buy_and_hold(bars,1000,.75,self.costs,liquidate=True,dividend_withholding=.2)
        for actual,expected in zip(rows,reference):
            self.assertAlmostEqual(actual['equity'],expected['equity'])
            self.assertAlmostEqual(actual['fees'],expected['fees'])
        self.assertGreater(holdings[0]['equity'],holdings[1]['equity'])
        for invalid in ({'X':.2,'Y':.2},{'X':0,'Y':1},{'X':True},{'X':float('nan')},{'Z':1},{}):
            with self.assertRaises(ValueError):
                universe_benchmark(self.names,self.data,1000,self.costs,weights=invalid,metadata=self.metadata)
        with self.assertRaisesRegex(ValueError,'cannot be combined'):
            universe_benchmark(self.names,self.data,1000,self.costs,symbols=['X'],weights={'X':1})
        with self.assertRaisesRegex(ValueError,'representable'):
            universe_benchmark(self.names,self.data,1000,self.costs,weights={'X':1.0,'Y':1e-320})

    def test_weighted_cli_and_duplicate_input(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); weights=os.path.join(d,'weights.csv')
            output=os.path.join(d,'out.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*('' if v is None else v for v in vals)] for day,vals in self.data)
            with open(weights,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['symbol','weight']); w.writerows([['X',.75],['Y',.25]])
            cmd=[sys.executable,'-m','statarb.universe_benchmark','--csv',source,'--start-date','2024-01-02',
                 '--weights',weights,'--output',output,'--report',report]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(info['weighting'],'specified')
            self.assertEqual(info['weights'],{'X':.75,'Y':.25})
            self.assertEqual(len(info['weights_sha256']),64)
            self.assertNotEqual(subprocess.run(cmd+['--symbols','X'],capture_output=True).returncode,0)
            with open(weights,'a') as f: f.write('X,0.1\n')
            with self.assertRaisesRegex(ValueError,'duplicate'): read_weights(weights)
            self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)

    def test_per_symbol_fees_and_fail_closed(self):
        schedules={'X':TaxSchedule((TaxRate('2023-01-01',10,20),)),
                   'Y':TaxSchedule((TaxRate('2023-01-01',30,40),))}
        rows,_=universe_benchmark(self.names,self.data,1000,Costs(),symbols=['X','Y'],metadata=self.metadata,
                                  symbol_fees=schedules,liquidate=True)
        self.assertGreater(rows[0]['fees'],0); self.assertGreater(rows[-1]['fees'],0)
        with self.assertRaisesRegex(ValueError,'missing or invalid benchmark price'):
            universe_benchmark(self.names,self.data,1000,Costs())
        with self.assertRaisesRegex(ValueError,'cover all selected'):
            universe_benchmark(self.names,self.data,1000,Costs(),symbols=['X','Y'],symbol_fees={'X':schedules['X']})
        blocked=dict(self.metadata); blocked[('2024-01-04','Y')]=SymbolDay(True,True,1,0,1,tradable=False)
        with self.assertRaisesRegex(ValueError,'exit execution unavailable'):
            universe_benchmark(self.names,self.data,1000,Costs(),symbols=['X','Y'],metadata=blocked,liquidate=True)
        self.assertEqual(len(universe_benchmark(self.names,self.data,1000,Costs(),symbols=['X','Y'],metadata=blocked)[0]),3)

    def test_cli_report_and_output_guard(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'prices.csv'); out=os.path.join(d,'daily.csv')
            holdings=os.path.join(d,'holdings.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*('' if v is None else v for v in vals)] for day,vals in self.data)
            cmd=[sys.executable,'-m','statarb.universe_benchmark','--csv',source,'--start-date','2024-01-02',
                 '--symbols','X','Y','--liquidate','--output',out,'--holdings',holdings,'--report',report]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(info['symbols'],['X','Y']); self.assertEqual(info['observations'],3)
            with open(out,newline='') as f: daily=list(csv.DictReader(f))
            self.assertEqual(len(daily),3)
            with open(holdings,newline='') as f: positions=list(csv.DictReader(f))
            self.assertEqual(len(positions),6)
            bad=cmd[:]; bad[bad.index(out)]=source
            self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
