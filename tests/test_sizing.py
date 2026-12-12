import unittest
from dataclasses import replace
from statarb import Bar, Config, Costs, backtest

class CausalSizingTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.bars=[Bar('2020-01-06',10,13,x_open=10,y_open=13),
                   Bar('2020-01-07',10,13,x_open=10,y_open=13),
                   Bar('2020-01-08',10,13,x_open=10,y_open=13)]

    def test_entry_quantity_independent_of_current_fill_price(self):
        for fill_at in ('open','close'):
            for strategy in ('spread','ratio'):
                for signal_mode in ('reversion','momentum'):
                    with self.subTest(fill_at=fill_at,strategy=strategy,signal_mode=signal_mode):
                        config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,fill_at=fill_at,strategy=strategy,signal_mode=signal_mode)
                        baseline=backtest(self.bars,0,1,config,Costs(),self.history)
                        changed=list(self.bars)
                        changed[0]=replace(changed[0],y=26,y_open=26)
                        result=backtest(changed,0,1,config,Costs(),self.history)
                        self.assertEqual(result[0]['state'],baseline[0]['state'])
                        self.assertEqual(result[0]['z'],baseline[0]['z'])
                        self.assertAlmostEqual(result[0]['qx'],baseline[0]['qx'])
                        self.assertAlmostEqual(result[0]['qy'],baseline[0]['qy'])
                        self.assertAlmostEqual(result[0]['sizing_x'],10)
                        self.assertAlmostEqual(result[0]['sizing_y'],13)
                        self.assertEqual(result[0]['sizing_date'],'2020-01-03')
                        self.assertNotEqual(result[0]['turnover'],baseline[0]['turnover'])

    def test_split_adjusted_prior_reference(self):
        config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)
        split=[Bar('2020-01-06',5,13,x_split=2),Bar('2020-01-07',5,13),Bar('2020-01-08',5,13)]
        result=backtest(split,0,1,config,Costs(),self.history)
        self.assertEqual(result[0]['sizing_x'],5)
        self.assertEqual(result[0]['sizing_y'],13)
        self.assertAlmostEqual(result[0]['qx'],2*1000/23)
        self.assertAlmostEqual(result[0]['qy'],-1000/23)
        self.assertEqual(result[1]['sizing_date'],'')
        self.assertIsNone(result[1]['sizing_x'])

if __name__=='__main__': unittest.main()
