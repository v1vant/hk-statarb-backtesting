import csv
from dataclasses import replace
import json
import os
import subprocess
import sys
import tempfile
import unittest
from statarb import Config, Costs, backtest, fit_ols, metrics
from statarb.data import synthetic
from statarb.nested import nested_walk_forward, prepare_candidates
from statarb.trades import trade_ledger

class NestedSelectionTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(200)
        self.base=Config(initial_cash=10000)
        self.costs=Costs(3,10,5,300)
        self.specs=[{'id':'s','strategy':'spread','signal_mode':'reversion','lookback':10,'entry':1.2,'exit':.3},
                    {'id':'r','strategy':'ratio','signal_mode':'reversion','lookback':10,'entry':1.2,'exit':.3},
                    {'id':'m','strategy':'spread','signal_mode':'momentum','lookback':10,'entry':1.2,'exit':.3}]

    def test_selected_candidate_matches_independent_inner_backtests(self):
        rows,folds,tail=nested_walk_forward(self.bars,80,25,25,self.base,self.costs,self.specs,'total_return',1)
        train=self.bars[:55]; validation=self.bars[55:80]
        independently=[]
        for ident,cfg in prepare_candidates(self.specs,self.base):
            alpha,beta=fit_ols(train) if cfg.strategy=='spread' else (0,1)
            result=backtest(validation,alpha,beta,cfg,self.costs,train,liquidate=True)
            score=metrics(result,10000)['total_return']; count=len(trade_ledger(result))
            independently.append((ident,score,count))
        valid=[item for item in independently if item[2]>=1]
        expected=max(valid,key=lambda item:item[1])
        self.assertEqual(folds[0]['selected'],expected[0])
        self.assertAlmostEqual(folds[0]['selection_score'],expected[1])
        for choice,independent in zip(folds[0]['candidates'],independently):
            self.assertEqual(choice['id'],independent[0])
            self.assertEqual(choice['closed_trades'],independent[2])
            if choice['status']=='ok': self.assertAlmostEqual(choice['score'],independent[1])
        self.assertEqual(tail,0); self.assertEqual(len(rows),120)

    def test_future_changes_do_not_change_first_selection_or_order_size(self):
        original,folds,_=nested_walk_forward(self.bars,80,25,25,self.base,self.costs,self.specs,'total_return',1)
        changed=list(self.bars); changed[80]=replace(changed[80],y=changed[80].y*1.01)
        altered,newfolds,_=nested_walk_forward(changed,80,25,25,self.base,self.costs,self.specs,'total_return',1)
        self.assertEqual(folds[0]['candidates'],newfolds[0]['candidates'])
        self.assertEqual(folds[0]['selected'],newfolds[0]['selected'])
        for key in ('state','z','qx','qy','sizing_x','sizing_y'):
            self.assertEqual(original[0][key],altered[0][key])

    def test_dates_capital_and_flat_fold_boundaries(self):
        rows,folds,_=nested_walk_forward(self.bars,80,25,25,self.base,self.costs,self.specs)
        for f in folds:
            self.assertLess(f['inner_train_end'],f['validation_start'])
            self.assertEqual(f['validation_end'],f['outer_train_end'])
            self.assertLess(f['outer_train_end'],f['test_start'])
            self.assertEqual(next(r for r in rows if r['date']==f['test_end'])['state'],0)
        ledger=trade_ledger(rows)
        self.assertAlmostEqual(sum(t['net_pnl'] for t in ledger),rows[-1]['equity']-10000)
        self.assertTrue(all(t['status']=='closed' for t in ledger))

    def test_no_qualifying_candidate_stays_flat_and_tie_is_ordered(self):
        high=[dict(self.specs[0],id='first',entry=20),dict(self.specs[1],id='second',entry=20)]
        rows,folds,_=nested_walk_forward(self.bars,80,25,25,self.base,self.costs,high,'total_return',1)
        self.assertTrue(all(f['selected'] is None for f in folds))
        self.assertTrue(all(r['equity']==10000 and r['state']==0 for r in rows))
        self.assertTrue(all(c['status']=='insufficient_trades' for f in folds for c in f['candidates']))
        _,folds,_=nested_walk_forward(self.bars,80,25,25,self.base,self.costs,high,'total_return',0)
        self.assertTrue(all(f['selected']=='first' for f in folds))
        _,folds,_=nested_walk_forward(self.bars,80,25,25,self.base,self.costs,high,'sharpe',0)
        self.assertTrue(all(f['selected'] is None for f in folds))
        self.assertTrue(all(c['status']=='undefined_score' for f in folds for c in f['candidates']))

    def test_insolvent_validation_is_reported_not_selected(self):
        rows,folds,_=nested_walk_forward(self.bars,80,25,25,self.base,Costs(annual_borrow_bps=100_000_000),self.specs,'total_return',1)
        self.assertTrue(any(c['status']=='insolvent' for f in folds for c in f['candidates']))
        self.assertTrue(all(f['selected'] is None or next(c for c in f['candidates'] if c['id']==f['selected'])['status']=='ok' for f in folds))

    def test_invalid_spread_fit_does_not_hide_other_candidates(self):
        bars=[replace(bar,x=100) for bar in self.bars]
        _,folds,_=nested_walk_forward(bars,80,25,25,self.base,self.costs,self.specs[:2],'total_return',0)
        self.assertTrue(all(f['candidates'][0]['status']=='fit_error' for f in folds))
        self.assertTrue(all(f['selected']=='r' for f in folds))

    def test_validate_inputs_and_short_tail(self):
        for specs in ([],[self.specs[0],self.specs[0]],[dict(self.specs[0],lookback=10.5)],
                      [dict(self.specs[0],entry=True)],[dict(self.specs[0],extra=1)]):
            with self.assertRaises(ValueError): prepare_candidates(specs,self.base)
        with self.assertRaises(ValueError): nested_walk_forward(self.bars,80,75,25,self.base,self.costs,self.specs)
        with self.assertRaises(ValueError): nested_walk_forward(self.bars,80,25,25,self.base,self.costs,self.specs,'unknown')
        rows,_,tail=nested_walk_forward(self.bars[:132],80,25,25,self.base,self.costs,self.specs)
        self.assertEqual((len(rows),tail),(50,2))
        with_open=replace(self.base,fill_at='open')
        altered=list(self.bars[:132]); altered[-1]=replace(altered[-1],x_open=None)
        rows,_,tail=nested_walk_forward(altered,80,25,25,with_open,self.costs,self.specs)
        self.assertEqual((len(rows),tail),(50,2))

    def test_validation_drawdown_filter(self):
        _, baseline, _ = nested_walk_forward(self.bars[:105],80,25,25,self.base,self.costs,
                                              self.specs,'total_return',0)
        losses = [-c['validation_metrics']['max_drawdown'] for c in baseline[0]['candidates']]
        limit = min(losses)
        _, folds, _ = nested_walk_forward(self.bars[:105],80,25,25,self.base,self.costs,
                                          self.specs,'total_return',0,max_validation_drawdown=limit)
        for choice, loss in zip(folds[0]['candidates'],losses):
            self.assertEqual(choice['status'], 'excess_drawdown' if loss > limit else 'ok')
        eligible = [c for c in folds[0]['candidates'] if c['status']=='ok']
        self.assertEqual(folds[0]['selected'],max(eligible,key=lambda c:c['score'])['id'])
        with self.assertRaises(ValueError):
            nested_walk_forward(self.bars,80,25,25,self.base,self.costs,self.specs,max_validation_drawdown=float('nan'))

    def test_cli_end_to_end_with_cutoff_and_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            source=os.path.join(directory,'prices.csv'); candidates=os.path.join(directory,'candidates.json')
            out=os.path.join(directory,'daily.csv'); report=os.path.join(directory,'report.json'); ledger=os.path.join(directory,'trades.csv')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date','x','y','x_open','y_open'])
                for b in self.bars: w.writerow([b.date,b.x,b.y,b.x_open,b.y_open])
            with open(candidates,'w') as f: json.dump(self.specs,f)
            cutoff=self.bars[154].date
            cmd=[sys.executable,'-m','statarb.nested','--csv',source,'--candidates',candidates,'--formation','80','--validation','25','--test-size','25','--objective','total_return','--fill-at','open','--max-validation-drawdown','1','--end-date',cutoff,'--output',out,'--report',report]
            subprocess.run(cmd,check=True,capture_output=True,text=True)
            with open(report) as f: data=json.load(f)
            self.assertEqual(data['input_end'],cutoff); self.assertEqual(len(data['candidate_sha256']),64)
            self.assertEqual(data['max_validation_drawdown'],1)
            with open(out,newline='') as f: daily=list(csv.DictReader(f))
            self.assertEqual(len(daily),75)
            subprocess.run([sys.executable,'-m','statarb.trades','--csv',out,'--output',ledger],check=True,capture_output=True,text=True)
            with open(ledger,newline='') as f: trades=list(csv.DictReader(f))
            self.assertAlmostEqual(sum(float(t['net_pnl']) for t in trades),float(daily[-1]['equity'])-1_000_000)
            # Values after the cutoff are neither parsed nor used for selection.
            with open(source,newline='') as f: source_rows=list(csv.reader(f))
            source_rows[180][1]='not-a-price'
            with open(source,'w',newline='') as f: csv.writer(f).writerows(source_rows)
            out2=os.path.join(directory,'daily2.csv'); report2=os.path.join(directory,'report2.json')
            subprocess.run(cmd[:-4]+['--output',out2,'--report',report2],check=True,capture_output=True,text=True)
            with open(out2,newline='') as f: self.assertEqual(list(csv.DictReader(f)),daily)
            with open(report2) as f: later=json.load(f)
            self.assertEqual(later['folds'],data['folds'])
            self.assertNotEqual(later['input_sha256'],data['input_sha256'])
            before=open(candidates).read()
            bad=subprocess.run(cmd[:-4]+['--output',candidates,'--report',report],capture_output=True,text=True)
            self.assertNotEqual(bad.returncode,0)
            with open(candidates) as f: self.assertEqual(f.read(),before)

if __name__=='__main__': unittest.main()
