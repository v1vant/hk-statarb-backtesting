import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest, fit_ols
from statarb.data import synthetic
from statarb.walkforward import walk_forward

class WalkForwardTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(152)
        self.config=Config(lookback=10, entry=1.2, exit=.3, initial_cash=10000)
        self.costs=Costs(3,10,5,300)

    def test_window_lengths_must_be_integers(self):
        for formation,test_size in ((80.0,25),(80,25.0),(True,25),(80,True)):
            with self.subTest(formation=formation,test_size=test_size):
                with self.assertRaises(ValueError):
                    walk_forward(self.bars,formation,test_size,self.config,self.costs)

    def test_disjoint_folds_and_carried_capital(self):
        rows, folds, tail=walk_forward(self.bars, 80, 25, self.config, self.costs)
        self.assertEqual(tail, 0)
        self.assertEqual(len(rows), 72)
        self.assertEqual([r['date'] for r in rows], [b.date for b in self.bars[80:]])
        self.assertEqual(len(folds), 3)
        for f in folds:
            self.assertLess(f['formation_end'], f['test_start'])
            self.assertEqual(next(r for r in rows if r['date']==f['test_end'])['state'], 0)
            endrow=next(r for r in rows if r['date']==f['test_end'])
            self.assertEqual((endrow['qx'],endrow['qy']), (0,0))
        first_end=next(r for r in rows if r['date']==folds[0]['test_end'])
        self.assertAlmostEqual(first_end['equity'],10000*(1+folds[0]['metrics']['total_return']))
        self.assertAlmostEqual(rows[-1]['equity'],10000*__import__('math').prod(1+f['metrics']['total_return'] for f in folds))

    def test_prefix_invariant_against_future_changes(self):
        original,_,_=walk_forward(self.bars,80,25,self.config,self.costs)
        changed=list(self.bars); changed[120]=replace(changed[120],y=changed[120].y*1.5)
        altered,_,_=walk_forward(changed,80,25,self.config,self.costs)
        self.assertEqual(original[:40],altered[:40])

    def test_terminal_liquidation_has_cost(self):
        train,test=self.bars[:80],self.bars[80:105]
        a,b=fit_ols(train)
        baseline=backtest(test,a,b,self.config,self.costs,train)
        closed=backtest(test,a,b,self.config,self.costs,train,liquidate=True)
        # Both agree until the known final close; a position at the boundary is closed.
        self.assertEqual(baseline[:-1],closed[:-1])
        self.assertEqual((closed[-1]['qx'],closed[-1]['qy']),(0,0))
        if baseline[-2]['state']:
            self.assertGreater(closed[-1]['turnover'],0)
            self.assertGreater(closed[-1]['fees'],0)

    def test_liquidation_charges_known_notional_and_suppresses_entry(self):
        history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        test=[Bar('2020-01-06',10,13),Bar('2020-01-07',10,13),Bar('2020-01-08',10,13)]
        config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)
        result=backtest(test,0,1,config,Costs(commission_bps=100),history,liquidate=True)
        self.assertEqual(result[0]['state'],-1)
        self.assertEqual(result[1]['state'],-1)
        self.assertEqual(result[2]['state'],0)
        self.assertAlmostEqual(result[0]['fees'],10)
        self.assertAlmostEqual(result[2]['turnover'],1000)
        self.assertAlmostEqual(result[2]['fees'],10)
        self.assertAlmostEqual(result[2]['equity'],980)

    def test_short_tail_explicitly_reported(self):
        rows, folds, tail=walk_forward(self.bars[:132],80,25,self.config,self.costs)
        self.assertEqual((len(rows),len(folds),tail),(50,2,2))
        with self.assertRaises(ValueError): walk_forward(self.bars,80,2,self.config,self.costs)

if __name__=='__main__': unittest.main()
