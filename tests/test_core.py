import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest, fit_ols, metrics
from statarb.data import synthetic

class FrameworkTests(unittest.TestCase):
    def setUp(self):
        self.bars=synthetic(150)
        self.train=self.bars[:80]; self.test=self.bars[80:]
        self.alpha,self.beta=fit_ols(self.train)
        self.cfg=Config(lookback=10,entry=1.2,exit=.3,initial_cash=10000)
    def test_ols_recovers_line(self):
        bars=[Bar(f'2020-01-{i:02d}',i,2+3*i) for i in range(1,10)]
        a,b=fit_ols(bars)
        self.assertAlmostEqual(a,2); self.assertAlmostEqual(b,3)
    def test_future_prices_do_not_change_prior_results(self):
        for strategy in ('spread','ratio'):
            cfg=replace(self.cfg,strategy=strategy)
            first=backtest(self.test,self.alpha,self.beta,cfg,history=self.train)
            altered=list(self.test); b=altered[40]; altered[40]=Bar(b.date,b.x*1.5,b.y*.8)
            second=backtest(altered,self.alpha,self.beta,cfg,history=self.train)
            self.assertEqual(first[:40],second[:40])
            self.assertEqual(first[40]['state'],second[40]['state'])
            self.assertEqual(first[40]['z'],second[40]['z'])
    def test_accounting_and_costs(self):
        costs=Costs(3,10,5,300)
        rows=backtest(self.test,self.alpha,self.beta,self.cfg,costs,self.train)
        self.assertTrue(any(r['turnover'] for r in rows))
        for row,b in zip(rows,self.test):
            self.assertAlmostEqual(row['equity'],row['cash']+row['qx']*b.x+row['qy']*b.y)
            self.assertAlmostEqual(row['fees'],row['turnover']*costs.rate)
        self.assertGreater(metrics(rows,10000)['fees'],0)
    def test_ratio_entry_has_equal_dollar_legs(self):
        rows=backtest(self.test,self.alpha,self.beta,replace(self.cfg,strategy='ratio'),history=self.train)
        idx=next(i for i,r in enumerate(rows) if r['turnover'])
        self.assertAlmostEqual(rows[idx]['qx']*rows[idx]['sizing_x'],-rows[idx]['qy']*rows[idx]['sizing_y'])
    def test_reject_bad_data(self):
        with self.assertRaises(ValueError): fit_ols([Bar('2020-01-01',1,1),Bar('2020-01-01',2,2),Bar('2020-01-02',3,3)])
        with self.assertRaises(ValueError): Costs(tax_bps=-1)
        with self.assertRaises(ValueError): Config(entry=1,exit=1)
    def test_config_rejects_invalid_numeric_types_at_construction(self):
        for field,value in [('lookback',2.5),('lookback',True),('lookback',float('nan')),
                            ('periods_per_year',252.5),('periods_per_year',True),
                            ('entry',True),('entry','2'),('exit',None),('gross',False),
                            ('initial_cash',float('inf')),('stop_z',True),('stop_z','3')]:
            with self.subTest(field=field,value=value):
                with self.assertRaises(ValueError): Config(**{field:value})

    def test_drawdown_includes_initial_capital(self):
        self.assertAlmostEqual(metrics([{'equity':90,'turnover':0,'fees':0,'borrow':0}],100)['max_drawdown'],-.1)
if __name__=='__main__': unittest.main()
