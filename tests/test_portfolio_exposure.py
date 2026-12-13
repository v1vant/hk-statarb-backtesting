import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.data import synthetic
from statarb.portfolio_exposure import portfolio_exposure, read_groups


class PortfolioExposureTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.portfolio=os.path.join(self.tmp.name,'portfolio.csv'); self.pairs=os.path.join(self.tmp.name,'pairs.csv')
        self.selection={'folds':[{'fold':1,'test_start':'2024-01-02','test_end':'2024-01-03',
                                   'selected_pairs':[{'pair_id':'1:1','selected':{'x':'A','y':'B'}},
                                                     {'pair_id':'1:2','selected':{'x':'C','y':'D'}}]},
                                  {'fold':2,'test_start':'2024-01-04','test_end':'2024-01-04','selected_pairs':[]}]}
        self.port_rows=[['2024-01-02',1,1000,1000,2],['2024-01-03',1,1000,1000,0],['2024-01-04',2,1000,1000,0]]
        self.pair_rows=[['2024-01-02',1,'1:1','A','B',10,-5,10,20,500,500,1],
                        ['2024-01-03',1,'1:1','A','B',0,0,10,20,500,500,0],
                        ['2024-01-02',1,'1:2','C','D',2,-4,50,25,500,500,1],
                        ['2024-01-03',1,'1:2','C','D',0,0,50,25,500,500,0]]
        self.write()

    def write(self):
        with open(self.portfolio,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','fold','equity','cash','open_pairs']); w.writerows(self.port_rows)
        with open(self.pairs,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','fold','pair_id','x','y','qx','qy','x_price','y_price','cash','equity','state']); w.writerows(self.pair_rows)

    def test_symbol_notionals_and_cash_fold(self):
        result=portfolio_exposure(self.portfolio,self.pairs,self.selection,gross_limit=.3)
        self.assertAlmostEqual(result['daily'][0]['gross_exposure'],.4)
        self.assertEqual(result['daily'][0]['net_exposure'],0)
        self.assertEqual(result['daily'][0]['symbol_notionals'],{'A':100,'B':-100,'C':100,'D':-100})
        self.assertAlmostEqual(result['maximum_symbol_exposure'],.1)
        self.assertEqual(result['bars_above_gross_limit'],1)
        self.assertEqual(result['daily'][2]['symbol_notionals'],{})

    def test_missing_duplicate_and_mismatched_sleeves_fail(self):
        self.pair_rows.pop(); self.write()
        with self.assertRaisesRegex(ValueError,'missing or mismatched'): portfolio_exposure(self.portfolio,self.pairs,self.selection)
        self.pair_rows.append(self.pair_rows[0]); self.write()
        with self.assertRaisesRegex(ValueError,'duplicate pair'): portfolio_exposure(self.portfolio,self.pairs,self.selection)
        self.pair_rows.pop(); self.pair_rows.append(['2024-01-03',1,'1:2','C','D',0,0,50,25,499,500,0]); self.write()
        with self.assertRaisesRegex(ValueError,'sleeve equity'): portfolio_exposure(self.portfolio,self.pairs,self.selection)

    def test_rejects_overlapping_symbols_and_incorrect_portfolio_cash(self):
        self.pair_rows[2][3]='A'; self.pair_rows[3][3]='A'; self.write()
        with self.assertRaisesRegex(ValueError,'invalid pair identity'): portfolio_exposure(self.portfolio,self.pairs,self.selection)
        self.selection['folds'][0]['selected_pairs'][1]['selected']['x']='A'
        with self.assertRaisesRegex(ValueError,'overlapping'): portfolio_exposure(self.portfolio,self.pairs,self.selection)
        self.selection['folds'][0]['selected_pairs'][1]['selected']['x']='C'
        self.pair_rows[2][3]='C'; self.pair_rows[3][3]='C'; self.port_rows[0][3]=999; self.write()
        with self.assertRaisesRegex(ValueError,'do not reconcile'): portfolio_exposure(self.portfolio,self.pairs,self.selection)

    def test_all_cash_fold_requires_no_sleeve_rows(self):
        self.selection={'folds':[{'fold':2,'test_start':'2024-01-04','test_end':'2024-01-04','selected_pairs':[]}]}
        self.port_rows=[['2024-01-04',2,1000,1000,0]]; self.pair_rows=[]; self.write()
        result=portfolio_exposure(self.portfolio,self.pairs,self.selection)
        self.assertEqual(result['maximum_gross_exposure'],0)
        self.assertEqual(result['daily'][0]['symbol_notionals'],{})

    def test_dated_group_exposure_and_missing_classification(self):
        groups={(day,symbol):('banks' if symbol in ('A','C') else 'other')
                for day in ('2024-01-02','2024-01-03') for symbol in ('A','B','C','D')}
        groups[('2024-01-03','A')]='new_group'
        result=portfolio_exposure(self.portfolio,self.pairs,self.selection,groups=groups)
        first=result['daily'][0]['group_exposures']
        self.assertEqual(first['banks'],{'long':.2,'short':0.0,'gross':.2,'net':.2})
        self.assertEqual(first['other'],{'long':0.0,'short':.2,'gross':.2,'net':-.2})
        self.assertAlmostEqual(sum(g['gross'] for g in first.values()),result['daily'][0]['gross_exposure'])
        self.assertAlmostEqual(sum(g['net'] for g in first.values()),result['daily'][0]['net_exposure'])
        self.assertEqual(result['daily'][1]['group_exposures']['new_group']['gross'],0)
        self.assertEqual(result['daily'][2]['group_exposures'],{})
        self.assertAlmostEqual(result['maximum_group_gross_exposure'],.2)
        self.assertAlmostEqual(result['maximum_absolute_group_net_exposure'],.2)
        del groups[('2024-01-03','A')]
        with self.assertRaisesRegex(ValueError,'missing group for A'):
            portfolio_exposure(self.portfolio,self.pairs,self.selection,groups=groups)

    def test_group_metadata_cli_and_validation(self):
        group_path=os.path.join(self.tmp.name,'groups.csv'); selection_path=os.path.join(self.tmp.name,'selection.json')
        output=os.path.join(self.tmp.name,'group-exposure.json')
        with open(group_path,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','symbol','group'])
            w.writerows([day,symbol,'banks' if symbol in ('A','C') else 'other']
                        for day in ('2024-01-02','2024-01-03') for symbol in ('A','B','C','D'))
        with open(selection_path,'w') as f: json.dump(self.selection,f)
        cmd=[sys.executable,'-m','statarb.portfolio_exposure','--portfolio',self.portfolio,'--pair-daily',self.pairs,
             '--selection-report',selection_path,'--group-metadata',group_path,'--output',output]
        proc=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        with open(output) as f: report=json.load(f)
        self.assertEqual(len(report['group_metadata_sha256']),64)
        self.assertAlmostEqual(report['maximum_group_gross_exposure'],.2)
        self.assertNotEqual(subprocess.run(cmd[:-1]+[group_path],capture_output=True).returncode,0)
        with open(group_path,'a') as f: f.write('2024-01-02,A,banks\n')
        with self.assertRaisesRegex(ValueError,'duplicate group metadata'): read_groups(group_path)

    def test_reconciles_additive_flows_and_supports_legacy_files(self):
        # Existing minimal files remain valid and report that no flows were checked.
        self.assertEqual(portfolio_exposure(self.portfolio,self.pairs,self.selection)['reconciled_flow_fields'],[])
        portfolio_fields=['date','fold','equity','cash','open_pairs','dividend','dividend_withholding','fees']
        pair_fields=['date','fold','pair_id','x','y','qx','qy','x_price','y_price','cash','equity','state',
                     'dividend','dividend_withholding','fees']
        port=[row+[0,0,0] for row in self.port_rows]
        pairs=[row+[0,0,0] for row in self.pair_rows]
        pairs[0][-3:]=[5,2,3]; pairs[2][-3:]=[-4,1,2]; port[0][-3:]=[1,3,5]
        def write():
            with open(self.portfolio,'w',newline='') as f:
                w=csv.writer(f); w.writerow(portfolio_fields); w.writerows(port)
            with open(self.pairs,'w',newline='') as f:
                w=csv.writer(f); w.writerow(pair_fields); w.writerows(pairs)
        write()
        checked=portfolio_exposure(self.portfolio,self.pairs,self.selection)
        self.assertEqual(checked['reconciled_flow_fields'],['fees','dividend','dividend_withholding'])
        port[0][-2]=4; write()
        with self.assertRaisesRegex(ValueError,'dividend_withholding do not reconcile'):
            portfolio_exposure(self.portfolio,self.pairs,self.selection)
        port[0][-2]=3; pairs[2][-3]=float('nan'); write()
        with self.assertRaisesRegex(ValueError,'invalid dividend'):
            portfolio_exposure(self.portfolio,self.pairs,self.selection)
        pairs[2][-3]=-4; port[0][-1]=-1; write()
        with self.assertRaisesRegex(ValueError,'invalid negative fees'):
            portfolio_exposure(self.portfolio,self.pairs,self.selection)
        port[0][-1]=5; write()
        with open(self.pairs,'w',newline='') as f:
            w=csv.writer(f); w.writerow(pair_fields[:-1]); w.writerows(row[:-1] for row in pairs)
        with self.assertRaisesRegex(ValueError,'flow columns must match'):
            portfolio_exposure(self.portfolio,self.pairs,self.selection)

    def test_actual_portfolio_cli_roundtrip_and_output_guard(self):
        a,b=synthetic(105,42),synthetic(105,8)
        source=os.path.join(self.tmp.name,'prices.csv'); report=os.path.join(self.tmp.name,'selection.json'); out=os.path.join(self.tmp.name,'exposure.json')
        with open(source,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','X','Y','Z','W'])
            for first,second in zip(a,b): w.writerow([first.date,first.x,first.y,second.x,second.y])
        cmd=[sys.executable,'-m','statarb.portfolio','--csv',source,'--formation','80','--test-size','25',
             '--lookback','10','--entry','1.2','--screen-method','distance','--max-distance','1',
             '--allocation','inverse_volatility','--max-sleeve-fraction','.3',
             '--output',self.portfolio,'--pair-daily',self.pairs,'--report',report]
        subprocess.run(cmd,check=True,capture_output=True,text=True)
        risk=[sys.executable,'-m','statarb.portfolio_exposure','--portfolio',self.portfolio,
              '--pair-daily',self.pairs,'--selection-report',report,'--output',out]
        proc=subprocess.run(risk,capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        with open(out) as f: result=json.load(f)
        self.assertEqual(result['bars'],25)
        self.assertGreater(result['maximum_gross_exposure'],0)
        self.assertGreater(result['daily'][0]['reserve_cash'],0)
        self.assertEqual(len(result['selection_report_sha256']),64)
        self.assertNotEqual(subprocess.run(risk[:-1]+[report],capture_output=True).returncode,0)
        with open(report) as f: corrupted=json.load(f)
        corrupted['folds'][0]['reserve_cash']+=1
        with open(report,'w') as f: json.dump(corrupted,f)
        result=subprocess.run(risk,capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('reserve cash does not match',result.stderr)


if __name__=='__main__': unittest.main()
