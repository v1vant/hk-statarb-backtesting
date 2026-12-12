import math
import unittest
from dataclasses import replace
from unittest.mock import patch
from statarb import Config, Costs
from statarb.data import synthetic
from statarb.metadata import SymbolDay
from statarb.universe import walk_forward_universe


class FormationTurnoverTests(unittest.TestCase):
    def setUp(self):
        a,b=synthetic(105,42),synthetic(105,8)
        self.names=['X','Y','Z','W']
        self.rows=[(first.date,[first.x,first.y,second.x,second.y]) for first,second in zip(a,b)]
        self.metadata={(day,name):SymbolDay(True,True,1,0,1,volume=0 if name=='Z' else 1000,
                                           group='bank' if name in ('X','Y') else 'transport')
                       for day,_ in self.rows for name in self.names}
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)

    def test_formation_filter_and_future_volume_isolation(self):
        _,folds,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                         screen_method='distance',max_distance=1,min_avg_turnover=50000)
        fold=folds[0]
        self.assertIn('below_min_avg_turnover',fold['excluded_symbols']['Z'])
        expected=math.fsum(values[0]*1000/80 for _,values in self.rows[:80])
        self.assertAlmostEqual(fold['formation_avg_turnover']['X'],expected)
        self.assertTrue(all('Z' not in (r['x'],r['y']) for r in fold['candidates']))
        changed=dict(self.metadata); day=self.rows[80][0]
        changed[(day,'Z')]=replace(changed[(day,'Z')],volume=1e9)
        _,other,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=changed,
                                         screen_method='distance',max_distance=1,min_avg_turnover=50000)
        self.assertEqual(fold['candidates'],other[0]['candidates'])
        self.assertEqual(fold['formation_avg_turnover'],other[0]['formation_avg_turnover'])

    def test_group_filter_combines_and_missing_prices_are_not_filled(self):
        rows=[(day,list(values)) for day,values in self.rows]; rows[10][1][0]=None
        _,folds,_=walk_forward_universe(self.names,rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                        allow_missing=True,same_group=True,screen_method='distance',
                                        max_distance=1,min_avg_turnover=50000)
        self.assertIn('missing_formation_price',folds[0]['excluded_symbols']['X'])
        self.assertIsNone(folds[0]['formation_avg_turnover']['X'])
        self.assertIn('below_min_avg_turnover',folds[0]['excluded_symbols']['Z'])
        self.assertEqual(folds[0]['candidates'],[])
        self.assertIsNone(folds[0]['selected'])
        for bad in (-1,float('nan'),True):
            with self.assertRaises(ValueError):
                walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                       screen_method='distance',min_avg_turnover=bad)
        with self.assertRaisesRegex(ValueError,'complete per-symbol volume'):
            walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),screen_method='distance',min_avg_turnover=1)

    def test_raw_price_and_volume_split_units_preserve_turnover(self):
        split_rows=[(day,[values[0] if i<40 else values[0]/2,*values[1:]])
                    for i,(day,values) in enumerate(self.rows)]
        split_metadata=dict(self.metadata)
        for i,(day,_) in enumerate(self.rows):
            if i>=40:
                split_metadata[(day,'X')]=replace(split_metadata[(day,'X')],volume=2000,split=2 if i==40 else 1)
        _,base,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                       screen_method='distance',max_distance=1,min_avg_turnover=50000)
        _,split,_=walk_forward_universe(self.names,split_rows,80,25,self.cfg,Costs(),metadata=split_metadata,
                                        screen_method='distance',max_distance=1,min_avg_turnover=50000)
        self.assertAlmostEqual(base[0]['formation_avg_turnover']['X'],split[0]['formation_avg_turnover']['X'])
        self.assertEqual(base[0]['excluded_symbols'],split[0]['excluded_symbols'])
        for original,adjusted in zip(base[0]['candidates'],split[0]['candidates']):
            self.assertEqual((original['x'],original['y']),(adjusted['x'],adjusted['y']))
            self.assertAlmostEqual(original['distance'],adjusted['distance'])

    def test_turnover_filter_precedes_multiple_testing(self):
        try: import statsmodels
        except ImportError: self.skipTest('optional statsmodels not installed')
        # X, Y and W survive: exactly three tests, excluding all Z pairs.
        with patch('statsmodels.tsa.stattools.coint',side_effect=[(-3,.01,None),(-3,.02,None),(-3,.04,None)]) as coint:
            _,folds,_=walk_forward_universe(self.names,self.rows,80,25,self.cfg,Costs(),metadata=self.metadata,
                                             min_avg_turnover=50000,max_q=1)
        self.assertEqual(coint.call_count,3)
        self.assertEqual([round(r['p_adjusted_bh'],6) for r in folds[0]['candidates']],[.03,.03,.04])
        self.assertEqual(len(folds[0]['candidates']),3)


if __name__=='__main__': unittest.main()
