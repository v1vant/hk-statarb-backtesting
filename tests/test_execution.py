import csv
import os
import tempfile
import unittest
from statarb import Bar, Config, Costs, backtest
from statarb.data import read_csv

class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.history=[Bar('2020-01-01',10,10),Bar('2020-01-02',10,10),Bar('2020-01-03',10,13)]
        self.days=['2020-01-06','2020-01-07','2020-01-08']
        self.config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000)

    def test_missing_short_blocks_atomic_entry(self):
        bars=[Bar(day,10,13,y_shortable=False) for day in self.days]
        rows=backtest(bars,0,1,self.config,Costs(commission_bps=100),self.history)
        self.assertEqual(rows[0]['reject_reason'],'short_unavailable')
        self.assertEqual((rows[0]['qx'],rows[0]['qy'],rows[0]['turnover'],rows[0]['fees']),(0,0,0,0))
        self.assertEqual(rows[0]['equity'],1000)

    def test_shortability_only_gates_new_entries(self):
        bars=[Bar(self.days[0],10,13),Bar(self.days[1],10,13,y_shortable=False),Bar(self.days[2],10,13,y_shortable=False)]
        rows=backtest(bars,0,1,self.config,Costs(),self.history,liquidate=True)
        self.assertEqual(rows[0]['state'],-1)
        self.assertEqual(rows[1]['state'],-1)
        self.assertEqual(rows[2]['state'],0)
        self.assertGreater(rows[2]['turnover'],0)

    def test_board_lots_round_down_and_exits_clear_positions(self):
        config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,lot_x=10,lot_y=10)
        rows=backtest([Bar(d,10,13) for d in self.days],0,1,config,Costs(),self.history,liquidate=True)
        self.assertEqual((rows[0]['qx'],rows[0]['qy']),(40,-40))
        self.assertEqual((rows[-1]['qx'],rows[-1]['qy']),(0,0))

    def test_insufficient_lot_rejects_both_legs(self):
        config=Config(lookback=3,entry=1,exit=.1,initial_cash=1000,lot_x=100,lot_y=10)
        rows=backtest([Bar(d,10,13) for d in self.days],0,1,config,Costs(),self.history)
        self.assertEqual(rows[0]['reject_reason'],'below_board_lot')
        self.assertEqual((rows[0]['state'],rows[0]['turnover']),(0,0))
        with self.assertRaises(ValueError): Config(lot_x=0)

    def test_shortable_csv_is_strict(self):
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory,'bars.csv')
            with open(path,'w',newline='') as f:
                writer=csv.writer(f); writer.writerow(['date','x','y','x_shortable','y_shortable'])
                for day in self.days: writer.writerow([day,10,13,'1','false'])
            bars=read_csv(path)
            self.assertTrue(bars[0].x_shortable); self.assertFalse(bars[0].y_shortable)
            with open(path,'a') as f: f.write('2020-01-09,10,13,yes,1\n')
            with self.assertRaises(ValueError): read_csv(path)

if __name__=='__main__': unittest.main()
