import csv
from dataclasses import replace
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from statarb import Bar, Config, Costs, backtest
from statarb.data import synthetic
from statarb.fees import TaxRate, TaxSchedule
from statarb.metadata import SymbolDay
from statarb.trades import trade_ledger
from statarb.universe import walk_forward_universe

class UniverseOpenTests(unittest.TestCase):
    def setUp(self):
        bars=synthetic(155)
        self.names=['X','Y','Z']
        self.data=[(b.date,[b.x,b.y,75+i*.02]) for i,b in enumerate(bars)]
        self.opens=[(day,list(self.data[i-1][1] if i else values)) for i,(day,values) in enumerate(self.data)]
        self.cfg=Config(lookback=10,entry=.5,exit=.1,initial_cash=10000,fill_at='open')
        self.costs=Costs(3,10,5,300)
        self.selected={'x':'X','y':'Y','alpha':10,'beta':1.2,'p_adjusted_bh':.001,'status':'ok'}

    def run_test(self,data=None,opens=None,**kwargs):
        with patch('statarb.universe.screen',return_value=[self.selected]):
            return walk_forward_universe(self.names,data or self.data,80,25,self.cfg,self.costs,
                                         open_observations=self.opens if opens is None else opens,**kwargs)

    def test_open_fills_match_independent_pair_and_ledger(self):
        rows,folds,_=self.run_test()
        history=[Bar(d,v[0],v[1],x_open=o[0],y_open=o[1]) for (d,v),(_,o) in zip(self.data[:80],self.opens[:80])]
        test=[Bar(d,v[0],v[1],x_open=o[0],y_open=o[1]) for (d,v),(_,o) in zip(self.data[80:105],self.opens[80:105])]
        expected=backtest(test,10,1.2,self.cfg,self.costs,history,liquidate=True)
        for actual,reference in zip(rows[:25],expected):
            self.assertEqual({k:actual[k] for k in reference},reference)
        self.assertEqual(rows[24]['state'],0)
        ledger=trade_ledger(rows)
        self.assertTrue(ledger)
        self.assertAlmostEqual(sum(t['net_pnl'] for t in ledger),rows[-1]['equity']-10000)
        self.assertTrue(all(f['formation_end']<f['test_start'] for f in folds))

    def test_current_close_and_open_do_not_choose_entry_shares(self):
        baseline,folds,_=self.run_test()
        self.assertNotEqual(baseline[0]['state'],0)
        data=[(d,list(v)) for d,v in self.data]; data[80][1][1]*=1.3
        changed,changed_folds,_=self.run_test(data=data)
        self.assertEqual(folds[0]['selected'],changed_folds[0]['selected'])
        for key in ('state','z','qx','qy','sizing_x','sizing_y','x_fill','y_fill'):
            self.assertEqual(baseline[0][key],changed[0][key])
        opens=[(d,list(v)) for d,v in self.opens]; opens[80][1][1]*=1.3
        changed,_,_=self.run_test(opens=opens)
        for key in ('state','z','qx','qy','sizing_x','sizing_y'):
            self.assertEqual(baseline[0][key],changed[0][key])
        self.assertNotEqual(baseline[0]['y_fill'],changed[0]['y_fill'])

    def test_missing_selected_open_fails_without_reselection(self):
        opens=[(d,list(v)) for d,v in self.opens]; opens[100][1][1]=None
        with patch('statarb.universe.screen',return_value=[self.selected,{'x':'X','y':'Z','beta':1,'p_adjusted_bh':.002,'status':'ok'}]) as mock:
            with self.assertRaisesRegex(ValueError,'missing test open for selected Y'):
                walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs,open_observations=opens)
            self.assertEqual(mock.call_count,1)
        opens=[(d,list(v)) for d,v in self.opens]; opens[0][1][0]=None; opens[90][1][2]=None
        rows,_,_=self.run_test(opens=opens)
        self.assertEqual(len(rows),75)

    def test_open_grid_alignment_validation(self):
        with self.assertRaisesRegex(ValueError,'open fills require'):
            walk_forward_universe(self.names,self.data,80,25,self.cfg,self.costs)
        with self.assertRaisesRegex(ValueError,'omit them for close'):
            walk_forward_universe(self.names,self.data,80,25,replace(self.cfg,fill_at='close'),self.costs,open_observations=self.opens)
        with self.assertRaisesRegex(ValueError,'dates must match'):
            self.run_test(opens=self.opens[:-1])
        changed=[(d,list(v)) for d,v in self.opens]; changed[2][1][0]=float('nan')
        with self.assertRaisesRegex(ValueError,'invalid open price'): self.run_test(opens=changed)

    def test_metadata_and_symbol_fees_work_with_open_fills(self):
        metadata={(day,name):SymbolDay(True,True,1,0,1,10000,300,False) for day,_ in self.data for name in self.names}
        fees={name:TaxSchedule((TaxRate('2019-01-01',rate,rate),)) for name,rate in [('X',1),('Y',20),('Z',5)]}
        rows,_,_=self.run_test(metadata=metadata,symbol_fees=fees)
        first=next(row for row in rows if row['state'])
        self.assertAlmostEqual(first['tax_x'],abs(first['qx']*first['x_fill'])*1/10000)
        self.assertAlmostEqual(first['tax_y'],abs(first['qy']*first['y_fill'])*20/10000)
        self.assertTrue(any(row['borrow']>0 for row in rows))

    def test_split_adjusts_universe_open_sizing(self):
        metadata={(day,name):SymbolDay(True,True,1,0,1) for day,_ in self.data for name in self.names}
        base,_,_=self.run_test(metadata=metadata)
        changed_meta=dict(metadata)
        day=self.data[80][0]
        changed_meta[(day,'X')]=replace(changed_meta[(day,'X')],split=2)
        closes=[(d,[v[0]/2 if i>=80 else v[0],*v[1:]]) for i,(d,v) in enumerate(self.data)]
        opens=[(d,[v[0]/2 if i>=80 else v[0],*v[1:]]) for i,(d,v) in enumerate(self.opens)]
        adjusted,_,_=self.run_test(data=closes,opens=opens,metadata=changed_meta)
        self.assertNotEqual(base[0]['state'],0)
        self.assertEqual(adjusted[0]['state'],base[0]['state'])
        self.assertEqual(adjusted[0]['x_split'],2)
        self.assertAlmostEqual(adjusted[0]['sizing_x'],base[0]['sizing_x']/2)
        self.assertAlmostEqual(adjusted[0]['x_fill'],base[0]['x_fill']/2)
        self.assertLessEqual(abs(adjusted[0]['qx']-2*base[0]['qx']),1)
        self.assertEqual(adjusted[0]['qy'],base[0]['qy'])

    def test_cli_end_to_end_and_rejects_unaligned_or_overwritten_input(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as directory:
            closes=os.path.join(directory,'close.csv'); opens=os.path.join(directory,'open.csv'); meta=os.path.join(directory,'meta.csv'); out=os.path.join(directory,'result.csv'); report=os.path.join(directory,'report.json'); ledger=os.path.join(directory,'ledger.csv')
            subprocess.run([sys.executable,'-m','examples.make_synthetic_universe','--output',closes,'--opens-output',opens,'--metadata-output',meta],check=True,capture_output=True,text=True)
            cmd=[sys.executable,'-m','statarb.universe','--csv',closes,'--opens',opens,'--fill-at','open','--metadata',meta,'--max-q','1','--entry','1.2','--output',out,'--report',report]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as f: result=json.load(f)
            self.assertEqual(result['config']['fill_at'],'open')
            self.assertEqual(len(result['opens_sha256']),64)
            subprocess.run([sys.executable,'-m','statarb.trades','--csv',out,'--output',ledger],check=True,capture_output=True,text=True)
            with open(out,newline='') as f: rows=list(csv.DictReader(f))
            with open(ledger,newline='') as f: trades=list(csv.DictReader(f))
            self.assertTrue(trades)
            self.assertAlmostEqual(sum(float(t['net_pnl']) for t in trades),float(rows[-1]['equity'])-1_000_000)
            chosen=next(fold for fold in result['folds'] if fold['selected'])
            with open(opens,newline='') as f: open_rows=list(csv.DictReader(f))
            for row in open_rows:
                if row['date']==chosen['test_start']: row[chosen['selected']['x']]=''
            missing=os.path.join(directory,'missing.csv'); missing_report=os.path.join(directory,'missing-report.json')
            with open(opens,'w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=['date','X','Y','Z']); w.writeheader(); w.writerows(open_rows)
            missing_cmd=cmd[:-4]+['--output',missing,'--report',missing_report]
            proc=subprocess.run(missing_cmd,capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn('missing test open for selected',proc.stderr)
            self.assertFalse(os.path.exists(missing)); self.assertFalse(os.path.exists(missing_report))
            with open(opens) as f: original=f.read()
            proc=subprocess.run([sys.executable,'-m','statarb.universe','--csv',closes,'--opens',opens,'--fill-at','open','--output',opens],capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            with open(opens) as f: self.assertEqual(f.read(),original)
            with open(opens,newline='') as f: o=list(csv.reader(f))
            o[0][1],o[0][2]=o[0][2],o[0][1]
            with open(opens,'w',newline='') as f: csv.writer(f).writerows(o)
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn('symbol columns must match in order',proc.stderr)

if __name__=='__main__': unittest.main()
