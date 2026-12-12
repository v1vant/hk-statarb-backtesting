import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb.data import synthetic
from statarb.liquidity import liquidity_report
from statarb.portfolio_liquidity import portfolio_liquidity


class PortfolioLiquidityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.port=os.path.join(self.tmp.name,'portfolio.csv'); self.pairs=os.path.join(self.tmp.name,'pairs.csv')
        self.volumes=os.path.join(self.tmp.name,'volumes.csv')
        self.selection={'folds':[{'fold':1,'test_start':'2024-01-02','test_end':'2024-01-03',
                                   'selected_pairs':[{'pair_id':'1:1','selected':{'x':'A','y':'B'}},
                                                     {'pair_id':'1:2','selected':{'x':'C','y':'D'}}]}]}
        self.header=['date','fold','pair_id','x','y','qx','qy','x_price','y_price','x_split','y_split','cash','equity','state']
        self.rows=[['2024-01-02',1,'1:1','A','B',10,-5,10,20,1,1,500,500,1],
                   ['2024-01-03',1,'1:1','A','B',0,0,10,20,1,1,500,500,0],
                   ['2024-01-02',1,'1:2','C','D',2,-4,50,25,1,1,500,500,1],
                   ['2024-01-03',1,'1:2','C','D',0,0,50,25,1,1,500,500,0]]
        with open(self.port,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','fold','equity','cash','open_pairs'])
            w.writerows([['2024-01-02',1,1000,1000,2],['2024-01-03',1,1000,1000,0]])
        self.write_pairs()
        with open(self.volumes,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','A','B','C','D'])
            w.writerows([['2024-01-01',100,100,100,100],['2024-01-02',200,0,100,'']])

    def write_pairs(self):
        with open(self.pairs,'w',newline='') as f:
            w=csv.writer(f); w.writerow(self.header); w.writerows(self.rows)

    def test_independent_sleeves_match_single_pair_diagnostic(self):
        report=portfolio_liquidity(self.port,self.pairs,self.selection,self.volumes)
        self.assertEqual(report['order_legs'],8)
        self.assertEqual(report['unassessed'],2)
        self.assertEqual(len(report['sleeves']),2)
        for pair_id in ('1:1','1:2'):
            path=os.path.join(self.tmp.name,pair_id.replace(':','-')+'.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(self.header); w.writerows(row for row in self.rows if row[2]==pair_id)
            separate=liquidity_report(path,self.volumes,symbol_volumes=True)
            events=[{k:v for k,v in event.items() if k not in ('pair_id','fold')} for event in report['events'] if event['pair_id']==pair_id]
            self.assertEqual(events,separate['events'])

    def test_missing_sleeve_and_invalid_inputs_fail(self):
        self.rows.pop(); self.write_pairs()
        with self.assertRaisesRegex(ValueError,'missing or mismatched'):
            portfolio_liquidity(self.port,self.pairs,self.selection,self.volumes)
        with self.assertRaises(ValueError): portfolio_liquidity(self.port,self.pairs,self.selection,self.volumes,threshold=-1)

    def test_all_cash_portfolio_has_no_orders(self):
        self.selection['folds'][0]['selected_pairs']=[]
        self.rows=[]; self.write_pairs()
        with open(self.port,'w',newline='') as f:
            w=csv.writer(f); w.writerow(['date','fold','equity','cash','open_pairs'])
            w.writerows([['2024-01-02',1,1000,1000,0],['2024-01-03',1,1000,1000,0]])
        result=portfolio_liquidity(self.port,self.pairs,self.selection,self.volumes)
        self.assertEqual(result['order_legs'],0)
        self.assertEqual(result['sleeves'],[])

    def test_cli_actual_portfolio_and_output_guard(self):
        a,b=synthetic(105,42),synthetic(105,8)
        source=os.path.join(self.tmp.name,'source.csv'); report=os.path.join(self.tmp.name,'report.json'); out=os.path.join(self.tmp.name,'liquidity.json')
        with open(source,'w',newline='') as p,open(self.volumes,'w',newline='') as v:
            pw,vw=csv.writer(p),csv.writer(v); pw.writerow(['date','X','Y','Z','W']); vw.writerow(['date','X','Y','Z','W'])
            for first,second in zip(a,b):
                pw.writerow([first.date,first.x,first.y,second.x,second.y]); vw.writerow([first.date,100000,100000,100000,100000])
        cmd=[sys.executable,'-m','statarb.portfolio','--csv',source,'--formation','80','--test-size','25',
             '--lookback','10','--entry','1.2','--screen-method','distance','--max-distance','1',
             '--max-sleeve-fraction','.3','--output',self.port,'--pair-daily',self.pairs,'--report',report]
        subprocess.run(cmd,check=True,capture_output=True,text=True)
        risk=[sys.executable,'-m','statarb.portfolio_liquidity','--portfolio',self.port,'--pair-daily',self.pairs,
              '--selection-report',report,'--symbol-volumes',self.volumes,'--output',out]
        result=subprocess.run(risk,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(out) as f: data=json.load(f)
        self.assertGreater(data['order_legs'],0)
        self.assertEqual(data['unassessed'],0)
        self.assertEqual(len(data['volume_sha256']),64)
        self.assertNotEqual(subprocess.run(risk[:-1]+[self.volumes],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
