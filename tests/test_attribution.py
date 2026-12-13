import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch
from statarb import Config, Costs
from statarb.core import flat_rows
from statarb.attribution import portfolio_attribution, summarize_pairs
from statarb.data import synthetic
from statarb.metadata import SymbolDay
from statarb.portfolio import walk_forward_portfolio


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=lambda name:os.path.join(self.tmp.name,name)
        a,b=synthetic(130,42),synthetic(130,8); names=['X','Y','Z','W']
        data=[(u.date,[u.x,u.y,v.x,v.y]) for u,v in zip(a,b)]
        metadata={(day,name):SymbolDay(True,True,1,.1,1,dividend_withholding=.2) for day,_ in data for name in names}
        candidates=[dict(x='X',y='Y',alpha=10,beta=1.2,distance=.001,status='ok'),
                    dict(x='Z',y='W',alpha=10,beta=1.2,distance=.002,status='ok')]
        cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
        self.names,self.data,self.metadata,self.candidates,self.cfg=names,data,metadata,candidates,cfg
        with patch('statarb.universe.distance_screen',side_effect=[candidates,[]]):
            self.daily,self.pairs,self.folds,_=walk_forward_portfolio(names,data,80,25,cfg,Costs(3,10,5,300),
                metadata=metadata,screen_method='distance',max_distance=1,max_sleeve_fraction=.3)
        self.portfolio=self.path('portfolio.csv'); self.pair_path=self.path('pairs.csv')
        for path,rows in ((self.portfolio,self.daily),(self.pair_path,self.pairs)):
            with open(path,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
        self.report={'folds':self.folds}

    def test_reconciles_sleeves_cash_reserve_and_cash_only_fold(self):
        result=portfolio_attribution(self.portfolio,self.pair_path,self.report)
        self.assertEqual(len(result['sleeves']),2)
        self.assertEqual(len(result['folds']),2)
        self.assertEqual(result['folds'][1]['sleeves'],0)
        self.assertAlmostEqual(result['folds'][1]['net_pnl'],0)
        self.assertAlmostEqual(sum(r['net_pnl'] for r in result['sleeves']),result['net_pnl'])
        self.assertAlmostEqual(sum(r['contribution_to_initial_equity'] for r in result['sleeves']),result['total_return'])
        self.assertAlmostEqual(result['ending_equity'],self.daily[-1]['equity'])
        self.assertGreater(sum(r['dividend_withholding'] for r in result['sleeves']),0)
        self.assertGreater(sum(r['closed_trades'] for r in result['sleeves']),0)

    def test_all_cash_portfolio_has_zero_attribution(self):
        bars=synthetic(105); names=['X','Y']; data=[(bar.date,[bar.x,bar.y]) for bar in bars]
        with patch('statarb.universe.distance_screen',return_value=[]):
            daily,details,folds,_=walk_forward_portfolio(names,data,80,25,Config(lookback=10),Costs(),screen_method='distance')
        self.assertEqual(details,[])
        portfolio=self.path('cash.csv'); pairs=self.path('empty-sleeves.csv')
        with open(portfolio,'w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=daily[0]); writer.writeheader(); writer.writerows(daily)
        with open(pairs,'w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=[*flat_rows(['2000-01-01'],1)[0], 'fold','pair_id','x','y']); writer.writeheader()
        result=portfolio_attribution(portfolio,pairs,{'folds':folds})
        self.assertEqual(result['sleeves'],[])
        self.assertEqual(result['pair_summary'],[])
        self.assertEqual(result['total_return'],0)
        self.assertEqual(result['folds'][0]['reserve_cash'],1000000)

    def test_repeated_pairs_aggregate_across_folds(self):
        with patch('statarb.universe.distance_screen',return_value=self.candidates):
            daily,pairs,folds,_=walk_forward_portfolio(self.names,self.data,80,25,self.cfg,Costs(3,10,5,300),
                metadata=self.metadata,screen_method='distance',max_distance=1,max_sleeve_fraction=.3)
        for path,rows in ((self.portfolio,daily),(self.pair_path,pairs)):
            with open(path,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
        result=portfolio_attribution(self.portfolio,self.pair_path,{'folds':folds})
        self.assertEqual(len(result['sleeves']),4)
        self.assertEqual(len(result['pair_summary']),2)
        self.assertTrue(all(pair['selections']==2 for pair in result['pair_summary']))
        for pair in result['pair_summary']:
            sleeves=[r for r in result['sleeves'] if (r['x'],r['y'])==(pair['x'],pair['y'])]
            self.assertAlmostEqual(pair['net_pnl'],sum(r['net_pnl'] for r in sleeves))
            self.assertEqual(pair['closed_trades'],sum(r['closed_trades'] for r in sleeves))
            self.assertAlmostEqual(pair['fees'],sum(r['fees'] for r in sleeves))
        self.assertAlmostEqual(sum(p['contribution_to_initial_equity'] for p in result['pair_summary']),result['total_return'])

    def test_ordered_pairs_and_unknown_components(self):
        template={'start':'2024-01-01','end':'2024-01-03','closed_trades':1,'fees':1.,'borrow':2.,
                  'dividends':3.,'dividend_withholding':None}
        records=[dict(template,x='X',y='Y',net_pnl=10),dict(template,x='X',y='Y',net_pnl=-4),
                 dict(template,x='Y',y='X',net_pnl=1)]
        summary=summarize_pairs(records,100)
        self.assertEqual([(p['x'],p['y']) for p in summary],[('X','Y'),('Y','X')])
        self.assertEqual(summary[0]['net_pnl'],6)
        self.assertEqual((summary[0]['positive_sleeves'],summary[0]['negative_sleeves']),(1,1))
        self.assertIsNone(summary[0]['dividend_withholding'])
        self.assertAlmostEqual(summary[0]['contribution_to_initial_equity'],.06)

    def test_rejects_corrupted_allocations_and_carry(self):
        changed=deepcopy(self.report); changed['folds'][0]['selected_pairs'][0]['initial_cash']+=100
        with self.assertRaisesRegex(ValueError,'ledger P&L does not reconcile|allocations and reserve'):
            portfolio_attribution(self.portfolio,self.pair_path,changed)
        changed=deepcopy(self.report); changed['folds'][1]['initial_cash']+=1
        with self.assertRaisesRegex(ValueError,'capital does not match'):
            portfolio_attribution(self.portfolio,self.pair_path,changed)
        changed=deepcopy(self.report); del changed['folds'][0]['selected_pairs'][0]['initial_cash']
        with self.assertRaisesRegex(ValueError,'requires initial_cash'):
            portfolio_attribution(self.portfolio,self.pair_path,changed)

    def test_cli_outputs_and_guard(self):
        selection=self.path('selection.json'); output=self.path('attribution.json'); sleeves=self.path('sleeves.csv'); pairs=self.path('pairs-summary.csv')
        with open(selection,'w') as f: json.dump(self.report,f)
        cmd=[sys.executable,'-m','statarb.attribution','--portfolio',self.portfolio,'--pair-daily',self.pair_path,
             '--selection-report',selection,'--output',output,'--sleeves',sleeves,'--pair-summary',pairs]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        with open(output) as f: info=json.load(f)
        with open(sleeves,newline='') as f: details=list(csv.DictReader(f))
        self.assertEqual(len(details),2)
        with open(pairs,newline='') as f: pair_rows=list(csv.DictReader(f))
        self.assertEqual(len(pair_rows),2)
        self.assertEqual(len(info['selection_report_sha256']),64)
        self.assertAlmostEqual(sum(float(r['net_pnl']) for r in details),info['net_pnl'])
        self.assertNotEqual(subprocess.run(cmd[:-1]+[selection],capture_output=True).returncode,0)


if __name__=='__main__': unittest.main()
