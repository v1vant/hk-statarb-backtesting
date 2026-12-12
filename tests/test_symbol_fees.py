import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.fees import TaxRate, TaxSchedule, read_symbol_schedules
from statarb.trades import trade_ledger
from statarb.universe import walk_forward_universe

class SymbolFeesTests(unittest.TestCase):
    def setUp(self):
        bars=synthetic(155)
        self.names=['X','Y','Z']
        self.data=[(b.date,[b.x,b.y,75+i*.02]) for i,b in enumerate(bars)]
        self.config=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.fees={name:TaxSchedule((TaxRate('2019-01-01',rate,rate),)) for name,rate in zip(self.names,[1,10,30])}
        self.pairs=[{'x':x,'y':y,'alpha':10,'beta':1.2,'p_adjusted_bh':.001,'status':'ok'} for x,y in [('X','Y'),('X','Z'),('Y','Z')]]

    def test_pair_changes_apply_correct_symbol_fee(self):
        with patch('statarb.universe.screen',side_effect=[[p] for p in self.pairs]):
            rows,folds,_=walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),symbol_fees=self.fees)
        rates={'X':1,'Y':10,'Z':30}
        for fold in folds:
            selected=fold['selected']; self.assertEqual(fold['fee_policy'],'per_symbol')
            entries=[r for r in rows if r['fold']==fold['fold'] and r['state']!=0]
            self.assertTrue(entries)
            r=entries[0]
            self.assertAlmostEqual(r['tax_x'],abs(r['qx']*r['x_price'])*rates[selected['x']]/10000)
            self.assertAlmostEqual(r['tax_y'],abs(r['qy']*r['y_price'])*rates[selected['y']]/10000)
        trades=trade_ledger(rows)
        self.assertAlmostEqual(sum(t['net_pnl'] for t in trades),rows[-1]['equity']-10000)
        self.assertAlmostEqual(sum(r['tax_x']+r['tax_y'] for r in rows),sum(r['tax'] for r in rows))

    def test_future_fee_change_does_not_change_prior_fold(self):
        changed=dict(self.fees)
        changed['X']=TaxSchedule((TaxRate('2019-01-01',1,1),TaxRate(self.data[110][0],100,200)))
        with patch('statarb.universe.screen',return_value=[self.pairs[0]]):
            a,af,_=walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),symbol_fees=self.fees)
            b,bf,_=walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),symbol_fees=changed)
        self.assertEqual(a[:25],b[:25]); self.assertEqual(af[0],bf[0])

    def test_fail_closed_instead_of_fee_based_reselection(self):
        late=dict(self.fees); late['Z']=TaxSchedule((TaxRate('2030-01-01',1,1),))
        with patch('statarb.universe.screen',return_value=[self.pairs[0]]):
            rows,_,_=walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),symbol_fees=late)
            self.assertEqual(len(rows),75)  # Z is unused, so it does not block X/Y.
        with patch('statarb.universe.screen',return_value=[self.pairs[1],dict(self.pairs[0],p_adjusted_bh=.002)]) as mocked:
            with self.assertRaisesRegex(ValueError,'fee schedule for selected pair X/Z'):
                walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),symbol_fees=late)
            self.assertEqual(mocked.call_count,1)
        with self.assertRaisesRegex(ValueError,'exactly the input symbols'):
            walk_forward_universe(self.names,self.data,80,25,self.config,Costs(),symbol_fees={'X':self.fees['X']})
        with self.assertRaisesRegex(ValueError,'cannot be combined'):
            walk_forward_universe(self.names,self.data,80,25,self.config,Costs(tax_schedule=self.fees['X']),symbol_fees=self.fees)

    def test_fee_reader_validates_symbol_date_order_and_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'fees.csv')
            with open(path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['symbol','effective_date','buy_bps','sell_bps']); w.writerows([['0005.HK','2020-01-01',1,2],['0011.HK','2020-01-01',0,0],['0005.HK','2021-01-01',3,4]])
            schedules=read_symbol_schedules(path)
            self.assertEqual(schedules['0005.HK'].at('2021-01-01').sell_bps,4)
            with open(path,'a') as f: f.write('0005.HK,2021-01-01,2,2\n')
            with self.assertRaises(ValueError): read_symbol_schedules(path)
            with open(path,'w') as f: f.write('symbol,effective_date,buy_bps,sell_bps\nX,2020-01-01,-1,0\n')
            with self.assertRaises(ValueError): read_symbol_schedules(path)

    def test_cli_symbol_fees_report_and_output_protection(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as directory:
            source=os.path.join(directory,'prices.csv'); fees=os.path.join(directory,'fees.csv'); daily=os.path.join(directory,'daily.csv'); report=os.path.join(directory,'report.json')
            subprocess.run([sys.executable,'-m','examples.make_synthetic_universe','--output',source],check=True,capture_output=True,text=True)
            with open(fees,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['symbol','effective_date','buy_bps','sell_bps'])
                w.writerows([[name,'2019-01-01',rate,rate] for name,rate in [('X',0),('Y',0),('Z',20)]])
            subprocess.run([sys.executable,'-m','statarb.universe','--csv',source,'--symbol-fees',fees,'--tax-bps','100','--max-q','1','--output',daily,'--report',report],check=True,capture_output=True,text=True)
            with open(report) as f: result=json.load(f)
            self.assertEqual(len(result['symbol_fees_sha256']),64)
            self.assertEqual(result['symbol_fee_schedules']['Z']['rates'][0]['sell_bps'],20)
            with open(daily,newline='') as f: rows=list(csv.DictReader(f))
            xy=[r for r in rows if r['x']=='X' and r['y']=='Y']
            self.assertTrue(xy); self.assertTrue(all(float(r['tax'])==0 for r in xy))
            before=open(fees).read()
            proc=subprocess.run([sys.executable,'-m','statarb.universe','--csv',source,'--symbol-fees',fees,'--output',fees],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            with open(fees) as f: self.assertEqual(f.read(),before)

if __name__=='__main__': unittest.main()
