import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from statarb import Bar, Config, Costs, backtest, metrics
from statarb.benchmark import buy_and_hold
from statarb.data import read_csv, synthetic
from statarb.ingest import read_long, convert
from statarb.metadata import SymbolDay, read_metadata
from statarb.portfolio import walk_forward_portfolio
from statarb.universe import walk_forward_universe
from statarb.portfolio_exposure import portfolio_exposure
from statarb.trades import trade_ledger, summarize


class DividendWithholdingTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,13,x_dividend=10,y_dividend=10),
                   Bar('2020-01-07',4.75,11.7,x_split=2,x_dividend=.25,y_dividend=1.3),
                   Bar('2020-01-08',4.75,11.7)]
        self.cfg=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,dividend_withholding=.2)

    def test_long_withholding_short_full_payment_and_split(self):
        rows=backtest(self.bars,0,1,self.cfg,Costs(),self.history,liquidate=True)
        quantity=1000/23
        gross_long=2*quantity*.25; short_payment=quantity*1.3
        withheld=gross_long*.2
        self.assertEqual(rows[0]['dividend'],0)  # no pre-entry entitlement
        self.assertAlmostEqual(rows[1]['dividend_withholding'],withheld)
        self.assertAlmostEqual(rows[1]['dividend'],gross_long-withheld-short_payment)
        self.assertAlmostEqual(metrics(rows,1000)['dividend_withholding'],withheld)
        ledger=trade_ledger(rows)
        self.assertAlmostEqual(ledger[0]['dividend_withholding'],withheld)
        self.assertAlmostEqual(summarize(ledger)['closed_dividend_withholding'],withheld)
        self.assertAlmostEqual(ledger[0]['price_pnl'],ledger[0]['net_pnl']+ledger[0]['fees']+
                               ledger[0]['borrow']-ledger[0]['dividends'])
        zero=backtest(self.bars,0,1,replace(self.cfg,dividend_withholding=0),Costs(),self.history,liquidate=True)
        self.assertAlmostEqual(zero[-1]['equity']-rows[-1]['equity'],withheld)
        self.assertEqual(backtest(self.bars,0,1,replace(self.cfg,dividend_withholding=1),Costs(),self.history)[1]['dividend'], -short_payment)

    def test_per_leg_rates_override_default_only_on_long_credits(self):
        bars=list(self.bars)
        bars[1]=replace(bars[1],x_dividend_withholding=.4,y_dividend_withholding=.9)
        rows=backtest(bars,0,1,self.cfg,Costs(),self.history,liquidate=True)
        quantity=1000/23
        self.assertAlmostEqual(rows[1]['dividend_withholding_x'],2*quantity*.25*.4)
        self.assertEqual(rows[1]['dividend_withholding_y'],0)  # y is short
        self.assertEqual((rows[1]['withholding_rate_x'],rows[1]['withholding_rate_y']),(.4,.9))
        self.assertAlmostEqual(metrics(rows,1000)['dividend_withholding_x'],rows[1]['dividend_withholding'])
        trade=trade_ledger(rows)[0]
        self.assertAlmostEqual(trade['dividend_withholding_x'],rows[1]['dividend_withholding'])
        self.assertEqual(trade['dividend_withholding_y'],0)
        momentum=replace(self.cfg,signal_mode='momentum')
        opposite=backtest(bars,0,1,momentum,Costs(),self.history,liquidate=True)
        self.assertEqual(opposite[1]['dividend_withholding_x'],0)  # x is short
        self.assertAlmostEqual(opposite[1]['dividend_withholding_y'],quantity*1.3*.9)
        # Unspecified rates fall back to the shared account rate.
        fallback=backtest(self.bars,0,1,self.cfg,Costs(),self.history)
        self.assertEqual((fallback[1]['withholding_rate_x'],fallback[1]['withholding_rate_y']),(.2,.2))
        for invalid in (-.1,1.1,True,float('nan')):
            with self.assertRaises(ValueError):
                backtest([bars[0],replace(bars[1],x_dividend_withholding=invalid),bars[2]],0,1,self.cfg,Costs(),self.history)
            with self.assertRaises(ValueError): SymbolDay(True,True,1,0,1,dividend_withholding=invalid)

    def test_per_day_rates_flow_through_importer_and_universe(self):
        bars=synthetic(105)
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'long.csv'); meta_path=os.path.join(d,'metadata.csv'); pair_path=os.path.join(d,'pair.csv')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','symbol','close','eligible','shortable','lot','dividend','split','dividend_withholding'])
                for i,b in enumerate(bars):
                    for name,price in [('X',b.x),('Y',b.y)]:
                        w.writerow([b.date,name,price,1,1,1,1,1,(.4 if i>=80 else .1) if name=='X' else .3])
            days,names,records=read_long(source,require_metadata=True)
            wide,metarows,_=convert(days,names,records,require_metadata=True)
            with open(meta_path,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=metarows[0]); w.writeheader(); w.writerows(metarows)
            data=[(row['date'],[row[name] for name in names]) for row in wide]
            metadata=read_metadata(meta_path,names,data)
            self.assertEqual(metadata[(days[80],'X')].dividend_withholding,.4)
            candidates=[dict(x='X',y='Y',alpha=10,beta=1.2,distance=.001,status='ok')]
            with patch('statarb.universe.distance_screen',return_value=candidates):
                rows,_,_=walk_forward_universe(names,data,80,25,replace(self.cfg,lookback=10,entry=1.2),Costs(),
                                               metadata=metadata,screen_method='distance',max_distance=1)
            self.assertTrue(all(r['withholding_rate_x']==.4 and r['withholding_rate_y']==.3 for r in rows))
            with open(pair_path,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_dividend_withholding'])
                w.writerows([b.date,b.x,b.y,.4] for b in bars[:3])
            self.assertEqual(read_csv(pair_path)[0].x_dividend_withholding,.4)
            with open(pair_path,'a') as f: f.write('2021-01-01,1,1,\n')
            with self.assertRaises(ValueError): read_csv(pair_path)

    def test_benchmark_and_invalid_rates(self):
        base=buy_and_hold(self.bars,1000,.5,Costs())
        taxed=buy_and_hold(self.bars,1000,.5,Costs(),dividend_withholding=.2)
        self.assertEqual(taxed[0]['dividend_withholding'],0)
        self.assertAlmostEqual(taxed[1]['dividend_withholding'],(100*.25+(500/13)*1.3)*.2)
        self.assertAlmostEqual(base[-1]['equity']-taxed[-1]['equity'],taxed[1]['dividend_withholding'])
        overrides=[self.bars[0],replace(self.bars[1],x_dividend_withholding=.4,y_dividend_withholding=0),self.bars[2]]
        different=buy_and_hold(overrides,1000,.5,Costs(),dividend_withholding=.2)
        self.assertAlmostEqual(different[1]['dividend_withholding'],100*.25*.4)
        for value in (-.1,1.1,True,float('nan')):
            with self.assertRaises(ValueError): replace(self.cfg,dividend_withholding=value)
            with self.assertRaises(ValueError): buy_and_hold(self.bars,1000,.5,Costs(),dividend_withholding=value)

    def test_portfolio_aggregation_and_reconciliation(self):
        a,b=synthetic(105,42),synthetic(105,8); names=['X','Y','Z','W']
        data=[(u.date,[u.x,u.y,v.x,v.y]) for u,v in zip(a,b)]
        metadata={(day,name):SymbolDay(True,True,1,1,1) for day,_ in data for name in names}
        candidates=[dict(x='X',y='Y',alpha=10,beta=1.2,distance=.001,status='ok'),
                    dict(x='Z',y='W',alpha=10,beta=1.2,distance=.002,status='ok')]
        cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000,dividend_withholding=.2)
        with patch('statarb.universe.distance_screen',return_value=candidates):
            rows,details,folds,_=walk_forward_portfolio(names,data,80,25,cfg,Costs(),metadata=metadata,
                                                        screen_method='distance',max_distance=1,max_pairs=2)
        self.assertGreater(sum(r['dividend_withholding'] for r in rows),0)
        for row in rows:
            self.assertAlmostEqual(row['dividend_withholding'],sum(d['dividend_withholding'] for d in details if d['date']==row['date']))
        ledger=[t for p in folds[0]['selected_pairs'] for t in trade_ledger([r for r in details if r['pair_id']==p['pair_id']])]
        self.assertAlmostEqual(sum(t['net_pnl'] for t in ledger),rows[-1]['equity']-10000)
        self.assertAlmostEqual(sum(t['dividend_withholding'] for t in ledger),sum(r['dividend_withholding'] for r in rows))
        with tempfile.TemporaryDirectory() as directory:
            portfolio_path=os.path.join(directory,'portfolio.csv'); pair_path=os.path.join(directory,'pairs.csv')
            for path,records in ((portfolio_path,rows),(pair_path,details)):
                with open(path,'w',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=records[0]); writer.writeheader(); writer.writerows(records)
            report=portfolio_exposure(portfolio_path,pair_path,{'folds':folds})
            self.assertIn('dividend_withholding',report['reconciled_flow_fields'])

    def test_cli_records_configuration(self):
        with tempfile.TemporaryDirectory() as d:
            daily=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            proc=subprocess.run([sys.executable,'-m','statarb','--dividend-withholding','.2','--output',daily,'--report',report],
                                capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: self.assertEqual(json.load(f)['config']['dividend_withholding'],.2)
            with open(daily,newline='') as f: self.assertIn('dividend_withholding',csv.DictReader(f).fieldnames)


if __name__=='__main__': unittest.main()
