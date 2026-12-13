import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.portfolio import walk_forward_portfolio
from statarb.trades import trade_ledger
from statarb.universe import walk_forward_universe


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        a,b=synthetic(130,42),synthetic(130,8)
        self.names=['X','Y','Z','W']
        self.rows=[(first.date,[first.x,first.y,second.x,second.y]) for first,second in zip(a,b)]
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.costs=Costs(3,10,5,300)
        self.candidates=[{'x':'X','y':'Y','alpha':10,'beta':1.2,'distance':.001,'status':'ok'},
                         {'x':'X','y':'Z','alpha':0,'beta':1,'distance':.002,'status':'ok'},
                         {'x':'Z','y':'W','alpha':10,'beta':1.2,'distance':.003,'status':'ok'}]

    def test_one_pair_matches_universe_runner(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            portfolio,details,folds,tail=walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,
                                                                 max_pairs=1,screen_method='distance',max_distance=1)
            ordinary,other,other_tail=walk_forward_universe(self.names,self.rows,80,25,self.cfg,self.costs,
                                                              screen_method='distance',max_distance=1)
        self.assertEqual(tail,other_tail)
        self.assertEqual(len(details),len(ordinary))
        for a,b in zip(portfolio,ordinary):
            for key in ('date','equity','cash','turnover','fees','borrow','dividend'):
                self.assertAlmostEqual(a[key],b[key]) if key!='date' else self.assertEqual(a[key],b[key])
        self.assertEqual(folds[0]['selected_pairs'][0]['selected'],other[0]['selected'])

    def test_disjoint_pairs_allocate_and_reconcile(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            portfolio,details,folds,tail=walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,
                                                                 max_pairs=2,screen_method='distance',max_distance=1)
        self.assertEqual((len(portfolio),len(details),tail),(50,100,0))
        self.assertEqual([(p['selected']['x'],p['selected']['y']) for p in folds[0]['selected_pairs']],[('X','Y'),('Z','W')])
        self.assertTrue(all(p['initial_cash']==5000 for p in folds[0]['selected_pairs']))
        for row in portfolio:
            parts=[p for p in details if p['date']==row['date']]
            self.assertEqual(len(parts),2)
            self.assertAlmostEqual(row['equity'],sum(p['equity'] for p in parts))
            self.assertAlmostEqual(row['fees'],sum(p['fees'] for p in parts))
        self.assertTrue(all(next(r for r in portfolio if r['date']==f['test_end'])['open_pairs']==0 for f in folds))
        total=sum(sum(t['net_pnl'] for t in trade_ledger([r for r in details if r['pair_id']==pair['pair_id']]))
                  for fold in folds for pair in fold['selected_pairs'])
        self.assertAlmostEqual(total,portfolio[-1]['equity']-10000)

    def test_no_future_reselection_missing_prices_or_cash_fold(self):
        changed=[(day,list(values)) for day,values in self.rows]
        changed[80][1][1]*=1.01
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            original,_,a,_=walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,screen_method='distance',max_distance=1)
            _,_,b,_=walk_forward_portfolio(self.names,changed,80,25,self.cfg,self.costs,screen_method='distance',max_distance=1)
            self.assertEqual(a[0]['selected_pairs'][0]['selected'],b[0]['selected_pairs'][0]['selected'])
            missing=[(day,list(values)) for day,values in self.rows]; missing[90][1][3]=None
            with self.assertRaisesRegex(ValueError,'missing test price for selected W'):
                walk_forward_portfolio(self.names,missing,80,25,self.cfg,self.costs,allow_missing=True,screen_method='distance',max_distance=1)
        with patch('statarb.universe.distance_screen',return_value=[]):
            cash,details,folds,_=walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,screen_method='distance')
        self.assertFalse(details)
        self.assertTrue(all(r['equity']==10000 and r['open_pairs']==0 for r in cash))
        with self.assertRaises(ValueError): walk_forward_portfolio(self.names,self.rows,80,25,self.cfg,self.costs,max_pairs=True)

    def test_cli_writes_daily_pairs_and_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'wide.csv'); output=os.path.join(d,'portfolio.csv'); pairs=os.path.join(d,'pairs.csv')
            report=os.path.join(d,'report.json'); trades=os.path.join(d,'trades.csv')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*values] for day,values in self.rows)
            cmd=[sys.executable,'-m','statarb.portfolio','--csv',source,'--formation','80','--test-size','25',
                 '--lookback','10','--entry','1.2','--screen-method','distance','--max-distance','1','--max-pairs','2',
                 '--pair-selection','max_cardinality','--output',output,'--pair-daily',pairs,'--report',report,'--trades',trades]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(len(info['folds']),2)
            self.assertEqual(info['pair_selection'],'max_cardinality')
            with open(output,newline='') as f: daily=list(csv.DictReader(f))
            with open(trades,newline='') as f: ledger=list(csv.DictReader(f))
            self.assertEqual(len(daily),50)
            self.assertGreater(len(ledger),0)
            self.assertAlmostEqual(sum(float(t['net_pnl']) for t in ledger),float(daily[-1]['equity'])-1_000_000,places=6)
            bad=cmd[:]; bad[bad.index(output)]=source
            self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)


    def test_cli_no_pairs_produces_valid_empty_detail_files(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'wide.csv'); output=os.path.join(d,'portfolio.csv'); pairs=os.path.join(d,'pairs.csv')
            report=os.path.join(d,'report.json'); trades=os.path.join(d,'trades.csv')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,1,2,3,4] for day,_ in self.rows)
            cmd=[sys.executable,'-m','statarb.portfolio','--csv',source,'--formation','80','--test-size','25',
                 '--lookback','10','--screen-method','distance','--output',output,'--pair-daily',pairs,
                 '--report',report,'--trades',trades]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads(proc.stdout)['selected_pairs'],0)
            for path in (pairs,trades):
                with open(path,newline='') as f:
                    reader=csv.DictReader(f)
                    self.assertIn('pair_id',reader.fieldnames)
                    self.assertEqual(list(reader),[])

    def test_cli_open_fills_symbol_fees_volume_and_impact(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'wide.csv'); opens=os.path.join(d,'opens.csv'); meta=os.path.join(d,'metadata.csv')
            fees=os.path.join(d,'fees.csv'); output=os.path.join(d,'portfolio.csv'); pairs=os.path.join(d,'pairs.csv')
            report=os.path.join(d,'report.json'); trades=os.path.join(d,'trades.csv')
            with open(source,'w',newline='') as f,open(opens,'w',newline='') as o,open(meta,'w',newline='') as m:
                w,ow,mw=csv.writer(f),csv.writer(o),csv.writer(m)
                w.writerow(['date',*self.names]); ow.writerow(['date',*self.names])
                mw.writerow(['date','symbol','eligible','shortable','lot','dividend','split','volume'])
                for i,(day,values) in enumerate(self.rows):
                    w.writerow([day,*values]); ow.writerow([day,*(self.rows[i-1][1] if i else values)])
                    for name in self.names: mw.writerow([day,name,1,1,1,0,1,100000])
            with open(fees,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['symbol','effective_date','buy_bps','sell_bps'])
                for name in self.names: w.writerow([name,'2019-01-01',3,4])
            cmd=[sys.executable,'-m','statarb.portfolio','--csv',source,'--opens',opens,'--fill-at','open',
                 '--metadata',meta,'--symbol-fees',fees,'--impact-bps','100','--max-volume-fraction','.1',
                 '--formation','80','--test-size','25','--lookback','10','--entry','1.2',
                 '--screen-method','distance','--max-distance','1','--max-pairs','2',
                 '--output',output,'--pair-daily',pairs,'--report',report,'--trades',trades]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: info=json.load(f)
            self.assertTrue(all(len(f['selected_pairs'])==2 for f in info['folds']))
            self.assertGreater(info['metrics']['impact_cost'],0)
            with open(trades,newline='') as f: ledger=list(csv.DictReader(f))
            self.assertGreater(len(ledger),0)
            self.assertAlmostEqual(sum(float(t['impact_cost']) for t in ledger),info['metrics']['impact_cost'])
            self.assertAlmostEqual(sum(float(t['net_pnl']) for t in ledger),info['metrics']['total_return']*1000000,places=6)

    def test_cointegration_screen_with_optional_dependencies(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        rows,details,folds,_=walk_forward_portfolio(self.names,self.rows[:105],80,25,self.cfg,self.costs,max_q=1)
        self.assertEqual(len(rows),25)
        self.assertTrue(folds[0]['screen_candidates'])
        self.assertTrue(all('p_adjusted_bh' in candidate for candidate in folds[0]['screen_candidates']))


if __name__=='__main__': unittest.main()
