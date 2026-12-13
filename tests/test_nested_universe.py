import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from statarb import Config, Costs, metrics
from statarb.data import synthetic
from statarb.nested import prepare_candidates
from statarb.nested_universe import nested_universe
from statarb.trades import trade_ledger
from statarb.universe import walk_forward_universe
from statarb.screen import distance_screen


class NestedUniverseTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(130)
        self.names=['X','Y','Z']
        self.data=[(b.date,[b.x,b.y,75+i*.03]) for i,b in enumerate(self.bars)]
        self.base=Config(initial_cash=10000)
        self.costs=Costs(3,10,5,300)
        self.specs=[{'id':'spread','strategy':'spread','signal_mode':'reversion','lookback':10,'entry':1.2,'exit':.3},
                    {'id':'ratio','strategy':'ratio','signal_mode':'reversion','lookback':10,'entry':1.2,'exit':.3}]

    def test_inner_selection_matches_independent_universe_runs(self):
        rows,folds,tail=nested_universe(self.names,self.data,80,20,25,self.base,self.costs,self.specs,
                                        objective='total_return',min_trades=0,screen_method='distance',max_distance=1)
        expected=[]
        for ident,cfg in prepare_candidates(self.specs,self.base):
            inner,inner_folds,_=walk_forward_universe(self.names,self.data[:80],60,20,cfg,self.costs,
                                                       screen_method='distance',max_distance=1)
            expected.append((ident,metrics(inner,10000)['total_return'],inner_folds[0]['selected']))
        for choice,(ident,score,pair) in zip(folds[0]['candidates'],expected):
            self.assertEqual(choice['id'],ident)
            self.assertAlmostEqual(choice['score'],score)
            self.assertEqual(choice['validation_pair'],pair)
        self.assertEqual(folds[0]['selected'],max(expected,key=lambda x:x[1])[0])
        self.assertEqual((len(rows),len(folds),tail),(50,2,0))
        self.assertTrue(all(f['validation_end']<f['test_start'] for f in folds))
        self.assertTrue(all(f['outer_screen']['formation_end']<f['test_start'] for f in folds))
        self.assertTrue(all(next(r for r in rows if r['date']==f['test_end'])['state']==0 for f in folds))
        self.assertAlmostEqual(sum(t['net_pnl'] for t in trade_ledger(rows)),rows[-1]['equity']-10000)

    def test_screen_is_shared_only_for_identical_formation_inputs(self):
        with patch('statarb.universe.distance_screen',wraps=distance_screen) as screen:
            rows,folds,_=nested_universe(self.names,self.data,80,20,25,self.base,self.costs,self.specs,
                                         objective='total_return',min_trades=0,screen_method='distance',max_distance=1)
            # One inner and one outer screen per fold, regardless of candidate count.
            self.assertEqual(screen.call_count,2*len(folds))
            self.assertTrue(all(fold['selected'] is not None for fold in folds))
        cache={}
        with patch('statarb.universe.distance_screen',wraps=distance_screen) as screen:
            _,first,_=walk_forward_universe(self.names,self.data[:105],80,25,self.base,self.costs,
                                             screen_method='distance',max_distance=1,_screen_cache=cache)
            original=first[0]['candidates'][0]['alpha']
            first[0]['candidates'][0]['alpha']=999999
            _,reused,_=walk_forward_universe(self.names,self.data[:105],80,25,self.base,self.costs,
                                              screen_method='distance',max_distance=1,_screen_cache=cache)
            self.assertEqual(screen.call_count,1)
            self.assertEqual(reused[0]['candidates'][0]['alpha'],original)
            changed=[(day,list(values)) for day,values in self.data[:105]]
            changed[40][1][1]*=1.01
            walk_forward_universe(self.names,changed,80,25,self.base,self.costs,
                                  screen_method='distance',max_distance=1,_screen_cache=cache)
            self.assertEqual(screen.call_count,2)

    def test_outer_data_cannot_affect_selection(self):
        rows,folds,_=nested_universe(self.names,self.data,80,20,25,self.base,self.costs,self.specs,
                                     objective='total_return',min_trades=0,screen_method='distance',max_distance=1)
        changed=[(day,list(values)) for day,values in self.data]
        changed[80][1][1]*=1.01
        altered,other,_=nested_universe(self.names,changed,80,20,25,self.base,self.costs,self.specs,
                                         objective='total_return',min_trades=0,screen_method='distance',max_distance=1)
        self.assertEqual(folds[0]['candidates'],other[0]['candidates'])
        self.assertEqual(folds[0]['selected'],other[0]['selected'])
        self.assertEqual(folds[0]['outer_screen']['selected'],other[0]['outer_screen']['selected'])
        for key in ('state','z','qx','qy','sizing_x','sizing_y'):
            self.assertEqual(rows[0][key],altered[0][key])

    def test_validation_drawdown_filter(self):
        kwargs=dict(objective='total_return',min_trades=0,screen_method='distance',max_distance=1)
        _, baseline, _ = nested_universe(self.names,self.data[:105],80,20,25,self.base,self.costs,self.specs,**kwargs)
        losses=[-c['validation_metrics']['max_drawdown'] for c in baseline[0]['candidates']]
        limit=min(losses)
        _, folds, _ = nested_universe(self.names,self.data[:105],80,20,25,self.base,self.costs,self.specs,
                                      max_validation_drawdown=limit,**kwargs)
        for choice,loss in zip(folds[0]['candidates'],losses):
            self.assertEqual(choice['status'],'excess_drawdown' if loss>limit else 'ok')
        eligible=[c for c in folds[0]['candidates'] if c['status']=='ok']
        self.assertEqual(folds[0]['selected'],max(eligible,key=lambda c:c['score'])['id'])
        with self.assertRaises(ValueError):
            nested_universe(self.names,self.data,80,20,25,self.base,self.costs,self.specs,
                            max_validation_drawdown=-1,**kwargs)

    def test_no_qualifying_candidate_is_cash_and_short_tail_reported(self):
        specs=[dict(spec,entry=20) for spec in self.specs]
        rows,folds,tail=nested_universe(self.names,self.data[:132],80,20,25,self.base,self.costs,specs,
                                         objective='total_return',min_trades=1,screen_method='distance',max_distance=1)
        self.assertEqual(tail,0) # fixture has 130 total rows
        self.assertTrue(all(f['selected'] is None for f in folds))
        self.assertTrue(all(r['state']==0 and r['equity']==10000 for r in rows))
        rows,folds,tail=nested_universe(self.names,self.data[:107],80,20,25,self.base,self.costs,specs,
                                         objective='total_return',min_trades=1,screen_method='distance')
        self.assertEqual((len(rows),tail),(25,2))
        with self.assertRaises(ValueError): nested_universe(self.names,self.data,80,75,25,self.base,self.costs,self.specs)

    def test_cli_distance_no_optional_dependencies(self):
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'universe.csv'); candidates=os.path.join(d,'candidates.json')
            out=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json'); ledger=os.path.join(d,'trades.csv')
            with open(source,'w',newline='') as f:
                w=csv.writer(f); w.writerow(['date',*self.names]); w.writerows([day,*values] for day,values in self.data)
            with open(candidates,'w') as f: json.dump(self.specs,f)
            cmd=[sys.executable,'-m','statarb.nested_universe','--csv',source,'--candidates',candidates,
                 '--formation','80','--validation','20','--test-size','25','--objective','total_return',
                 '--screen-method','distance','--max-distance','1','--min-trades','0','--max-validation-drawdown','1',
                 '--end-date',self.data[129][0],'--output',out,'--report',report]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: info=json.load(f)
            self.assertEqual(info['screen_method'],'distance')
            self.assertEqual(info['max_validation_drawdown'],1)
            self.assertEqual(info['input_end'],self.data[129][0])
            self.assertEqual(len(info['folds']),2)
            self.assertEqual(len(info['input_sha256']),64)
            subprocess.run([sys.executable,'-m','statarb.trades','--csv',out,'--output',ledger],check=True,capture_output=True,text=True)
            bad=cmd[:]; bad[bad.index(out)]=candidates
            self.assertNotEqual(subprocess.run(bad,capture_output=True).returncode,0)


    def test_cointegration_cli_with_optional_dependency(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        with tempfile.TemporaryDirectory() as d:
            source=os.path.join(d,'universe.csv'); candidates=os.path.join(d,'candidates.json')
            output=os.path.join(d,'daily.csv'); report=os.path.join(d,'report.json')
            with open(source,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date',*self.names]); writer.writerows([day,*values] for day,values in self.data[:105])
            with open(candidates,'w') as f: json.dump(self.specs,f)
            cmd=[sys.executable,'-m','statarb.nested_universe','--csv',source,'--candidates',candidates,
                 '--formation','80','--validation','20','--test-size','25','--objective','total_return',
                 '--max-q','1','--min-trades','0','--output',output,'--report',report]
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            with open(report) as f: result=json.load(f)
            self.assertEqual(result['screen_method'],'cointegration')
            self.assertEqual(result['fdr_method'],'bh')
            self.assertTrue(all('p_adjusted_bh' in candidate for candidate in result['folds'][0]['candidates'][0]['screen_candidates']))


if __name__=='__main__': unittest.main()
