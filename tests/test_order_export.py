import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, timedelta
from statarb import Config, Costs, backtest, fit_ols
from statarb.data import synthetic
from statarb.hk_fee_estimate import estimate_orders
from statarb.order_export import ClassificationSchedule, read_classifications, reconstruct


class OrderExportTests(unittest.TestCase):
    def setUp(self):
        raw=synthetic(130)
        # Shift dates into the fee estimator's reviewed range.
        origin=date.fromisoformat(raw[0].date)
        self.bars=[replace(b,date=(date(2024,1,1)+(date.fromisoformat(b.date)-origin)).isoformat()) for b in raw]
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        train,test=self.bars[:80],self.bars[80:105]
        alpha,beta=fit_ols(train)
        self.rows=backtest(test,alpha,beta,self.config,Costs(3,10,5,300),train,liquidate=True)
        self.classes={'X':True,'Y':False}

    def test_reconstruction_reconciles_and_feeds_estimator(self):
        events=reconstruct(self.rows,self.classes,fixed_symbols=['X','Y'])
        self.assertGreater(len(events),0)
        expected=sum(row['turnover'] for row in self.rows)
        self.assertAlmostEqual(sum(float(e['consideration_hkd']) for e in events),expected,places=6)
        self.assertTrue(all(e['stamp_eligible']==('1' if e['symbol']=='X' else '0') for e in events))
        self.assertGreater(float(estimate_orders(events)['total_hkd']),0)
        with self.assertRaisesRegex(ValueError,'booleans'):
            reconstruct(self.rows,{'X':'false','Y':False},fixed_symbols=['X','Y'])
        with self.assertRaisesRegex(ValueError,'missing stamp classification'):
            reconstruct(self.rows,{'X':True},fixed_symbols=['X','Y'])
        tampered=[dict(row) for row in self.rows]
        tampered[0]['turnover']+=1
        with self.assertRaisesRegex(ValueError,'turnover'):
            reconstruct(tampered,self.classes,fixed_symbols=['X','Y'])

    def test_effective_dated_classifications_are_as_of_each_trade(self):
        baseline=reconstruct(self.rows,self.classes,fixed_symbols=['X','Y'])
        xdates=sorted({e['date'] for e in baseline if e['symbol']=='X'})
        self.assertGreater(len(xdates),1)
        cutoff=xdates[1]
        schedule=ClassificationSchedule((('2023-01-01',True),(cutoff,False)))
        orders=reconstruct(self.rows,{'X':schedule,'Y':False},fixed_symbols=['X','Y'])
        self.assertTrue(all(e['stamp_eligible']==('1' if e['date']<cutoff else '0')
                            for e in orders if e['symbol']=='X'))
        with self.assertRaisesRegex(ValueError,'does not cover'):
            reconstruct(self.rows,{'X':ClassificationSchedule(((cutoff,True),)),'Y':False},
                        fixed_symbols=['X','Y'])
        for entries in ((('2024-01-01',True),('2024-01-01',False)),
                        (('2024-02-01',True),('2024-01-01',False)),
                        (('2024-01-01','false'),), (('bad',True),)):
            with self.assertRaises(ValueError): ClassificationSchedule(entries)

    def test_dated_classification_csv(self):
        with tempfile.TemporaryDirectory() as d:
            path=os.path.join(d,'classes.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['symbol','effective_date','stamp_eligible'])
                w.writerows([['X','2023-01-01',1],['Y','2023-01-01',0],['X','2024-06-01',0]])
            classes=read_classifications(path)
            self.assertTrue(classes['X'].at('2024-05-31'))
            self.assertFalse(classes['X'].at('2024-06-01'))
            self.assertFalse(classes['Y'].at('2024-06-01'))
            with open(path,'a') as f: f.write('X,2024-06-01,1\n')
            with self.assertRaises(ValueError): read_classifications(path)

    def test_split_while_held_does_not_create_a_transaction(self):
        # Construct real backtest results with a 2-for-1 split during an open trade.
        baseline=self.rows
        idx=next(i for i in range(1,len(baseline)-1) if baseline[i-1]['state'] and baseline[i]['state'])
        bars=list(self.bars)
        for i in range(80+idx,len(bars)):
            bars[i]=replace(bars[i],x=bars[i].x/2,x_open=bars[i].x_open/2,x_split=2 if i==80+idx else 1)
        train,test=bars[:80],bars[80:105]; alpha,beta=fit_ols(train)
        rows=backtest(test,alpha,beta,self.config,Costs(3,10,5,300),train,liquidate=True)
        events=reconstruct(rows,self.classes,fixed_symbols=['X','Y'])
        if rows[idx]['turnover']==0:
            self.assertFalse(any(e['date']==rows[idx]['date'] for e in events))
        self.assertAlmostEqual(sum(float(e['consideration_hkd']) for e in events),sum(r['turnover'] for r in rows),places=6)

    def test_cli_pair_sleeves_and_estimator(self):
        with tempfile.TemporaryDirectory() as d:
            daily=os.path.join(d,'daily.csv'); classes=os.path.join(d,'classes.csv')
            orders=os.path.join(d,'orders.csv'); report=os.path.join(d,'fees.json')
            rows=[{**r,'x':'X','y':'Y','fold':1,'pair_id':'1:1'} for r in self.rows]
            with open(daily,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
            with open(classes,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['symbol','effective_date','stamp_eligible']);
                w.writerows([['X','2023-01-01',1],['Y','2023-01-01',0]])
            cmd=[sys.executable,'-m','statarb.order_export','--csv',daily,'--classifications',classes,'--output',orders]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertGreater(json.loads(result.stdout)['transactions'],0)
            fee=subprocess.run([sys.executable,'-m','statarb.hk_fee_estimate','--csv',orders,'--output',report],capture_output=True,text=True)
            self.assertEqual(fee.returncode,0,fee.stderr)
            with open(report) as f: info=json.load(f)
            self.assertGreater(info['transactions'],0)
            self.assertNotEqual(subprocess.run(cmd[:-1]+[daily],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
